"""Pinned scheduled-task child. Website switches never restart the worker."""
import argparse
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import subprocess
import sys
import time

# Also runnable by absolute filename from the stable PowerShell bootstrap.
if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from webapp.independent_control import (atomic, contained, contract, process_lock,
    runtime, verify_source, website_pointer)


def launch(python, source, arguments, data, **extra):
    env = {**os.environ, 'PYTHONPATH':str(source), 'PYTHONUTF8':'1',
           'WUYOU28_WEB_HOME':str(data), **extra}
    return subprocess.Popen([python, '-X', 'utf8', *arguments], cwd=source, env=env,
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))


def supervise(root):
    config = runtime(root)
    source = config['worker_path']
    files, _ = verify_source(source, config['worker_manifest'])
    pinned_contract = contract(files)
    data = Path(config['data_root'])
    if config.get('full_history'):
        os.environ['WUYOU28_FULL_HISTORY_DB']=config['full_history']
    with process_lock(data/'independent-supervisor.lock'):
        # Worker is launched exactly once. A crash requires explicit operator
        # inspection; silently rearming or repeatedly restarting is forbidden.
        worker = launch(config['python'], source,
            ['-m','webapp.simulation_worker','--port',str(config['worker_port'])], data)
        web = None; launched = None; retry_at = 0
        while True:
            try:
                from webapp.update_guard import updating
                stopping=(Path(root)/'independent/shutdown.json').exists() and updating(data)
                if stopping:
                    # The migration tool has already asked the idle worker to
                    # exit gracefully. Do not restart either process here.
                    if worker.poll() is not None and (web is None or web.poll() is not None):
                        atomic(Path(root)/'independent/status.json',dict(stopped=True,heartbeat=time.time()))
                        return
                    time.sleep(.5)
                    continue
                pointer = website_pointer(root)
                if web is not None and web.poll() is not None:
                    logging.info('Website child exited: %s', web.returncode)
                    web = None; retry_at = time.monotonic()+1
                if web is None and time.monotonic() >= retry_at:
                    target = contained(root, pointer['source'])
                    target_files, _ = verify_source(target, pointer['manifest'])
                    if contract(target_files) != pinned_contract:
                        raise ValueError('Website is incompatible with pinned simulation worker')
                    web = launch(config['python'], target,
                        ['-m','webapp','--host','127.0.0.1','--port',str(config['web_port']),
                         '--control-root',str(root),'--generation',pointer['generation']], data,
                        WUYOU28_WEB_GENERATION=pointer['generation'])
                    launched = pointer['generation']
                atomic(Path(root)/'independent/status.json',dict(
                    supervisor_pid=os.getpid(), worker_launcher_pid=worker.pid,
                    worker_exited=worker.poll(), web_launcher_pid=web.pid if web else None,
                    generation=launched, heartbeat=time.time()))
            except Exception:
                # Invalid or temporarily unavailable pointers leave a running
                # website and worker alone. No forced process termination.
                logging.exception('Independent supervisor needs attention')
                retry_at = time.monotonic()+5
            time.sleep(.5)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--root', required=True, type=Path)
    args = parser.parse_args()
    data = Path(runtime(args.root)['data_root']); (data/'logs').mkdir(parents=True,exist_ok=True)
    handler = RotatingFileHandler(data/'logs/independent-supervisor.log',maxBytes=2*1024**2,backupCount=3,encoding='utf-8')
    logging.basicConfig(level=logging.INFO,handlers=[handler])
    supervise(args.root.resolve())


if __name__ == '__main__': main()

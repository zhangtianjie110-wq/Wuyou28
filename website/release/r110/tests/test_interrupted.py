"""Real processes: update.ps1 cut short at every stage, then run again. Also refused updates.

BASE_PACKAGE and NEW_PACKAGE as in test_engine_e2e.py; PWSH is a PowerShell 7 executable (skipped without it).
Only the Windows parts are replaced: the scheduled task, the machine check and the network probe.
"""
import json, os, re, subprocess, sys, threading, time
from pathlib import Path

import httpx
import pytest

import test_engine_e2e as e2e
from webapp.independent_control import process_lock, website_pointer
from webapp.store import WebStore
from webapp.tests.test_independent_deployment import free_port, supervisor
from webapp.tests.test_web_simulation import draw

tool = e2e.tool
PWSH = os.environ.get('PWSH')
pytestmark = pytest.mark.skipif(not PWSH, reason='needs PWSH')

# Stands in for python.exe: runs engine_release.py without internet and breaks off where the test says.
DRIVER = '''import importlib.util, json, os, signal, sys
from pathlib import Path
name, action = sys.argv[1], sys.argv[2]
spec = importlib.util.spec_from_file_location('tool', name); tool = importlib.util.module_from_spec(spec); spec.loader.exec_module(tool)
tool.upstream_preflight = lambda: None
plan = Path(os.environ['PLAN']); todo = json.loads(plan.read_text()) if plan.exists() else {}
def end(*a, **k):
    plan.unlink()
    if todo['how'] == 'fail': raise RuntimeError('injected failure')
    os.kill(int(os.environ['SHELL_PID']), signal.SIGKILL); os._exit(9)          # the window was closed
if todo.get('action') == action:
    where = todo['where']
    if where == 'start': end()
    if where == 'free': plan.unlink(); tool.shutil.disk_usage = lambda p: type('U', (), dict(free=1024**2))
    elif where == 'worker': tool.RemoteSimulation = end
    elif where == 'snapshot': tool.online.snapshot = end
    elif where == 'pointers':
        real, seen = tool.verify_rows, []
        tool.verify_rows = lambda *a: end() if seen else seen.append(real(*a))
sys.argv = sys.argv[1:]; tool.main()
'''
STUBS = '''function Get-ScheduledTask { [pscustomobject]@{ State = [IO.File]::ReadAllText("CTL/state"); Actions = @([pscustomobject]@{ Arguments = 'C:\\Wuyou28Web\\webapp\\deploy\\run_vps.ps1 -Domain wuyoujnd28.com' }) } }
function Start-ScheduledTask { [IO.File]::WriteAllText("CTL/start", '1'); while (Test-Path "CTL/start") { Start-Sleep -Milliseconds 100 } }
$env:SHELL_PID = $PID
'''


class Task(threading.Thread):
    """The scheduled task: starts the supervisor on request, reports Running or Ready."""
    def __init__(self, install, ctl):
        super().__init__(daemon=True)
        self.install, self.ctl, self.done, self.runs = install, ctl, False, []
        (ctl / 'state').write_text('Ready')

    def run(self):
        while not self.done:
            if (self.ctl / 'start').exists():
                context = supervisor(self.install); self.runs.append((context, context.__enter__()))
                (self.ctl / 'state').write_text('Running'); (self.ctl / 'start').unlink()
            if self.runs and self.runs[-1][1].poll() is not None: (self.ctl / 'state').write_text('Ready')
            time.sleep(.05)

    def start_now(self):
        (self.ctl / 'start').write_text('1')
        while (self.ctl / 'start').exists(): time.sleep(.05)

    def close(self):
        self.done = True; self.join()
        for context, _ in self.runs[::-1]: context.__exit__(None, None, None)


class Site:
    def __init__(self, tmp, monkeypatch):
        self.install = tmp / 'i'; self.install.mkdir(); self.data = tmp / 'd'; self.ctl = tmp / 'ctl'; self.ctl.mkdir()
        self.stores = [WebStore(self.data), WebStore(self.data / 'users/2')]
        self.stores[0].set_password(e2e.PASSWORD); draw(self.stores[0], 100)
        self.old = json.loads((e2e.R95 / 'release.json').read_bytes()); self.new = tool.package()
        monkeypatch.setattr(tool.online, 'HERE', e2e.R95)
        self.port = free_port()
        tool.online.provision(self.install, self.data, Path(sys.executable), self.old, web_port=self.port, worker_port=free_port())
        self.task = Task(self.install, self.ctl); self.task.start(); self.task.start_now()
        tool.online.verify_web(self.install, website_pointer(self.install), timeout=60)
        (self.ctl / 'driver.py').write_text(DRIVER)
        python = self.install / '.venv-web/Scripts/python.exe'; python.parent.mkdir(parents=True)
        python.write_text(f'#!/bin/sh\nexec {sys.executable} {self.ctl}/driver.py "$@"\n'); python.chmod(0o755)
        self.rows = [e2e.dump(s) for s in self.stores]

    def update(self, **plan):
        if plan: (self.ctl / 'plan').write_text(json.dumps(plan))
        text = (e2e.R96 / 'update.ps1').read_text(encoding='utf-8-sig')
        def swap(pattern, new):
            nonlocal text
            text, n = re.subn(pattern, lambda m: new, text, flags=re.M); assert n == 1, pattern
        swap(r"^if \(\$env:COMPUTERNAME.*$", ''); swap(r'^\$principal = .*$', ''); swap(r'^if \(-not \$principal.*$', '')
        swap(r"^\$root = .*$", f"$root = '{self.install}'"); swap(r'^Start-Sleep -Seconds 60$', '')
        text = text.replace('$PSScriptRoot', f"'{e2e.R96}'").replace('.venv-web\\Scripts\\', '.venv-web/Scripts/').replace('release-backups\\', 'release-backups/')
        script = self.ctl / 'update.ps1'
        script.write_text('\ufeff' + text.split('\n', 1)[0] + '\n' + STUBS.replace('CTL', str(self.ctl)) + text.split('\n', 1)[1], encoding='utf-8')
        env = {k: v for k, v in os.environ.items() if 'proxy' not in k.lower()}
        env |= dict(PLAN=str(self.ctl / 'plan'), DOTNET_SYSTEM_GLOBALIZATION_INVARIANT='1', NO_COLOR='1')
        r = subprocess.run([PWSH, '-NoProfile', '-File', str(script), '-WaitSeconds', '5'], capture_output=True, text=True, env=env, timeout=200)
        return r.returncode, r.stdout + r.stderr

    def running(self):
        try: return httpx.get(f'http://127.0.0.1:{self.port}/healthz', trust_env=False, timeout=3).json()['source_manifest']
        except httpx.HTTPError: return None

    def settled(self, release):
        """This release is serving, nothing is left over, and no row changed."""
        assert self.running() == release['source_manifest'] == website_pointer(self.install)['manifest']
        assert tool.online.worker_identity(self.install)[2]['source_manifest'] == release['source_manifest']
        assert not (self.data / tool.FENCE).exists() and not (self.install / 'independent/shutdown.json').exists()
        assert [e2e.dump(s) for s in self.stores] == self.rows
        return True


@pytest.fixture
def site(tmp_path, monkeypatch):
    s = Site(tmp_path, monkeypatch)
    try: yield s
    finally: s.task.close()


@pytest.mark.parametrize('action,where', [('prepare', 'worker'), ('prepare', 'snapshot'), ('activate', 'start'),
                                          ('activate', 'pointers'), ('verify', 'start')])
@pytest.mark.parametrize('restarted', [False, True], ids=['', 'task-restarted'])
def test_window_closed_then_run_again(site, action, where, restarted):
    site.update(action=action, where=where, how='kill')
    assert (site.data / tool.FENCE).exists()
    if restarted and site.ctl.joinpath('state').read_text() == 'Ready': site.task.start_now(); time.sleep(2)
    code, text = site.update()
    assert code == 0 and '已经恢复到更新前的版本' in text and 'DEPLOYMENT VERIFIED: R110' in text, text
    assert site.settled(site.new)
    code, text = site.update()
    assert code == 0 and '已经是最新版本 R110' in text and '没做完' not in text, text


@pytest.mark.parametrize('action,where', [('prepare', 'snapshot'), ('activate', 'start'), ('activate', 'pointers'), ('verify', 'start')])
def test_failure_restores_the_previous_version(site, action, where):
    code, text = site.update(action=action, where=where, how='fail')
    assert code == 1 and '没有更新成功' in text and '已经恢复到更新前的版本' in text, text
    assert site.settled(site.old)


@pytest.mark.parametrize('step', ['stop', 'restore', 'verify'])
def test_recovery_cut_short_as_well(site, step):
    site.update(action='activate', where='pointers', how='kill')
    site.update(action='interrupted-' + step, where='start', how='kill')
    code, text = site.update()
    assert code == 0 and 'DEPLOYMENT VERIFIED: R110' in text, text
    assert site.settled(site.new)


def test_refused_updates_change_nothing(site):
    code, text = site.update(action='prepare', where='free')
    assert code == 1 and '磁盘空间不够' in text and '网站没有停' in text, text
    assert site.settled(site.old)
    with (site.install / '.release-update.lock').open('a+b') as held:
        import fcntl; fcntl.flock(held, fcntl.LOCK_EX)          # .NET uses the same lock on Linux
        code, text = site.update()
    assert code == 1 and '另一个更新窗口还开着' in text, text
    site.task.runs[-1][0].__exit__(None, None, None); site.task.runs.clear(); (site.ctl / 'state').write_text('Ready')
    code, text = site.update()
    assert code == 1 and '网站没有在运行' in text and 'Start-ScheduledTask Wuyou28Web' in text, text
    site.task.start_now(); tool.online.verify_web(site.install, website_pointer(site.install), timeout=60)
    assert site.settled(site.old)

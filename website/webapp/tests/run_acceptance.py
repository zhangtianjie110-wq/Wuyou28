"""Current product + retained historical contracts, always on isolated data."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import shutil
from webapp.deploy.build_bundle import source_paths

ROOT=Path(__file__).absolute().parents[2]
REPOSITORY=ROOT.parent
BROWSERS=('browser_draw_header', 'browser_public_auth', 'browser_vip_access', 'browser_account_dialogs', 'browser_miniapp', 'browser_miniapp_recovery', 'browser_robot_notifications', 'browser_shared_loader', 'browser_condition_analysis', 'browser_analysis_paging', 'browser_site_materials', 'browser_site_performance', 'browser_tail_conditions', 'browser_number_association')

def main():
    sys.stdout.reconfigure(encoding='utf-8',errors='replace')
    parser=argparse.ArgumentParser()
    parser.add_argument('--phase',choices=('all','product','js','browser','deployment'),default='all')
    parser.add_argument('--browser',action='store_true',help='include real isolated browsers with all phases')
    parser.add_argument('--js-only',action='store_true')
    parser.add_argument('--module',action='append',choices=BROWSERS,help='select browser modules for a focused recheck')
    parser.add_argument('--output-dir',type=Path,default=REPOSITORY/'maintenance/current-acceptance')
    parser.add_argument('--release-directory',type=Path,help='new unsealed release to rehearse instead of the configured release')
    args=parser.parse_args();phase='js' if args.js_only else args.phase
    out=args.output_dir
    if not out.is_absolute():out=REPOSITORY/out
    out=out.absolute();out.mkdir(parents=True,exist_ok=True)
    # Fingerprint release inputs and their checks, never live/locked scratch DBs.
    inputs=set(source_paths(ROOT))
    for folder in ('webapp/tests','deployment_tests'):
        inputs.update(p for p in (ROOT/folder).rglob('*')
                      if p.is_file() and '__pycache__' not in p.parts and p.suffix!='.pyc')
    source={p.relative_to(ROOT).as_posix():hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(inputs)}
    (out/'source-fingerprints.json').write_text(json.dumps(source,indent=2),encoding='utf-8')
    env={**os.environ,'PYTHONPATH':str(ROOT),'PYTHONIOENCODING':'utf-8',
         'W28_OPT_EVIDENCE':str(out),'W28_MINIAPP_EVIDENCE':str(out/'miniapp'),
         'W28_NOTIFY_EVIDENCE':str(out/'notifications'),
         'WUYOU28_FULL_HISTORY_DB':str(out/'absent.sqlite3'),'W28_DEPLOY_EVIDENCE':str(out/'installer')}
    results=[]
    def run(name,command,timeout=1800):
        try:
            p=subprocess.run(command,cwd=ROOT,env=env,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=timeout)
            code,output=p.returncode,p.stdout+p.stderr
        except (OSError,subprocess.TimeoutExpired) as e:code,output=1,str(e)
        (out/(name+'.log')).write_text(output,encoding='utf-8')
        results.append(dict(name=name,code=code,log=name+'.log'))
        (out/'acceptance-results.json').write_text(json.dumps(results,indent=2),encoding='utf-8')
        print(name+(': PASS' if code==0 else ': FAIL'),flush=True)
        if code:print(output[-7000:],flush=True)
    if phase in ('all','deployment') and shutil.disk_usage(REPOSITORY).free<12*1024**3:
        parser.error('Installation checks need 12 GiB free on the repository C-drive test volume; remove disposable test data first.')
    if phase in ('all','product'):
        run('product',[sys.executable,'-m','pytest','webapp/tests','-q','--junitxml='+str(out/'product.xml')])
    if phase in ('all','deployment'):
        if args.release_directory:release=args.release_directory.absolute()
        else:
            config=json.loads((REPOSITORY/'website-source.json').read_bytes())
            release=REPOSITORY/config['release_directory']
        release_tests=sorted(release.glob('test_*.py'))
        if not release_tests:parser.error('Release directory has no test_*.py checks: '+str(release))
        run('current-deployment',[sys.executable,'-m','pytest',*[str(p) for p in release_tests],'-q',
            '--import-mode=importlib','--junitxml='+str(out/'deployment.xml')])
        reference=ROOT/'deployment_tests/test_reference.py'
        run('deployment-reference',[sys.executable,'-m','pytest',str(reference),'-q','--import-mode=importlib',
            '--junitxml='+str(out/'reference.xml')])
    if phase in ('all','js'):
        for script in sorted((ROOT/'webapp/tests').glob('*_check.cjs')):
            run(script.stem,['node',str(script)],timeout=240)
        for script in sorted((ROOT/'webapp/tests').glob('*.test.cjs')):
            run(script.stem,['node','--test',str(script)],timeout=240)
    if phase=='browser' or (phase=='all' and args.browser):
        for module in args.module or BROWSERS:
            run(module,[sys.executable,'-m','pytest','webapp/tests/browser_acceptance.py','-q','-k',module,
                '--junitxml='+str(out/(module+'.xml'))],timeout=300)
    return int(any(r['code'] for r in results))

if __name__=='__main__':raise SystemExit(main())

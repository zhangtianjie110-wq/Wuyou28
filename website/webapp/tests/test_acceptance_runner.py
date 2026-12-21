"""The acceptance CLI delegates temporary storage to root pytest policy."""
import io
from types import SimpleNamespace

from . import run_acceptance


def test_all_phases_preserve_pytest_storage_and_root_relative_evidence(tmp_path, monkeypatch):
    release=tmp_path/'release';release.mkdir()
    (release/'test_fixture.py').write_text('def test_fixture(): pass\n')
    monkeypatch.setattr(run_acceptance,'REPOSITORY',tmp_path)
    monkeypatch.setattr(run_acceptance.sys,'argv',['acceptance','--browser','--module','browser_web_desktop',
        '--release-directory',str(release),'--output-dir','maintenance/evidence'])
    monkeypatch.setattr(run_acceptance.sys,'stdout',io.TextIOWrapper(io.BytesIO()))
    monkeypatch.setattr(run_acceptance.shutil,'disk_usage',lambda _:SimpleNamespace(free=20*1024**3))
    calls=[]
    def invoke(command,**kwargs):
        calls.append((command,kwargs))
        return SimpleNamespace(returncode=0,stdout='PASS',stderr='')
    monkeypatch.setattr(run_acceptance.subprocess,'run',invoke)
    assert run_acceptance.main()==0
    commands=[command for command,_ in calls]
    pytest_commands=[command for command in commands if command[1:3]==['-m','pytest']]
    assert len(pytest_commands)==4
    assert all(not any(arg.startswith('--basetemp') for arg in command) for command in commands)
    assert any('webapp/tests/browser_acceptance.py' in command and 'browser_web_desktop' in command for command in pytest_commands)
    assert all(kwargs['cwd']==run_acceptance.ROOT for _,kwargs in calls)
    assert (tmp_path/'maintenance/evidence/acceptance-results.json').is_file()

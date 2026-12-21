"""Operator commands never send messages, reveal tokens, or restart services."""
from unittest.mock import Mock

import pytest

from webapp.deploy import configure_miniapp as cli
from webapp.miniapp import MiniAppIdentity, MiniAppSettings
from .test_miniapp import TOKEN
from .test_website import site


def test_first_configuration_loads_without_restart_or_existing_row_changes(site):
    app, client = site
    identity = app.state.miniapp
    assert not identity.status(1)['enabled']
    identity.settings_loader = lambda:MiniAppSettings(TOKEN)
    assert client.get('/api/miniapp/config').json()['enabled']
    assert identity.status(1)['enabled'] and not identity.status(1)['linked']
    assert app.state.store.user(1)['role'] == 'admin'


@pytest.fixture
def config_cli(tmp_path,monkeypatch):
    (tmp_path/'website.sqlite3').touch()
    monkeypatch.delenv('WUYOU28_MINIAPP_BOT_TOKEN',raising=False)
    monkeypatch.setattr(cli,'default_root',lambda:tmp_path)
    monkeypatch.setattr(cli.getpass,'getpass',lambda _:TOKEN)
    saved = []
    monkeypatch.setattr(cli,'TelegramVault',lambda _:Mock(save=lambda value:saved.append(value)))
    api = Mock(side_effect=lambda token,method,payload=None:
               {'id':123456789,'is_bot':True,'username':'Wuyou28Bot'} if method=='getMe' else True)
    monkeypatch.setattr(cli,'bot_api',api)
    return saved,api


def test_setup_only_sets_menu_when_explicit(config_cli,monkeypatch,capsys):
    saved,api = config_cli
    monkeypatch.setattr('sys.argv',['configure_miniapp','--set-menu'])
    cli.main()
    assert saved == [{'bot_token':TOKEN,'bot_username':'Wuyou28Bot'}]
    assert [call.args[1] for call in api.call_args_list] == ['getMe','setChatMenuButton']
    assert api.call_args_list[1].args[2] == {'menu_button':{
        'type':'web_app','text':'打开无忧28','web_app':{'url':'https://wuyoujnd28.com/mini-app/'}}}
    assert TOKEN not in capsys.readouterr().out


def test_wrong_bot_does_not_save_or_change_menu(config_cli,monkeypatch):
    saved,api = config_cli
    api.side_effect = None
    api.return_value = {'id':123456789,'is_bot':True,'username':'WrongBot'}
    monkeypatch.setattr('sys.argv',['configure_miniapp','--set-menu'])
    with pytest.raises(SystemExit):
        cli.main()
    assert not saved and api.call_count == 1


def test_readonly_flags_reject_mutation_before_network(config_cli,monkeypatch):
    saved,api = config_cli
    monkeypatch.setattr('sys.argv',['configure_miniapp','--check','--set-menu'])
    with pytest.raises(SystemExit):
        cli.main()
    assert not saved and not api.called


def test_http_failure_never_echoes_token(monkeypatch):
    def fail(*_args, **_kwargs):
        raise OSError('https://api.telegram.org/bot'+TOKEN+'/getMe')
    monkeypatch.setattr(cli,'urlopen',fail)
    with pytest.raises(RuntimeError) as error:
        cli.bot_api(TOKEN,'getMe')
    assert TOKEN not in str(error.value) and error.value.__suppress_context__

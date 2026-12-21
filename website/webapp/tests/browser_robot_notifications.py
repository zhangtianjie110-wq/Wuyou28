"""No notification controls on ordinary/Mini App pages; delivery independent of browser."""
import json
import os
from pathlib import Path

from playwright.sync_api import expect, sync_playwright
from webapp.server import COOKIE
from .browser_support import isolated_server
from .browser_miniapp import factory, mock_sdk
from .samples import PASSWORD
from .test_miniapp import launch


def main():
    evidence = Path(os.environ.get('W28_NOTIFY_EVIDENCE','output/playwright/telegram-robot-notifications-20261121'))
    evidence.mkdir(parents=True,exist_ok=True)
    errors, sent = [], []
    with isolated_server(factory) as (app,base), sync_playwright() as pw:
        user = app.state.store.register('notify_ui',PASSWORD)
        app.state.miniapp.bind(user['id'],PASSWORD,launch(nonce='robot-browser'))
        private = app.state.account_context(user['id'])[0]
        with private.connect() as db:
            db.execute("INSERT INTO tasks(id,name,min_rate,window,state,created) VALUES(1,'测试任务',0,1,'running',0)")
            db.execute("INSERT INTO web_task_runs VALUES(1,'robot-run',1,'{}','100','200','99',0,'')")
        app.state.notifications.sender = lambda *args:(sent.append(args) or ('sent',0))
        app.state.notifications.run_once()
        browser = pw.chromium.launch(channel='msedge',headless=True)
        try:
            context = browser.new_context(viewport={'width':390,'height':844},is_mobile=True,has_touch=True)
            token,_ = app.state.store.create_session(user['id'])
            context.add_cookies([{'name':COOKIE,'value':token,'url':base,'httpOnly':True,'sameSite':'Strict'}])
            page = context.new_page()
            page.on('pageerror',lambda e:errors.append(str(e)))
            page.route('https://telegram.org/js/telegram-web-app.js',lambda route:route.fulfill(content_type='text/javascript',body=mock_sdk(launch(nonce='robot-preview'))))
            for path in ('/','/mini-app/'):
                page.goto(base+path+'#profile')
                expect(page.locator('.account-unified')).to_be_visible()
                expect(page.get_by_role('button',name='Telegram 小程序')).to_be_visible()
                assert page.get_by_role('button',name='Telegram 通知').count()==0
                assert page.locator('.notification-dialog').count()==0
                for width in (320,390,430,768,1440):
                    page.set_viewport_size({'width':width,'height':844})
                    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth'),(path,width)
            page.set_viewport_size({'width':390,'height':844})
            page.screenshot(path=str(evidence/'account-no-notification-options.png'))
            context.close()
        finally:
            browser.close()
        with private.connect() as db:
            db.execute("UPDATE web_task_runs SET armed=0,note='已达到累计止盈' WHERE task_id=1")
        app.state.notifications.run_once();app.state.notifications.run_once()
        assert len(sent)==1 and sent[0][1]=='12345678' and '止盈停止' in sent[0][2]
        assert not errors,errors
    report={'passed':True,'checks':['ordinary and Mini App account pages have no added notification controls',
            'five viewport widths retain existing account layout',
            'one private bot alert after browser closure, duplicate poll remains silent'],
            'page_errors':errors,'delivery':'mock only; no production messages sent'}
    (evidence/'results.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__=='__main__':main()

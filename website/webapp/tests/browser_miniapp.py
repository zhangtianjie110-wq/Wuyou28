"""Real browser flows with an explicitly synthetic Telegram SDK and isolated data."""
import json
import os
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from webapp.miniapp import MiniAppSettings
from webapp.server import create_app
from webapp.vault import MemoryVault
from .browser_support import isolated_server
from .samples import PASSWORD, KEY, SampleClient, draw
from .test_miniapp import TOKEN, launch
from .vip_support import grant_vip


def factory(root):
    app = create_app(root, vault=MemoryVault(KEY), client_factory=SampleClient,
                     background=False, legacy_history=root/'absent.sqlite3',
                     account_vault_factory=lambda *_:MemoryVault(),
                     miniapp_settings=MiniAppSettings(TOKEN))
    app.state.captchas._new_code = lambda: '6 + 2'
    app.state.store.save_draws([draw(n) for n in range(1, 42)])
    return app


def mock_sdk(raw):
    return '''window.Telegram={WebApp:{initData:INIT,ready(){},expand(){},isVersionAtLeast(){return true},
        setHeaderColor(){},setBackgroundColor(){},setBottomBarColor(){},
        BackButton:{show(){window.__tgBackVisible=true},hide(){window.__tgBackVisible=false},
        onClick(fn){window.__tgBack=fn}}}};
        for(const [key,value] of Object.entries({'--tg-safe-area-inset-top':'20px',
            '--tg-content-safe-area-inset-top':'32px','--tg-safe-area-inset-bottom':'24px',
            '--tg-viewport-stable-height':'844px','--tg-viewport-height':'844px'}))
            document.documentElement.style.setProperty(key,value);
    '''.replace('INIT', json.dumps(raw))


def main():
    evidence = Path(os.environ.get('W28_MINIAPP_EVIDENCE','output/playwright/telegram-miniapp-20261121'))
    evidence.mkdir(parents=True,exist_ok=True)
    errors, results, external = [], [], []
    with isolated_server(factory) as (app, base), sync_playwright() as pw:
        member = app.state.store.register('mini_browser', PASSWORD)
        grant_vip(app, member['id'])
        browser = pw.chromium.launch(channel='msedge',headless=True)
        try:
            context = browser.new_context(viewport={'width':390,'height':844},is_mobile=True,has_touch=True)
            page = context.new_page()
            page.on('pageerror',lambda e:errors.append(str(e)))
            page.on('request',lambda r:external.append(r.url) if r.url.startswith('https://telegram.org') else None)
            page.goto(base+'/#trends')
            expect(page.locator('.tr-records tr')).to_have_count(41)
            assert not external, 'Ordinary website must not request the Telegram SDK'
            results.append('ordinary website does not load the Telegram SDK')
            page.route('https://telegram.org/js/telegram-web-app.js',
                       lambda route:route.fulfill(content_type='text/javascript',body=mock_sdk(launch(nonce='browser-binding'))))
            page.goto(base+'/mini-app/#tgWebAppData=synthetic-test-launch')
            expect(page.locator('.tr-records tr')).to_have_count(41)
            page.wait_for_function('window.WuyouMiniApp && window.__tgBack !== undefined')
            assert page.url.endswith('#trends'), 'Launch fragment must not become an app route'
            for width in (320,375,390,430,768,1440):
                page.set_viewport_size({'width':width,'height':844})
                expect(page.locator('.tr-records tr')).to_have_count(41)
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), width
            page.set_viewport_size({'width':390,'height':844})
            assert page.locator('.site-topbar').bounding_box()['y'] >= 52
            page.screenshot(path=str(evidence/'home-390.png'))
            results.append('six viewport widths, Telegram safe areas and clean launch routing')
            page.locator('#chrome-login').click()
            page.locator('#login-username').fill(member['username'])
            page.locator('#login-password').fill(PASSWORD)
            expect(page.locator('[data-captcha-refresh="login"] img')).to_be_visible()
            page.locator('#login-captcha').fill('8')
            page.locator('#login-form button[type="submit"]').click()
            expect(page.locator('.chrome-user')).to_be_visible()
            page.locator('.chrome-user').click()
            entry = page.locator('.account-entry').filter(has_text='Telegram 小程序')
            expect(entry).to_be_visible()
            entry.click()
            expect(page.locator('.miniapp-dialog')).to_be_visible()
            page.locator('#miniapp-password').fill('wrong')
            page.locator('[data-miniapp-save]').click()
            expect(page.locator('[data-miniapp-error]')).to_contain_text('密码不正确')
            expect(page.locator('.miniapp-dialog')).to_be_visible()
            page.locator('#miniapp-password').fill(PASSWORD)
            page.locator('[data-miniapp-save]').click()
            expect(page.locator('.account-entry').filter(has_text='Telegram 小程序')).to_contain_text('已绑定')
            results.append('real password login, wrong-password recovery and explicit account binding')
            page.locator('[data-account-view="security"]').click()
            expect(page.locator('#account-dialog')).to_be_visible()
            page.wait_for_function('window.__tgBackVisible===true')
            page.evaluate('window.__tgBack()')
            expect(page.locator('#account-dialog')).not_to_be_visible()
            page.locator('#nav a[href="#trends"]').click()
            expect(page.locator('.trends-page')).to_be_visible()
            page.evaluate('window.__tgBack()')
            expect(page.locator('.account-unified')).to_be_visible()
            page.screenshot(path=str(evidence/'account-linked-390.png'))
            results.append('native Back closes dialogs and returns to the previous route')
            page.locator('[data-action="logout"]').click()
            expect(page.locator('#chrome-login')).to_be_visible()
            page.reload()
            expect(page.locator('#chrome-login')).to_be_visible()
            results.append('explicit logout remains logged out after reload')
            # A fresh signed launch opens the same account, without borrowing the old cookies.
            fresh = browser.new_context(viewport={'width':390,'height':844},is_mobile=True,has_touch=True)
            auto = fresh.new_page()
            auto.on('pageerror',lambda e:errors.append(str(e)))
            auto.route('https://telegram.org/js/telegram-web-app.js',
                       lambda route:route.fulfill(content_type='text/javascript',body=mock_sdk(launch(nonce='browser-auto'))))
            auto.goto(base+'/mini-app/#trends')
            expect(auto.locator('.chrome-user')).to_be_visible()
            auto.locator('.chrome-user').click()
            expect(auto.locator('[data-profile-nickname]')).to_have_text(member['username'])
            assert auto.evaluate('document.documentElement.scrollWidth<=innerWidth')
            results.append('fresh signed launch restores the bound member account')
            assert not errors, errors
            context.close();fresh.close()
        finally:
            browser.close()
    report = {'passed':True,'sdk':'synthetic, no live bot token','checks':results,'page_errors':errors,
              'limits':['Physical Telegram iOS/Android and HTTPS embedded browser need deployment verification']}
    (evidence/'results.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__ == '__main__':
    main()

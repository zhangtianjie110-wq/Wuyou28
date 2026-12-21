"""Desktop web acceptance: sign in and open every page of the site at '/'."""
import os
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from .browser_support import isolated_server
from .samples import PASSWORD, draw

PAGES = ('home', 'miss', 'cond', 'ana', 'msg', 'me')


def launch(pw):
    # Windows acceptance machines use Edge; elsewhere the bundled Chromium.
    if os.name == 'nt':
        return pw.chromium.launch(channel='msedge', headless=True)
    path = os.environ.get('W28_CHROMIUM')
    return pw.chromium.launch(headless=True, **({'executable_path': path} if path else {}))


def main():
    evidence = Path(os.environ.get('W28_OPT_EVIDENCE', Path(__file__).resolve().parents[2]/'maintenance'/'web-desktop'))/'web-desktop'
    evidence.mkdir(parents=True, exist_ok=True)
    errors = []
    with isolated_server() as (app, base), sync_playwright() as pw:
        app.state.store.save_draws([draw(n) for n in range(1, 160)])
        app.state.captchas._new_code = lambda: '6 + 2'
        browser = launch(pw)
        try:
            page = browser.new_page(viewport={'width': 1440, 'height': 900})
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.goto(base+'/')
            expect(page.locator('.capt img')).to_be_visible()
            for old in ('loader.js', 'mobile', 'telegram'):
                assert old not in page.content().lower(), old
            page.fill('#au-user', 'admin')
            page.fill('#au-pw', PASSWORD)
            page.fill('#au-cap', '8')
            page.locator('.cta').click()
            expect(page.locator('#dcard')).to_be_visible(timeout=60000)
            # R103: top menu (avatar → 我的, bell → 消息) and the sunflower avatar.
            expect(page.locator('.tn-pill a')).to_have_count(4)
            assert 'avatar.jpg' in page.evaluate("getComputedStyle(document.querySelector('.tn-c .av')).backgroundImage")
            page.locator('.tn-pill a[href="#cond"]').click()
            expect(page.locator('.tn-pill a.on')).to_have_text('条件')
            page.locator('.tn-bell').click()
            expect(page).to_have_url(base+'/#msg')
            for name in PAGES:
                page.goto(base+'/#'+name)
                page.wait_for_timeout(800)
                page.screenshot(path=str(evidence/(name+'.png')))
            # Pagers carry only the page buttons, no "共 N 页" caption.
            page.goto(base+'/#cond')
            page.wait_for_timeout(800)
            assert page.locator('.pgall').count() == 0
            page.goto(base+'/#me')
            expect(page.locator('[data-mx=nick]')).to_be_visible()
            assert 'Telegram' not in page.inner_text('body')
            # User management: an administrator grants a member 30 VIP days.
            invite = app.state.store.invite(1)
            member = app.state.store.register('vipmember', PASSWORD, invite['code'])
            page.locator('[data-mx=users]').click()
            page.locator(f'[data-ac=vip][data-id="{member["id"]}"]').click()
            page.fill('form[data-form=vip] input[name=days]', '30')
            page.locator('form[data-form=vip] button:not([type])').click()
            expect(page.get_by_text('已开通 30 天会员')).to_be_visible()
            expect(page.get_by_text('会员到期')).to_be_visible()
            page.screenshot(path=str(evidence/'users-vip.png'))
            assert app.state.store.user(member['id'])['is_vip']
        finally:
            browser.close()
    assert not errors, errors


if __name__ == '__main__':
    main()

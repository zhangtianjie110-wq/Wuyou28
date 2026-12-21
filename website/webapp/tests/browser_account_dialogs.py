"""Personal-center dialog acceptance on the disposable profile server only."""
import json
import os
import re
from pathlib import Path

from playwright.sync_api import expect, sync_playwright
from .samples import PASSWORD
from .browser_support import isolated_server


def main():
    out = Path(os.environ.get('W28_OPT_EVIDENCE','maintenance/profile-dialogs-20261110'))/'account-dialogs'
    out.mkdir(parents=True, exist_ok=True)
    with isolated_server() as (app,base),sync_playwright() as p:
        browser = p.chromium.launch(channel='msedge', headless=True)
        context = browser.new_context(viewport={'width':1440,'height':1000})
        page = context.new_page()
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        app.state.captchas._new_code=lambda:'6 + 2'
        page.goto(base+'/#login')
        expect(page.locator('[data-captcha-refresh=login] img')).to_be_visible()
        page.locator('#login-captcha').fill('8')
        page.locator('#login-username').fill('admin')
        page.locator('#login-password').fill(PASSWORD)
        page.locator('#login-form button[type="submit"]').click()
        expect(page.locator('.chrome-user')).to_be_visible()
        page.goto(base+'/#profile')
        expect(page.locator('.account-entries')).to_be_visible()
        assert page.locator('.account-entry[data-account-view="watches"]').count()==0
        assert page.locator('.account-stats,.account-state').count()==0
        dialog = page.locator('#account-dialog')
        for view, title in [('profile','编辑资料'), ('security','账号安全'),
                            ('invitations','邀请码管理'), ('users','用户管理')]:
            opener = page.locator(f'.account-edit-profile[data-account-view="{view}"]' if view=='profile' else f'.account-entry[data-account-view="{view}"]')
            opener.click()
            expect(page.get_by_role('dialog', name=title, exact=True)).to_be_visible()
            expect(page.locator('.account-unified')).to_be_visible()
            assert page.evaluate("document.activeElement.closest('#account-dialog')!==null")
            page.screenshot(path=str(out/f'{view}-desktop.png'), full_page=True)
            page.keyboard.press('Escape')
            expect(dialog).not_to_be_visible()
            expect(opener).to_be_focused()
            expect(page).to_have_url(re.compile(r'#profile$'))

        page.locator('.account-entry[data-account-view="security"]').click()
        page.locator('#account-current-password').fill('test-only-unsaved-password')
        toggle=page.locator('[data-account-password-toggle="account-current-password"]')
        toggle.click()
        expect(page.locator('#account-current-password')).to_have_attribute('type','text')
        expect(toggle).to_have_attribute('aria-pressed','true')
        page.locator('#account-new-password').fill('first-password-2026')
        page.locator('#account-confirm-password').fill('different-pass-26')
        page.locator('#account-password-form button[type="submit"]').click()
        expect(page.locator('#account-password-field-error')).to_be_visible()
        dialog.locator('[data-account-close]').first.click()
        page.locator('.account-entry[data-account-view="security"]').click()
        expect(page.locator('#account-current-password')).to_have_value('')
        expect(page.locator('#account-current-password')).to_have_attribute('type','password')
        expect(toggle).to_have_attribute('aria-label','显示当前密码')
        expect(page.locator('#account-new-password')).to_have_value('')
        expect(page.locator('#account-confirm-password')).to_have_value('')
        expect(page.locator('#account-password-field-error')).not_to_be_visible()
        # The backdrop closes without a hidden password form retaining input.
        rect = dialog.bounding_box()
        page.mouse.click(rect['x']-5, rect['y']+5)
        expect(dialog).not_to_be_visible()

        for width, height in [(375,667),(768,900),(1440,1000)]:
            page.set_viewport_size({'width':width,'height':height})
            for view in ['profile','security','invitations','users']:
                page.locator(f'.account-edit-profile[data-account-view="{view}"]' if view=='profile' else f'.account-entry[data-account-view="{view}"]').click()
                expect(dialog).to_be_visible()
                assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
                assert dialog.evaluate("el=>el.scrollWidth<=el.clientWidth")
                bounds = dialog.bounding_box()
                assert bounds['x']>=0 and bounds['y']>=0
                assert bounds['y']+bounds['height']<=height+1
                page.screenshot(path=str(out/f'{view}-{width}.png'), full_page=True)
                dialog.locator('[data-account-close]').first.click()
                expect(dialog).not_to_be_visible()

        # Refresh preserves the selected tool as a dialog, and route changes clean it up.
        page.locator('.account-entry[data-account-view="users"]').click()
        page.reload()
        expect(page.get_by_role('dialog', name='用户管理', exact=True)).to_be_visible()
        page.goto(base+'/#trends')
        expect(page.locator('#account-dialog[open]')).to_have_count(0)
        page.goto(base+'/#profile')
        expect(page.locator('.account-entries')).to_be_visible()
        expect(page.locator('#account-dialog')).not_to_be_visible()
        assert not errors, errors
        (out/'result.json').write_text(json.dumps({'passed':True,'page_errors':errors,
            'checks':['account tools open as accessible dialogs','escape, backdrop and buttons close',
                      'focus returns to opener','password inputs clear','desktop and mobile fit',
                      'refresh restores dialog','route navigation cleans up modal']},
            ensure_ascii=False, indent=2), encoding='utf-8')
        browser.close()
    print('Account dialog interaction, accessibility, cleanup and responsive checks passed.')


if __name__ == '__main__':
    main()

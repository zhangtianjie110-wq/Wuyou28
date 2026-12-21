"""Public login/registration acceptance against a disposable server and database."""
import json
import os
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from .browser_support import isolated_server
from .samples import PASSWORD, draw


def main():
    evidence = Path(os.environ.get('W28_OPT_EVIDENCE',Path(__file__).resolve().parents[2]/'maintenance'/'public-auth-20261110'))/'public-auth'
    evidence.mkdir(parents=True, exist_ok=True)
    errors, submissions, requests = [], [], []
    with isolated_server() as (app, base), sync_playwright() as pw:
        app.state.store.save_draws([draw(n) for n in range(1, 102)])
        app.state.captchas._new_code = lambda: '6 + 2'
        browser = pw.chromium.launch(channel='msedge', headless=True)
        try:
            context = browser.new_context(viewport={'width':1280, 'height':900})
            page = context.new_page()
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.on('request', lambda request: requests.append(request.url))
            page.on('request', lambda request: submissions.append(request.post_data_json)
                    if request.url.endswith('/api/register') else None)
            page.goto(base+'/#trends')
            expect(page.locator('.trends-page')).to_be_visible()
            expect(page.locator('.tr-records tr')).to_have_count(100)
            expect(page.locator('#chrome-login')).to_be_visible()
            expect(page.locator('[data-guest-page]')).to_have_count(0)
            page.evaluate('refreshVisiblePage()')
            expect(page.locator('.tr-records tr')).to_have_count(100)
            page.goto(base+'/#vip')
            expect(page.locator('.vp-plans')).to_be_visible()
            expect(page.locator('[data-vip-open]')).to_have_text('登录后开通 →')
            assert not any('/api/account' in url or '/api/vip/orders' in url for url in requests)
            page.locator('[data-vip-open]').click()
            expect(page.locator('#login-form')).to_be_visible()
            page.locator('#login-form a[href="#trends"]').click()
            expect(page.locator('.trends-page')).to_be_visible()
            page.goto(base+'/#combination-analysis')
            expect(page.locator('[data-guest-page]')).to_be_visible()
            expect(page.locator('#chrome-login')).to_be_visible()
            expect(page.locator('.chrome-user')).to_be_hidden()
            expect(page.locator('.topbar a[href="#register"]')).to_have_count(0)
            requests.clear()
            page.locator('#nav a[href="#combination-analysis"]').click()
            page.evaluate('refreshVisiblePage()')
            expect(page.locator('[data-guest-page]')).to_be_visible()
            assert not any('/api/' in url and '/api/public/' not in url for url in requests), requests
            page.screenshot(path=str(evidence/'login-entry-desktop.png'))
            page.locator('#chrome-login').click()
            expect(page.locator('#login-form')).to_be_visible()
            expect(page.locator('[data-captcha-refresh="login"] img')).to_be_visible()
            card = page.locator('.login-right').bounding_box()
            screen = page.locator('#login-screen').bounding_box()
            assert abs(card['x']+card['width']/2-screen['x']-screen['width']/2) < 2
            page.screenshot(path=str(evidence/'login-desktop.png'))
            page.locator('a[href="#register"]').click()
            expect(page.locator('#register-form')).to_be_visible()
            expect(page.locator('#register-invitation')).to_have_count(0)
            assert not page.locator('#register-referrer').evaluate('(input)=>input.required')
            # Explicit auth routes must remain available even with legacy local opt-in.
            app.state.store.put('local_auto_login', True)
            page.reload()
            expect(page.locator('#register-form')).to_be_visible()
            page.locator('#register-username').fill('auth_user')
            page.locator('#register-password').fill(PASSWORD)
            page.locator('#register-confirm').fill(PASSWORD+'x')
            password=page.locator('#register-password')
            confirmation=page.locator('#register-confirm')
            page.get_by_role('button',name='显示密码',exact=True).click()
            expect(password).to_have_attribute('type','text')
            expect(confirmation).to_have_attribute('type','password')
            page.get_by_role('button',name='显示确认密码',exact=True).click()
            expect(confirmation).to_have_attribute('type','text')
            page.get_by_role('button',name='隐藏密码',exact=True).focus()
            page.keyboard.press('Enter')
            expect(password).to_have_attribute('type','password')
            expect(confirmation).to_have_attribute('type','text')
            page.get_by_role('button',name='隐藏确认密码',exact=True).click()
            expect(confirmation).to_have_attribute('type','password')
            expect(password).to_have_value(PASSWORD)
            page.locator('#register-referrer').fill('000001')
            page.locator('#register-captcha').fill('8')
            page.get_by_role('button', name='注册并登录').click()
            expect(page.locator('#register-error')).to_have_text('两次密码不一致')
            expect(page.locator('#register-error')).to_be_focused()
            expect(page.locator('#register-username')).to_have_value('auth_user')
            assert submissions == []
            page.locator('#register-confirm').fill(PASSWORD)
            expect(page.locator('[data-captcha-refresh="register"]')).to_be_enabled()
            page.locator('#register-captcha').fill('8')
            page.locator('#register-error').evaluate('(element)=>element.textContent=""')
            page.screenshot(path=str(evidence/'register-desktop.png'))
            page.get_by_role('button', name='注册并登录').click()
            expect(page.locator('.chrome-user')).to_be_visible()
            expect(page.locator('#chrome-login')).to_be_hidden()
            assert set(submissions[0]) == {'username', 'password', 'confirm_password','captcha_id','captcha_code','referrer'}
            session = context.request.get(base+'/api/session').json()
            with app.state.store.connect() as db:
                assert db.execute('SELECT referrer_id FROM users WHERE id=?',(session['user']['id'],)).fetchone()['referrer_id']==1
            assert session['user']['role'] == 'user' and not session['user']['is_vip']
            assert context.request.get(base+'/combination/omission.html').status == 403
            assert context.request.get(base+'/api/admin/users').status == 403
            page.locator('.chrome-user').click()
            page.locator('[data-action="logout"]').click()
            expect(page.locator('.trends-page')).to_be_visible()
            assert page.evaluate('state.user === null && !state.csrf')
            page.reload()
            expect(page.locator('#chrome-login')).to_be_visible()
            assert context.request.get(base+'/api/session').status == 401
            page.goto(base+'/#combination-analysis')
            page.locator('#chrome-login').click()
            page.locator('#login-username').fill('auth_user')
            page.locator('#login-password').fill('wrong-password')
            page.get_by_role('button',name='显示登录密码',exact=True).click()
            expect(page.locator('#login-password')).to_have_attribute('type','text')
            page.get_by_role('button',name='隐藏登录密码',exact=True).click()
            expect(page.locator('[data-captcha-refresh="login"]')).to_be_enabled()
            old = page.evaluate('authCaptchas.login.id')
            page.locator('#login-captcha').fill('7')
            page.get_by_role('button', name='登录', exact=True).click()
            expect(page.locator('#login-error')).to_contain_text('验证码不正确')
            expect(page.locator('[data-captcha-refresh="login"]')).to_be_enabled()
            assert page.evaluate('authCaptchas.login.id') != old
            expect(page.locator('#login-username')).to_have_value('auth_user')
            expect(page.locator('#login-password')).to_have_value('wrong-password')
            page.route('**/api/auth/captcha?purpose=login', lambda route:route.fulfill(status=503,json={'detail':'验证码暂不可用'}))
            page.locator('[data-captcha-refresh="login"]').click()
            expect(page.locator('[data-captcha-status="login"]')).to_have_text('验证码暂不可用')
            expect(page.locator('[data-captcha-refresh="login"]')).to_have_text('点击重试')
            page.unroute('**/api/auth/captcha?purpose=login')
            page.locator('[data-captcha-refresh="login"]').click()
            expect(page.locator('[data-captcha-refresh="login"] img')).to_be_visible()
            page.locator('#login-captcha').fill('8')
            page.get_by_role('button', name='登录', exact=True).click()
            expect(page.locator('#login-error')).to_have_text('账号或密码不正确')
            expect(page.locator('#login-error')).to_be_focused()
            page.locator('#login-password').fill(PASSWORD)
            expect(page.locator('[data-captcha-refresh="login"]')).to_be_enabled()
            page.locator('#login-captcha').fill('8')
            page.locator('#login-remember').check()
            # A failed overview request must not misreport successful authentication.
            page.route('**/api/overview', lambda route: route.fulfill(status=503, json={'detail':'临时不可用'}))
            page.get_by_role('button', name='登录', exact=True).click()
            expect(page.locator('.chrome-user')).to_be_visible()
            expect(page).to_have_url(base+'/#combination-analysis')
            expect(page.locator('[data-vip-required]')).to_be_visible()
            expect(page.locator('#login-screen')).to_be_hidden()
            page.unroute('**/api/overview')
            cookie = next(item for item in context.cookies() if item['name'] == 'wuyou28_session')
            assert cookie['expires'] > 0 and cookie['httpOnly'] and cookie['sameSite'] == 'Strict'
            page.reload()
            expect(page.locator('.chrome-user')).to_be_visible()
            assert context.request.get(base+'/api/session').json()['user']['username'] == 'auth_user'
            page.locator('.chrome-user').click()
            page.locator('[data-action="logout"]').click()
            expect(page.locator('#chrome-login')).to_be_visible()
            page.set_viewport_size({'width':390, 'height':844})
            assert page.evaluate('document.documentElement.scrollWidth') == 390
            assert page.locator('#chrome-login').bounding_box()['height'] >= 44
            page.screenshot(path=str(evidence/'login-entry-mobile.png'))
            page.locator('#chrome-login').click()
            expect(page.locator('#login-form')).to_be_visible()
            assert page.evaluate('document.documentElement.scrollWidth') == 390
            page.screenshot(path=str(evidence/'login-mobile.png'))
            page.locator('a[href="#register"]').click()
            expect(page.locator('#register-form')).to_be_visible()
            assert page.evaluate('document.documentElement.scrollWidth') == 390
            page.screenshot(path=str(evidence/'register-mobile.png'))
            assert errors == [], errors
            report = {'header_login_only':True, 'public_registration':True,
                'centered_card':True,'captcha_wrong_refresh_and_retry':True,
                'optional_referrer_persisted':True,'independent_password_visibility':True,
                'guest_no_private_api_calls':True, 'guest_live_home_and_history':True,
                'guest_vip_plans_require_login_to_purchase':True, 'ordinary_account_permissions':True,
                'logout_survives_reload':True, 'remember_login':True,
                'auth_route_survives_reload':True, 'login_returns_to_requested_page':True,
                'overview_failure_preserves_login':True, 'mobile_no_overflow':True,
                'javascript_errors':errors, 'real_transactions':False}
            (evidence/'browser-results.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
            print(json.dumps(report, ensure_ascii=False))
        finally:
            browser.close()


if __name__ == '__main__':
    main()

"""Current membership browser boundaries; all state is disposable."""
from playwright.sync_api import sync_playwright,expect
from .browser_support import isolated_server
from .samples import PASSWORD,draw
from .vip_support import grant_vip
from webapp.tests.legacy_task_fixture import CombinationSettings,save_task
from .test_web_simulation import KEY


def main():
    with isolated_server() as (app,base),sync_playwright() as pw:
        app.state.store.save_draws([draw(n) for n in range(1,102)])
        app.state.captchas._new_code=lambda:'6 + 2'
        browser=pw.chromium.launch(channel='msedge',headless=True)
        try:
            context=browser.new_context(viewport={'width':1280,'height':900})
            proof=context.request.get(base+'/api/auth/captcha?purpose=register').json()['id']
            registration=context.request.post(base+'/api/register',data=dict(username='vip_browser',
                password=PASSWORD,confirm_password=PASSWORD,captcha_id=proof,captcha_code='8'))
            assert registration.ok,registration.text()
            identity=registration.json()['user']['id'];private=app.state.account_context(identity)[0]
            save_task(private,CombinationSettings(key=KEY,entry='immediate').model_dump())
            page=context.new_page();errors=[];page.on('pageerror',lambda error:errors.append(str(error)))
            page.goto(base+'/#trends');expect(page.locator('.trends-page')).to_be_visible()
            for route in ('combination-analysis','combination-backtest'):
                page.locator('#nav a[href="#'+route+'"]').click()
                expect(page.locator('[data-vip-required]')).to_be_visible()
                assert page.request.get(base+'/combination/omission.html').status==403
            grant_vip(app,identity)
            page.reload();expect(page.locator('iframe[title="条件分析"]')).to_be_visible()
            for route,title in [('combination-analysis','条件中心'),('combination-backtest','条件分析')]:
                page.locator('#nav a[href="#'+route+'"]').click()
                expect(page.locator('iframe[title="'+title+'"]')).to_be_visible()
                expect(page.locator('iframe[title="'+title+'"]')).not_to_have_attribute('aria-hidden','true')
                assert page.request.get(base+'/combination/condition-analysis.html').status==200
            assert page.request.get(base+'/combination/batch-simulation.html').status==404
            grant_vip(app,identity,expires=1)
            page.reload();expect(page.locator('[data-vip-required]')).to_be_visible()
            assert all(t['state']=='paused' for t in private.tasks())
            page.set_viewport_size({'width':390,'height':844})
            assert page.evaluate('document.documentElement.scrollWidth')==390
            admin=browser.new_context();proof=admin.request.get(base+'/api/auth/captcha').json()['id']
            assert admin.request.post(base+'/api/login',data=dict(username='admin',password=PASSWORD,captcha_id=proof,captcha_code='8')).ok
            admin_page=admin.new_page();admin_page.on('pageerror',lambda error:errors.append(str(error)))
            admin_page.goto(base+'/#tasks');expect(admin_page.locator('.trends-page')).to_be_visible()
            assert errors==[],errors
        finally:browser.close()
    print('PASS: public trends, three premium pages, expiry, stop/records, renewal, admin and mobile layout')


if __name__=='__main__':main()

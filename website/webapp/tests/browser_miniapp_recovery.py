"""Failure-injection checks for Mini App startup, retry and cookie identity."""
import json
import os
from pathlib import Path
import time
from playwright.sync_api import expect, sync_playwright
from .browser_miniapp import factory, mock_sdk
from .test_miniapp import launch
from .browser_support import isolated_server


def main():
    out=Path(os.environ['W28_OPT_EVIDENCE'])/'miniapp-recovery';out.mkdir(parents=True,exist_ok=True)
    checks=[]
    with isolated_server(factory) as (_,base),sync_playwright() as pw:
        browser=pw.chromium.launch(channel='msedge',headless=True)
        try:
            for case in ('config-stall','config-body-stall','config-503','config-invalid','sdk-failure',
                         'auth-stall','cookie-refused','identity-mismatch','disabled','sdk-stall',
                         'session-check-stall','auth-body-stall','repeat-config-failure'):
                context=browser.new_context(viewport=dict(width=390,height=844),is_mobile=True,has_touch=True)
                page=context.new_page();errors=[];counts=dict(config=0,auth=0);held=[]
                page.on('pageerror',lambda e:errors.append(str(e)))
                def sdk(route):
                    if case=='sdk-failure':route.abort()
                    elif case=='sdk-stall':held.append(route)
                    else:route.fulfill(content_type='text/javascript',body=mock_sdk(launch(nonce='recovery-'+case)))
                page.route('https://telegram.org/js/telegram-web-app.js',sdk)
                def config(route):
                    counts['config']+=1
                    if case=='repeat-config-failure':route.fulfill(status=503,json=dict(detail='isolated unavailable'))
                    elif counts['config']==1 and case=='config-stall':held.append(route)
                    elif counts['config']==1 and case=='config-503':route.fulfill(status=503,json=dict(detail='isolated failure'))
                    elif counts['config']==1 and case=='config-invalid':route.fulfill(content_type='application/json',body='{broken')
                    else:route.fulfill(json=dict(enabled=case!='disabled'))
                page.route('**/api/miniapp/config',config)
                if case=='config-body-stall':
                    # Fetch resolves headers, but json() waits for an unfinished body.
                    page.add_init_script("""const realFetch=fetch;window.fetch=(url,options)=>{
                      if(String(url)==='/api/miniapp/config')return Promise.resolve({ok:true,status:200,
                        json:()=>new Promise((resolve,reject)=>options.signal.addEventListener('abort',()=>reject(new DOMException('Aborted','AbortError')),{once:true}))});
                      return realFetch(url,options);
                    };""")
                if case=='auth-body-stall':
                    page.add_init_script("""const realFetch=fetch;window.fetch=(url,options)=>{
                      if(String(url)==='/api/miniapp/auth')return Promise.resolve({ok:true,status:200,
                        json:()=>new Promise((resolve,reject)=>options.signal.addEventListener('abort',()=>reject(new DOMException('Aborted','AbortError')),{once:true}))});
                      return realFetch(url,options);
                    };""")
                def auth(route):
                    counts['auth']+=1
                    if case=='auth-stall':held.append(route)
                    elif case in ('cookie-refused','identity-mismatch','session-check-stall'):route.fulfill(json=dict(user=dict(id=1)))
                    else:route.fulfill(status=401,json=dict(detail='isolated signed login retry'))
                page.route('**/api/miniapp/auth',auth)
                if case in ('identity-mismatch','session-check-stall'):
                    reads=[]
                    def session(route):
                        reads.append(1)
                        if len(reads)==1:route.fulfill(status=401,json=dict(detail='not signed in'))
                        elif case=='session-check-stall':held.append(route)
                        else:route.fulfill(json=dict(user=dict(id=2),csrf='isolated'))
                    page.route('**/api/session',session)
                start=time.monotonic()
                page.goto(base+'/mini-app/#trends',wait_until='domcontentloaded')
                expect(page.locator('.tr-records tr')).to_have_count(41,timeout=12000)
                elapsed=time.monotonic()-start
                assert elapsed<11.5,(case,elapsed)
                expect(page.locator('.chrome-user')).to_be_hidden()
                expect(page.locator('#chrome-login')).to_be_visible()
                if case.startswith('config-') and case!='config-body-stall':
                    assert counts['auth']==0,(case,counts)
                    page.locator('#chrome-login').click()
                    button=page.locator('.miniapp-login');expect(button).to_be_visible();button.click()
                    expect(page.locator('#login-form .form-error').last).to_contain_text('isolated signed login retry')
                    assert counts['config']==2 and counts['auth']==1,counts
                    expect(button).to_be_enabled()
                if case=='disabled':assert counts['auth']==0
                if case=='sdk-stall':assert counts['auth']==0
                if case=='repeat-config-failure':
                    page.locator('#chrome-login').click()
                    button=page.locator('.miniapp-login');expect(button).to_be_visible()
                    for _ in range(2):
                        button.click();expect(button).to_be_enabled()
                        expect(page.locator('#login-form .form-error').last).to_contain_text('小程序配置暂时无法读取')
                    assert counts['config']==3 and counts['auth']==0,counts
                if case=='cookie-refused':assert counts['auth']==1 and not context.cookies()
                if case=='identity-mismatch':
                    expect(page.locator('#toast')).to_contain_text('登录状态不一致')
                assert not errors,errors
                checks.append(dict(case=case,passed=True,startup_seconds=round(elapsed,2),requests=counts))
                for route in held:
                    try:route.fulfill(json=dict(enabled=True))
                    except Exception:pass
                page.screenshot(path=str(out/(case+'.png')))
                context.close()
        finally:browser.close()
    (out/'results.json').write_text(json.dumps(checks,indent=2),encoding='utf-8')
    print('PASS: thirteen Mini App failure/retry and identity-preservation checks')

if __name__=='__main__':main()

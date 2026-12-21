"""Stalled omission dependency recovery and main-site navigation on disposable data."""
import json
import os
from pathlib import Path

from playwright.sync_api import expect,sync_playwright
from .browser_support import isolated_server
from .samples import draw


def main():
    report={'errors':[],'writes':[],'routes':[],'rulesRequests':0,'idsRequests':0}
    with isolated_server() as (app,base),sync_playwright() as pw:
        app.state.store.put('local_auto_login',True)
        app.state.store.save_draws([draw(n) for n in range(1,102)])
        browser=pw.chromium.launch(channel='msedge',headless=True)
        try:
            page=browser.new_page(viewport={'width':1440,'height':1000})
            page.on('pageerror',lambda error:report['errors'].append(str(error)))
            page.on('request',lambda request:report['writes'].append(request.url)
                    if request.method not in ('GET','HEAD') else None)
            held=[]
            def rules(route):
                report['rulesRequests']+=1
                if report['rulesRequests']==1:held.append(route)
                else:route.continue_()
            def ids(route):
                report['idsRequests']+=1;route.continue_()
            page.route('**/static/omissions.js?*',ids)
            page.goto(base+'/#trends')
            expect(page.locator('.trends-page')).to_be_visible()
            assert report['rulesRequests']==report['idsRequests']==0
            page.locator('#nav a[href="#omissions"]').click()
            expect(page.get_by_role('heading',name='暂时无法读取')).to_be_visible(timeout=22000)
            expect(page.get_by_text('页面资源加载失败，请重新加载',exact=True)).to_be_visible()
            for route in held:route.abort()
            page.get_by_role('button',name='重新加载',exact=True).click()
            expect(page.locator('.omissions-page')).to_be_visible()
            assert report['rulesRequests']==2 and report['idsRequests']==1,report
            for width in (1440,390):
                page.set_viewport_size({'width':width,'height':1000})
                for route,selector in [('profile','.account-entries'),('vip','.vp-plans'),('omissions','.omissions-page'),('trends','.trends-page')]:
                    page.goto(base+'/#'+route)
                    expect(page.locator(selector)).to_be_visible()
                    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth'),(route,width)
                    report['routes'].append({'route':route,'width':width})
                page.goto(base+'/#profile')
                expect(page.locator('[data-flight-settings]')).to_have_count(0)
                expect(page.locator('#flight-settings-dialog,.telegram-body')).to_have_count(0)
            assert report['errors']==[] and report['writes']==[],report
        finally:browser.close()
    out=Path(os.environ.get('W28_OPT_EVIDENCE','maintenance/website-simplification-20261120'))
    out.mkdir(parents=True,exist_ok=True)
    (out/'shared-loader-browser.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print('PASS: stalled protected task resource times out and retries; loaded sibling reused; desktop/mobile main routes without retired connection UI; no writes')


if __name__=='__main__':main()

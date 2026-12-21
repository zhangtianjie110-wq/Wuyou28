"""Audit actual panels, populated tables, dialogs and viewport transitions."""
import json
from pathlib import Path
import tempfile
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright
from .browser_support import isolated_server
from .browser_condition_analysis import factory as analysis_factory
from .browser_miniapp import mock_sdk
from .samples import draw
from .test_miniapp import TOKEN, launch
from webapp.next_draw_history import ARTIFACTS, NextDrawHistory

OUT=Path('maintenance/site-audit-20261209')


def factory(root):
    app=analysis_factory(root)
    app.state.store.save_draws([draw(3507232+i) for i in range(100)])
    return app


def test_full_site_layout(tmp_path,monkeypatch):
    monkeypatch.setattr(tempfile,'tempdir',str(tmp_path))
    monkeypatch.setenv('WUYOU28_MINIAPP_BOT_TOKEN',TOKEN)
    OUT.mkdir(parents=True,exist_ok=True)
    report=dict(cases=[],issues=[],errors=[],writes=[],failed_responses=[])
    geometry="""() => {
      const visible=e=>e.getClientRects().length&&getComputedStyle(e).visibility!=='hidden';
      const box=e=>{const r=e.getBoundingClientRect();return {x:r.x,y:r.y,width:r.width,height:r.height,right:r.right,bottom:r.bottom}};
      const panels=[...document.querySelectorAll('.trends-page,.na-controls,.na-results,.omissions-page,.account-unified,.vp-plans,.filter-results-card,.records-panel,.metrics,.settings-panel,.chart-panel')].filter(visible).map(e=>({name:e.className,...box(e)}));
      const tables=[...document.querySelectorAll('table')].filter(visible).map(e=>({name:e.className,box:box(e),parent:box(e.parentElement),gutter:getComputedStyle(e.parentElement).scrollbarGutter,rows:e.tBodies[0]?.rows.length||0,
        headers:[...e.querySelectorAll('thead th')].filter(visible).map(c=>({text:c.innerText,box:box(c),background:getComputedStyle(c).backgroundColor})),
        clipped:[...e.querySelectorAll('th,tbody tr:first-child td')].filter(visible).filter(c=>c.scrollWidth>c.clientWidth+2).map(c=>({text:c.innerText,client:c.clientWidth,scroll:c.scrollWidth}))}));
      const controls=[...document.querySelectorAll('button,input:not([type=hidden]),.desktop-select-button')].filter(visible).filter(e=>!e.closest('[hidden]')).map(e=>({name:e.getAttribute('aria-label')||e.innerText||e.name,box:box(e),client:e.clientWidth,scroll:e.scrollWidth}));
      return {width:innerWidth,overflow:document.documentElement.scrollWidth>innerWidth,panels,tables,clippedControls:controls.filter(c=>c.scroll>c.client+3),outside:controls.filter(c=>c.box.x< -1||c.box.right>innerWidth+1)};
    }"""
    def inspect(page,scope,name,width,mini=False):
        data=scope.evaluate(geometry)
        entry=dict(name=name,width=width,mini=mini,**{k:v for k,v in data.items() if k!='width'})
        report['cases'].append(entry)
        if data['overflow']:report['issues'].append(dict(name=name,width=width,issue='horizontal overflow'))
        for t in data['tables']:
            if t['clipped']:report['issues'].append(dict(name=name,width=width,issue='clipped table text',details=t['clipped']))
            if name=='trends' and abs(t['box']['right']-t['parent']['right'])>1:
                report['issues'].append(dict(name=name,width=width,issue='table right edge gap',pixels=t['parent']['right']-t['box']['right']))
        for kind in ('clippedControls','outside'):
            if data[kind]:report['issues'].append(dict(name=name,width=width,issue=kind,details=data[kind]))
        if width in (1920,390):
            page.screenshot(path=str(OUT/f'{name}-{width}-{mini}.png'))
        return data

    with patch('webapp.next_draw_history.history',return_value=NextDrawHistory(ARTIFACTS)),isolated_server(factory) as (app,base),sync_playwright() as pw:
        token,_=app.state.store.create_session(1)
        browser=pw.chromium.launch(channel='msedge',headless=True)
        try:
            for width,mini in ((1920,False),(1366,False),(1024,False),(900,False),(850,False),(768,False),(767,False),(430,False),(390,False),(375,False),(320,False),(390,True)):
                context=browser.new_context(viewport=dict(width=width,height=950),has_touch=width<768)
                context.add_cookies([dict(name='wuyou28_session',value=token,url=base)])
                page=context.new_page()
                page.on('pageerror',lambda e:report['errors'].append(str(e)))
                page.on('request',lambda r:report['writes'].append(r.url) if r.method not in ('GET','HEAD') and '/api/miniapp/auth' not in r.url else None)
                page.on('response',lambda r:report['failed_responses'].append(dict(url=r.url,status=r.status)) if r.status>=400 else None)
                if mini:page.route('https://telegram.org/js/telegram-web-app.js',lambda r:r.fulfill(content_type='text/javascript',body=mock_sdk(launch(nonce='site-audit'))))
                prefix=base+('/mini-app/' if mini else '/')
                key=app.state.test_configs[0]['key']
                for route,selector in [('trends','.trends-page'),('omissions','.omissions-page'),('combination-analysis','iframe[title="条件中心"]'),('combination-backtest','iframe[title="条件分析"]'),('profile','.account-entries'),('vip','.vp-plans')]:
                    suffix=('?condition='+key+'&occurrences=100&analyze=1') if route=='combination-backtest' else ''
                    page.goto(prefix+'#'+route+suffix)
                    expect(page.locator(selector)).to_be_visible()
                    scope=page
                    if route.startswith('combination-'):
                        scope=page.frame_locator(selector).locator('body')
                        expect(scope.locator('#condition-filter-view table' if route=='combination-analysis' else '#detail-page')).to_be_visible(timeout=30000)
                    if route=='trends':expect(page.locator('tbody tr')).to_have_count(100)
                    inspect(page,scope,route,width,mini)
                    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
                    if route=='omissions':
                        page.locator('.om-card').first.click()
                        expect(page.locator('.nh-dialog')).to_have_count(0)
                    if route=='profile':
                        for view in ('profile','security','invitations','users'):
                            page.locator(f'[data-account-view="{view}"]').first.click()
                            dialog=page.locator('#account-dialog');expect(dialog).to_be_visible()
                            inspect(page,dialog,'account-'+view,width,mini)
                            rect=dialog.bounding_box()
                            if rect['x']<0 or rect['y']<0 or rect['x']+rect['width']>width+1 or rect['y']+rect['height']>951:
                                report['issues'].append(dict(name='account-'+view,width=width,issue='dialog outside viewport',rect=rect))
                            page.keyboard.press('Escape')
                # Same mounted table must recover when crossing both responsive breakpoints.
                page.goto(prefix+'#trends');expect(page.locator('tbody tr')).to_have_count(100)
                for resize in (390,1366,width):
                    page.set_viewport_size(dict(width=resize,height=950))
                    inspect(page,page,'resize-trends',resize,mini)
                context.close()
            guest=browser.new_context(viewport=dict(width=390,height=800))
            page=guest.new_page()
            for width in (1920,850,390,320):
                page.set_viewport_size(dict(width=width,height=800))
                for route in ('login','register'):
                    page.goto(base+'/#'+route)
                    expect(page.locator('#'+route+'-form')).to_be_visible()
                    inspect(page,page,route,width)
            guest.close()
        finally:browser.close()
    (OUT/'audit.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    assert not report['issues'] and not report['errors'] and not report['writes'] and not report['failed_responses'],json.dumps({k:v for k,v in report.items() if k!='cases'},ensure_ascii=False)

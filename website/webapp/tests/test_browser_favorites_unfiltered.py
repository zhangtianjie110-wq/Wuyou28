"""Favorites never inherit filters; pending ring moves and empty state stays consistent."""
import json
from pathlib import Path
from urllib.parse import parse_qs,urlparse

from playwright.sync_api import expect,sync_playwright


def test_favorites_toolbar_empty_state_and_loading_motion():
    assets=Path(__file__).parents[1]/'combination_assets'
    state=dict(ready=False,saved=True,many=False)
    urls=[];errors=[]
    row=dict(key='sum,sum:12,20',number='S35331',seq=[12,20],odds=4000,
             intervalShare=20,previousMultiple=0.1,currentMultiple=0.1)
    def route(req):
        if '/api/' not in req.request.url:
            req.fulfill(content_type='text/html',body='<button data-filter="all">全部</button><button data-filter="favorites">收藏</button><div id="condition-filter-view"></div>')
            return
        query=parse_qs(urlparse(req.request.url).query);urls.append(query)
        favorite=query['filter']==['favorites']
        items=[row] if state['ready'] and (state['saved'] if favorite else query.get('share')!=['100']) else []
        req.fulfill(content_type='application/json',body=json.dumps(dict(items=items,total=26 if state['many'] else len(items),
            counts=dict(favorites=int(state['saved'])),statisticsReady=state['ready'],currentOmissionReady=state['ready'])))
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='msedge',headless=True)
        try:
            page=browser.new_page()
            page.on('pageerror',lambda error:errors.append(str(error)))
            page.route('http://filter.test/**',route)
            page.goto('http://filter.test/')
            page.add_style_tag(path=str(assets/'condition-filter.css'))
            page.add_style_tag(path=str(assets.parent/'static/reference-buttons.css'))
            page.locator('body').evaluate("e=>e.classList.add('beach-glass')")
            page.evaluate("window.CombinationFavorites={paint(){},button(){return '<button data-favorite>☆</button>'},toggle(){window.dispatchEvent(new Event('combination-favorites-change'))}}")
            page.add_script_tag(path=str(assets/'auto-simulation.js'))
            icon=page.locator('.filter-state-icon>span')
            expect(icon).to_be_visible()
            assert icon.evaluate('e=>getComputedStyle(e).animationName')=='filter-state-spin'
            # Seek an actual browser animation to two times; its rendered transform must change.
            transforms=icon.evaluate('e=>{const a=e.getAnimations()[0];a.pause();a.currentTime=0;const first=getComputedStyle(e).transform;a.currentTime=250;return [first,getComputedStyle(e).transform]}')
            assert transforms[0]!=transforms[1]
            page.emulate_media(reduced_motion='reduce')
            assert icon.evaluate('e=>getComputedStyle(e).animationName')=='none'
            page.emulate_media(reduced_motion='no-preference')
            state['ready']=True
            page.evaluate("dispatchEvent(new Event('combination-resume'))")
            expect(page.locator('tbody [data-condition-key]')).to_have_count(1)
            expect(page.locator('.filter-card,form,input,select')).to_have_count(0)
            assert not set(urls[-1])&{'low','high','share','previous','current','multiple','window'}
            page.locator('[data-filter="favorites"]').click()
            expect(page.locator('.filter-card')).to_have_count(0)
            expect(page.locator('tbody [data-condition-key]')).to_have_count(1)
            assert not set(urls[-1])&{'low','high','share','previous','current','multiple','window'}
            state.update(saved=False,ready=False)
            page.locator('[data-favorite]').click()
            expect(page.locator('.filter-state strong')).to_have_text('暂无收藏')
            expect(page.locator('.filter-state-hint')).to_have_text('在“全部”中点击星标，即可收藏条件')
            expect(page.locator('.filter-state-icon')).to_have_count(0)
            page.evaluate("dispatchEvent(new Event('combination-resume'))")
            expect(page.locator('.filter-state strong')).to_have_text('暂无收藏')
            page.locator('[data-filter="all"]').click()
            expect(page.locator('.filter-card')).to_have_count(0)
            state['ready']=True
            expect(page.locator('.filter-footer')).to_be_hidden()
            state['many']=True
            page.evaluate("dispatchEvent(new Event('combination-resume'))")
            expect(page.locator('.filter-footer')).to_be_visible()
            expect(page.locator('#next')).to_be_enabled()
            assert not errors,errors
        finally:
            browser.close()


def test_analysis_favorite_button_persists_to_account(tmp_path,monkeypatch):
    import tempfile
    from urllib.parse import quote
    from .browser_condition_analysis import factory
    from .browser_support import isolated_server
    monkeypatch.setattr(tempfile,'tempdir',str(tmp_path))
    with isolated_server(factory) as (app,base),sync_playwright() as pw:
        browser=pw.chromium.launch(channel='msedge',headless=True)
        try:
            page=browser.new_page(viewport=dict(width=1440,height=900))
            assert page.request.get(base+'/api/session').ok
            key='sum,sum,sum:12|20|18'
            from webapp.mobile import FAVORITES
            app.state.store.put(FAVORITES,[key])
            page.goto(base+'/#combination-backtest?condition='+quote(key))
            frame=page.frame_locator('iframe[title="条件分析"]')
            button=frame.locator('#favorite-combination')
            expect(button).to_have_attribute('data-favorite',key)
            expect(button).to_be_enabled()
            assert button.locator('[aria-hidden]').count()==0
            expect(button).to_have_text('取消收藏')
            button.click()
            expect(button).to_have_text('收藏条件')
            assert key not in page.request.get(base+'/api/combination-favorites').json()['keys']
            button.click()
            expect(button).to_have_text('取消收藏')
            assert key in page.request.get(base+'/api/combination-favorites').json()['keys']
            page.reload()
            expect(button).to_have_text('取消收藏')
            for width in (1440,390,320):
                page.set_viewport_size(dict(width=width,height=900))
                expect(button).to_be_visible()
                assert frame.locator('main').evaluate('e=>e.scrollWidth<=e.clientWidth')
            frame.locator('#leg-count').select_option('1',force=True)
            expect(button).to_be_disabled()
            expect(button).not_to_have_attribute('data-favorite',key)
        finally:
            browser.close()


def test_retired_association_surface_stays_absent_while_conditions_work(tmp_path,monkeypatch):
    import tempfile
    from .browser_condition_analysis import factory
    from .browser_support import isolated_server
    from .test_retired_surface import ROOT
    monkeypatch.setattr(tempfile,'tempdir',str(tmp_path))
    errors,writes=[],[]
    with isolated_server(factory) as (_,base),sync_playwright() as pw:
        browser=pw.chromium.launch(channel='msedge',headless=True)
        try:
            for width in (1440,390,320):
                page=browser.new_page(viewport=dict(width=width,height=900))
                page.on('pageerror',lambda error:errors.append(str(error)))
                page.on('request',lambda request:writes.append(request.url) if request.method not in ('GET','HEAD') else None)
                for asset in ('number-association.css','number-association.js'):
                    response=page.request.get(base+'/static/'+asset)
                    assert response.status==404,(asset,response.status)
                for endpoint in ('/api/public/next-draw-history','/api/public/next-draw-association'):
                    response=page.request.get(base+endpoint)
                    assert response.status==404,(endpoint,response.status)
                page.goto(base+'/#combination-analysis')
                center=page.frame_locator('iframe[title="条件中心"]')
                expect(center.locator('#condition-filter-view')).to_be_visible()
                expect(center.locator('table')).to_be_visible()
                expect(page.locator('a[href*="association" i],a[href*="号码关联"]')).to_have_count(0)
                assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
                assert 'number-association' not in (ROOT/'static/app.js').read_text(encoding='utf-8')
                page.close()
        finally:
            browser.close()
    assert not errors,errors
    assert not writes,writes


def test_analysis_probability_and_pagination_use_lifetime_average(tmp_path,monkeypatch):
    import tempfile
    from copy import deepcopy
    from urllib.parse import quote
    from .browser_condition_analysis import factory,select_history
    from .browser_support import isolated_server
    monkeypatch.setattr(tempfile,'tempdir',str(tmp_path))
    out=Path('maintenance/website-number-analysis-20261211-r91/browser');out.mkdir(parents=True,exist_ok=True)
    with isolated_server(factory) as (app,base),sync_playwright() as pw:
        browser=pw.chromium.launch(channel='msedge',headless=True)
        try:
            page=browser.new_page(viewport=dict(width=1440,height=1000))
            assert page.request.get(base+'/api/session').ok
            c=app.state.test_configs[0]
            page.goto(base+'/#combination-backtest?condition='+quote(c['key']))
            f=page.frame_locator('iframe[title="条件分析"]')
            expect(f.locator('#detail-rows tr')).to_have_count(20)
            assert f.locator('.detail-table th').all_text_contents()==['序号','出现时间','内容','间隔','概率']
            for window in (50,100,500,1000,0):
                select_history(f,str(window))
                expect(f.locator('#results')).to_be_visible()
                expected=app.state.test_index.result(c,100,window=window)
                # Rendered occurrence pages are descending; average remains all-history.
                row=f.locator('#detail-rows tr').first
                gap=int(row.locator('td').nth(3).inner_text().removesuffix('期'))
                value=str(round(gap/expected['historicalAverage']*100,2)).removesuffix('.0')+'%'
                expect(row.locator('td').last).to_have_text(value)
                expect(f.locator('.detail-pagination')).to_be_visible()
            f.locator('#detail-next').click();expect(f.locator('#detail-page')).to_contain_text('2 /')
            fixture=deepcopy(app.state.test_index.result(c,100,window=0))
            fixture.update(historicalAverage=100,page=1,pages=1,recordCount=1)
            fixture['hits']=fixture['hits'][:1];fixture['hits'][0]['gap']=200
            page.route('**/occurrences.json?*',lambda route:route.fulfill(json=fixture))
            f.locator('body').evaluate("()=>window.dispatchEvent(new Event('combination-resume'))")
            expect(f.locator('#detail-rows tr td').last).to_have_text('200%')
            expect(f.locator('.detail-pagination')).to_be_hidden()
            for width in (1440,390,320):
                page.set_viewport_size(dict(width=width,height=1000))
                assert f.locator('main').evaluate('e=>e.scrollWidth<=e.clientWidth')
                assert f.locator('.detail-table :is(th,td)').evaluate_all('es=>es.every(e=>e.scrollWidth<=e.clientWidth)'),width
                f.locator('#condition-analysis-view').screenshot(path=str(out/f'condition-analysis-{width}.png'))
            fixture.update(historicalAverage=0)
            f.locator('body').evaluate("()=>window.dispatchEvent(new Event('combination-resume'))")
            expect(f.locator('#detail-rows tr td').last).to_have_text('—')
        finally:browser.close()


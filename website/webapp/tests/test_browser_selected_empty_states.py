"""Chosen empty states and lifetime chart reference on isolated data."""
from pathlib import Path
import tempfile
from urllib.parse import quote

from playwright.sync_api import expect,sync_playwright

from .browser_support import isolated_server
from .browser_tail_conditions import factory
from .browser_condition_analysis import factory as analysis_factory,select_history

OUT=Path('maintenance/website-number-analysis-20261211-r91/browser/empty-states')


def test_selected_empty_states_preserve_refresh_and_distinguish_filtered_favorites(tmp_path,monkeypatch):
    monkeypatch.setattr(tempfile,'tempdir',str(tmp_path));OUT.mkdir(parents=True,exist_ok=True)
    with isolated_server(factory) as (_,base),sync_playwright() as pw:
        browser=pw.chromium.launch(channel='msedge',headless=True)
        try:
            for width,mini in ((1440,False),(390,False),(320,True)):
                context=browser.new_context(viewport=dict(width=width,height=960),has_touch=width<768)
                assert context.request.get(base+'/api/session').ok
                if mini:context.add_init_script("document.addEventListener('DOMContentLoaded',()=>document.documentElement.setAttribute('data-miniapp','1'),{once:true})")
                page=context.new_page();errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
                state=dict(pending=True,favorites=0)
                def respond(route):
                    data=route.fetch().json()
                    route.fulfill(json=dict(data,items=[],total=0,counts=dict(data.get('counts',{}),favorites=state['favorites']),statisticsReady=not state['pending'],currentOmissionReady=not state['pending'],historyReady=True,historicalOnly=False))
                page.route('**/api/auto-simulation/filter?**',respond)
                page.goto(base+'/#combination-analysis')
                f=page.frame_locator('iframe[title="条件中心"]');view=f.locator('#condition-filter-view')
                expect(view.locator('.filter-state strong')).to_have_text('统计数据更新中')
                expect(view.locator('.filter-state-icon')).to_be_visible()
                expect(view.locator('.filter-state-hint')).to_have_text('正在整理统计结果，请稍候')
                view.locator('.filter-state').evaluate('e=>window.savedState=e')
                page.wait_for_timeout(1200)
                assert view.locator('.filter-state').evaluate('e=>e===window.savedState')
                view.locator('.filter-results-card').screenshot(path=str(OUT/f'updating-{width}.png'))
                state['pending']=False
                f.locator('[data-filter="favorites"]').click()
                expect(view.locator('.filter-state strong')).to_have_text('暂无收藏')
                expect(view.locator('.filter-state-hint')).to_have_text('在“全部”中点击星标，即可收藏条件')
                expect(view.locator('.filter-state-icon')).to_have_count(0)
                assert view.locator('tbody button,tbody a').count()==0
                expect(view.locator('#page-info')).to_have_text('0 / 0')
                expect(view.locator('#prev')).to_be_disabled();expect(view.locator('#next')).to_be_disabled()
                geometry=view.locator('.filter-state').evaluate('e=>{const a=e.getBoundingClientRect(),b=e.closest("table").getBoundingClientRect();return {offset:Math.abs(a.x+a.width/2-b.x-b.width/2),height:e.closest("td").getBoundingClientRect().height,overflow:document.documentElement.scrollWidth>innerWidth}}')
                assert geometry['offset']<2 and geometry['height']>=139 and not geometry['overflow'],geometry
                view.locator('.filter-results-card').screenshot(path=str(OUT/f'favorites-{width}.png'))
                state['favorites']=1
                view.evaluate("()=>window.dispatchEvent(new Event('combination-resume'))")
                expect(view.locator('tbody')).to_have_text('没有符合条件的结果')
                assert not errors,errors
                context.close()
        finally:browser.close()


def test_analysis_average_and_line_ignore_recent_dropdown_and_page(tmp_path,monkeypatch):
    monkeypatch.setattr(tempfile,'tempdir',str(tmp_path));OUT.mkdir(parents=True,exist_ok=True)
    with isolated_server(analysis_factory) as (app,base),sync_playwright() as pw:
        browser=pw.chromium.launch(channel='msedge',headless=True)
        try:
            context=browser.new_context(viewport=dict(width=1440,height=1000))
            assert context.request.get(base+'/api/session').ok
            page=context.new_page();page.goto(base+'/#combination-backtest?condition='+quote(app.state.test_configs[0]['key']))
            f=page.frame_locator('iframe[title="条件分析"]')
            expected=app.state.test_index.result(app.state.test_configs[0],0)['historicalAverage']
            for window in (50,100,500,1000,0):
                select_history(f,str(window))
                expect(f.locator('#results')).to_be_visible()
                expect(f.locator('#metrics .metric strong').nth(2)).to_have_text(str(int(expected))+'期')
                expect(f.locator('.average-line')).to_have_attribute('data-value',str(expected))
                expect(f.locator('#status')).to_have_text('')
            f.locator('#detail-next').click();expect(f.locator('#detail-page')).to_contain_text('2 /')
            expect(f.locator('.average-line')).to_have_attribute('data-value',str(expected))
            f.locator('#condition-analysis-view').screenshot(path=str(OUT/'analysis-all-history.png'))
            context.close()
        finally:browser.close()

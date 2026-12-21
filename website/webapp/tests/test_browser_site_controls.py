"""The selected pagination remains centered and dropdowns scroll at every width."""
from pathlib import Path
import json
import tempfile
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

from .browser_support import isolated_server
from .browser_condition_analysis import factory
from .browser_miniapp import mock_sdk
from .test_miniapp import TOKEN, launch
from webapp.next_draw_history import ARTIFACTS, NextDrawHistory


def table_header(table,width):
    width=table.evaluate('()=>innerWidth')
    cells=table.locator('thead th:visible')
    assert cells.count()>1
    for i in range(cells.count()):
        cell=cells.nth(i)
        style=cell.evaluate("e=>{const s=getComputedStyle(e);return {background:s.backgroundColor,color:s.color,height:e.getBoundingClientRect().height,image:s.backgroundImage}}")
        assert style['background']=='rgb(240, 243, 247)' and style['color']=='rgb(52, 75, 104)',style
        assert 40<=style['height']<=60,style
        if i<cells.count()-1:assert 'rgb(204, 215, 229)' in style['image'],style


def centered(group, panel):
    g, p = group.bounding_box(), panel.bounding_box()
    assert abs(g['x']+g['width']/2-p['x']-p['width']/2)<1, (g,p)
    buttons=group.locator('button')
    assert buttons.all_text_contents()==['上一页','下一页']
    status=group.locator('.site-page-status')
    assert status.evaluate('e=>getComputedStyle(e).backgroundColor')=='rgb(37, 99, 235)'
    assert status.evaluate('e=>getComputedStyle(e).color')=='rgb(255, 255, 255)'
    parts=[buttons.first.bounding_box(),status.bounding_box(),buttons.last.bounding_box()]
    assert abs(parts[0]['x']+parts[0]['width']-parts[1]['x']-1)<1
    assert abs(parts[1]['x']+parts[1]['width']-parts[2]['x']-1)<1
    assert buttons.first.evaluate('e=>parseFloat(getComputedStyle(e).borderTopLeftRadius)')==4
    assert buttons.last.evaluate('e=>parseFloat(getComputedStyle(e).borderTopRightRadius)')==4
    assert group.evaluate('e=>e.scrollWidth<=e.clientWidth')


def test_shared_pagination_scrollbars_and_home_width(tmp_path,monkeypatch):
    monkeypatch.setattr(tempfile,'tempdir',str(tmp_path))
    monkeypatch.setenv('WUYOU28_MINIAPP_BOT_TOKEN',TOKEN)
    out=Path('maintenance/site-controls-20261209')
    out.mkdir(parents=True,exist_ok=True)
    checks,errors,writes=[],[],[]
    with patch('webapp.next_draw_history.history',return_value=NextDrawHistory(ARTIFACTS)),isolated_server(factory) as (app,base),sync_playwright() as pw:
        token,_=app.state.store.create_session(1)
        browser=pw.chromium.launch(channel='msedge',headless=True)
        try:
            for width,mini in ((1440,False),(1024,False),(768,False),(390,False),(320,False),(390,True)):
                context=browser.new_context(viewport=dict(width=width,height=950),has_touch=width<768)
                context.add_cookies([dict(name='wuyou28_session',value=token,url=base)])
                page=context.new_page()
                page.on('pageerror',lambda error:errors.append(str(error)))
                page.on('request',lambda r:writes.append(r.url) if r.method not in ('GET','HEAD') and '/api/miniapp/auth' not in r.url else None)
                if mini:
                    page.route('https://telegram.org/js/telegram-web-app.js',lambda r:r.fulfill(content_type='text/javascript',body=mock_sdk(launch(nonce='site-controls'))))
                prefix=base+('/mini-app/' if mini else '/')
                page.goto(prefix+'#trends')
                home=page.locator('.trends-page');expect(home).to_be_visible()
                expect(page.locator('.dh-equation')).to_be_visible()
                page.evaluate('DrawHeader.tick(188)')
                header=page.locator('#draw-header')
                columns=[header.locator(s).bounding_box() for s in ('.dh-issue','#dh-content','.dh-countdown')]
                centers=[b['y']+b['height']/2 for b in columns]
                assert max(centers)-min(centers)<1,(width,columns)
                assert columns[0]['x']+columns[0]['width']<=columns[1]['x']+1
                assert columns[1]['x']+columns[1]['width']<=columns[2]['x']+1
                assert header.locator('#dh-content').evaluate("e=>['borderLeftWidth','borderRightWidth'].every(k=>getComputedStyle(e)[k]==='1px')")
                assert header.locator('.dh-equation').evaluate("e=>e.scrollWidth<=e.clientWidth")
                assert header.locator('.dh-equation span').first.evaluate("e=>getComputedStyle(e).backgroundColor==='rgba(0, 0, 0, 0)'"),width
                if width>=900:
                    brand=page.locator('.mobile-header-brand').bounding_box()
                    assert abs(brand['y']+brand['height']/2-centers[0])<1,(brand,columns)
                home_box=home.bounding_box()
                table_header(home.locator('table'),width)
                if width in (1440,390):page.screenshot(path=str(out/f'home-{width}-{mini}.png'))
                page.goto(prefix+'#combination-analysis')
                center=page.frame_locator('iframe[title="条件中心"]')
                view=center.locator('#condition-filter-view')
                expect(view.locator('.site-pagination')).to_be_hidden()
                table_header(view.locator('table'),width)

                key=app.state.test_configs[0]['key']
                page.goto(prefix+'#combination-backtest?condition='+key+'&occurrences=100&analyze=1')
                analysis=page.frame_locator('iframe[title="条件分析"]')
                expect(analysis.locator('#detail-page')).to_have_text('1 / 5',timeout=30000)
                table_header(analysis.locator('.detail-table'),width)
                group=analysis.locator('.site-pagination')
                centered(group,analysis.locator('.records-panel'))
                expect(analysis.locator('#detail-prev')).to_be_disabled()
                first=analysis.locator('#detail-rows tr').first.inner_text()
                analysis.locator('#detail-next').click()
                expect(analysis.locator('#detail-page')).to_have_text('2 / 5')
                assert analysis.locator('#detail-rows tr').first.inner_text()!=first
                analysis.locator('#detail-prev').click()
                expect(analysis.locator('#detail-page')).to_have_text('1 / 5')
                centered(group,analysis.locator('.records-panel'))
                if width in (1440,390):
                    group.scroll_into_view_if_needed()
                    page.screenshot(path=str(out/f'pagination-{width}-{mini}.png'))
                assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
                assert analysis.locator('html').evaluate('e=>e.scrollWidth<=innerWidth')
                scrollbar_width=page.evaluate('innerWidth-document.documentElement.clientWidth')
                checks.append(dict(width=width,mini=mini,home_width=home_box['width'],scrollbar_width=scrollbar_width,pagination=True,draw_header_three_columns=True))
                context.close()
        finally:browser.close()
    assert not errors and not writes,(errors,writes)
    (out/'browser-results.json').write_text(json.dumps(dict(checks=checks,errors=errors,writes=writes),ensure_ascii=False,indent=2),encoding='utf-8')


def test_history_pagination_and_site_navigation(tmp_path,monkeypatch):
    monkeypatch.setattr(tempfile,'tempdir',str(tmp_path))
    monkeypatch.setenv('W28_OPT_EVIDENCE',str(Path('maintenance/site-controls-20261209/materials').absolute()))
    from . import browser_site_materials
    browser_site_materials.main()


def test_draw_waiting_states_and_countdown(tmp_path,monkeypatch):
    monkeypatch.setattr(tempfile,'tempdir',str(tmp_path))
    from . import browser_draw_header
    browser_draw_header.main()

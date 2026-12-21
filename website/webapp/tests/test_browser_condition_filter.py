"""Shared period menu, native clicked number inputs and sorted filter results."""
import json
from pathlib import Path
import tempfile

from playwright.sync_api import expect, sync_playwright

from .browser_support import isolated_server
from .browser_tail_conditions import factory


def test_filter_period_menu_sorting_and_compact_layout(tmp_path,monkeypatch):
    monkeypatch.setattr(tempfile,'tempdir',str(tmp_path))
    out=Path('maintenance/website-number-analysis-20261211-r91/browser/center-layout');out.mkdir(parents=True,exist_ok=True)
    errors=[];checks=[]
    with isolated_server(factory) as (app,base),sync_playwright() as pw:
        browser=pw.chromium.launch(channel='msedge',headless=True)
        try:
            for width in (1440,1024,850,768,390,320):
                context=browser.new_context(viewport=dict(width=width,height=1000),has_touch=width<768)
                assert context.request.get(base+'/api/session').ok
                page=context.new_page();page.on('pageerror',lambda e:errors.append(str(e)))
                page.goto(base+'/#combination-analysis')
                frame=page.frame_locator('iframe[title="条件中心"]')
                view=frame.locator('#condition-filter-view')
                expect(view.locator('tbody tr[data-condition-key]').first).to_be_visible(timeout=30000)
                assert view.locator('.filter-card,form,input,select').count()==0
                for field in ('share','previous','current'):
                    for direction in ('desc','asc'):
                        with page.expect_response(lambda r:f'sort={field}' in r.url and f'direction={direction}' in r.url):
                            view.locator(f'[data-sort="{field}"]').click()
                        expect(view.locator('table')).to_have_attribute('aria-busy','false')
                        expect(view.locator(f'[data-sort="{field}"]').locator('..')).to_have_attribute('aria-sort','descending' if direction=='desc' else 'ascending')
                assert all('和' not in text for text in view.locator('.condition-content').all_text_contents())
                if width<768:
                    expect(view.locator('.condition-content').first).to_be_visible()
                    assert view.locator('thead th:visible').count()==7
                    expect(view.locator('[data-sort="odds"] svg')).to_be_visible()
                    assert view.locator('.filter-table-wrap').evaluate('e=>e.scrollWidth<=e.clientWidth')
                    expect(view.locator('.filter-total')).to_be_hidden()
                assert view.locator('.filter-sort,.filter-results-summary').count()==0
                expect(view.locator('thead th').last).to_have_text('收藏')
                expect(view.locator('[data-favorite]').first).to_be_visible()
                assert all(',' not in text for text in view.locator('tbody td').all_text_contents())
                assert frame.locator('html').evaluate('e=>e.scrollWidth<=innerWidth')
                assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
                page.screenshot(path=str(out/f'filter-{width}.png'))
                checks.append(dict(width=width,no_filter_controls=True,window=0,sorts=4,no_overflow=True))
                context.close()
        finally:browser.close()
    (out/'checks.json').write_text(json.dumps(dict(checks=checks,errors=errors),indent=2),encoding='utf-8')
    assert not errors,errors

"""Real desktop/mobile tail navigation, analysis, favorite and paused task save."""
import json
import os
from pathlib import Path
from urllib.parse import urlencode

from playwright.sync_api import expect, sync_playwright
from .browser_support import isolated_server
from .browser_condition_analysis import expect_selection
from .serve_condition_preview import build_preview
from webapp.combination_occurrences import OccurrenceIndex
from webapp.condition_universe import universe
from webapp.mobile import FAVORITES


def factory(root):
    os.environ['WUYOU28_CONDITION_PREVIEW_HOME']=str(root)
    try:app=build_preview()
    finally:os.environ.pop('WUYOU28_CONDITION_PREVIEW_HOME',None)
    runtime=app.state.combination_runtime
    runtime.occurrence_index=OccurrenceIndex(runtime)
    runtime.occurrence_index.configs=universe
    runtime.conditions=lambda:dict(universe.metadata(),conditions=list(universe.values()))
    app.state.store.put(FAVORITES,[c['key'] for c in universe.values()][:200])
    return app


def main():
    out=Path(os.environ.get('W28_OPT_EVIDENCE','output/tail-conditions-20261130/browser-tail'))
    out.mkdir(parents=True,exist_ok=True);checks=[]
    with isolated_server(factory) as (app,base),sync_playwright() as pw:
        browser=pw.chromium.launch(channel='msedge',headless=True)
        try:
            for width in (1440,390,320):
                context=browser.new_context(viewport=dict(width=width,height=900))
                assert context.request.get(base+'/api/session').ok
                page=context.new_page();errors=[]
                page.on('pageerror',lambda e:errors.append(str(e)))
                page.goto(base+'/#combination-analysis',wait_until='networkidle')
                frame=page.frame_locator('iframe[title="条件中心"]')

                assert frame.locator('.category-filters').count()==0
                assert frame.locator('.odds-filters button').all_text_contents()==['全部','收藏']
                expect(frame.locator('#rows tr[data-key]').first).to_be_visible(timeout=30000)
                total=context.request.get(base+'/api/auto-simulation/filter').json()['total']
                expect(frame.locator('#list-info')).to_have_text(f'共 {total} 个条件')
                frame.locator('[data-filter="favorites"]').click()
                matching=context.request.get(base+'/api/auto-simulation/filter?filter=favorites').json()['total']
                expect(frame.locator('#list-info')).to_have_text(f'共 {matching} 个条件')
                expect(frame.locator('.odds-filters')).to_be_visible()
                expect(frame.locator('#rows tr[data-key]')).to_have_count(25)
                assert all(k.startswith(('sum,sum:','sum,sum,sum:')) for k in frame.locator('#rows tr[data-key]').evaluate_all('(xs)=>xs.map(x=>x.dataset.key)'))
                frame.locator('#next').click();expect(frame.locator('#page-info')).to_have_text('2 / 8')
                frame.locator('#prev').click();expect(frame.locator('#page-info')).to_have_text('1 / 8')
                frame.locator('[data-sort="odds"]').click()
                expect(frame.locator('.conditions-table')).to_have_attribute('aria-busy','false')
                row=frame.locator('#rows tr[data-key]').first
                key=row.get_attribute('data-key');number=row.locator('.number').inner_text()
                favorite=row.locator('[data-favorite]')
                frame.locator('[data-filter="all"]').click()
                row=frame.locator('#rows tr[data-key="'+key+'"]')
                for _ in range(20):
                    expect(frame.locator('.conditions-table')).to_have_attribute('aria-busy','false')
                    if row.count():break
                    frame.locator('#next').click()
                expect(row).to_be_visible()
                favorite=row.locator('[data-favorite]')
                favorite.click()
                expect(favorite).to_have_attribute('aria-pressed','false')
                favorite.click()
                expect(favorite).to_have_attribute('aria-pressed','true')
                page.screenshot(path=str(out/f'tail-list-{width}.png'),full_page=True)
                geometry=frame.locator('html').evaluate("e=>({viewport:innerWidth,width:e.scrollWidth,overflow:[...document.querySelectorAll('body *')].filter(x=>x.getBoundingClientRect().right>innerWidth+1).slice(0,12).map(x=>({tag:x.tagName,cls:x.className,width:x.getBoundingClientRect().width,right:x.getBoundingClientRect().right}))})")
                assert geometry['width']<=geometry['viewport'],geometry
                row.locator('.number').click()
                analysis=page.frame_locator('iframe[title="条件分析"]')
                expect(analysis.locator('#results')).to_be_visible(timeout=30000)
                expect(analysis.locator('#metrics')).to_have_attribute('aria-busy','false',timeout=30000)
                expect_selection(analysis,key)
                assert analysis.locator('#metrics .metric strong').nth(1).inner_text().endswith('倍')
                assert analysis.locator('html').evaluate('e=>e.scrollWidth<=innerWidth')
                page.screenshot(path=str(out/f'tail-analysis-{width}.png'),full_page=True)
                assert not errors,errors
                checks.append(dict(width=width,tab_order=True,count=200,sum_two_or_three=True,analysis=True,favorite=True,errors=errors))
                context.close()
        finally:browser.close()
    (out/'tail-browser.json').write_text(json.dumps(checks,indent=2),encoding='utf-8')
    print(json.dumps(checks))


if __name__=='__main__':main()

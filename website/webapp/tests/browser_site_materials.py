"""Whole-site material/navigation regression on disposable accounts and archives."""
import json
import os
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright
from .browser_support import isolated_server
from .browser_condition_analysis import factory
from webapp.next_draw_history import ARTIFACTS, NextDrawHistory


def main():
    out = Path(os.environ.get('W28_OPT_EVIDENCE', 'output/playwright/site-audit-r55'))
    out.mkdir(parents=True, exist_ok=True)
    report = dict(routes=[], histories=[], transitions=[], errors=[], writes=[], failed_responses=[])
    # Read the sealed genuine history. The condition archive and login account
    # use a disposable fixture; neither production databases nor clients run.
    archive = NextDrawHistory(ARTIFACTS)
    with patch('webapp.next_draw_history.history', return_value=archive), isolated_server(factory) as (app, base), sync_playwright() as pw:
        token, _ = app.state.store.create_session(1)
        browser = pw.chromium.launch(channel='msedge', headless=True)
        try:
            context = browser.new_context(viewport=dict(width=1440, height=900))
            context.add_cookies([dict(name='wuyou28_session', value=token, url=base)])
            page = context.new_page()
            page.on('pageerror', lambda e: report['errors'].append(str(e)))
            page.on('request', lambda r: report['writes'].append(r.url) if r.method not in ('GET', 'HEAD') else None)
            page.on('response', lambda r: report['failed_responses'].append(dict(url=r.url, status=r.status)) if r.status >= 400 else None)
            routes = [('trends', '.trends-page'), ('omissions', '.omissions-page'),
                      ('combination-analysis', 'iframe[title="条件中心"]'),
                      ('combination-backtest', 'iframe[title="条件分析"]'),
                      ('profile', '.account-entries'), ('vip', '.vp-plans')]
            for width in (1440, 1024, 768, 390, 320, 1440):
                page.set_viewport_size(dict(width=width, height=900))
                for route, selector in routes:
                    page.goto(base + '/#' + route)
                    expect(page.locator(selector)).to_be_visible()
                    frame = None
                    if route.startswith('combination-'):
                        frame = page.frame_locator(selector)
                        expect(frame.locator('.filters' if route.endswith('analysis') else '.settings-panel').first).to_be_visible()
                        if route.endswith('analysis'):
                            expect(frame.locator('#condition-filter-view .filter-results-card')).to_be_visible()
                        else:
                            expect(frame.locator('#metrics')).to_have_attribute('aria-busy', 'false')
                    page.wait_for_function("[...document.querySelectorAll('iframe')].every(f=>!f.inert||!f.beachMaterials||f.beachMaterials.hidden)")
                    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth'), (route, width)
                    # Check before screenshots can wait out a legacy fade.
                    navigation = page.locator('#nav a.active')
                    expect(navigation).to_have_count(0 if route in ('profile', 'vip') else 1)
                    assert page.locator('#nav a').evaluate_all("es=>es.every(e=>getComputedStyle(e).transitionDuration==='0s')"), (route, width, 'navigation fade')
                    if route not in ('profile', 'vip'):
                        assert navigation.evaluate("e=>getComputedStyle(e).color==='rgb(255, 255, 255)'"), (route, width, 'active contrast')
                    if frame:
                        assert frame.locator('html').evaluate('e=>e.scrollWidth<=innerWidth'), (route, width, 'frame overflow')
                    material = page.evaluate("""() => ({
                        background:getComputedStyle(document.body,'::before').backgroundImage,
                        layers:[...document.querySelectorAll('.beach-frame-materials')].filter(e=>!e.hidden).length,
                        toolbar:[...document.querySelectorAll('.cb-page-navigation')].find(e=>e.getClientRects().length)?.getBoundingClientRect().toJSON()
                    })""")
                    assert material['background'] != 'none', (route, width)
                    assert material['layers'] <= (1 if frame and width >= 768 else 0), (route, width, material)
                    if width in (1440, 390):
                        page.screenshot(path=str(out / f'after-{route}-{width}.png'))
                    report['routes'].append(dict(route=route, width=width, **material))

                page.goto(base + '/#omissions')
                expect(page.locator('.om-card')).to_have_count(28)
                for family, count in (('tail', 10), ('sum', 28)):
                    page.locator(f'[data-category="{family}"]').click()
                    expect(page.locator('.om-card')).to_have_count(count)
                    opener = page.locator('.om-card').first
                    opener.click()
                    expect(page.locator('.nh-dialog')).to_have_count(0)
                    report['histories'].append(dict(family=family,width=width,static_cards=True,passed=True))

            # A same-task rapid navigation must never leave the old material
            # visible even before the iframe's next animation frame runs.
            page.goto(base + '/#combination-analysis')
            expect(page.frame_locator('iframe[title="条件中心"]').locator('#condition-filter-view .filter-results-card')).to_be_visible()
            page.wait_for_function("document.querySelector('iframe[title=\"条件中心\"]').beachMaterials?.hidden===false")
            for route in ('omissions', 'trends', 'combination-backtest', 'combination-analysis') * 3:
                state = page.evaluate("""route=>{
                    CombinationPages.hide();
                    const hidden=[...document.querySelectorAll('.beach-frame-materials')].every(e=>e.hidden);
                    location.hash=route;return hidden;
                }""", route)
                assert state, route
                expect(page.locator(dict(routes)[route])).to_be_visible()
                report['transitions'].append(dict(route=route, synchronous_hide=state))
            page.goto(base + '/#omissions')
            expect(page.locator('.omissions-page')).to_be_visible()
            page.go_back()
            expect(page.locator('iframe[title="条件中心"]')).to_be_visible()
            page.go_forward()
            expect(page.locator('.omissions-page')).to_be_visible()
            page.evaluate('CombinationPages.reset()')
            expect(page.locator('.beach-frame-materials')).to_have_count(0)
            expect(page.locator('.combination-frame')).to_have_count(0)
            assert report['errors'] == report['writes'] == report['failed_responses'] == [], report
        finally:
            browser.close()
    (out / 'site-materials-browser.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(f"PASS: {len(report['routes'])} route/viewport checks, {len(report['histories'])} 100-row history dialogs, rapid transitions, back/forward and material cleanup; no JavaScript errors or writes")


if __name__ == '__main__':
    main()

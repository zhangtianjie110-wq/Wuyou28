"""Merged condition filter bar keeps one active choice and resets its query."""
import json
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from .browser_support import isolated_server
from .browser_tail_conditions import factory


def test_merged_condition_filter_bar(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, 'tempdir', str(tmp_path))
    out = Path('maintenance/website-number-analysis-20261211-r91/browser/center-tabs')
    out.mkdir(parents=True, exist_ok=True)
    reports, errors, writes = [], [], []
    with isolated_server(factory) as (app, base), sync_playwright() as pw:
        browser = pw.chromium.launch(channel='msedge', headless=True)
        try:
            for width, mini in ((1440, False), (390, False), (320, False), (390, True), (320, True)):
                context = browser.new_context(viewport=dict(width=width, height=1000), has_touch=width < 768)
                assert context.request.get(base + '/api/session').ok
                if mini:
                    context.add_init_script("document.addEventListener('DOMContentLoaded',()=>document.documentElement.setAttribute('data-miniapp','1'),{once:true})")
                page = context.new_page()
                page.on('pageerror', lambda e: errors.append(str(e)))
                page.goto(base + '/#combination-analysis')
                page.on('request', lambda r: writes.append(r.url) if r.method not in ('GET', 'HEAD') else None)
                frame = page.frame_locator('iframe[title="条件中心"]')

                bar = frame.locator('.odds-filters')
                expect(frame.locator('#rows tr[data-key]').first).to_be_visible(timeout=30000)
                count=context.request.get(base+'/api/auto-simulation/filter?filter=all').json()['total']
                expect(frame.locator('#list-info')).to_have_text(f'共 {count} 个条件')
                expect(frame.locator('.category-filters')).to_have_count(0)
                expect(frame.locator('main > .filters')).to_have_count(1)
                assert bar.locator('button').all_text_contents() == ['全部', '收藏']
                assert bar.evaluate('e=>e===e.parentElement.firstElementChild')
                expect(bar.locator('[aria-pressed="true"]')).to_have_count(1)
                page.screenshot(path=str(out / f'filters-{width}-{"mini" if mini else "web"}.png'))

                bar.locator('[data-filter="favorites"]').click()
                saved=context.request.get(base+'/api/auto-simulation/filter?filter=favorites').json()['total']
                expect(frame.locator('#list-info')).to_have_text(f'共 {saved} 个条件')
                expect(bar.locator('[aria-pressed="true"]')).to_have_text('收藏')
                bar.locator('[data-filter="all"]').click()
                expect(frame.locator('#list-info')).to_have_text(f'共 {count} 个条件')
                expect(bar.locator('[aria-pressed="true"]')).to_have_text('全部')
                expect(frame.locator('[data-odds-band]')).to_have_count(0)
                expect(frame.locator('[data-pick-kind]')).to_have_count(0)
                headers=frame.locator('.conditions-table thead th').all_inner_texts()
                assert headers==['编号','内容','赔率','占比','上次','当前','收藏'], headers
                assert all('和' not in text for text in frame.locator('.condition-content').all_text_contents())
                geometry = frame.locator('html').evaluate('e=>({width:e.scrollWidth,viewport:innerWidth})')
                assert geometry['width'] <= geometry['viewport'], geometry
                assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
                reports.append(dict(width=width, mini=mini, order=True, exclusive=True, favorites=True, all=True, removed_controls=True, odds_after_content=True, no_overflow=True))
                context.close()
        finally:
            browser.close()
    (out / 'results.json').write_text(json.dumps(dict(checks=reports, errors=errors, writes=writes), ensure_ascii=False, indent=2), encoding='utf-8')
    assert not errors, errors
    assert not writes, writes

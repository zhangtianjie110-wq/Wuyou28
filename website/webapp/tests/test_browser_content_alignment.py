"""Every full-page route shares the main content's horizontal boundaries."""
import json
import os
from pathlib import Path
import tempfile
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

from .browser_condition_analysis import factory
from .browser_support import isolated_server
from webapp.next_draw_history import ARTIFACTS, NextDrawHistory


def test_content_boundaries(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, 'tempdir', str(tmp_path))
    out = Path(os.environ.get('W28_OPT_EVIDENCE', 'maintenance/site-content-alignment-20261206'))
    out.mkdir(parents=True, exist_ok=True)
    report, errors = [], []
    routes = [('trends', '.trends-page'), ('omissions', '.om-grid'),
              ('combination-analysis', 'iframe[title="条件中心"]'),
              ('combination-backtest', 'iframe[title="条件分析"]'),
              ('combination-simulation', 'iframe[title="条件中心"]'),
              ('profile', '.account-centered'), ('vip', '.vip-preview')]
    archive = NextDrawHistory(ARTIFACTS)
    with patch('webapp.next_draw_history.history', return_value=archive), isolated_server(factory) as (app, base), sync_playwright() as pw:
        token, _ = app.state.store.create_session(1)
        browser = pw.chromium.launch(channel='msedge', headless=True)
        try:
            context = browser.new_context(viewport=dict(width=1440, height=1000))
            context.add_cookies([dict(name='wuyou28_session', value=token, url=base)])
            page = context.new_page()
            page.on('pageerror', lambda error: errors.append(str(error)))
            for width in (1920, 1440, 1024, 768, 390, 320):
                page.set_viewport_size(dict(width=width, height=1000))
                for route, selector in routes:
                    page.goto(base + '/#' + route)
                    content = page.locator(selector)
                    expect(content).to_be_visible()
                    geometry = content.evaluate('''element => {
                        const rect = node => {const b=node.getBoundingClientRect();return {left:b.left,right:b.right,width:b.width};};
                        const main=document.querySelector('#main'),style=getComputedStyle(main);
                        const outer=main.getBoundingClientRect();
                        return {content:rect(element),draw:document.querySelector('#draw-header .draw-header-inner')?rect(document.querySelector('#draw-header .draw-header-inner')):null,
                          expected:{left:outer.left+parseFloat(style.paddingLeft),right:outer.right-parseFloat(style.paddingRight)},overflow:document.documentElement.scrollWidth>innerWidth};
                    }''')
                    report.append(dict(width=width, route=route, **geometry))
                    if width in (1440, 390):
                        page.screenshot(path=str(out / f'{route}-{width}.png'))
        finally:
            browser.close()
    (out / 'boundaries.json').write_text(json.dumps(dict(routes=report, errors=errors), ensure_ascii=False, indent=2), encoding='utf-8')
    assert not errors, errors
    references = {row['width']: row['expected'] for row in report if row['route']=='trends'}
    failures = [row for row in report if row['overflow'] or any(abs(row['expected'][edge]-references[row['width']][edge])>1 for edge in ('left','right'))
                or (row['route']!='trends' and any(abs(row['content'][edge]-row['expected'][edge])>1 for edge in ('left','right')))
                or (row['route']=='trends' and any(abs(row['content'][edge]-row['expected'][edge])>1 for edge in ('left','right')))]
    assert not failures, failures

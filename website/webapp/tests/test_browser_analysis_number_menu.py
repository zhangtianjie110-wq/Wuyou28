"""Exercise manual sum analysis and recent sample selection at desktop/phone widths."""
import json
from pathlib import Path
import tempfile
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect, sync_playwright

from .browser_condition_analysis import factory
from .browser_support import isolated_server


def test_analysis_custom_number_selectors(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, 'tempdir', str(tmp_path))
    out=Path('maintenance/analysis-number-menu-20261209')
    out.mkdir(parents=True, exist_ok=True)
    checks, errors=[], []
    with isolated_server(factory) as (app, base), sync_playwright() as pw:
        browser=pw.chromium.launch(channel='msedge', headless=True)
        try:
            for width in (1440,1024,850,768,390,320):
                context=browser.new_context(viewport=dict(width=width,height=900),has_touch=width<768)
                assert context.request.get(base+'/api/session').ok
                page=context.new_page()
                page.on('pageerror',lambda error:errors.append(str(error)))
                requests=[]
                page.on('request',lambda request:requests.append(request.url) if 'occurrences.json?' in request.url else None)
                page.goto(base+'/#combination-backtest')
                frame=page.frame_locator('iframe[title="条件分析"]')
                selects=[frame.locator(f'#number-{i}') for i in (1,2,3)]
                for select in selects:
                    expect(select.locator('option')).to_have_count(28)
                expect(frame.locator('#analyze-button')).to_have_text('统计组合')
                expect(frame.locator('#condition')).to_have_count(0)
                expect(frame.locator('#history option')).to_have_count(6)
                for legs in (1,2,3):
                    frame.locator('#leg-count').select_option(str(legs),force=True)
                    expect(frame.locator('label:visible select[id^="number-"]')).to_have_count(legs)
                    for select in selects[:legs]:select.select_option('00',force=True)
                    frame.locator('#history').select_option('50',force=True)
                    frame.locator('#analyze-button').click()
                    expect(frame.locator('#results')).to_be_visible()
                    assert frame.locator('#metrics .metric>span').all_text_contents()==['出现次数','赔率','平均间隔','最大间隔']
                    controls=frame.locator('.number-field:visible .desktop-select-button,#analyze-button').evaluate_all('es=>es.map(e=>{const r=e.getBoundingClientRect();return {y:r.y,h:r.height};})')
                    desktop=frame.locator('html').evaluate("()=>matchMedia('(min-width:768px)').matches")
                    assert all(c['h']==(34 if desktop else 44) for c in controls), (width,controls)
                    assert controls[-1]['y']==controls[-2]['y'], (width,controls)
                    key=','.join(['sum']*legs)+':'+ '|'.join(['0']*legs)
                    expected=app.state.test_index.request(key,50,window=50,compact=True)
                    expect(frame.locator('#metrics .metric strong').first).to_have_text(str(expected['total'])+'次')
                    assert any(parse_qs(urlsplit(url).query).get('key')==[key] and
                               parse_qs(urlsplit(url).query).get('window')==['50'] for url in requests)
                    # Labels sit directly before their controls, on the same line.
                    for label in frame.locator('.number-field:visible').all():
                        name=label.locator('span').first.bounding_box()
                        control=label.locator('.desktop-select-button').bounding_box()
                        assert name['x']+name['width']<=control['x']+1
                        assert abs(name['y']+name['height']/2-control['y']-control['height']/2)<=3
                    assert not page.evaluate('document.documentElement.scrollWidth>innerWidth')
                    assert not frame.locator('main').evaluate('e=>e.scrollWidth>e.clientWidth')
                    page.screenshot(path=str(out/f'{legs}-leg-{width}.png'))
                frame.locator('#history').select_option('0',force=True)
                frame.locator('#analyze-button').click()
                expect(frame.locator('#results')).to_be_visible()
                assert any(parse_qs(urlsplit(url).query).get('window')==['0'] for url in requests)
                page.reload()
                expect(frame.locator('#leg-count')).to_have_value('3')
                expect(frame.locator('#history')).to_have_value('0')
                expect(frame.locator('#number-1')).to_have_value('00')
                checks.append(dict(width=width,legs=[1,2,3],windows=[50,0],inline_labels=True,no_overflow=True))
                context.close()
        finally:
            browser.close()
    assert not errors,errors
    (out/'results.json').write_text(json.dumps(dict(checks=checks,errors=errors),ensure_ascii=False,indent=2),encoding='utf-8')

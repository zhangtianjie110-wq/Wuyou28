"""Average-based blue gradients keep their bands and use compact plot margins."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile

from playwright.sync_api import expect, sync_playwright

from .browser_condition_analysis import factory, select_history
from .browser_support import isolated_server


def test_analysis_blue_chart_bands_and_plot_width(tmp_path,monkeypatch):
    monkeypatch.setattr(tempfile,'tempdir',str(tmp_path))
    out=Path('maintenance/chart-current-original-20261206')
    out.mkdir(parents=True,exist_ok=True)
    gaps=[0,999,1000,1999,2000,2999,3000,3999,4000,4999,5000,5999,6000,12000]
    expected=[0,0,1,1,2,2,3,3,4,4,5,5,6,6]
    errors,checks=[],[]
    with isolated_server(factory) as (app,base),sync_playwright() as pw:
        browser=pw.chromium.launch(channel='msedge',headless=True)
        try:
            for width,mini in ((1440,False),(748,False),(390,False),(320,True)):
                context=browser.new_context(viewport=dict(width=width,height=950),has_touch=width<768)
                assert context.request.get(base+'/api/session').ok
                if mini:
                    context.add_init_script("document.addEventListener('DOMContentLoaded',()=>document.documentElement.setAttribute('data-miniapp','1'),{once:true})")
                page=context.new_page();page.on('pageerror',lambda e:errors.append(str(e)))
                reference=[1000]
                def respond(route):
                    data=route.fetch().json()
                    data['chartHits']=[dict(deepcopy(data['hits'][0]),index=i+1,gap=gap) for i,gap in enumerate(gaps)]
                    data['current']=6500
                    o=data['observation']
                    o['sum']=None if reference[0] is None else reference[0]*o['intervals']
                    data['historicalAverage']=reference[0]
                    # Selected-window statistics cannot override the lifetime mean.
                    data['average']=999999
                    route.fulfill(json=data)
                page.route('**/occurrences.json?*',respond)
                page.goto(base+'/#combination-backtest')
                frame=page.frame_locator('iframe[title="条件分析"]')
                bars=frame.locator('.gap-bar')
                expect(bars).to_have_count(15)
                fills=bars.evaluate_all("bars=>bars.map(b=>b.getAttribute('fill'))")
                assert fills==[f'url(#gap-blue-{level})' for level in expected]+['none']
                assert all('#gap-blue-' in fill for fill in frame.locator('.gap-bar:not(.current-bar)').evaluate_all('bars=>bars.map(b=>getComputedStyle(b).fill)'))
                expect(frame.locator('.readout-gap')).to_have_css('color','rgb(29, 78, 216)')
                expect(frame.locator('.current-bar')).to_have_attribute('fill','none')
                expect(frame.locator('.current-bar')).to_have_attribute('stroke','#F59E0B')
                expect(frame.locator('.current-bar')).to_have_attribute('stroke-dasharray','4 3')
                expect(frame.locator('.current-bar')).to_have_css('filter','none')
                expect(frame.locator('.chart-crosshair')).to_have_attribute('visibility','hidden')
                expect(frame.locator('linearGradient')).to_have_count(7)
                # Higher bands are darker, and every gradient fades toward its base.
                tops=frame.locator('linearGradient stop:first-child').evaluate_all("stops=>stops.map(s=>s.getAttribute('stop-color'))")
                luminance=lambda color:sum(int(color[i:i+2],16)*weight for i,weight in ((1,.2126),(3,.7152),(5,.0722)))
                assert all(luminance(a)>luminance(b) for a,b in zip(tops,tops[1:]))
                bottoms=frame.locator('linearGradient stop:last-child').evaluate_all("stops=>stops.map(s=>s.getAttribute('stop-color'))")
                assert all(luminance(bottom)>luminance(top) for top,bottom in zip(tops,bottoms))
                geometry=frame.locator('#gap-chart').evaluate('''e=>{
                    const svg=e.querySelector('svg'),line=svg.querySelector('.gap-grid');
                    return {width:e.clientWidth,left:Number(line.getAttribute('x1')),right:e.clientWidth-Number(line.getAttribute('x2')),
                        labelsInside:[...svg.querySelectorAll('.gap-axis-label,.gap-axis-unit')].every(n=>n.getBBox().x>=0),
                        barsInside:[...svg.querySelectorAll('.gap-bar')].every(n=>Number(n.getAttribute('x'))>=0&&Number(n.getAttribute('x'))+Number(n.getAttribute('width'))<=e.clientWidth)};
                }''')
                assert geometry['left']==(24 if geometry['width']<500 else 32)
                assert geometry['right']==8 and geometry['labelsInside'] and geometry['barsInside']
                chart=frame.locator('#gap-chart')
                chart.focus();chart.press('Home')
                expect(frame.locator('.gap-readout > *')).to_have_count(3)
                expect(frame.locator('.readout-identity')).to_have_text('第 1 次出现')
                expect(frame.locator('.readout-gap')).to_have_text('0期')
                expect(frame.locator('.readout-time')).to_have_css('white-space','nowrap')
                assert frame.locator('.gap-heading h2,.gap-heading .chart-legend,.readout-ratio').count()==0
                heading_boxes=[frame.locator(selector).bounding_box() for selector in ('.readout-identity','.readout-gap','.readout-time')]
                assert heading_boxes[0]['x']+heading_boxes[0]['width']<=heading_boxes[1]['x']
                assert heading_boxes[1]['x']+heading_boxes[1]['width']<=heading_boxes[2]['x']
                assert max(box['y']+box['height']/2 for box in heading_boxes)-min(box['y']+box['height']/2 for box in heading_boxes)<2
                expect(bars.first).to_have_class('gap-bar selected-data')
                assert bars.first.get_attribute('fill')==fills[0]
                expect(bars.first).to_have_css('filter','brightness(0.9)')
                expect(frame.locator('.chart-crosshair')).to_have_attribute('visibility','visible')
                chart.press('End');chart.press('Escape')
                expect(frame.locator('.readout-identity')).to_have_text('当前遗漏')
                expect(frame.locator('.readout-gap')).to_have_text('6500期')
                expect(frame.locator('.chart-crosshair')).to_have_attribute('visibility','hidden')
                page.evaluate('ServiceNotice.reset()')
                frame.locator('.chart-panel').screenshot(path=str(out/f'chart-{width}.png'))
                assert not frame.locator('main').evaluate('e=>e.scrollWidth>e.clientWidth')
                # Changing the sample reference must recolor, without changing the gaps.
                reference[0]=2000
                select_history(frame,'500')
                expect(frame.locator('.gap-bar').nth(2)).to_have_attribute('fill','url(#gap-blue-0)')
                expect(frame.locator('.gap-bar').last).to_have_attribute('fill','none')
                for unavailable in (None,0):
                    reference[0]=unavailable
                    page.reload()
                    expect(bars).to_have_count(15)
                    assert frame.locator('.gap-bar:not(.current-bar)').evaluate_all("bars=>bars.every(b=>b.getAttribute('fill')==='url(#gap-blue-0)')")
                    expect(frame.locator('.current-bar')).to_have_attribute('fill','none')
                checks.append(dict(width=width,mini=mini,band_boundaries=True,mean_changes=True,missing_and_zero_mean=True,hover_keeps_gradient=True,geometry=geometry))
                context.close()
        finally:
            browser.close()
    assert not errors,errors
    (out/'results.json').write_text(json.dumps(dict(checks=checks,errors=errors),ensure_ascii=False,indent=2),encoding='utf-8')

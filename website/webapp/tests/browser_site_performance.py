"""Read-only performance probes on a disposable whole-site fixture."""
import json
import os
from pathlib import Path
from statistics import median
from time import perf_counter
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright
from .browser_support import isolated_server
from .browser_condition_analysis import factory
from webapp.next_draw_history import ARTIFACTS, NextDrawHistory


def main():
    out = Path(os.environ.get('W28_OPT_EVIDENCE', 'output/playwright/performance-r56'))
    out.mkdir(parents=True, exist_ok=True)
    phase = os.environ.get('W28_PERF_PHASE', 'after')
    report = dict(phase=phase, routes=[], errors=[], writes=[], assets=[])
    started = perf_counter()
    archive = NextDrawHistory(ARTIFACTS)
    report['history_index_ms'] = round((perf_counter()-started)*1000, 2)
    report['history_rows'] = len(archive.values)
    started = perf_counter()
    archive.summary()
    report['history_summary_ms'] = round((perf_counter()-started)*1000, 2)
    # Cached summaries are intentionally invalidated once per newly drawn issue.
    archive._summary = None
    started = perf_counter()
    archive.summary()
    report['history_resummary_ms'] = round((perf_counter()-started)*1000, 2)
    with patch('webapp.next_draw_history.history', return_value=archive), isolated_server(factory) as (app, base), sync_playwright() as pw:
        token, _ = app.state.store.create_session(1)
        browser = pw.chromium.launch(channel='msedge', headless=True)
        try:
            # Measure the current source as-is. Each cold route gets a clean
            # browser context; its warm sample is an in-app route switch in
            # that same context. No historical bundle or screenshot is used.
            probe_routes = [('trends', '.trends-page'), ('omissions', '.om-grid'),
                            ('combination-analysis', 'iframe[title="条件中心"]'),
                            ('combination-backtest', 'iframe[title="条件分析"]'),
                            ('profile', '.account-centered'), ('vip', '.vp-one')]
            for width in (1440, 390):
                for route, selector in probe_routes:
                    for sample in range(3):
                        context = browser.new_context(viewport=dict(width=width, height=900))
                        context.add_cookies([dict(name='wuyou28_session', value=token, url=base)])
                        page = context.new_page()
                        api_responses = []
                        def record_response(response):
                            path=response.url.split('?',1)[0]
                            if '/api/' not in path and not path.endswith(('/conditions.json','/occurrences.json')):
                                return
                            timing=response.request.timing
                            start=timing.get('requestStart',-1);first=timing.get('responseStart',-1)
                            api_responses.append(dict(path=path,status=response.status,
                                ttfb_ms=round(first-start,2) if start>=0 and first>=start else None))
                        page.on('response', record_response)
                        page.on('pageerror', lambda e: report['errors'].append(str(e)))
                        started = perf_counter()
                        page.goto(base + '/#' + route, wait_until='domcontentloaded')
                        expect(page.locator(selector)).to_be_visible(timeout=30000)
                        frame = page.frame_locator(selector) if selector.startswith('iframe') else None
                        if route == 'combination-analysis':
                            expect(frame.locator('#condition-filter-view table')).to_be_visible(timeout=30000)
                        elif route == 'combination-backtest':
                            expect(frame.locator('#metrics')).to_have_attribute('aria-busy', 'false', timeout=30000)
                        cold_ms = round((perf_counter() - started) * 1000, 2)
                        cold_resources = []
                        for child_frame in page.frames:
                            cold_resources.extend(child_frame.evaluate("""() => performance.getEntriesByType('resource')
                      .filter(e => /\\/api\\/|conditions\\.json$|occurrences\\.json$/.test(new URL(e.name).pathname))
                      .map(e => ({path:new URL(e.name).pathname, start_ms:Math.round(e.startTime*100)/100,
                        duration_ms:Math.round(e.duration*100)/100,
                        ttfb_ms:e.responseStart?Math.round((e.responseStart-e.requestStart)*100)/100:null,
                        transfer:e.transferSize,encoded:e.encodedBodySize}))"""))
                        page.evaluate("location.hash='#trends'")
                        expect(page.locator('.trends-page')).to_be_visible(timeout=30000)
                        api_before = len(api_responses)
                        started = perf_counter()
                        page.evaluate("location.hash=" + json.dumps('#' + route))
                        expect(page.locator(selector)).to_be_visible(timeout=30000)
                        if route == 'combination-analysis':
                            expect(frame.locator('#condition-filter-view table')).to_be_visible(timeout=30000)
                        elif route == 'combination-backtest':
                            expect(frame.locator('#metrics')).to_have_attribute('aria-busy', 'false', timeout=30000)
                        warm_ms = round((perf_counter() - started) * 1000, 2)
                        report['routes'].append(dict(width=width, route=route, cold_ready_ms=cold_ms,
                            warm_route_ms=warm_ms, cold_api_resources=cold_resources,
                            cold_api_responses=api_responses[:api_before or len(api_responses)],
                            warm_api_responses=api_responses[api_before:], sample=sample+1))
                        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
                        context.close()
            for width in (1440, 390):
                context = browser.new_context(viewport=dict(width=width, height=900))
                context.add_cookies([dict(name='wuyou28_session', value=token, url=base)])
                page = context.new_page()
                trend_reads=[]
                page.on('request',lambda r:trend_reads.append(r.url) if '/api/trend-orders?' in r.url or '/api/public/trends?' in r.url else None)
                page.on('pageerror', lambda e: report['errors'].append(str(e)))
                page.on('request', lambda r: report['writes'].append(r.url) if r.method not in ('GET', 'HEAD') else None)
                routes = [('trends', '.trends-page'), ('omissions', '.om-grid'),
                          ('combination-analysis', 'iframe[title="条件中心"]'),
                          ('combination-backtest', 'iframe[title="条件分析"]'),
                          ('profile', '.account-centered'), ('vip', '.vp-one')]
                for route, selector in routes:
                    started = perf_counter()
                    page.goto(base + '/#' + route)
                    expect(page.locator(selector)).to_be_visible()
                    if route=='trends':
                        assert len(trend_reads)==1 and '/api/trend-orders?limit=' in trend_reads[0],trend_reads
                        report.setdefault('homepage_reads',[]).append(dict(width=width,requests=len(trend_reads)))
                        page.evaluate('document.fonts.ready')
                    if route.startswith('combination-'):
                        frame = page.frame_locator(selector)
                        if route.endswith('analysis'):
                            expect(frame.locator('#condition-filter-view table')).to_be_visible()
                        else:
                            expect(frame.locator('#metrics')).to_have_attribute('aria-busy', 'false')
                    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                    report['routes'].append(dict(width=width, route=route, ready_ms=round((perf_counter()-started)*1000, 2),
                        resources=page.evaluate("performance.getEntriesByType('resource').map(e=>({name:new URL(e.name).pathname,transfer:e.transferSize,encoded:e.encodedBodySize,decoded:e.decodedBodySize}))")))
                # The same unchanged draw should survive every countdown tick.
                result = page.evaluate("""async () => {
                    const target=document.querySelector('#dh-content'), observer=new MutationObserver(()=>{});
                    observer.observe(target,{subtree:true,childList:true});
                    const node=target.firstElementChild, start=performance.now();
                    for(let i=0;i<100;i++)DrawHeader.tick(100-i);
                    const ms=performance.now()-start, mutations=observer.takeRecords().length;
                    observer.disconnect();
                    return {width:innerWidth,ticks:100,ms,mutations,same_node:node===target.firstElementChild};
                }""")
                report.setdefault('countdown', []).append(result)
                if phase == 'after':
                    assert result['mutations'] == 0 and result['same_node'], result
                # Private frame polls must stop when its route is hidden.
                page.goto(base + '/#combination-analysis')
                expect(page.frame_locator('iframe[title="条件中心"]').locator('#condition-filter-view table')).to_be_visible()
                page.evaluate("location.hash='#omissions'")
                expect(page.locator('.omissions-page')).to_be_visible()
                report.setdefault('hidden_frames', []).append(page.evaluate("""() => [...document.querySelectorAll('iframe')].map(f=>({hidden:f.inert,materials_hidden:!f.beachMaterials||f.beachMaterials.hidden}))"""))
                context.close()
            # Data must start while its optional script is still downloading.
            context=browser.new_context()
            context.add_cookies([dict(name='wuyou28_session',value=token,url=base)])
            page=context.new_page();held=[]
            page.on('pageerror',lambda e:report['errors'].append(str(e)))
            page.route('**/static/omissions.js?*',lambda route:held.append(route))
            with page.expect_request('**/static/omissions.js?*'),page.expect_response('**/api/public/omissions'):
                page.goto(base+'/#omissions',wait_until='domcontentloaded')
            page.wait_for_function("() => performance.getEntriesByType('resource').some(e=>e.name.includes('/api/public/omissions'))")
            for route in held:route.continue_()
            expect(page.locator('.omissions-page')).to_be_visible()
            context.close()
            report['omissions_data_parallel_with_script']=True

            context=browser.new_context()
            context.add_cookies([dict(name='wuyou28_session',value=token,url=base)])
            page=context.new_page();fallback_reads=[]
            page.on('pageerror',lambda e:report['errors'].append(str(e)))
            page.on('request',lambda r:fallback_reads.append(r.url) if '/api/trend-orders?' in r.url or '/api/public/trends?' in r.url else None)
            page.route('**/api/trend-orders?*',lambda route:route.fulfill(status=503,content_type='application/json',body='{"detail":"unavailable"}'))
            page.goto(base+'/#trends')
            expect(page.locator('.trends-page')).to_be_visible()
            assert len(fallback_reads)==2 and '/api/public/trends?' in fallback_reads[1],fallback_reads
            report['homepage_fallback_keeps_draws']=True
            context.close()

            # A synthetic invoice exercises the standalone checkout. Holding
            # session response must not delay the independently authorized GET.
            from .test_payments import Chain
            app.state.payments.reader=Chain()
            invoice=app.state.payments.create(1,0,'usdt')
            context=browser.new_context()
            context.add_cookies([dict(name='wuyou28_session',value=token,url=base)])
            page=context.new_page();held=[]
            page.on('pageerror',lambda e:report['errors'].append(str(e)))
            page.on('request',lambda r:report['writes'].append(r.url) if r.method not in ('GET','HEAD') else None)
            page.route('**/api/session',lambda route:held.append(route))
            with page.expect_response('**/api/vip/orders/'+invoice['id']):
                page.goto(base+invoice['checkout_url'],wait_until='domcontentloaded')
            for route in held:route.continue_()
            expect(page.locator('[data-content]')).to_be_visible()
            expect(page.locator('[data-status]')).to_have_text('等待付款')
            page.wait_for_function("() => document.querySelector('[data-qr]').complete&&document.querySelector('[data-qr]').naturalWidth>0")
            assert page.locator('[data-amount]').inner_text()=='4 USDT'
            for width in (1440,390):
                page.set_viewport_size(dict(width=width,height=900))
                assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
            context.close()
            report['checkout_parallel_reads_and_qr']=True
            # HTTP clients decode gzip, so use Content-Length for wire bytes.
            for name in ('app.js', 'draw-header.js', 'account.js', 'site.css', 'site.js'):
                url = base+'/static/'+name
                plain = pw.request.new_context(extra_http_headers={'Accept-Encoding':'identity'})
                zipped = pw.request.new_context(extra_http_headers={'Accept-Encoding':'gzip'})
                a, b = plain.get(url), zipped.get(url)
                assert a.ok and b.ok and a.body() == b.body()
                report['assets'].append(dict(name=name, decoded=len(a.body()), wire=int(b.headers['content-length']), encoding=b.headers.get('content-encoding','identity')))
                plain.dispose(); zipped.dispose()
        finally:
            browser.close()
    assert not report['errors'] and not report['writes'], report
    if report['routes']:
        summaries=[]
        for width in (1440,390):
            for route,_ in probe_routes:
                rows=[row for row in report['routes'] if row['width']==width and row['route']==route and 'cold_ready_ms' in row]
                api_path={'trends':'/api/trend-orders','omissions':'/api/public/omissions',
                    'combination-analysis':'/api/auto-simulation/filter',
                    'combination-backtest':'/combination/occurrences.json',
                    'profile':'/api/account','vip':'/api/vip'}[route]
                api_ttfb=[resource['ttfb_ms'] for row in rows for resource in row['cold_api_resources']
                    if api_path in resource['path'] and resource.get('ttfb_ms') is not None]
                summaries.append(dict(width=width,route=route,samples=len(rows),
                    cold_ready_ms_median=round(median(row['cold_ready_ms'] for row in rows),2),
                    warm_route_ms_median=round(median(row['warm_route_ms'] for row in rows),2),
                    first_data_api_path=api_path,cold_api_ttfb_ms_median=round(median(api_ttfb),2) if api_ttfb else None))
        report['route_summary']=summaries
    (out / (phase+'.json')).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({k:v for k,v in report.items() if k!='routes'}, ensure_ascii=False))


if __name__ == '__main__':
    main()

"""Focused cancellation, request-count and retained-frame browser regression."""
from pathlib import Path
import argparse,json,os,sys

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from playwright.sync_api import expect,sync_playwright
from webapp.tests.browser_support import isolated_server


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--output',default=str(
        Path(os.environ.get('W28_OPT_EVIDENCE',ROOT/'output/playwright'))/'analysis-paging.json'))
    parser.add_argument('--baseline-js');args=parser.parse_args()
    os.environ['W28_OPT_EVIDENCE']=str(Path(args.output).absolute().parent)
    from webapp.tests.browser_condition_analysis import factory,select_history
    result={}
    with isolated_server(factory) as (app,base),sync_playwright() as pw:
        browser=pw.chromium.launch(channel='msedge',headless=True)
        try:
            page=browser.new_page(viewport=dict(width=1440,height=900));requests=[];errors=[];failed=[];writes=[]
            page.on('request',lambda r:(requests.append(r.url),writes.append(r.url) if r.method not in ('GET','HEAD') else None))
            page.on('requestfailed',lambda r:failed.append(r.url))
            page.on('pageerror',lambda e:errors.append(str(e)))
            if args.baseline_js:
                assets=ROOT/'webapp/combination_assets'
                raw=b'\n;\n'.join([(assets/n).read_bytes() for n in ('roll-rules.js','combination-ids.js','condition-analysis-core.js')]+[Path(args.baseline_js).read_bytes()])
                page.route('**/condition-analysis.js?*',lambda r:r.fulfill(body=raw,content_type='application/javascript'))
            page.goto(base+'/#combination-backtest?condition='+app.state.test_configs[0]['key'])
            page.locator('#nav a[href="#combination-backtest"]').click()
            frame=page.frame_locator('iframe[title="条件分析"]')
            expect(frame.locator('#results')).to_be_visible()
            expect(frame.locator('#results')).not_to_have_attribute('aria-busy','true')
            frame.locator('body').evaluate("()=>{window.activationEvents=[];for(const name of ['combination-suspend','combination-resume'])window.addEventListener(name,()=>window.activationEvents.push(name));}")
            with page.expect_response('**/api/account'):
                page.evaluate("window.dispatchEvent(new HashChangeEvent('hashchange'))")
            page.wait_for_timeout(100)
            assert frame.locator('body').evaluate('()=>window.activationEvents.length')==0,'same-page account recheck hid/resumed the document'
            before=sum('/api/combination-favorites' in u for u in requests)
            select_history(frame,'500')
            expect(frame.locator('#detail-page')).to_have_text('1 / 25')
            result['favorites_requests_per_sample_change']=sum('/api/combination-favorites' in u for u in requests)-before
            held=[]
            page.route('**/occurrences.json?*',lambda r:held.append(r) if 'page=2' in r.request.url else r.continue_())
            frame.locator('#detail-next').click()
            expect(frame.locator('#detail-next')).to_be_disabled()
            page.wait_for_timeout(150);assert len(held)==1
            select_history(frame,'100')
            expect(frame.locator('#detail-page')).to_have_text('1 / 5')
            stale=app.state.test_index.compact_result(app.state.test_configs[0],500,2)
            held[0].fulfill(json=stale)
            page.wait_for_timeout(200)
            result['stale_page_ignored']=frame.locator('#detail-page').inner_text()=='1 / 5'
            result['stale_page_aborted']=any('page=2' in u for u in failed)
            page.unroute('**/occurrences.json?*')
            if not args.baseline_js:
                assert result['favorites_requests_per_sample_change']==0,result
                assert result['stale_page_ignored'] and result['stale_page_aborted'],result
                # A failed page preserves the previous rows, allows retry, and
                # keeps the error visible instead of overwriting it in finally.
                page.route('**/occurrences.json?*',lambda r:r.fulfill(status=503,json=dict(detail='分页读取失败')) if 'page=2' in r.request.url else r.continue_())
                frame.locator('#detail-next').click()
                expect(frame.locator('#detail-page')).to_have_text('分页读取失败')
                expect(frame.locator('#detail-next')).to_be_enabled()
                page.unroute('**/occurrences.json?*')
                frame.locator('#detail-next').click()
                expect(frame.locator('#detail-page')).to_have_text('2 / 5')
                result['failure_retry']=True
                # Hiding a retained frame terminates an in-flight page request.
                held=[]
                page.route('**/occurrences.json?*',lambda r:held.append(r) if 'page=3' in r.request.url else r.continue_())
                frame.locator('#detail-next').click();page.wait_for_timeout(100);assert held
                page.locator('#nav a[href="#trends"]').click()
                page.wait_for_timeout(150)
                assert any('page=3' in u for u in failed)
                count=len(requests);page.wait_for_timeout(500)
                result['hidden_analysis_requests']=sum('/occurrences.json?' in u for u in requests[count:])
                assert result['hidden_analysis_requests']==0
                held[0].abort();page.unroute('**/occurrences.json?*')
                for _ in range(12):
                    page.locator('#nav a[href="#combination-backtest"]').click()
                    expect(frame.locator('#results')).not_to_have_attribute('aria-busy','true')
                    page.locator('#nav a[href="#trends"]').click()
                assert page.locator('iframe[title="条件分析"]').count()==1
                result['retained_frame_cycles']=12
                result['analysis_frames']=1
                result['errors']=errors;result['writes']=writes
                assert not errors and not writes
        finally:browser.close()
    Path(args.output).parent.mkdir(parents=True,exist_ok=True)
    Path(args.output).write_text(json.dumps(result,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
    print(json.dumps(result,ensure_ascii=False))


if __name__=='__main__':main()

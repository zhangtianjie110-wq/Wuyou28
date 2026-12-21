"""Regression: navigation, applied criteria, refresh/recovery and phone numbers."""
import tempfile

from playwright.sync_api import expect, sync_playwright

from .browser_support import isolated_server
from .browser_tail_conditions import factory
from .browser_miniapp import mock_sdk
from .test_miniapp import TOKEN, launch


def test_filter_navigation_refresh_recovery_and_mobile_numbers(tmp_path,monkeypatch):
    monkeypatch.setattr(tempfile,'tempdir',str(tmp_path))
    monkeypatch.setenv('WUYOU28_MINIAPP_BOT_TOKEN',TOKEN)
    with isolated_server(factory) as (_,base),sync_playwright() as pw:
        browser=pw.chromium.launch(channel='msedge',headless=True)
        try:
            for width,mini in ((1440,False),(390,False),(390,True)):
                context=browser.new_context(viewport=dict(width=width,height=960),has_touch=width<768)
                assert context.request.get(base+'/api/session').ok
                page=context.new_page()
                if mini:
                    page.route('https://telegram.org/js/telegram-web-app.js',lambda route:route.fulfill(content_type='text/javascript',body=mock_sdk(launch(nonce='filter-recovery'))))
                page.goto(base+('/mini-app/' if mini else '/')+'#combination-analysis')
                f=page.frame_locator('iframe[title="条件中心"]')
                view=f.locator('#condition-filter-view')
                row=view.locator('tbody tr[data-condition-key]').first
                expect(row).to_be_visible(timeout=30000)
                if width==1440:
                    page.wait_for_function("document.querySelector('iframe[title=\"条件中心\"]').beachMaterials?.hidden===false")
                    page.evaluate('()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))')
                    page.evaluate('''()=>{
                        window.scrollWrites=[];
                        window.scrollObserver=new MutationObserver(records=>window.scrollWrites.push(...records));
                        scrollObserver.observe(document.querySelector('.beach-frame-materials'),{subtree:true,attributes:true,attributeFilter:['style']});
                        scrollObserver.observe(document.querySelector('iframe[title="条件中心"]').contentDocument.documentElement,{attributes:true,attributeFilter:['style']});
                    }''')
                    page.evaluate('''async()=>{
                        for(let i=1;i<=12;i++){
                            window.scrollTo(0,(i%4)*200);
                            await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
                        }
                    }''')
                    assert page.evaluate('window.scrollWrites.length')==0
                    page.evaluate('window.scrollObserver.disconnect()')
                cells=row.locator('td').all_text_contents()
                assert '.' not in cells[3]
                assert '.' in cells[4] and '.' in cells[5]
                assert all(',' not in cell for cell in cells)
                assert len(cells)==7
                if width<768:
                    assert row.locator('td').nth(2).evaluate('e=>getComputedStyle(e).whiteSpace')=='nowrap'
                    assert view.locator('.filter-table-wrap').evaluate('e=>e.scrollWidth<=e.clientWidth')
                    expect(row.locator('.condition-content')).to_be_visible()
                    assert f.locator('html').evaluate('e=>e.scrollWidth<=innerWidth')
                    if mini:expect(page.locator('html')).to_have_attribute('data-miniapp','1')
                star=row.locator('[data-favorite]')
                expect(star).to_be_visible()
                expect(star).to_be_enabled()
                key=star.get_attribute('data-favorite')
                saved=star.get_attribute('aria-pressed')=='true'
                with page.expect_response(lambda r:'/api/combination-favorites' in r.url and r.request.method=='PATCH') as patched:
                    star.click()
                assert patched.value.ok
                expect(star).to_have_attribute('aria-pressed',str(not saved).lower())
                assert (key in context.request.get(base+'/api/combination-favorites').json()['keys']) is not saved
                page.reload()
                expect(row).to_be_visible(timeout=30000)
                expect(star).to_have_attribute('aria-pressed',str(not saved).lower())
                expect(star).to_be_visible()
                assert view.locator('form,input,select').count()==0
                data=context.request.get(base+'/api/auto-simulation/filter').json()
                page.locator('#nav a[href="#combination-backtest"]').click()
                analysis=page.frame_locator('iframe[title="条件分析"]')
                expect(analysis.locator('#condition-analysis-view')).to_be_visible()
                assert analysis.locator('.condition-view-tabs,#condition-filter-view').count()==0
                page.locator('#nav a[href="#combination-analysis"]').click()
                expect(view).to_be_visible()
                expect(view.locator('table')).to_have_attribute('aria-busy','false')
                # Use changing successful payloads without writing to any draw ledger.
                state=dict(mode='ready',calls=0,urls=[])
                held=[]
                data['items'][0]['currentMultiple']=9.87
                def respond(route):
                    state['calls']+=1
                    state['urls'].append(route.request.url)
                    if state['mode']=='held':held.append(route)
                    elif state['mode']=='empty':route.fulfill(json=dict(data,items=[],total=0))
                    elif state['mode']=='error':route.fulfill(status=503,json=dict(detail='test unavailable'))
                    elif state['mode']=='pending':route.fulfill(json=dict(data,items=[],statisticsReady=False,currentOmissionReady=False,historyReady=True,historicalOnly=False))
                    else:route.fulfill(json=data)
                page.route('**/api/auto-simulation/filter?**',respond)
                page.clock.install()
                await_ready=lambda:expect(view.locator('table')).to_have_attribute('aria-busy','false')
                def advance_filter(milliseconds,status=200):
                    with page.expect_response('**/api/auto-simulation/filter?**') as response:
                        page.clock.run_for(milliseconds)
                    assert response.value.status==status
                    await_ready()
                    view.evaluate('()=>new Promise(requestAnimationFrame)')
                # Install the clock before a new search so it owns the refresh timer.
                view.evaluate("()=>window.dispatchEvent(new Event('combination-resume'))");await_ready()
                baseline=state['calls']
                first_link=row.locator('[data-favorite]')
                first_link.focus()
                first_link.evaluate('e=>window.filterFocusNode=e')
                advance_filter(15100)
                assert state['calls']>baseline
                assert 'low=' not in state['urls'][-1]
                expect(row.locator('td').nth(5)).to_have_text('9.87')
                expect(first_link).to_be_focused()
                assert first_link.evaluate('e=>e===window.filterFocusNode')
                def observe():
                    view.evaluate('''e=>{window.filterChanges=[];window.filterObserver?.disconnect();window.filterObserver=new MutationObserver(records=>window.filterChanges.push(...records));window.filterObserver.observe(e,{subtree:true,childList:true,attributes:true,characterData:true});}''')
                observe();advance_filter(15100)
                assert view.evaluate('()=>window.filterChanges.length')==0
                expect(first_link).to_be_focused()
                analysis_calls=[]
                page.on('request',lambda request:analysis_calls.append(request.url) if 'occurrences.json' in request.url else None)
                page.clock.run_for(11000)
                assert not analysis_calls
                state['mode']='pending'
                advance_filter(15100)
                expect(row.locator('td').nth(5)).to_have_text('9.87')
                expect(view.locator('.filter-pagination .on')).to_be_visible()
                expect(first_link).to_be_focused()
                state['mode']='ready';advance_filter(1100)
                expect(row).to_be_visible()
                state['mode']='error';advance_filter(15100,503)
                expect(row.locator('td').nth(5)).to_have_text('9.87')
                expect(view.locator('tbody')).not_to_contain_text('test unavailable')
                state['mode']='ready';advance_filter(3100)
                expect(row).to_be_visible()
                # Changed sort must never borrow the previous successful page.
                state['mode']='pending'
                view.locator('[data-sort="share"]').click();await_ready()
                expect(view.locator('.filter-state strong')).to_have_text('统计数据更新中')
                expect(view.locator('.filter-pagination .on')).to_be_hidden()
                state['mode']='ready';advance_filter(1100)
                expect(row).to_be_visible()
                page.locator('#nav a[href="#trends"]').click()
                baseline=state['calls'];page.clock.run_for(16000)
                assert state['calls']==baseline
                page.locator('#nav a[href="#combination-analysis"]').click();await_ready()
                frame=next(frame for frame in page.frames if '/auto-simulation.html' in frame.url)
                frame.evaluate("window.dispatchEvent(new Event('combination-suspend'))")
                baseline=state['calls'];page.clock.run_for(16000)
                assert state['calls']==baseline
                with page.expect_response('**/api/auto-simulation/filter?**') as response:
                    frame.evaluate("window.dispatchEvent(new Event('combination-resume'))")
                assert response.value.ok
                await_ready()
                expect(row).to_be_visible()
                assert state['calls']>baseline
                state['mode']='held';baseline=state['calls']
                view.evaluate("()=>{for(let i=0;i<5;i++)window.dispatchEvent(new Event('combination-resume'));}")
                page.wait_for_timeout(100)
                assert state['calls']==baseline+1 and len(held)==1
                held.pop().fulfill(json=data)
                view.evaluate('()=>new Promise(requestAnimationFrame)')
                state['mode']='empty';advance_filter(15100)
                expect(view.locator('tbody')).to_have_text('没有符合条件的结果')
                observe();advance_filter(15100)
                assert view.evaluate('()=>window.filterChanges.length')==0
                context.close()
        finally:browser.close()

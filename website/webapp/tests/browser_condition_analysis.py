"""Exercise actual analysis assets and archive detail API on a disposable site."""
from copy import deepcopy
from datetime import datetime,timedelta
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote
import json,sys,time,os
ROOT=Path(__file__).resolve().parents[2];HERE=Path(__file__).resolve().parent
HERE=Path(os.environ.get('W28_OPT_EVIDENCE',ROOT/'maintenance/full-repair-20261117'))/'analysis'
HERE.mkdir(parents=True,exist_ok=True)
sys.path.insert(0,str(ROOT))
from playwright.sync_api import expect,sync_playwright
from webapp.server import create_app
from webapp.vault import MemoryVault
from webapp.tests.browser_support import isolated_server
from webapp.tests.samples import KEY,SampleClient,draw
from webapp.combination_occurrences import OccurrenceIndex,matching_numbers
from webapp.mobile import FAVORITES


def factory(root):
    app=create_app(root,vault=MemoryVault(KEY),client_factory=SampleClient,background=False,
                   legacy_history=root/'missing.sqlite3',account_vault_factory=lambda *_:MemoryVault())
    app.state.store.put('local_auto_login',True)
    app.state.store.full_history_path=root/'absent-archive.sqlite3'
    app.state.store.save_draws([draw(3507331)])
    configs=app.state.combination_runtime.conditions()['conditions'][:2]
    origin=datetime(2026,11,16,18);numbers=['9+9+9']
    sequence=[sorted(m)[0] for m in matching_numbers(tuple(configs[0]['types']),tuple(configs[0]['seq']))]
    # Keep the lifetime record outside the recent 100/500 appearances.
    numbers+=sequence+['9+9+9']*120
    for i in range(545):numbers+=['9+9+9']*(i%3)+sequence
    numbers+=['9+9+9']*7
    data=[[3507000+i,(origin+timedelta(minutes=i)).isoformat(' '),n,sum(map(int,n.split('+')))] for i,n in enumerate(numbers)]
    runtime=SimpleNamespace(store=app.state.store,conditions=lambda:dict(conditions=configs),_history_seed=lambda:data,
        history=lambda after=None:dict(previous=data[0],rows=data[1:],last=data[-1][0]))
    index=OccurrenceIndex(runtime)
    for c in configs:index.build(c)
    app.state.combination_runtime.occurrence_index=index
    app.state.store.put(FAVORITES,[configs[0]['key']])
    app.state.test_configs=configs;app.state.test_data=data;app.state.test_index=index
    return app


def expect_selection(frame,key):
    types,values=key.split(':')
    expect(frame.locator('#leg-count')).to_have_value(str(len(types.split(','))))
    for i,value in enumerate(values.split('|'),1):
        expect(frame.locator(f'#number-{i}')).to_have_value(value.zfill(2))


def select_history(frame,value):
    frame.locator('#history').select_option(value,force=True)
    frame.locator('#analyze-button').click()


def main():
    checks=[]
    with isolated_server(factory) as (app,base),sync_playwright() as pw:
        # Occurrence reads use the actual disposable archive; no trigger replay.
        browser=pw.chromium.launch(channel='msedge',headless=True)
        try:
            for width in (1440,850,375,320):
                context=browser.new_context(viewport=dict(width=width,height=850))
                assert context.request.get(base+'/api/session').ok
                page=context.new_page();errors=[];writes=[]
                page.on('pageerror',lambda e:errors.append(str(e)))
                page.on('request',lambda r:writes.append(r.url) if r.method not in ('GET','HEAD') else None)
                page.goto(base+'/#combination-backtest?condition='+quote(app.state.test_configs[0]['key']))
                frame=page.frame_locator('iframe[title="条件分析"]')
                expect(frame.locator('#leg-count')).to_be_enabled()
                expect(frame.locator('#results')).to_be_visible()
                assert frame.locator('#history option').evaluate_all('options=>options.map(option=>option.value)')==['50','100','200','500','1000','0']
                assert frame.locator('.simulation-tabs,#analyze,#chart-reset,.chart-zoom-hint').count()==0
                assert frame.locator('.gap-heading h2,.chart-legend,.readout-ratio').count()==0
                expect(frame.locator('#metrics .metric strong').first).to_have_text(str(app.state.test_index.result(app.state.test_configs[0],0)['total'])+'次')
                expect(frame.locator('#metrics .metric strong').nth(1)).to_have_text(str(int(app.state.test_configs[0]['odds']))+'倍')
                assert frame.locator('[data-multiple]').count()==0
                c=app.state.test_configs[0];key=c['key']
                expect_selection(frame,key)
                expect(frame.locator('#results')).to_be_visible()
                expect(frame.locator('#metrics')).to_have_attribute('aria-busy','false')
                expect(frame.locator('#detail-rows tr')).to_have_count(20)
                # Ordinary pending refreshes retain content and do not open a sync notice.
                frame.locator('#detail-rows').evaluate('''e=>{window.savedDetail=e.firstElementChild;window.detailChanges=[];window.detailObserver=new MutationObserver(r=>window.detailChanges.push(...r));window.detailObserver.observe(e,{subtree:true,childList:true,characterData:true});}''')
                held_refresh=[]
                page.route('**/occurrences.json?*',lambda route:held_refresh.append(route))
                frame.locator('body').evaluate("()=>window.dispatchEvent(new Event('combination-resume'))")
                page.wait_for_timeout(100)
                assert len(held_refresh)==1
                held_refresh.pop().fulfill(json=dict(ready=False,progress=dict(percent=42)))
                page.wait_for_timeout(100)
                expect(frame.locator('#status')).not_to_contain_text('正在同步开奖和回测')
                page.unroute('**/occurrences.json?*')
                expect(frame.locator('#results')).not_to_have_attribute('aria-busy','true')
                assert frame.locator('#detail-rows').evaluate('e=>e.firstElementChild===window.savedDetail&&window.detailChanges.length===0')
                frame.locator('body').evaluate('()=>window.detailObserver.disconnect()')
                expected=app.state.test_index.result(c,100,window=100)
                historical_maximum=app.state.test_index.result(c,0)['historicalMaximum']
                maximum_metric=frame.locator('#metrics .metric').nth(3)
                expect(maximum_metric.locator('strong')).to_have_text(str(historical_maximum)+'期')
                expect(maximum_metric).to_have_attribute('title','全部历史出现记录中的最大已完成间隔')
                assert expected['total']>=240
                expect(frame.locator('#metrics .metric')).to_have_count(4)
                shown_mean=frame.locator('#metrics .metric').nth(2).locator('strong').evaluate("e=>Number(e.firstChild.textContent.replaceAll(',',''))")
                assert abs(shown_mean-expected['historicalAverage'])<1
                assert abs(float(frame.locator('.average-line').get_attribute('data-value'))-expected['historicalAverage'])<1e-9
                expect(frame.locator('#detail-rows tr').first.locator('td').first).to_have_text(str(expected['hits'][-1]['index']))
                # Both layouts may use the current shared accessible selector.
                if frame.locator('.period-field .desktop-select-button').count():
                    button=frame.locator('.period-field .desktop-select-button');button.click()
                    menu=frame.locator('[role="listbox"]:visible')
                    expect(menu).to_be_visible()
                    assert menu.bounding_box()['y']>=button.bounding_box()['y']+button.bounding_box()['height']
                    button.press('Escape')
                else:expect(frame.locator('#history')).to_be_visible()
                for count in (100,500,0):
                    select_history(frame,str(count))
                    expect(frame.locator('#results')).to_be_visible()
                    expect(frame.locator('#metrics')).to_have_attribute('aria-busy','false')
                    expect(maximum_metric.locator('strong')).to_have_text(str(historical_maximum)+'期')
                    assert frame.locator('.threshold-line').count()==0
                    reference=app.state.test_index.result(c,100,window=count)['historicalAverage']
                    assert abs(float(frame.locator('.average-line').get_attribute('data-value'))-reference)<1e-9
                select_history(frame,'500')
                expect(frame.locator('#detail-count')).to_contain_text('500')
                frame.locator('#detail-next').click()
                expect(frame.locator('#detail-page')).to_have_text('2 / 25')
                expect(maximum_metric.locator('strong')).to_have_text(str(historical_maximum)+'期')
                frame.locator('#detail-prev').click()
                # Hover, keyboard and drag preserve the entire chart; no zoom handlers.
                chart=frame.locator('#gap-chart');bars=frame.locator('.gap-bar').count()
                chart.hover();expect(frame.locator('.chart-crosshair')).to_have_attribute('visibility','visible')
                chart.focus();chart.press('ArrowLeft');chart.press('+');chart.press('-')
                rect=chart.bounding_box();page.mouse.move(rect['x']+70,rect['y']+80);page.mouse.down()
                page.mouse.move(rect['x']+rect['width']-25,rect['y']+100,steps=5);page.mouse.up()
                assert frame.locator('.gap-bar').count()==bars
                chart.press('Escape');expect(frame.locator('.chart-crosshair')).to_have_attribute('visibility','hidden')
                # Records show a single-line timestamp, condition content and numeric gap.
                assert frame.locator('.detail-table th').all_text_contents()==['序号','出现时间','内容','间隔','概率']
                assert frame.locator('[data-appearance],#appearance-dialog,.gap-track').count()==0
                expected_content=' '.join(str(value).zfill(2) if kind=='sum' else str(value)+'尾' for kind,value in zip(c['types'],c['seq']))
                expect(frame.locator('#detail-rows tr').first.locator('td').nth(2)).to_have_text(expected_content)
                expect(frame.locator('#detail-rows tr').first.locator('time')).to_have_text(expected['hits'][-1]['end'][1].replace('T',' ')[:16])
                toolbar_top=frame.locator('.settings-panel').bounding_box()['y']+page.evaluate('scrollY')
                page.evaluate('scrollTo(0,500)')
                page.wait_for_function('''before=>{const f=document.querySelector('iframe[title="条件分析"]'),n=f?.contentDocument?.querySelector('.settings-panel');return n&&Math.abs(n.getBoundingClientRect().top+f.getBoundingClientRect().top+scrollY-before)<2}''',arg=toolbar_top)
                if width>=768:
                    assert page.locator('.site-topbar').bounding_box()['y']==0
                else:
                    assert page.locator('.site-topbar').evaluate('e=>getComputedStyle(e).position')=='relative'
                page.evaluate('scrollTo(0,0)')
                assert not frame.locator('main').evaluate('e=>e.scrollWidth>e.clientWidth')
                assert not page.evaluate('document.documentElement.scrollWidth>innerWidth')
                page.screenshot(path=str(HERE/f'analysis-{width}.png'))
                # Retained frame keeps number/sample and records on return.
                page.locator('#nav a[href="#trends"]').click()
                page.locator('#nav a[href="#combination-backtest"]').click()
                expect_selection(frame,key)
                expect(frame.locator('#history')).to_have_value('500')
                expect(frame.locator('#detail-rows tr')).to_have_count(20)
                if width==1440:
                    # Scarce selected records still use the genuine lifetime mean.
                    select_history(frame,'1000')
                    expect(frame.locator('#results')).to_be_visible()
                    expect(frame.locator('#status')).to_have_text('')
                    expect(frame.locator('#status.error')).to_have_count(0)
                    expect(frame.locator('#metrics .metric strong').nth(2)).to_have_text(str(int(expected['historicalAverage']))+'期')
                    expect(frame.locator('.average-line')).to_have_count(1)
                    assert app.state.test_index.result(c,1000,window=1000)['observation']['sum'] is None
                    # Still reject a mismatched response window.
                    invalid=deepcopy(expected);invalid['observation']['window']=500
                    page.route('**/occurrences.json?*',lambda route:route.fulfill(json=invalid))
                    select_history(frame,'100')
                    expect(frame.locator('#status.error')).to_contain_text('口径不匹配')
                    expect(frame.locator('#results')).to_be_hidden()
                    page.unroute('**/occurrences.json?*')
                    select_history(frame,'500')
                    expect(frame.locator('#results')).to_be_visible()
                    # Cancelled slow responses cannot replace the latest sample.
                    held=[]
                    page.route('**/occurrences.json?*',lambda route:held.append(route) if 'window=100' in route.request.url else route.continue_())
                    select_history(frame,'100')
                    page.wait_for_timeout(150)
                    assert held
                    select_history(frame,'500')
                    stale=deepcopy(expected);stale['current']=999;stale['requested']=100
                    held[0].fulfill(json=stale)
                    expect(frame.locator('#metrics .metric').first).not_to_contain_text('999')
                    expect(frame.locator('#results')).to_be_visible()
                    expect(frame.locator('#history')).to_have_value('500')
                    page.unroute('**/occurrences.json?*')
                    # A building index polls automatically; a failed read can retry.
                    attempts=[]
                    def building(route):
                        attempts.append(1)
                        if len(attempts)==1:route.fulfill(json=dict(ready=False,progress=dict(percent=42)))
                        else:route.continue_()
                    page.route('**/occurrences.json?*',building)
                    select_history(frame,'100')
                    expect(frame.locator('#empty-state')).to_have_text('')
                    expect(frame.locator('#analysis-form')).to_have_attribute('aria-busy','true')
                    page.screenshot(path=str(HERE/'analysis-loading.png'))
                    expect(frame.locator('#results')).to_be_visible()
                    assert len(attempts)>=2
                    page.unroute('**/occurrences.json?*')
                    page.route('**/occurrences.json?*',lambda route:route.fulfill(status=503,json=dict(detail='测试读取失败')))
                    select_history(frame,'500')
                    expect(frame.locator('#status')).to_contain_text('测试读取失败')
                    page.unroute('**/occurrences.json?*')
                    select_history(frame,'500')
                    expect(frame.locator('#results')).to_be_visible()
                    # A retained, hidden frame must stop a building-index loop.
                    pending=[];building_mode=[True]
                    def pending_index(route):
                        pending.append(1)
                        if building_mode[0]:route.fulfill(json=dict(ready=False,progress=dict(percent=42)))
                        else:route.continue_()
                    page.route('**/occurrences.json?*',pending_index)
                    select_history(frame,'500')
                    page.wait_for_timeout(1000)
                    assert len(pending)>=2
                    page.locator('#nav a[href="#trends"]').click()
                    page.wait_for_timeout(100)
                    hidden_reads=len(pending);page.wait_for_timeout(2200)
                    assert len(pending)==hidden_reads
                    building_mode[0]=False
                    page.locator('#nav a[href="#combination-backtest"]').click()
                    expect(frame.locator('#results')).to_be_visible()
                    expect(frame.locator('#history')).to_have_value('500')
                    page.unroute('**/occurrences.json?*')
                if width in (1440,375):
                    page.locator('#nav a[href="#combination-analysis"]').click()
                    # Only the navigation handoff uses a bounded catalog fixture;
                    # analysis above and below still reads the real disposable archive.
                    c=app.state.test_configs[0]
                    page.route('**/api/auto-simulation/filter?*',lambda route:route.fulfill(json=dict(
                        statisticsReady=True,currentOmissionReady=True,total=1,items=[dict(c,intervalShare=90,previousMultiple=3,currentMultiple=1)])))
                    catalog=page.frame_locator('iframe[title="条件中心"]')
                    expect(catalog.locator('#rows .number').first).to_be_visible()
                    catalog.locator('[data-filter="favorites"]').click()
                    number=app.state.test_configs[0]['number']
                    link=catalog.get_by_role('link',name=f'查看 {number} 条件分析',exact=True)
                    requested=link.get_attribute('href')
                    link.click()
                    expect(frame.locator('#results')).to_be_visible()
                    expect(frame.locator('#metrics')).to_have_attribute('aria-busy','false')
                    from urllib.parse import parse_qs,urlparse
                    chosen=parse_qs(urlparse(requested).fragment.split('?',1)[1])['condition'][0]
                    expect_selection(frame,chosen)
                    expect(frame.locator('#history')).to_have_value('500')
                    page.unroute('**/api/auto-simulation/filter?*')
                    assert frame.locator('#condition-dialog').count()==0
                # All three number menus contain the 28 valid zero-padded sums.
                for i in (1,2,3):
                    assert frame.locator(f'#number-{i} option').all_text_contents()==[str(n).zfill(2) for n in range(28)]
                expect(frame.locator('#results')).not_to_have_attribute('aria-busy','true')
                page.route('**/occurrences.json?*',lambda route:route.fulfill(status=403,json=dict(detail='fixture revoked')))
                with page.expect_response(lambda response:'occurrences.json?' in response.url and response.status==403):
                    frame.locator('body').evaluate("()=>window.dispatchEvent(new Event('combination-resume'))")
                expect(frame.locator('#results')).to_be_hidden()
                page.unroute('**/occurrences.json?*')
                assert not errors,errors
                assert not writes,writes
                assert app.state.store.tasks()==[]
                checks.append(dict(width=width,mean=expected['historicalAverage'],records=len(expected['hits']),noOverflow=True,realDetails=True,toolbarScrolls=True,errors=errors,mutations=writes))
                context.close()
        finally:browser.close()
    (HERE/'browser-validation.json').write_text(json.dumps(checks,indent=2),encoding='utf-8')
    print('PASS: automatic filters, shared selects, precise mean, real draw details, newest-first pagination, loading progress, scrolling filters, retained frames and no API writes at four widths.')

if __name__=='__main__':main()

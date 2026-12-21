"""Current shared draw card; isolated server, no scratch UI or real transactions."""
import json
from pathlib import Path
from playwright.sync_api import expect, sync_playwright
from .browser_support import isolated_server
from .samples import draw


def main():
    with isolated_server() as (app,base),sync_playwright() as pw:
        app.state.store.save_draws([draw(n) for n in range(1,102)])
        browser=pw.chromium.launch(channel='msedge',headless=True)
        try:
            page=browser.new_page(viewport={'width':1280,'height':960});errors=[]
            page.on('pageerror',lambda error:errors.append(str(error)))
            page.goto(base+'/#trends')
            expect(page.locator('#dh-issue')).to_have_text('101')
            expect(page.locator('#dh-content .dh-equation span')).to_have_count(3)
            expect(page.locator('.tr-records tr')).to_have_count(100)
            page.evaluate('DrawHeader.tick(105)')
            expect(page.locator('.dh-countdown')).to_have_text('01:45')
            content=page.locator('#dh-result').inner_html()
            page.evaluate('DrawHeader.tick(0)')
            assert page.locator('#dh-result').inner_html()==content
            app.state.store.save_draws([draw(102)])
            page.evaluate('refreshVisiblePage()')
            expect(page.locator('#dh-issue')).to_have_text('102')
            expect(page.locator('.tr-records tr:first-child td:first-child')).to_have_text('102')
            expect(page.locator('#dh-dialog,#dh-canvas,#scratch-toggle,.live-progress-track')).to_have_count(0)
            # Freeze only the browser's data; no persisted data or running tasks change.
            page.evaluate('''() => {
              window.waitingSample={draws:{items:[{nbr:'103',number:'4+4+1=9',time:new Date().toISOString()}]},
                status:{state:'online',captured_at:new Date().toISOString(),draw_status:{expected:false}}};
              window.refreshVisiblePage=()=>{};
            }''')
            captures=Path('output/playwright/draw-waiting-selected');captures.mkdir(parents=True,exist_ok=True)
            layouts=[]
            for width in (1440,768,390,320):
                page.set_viewport_size({'width':width,'height':920})
                page.evaluate('DrawHeader.update(waitingSample);DrawHeader.tick(0)')
                expect(page.locator('.dh-waiting')).to_be_visible()
                expect(page.locator('#dh-result')).to_be_hidden()
                expect(page.locator('#dh-issue')).to_have_text('104')
                expect(page.locator('.dh-countdown')).to_have_text('开奖中')
                assert page.locator('.dh-waiting').inner_text()==''
                layout=page.evaluate('''() => {
                  const b=document.querySelector('.dh-waiting').getBoundingClientRect(),c=document.querySelector('#dh-content').getBoundingClientRect();
                  return {centerDelta:Math.abs((b.left+b.right-c.left-c.right)/2),overflow:document.documentElement.scrollWidth>innerWidth,
                    resultDisplay:getComputedStyle(document.querySelector('#dh-result')).display,
                    contentDisplay:getComputedStyle(document.querySelector('#dh-content')).display,
                    contentJustify:getComputedStyle(document.querySelector('#dh-content')).justifyContent,
                    contentText:document.querySelector('#dh-content').innerText};
                }''')
                assert layout['centerDelta']<1 and not layout['overflow'],(width,layout)
                layouts.append({'width':width,**layout})
                page.locator('#draw-header').screenshot(path=str(captures/f'waiting-{width}.png'))
            # Repeated countdown ticks must not restart/rebuild the animated balls.
            assert page.evaluate('''() => {
              const first=document.querySelector('.dh-ball'),observer=new MutationObserver(()=>{});
              observer.observe(document.querySelector('#dh-content'),{subtree:true,childList:true,attributes:true});
              for(let i=0;i<100;i++)DrawHeader.tick(0);
              const records=observer.takeRecords();observer.disconnect();
              return first===document.querySelector('.dh-ball')&&records.length===0;
            }''')
            page.emulate_media(reduced_motion='reduce')
            assert page.locator('.dh-ball').first.evaluate('(el)=>getComputedStyle(el).animationName')=='none'
            page.emulate_media(reduced_motion='no-preference')
            for fault in ({'error':'source failed'},{'state':'paused'},{'captured_at':'2000-01-01T00:00:00Z'}):
                page.evaluate('(fault)=>{DrawHeader.update({...waitingSample,status:{...waitingSample.status,...fault}});DrawHeader.tick(0)}',fault)
                expect(page.locator('.dh-waiting')).to_be_hidden()
            page.evaluate('DrawHeader.update(waitingSample);DrawHeader.tick(0)')
            page.context.set_offline(True)
            expect(page.locator('.dh-waiting')).to_be_hidden()
            page.context.set_offline(False)
            page.evaluate('''() => {
              DrawHeader.update({...waitingSample,draws:{items:[{nbr:'104',number:'2+6+9=17'}]}});
            }''')
            expect(page.locator('.dh-waiting')).to_be_hidden()
            expect(page.locator('.dh-equation b')).to_have_text('17')
            (captures/'verification.json').write_text(json.dumps({'layouts':layouts,'errors':errors},indent=2),encoding='utf-8')
            assert not errors,errors
        finally:browser.close()
    print('PASS: shared draw results, centered waiting balls at 4 widths, stable DOM, reduced motion and fault guards')


if __name__=='__main__':main()

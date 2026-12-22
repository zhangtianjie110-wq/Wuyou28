"""Draw animation acceptance: the bounce plays once, survives re-renders and ends on the real result."""
import os

from playwright.sync_api import expect, sync_playwright

from .browser_support import isolated_server
from .browser_web_desktop import launch
from .samples import PASSWORD, draw

# Records what the first ball shows on every frame, plus how high it jumps.
WATCH = '''()=>{window.LOG=[];const f=()=>{const b=document.querySelectorAll('#dcard .ball');
 if(b.length){const m=/translateY\\((-?[\\d.]+)px/.exec(b[0].style.transform);
 LOG.push({t:performance.now(),ph:S.phase,y:m?-m[1]:0,txt:[...b].map(x=>+x.firstElementChild.style.opacity===0?'':x.innerText).join()})}
 requestAnimationFrame(f)};f()}'''


def main():
    errors = []
    with isolated_server() as (app, base), sync_playwright() as pw:
        store = app.state.store
        store.save_draws([draw(n) for n in range(1, 160)])
        app.state.captchas._new_code = lambda: '6 + 2'
        browser = launch(pw)
        try:
            page = browser.new_page(viewport={'width': 1440, 'height': 900})
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.goto(base+'/')
            page.fill('#au-user', 'admin')
            page.fill('#au-pw', PASSWORD)
            page.fill('#au-cap', '8')
            page.locator('.cta').click()
            expect(page.locator('#dcard .ball')).to_have_count(4, timeout=60000)
            # The page decides "waiting" from W28.timing(); drive it directly.
            page.evaluate('''()=>{window.REAL=W28.timing;window.WAITING=false;
              W28.timing=()=>({secs:WAITING?0:99,maint:0,late:false,offline:false,waiting:WAITING})}''')

            def result(issue):
                store.save_draws([draw(issue)])
                page.evaluate('()=>W28.poll()')
                page.wait_for_function(f'W28.n==={issue}', timeout=20000)

            def settled(issue):
                page.wait_for_function("S.phase==='count'", timeout=5000)
                last = issue % 10
                expect(page.locator('#dcard .ball')).to_have_text(['4', '4', str(last), str(8+last)])
                assert page.locator('#dcard .bsh').count() == 0
                assert page.locator('#dcard .ball').first.get_attribute('style').find('transform') < 0

            # 1. Slow network: a long wait with home re-rendered throughout, then the result.
            page.evaluate(WATCH)
            page.evaluate('()=>{WAITING=true;tick();window.RR=setInterval(()=>rh(),130)}')
            page.wait_for_timeout(2500)
            result(160)
            settled(160)
            page.evaluate('()=>clearInterval(RR)')
            log = page.evaluate('LOG')
            roll = [x for x in log if x['ph'] == 'roll']
            wait = [x for x in log if x['ph'] == 'wait']
            assert max(x['y'] for x in wait) > 25, 'balls do not bounce while waiting'
            high = [x['y'] > 40 for x in roll]
            tosses = sum(b and not a for a, b in zip([False]+high, high))
            assert tosses == 1, f'result toss played {tosses} times'
            for a, b in zip(log, log[1:]):
                if b['ph'] != 'count' and b['t']-a['t'] < 20:
                    assert abs(a['y']-b['y']) < 12, ('jump', a, b)
            assert roll[-1]['t']-roll[0]['t'] < 2300

            # 2. The result arrives before the countdown ends: no waiting phase at all.
            page.evaluate('()=>{WAITING=false;tick()}')
            result(161)
            assert page.evaluate('S.phase') == 'roll'
            page.evaluate("()=>{location.hash='cond'}")       # 3. leave and come back half way
            page.wait_for_timeout(500)
            page.evaluate("()=>{location.hash='home'}")
            settled(161)

            # 4. The result arrives while another page is open: no late replay on return.
            page.evaluate('()=>{WAITING=true;tick()}')
            page.wait_for_timeout(300)
            page.evaluate("()=>{location.hash='miss'}")
            page.wait_for_timeout(300)
            page.evaluate('()=>{WAITING=false}')
            result(162)
            page.evaluate("()=>{location.hash='home'}")
            page.wait_for_timeout(100)
            assert page.evaluate('S.phase') == 'count'
            settled(162)

            # 5. Reduced motion: result shown at once.
            page.emulate_media(reduced_motion='reduce')
            page.evaluate('()=>{WAITING=true;tick()}')
            assert page.locator('#dcard .bsh').count() == 0
            page.evaluate('()=>{WAITING=false}')
            result(163)
            assert page.evaluate('S.phase') == 'count'
            settled(163)
        finally:
            browser.close()
    assert not errors, errors


if __name__ == '__main__':
    main()

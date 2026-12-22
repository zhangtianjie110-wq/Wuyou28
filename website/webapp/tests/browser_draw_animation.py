"""Draw animation acceptance: the number reels stop once, survives re-renders and ends on the real result."""
import base64
import time
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect, sync_playwright

from .browser_support import isolated_server
from .browser_web_desktop import launch
from .samples import PASSWORD, draw

# Records every frame: phase and the position of each reel (from the page's own time function).
WATCH = '''()=>{window.LOG=[];const real=drawFrame;drawFrame=(b,v,w,r)=>{real(b,v,w,r);
 LOG.push({w,r,ph:S.phase,p:b.map((_,i)=>reelAt(i,v[i],w,r).p),shown:b.map(x=>x.lastElementChild.children[0].textContent)})}}'''


def until(page, expression, seconds):
    # The page's CSP forbids wait_for_function (it needs eval), so poll instead.
    end = time.monotonic()+seconds
    while not page.evaluate(expression):
        assert time.monotonic() < end, 'timed out: '+expression
        page.wait_for_timeout(50)


def history(last, after):
    """The draw-history feed the page reads: issue n is 4+4+(n mod 10)."""
    return dict(last=last, after=after, seconds=99, maintenanceUntil=None,
        sums=base64.b64encode(bytes(8+n % 10 for n in range(after+1, last+1))).decode(),
        recent=[] if after == last else [dict(issue=n, minutes=n % 1440, digits=[4, 4, n % 10])
                                         for n in range(last, max(0, last-100), -1)])


def main():
    errors = []
    with isolated_server() as (app, base), sync_playwright() as pw:
        app.state.store.save_draws([draw(n) for n in range(1, 160)])
        app.state.captchas._new_code = lambda: '6 + 2'
        browser = launch(pw)
        try:
            page = browser.new_page(viewport={'width': 1440, 'height': 900})
            page.on('pageerror', lambda error: errors.append(str(error)))
            feed = dict(last=159)
            page.route('**/api/public/draw-history*', lambda route: route.fulfill(json=history(
                feed['last'], int(parse_qs(urlsplit(route.request.url).query)['after'][0]))))
            page.goto(base+'/')
            page.fill('#au-user', 'admin')
            page.fill('#au-pw', PASSWORD)
            page.fill('#au-cap', '8')
            page.locator('.cta').click()
            expect(page.locator('#dcard .ball')).to_have_count(4, timeout=60000)
            # The page decides "waiting" from W28.timing(); drive it directly.
            # Waiting for an issue ends by itself once that issue is in, as on the real page.
            page.evaluate('''()=>{window.WAITFOR=0;
              W28.timing=()=>{const waiting=W28.n<WAITFOR;return {secs:waiting?0:99,maint:0,late:false,offline:false,waiting}}}''')

            def result(issue):
                feed['last'] = issue
                page.evaluate('()=>W28.poll()')
                until(page, f'W28.n==={issue}', 20)

            def settled(issue):
                until(page, "S.phase==='count'", 5)
                last = issue % 10
                expect(page.locator('#dcard .ball')).to_have_text(['4', '4', str(last), str(8+last)])
                assert page.locator('#dcard .bw').count() == 0
                assert page.locator('#dcard .ball').first.get_attribute('style').find('transform') < 0

            # 1. Slow network: a long wait with home re-rendered throughout, then the result.
            page.evaluate(WATCH)
            page.evaluate('()=>{WAITFOR=160;tick();window.RR=setInterval(()=>rh(),130)}')
            page.wait_for_timeout(2500)
            result(160)
            settled(160)
            page.evaluate('()=>clearInterval(RR)')
            log = page.evaluate('LOG')
            roll = [x for x in log if x['ph'] == 'roll']
            wait = [x for x in log if x['ph'] == 'wait']
            assert len(roll) > 20 and len(wait) > 20
            assert wait[-1]['p'][0]-wait[0]['p'][0] > 20, 'reels do not run while waiting'
            for a, b in zip(log, log[1:]):                    # never restarts, never runs backwards
                assert b['w'] >= a['w'] and all(y >= x-1e-6 for x, y in zip(a['p'], b['p'])), (a, b)
            stops = [next(x['r'] for x in roll if x['p'][i] == roll[-1]['p'][i]) for i in range(4)]
            assert stops == sorted(stops) and stops[0] < stops[1] < stops[2] < stops[3], stops
            assert roll[-1]['shown'] == ['4', '4', '0', '8']
            assert roll[-1]['r'] < 2.4

            # 2. The result arrives before the countdown ends: no waiting phase at all.
            result(161)
            assert page.evaluate('S.phase') == 'roll'
            page.evaluate("()=>{location.hash='cond'}")       # 3. leave and come back half way
            page.wait_for_timeout(500)
            page.evaluate("()=>{location.hash='home'}")
            settled(161)

            # 4. The result arrives while another page is open: no late replay on return.
            page.evaluate('()=>{WAITFOR=162;tick()}')
            page.wait_for_timeout(300)
            page.evaluate("()=>{location.hash='miss'}")
            page.wait_for_timeout(300)
            result(162)
            page.evaluate("()=>{location.hash='home'}")
            page.wait_for_timeout(100)
            assert page.evaluate('S.phase') == 'count'
            settled(162)

            # 5. Reduced motion: result shown at once.
            page.emulate_media(reduced_motion='reduce')
            page.evaluate('()=>{WAITFOR=163;tick()}')
            assert page.locator('#dcard .bw').count() == 0
            result(163)
            assert page.evaluate('S.phase') == 'count'
            settled(163)
        finally:
            browser.close()
    assert not errors, errors


if __name__ == '__main__':
    main()

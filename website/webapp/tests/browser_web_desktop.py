"""Desktop web acceptance: sign in and open every page of the site at '/'."""
import base64
import os
import time
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from .browser_support import isolated_server
from .samples import PASSWORD, draw

PAGES = ('home', 'miss', 'cond', 'ana', 'msg', 'me')


def launch(pw):
    # Windows acceptance machines use Edge; elsewhere the bundled Chromium.
    if os.name == 'nt':
        return pw.chromium.launch(channel='msedge', headless=True)
    path = os.environ.get('W28_CHROMIUM')
    return pw.chromium.launch(headless=True, **({'executable_path': path} if path else {}))


def main():
    evidence = Path(os.environ.get('W28_OPT_EVIDENCE', Path(__file__).resolve().parents[2]/'maintenance'/'web-desktop'))/'web-desktop'
    evidence.mkdir(parents=True, exist_ok=True)
    errors = []
    with isolated_server() as (app, base), sync_playwright() as pw:
        app.state.store.save_draws([draw(n) for n in range(1, 160)])
        app.state.captchas._new_code = lambda: '6 + 2'
        browser = launch(pw)
        try:
            page = browser.new_page(viewport={'width': 1440, 'height': 900})
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.goto(base+'/')
            expect(page.locator('.capt img')).to_be_visible()
            for old in ('loader.js', 'mobile', 'telegram'):
                assert old not in page.content().lower(), old
            page.fill('#au-user', 'admin')
            page.fill('#au-pw', PASSWORD)
            page.fill('#au-cap', '8')
            page.locator('.cta').click()
            expect(page.locator('#dcard')).to_be_visible(timeout=60000)
            # R103: top menu (avatar → 我的, bell → 消息) and the sunflower avatar.
            expect(page.locator('.tn-pill a')).to_have_count(4)
            assert 'avatar.jpg' in page.evaluate("getComputedStyle(document.querySelector('.tn-c .av')).backgroundImage")
            page.locator('.tn-pill a[href="#cond"]').click()
            expect(page.locator('.tn-pill a.on')).to_have_text('条件')
            page.locator('.tn-bell').click()
            expect(page).to_have_url(base+'/#msg')
            for name in PAGES:
                page.goto(base+'/#'+name)
                page.wait_for_timeout(800)
                page.screenshot(path=str(evidence/(name+'.png')))
            # Pagers carry only the page buttons, no "共 N 页" caption.
            page.goto(base+'/#cond')
            page.wait_for_timeout(800)
            assert page.locator('.pgall').count() == 0
            # R109: tails have the filter too, with the same five tabs, and the share can look at the last N appearances only.
            page.locator('[data-ck=tail]').click()
            page.locator('[data-act=filter]').click()
            expect(page.locator('.ftab')).to_have_text(['当前倍数', '上次倍数', '实际赔率', '出现占比', '最近出现'])
            # R110: changing tabs swaps the contents only, the sheet neither fades in again nor changes size.
            page.wait_for_timeout(300)
            assert page.evaluate("""()=>{const box=()=>JSON.stringify(document.querySelector('.sheet').getBoundingClientRect()),
              mask=document.querySelector('.mask'),was=box();
              return [1,2,3,4,0].every(t=>{document.querySelector(`[data-ftab="${t}"]`).click();
                return document.querySelector('.mask')===mask && box()===was})}""")
            # The wheel: slow notches move one value each, quick ones somewhat more.
            spin = """async([count,pause])=>{const el=document.querySelector('.fw-list[data-side="0"]'),
              at=()=>[...el.children].indexOf(el.querySelector('.on')),was=at();
              for(let i=0;i<count;i++){el.dispatchEvent(new WheelEvent('wheel',{deltaY:100,cancelable:true}));
                if(pause)await new Promise(r=>setTimeout(r,pause))}
              return at()-was}"""
            assert page.evaluate(spin, [3, 250]) == 3
            assert page.evaluate(spin, [6, 0]) == 8
            expect(page.locator('[data-side="0"] .on')).to_have_text('5.5')
            page.wait_for_timeout(600)
            assert page.evaluate("Math.abs((el=>el.scrollTop-fwTop(el,el.querySelector('.on')))(document.querySelector('.fw-list')))") < 1
            page.locator('[data-act=freset]').click()
            # Clicking a number that was only just scrolled to the middle opens the box with that number, not the one before.
            assert page.evaluate("""()=>{const el=document.querySelector('.fw-list[data-side="0"]'),item=el.querySelector('[data-fw="4"]');
              el.scrollTop=fwTop(el,item); mark(el); item.click();
              const box=document.querySelector('.fw-input').value; document.querySelector('.fw-input').blur();
              return [box, FD.curLo, document.querySelector('.fw-input')]}""") == ['4', 4, None]
            page.locator('[data-act=freset]').click()
            # Every tail pays 100: the odds never hide one, and the page says so.
            page.locator('[data-ftab="2"]').click()
            page.locator('[data-side="0"] [data-fw="300"]').click()
            expect(page.locator('#fnote')).to_contain_text('不会筛掉尾数')
            expect(page.locator('#fcount')).to_have_text('查看 100 个条件')
            page.locator('[data-ftab="4"]').click()
            expect(page.locator('.fw-list')).to_have_count(1)
            page.locator('[data-side="0"] [data-fw="50"]').click()
            # Choosing only the number of appearances already filters, with the usual share for 2.5 times the odds.
            expect(page.locator('#fnote')).to_contain_text('按最近 50 次出现算：至少 92%')
            page.locator('[data-side="0"] [data-fw=""]').click()
            expect(page.locator('#fnote')).to_have_text('选了次数就马上筛选')
            page.locator('[data-side="0"] [data-fw="50"]').click()
            page.locator('[data-ftab="3"]').click()
            expect(page.locator('.fw-list')).to_have_count(2)
            page.locator('[data-side="1"] [data-fw="30"]').click()
            expect(page.locator('#fnote')).to_contain_text('按最近 50 次出现算：至少 30%')
            page.locator('[data-act=fapply]').click()
            expect(page.locator('[data-act=filter].on')).to_be_visible()
            assert page.evaluate('[S.filter.shareN, S.filter.shareP]') == [50, 30]
            # A gap of exactly k times the odds counts, also where 100 * k falls just short in floating point (all of these).
            assert page.evaluate("""()=>[.29,.57,.58,2.3,4.1,4.6].every(k=>k*100<Math.round(k*100) && W28.tails().every(c=>{
              const g=W28.analysis([],c.tail).occ.slice(0,-1).map(o=>o.gap); if(!g.length) return true;
              const s=100*g.filter(x=>x<=Math.round(k*100)).length/g.length;
              return W28.passes(c,{...F0(),shareK:k,shareP:s}) && !W28.passes(c,{...F0(),shareK:k,shareP:s+.001})}))""")
            # The share matches the gaps on the analysis page, for every tail and several N.
            assert page.evaluate("""()=>W28.tails().every(c=>[null,1,2,50].every(N=>{
              let g=W28.analysis([],c.tail).occ.slice(0,-1).map(o=>o.gap); if(N) g=g.slice(-N);
              const s=g.length?100*g.filter(x=>x<=20).length/g.length:0, f={...F0(),shareK:.2,shareN:N};
              return W28.passes(c,{...f,shareP:s-1e-7})&&!W28.passes(c,{...f,shareP:s+1e-7})}))""")
            page.locator('[data-act=filter]').click()
            page.locator('[data-act=freset]').click()
            page.locator('[data-act=fapply]').click()
            page.goto(base+'/#me')
            expect(page.locator('[data-act=nick]')).to_be_visible()
            assert 'Telegram' not in page.inner_text('body')
            # Keys have a visible edge below: text is centred in face plus edge (within 1 px).
            page.goto(base+'/#miss')
            page.wait_for_timeout(500)
            off = page.evaluate("""()=>{const k=document.querySelector('.grid .key'),r=k.getBoundingClientRect(),
              a=k.firstElementChild.getBoundingClientRect(),b=k.lastElementChild.getBoundingClientRect();
              return (a.top-r.top)-(r.bottom+5-b.bottom)}""")
            assert abs(off) <= 2, off
            # R110: a tail on the omission page opens its analysis, where tails can be picked.
            page.locator('[data-miss=tail]').click()
            cur = page.evaluate('TAILMISS[7].cur')
            page.locator('[data-tail="107"]').click()
            expect(page).to_have_url(base+'/#ana')
            caps = page.locator('.anacaps .key')
            expect(caps).to_have_text(['尾7'])
            assert page.evaluate('[ANA.cur, ANA.odds]') == [cur, 10]
            assert page.locator('[data-act=star]').count() == 0      # single tails are not favorites
            caps.first.click()
            page.locator('[data-settail="0:4"]').click()
            expect(caps).to_have_text(['尾4'])
            page.locator('[data-seg="0"]').click()
            page.locator('[data-seg="3"]').click()
            expect(caps).to_have_text(['尾5', '尾5'])
            caps.nth(0).click()
            page.locator('[data-settail="0:7"]').click()
            caps.nth(1).click()
            page.locator('[data-settail="1:3"]').click()
            expect(caps).to_have_text(['尾7', '尾3'])
            assert page.evaluate("[ANA.key, ANA.odds, ANA.cur===W28.condition('t73').cur]") == ['t73', 100, True]
            expect(page.locator('[data-act=star]')).to_be_visible()
            # R111: changing between the tabs keeps the numbers and the tails that were being looked at.
            page.locator('[data-seg="1"]').click()
            expect(caps).to_have_text(['05', '22'])
            page.locator('[data-seg="0"]').click()
            page.locator('[data-seg="1"]').click()
            expect(caps).to_have_text(['05', '22'])
            page.locator('[data-seg="3"]').click()
            expect(caps).to_have_text(['尾7', '尾3'])
            page.locator('[data-seg="1"]').click()
            page.evaluate("CLICK.setnum('1:23')")
            page.locator('[data-seg="3"]').click()
            expect(caps).to_have_text(['尾5', '尾3'])                # new numbers: the tails follow them
            # R111: a reload keeps the tab, the first number and the page of the list.
            page.goto(base+'/#cond')
            page.locator('[data-ck="3"]').click()
            page.evaluate("CLICK.pg('c:2')")
            page.reload()
            expect(page.locator('.pg.t1')).to_have_text('2', timeout=20000)
            assert page.evaluate('[S.condKind, S.cpg]') == [3, 2]
            # R111: a draw while the mouse is on the list changes the figures, not the places; leaving the list sorts it.
            places = "[...document.querySelectorAll('.kc')].map(x=>x.dataset.cond)"
            sorted_places = 'condList().slice(48*(S.cpg-1),48*S.cpg).map(c=>c.key)'
            page.locator('[data-act=sort]').click()
            page.locator('.kc').nth(20).hover()
            was = page.evaluate(places)
            for digits in ([4, 4, 5], [9, 9, 9], [0, 0, 1]):         # three more draws, one after the other
                last, recent = page.evaluate('[W28.n, W28.recent]')
                recent = [dict(issue=last+1, minutes=600, digits=digits), *recent[:99]]
                page.route('**/api/public/draw-history*', lambda route: route.fulfill(json=dict(
                    after=last, last=last+1, sums=base64.b64encode(bytes([sum(digits)])).decode(), recent=recent,
                    seconds=200, maintenanceUntil=None)))
                page.evaluate('W28.poll()')
                assert page.evaluate('W28.n') == last+1
                page.unroute('**/api/public/draw-history*')
                assert page.evaluate(places) == was
            assert page.evaluate(sorted_places) != was
            page.mouse.move(5, 5)
            assert page.evaluate(places) == page.evaluate(sorted_places)
            page.locator('[data-act=sort]').click()
            # R111: another day keeps the old rows until the new ones are here, so the page does not collapse.
            page.goto(base+'/#home')
            page.wait_for_timeout(500)
            page.route('**/api/public/draws*', lambda route: (time.sleep(.4), route.continue_()))
            assert page.evaluate('''()=>{const h=()=>document.getElementById('hist').offsetHeight,was=h();
              document.querySelector('[data-hday="1"]').click(); return was===h()}''')
            page.wait_for_timeout(1000)
            assert page.evaluate('[H.day, H.busy]') == [1, False]
            page.unroute('**/api/public/draws*')
            # Membership is no longer shown anywhere; invitations are revoked with a second click.
            page.goto(base+'/#me')
            assert '会员' not in page.inner_text('body')
            store = app.state.store
            member = store.register('member01', PASSWORD, store.invite(1)['code'])
            page.locator('[data-act=geninv]').click()
            expect(page.get_by_text('新生成')).to_be_visible()       # its row moves the list down
            revoke = page.locator('[data-inv]').first
            revoke.click()
            expect(revoke).to_have_text('确定作废？')
            revoke.click()
            expect(page.get_by_text('邀请码已作废')).to_be_visible()
            page.locator('[data-act=users]').click()
            expect(page.locator('#acct')).to_contain_text('member01')
            assert '会员' not in page.inner_text('#acct')
            page.locator('[data-ac=toggle]').click()
            page.locator('[data-ac=toggle]').click()
            expect(page.get_by_text('已禁用').first).to_be_visible()
            assert store.user(member['id'])['disabled']
            page.screenshot(path=str(evidence/'users.png'))
            page.keyboard.press('Escape')
            # Signing out needs the server: without it the page says so and stays signed in.
            page.route('**/api/logout', lambda route: route.abort())
            page.locator('[data-act=logout]').click()
            expect(page.get_by_text('没有退出成功')).to_be_visible()
            assert page.evaluate('S.user') == 'admin'
            page.unroute('**/api/logout')
            page.locator('[data-act=logout]').click()
            expect(page.locator('.authcard')).to_be_visible()
            # Signing in returns to the page that was asked for.
            page.goto(base+'/#cond')
            expect(page.locator('.capt img')).to_be_visible()
            page.fill('#au-user', 'admin')
            page.fill('#au-pw', PASSWORD)
            page.fill('#au-cap', '8')
            page.locator('.cta').click()
            expect(page.locator('.kc').first).to_be_visible(timeout=20000)
            assert page.url.endswith('/#cond')
        finally:
            browser.close()
    assert not errors, errors


if __name__ == '__main__':
    main()

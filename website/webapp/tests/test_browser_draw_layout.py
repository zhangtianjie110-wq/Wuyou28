"""The shared desktop draw structure also fits phones and Telegram."""
import json
import os
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from .browser_support import isolated_server
from .browser_tail_conditions import factory
from .browser_miniapp import mock_sdk
from .test_miniapp import TOKEN, launch


def test_draw_card_same_row_on_web_and_telegram(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, 'tempdir', str(tmp_path))
    monkeypatch.setenv('WUYOU28_MINIAPP_BOT_TOKEN', TOKEN)
    out = Path(os.environ.get('W28_OPT_EVIDENCE','maintenance/website-remove-simulation-20261208-r81/layout-browser'))
    out.mkdir(parents=True, exist_ok=True)
    errors, layouts = [], []
    with isolated_server(factory) as (_, base), sync_playwright() as pw:
        browser = pw.chromium.launch(channel='msedge', headless=True)
        try:
            for width, mini in ((1440, False), (1024, False), (768, False), (600, False),
                                (390, False), (320, False), (390, True), (320, True)):
                context = browser.new_context(viewport=dict(width=width, height=920), has_touch=width<768)
                assert context.request.get(base+'/api/session').ok
                page = context.new_page()
                page.on('pageerror', lambda error: errors.append(str(error)))
                if mini:
                    page.route('https://telegram.org/js/telegram-web-app.js', lambda route: route.fulfill(
                        content_type='text/javascript', body=mock_sdk(launch(nonce='draw-layout'))))
                page.goto(base+('/mini-app/' if mini else '/')+'#trends')
                expect(page.locator('#dh-issue')).to_be_visible(timeout=30000)
                if mini:
                    expect(page.locator('html')).to_have_attribute('data-miniapp', '1')
                for waiting in (False, True):
                    page.evaluate('''waiting => {
                      DrawHeader.update({draws:{items:[{nbr:'9999991',number:'9+9+9=27',time:new Date().toISOString()}]},
                        status:{state:'online',captured_at:new Date().toISOString(),draw_status:{expected:false}}});
                      DrawHeader.tick(waiting?0:105);
                    }''', waiting)
                    expect(page.locator('.dh-countdown')).to_have_text('开奖中' if waiting else '01:45')
                    expect(page.locator('.dh-waiting') if waiting else page.locator('.dh-equation')).to_be_visible()
                    geometry = page.evaluate('''() => {
                      const box=s=>document.querySelector(s).getBoundingClientRect(),
                        issue=box('#dh-issue'),middle=box('#dh-content'),clock=box('.dh-countdown'),
                        result=box(document.querySelector('.dh-waiting').hidden?'.dh-equation':'.dh-waiting'),
                        card=box('#draw-header'),nav=box('#nav'),main=box('#main'),brand=box('.mobile-header-brand'),user=box('.chrome-tools');
                      return {centers:[issue,middle,clock].map(r=>r.y+r.height/2),
                        ordered:issue.right<=middle.left+1&&middle.right<=clock.left+1,
                        fits:result.left>=middle.left&&result.right<=middle.right,
                        overflow:document.documentElement.scrollWidth>innerWidth,
                        drawAboveNavigation:card.bottom<=nav.top+1, navigationAboveContent:nav.bottom<=main.top+1,
                        cardFits:card.left>=0&&card.right<=innerWidth,
                        toolsClear:!(brand.right>card.left&&brand.left<card.right&&brand.bottom>card.top&&brand.top<card.bottom)&&!(user.right>card.left&&user.left<card.right&&user.bottom>card.top&&user.top<card.bottom)};
                    }''')
                    assert max(geometry['centers'])-min(geometry['centers'])<1, (width,mini,geometry)
                    assert geometry['ordered'] and geometry['fits'] and not geometry['overflow'], (width,mini,geometry)
                    assert all(geometry[k] for k in ('drawAboveNavigation','navigationAboveContent','cardFits','toolsClear')), (width,mini,geometry)
                    layouts.append(dict(width=width,mini=mini,waiting=waiting,**geometry))
                    page.screenshot(path=str(out/f'layout-{width}-{mini}-{waiting}.png'))
                    page.locator('#draw-header').screenshot(path=str(out/f'draw-{width}-{mini}-{waiting}.png'))
                context.close()
        finally:
            browser.close()
    (out/'draw-layout.json').write_text(json.dumps(dict(passed=not errors,layouts=layouts,errors=errors),indent=2),encoding='utf-8')
    assert not errors, errors

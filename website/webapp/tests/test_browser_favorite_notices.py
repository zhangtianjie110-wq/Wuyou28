"""Filter favorites failures use the host notice even while analysis is hidden."""
from pathlib import Path
import tempfile

from playwright.sync_api import expect, sync_playwright

from .browser_support import isolated_server
from .browser_tail_conditions import factory
from .browser_miniapp import mock_sdk
from .test_miniapp import TOKEN, launch


def test_filter_favorite_failure_notice_retry_and_leave(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, 'tempdir', str(tmp_path))
    monkeypatch.setenv('WUYOU28_MINIAPP_BOT_TOKEN', TOKEN)
    out = Path('maintenance/website-favorite-fixes-20261208-r75/browser')
    out.mkdir(parents=True, exist_ok=True)
    errors = []
    with isolated_server(factory) as (_, base), sync_playwright() as pw:
        browser = pw.chromium.launch(channel='msedge', headless=True)
        try:
            for width, mini in ((1440, False), (390, False), (320, True)):
                context = browser.new_context(viewport=dict(width=width, height=900), has_touch=width<768)
                assert context.request.get(base+'/api/session').ok
                page = context.new_page()
                page.on('pageerror', lambda error: errors.append(str(error)))
                # This layout fixture deliberately hides production sync notices.
                page.route('**/__preview__/notice.css', lambda route: route.fulfill(content_type='text/css', body=''))
                if mini:
                    page.route('https://telegram.org/js/telegram-web-app.js', lambda route: route.fulfill(
                        content_type='text/javascript', body=mock_sdk(launch(nonce='favorite-notice'))))
                page.goto(base+('/mini-app/' if mini else '/')+'#combination-analysis')
                frame = page.frame_locator('iframe[title="条件中心"]')
                star = frame.locator('#condition-filter-view [data-favorite]').first
                expect(star).to_be_enabled(timeout=30000)
                before = star.get_attribute('aria-pressed')
                key = star.get_attribute('data-favorite')
                failed = {'value': True}

                def save(route):
                    if route.request.method == 'PATCH' and failed['value']:
                        route.fulfill(status=503, json=dict(detail='fixture failure'))
                    else:
                        route.continue_()

                page.route('**/api/combination-favorites', save)
                page.evaluate('ServiceNotice.reset()')
                star.click()
                card = page.locator('.site-notice-card.is-visible')
                expect(card).to_contain_text('收藏同步失败')
                expect(card).to_be_visible()
                expect(frame.locator('#condition-analysis-view')).to_have_count(0)
                expect(star).to_be_enabled()
                expect(star).to_have_attribute('aria-pressed', before)
                page.wait_for_timeout(200)
                box = card.bounding_box()
                assert box is not None
                assert abs(box['y']+box['height']/2-450)<2, box
                assert box['x']>=0 and box['x']+box['width']<=width, box
                assert card.evaluate('e=>getComputedStyle(e).pointerEvents') == 'none'
                page.screenshot(path=str(out/f'failure-{width}-{"mini" if mini else "web"}.png'))
                page.wait_for_timeout(4200)
                expect(page.locator('#service-notice')).to_be_hidden()
                failed['value'] = False
                star.click()
                expect(star).to_have_attribute('aria-pressed', 'false' if before=='true' else 'true')
                saved = context.request.get(base+'/api/combination-favorites').json()['keys']
                assert (key in saved) == (before=='false')
                # Successful retry clears deduplication; a later failure is visible again.
                failed['value'] = True
                star.click()
                expect(card).to_contain_text('收藏同步失败')
                expect(card).to_be_visible()
                page.locator('#nav a[href="#trends"]').click()
                expect(page.locator('#service-notice')).to_be_hidden()
                context.close()
        finally:
            browser.close()
    assert not errors, errors

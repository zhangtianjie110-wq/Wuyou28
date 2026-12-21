"""The selected card renders in the host viewport and never repeats on polling."""
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile

from playwright.sync_api import expect, sync_playwright

from .browser_support import isolated_server
from .browser_condition_analysis import factory, select_history


def test_centered_notice_cards(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, 'tempdir', str(tmp_path))
    out = Path('maintenance/notice-center-selected-20261206')
    out.mkdir(parents=True, exist_ok=True)
    errors, checks, writes = [], [], []
    with isolated_server(factory) as (app, base), sync_playwright() as pw:
        browser = pw.chromium.launch(channel='msedge', headless=True)
        try:
            for width, mini in ((1440, False), (390, False), (320, False), (390, True)):
                context = browser.new_context(viewport=dict(width=width, height=850), has_touch=width < 768)
                assert context.request.get(base + '/api/session').ok
                overview = context.request.get(base + '/api/overview').json()
                overview['status'].update(state='online', error=None, captured_at=datetime.now(timezone.utc).isoformat())
                overview['operations'] = dict(failed=[])
                page = context.new_page()
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.on('request', lambda r: writes.append(r.url) if r.method not in ('GET', 'HEAD') else None)
                page.route('**/api/overview', lambda route: route.fulfill(json=overview))
                if mini:
                    context.add_init_script("document.addEventListener('DOMContentLoaded',()=>document.documentElement.setAttribute('data-miniapp','1'),{once:true})")
                page.goto(base + '/#combination-backtest')
                frame = page.frame_locator('iframe[title="条件分析"]')
                expect(frame.locator('#results')).to_be_visible()
                page.evaluate('ServiceNotice.reset()')
                headers=frame.locator('.detail-table th').all_text_contents()
                assert headers==['序号','出现时间','内容','间隔','概率'],headers
                assert frame.locator('[data-appearance],#appearance-dialog,.gap-track').count()==0
                condition=app.state.test_configs[0]
                content=' '.join(str(value).zfill(2) if kind=='sum' else str(value)+'尾' for kind,value in zip(condition['types'],condition['seq']))
                row=frame.locator('#detail-rows tr').first
                expect(row.locator('td').nth(2)).to_have_text(content)
                timestamp=row.locator('time')
                assert len(timestamp.inner_text())==16 and timestamp.inner_text()[4]=='-'
                assert timestamp.evaluate('e=>e.getBoundingClientRect().height<24 && e.closest("td").scrollWidth<=e.closest("td").clientWidth')
                frame.locator('#detail-next').click()
                expect(frame.locator('#detail-page')).to_have_text('2 / 5')
                expect(frame.locator('#detail-rows tr').first.locator('td').nth(2)).to_have_text(content)
                frame.locator('#detail-prev').click()
                expect(frame.locator('#detail-page')).to_have_text('1 / 5')
                page.locator('iframe[title="条件分析"]').evaluate('f=>{const row=f.contentDocument.querySelector(".records-panel");scrollTo(0,f.getBoundingClientRect().top+scrollY+row.offsetTop-110)}')
                page.screenshot(path=str(out / f'records-{width}-{"mini" if mini else "web"}.png'))
                page.evaluate('scrollTo(0,0)')
                select_history(frame,'1000')
                expect(frame.locator('#metrics')).to_have_attribute('aria-busy', 'false')
                expect(frame.locator('#status')).to_be_hidden()
                page.evaluate("ServiceNotice.reset();ServiceNotice.update({status:{state:'error',captured_at:new Date().toISOString()}})")
                card = page.locator('.site-notice-card.is-visible')
                expect(card).to_contain_text('开奖同步异常')
                expect(card.locator('.site-notice-title')).to_have_text('开奖同步异常')
                page.wait_for_timeout(240)
                box = card.bounding_box()
                assert abs(box['y'] + box['height']/2 - 425) < 1, box
                assert abs(box['x'] + box['width']/2 - width/2) < 9, box  # Reserved desktop scrollbar gutter.
                assert box['x'] >= 0 and box['x'] + box['width'] <= width
                assert card.evaluate('e=>e.scrollWidth<=e.clientWidth')
                assert card.evaluate('e=>getComputedStyle(e).pointerEvents') == 'none'
                assert not page.evaluate('document.documentElement.scrollWidth>innerWidth')
                page.screenshot(path=str(out / f'analysis-{width}-{"mini" if mini else "web"}.png'))
                page.wait_for_timeout(4200)
                expect(page.locator('#service-notice')).to_be_hidden()
                # A background refresh of the same short sample cannot bring it back.
                frame.locator('body').evaluate("()=>window.dispatchEvent(new Event('combination-resume'))")
                expect(frame.locator('#metrics')).to_have_attribute('aria-busy', 'false')
                page.wait_for_timeout(400)
                expect(page.locator('#service-notice')).to_be_hidden()
                # A new user selection can show a new sample warning.
                select_history(frame,'100')
                expect(frame.locator('.average-line')).to_have_count(1)
                select_history(frame,'1000')
                expect(page.locator('#service-notice')).to_be_hidden()
                page.locator('#nav a[href="#trends"]').click()
                page.wait_for_timeout(250)
                expect(page.locator('#service-notice')).to_be_hidden()
                # Real ServiceNotice render: updates to the timestamp don't replay it.
                page.evaluate("ServiceNotice.reset();ServiceNotice.update({status:{state:'error',captured_at:new Date().toISOString()}})")
                expect(card).to_contain_text('开奖同步异常')
                page.wait_for_timeout(240)
                page.screenshot(path=str(out / f'service-{width}-{"mini" if mini else "web"}.png'))
                if width == 1440:
                    page.wait_for_timeout(4200)
                    page.evaluate("ServiceNotice.update({status:{state:'error',captured_at:new Date().toISOString()}})")
                    expect(page.locator('#service-notice')).to_be_hidden()
                    page.evaluate("ServiceNotice.update({status:{state:'online',captured_at:new Date().toISOString()}});ServiceNotice.error()")
                    expect(card).to_contain_text('数据更新失败')
                    page.evaluate("ServiceNotice.notify('analysis',{title:'样本不足',text:'等候前一条提示结束'});ServiceNotice.clear('analysis')")
                    assert page.locator('.site-notice-card').count() == 1
                    page.evaluate('ServiceNotice.reset()')
                    context.set_offline(True)
                    expect(card).to_contain_text('网络已断开')
                    context.set_offline(False)
                context.close()
                checks.append(dict(width=width, mini=mini, host_centered=True, auto_dismiss=True, polling_deduplication=True, selection_retrigger=True, clear_on_leave=True, no_overflow=True, five_column_records=True, single_line_timestamp=True, numeric_gap=True, no_detail_popup=True))
        finally:
            browser.close()
    (out / 'results.json').write_text(json.dumps(dict(checks=checks, errors=errors, writes=writes), ensure_ascii=False, indent=2), encoding='utf-8')
    assert not errors, errors
    assert not writes, writes

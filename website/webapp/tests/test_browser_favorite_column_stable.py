"""Saving one favorite cannot flash gray fills across its column."""
import json
from pathlib import Path
import tempfile

from playwright.sync_api import expect, sync_playwright

from .browser_support import isolated_server
from .browser_tail_conditions import factory


STYLE = '''buttons=>buttons.map(b=>{const s=getComputedStyle(b);return {key:b.dataset.favorite,background:s.backgroundColor,color:s.color,opacity:s.opacity,border:s.borderWidth,icon:b.textContent,pressed:b.getAttribute('aria-pressed')};})'''


def test_favorite_column_keeps_its_appearance_while_saving(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, 'tempdir', str(tmp_path))
    out=Path('maintenance/website-number-analysis-20261211-r91/browser/favorite-column')
    out.mkdir(parents=True, exist_ok=True)
    errors, checks = [], []
    with isolated_server(factory) as (app, base), sync_playwright() as pw:
        browser=pw.chromium.launch(channel='msedge', headless=True)
        try:
            for width, mini in ((1440,False),(390,False),(320,True)):
                context=browser.new_context(viewport=dict(width=width,height=900),has_touch=width<768)
                assert context.request.get(base+'/api/session').ok
                if mini:
                    context.add_init_script("document.addEventListener('DOMContentLoaded',()=>document.documentElement.setAttribute('data-miniapp','1'),{once:true})")
                page=context.new_page()
                page.on('pageerror',lambda e:errors.append(str(e)))
                page.route('**/__preview__/notice.css',lambda route:route.fulfill(content_type='text/css',body=''))
                page.goto(base+'/#combination-analysis')
                frame=page.frame_locator('iframe[title="条件中心"]')

                stars=frame.locator('#rows [data-favorite]')
                expect(stars).to_have_count(25)
                expect(stars.first).to_be_enabled()
                # Hold the actual save response so its transient appearance is observable.
                held=[]
                def hold(route):
                    if route.request.method=='PATCH':held.append(route)
                    else:route.continue_()
                page.route('**/api/combination-favorites',hold)
                target=stars.first
                key=target.get_attribute('data-favorite')
                before=stars.evaluate_all(STYLE)
                pressed=target.get_attribute('aria-pressed')
                target.click()
                expect(target).to_be_disabled()
                assert len(held)==1
                during=stars.evaluate_all(STYLE)
                assert during==before,dict(width=width,before=before,during=during)
                assert all(s['background']=='rgba(0, 0, 0, 0)' and s['opacity']=='1' for s in during)
                page.screenshot(path=str(out/f'saving-{width}-{"mini" if mini else "web"}.png'))
                held.pop().continue_()
                expect(target).to_be_enabled()
                expect(target).to_have_attribute('aria-pressed','false' if pressed=='true' else 'true')
                after=stars.evaluate_all(STYLE)
                assert after[1:]==before[1:]
                saved=context.request.get(base+'/api/combination-favorites').json()['keys']
                assert (key in saved)==(pressed=='false')
                # Failure must keep the original icon/state and restore interaction.
                target.click();expect(target).to_be_disabled();assert len(held)==1
                assert stars.evaluate_all(STYLE)==after
                held.pop().fulfill(status=503,json=dict(detail='fixture failure'))
                expect(target).to_be_enabled()
                assert stars.evaluate_all(STYLE)==after
                expect(page.locator('.site-notice-card.is-visible')).to_contain_text('收藏同步失败')
                expect(page.locator('.site-notice-card.is-visible')).to_be_visible()
                # Retry restores the real server value, without altering neighboring stars.
                target.click();expect(target).to_be_disabled();assert len(held)==1
                held.pop().continue_()
                expect(target).to_have_attribute('aria-pressed',pressed)
                expect(target).to_be_enabled()
                assert stars.evaluate_all(STYLE)==before
                page.unroute('**/api/combination-favorites',hold)
                # In the favorites filter, removing a star still removes that row.
                frame.locator('[data-filter="favorites"]').click()
                matching=context.request.get(base+'/api/auto-simulation/filter?filter=favorites').json()['total']
                expect(frame.locator('#list-info')).to_have_text(f'共 {matching} 个条件')
                removed=stars.first.get_attribute('data-favorite')
                stars.first.click()
                expect(frame.locator('#list-info')).to_have_text(f'共 {matching-1} 个条件')
                assert frame.locator('#rows [data-favorite="'+removed+'"]').count()==0
                # Restore only the isolated fixture, so each viewport starts identically.
                session=context.request.get(base+'/api/session').json()
                response=context.request.patch(base+'/api/combination-favorites',data=dict(key=removed,saved=True),headers={'X-CSRF-Token':session['csrf']})
                assert response.ok
                checks.append(dict(width=width,mini=mini,stable_during_save=True,neighboring_stars_unchanged=True,persisted=True,failure_and_retry=True,favorites_removal=True))
                context.close()
        finally:
            browser.close()
    (out/'results.json').write_text(json.dumps(dict(checks=checks,errors=errors),ensure_ascii=False,indent=2),encoding='utf-8')
    assert not errors,errors

"""Shared menus keep selection distinct from pointer/keyboard activity everywhere."""
import json
from pathlib import Path
import tempfile

from playwright.sync_api import expect, sync_playwright

from .browser_condition_analysis import factory
from .browser_support import isolated_server


def colors(option):
    return option.evaluate("e=>[getComputedStyle(e).backgroundColor,getComputedStyle(e).color]")


def test_shared_select_states_in_frames_dynamic_controls_and_dialogs(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, 'tempdir', str(tmp_path))
    out=Path('maintenance/select-interaction-selected-20261206')
    out.mkdir(parents=True, exist_ok=True)
    errors, checks=[], []
    with isolated_server(factory) as (_, base), sync_playwright() as pw:
        browser=pw.chromium.launch(channel='msedge', headless=True)
        try:
            for width, mini in ((1440,False),(390,False),(320,True)):
                context=browser.new_context(viewport=dict(width=width,height=950),has_touch=width<768)
                assert context.request.get(base+'/api/session').ok
                if mini:
                    context.add_init_script("document.addEventListener('DOMContentLoaded',()=>document.documentElement.setAttribute('data-miniapp','1'),{once:true})")
                page=context.new_page()
                page.on('pageerror', lambda error:errors.append(str(error)))
                page.goto(base+'/#combination-backtest?occurrences=100&analyze=1')
                frame=page.frame_locator('iframe[title="条件分析"]')
                expect(frame.locator('#results')).to_be_visible()
                page.evaluate('ServiceNotice.reset()')
                select=frame.locator('#history')
                button=frame.locator('.period-field .desktop-select-button')
                button.click()
                menu=frame.locator('[role="listbox"]')
                expect(menu).to_be_visible()
                # The actual selected row stays blue while another row follows the pointer.
                selected=menu.locator('[aria-selected="true"]')
                other=menu.get_by_role('option',name='500 次',exact=True)
                before=select.input_value()
                other.hover()
                expect(other).to_have_class('is-active')
                assert colors(selected)==['rgb(37, 99, 235)','rgb(255, 255, 255)']
                assert colors(other)==['rgb(232, 241, 255)','rgb(29, 78, 216)']
                expect(select).to_have_value(before)
                assert menu.locator('[role="option"]').evaluate_all("rows=>rows.every(e=>!/[✓✔√]/.test(e.textContent)&&['::before','::after'].every(p=>['none','normal','\"\"'].includes(getComputedStyle(e,p).content)))")
                page.screenshot(path=str(out/f'hover-{width}.png'))
                button.hover()
                expect(menu.locator('.is-active')).to_have_attribute('aria-selected','true')
                other.hover()
                button.press('Enter')
                expect(select).to_have_value('500')
                expect(menu).to_have_count(0)
                frame.locator('#analyze-button').click()
                expect(frame.locator('#results')).to_be_visible()
                button.click()
                expect(menu.locator('[aria-selected="true"]')).to_have_text('500 次')
                button.press('Escape')

                # A control inserted after page load uses the same owner and skips disabled options.
                page.evaluate("""()=>{
                  const host=document.createElement('section');host.id='select-regression';
                  host.style.cssText='position:fixed;top:240px;left:16px;padding:16px;z-index:9999;background:white';
                  host.innerHTML='<label>测试<select id="global-select"><option value="a">甲</option><option value="b" disabled>乙</option><option value="c">丙</option><option value="d">丁</option></select></label>';
                  document.querySelector('#app').prepend(host);
                }""")
                global_select=page.locator('#global-select')
                global_button=page.locator('#select-regression .desktop-select-button')
                expect(global_button).to_be_visible()
                global_button.press('ArrowDown')
                global_menu=page.locator('[role="listbox"]')
                global_button.press('ArrowDown')
                expect(global_menu.locator('.is-active')).to_have_text('丙')
                expect(global_select).to_have_value('a')
                assert colors(global_menu.locator('[aria-selected="true"]'))[0]=='rgb(37, 99, 235)'
                assert colors(global_menu.locator('.is-active'))[0]=='rgb(232, 241, 255)'
                # Touch motion never turns into hover or changes the value.
                global_menu.locator('[role="option"]').nth(3).dispatch_event('pointermove',dict(pointerType='touch'))
                expect(global_menu.locator('.is-active')).to_have_text('丙')
                global_button.press('Enter')
                expect(global_select).to_have_value('c')
                global_button.click()
                page.locator('#select-regression').click(position=dict(x=2,y=2))
                expect(global_menu).to_have_count(0)
                global_select.evaluate('e=>e.disabled=true')
                expect(global_button).to_be_disabled()

                # A modal's top layer and the phone theme cannot override the shared states.
                page.evaluate("""()=>{
                  const d=document.createElement('dialog');d.id='select-test-dialog';
                  d.innerHTML='<select aria-label="弹窗选项"><option value="a">甲</option><option value="b">乙</option></select>';
                  document.querySelector('#app').append(d);d.showModal();
                }""")
                dialog=page.locator('#select-test-dialog')
                dialog_button=dialog.locator('.desktop-select-button')
                expect(dialog_button).to_be_visible()
                page.emulate_media(reduced_motion='reduce')
                dialog_button.click()
                popup=dialog.locator('[role="listbox"]')
                expect(popup).to_be_visible()
                assert popup.evaluate('e=>e.getAnimations().length')==0
                popup.locator('[role="option"]').nth(1).hover()
                assert colors(popup.locator('[aria-selected="true"]'))[0]=='rgb(37, 99, 235)'
                assert colors(popup.locator('.is-active'))[0]=='rgb(232, 241, 255)'
                bounds=popup.bounding_box()
                assert bounds['x']>=0 and bounds['x']+bounds['width']<=width+1
                if width<768:
                    popup.locator('[role="option"]').nth(1).tap()
                else:
                    popup.locator('[role="option"]').nth(1).click()
                expect(dialog.locator('select')).to_have_value('b')
                expect(popup).to_have_count(0)
                dialog.evaluate('e=>e.close()')
                checks.append(dict(width=width,mini=mini,embedded=True,dynamic=True,modal=True,keyboard=True,touch=width<768,reduced_motion=True))
                context.close()
        finally:
            browser.close()
    assert not errors, errors
    (out/'results.json').write_text(json.dumps(dict(checks=checks,errors=errors),ensure_ascii=False,indent=2),encoding='utf-8')

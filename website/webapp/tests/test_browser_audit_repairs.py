"""Regression coverage for live omissions, stable history dialogs and no-op menus."""
from copy import deepcopy
import json
import os
from pathlib import Path
import tempfile

import pytest
from playwright.sync_api import expect, sync_playwright

from .browser_support import isolated_server
from .browser_tail_conditions import factory
from .browser_condition_analysis import factory as analysis_factory


def evidence(name, result):
    out=Path(os.environ.get('W28_OPT_EVIDENCE','maintenance/website-number-analysis-20261211-r91/browser/omissions'))
    out.mkdir(parents=True,exist_ok=True)
    (out/name).write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    return out


@pytest.mark.parametrize('width,guest',[(1440,False),(390,True),(320,False)])
def test_omission_refresh_preserves_cards_and_dialog_size(width,guest,tmp_path,monkeypatch):
    monkeypatch.setattr(tempfile,'tempdir',str(tmp_path))
    with isolated_server(factory) as (app,base),sync_playwright() as pw:
        if guest:app.state.store.put('local_auto_login',False)
        browser=pw.chromium.launch(channel='msedge',headless=True)
        try:
            context=browser.new_context(viewport=dict(width=width,height=950),has_touch=width<768)
            context.request.get(base+'/api/session')
            page=context.new_page();errors=[];held=[];payload=[None]
            page.on('pageerror',lambda error:errors.append(str(error)))
            def omissions(route):
                if payload[0] is None:payload[0]=route.fetch().json()
                route.fulfill(json=payload[0])
            page.route('**/api/public/omissions',omissions)
            page.route('**/api/public/next-draw-history?*',lambda route:held.append(route))
            page.goto(base+'/#omissions')
            expect(page.locator('.om-card')).to_have_count(28)
            expect(page.locator('#page')).not_to_have_attribute('aria-busy','true')
            page.locator('[data-category="tail"]').click()
            card=page.locator('.om-card').first
            card.evaluate('e=>window.savedOmissionCard=e')
            card.click()
            assert card.evaluate('e=>e.tagName')=='ARTICLE'
            expect(page.locator('.nh-dialog')).to_have_count(0)
            assert not held
            payload[0]=deepcopy(payload[0]);payload[0]['last']+=1;payload[0]['total']+=1
            row=payload[0]['dimensions']['tail'][0]
            row['current']=int(row['averageInterval']*2)+1
            page.evaluate('async()=>await refreshVisiblePage()')
            expect(card.locator('.om-current strong')).to_have_text(str(row['current']))
            assert card.evaluate('e=>e===window.savedOmissionCard')
            assert card.evaluate("e=>e.style.getPropertyValue('--om-glass')")!='transparent'
            expect(page.locator('[data-category="tail"]')).to_have_attribute('aria-pressed','true')
            # Unchanged polling must retain the grid nodes without text replacement.
            page.evaluate("""()=>{window.gridChanges=0;new MutationObserver(r=>gridChanges+=r.length)
              .observe(document.querySelector('.om-grid'),{subtree:true,childList:true});}""")
            page.evaluate('async()=>await refreshVisiblePage()')
            assert page.evaluate('gridChanges')==0
            for _ in range(3):card.click()
            page.wait_for_timeout(100)
            assert not held
            expect(page.locator('.nh-dialog')).to_have_count(0)
            assert page.locator('.om-card[aria-haspopup],.om-card[tabindex],button.om-card').count()==0
            assert page.locator('script[src*="history-dialog"]').count()==0
            out=evidence(f'omission-static-{width}.json',dict(width=width,guest=guest,historyRequests=len(held),errors=errors))
            page.screenshot(path=str(out/f'omission-static-{width}.png'))
            page.locator('[data-category="sum"]').click()
            expect(page.locator('.om-card')).to_have_count(28)
            assert not errors,errors
            context.close()
        finally:browser.close()


def test_same_menu_choice_keeps_analysis_page_and_sends_no_events(tmp_path,monkeypatch):
    monkeypatch.setattr(tempfile,'tempdir',str(tmp_path))
    with isolated_server(analysis_factory) as (_,base),sync_playwright() as pw:
        browser=pw.chromium.launch(channel='msedge',headless=True)
        try:
            context=browser.new_context(viewport=dict(width=1440,height=950))
            context.request.get(base+'/api/session')
            page=context.new_page();requests=[]
            page.on('request',lambda request:requests.append(request.url) if '/occurrences.json?' in request.url else None)
            page.goto(base+'/#combination-backtest')
            frame=page.frame_locator('iframe[title="条件分析"]')
            expect(frame.locator('#results')).to_be_visible()
            frame.locator('#detail-next').click()
            expect(frame.locator('#detail-page')).to_have_text('2 / 5')
            select=frame.locator('#history');button=frame.locator('.period-field .desktop-select-button')
            select.evaluate("e=>{window.choiceEvents=[];for(const type of ['input','change'])e.addEventListener(type,()=>choiceEvents.push(type));}")
            before=len(requests)
            button.click();frame.locator('[role="listbox"] [aria-selected="true"]').click()
            button.click();button.press('Enter')
            page.wait_for_timeout(150)
            expect(frame.locator('#detail-page')).to_have_text('2 / 5')
            assert len(requests)==before
            assert select.evaluate('()=>choiceEvents')==[]
            button.click();button.press('ArrowDown');button.press('Enter')
            expect(select).to_have_value('200')
            frame.locator('#analyze-button').click()
            expect(frame.locator('#detail-page')).to_have_text('1 / 10')
            assert select.evaluate('()=>choiceEvents')==['input','change']
            evidence('select-noop-fixed.json',dict(same_choice_extra_requests=0,same_choice_events=[],changed_choice_events=['input','change']))
            context.close()
        finally:browser.close()


def test_sum_omission_card_opens_and_analyzes_that_sum(tmp_path,monkeypatch):
    monkeypatch.setattr(tempfile,'tempdir',str(tmp_path))
    with isolated_server(factory) as (app,base),sync_playwright() as pw:
        browser=pw.chromium.launch(channel='msedge',headless=True)
        try:
            context=browser.new_context(viewport=dict(width=1440,height=950))
            context.request.get(base+'/api/session')
            page=context.new_page()
            page.goto(base+'/#omissions')
            expect(page.locator('.om-card')).to_have_count(28)
            page.locator('.om-card[data-family="sum"][data-number="0"]').click()
            expect(page).to_have_url(base+'/#combination-backtest?condition=sum:0&analyze=1')
            frame=page.frame_locator('iframe[title="条件分析"]')
            expect(frame.locator('#leg-count')).to_have_value('1')
            expect(frame.locator('#number-1')).to_have_value('00')
            expect(frame.locator('#results')).to_be_visible()
            context.close()
        finally:browser.close()

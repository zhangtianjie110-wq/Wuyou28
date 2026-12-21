'use strict';
const fs=require('node:fs'),assert=require('node:assert/strict');
const origin=process.env.W28_AUDIT_BASE||'http://127.0.0.1:8898';
const {chromium}=require('C:/Users/Administrator/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');
(async()=>{const browser=await chromium.launch({headless:true,channel:'msedge'});try{
 const page=await browser.newPage({viewport:{width:1440,height:1100}}),errors=[];page.on('pageerror',e=>errors.push(e.message));
 await page.goto(origin+'/#trends');
 await page.locator('.tr-records tr').nth(19).waitFor();
 assert.deepEqual(await page.locator('.tr-table thead th').allTextContents(),['期号','开奖时间','开奖结果','结果','盈亏']);
 assert.equal(await page.locator('.tr-records tr').count(),20);assert.equal(await page.locator('.tr-result-tags span').count(),60);
 assert.equal(await page.locator('.tr-summary, #trend-limit').count(),0);assert.ok(!(await page.locator('.tr-table').innerText()).includes('未开奖'));
 assert.equal(await page.locator('#dh-dialog,#dh-toggle,.live-progress-track').count(),0);
 const response=await page.request.get(origin+'/api/public/trends?limit=20'),rows=(await response.json()).items;
 const bets=await page.request.get(origin+'/api/trend-orders?issues='+rows.map(r=>r.nbr).join(','));assert.equal(bets.status(),200);
 for(let i=0;i<rows.length;i++){
  const row=page.locator('.tr-records tr').nth(i),actual=rows[i];
  assert.equal(await row.locator('.tr-issue').innerText(),actual.nbr);
  assert.match(await row.locator('.tr-time').innerText(),/^\d\d-\d\d \d\d:\d\d$/);
  assert.equal(Number(await row.locator('.tr-total').innerText()),actual.result);
  assert.deepEqual(await row.locator('.tr-result-tags span:not(.tr-shape)').allTextContents(),[actual.result>=14?'大':'小',actual.result%2?'单':'双']);
 }
 const pending=await page.evaluate(row=>{const wrap=document.createElement('div');wrap.innerHTML=DrawTrends.render({items:[{nbr:'9999999',result:null,number:'未开奖'},{nbr:'9999998',result:null,number:''},row]},25);return {count:wrap.querySelectorAll('.tr-records tr').length,text:wrap.textContent}},rows[0]);
 assert.equal(pending.count,1);assert.ok(!pending.text.includes('9999999'));
 for(const width of [1024,1440,1920]){await page.setViewportSize({width,height:1100});assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));assert.ok(await page.locator('.tr-table').evaluate(e=>e.scrollWidth<=e.clientWidth+1));}
 await page.setViewportSize({width:1200,height:1100});await page.locator('.tr-table').scrollIntoViewIfNeeded();
 fs.mkdirSync('previews/trends-ledger-20261114',{recursive:true});await page.screenshot({path:'previews/trends-ledger-20261114/desktop.png',fullPage:true});
 assert.deepEqual(errors,[]);console.log('PASS: completed draws only, 20 rows, complete results/time/traits, private totals, desktop widths');
}finally{await browser.close()}})().catch(e=>{console.error(e);process.exitCode=1});

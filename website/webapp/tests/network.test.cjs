const {test}=require('node:test');
const assert=require('node:assert/strict');
require('../static/network.js');
const {singleFlight,requestJSON}=globalThis.WebsiteNetwork;

test('malformed successful replies reject without retrying or exposing response bodies',async()=>{
  const original=globalThis.fetch,metrics=globalThis.WebsitePerformance;
  let calls=0;const outcomes=[];
  globalThis.WebsitePerformance={endpoint:()=>'/write',start:()=>outcome=>outcomes.push(outcome)};
  globalThis.fetch=async()=>{calls++;return {ok:true,status:200,json:async()=>{throw new SyntaxError('private response body');}};};
  try{
    await assert.rejects(requestJSON('/write',{method:'POST'}),error=>/服务响应不完整/.test(error.message)&&!error.message.includes('private'));
    assert.equal(calls,1);assert.deepEqual(outcomes,['invalid-json']);
    globalThis.fetch=async()=>({ok:false,status:502,json:async()=>{throw Error('proxy HTML');}});
    const result=await requestJSON('/read');
    assert.equal(result.response.status,502);assert.equal(result.result.detail,'服务响应不完整，请重试');
  }finally{globalThis.fetch=original;globalThis.WebsitePerformance=metrics;}
});

test('polling skips overlaps, waits for all work, and resumes after failure',async()=>{
  let release,calls=0;
  const gate=new Promise(resolve=>release=resolve);
  const refresh=singleFlight(async()=>{calls++;await gate;throw new Error('offline');});
  const first=refresh();
  await Promise.all([refresh(),refresh(),refresh()]);
  assert.equal(calls,1);
  release();
  await assert.rejects(first,/offline/);
  await assert.rejects(refresh(),/offline/);
  assert.equal(calls,2);
});

test('timeout covers a stalled JSON body and never retries writes',async()=>{
  let calls=0;
  const original=globalThis.fetch;
  globalThis.fetch=async(_url,options)=>{
    calls++;assert.equal(options.method,'POST');
    return {json:()=>new Promise((_resolve,reject)=>options.signal.addEventListener('abort',()=>reject(new Error('aborted')),{once:true}))};
  };
  try{
    await assert.rejects(requestJSON('/write',{method:'POST'},15),/请求超时/);
    assert.equal(calls,1);
  }finally{globalThis.fetch=original;}
});

test('external cancellation propagates and successful requests retain results',async()=>{
  const original=globalThis.fetch,external=new AbortController();
  globalThis.fetch=async(_url,options)=>new Promise((_resolve,reject)=>{
    if(options.signal.aborted)reject(new Error('cancelled'));
    else options.signal.addEventListener('abort',()=>reject(new Error('cancelled')),{once:true});
  });
  try{
    const pending=requestJSON('/read',{signal:external.signal},1000);
    external.abort();
    await assert.rejects(pending,/cancelled/);
    globalThis.fetch=async()=>({ok:true,json:async()=>({value:7})});
    assert.deepEqual((await requestJSON('/read')).result,{value:7});
  }finally{globalThis.fetch=original;}
});

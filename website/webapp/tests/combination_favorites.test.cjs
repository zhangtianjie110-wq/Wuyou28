'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const flush=async()=>{for(let i=0;i<5;i++)await new Promise(resolve=>setImmediate(resolve));};

async function fixture(){
  const handlers={},storage=new Map(),reads=[];
  const storageKey='wuyou28:combination-favorites:7';
  let saved=['sum:0'],pending=null;
  const window={location:{pathname:'/combination/auto-simulation.html'},addEventListener:(name,fn)=>handlers[name]=fn,dispatchEvent(){}};
  const context={window,Event,AbortSignal,
    document:{hidden:false,body:{append(){}},createElement:()=>({setAttribute(){},style:{}}),querySelectorAll:()=>[],addEventListener(){}},
    localStorage:{getItem:key=>storage.get(key)??null,setItem:(key,value)=>storage.set(key,value)},
    setInterval:()=>1,clearInterval(){},
    fetch:async(url,options)=>{
      reads.push([url,options?.method||'GET']);
      if(url==='/api/session')return {ok:true,json:async()=>({user:{id:7},csrf:'fixture'})};
      return pending?pending():{ok:true,json:async()=>({initialized:true,keys:saved})};
    }};
  vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../combination_assets/combination-favorites.js'),'utf8'),context);
  await flush();
  return {api:window.CombinationFavorites,storage,storageKey,reads,
    refresh:()=>handlers['combination-resume'](),
    storageEvent:key=>handlers.storage({key}),
    block:()=>{let resolve;pending=()=>new Promise(done=>resolve=done);return keys=>{pending=null;resolve({ok:true,json:async()=>({initialized:true,keys})});};}};
}

test('a slow favorites GET cannot undo a newer change from another tab',async()=>{
  const f=await fixture(),complete=f.block();f.refresh();await flush();
  f.storage.set(f.storageKey,JSON.stringify(['sum:27']));f.storageEvent(f.storageKey);
  assert.match(f.api.button('sum:27','fixture'),/aria-pressed="true"/);
  complete(['sum:0']);await flush();
  assert.match(f.api.button('sum:27','fixture'),/aria-pressed="true"/);
  assert.deepEqual(JSON.parse(f.storage.get(f.storageKey)),['sum:27']);
  assert.ok(f.reads.every(([,method])=>method==='GET'));
});

test('another account storage event does not invalidate the current account read',async()=>{
  const f=await fixture(),complete=f.block();f.refresh();await flush();
  f.storage.set('wuyou28:combination-favorites:8',JSON.stringify(['sum:27']));
  f.storageEvent('wuyou28:combination-favorites:8');complete(['sum:27']);await flush();
  assert.match(f.api.button('sum:27','fixture'),/aria-pressed="true"/);
  assert.deepEqual(JSON.parse(f.storage.get(f.storageKey)),['sum:27']);
});

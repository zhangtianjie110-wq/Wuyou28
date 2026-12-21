'use strict';

// Keep each background refresh bounded and prevent overlapping polling rounds.
globalThis.WebsiteNetwork = (() => {
  async function requestJSON(url, options={}, timeoutMs=30000) {
    const metrics=globalThis.WebsitePerformance;
    const finish=metrics?.start('request',metrics.endpoint(url));
    let outcome='ok',status=0;
    const controller=new AbortController(), external=options.signal;
    const abort=()=>controller.abort(external.reason);
    if(external?.aborted)abort();else external?.addEventListener('abort',abort,{once:true});
    let timedOut=false;
    const timer=setTimeout(()=>{timedOut=true;controller.abort();},timeoutMs);
    try {
      const response=await fetch(url,{...options,signal:controller.signal});
      status=response.status||0;if(!response.ok)outcome='http-error';
      let result;
      try{result=await response.json();}
      catch(error){
        if(controller.signal.aborted)throw error;
        outcome='invalid-json';
        if(response.ok)throw new Error('服务响应不完整，请刷新状态后再确认操作');
        result={detail:'服务响应不完整，请重试'};
      }
      return {response,result};
    }catch(error){
      outcome=timedOut?'timeout':external?.aborted?'cancelled':outcome==='invalid-json'?'invalid-json':'network';
      if(timedOut)throw new Error('请求超时，请刷新状态后再确认操作');
      throw error;
    }finally{
      clearTimeout(timer);external?.removeEventListener('abort',abort);
      finish?.(outcome,{status});
    }
  }
  function singleFlight(work) {
    let running=false;
    return async(...args)=>{
      if(running)return;
      running=true;
      try{return await work(...args);}finally{running=false;}
    };
  }
  return {requestJSON,singleFlight};
})();

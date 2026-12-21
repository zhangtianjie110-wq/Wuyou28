'use strict';
// Templates keep optional scripts out of the initial fetch/execute path.
window.PageModules=(()=>{
  const pending=new Map();
  function one(name){
    if(pending.has(name))return pending.get(name);
    const finish=globalThis.WebsitePerformance?.start('module',name);
    const promise=new Promise((resolve,reject)=>{
      const source=[...document.querySelector('#page-module-assets').content.querySelectorAll('script')].find(s=>s.dataset.module===name);
      if(!source){reject(Error('页面资源未配置，请刷新页面'));return;}
      const script=document.createElement('script');
      for(const attr of source.attributes)if(attr.name!=='defer')script.setAttribute(attr.name,attr.value);
      let settled=false;
      const fail=()=>{if(settled)return;settled=true;clearTimeout(timer);script.remove();reject(Error('页面资源加载失败，请重新加载'));};
      const timer=setTimeout(fail,15000);
      script.onload=()=>{if(settled)return;settled=true;clearTimeout(timer);resolve();};script.onerror=fail;
      document.head.append(script);
    }).then(value=>{finish?.();return value;}).catch(error=>{finish?.('error');pending.delete(name);throw error;});
    pending.set(name,promise);return promise;
  }
  async function load(names){await Promise.all(names.map(one));}
  return {load};
})();

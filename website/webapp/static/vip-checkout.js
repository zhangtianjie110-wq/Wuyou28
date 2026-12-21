'use strict';
(()=>{
  const $=selector=>document.querySelector(selector);
  const put=(selector,text)=>{const el=$(selector);if(el.textContent!==text)el.textContent=text;};
  let csrf='',order=null,watcher=null;
  const feedback=text=>{ $('[data-feedback]').textContent=text;$('[data-feedback]').hidden=false; };
  async function api(url,options={}){
    const response=await fetch(url,{credentials:'same-origin',cache:'no-store',...options,headers:{'Accept':'application/json','Content-Type':'application/json','X-CSRF-Token':csrf}});
    const value=await response.json().catch(()=>({detail:'服务响应不完整，请重试'}));
    if(!response.ok)throw new Error(response.status===401?'登录已失效，请返回无忧28重新登录':value.detail||'查询失败，请稍后重试');
    return value;
  }
  function render(value){
    order=value;const pending=value.display_status==='pending';
    $('[data-content]').hidden=false;
    put('[data-currency]',value.method==='usdt'?'USDT-TRC20':'TRX');
    const badge=$('[data-currency-icon]');badge.textContent=value.method==='usdt'?'₮':'△';badge.classList.toggle('trx',value.method==='trx');
    const qr=$('[data-qr]');if(!qr.src.endsWith(value.qr_url))qr.src=value.qr_url;
    $('.qr').hidden=!pending;
    const exact=String(value.amount).replace(/(\.\d*?[1-9])0+$|\.0+$/,'$1');
    put('[data-amount]',`${value.price_usdt} USDT`);
    put('[data-plan]',`${value.name} · ${value.days}天`);
    put('[data-total]',`${value.price_usdt} USDT`);
    put('[data-address]',value.address);
    put('[data-exact]',`${exact} ${value.currency}`);
    put('[data-order]',value.id);
    put('[data-time]',pending?value.countdown:'—');
    put('[data-status]',value.status_label);
    $('[data-paid]').hidden=value.status!=='paid';
    put('[data-paid]',`到账已确认，VIP有效期至 ${value.expiry_text}`);
    $('[data-copy-address]').disabled=!pending;$('[data-copy-amount]').disabled=!pending;
    $('[data-check]').disabled=value.status==='paid'||value.status==='cancelled';
    put('[data-help]',pending?`仅支持TRON网络的${value.method==='usdt'?'USDT（TRC20）':'TRX'}。请按精确数量付款，订单含尾差优惠；${value.method==='trx'?`汇率已锁定为1 TRX = ${value.rate} USDT。`:''}链上确认后自动开通，请勿重复付款。`:(value.status==='paid'?'会员已自动开通，可返回无忧28使用。':'请勿向本订单继续付款。有效期内已转出的款项，系统仍会核验链上确认记录。'));
    if(value.verification_error)feedback(value.verification_error);
  }
  document.addEventListener('click',async event=>{
    const button=event.target.closest('button');if(!button||!order)return;
    if(button.matches('[data-copy-address],[data-copy-amount]')){
      try{await navigator.clipboard.writeText(button.hasAttribute('data-copy-address')?order.address:order.amount);feedback('已复制');}
      catch{feedback('复制失败，请手动复制上方内容');}return;
    }
    if(button.hasAttribute('data-check')){
      button.disabled=true;button.textContent='正在核验…';
      try{const success=await watcher.refresh(true);if(success&&order.status!=='paid')feedback(order.verification_error||'暂未查到已确认到账，系统会继续自动核验，请勿重复付款');}
      finally{button.textContent='我已支付，核验到账';button.disabled=order.status==='paid'||order.status==='cancelled';}
    }
  });
  async function start(){
    try{
      const id=location.pathname.split('/').pop();
      const [session,initial]=await Promise.all([api('/api/session'),api('/api/vip/orders/'+encodeURIComponent(id))]);
      csrf=session.csrf;
      watcher=VipPayment.watch(initial,{api,onUpdate:render,onError:feedback,onPaid:()=>feedback('付款已核验，会员已自动开通')});
    }catch(error){$('[data-error]').textContent=error.message;$('[data-error]').hidden=false;}
  }
  window.addEventListener('pagehide',()=>watcher?.stop());
  window.addEventListener('pageshow',event=>{if(event.persisted)void start();});
  void start();
})();

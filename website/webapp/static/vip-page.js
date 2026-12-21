'use strict';
window.VipPage=(()=>{
  const plans=[['天卡',1,4],['周卡',7,25],['月卡',30,78],['季卡',90,208],['年卡',365,788]];
  const methods=[['usdt','USDT-TRC20支付'],['trx','TRX支付']];
  const usdtIcon='<svg class="vp-usdt-icon" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="12" fill="#26a17b"/><path fill="#fff" d="M13.44 10.94V9.35h3.64V6.92H6.92v2.43h3.64v1.59c-2.96.13-5.18.72-5.18 1.42s2.22 1.29 5.18 1.43v5.09h2.88v-5.09c2.95-.14 5.17-.72 5.17-1.43s-2.22-1.29-5.17-1.42ZM12 13.03c-3.28 0-5.94-.47-5.94-1.06 0-.51 2.04-.94 4.5-1.04v1.73c.47.02.95.04 1.44.04s.98-.02 1.44-.04v-1.73c2.46.1 4.49.53 4.49 1.04 0 .59-2.65 1.06-5.93 1.06Z"/></svg>';
  const trxIcon='<svg class="vp-trx-icon" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="12" fill="#ef0027"/><path d="m6 5 12 3-7 12L6 5Zm0 0 8 5 4-2m-4 2-3 10" fill="none" stroke="#fff" stroke-width="1.1" stroke-linecap="round" stroke-linejoin="round"/></svg>';
  const priceMarkup=(value,total=false)=>`<span class="vp-price"><b${total?' data-vip-total':''}>${value}</b><span class="vp-currency">USDT</span>${usdtIcon}</span>`;
  const symbols={crown:'<path d="m3 7 4.5 3L12 4l4.5 6L21 7l-2 11H5Z" fill="currentColor"/><path d="M6 21h12"/>',trophy:'<path d="M8 3h8v6a4 4 0 0 1-8 0V3Zm0 2H4v3a4 4 0 0 0 4 4m8-7h4v3a4 4 0 0 1-4 4m-4 1v6m-4 2h8"/>',algorithms:'<path d="m12 3 9 5-9 5-9-5 9-5Zm-9 9 9 5 9-5M3 16l9 5 9-5"/>',backtest:'<path d="M3 11a9 9 0 1 1 2.6 7M3 4v7h7m2-4v5l3 2"/>',stats:'<path d="M4 20V10m8 10V4m8 16v-7M2 21h20"/>'};
  const icon=key=>`<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${symbols[key]}</svg>`;
  const benefits=[['backtest','条件分析','复盘与对比'],['stats','条件中心','多维数据查看']];
  let controller=null,identity=null,selectedPlan=2,selectedMethod='usdt',paymentDialog=null,watcher=null,closeTimer=null;
  function unmount(){watcher?.stop();watcher=null;clearTimeout(closeTimer);if(paymentDialog?.open)paymentDialog.close();paymentDialog=null;controller?.abort();controller=null;}
  function mount(host,{user,api,onLogin}){
    unmount();
    if(identity!==(user?.id??null)){identity=user?.id??null;selectedPlan=2;selectedMethod='usdt';}
    controller=new AbortController();
    const member=VipIdentity.active(user),[name,days,amount]=plans[selectedPlan];
    const expiryValue=Number(user?.vip_expires),expiry=expiryValue>0&&Number.isFinite(new Date(expiryValue*1000).getTime())?new Date(expiryValue*1000).toLocaleDateString('zh-CN',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit'}):'';
    const renewal=member||!!expiry;
    const methodName=methods.find(([id])=>id===selectedMethod)[1];
    host.innerHTML=`<div class="vip-preview vp-one">
      <div class="vp-hero vp-hero-revised vh-b"><div class="vh-title"><span class="vh-title-icon">${icon('crown')}</span><div><h1>${renewal?'续费VIP':'开通VIP'}</h1><p>${member?'续费时长将接续当前有效期，权益不中断':'选择适合你的会员时长，体验更多专属功能'}</p></div></div><div class="vh-b-status"><span>当前会员状态</span><strong>${member?'VIP会员':'未开通VIP'}</strong>${expiry?`<small>${member?'有效期至':'已到期'} ${expiry}</small>`:''}</div></div>
      <div class="vp-benefits">${benefits.map(([key,title,text])=>`<div class="vp-benefit"><span class="vp-icon">${icon(key)}</span><div><h3>${title}</h3><p>${text}</p></div></div>`).join('')}</div>
      <section class="vp-section" aria-labelledby="vip-plans-title"><div class="vp-section-head"><h2 id="vip-plans-title">选择套餐</h2><span class="vp-muted">按需选择，时长清楚</span></div><div class="vp-plans">${plans.map(([title,duration,price],index)=>`<button type="button" class="vp-plan${index===selectedPlan?' selected':''}" data-vip-plan="${index}" aria-pressed="${index===selectedPlan}"><h3>${title}</h3><small>有效期 ${duration} 天</small>${priceMarkup(price)}<em>约 ${(price/duration).toLocaleString('en-US',{useGrouping:false,maximumFractionDigits:0,roundingMode:'trunc'})} USDT/天</em>${index===2?'<span class="vp-tag">推荐</span>':''}</button>`).join('')}</div></section>
      <section class="vp-section" aria-labelledby="vip-methods-title"><div class="vp-section-head"><h2 id="vip-methods-title">支付方式</h2><span class="vp-muted">选择你习惯的方式</span></div><div class="vp-payments">${methods.map(([id,title])=>`<button type="button" class="vp-payment${id===selectedMethod?' selected':''}" data-vip-payment="${id}" aria-pressed="${id===selectedMethod}"><span class="vp-pay-icon" aria-hidden="true">${id==='trx'?trxIcon:usdtIcon}</span>${title}</button>`).join('')}</div></section>
      <div class="vp-checkout"><div class="vp-order-info"><span class="vp-muted">已选套餐</span><strong data-vip-selected-name>${name} · ${days}天</strong>${priceMarkup(amount,true)}<span class="vp-muted" data-vip-selected-payment>${methodName}</span></div><button type="button" class="vp-action" data-vip-open>${renewal?'立即续费':'立即开通'} <span aria-hidden="true">→</span></button></div>
      <div class="vp-resume" hidden><span data-resume-label></span><button type="button" class="button" data-vip-resume>继续支付</button></div><p class="vp-payment-notice" role="status" aria-live="polite" hidden></p>
      <p class="vp-footnote">${member?'到账确认后，从当前会员到期日延长所选时长。':'到账确认后开始计算所选会员时长。'}</p>
    </div>
    <dialog class="vp-order-dialog" aria-labelledby="vip-order-title" aria-describedby="vip-order-help">
      <div class="vp-order-head"><h2 id="vip-order-title">支付订单</h2><button type="button" class="dialog-close" data-vip-transfer-close aria-label="关闭订单弹窗">×</button></div>
      <div class="vp-order-body"><div class="vp-order-clock"><span>支付倒计时</span><strong data-order-time>30:00</strong></div>
      <div class="vp-order-number"><span>订单号</span><b data-order-id></b><button type="button" data-vip-copy-order aria-label="复制订单号">复制</button></div>
      <p class="vp-order-summary" data-order-summary></p><p class="vp-order-status" data-order-status role="status"></p>
      <p id="vip-order-help">请在倒计时结束前完成支付，链上确认到账后自动开通。付款数量以支付页面为准，请勿重复付款。</p>
      <a class="vp-order-link" data-order-link target="_blank" rel="noopener">打开支付页面</a>
      <div class="vp-order-actions"><button type="button" class="button" data-vip-cancel>取消订单</button><button type="button" class="primary" data-vip-check>已支付，核验到账</button></div>
      <p class="vp-transfer-feedback" role="status" aria-live="polite" hidden></p></div>
    </dialog>`;
    paymentDialog=host.querySelector('.vp-order-dialog');
    const dialog=paymentDialog,opener=host.querySelector('[data-vip-open]'),signal=controller.signal;
    if(!user){opener.innerHTML='登录后开通 <span aria-hidden="true">→</span>';host.querySelector('.vh-b-status strong').textContent='未登录';}
    let activeOrder=null;
    const feedback=text=>{const el=dialog.querySelector('.vp-transfer-feedback');el.textContent=text;el.hidden=false;};
    const notice=text=>{const el=host.querySelector('.vp-payment-notice');el.textContent=text;el.hidden=false;};
    dialog.addEventListener('close',()=>{if(opener.isConnected)opener.focus({preventScroll:true});},{signal});
    function updateOrder(order){
      if(signal.aborted)return;
      activeOrder=order;
      const pending=order.display_status==='pending',paid=order.status==='paid';
      dialog.querySelector('[data-order-id]').textContent=order.id;
      dialog.querySelector('[data-order-time]').textContent=pending?order.countdown:(paid?'已到账':'已结束');
      dialog.querySelector('[data-order-summary]').textContent=`${order.name} · ${order.days}天 · ${order.price_usdt} USDT`;
      dialog.querySelector('[data-order-status]').textContent=paid?`VIP有效期至 ${order.expiry_text}`:order.status_label;
      const link=dialog.querySelector('[data-order-link]');link.href=order.checkout_url;link.hidden=!pending;
      dialog.querySelector('[data-vip-cancel]').disabled=!pending;
      dialog.querySelector('[data-vip-check]').disabled=paid||order.status==='cancelled';
      host.querySelector('.vp-resume').hidden=!pending;
      host.querySelector('[data-resume-label]').textContent=`有一笔待支付的${order.name}订单`;
      if(order.verification_error)feedback(order.verification_error);
    }
    function track(order){
      watcher?.stop();
      watcher=VipPayment.watch(order,{api,onUpdate:updateOrder,onError:feedback,onPaid:async()=>{
        notice('到账已确认，VIP已自动开通');
        host.querySelector('.vh-b-status strong').textContent='VIP会员';
        try{const data=await api('/api/account',{signal});if(!signal.aborted)window.dispatchEvent(new CustomEvent('vip-membership-updated',{detail:data.user}));}catch{}
        closeTimer=setTimeout(()=>{if(!signal.aborted&&dialog.open)dialog.close();},1800);
      }});
    }
    async function showPayment(resume=false){
      if(!user){onLogin?.();return;}
      opener.disabled=true;
      try{
        const order=resume?activeOrder:await api('/api/vip/orders',{method:'POST',body:JSON.stringify({plan:selectedPlan,method:selectedMethod}),signal});
        if(signal.aborted||!order)return;
        clearTimeout(closeTimer);track(order);dialog.querySelector('.vp-transfer-feedback').hidden=true;
        if(!dialog.open)dialog.showModal();
        dialog.querySelector('[data-vip-transfer-close]').focus({preventScroll:true});
      }catch(error){if(!signal.aborted)notice(error.message);}
      finally{if(!signal.aborted)opener.disabled=false;}
    }
    if(user)void api('/api/vip/orders/current',{signal}).then(({order})=>{if(!signal.aborted&&order&&!activeOrder)track(order);}).catch(()=>{});
    host.addEventListener('click',async event=>{
      const button=event.target.closest('button');if(!button||!host.contains(button))return;
      if(button.hasAttribute('data-vip-transfer-close')){dialog.close();return;}
      if(button.hasAttribute('data-vip-copy-order')){
        if(!activeOrder)return;
        try{await navigator.clipboard.writeText(activeOrder.id);feedback('订单号已复制');}catch{feedback('复制失败，请手动复制上方订单号');}return;
      }
      if(button.hasAttribute('data-vip-resume')){await showPayment(true);return;}
      if(button.hasAttribute('data-vip-check')){
        button.disabled=true;button.textContent='正在核验…';
        try{const success=await watcher?.refresh(true);if(success&&activeOrder?.status!=='paid')feedback(activeOrder?.verification_error||'暂未查到已确认到账，系统会继续自动核验，请勿重复付款');}
        finally{if(!signal.aborted){button.textContent='已支付，核验到账';button.disabled=['paid','cancelled'].includes(activeOrder?.status);}}return;
      }
      if(button.hasAttribute('data-vip-cancel')){
        if(!activeOrder)return;
        button.disabled=true;
        try{
          const order=await api('/api/vip/orders/'+activeOrder.id+'/cancel',{method:'POST',body:'{}',signal});
          if(!signal.aborted){watcher?.update(order);if(order.status!=='paid')feedback('订单已取消，请勿继续付款');}
        }catch(error){if(!signal.aborted){feedback(error.message);button.disabled=false;}}return;
      }
      const notice=host.querySelector('.vp-payment-notice');
      if(button.hasAttribute('data-vip-plan')){
        const index=Number(button.dataset.vipPlan);if(!plans[index])return;
        selectedPlan=index;
        host.querySelectorAll('[data-vip-plan]').forEach(el=>{const selected=Number(el.dataset.vipPlan)===index;el.classList.toggle('selected',selected);el.setAttribute('aria-pressed',String(selected));});
        const [title,duration,price]=plans[index];
        host.querySelector('[data-vip-selected-name]').textContent=`${title} · ${duration}天`;
        host.querySelector('[data-vip-total]').textContent=price;notice.hidden=true;
      }else if(button.hasAttribute('data-vip-payment')){
        const choice=methods.find(([id])=>id===button.dataset.vipPayment);if(!choice)return;
        selectedMethod=choice[0];
        host.querySelectorAll('[data-vip-payment]').forEach(el=>{const selected=el.dataset.vipPayment===selectedMethod;el.classList.toggle('selected',selected);el.setAttribute('aria-pressed',String(selected));});
        host.querySelector('[data-vip-selected-payment]').textContent=choice[1];notice.hidden=true;
      }else if(button.hasAttribute('data-vip-open')){
        await showPayment();
      }
    },{signal:controller.signal});
  }
  return {mount,unmount};
})();

'use strict';
window.VipPayment=(()=>{
  const labels={pending:'等待付款',paid:'已到账，VIP已开通',expired:'订单已过期',cancelled:'订单已取消'};
  const expiry=value=>new Date(value*1000).toLocaleString('zh-CN',{hour12:false});
  function watch(initial,{api,onUpdate,onPaid,onError}){
    let order=initial,stopped=false,pollTimer,tickTimer,busy=false,paid=false;
    let offset=order.server_time*1000-Date.now();
    const controller=new AbortController();
    function render(){
      if(stopped)return;
      const remaining=Math.max(0,Math.ceil((order.expires*1000-Date.now()-offset)/1000));
      const countdown=`${String(Math.floor(remaining/60)).padStart(2,'0')}:${String(remaining%60).padStart(2,'0')}`;
      const status=order.status==='pending'&&!remaining?'expired':order.status;
      onUpdate({...order,display_status:status,status_label:labels[status],countdown,expiry_text:order.vip_expires?expiry(order.vip_expires):''});
      if(order.status==='paid'&&!paid){paid=true;void onPaid?.(order);}
    }
    function update(value){
      order=value;offset=order.server_time*1000-Date.now();render();
    }
    async function refresh(manual=false){
      if(stopped||busy||order.status==='paid')return false;
      busy=true;
      try{
        const url='/api/vip/orders/'+order.id+(manual?'/check':'');
        const value=await api(url,{method:manual?'POST':'GET',...(manual?{body:'{}'}:{}),signal:controller.signal});
        if(!stopped)update(value);
        return true;
      }catch(error){if(!stopped&&error.name!=='AbortError')onError?.(error.message);return false;}
      finally{busy=false;}
    }
    async function poll(){
      if(stopped)return;
      if(!document.hidden)await refresh();
      if(!stopped&&order.status!=='paid')pollTimer=setTimeout(poll,10000);
    }
    function visible(){if(!document.hidden)void refresh();}
    document.addEventListener('visibilitychange',visible,{signal:controller.signal});
    render();tickTimer=setInterval(render,1000);pollTimer=setTimeout(poll,10000);
    return {refresh,update,stop(){stopped=true;controller.abort();clearTimeout(pollTimer);clearInterval(tickTimer);}};
  }
  return {watch};
})();

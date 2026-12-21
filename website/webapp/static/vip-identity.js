'use strict';
// Membership is independent of account administration privileges.
window.VipIdentity=Object.freeze({
  active:user=>user?.is_vip===true,
  apply(container,user){
    const active=this.active(user),label=active?'VIP会员':'未开通VIP';
    container.dataset.vip=active?'active':'inactive';
    const expires=Number(user?.vip_expires),hasExpiry=Number.isFinite(expires)&&expires>0&&Number.isFinite(new Date(expires*1000).getTime());
    const expiry=hasExpiry?new Date(expires*1000).toLocaleDateString('zh-CN',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit'}):'';
    container.querySelectorAll('[data-vip-membership-status]').forEach(node=>{node.textContent=active?'已开通':hasExpiry?'已到期':'未开通';});
    container.querySelectorAll('[data-vip-membership-note]').forEach(node=>{node.textContent=active?(expiry?'有效期至 '+expiry:'会员权益已生效'):(hasExpiry?'会员已于 '+expiry+' 到期，续费后继续使用会员功能':'开通会员，使用更多条件中心与条件分析功能');});
    container.querySelectorAll('[data-vip-membership-action]').forEach(node=>{node.textContent=active||hasExpiry?'续费会员':'开通会员';});
    container.querySelectorAll('.vip-mark').forEach(mark=>{
      mark.setAttribute('aria-label',label);
    });
  }
});

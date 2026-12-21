'use strict';
globalThis.ServiceNotice=(()=>{
  let overview=null,failed=false,lastSuccess=0;
  const notices=new Map(),queue=[];
  let current=null,hideTimer=null,exitTimer=null,entrance=null;
  const icon='<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 11v6m0-10v.1"/></svg>';
  function next(){
    const node=document.querySelector('#service-notice');
    if(!node||current||!queue.length)return;
    current=queue.shift();const notice=notices.get(current);
    if(!notice){current=null;next();return;}
    const card=document.createElement('div');card.className='site-notice-card';
    const badge=document.createElement('span');badge.className='site-notice-icon';badge.innerHTML=icon;
    const title=document.createElement('strong');title.className='site-notice-title';title.textContent=notice.title;
    const text=document.createElement('span');text.className='site-notice-text';text.textContent=notice.text;
    card.append(badge,title,text);
    if(notice.meta){const meta=document.createElement('span');meta.className='site-notice-meta';meta.textContent=notice.meta;card.append(meta);}
    node.replaceChildren(card);node.hidden=false;
    entrance=requestAnimationFrame(()=>{entrance=null;getComputedStyle(card).opacity;card.classList.add('is-visible');hideTimer=setTimeout(dismiss,4000);});
  }
  function dismiss(){
    clearTimeout(hideTimer);clearTimeout(exitTimer);cancelAnimationFrame(entrance);entrance=null;
    const node=document.querySelector('#service-notice');
    node?.firstElementChild?.classList.remove('is-visible');
    exitTimer=setTimeout(()=>{if(node){node.hidden=true;node.replaceChildren();}current=null;next();},200);
  }
  function clear(source){
    notices.delete(source);
    const index=queue.indexOf(source);if(index>=0)queue.splice(index,1);
    if(current===source)dismiss();
  }
  function notify(source,notice){
    if(!notice?.text){clear(source);return;}
    const previous=notices.get(source);
    // Sync timestamps change every poll; only a changed condition merits a new toast.
    if(previous?.title===notice.title&&previous?.text===notice.text)return;
    notices.set(source,notice);
    if(!queue.includes(source))queue.push(source);
    if(current===source)dismiss();else next();
  }
  const labels={synchronization:'开奖同步',sync_worker:'同步服务',backup:'每日备份',combination_data:'组合数据',draw_history:'开奖缺期/冲突',condition_statistics:'条件统计',condition_simulation:'条件历史同步',history_integrity:'历史记录',databases:'数据库',settlements:'订单核对',disk:'磁盘空间',diagnostics:'运行检查'};
  function message(data,{online=true,failed=false,now=Date.now(),lastSuccess=0}={}){
    if(!online)return '网络已断开，保留上次数据；连接恢复后自动更新。';
    if(failed)return '数据更新失败，保留上次数据；稍后自动重试。';
    if(!data)return '';
    const status=data.status||{};
    if(status.state==='paused')return '开奖同步已暂停，当前显示已保存数据。';
    if(status.state==='unconfigured')return '开奖同步尚未配置，当前显示已保存数据。';
    if(status.error||status.state==='error')return '开奖同步异常，当前显示已保存数据，正在等待恢复。';
    const captured=Date.parse(status.captured_at);
    if((Number.isFinite(captured)&&now-captured>180000)||(lastSuccess&&now-lastSuccess>45000))return '数据更新延迟，当前显示上次数据；请检查连接状态。';
    // Unresolved wagers belong to order records and admin diagnostics. They
    // remain actionable there without becoming a persistent site-wide toast.
    const alerts=(data.operations?.failed||[]).filter(key=>key!=='settlements');
    if(alerts.length)return '运行提醒：'+alerts.map(key=>labels[key]||'后台服务').join('、')+'需要检查。';
    return '';
  }
  function render(){
    const text=message(overview,{online:navigator.onLine!==false,failed,lastSuccess});
    const stamp=overview?.status?.captured_at;
    const date=stamp&&new Date(stamp);
    const meta=text&&date&&Number.isFinite(date.getTime())?'最近同步 '+date.toLocaleTimeString('zh-CN',{hour12:false,timeZone:'Asia/Shanghai'})+'（北京时间）':'';
    const title=text.split(/[，：]/,1)[0];
    const body=text.startsWith(title+'，')||text.startsWith(title+'：')?text.slice(title.length+1):text;
    notify('service',{title,text:body,meta});
  }
  function update(data){overview=data;lastSuccess=Date.now();failed=false;render();}
  function error(){failed=true;render();}
  function reset(){
    overview=null;failed=false;lastSuccess=0;
    clearTimeout(hideTimer);clearTimeout(exitTimer);cancelAnimationFrame(entrance);entrance=null;
    current=null;notices.clear();queue.length=0;
    const node=document.querySelector('#service-notice');if(node){node.hidden=true;node.replaceChildren();}
  }
  return {message,update,error,render,reset,notify,clear};
})();

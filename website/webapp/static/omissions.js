'use strict';
window.OmissionsPage=(()=>{
 const fmt=value=>value==null?'—':Math.trunc(Number(value)).toLocaleString('zh-CN',{useGrouping:false,maximumFractionDigits:0});
 const blueGlassTone=(current,maximum,averageInterval)=>{
  if(!(averageInterval>0)||current<averageInterval*1.5)return {'--om-glass':'transparent'};
  const t=maximum?Math.pow(current/maximum,.72):0;
  return {'--om-glass':`rgba(53,132,222,${(.04+t*.35).toFixed(2)})`};
 };
 async function mount(host,{read,current,initialData}){
  let data=initialData??await read('/api/public/omissions');
  if(!current())return;
  function validate(data){
   if(data.first!==1||!Number.isSafeInteger(data.total)||data.total!==data.last||
      !['sum','tail'].every(family=>data.dimensions?.[family]?.length===(family==='sum'?28:10)))throw Error('遗漏历史数据不完整');
  }
  validate(data);
  let family='sum';
  host.innerHTML=`<section class="omissions-page" aria-label="遗漏"><div class="om-controls period-toolbar cb-page-navigation"><div class="om-categories period-options" role="group" aria-label="遗漏分类"><button type="button" data-category="sum" aria-pressed="true" aria-controls="om-dimensions">和值</button><button type="button" data-category="tail" aria-pressed="false" aria-controls="om-dimensions">尾数</button></div></div><div class="om-dimensions" id="om-dimensions"></div></section>`;
  const page=host.querySelector('.omissions-page'),content=page.querySelector('.om-dimensions');
  const name=family=>family==='sum'?'和值':'尾数';
  function render(){
   page.querySelectorAll('[data-category]').forEach(button=>button.setAttribute('aria-pressed',String(button.dataset.category===family)));
    const rows=[...data.dimensions[family]].sort((a,b)=>a.number-b.number);
    const maximum=Math.max(0,...rows.map(item=>item.current));
    if(content.querySelector('.om-card')?.dataset.family!==family)content.innerHTML=`<section class="om-section" aria-label="${name(family)}遗漏"><div class="om-grid">${rows.map(item=>`<article class="om-card" data-family="${family}" data-number="${item.number}"${family==='sum'?` role="link" tabindex="0" title="分析和值${item.number}"`:''} aria-label="${name(family)}${item.number}，当前遗漏${item.current}期${family==='sum'?'，点击分析此和值':''}"><span class="om-number">${item.number}${family==='tail'?'尾':''}</span><span class="om-current"><span class="om-label">当前遗漏</span><strong>${fmt(item.current)}</strong></span><span class="om-average"><span class="om-label">平均间隔</span><b>${fmt(item.averageInterval)}</b></span><span class="om-maximum"><span class="om-label">最大间隔</span><b>${fmt(item.maxInterval)}</b></span></article>`).join('')}</div></section>`;
    content.querySelectorAll('.om-card').forEach((card,index)=>{
     const item=rows[index],label=`${name(family)}${item.number}，当前遗漏${item.current}期${family==='sum'?'，点击分析此和值':''}`;
     if(card.getAttribute('aria-label')!==label)card.setAttribute('aria-label',label);
     for(const [selector,value] of [['.om-current strong',item.current],['.om-average b',item.averageInterval],['.om-maximum b',item.maxInterval]]){
      const node=card.querySelector(selector),text=fmt(value);if(node.textContent!==text)node.textContent=text;
     }
     for(const [property,value] of Object.entries(blueGlassTone(item.current,maximum,item.averageInterval)))if(card.style.getPropertyValue(property)!==value)card.style.setProperty(property,value);
    });
  }
  page.querySelector('.om-categories').onclick=event=>{const button=event.target.closest('button[data-category]');if(!button||button.dataset.category===family)return;family=button.dataset.category;render();};
  const analyzeSum=card=>{if(card?.dataset.family!=='sum')return;location.hash=`#combination-backtest?condition=sum:${card.dataset.number}&analyze=1`;};
  content.addEventListener('click',event=>analyzeSum(event.target.closest('.om-card')));
  content.addEventListener('keydown',event=>{const card=event.target.closest('.om-card[role="link"]');if(!card||!['Enter',' '].includes(event.key))return;event.preventDefault();analyzeSum(card);});
  render();
  return async()=>{
   if(!current())return;
   const next=await read('/api/public/omissions');
   if(!current())return;
   validate(next);data=next;render();
  };
 }
 return {mount};
})();

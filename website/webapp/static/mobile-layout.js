(()=>{
if(!document.documentElement.hasAttribute('data-desktop-mobile'))return;
const phone=matchMedia('(max-width:767px)');
// Preserve the original route and controls inside the phone preview.
// Legacy desktop links target _top; keep those within the phone shell.
document.addEventListener('click',event=>{
 if(!phone.matches)return;
 const link=event.target.closest('a[href]');
 if(!link||event.button!==0||event.ctrlKey||event.metaKey||event.shiftKey||event.altKey||link.hasAttribute('download'))return;
 const url=new URL(link.href,location.href);
 if(url.origin!==location.origin||url.pathname!=='/'||!/^#(trends|omissions|combination-analysis|combination-backtest|profile|vip|login|register)(\?|$)/.test(url.hash))return;
 if(document.documentElement.classList.contains('embedded')){
  event.preventDefault();window.parent.location.hash=url.hash;
 }else if(link.getAttribute('target')==='_top'||url.search!==location.search){
  event.preventDefault();location.hash=url.hash;
 }
},true);
let queued=false;
function fitRecordTables(compact){
 document.querySelectorAll('.cb-records table').forEach(table=>{
  // Records keep six aligned columns on phones. Each row needs its own issue;
  // restore the desktop issue grouping when the viewport grows again.
  table.removeAttribute('data-phone-stack');
  table.querySelectorAll('td[rowspan],td[data-desktop-rowspan]').forEach(cell=>{
   if(compact){
    if(!cell.hasAttribute('data-desktop-rowspan'))cell.dataset.desktopRowspan=cell.getAttribute('rowspan');
    cell.rowSpan=1;
   }else if(cell.hasAttribute('data-desktop-rowspan')){
    cell.rowSpan=Number(cell.dataset.desktopRowspan);delete cell.dataset.desktopRowspan;
   }
  });
 });
}
function fitTables(){
 queued=false;
 if(!phone.matches)return;
 fitRecordTables(true);
 const home=document.querySelector('#nav a[href="#trends"]');
 if(home){const label=home.querySelector("span");if(label&&label.textContent!=="首页")label.textContent="首页";const path=home.querySelector("svg path");if(path&&path.getAttribute("d")!=="M3 10 12 3l9 7M5 9v12h5v-7h4v7h5V9")path.setAttribute("d","M3 10 12 3l9 7M5 9v12h5v-7h4v7h5V9");}
 // Suppress instructional empty states only; auth, errors and loading stay visible.
 document.querySelectorAll('#empty-state,.cb-empty,.empty,.cb-task-empty,.cb-record-empty').forEach(node=>{
  const text=node.textContent.trim();
  const guidance=/^(请选择编号|暂无可分析条件，请先收藏条件。|暂无数据更新完成后，数据会显示在这里。|还没有选择组合先在条件中心收藏组合，再从任务列表打开设置。|暂无收藏组合，|暂无投注记录，)/.test(text);
  node.toggleAttribute('data-phone-guidance',guidance);
 });

 if(document.documentElement.dataset.homeBalance==='2'){const th=document.querySelector('.tr-table th');if(th&&th.textContent!=='期号 / 时间'){th.dataset.desktopHeading=th.textContent;th.textContent='期号 / 时间';}}
}
window.addEventListener('hashchange',fitTables);
const observer=new MutationObserver(()=>{if(!queued){queued=true;requestAnimationFrame(fitTables)}});
function updateViewport(){
 observer.disconnect();
 if(phone.matches){observer.observe(document.body,{childList:true,subtree:true});fitTables();return;}
 fitRecordTables(false);
 document.querySelectorAll('[data-phone-guidance]').forEach(e=>{
  e.removeAttribute('data-phone-guidance');
 });
 document.querySelectorAll('[data-desktop-heading]').forEach(e=>{e.textContent=e.dataset.desktopHeading;e.removeAttribute('data-desktop-heading');});
 const label=document.querySelector('#nav a[href="#trends"] span');if(label)label.textContent='首页';
 const path=document.querySelector('#nav a[href="#trends"] svg path');if(path)path.setAttribute('d','M3 10 12 3l9 7M5 9v12h5v-7h4v7h5V9');
}
phone.addEventListener('change',updateViewport);
updateViewport();
})();

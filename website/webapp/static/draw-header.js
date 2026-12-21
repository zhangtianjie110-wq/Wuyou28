'use strict';
// Only fresh, confirmed waiting states show decorative balls; results stay cached.
window.DrawHeader=(()=>{
 const root=document.querySelector('#draw-header');
 let row=null,newest=0n,seconds=null,status=null;
 const order=value=>/^\d+$/.test(String(value))?BigInt(value):0n;
 root.innerHTML='<div class="draw-header-inner"><div class="dh-issue" id="dh-issue"></div><div id="dh-content"><div id="dh-result"></div><div class="dh-waiting" hidden aria-hidden="true">'+[0,1,2].map(i=>'<div class="dh-ball-well" style="--i:'+i+'"><span class="dh-ball"><i></i></span><span class="dh-ball-shadow"></span></div>').join('')+'</div></div><strong class="dh-countdown" aria-label="开奖倒计时"></strong></div>';
 const issueNode=root.querySelector('#dh-issue'),content=root.querySelector('#dh-result'),balls=root.querySelector('.dh-waiting'),clock=root.querySelector('.dh-countdown');
 let renderedNumber=null;
 function fresh(){
   const age=Date.now()-Date.parse(status?.captured_at);
   return !!status&&!status.error&&['online','waiting'].includes(status.state)&&age>=-5000&&age<=60000&&navigator.onLine!==false;
 }
 function waiting(){
   const phase=status?.draw_status,now=Date.now();
   if(!phase?.expected||!fresh())return '';
   const raw=String(row?.time||'');
   const last=Date.parse(raw.replace(' ','T')+(/(?:Z|[+-]\d\d:\d\d)$/.test(raw)?'':'+08:00'));
   if(last!==Date.parse(phase.lastAt)||!(now>=Date.parse(phase.startsAt)&&now<Date.parse(phase.until)))return '';
   return now<Date.parse(phase.opensAt)?'维护中':'等待开奖';
 }
 function render(){
   const phase=waiting(),pending=seconds===0&&fresh()&&phase!=='维护中'&&newest>0n;
   const issue=pending?String(newest+1n):String(row?.nbr||''),number=String(row?.number||'');
   if(issueNode.textContent!==issue)issueNode.textContent=issue;
   const label=(pending?'等待开奖，第':'最近开奖，第')+issue+'期';
   if(issueNode.getAttribute('aria-label')!==label)issueNode.setAttribute('aria-label',label);
   if(content.hidden!==pending)content.hidden=pending;
   if(balls.hidden!==!pending)balls.hidden=!pending;
   if(number!==renderedNumber){
     const numbers=number.split('=')[0].split('+').map(value=>Number(value.trim()));
     const valid=numbers.length===3&&numbers.every(value=>Number.isInteger(value)&&value>=0&&value<=9);
     content.innerHTML=valid?'<div class="dh-equation">'+numbers.map((number,index)=>(index?'<i>+</i>':'')+'<span>'+number+'</span>').join('')+'<i>=</i><b>'+numbers.reduce((sum,number)=>sum+number,0)+'</b></div>':'<span class="dh-empty">暂无开奖结果</span>';
     renderedNumber=number;
   }
   const text=phase==='维护中'&&seconds===0?'维护中':pending?'开奖中':seconds===null?'--:--':String(Math.floor(seconds/60)).padStart(2,'0')+':'+String(seconds%60).padStart(2,'0');
   if(clock.textContent!==text)clock.textContent=text;
 }
 function update(overview){const next=overview?.draws?.items?.[0]||null,issue=order(next?.nbr);if(issue<newest)return;if(issue>newest)seconds=null;newest=issue;row=next;status=overview?.status;render();}
 function tick(value){seconds=Number.isFinite(value)?Math.max(0,Math.ceil(value)):null;render();}
 document.addEventListener('visibilitychange',()=>{root.classList.toggle('dh-paused',document.hidden);render();});
 render();return{update,tick,waiting};
})();

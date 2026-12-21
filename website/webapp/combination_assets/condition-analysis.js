(()=>{'use strict';
const $=id=>document.getElementById(id),escape=s=>String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmt=(v,n=2)=>v==null?'—':Number(v).toLocaleString('zh-CN',{useGrouping:false,maximumFractionDigits:0,roundingMode:'trunc'});
let conditions=[],active=null,activeCondition=null,job=0,page=1,loading=false,analyzing=false,disposed=false,timer=null,poll=null,analysisController=null,pageController=null;
const requests=new Set();
const visible=()=>!$('condition-analysis-view').hidden&&!(window.CombinationHostHash||window.parent.location.hash).includes('view=filter')&&(!window.CombinationActivity||CombinationActivity.visible());
const metrics=globalThis.WebsitePerformance;
let finishBacktest=null;
function endBacktest(outcome='ok',extra={}){finishBacktest?.(outcome,extra);finishBacktest=null;}
let requestedSelection=null,runRequested=false,lastRouteSelection=null,initialized=false;
let selectionStorageKey=null,savedSelection=null,selectionEdited=false;
const numberSelects=[$('number-1'),$('number-2'),$('number-3')];
let historyWindow=100;

function restoreSelection(session){
  if(!Number.isSafeInteger(session.user?.id))return;
  selectionStorageKey='wuyou28:condition-analysis:'+session.user.id;
  try{
    const saved=JSON.parse(localStorage.getItem(selectionStorageKey)||'null');
    if(!selectionEdited&&saved&&typeof saved.key==='string'){
      savedSelection=saved;
      if([...$('history').options].some(option=>option.value===String(saved.window))){
        historyWindow=Number(saved.window);$('history').value=String(saved.window);
      }
    }
  }catch{/* Storage restrictions must not prevent analysis. */}
}
function selectedKey(){
  const seq=numberSelects.slice(0,Number($('leg-count').value)).map(select=>String(Number(select.value)));
  return Array(seq.length).fill('sum').join(',')+':'+seq.join('|');
}
function selectedAllIndex(){
  const legs=Number($('leg-count').value);
  for(let i=1;i<legs;i++)if(numberSelects[i].value==='*')return i;
  return -1;
}
function showMatchingConditions(){
  const legs=Number($('leg-count').value),allAt=selectedAllIndex();
  if(allAt<1)return false;
  const prefix=numberSelects.slice(0,allAt).map(select=>String(Number(select.value)));
  const matches=conditions.filter(c=>c.types.length===legs&&prefix.every((v,i)=>c.seq[i]===v));
  const list=$('condition-list');
  list.replaceChildren();
  const heading=document.createElement('h2');heading.textContent=`全部${legs}串 · ${matches.length}条`;list.append(heading);
  const items=document.createElement('div');items.className='condition-list-items';
  for(const condition of matches){
    const button=document.createElement('button');button.type='button';
    button.textContent=`${condition.seq.map(v=>String(Number(v)).padStart(2,'0')).join(' - ')} · ${condition.odds}倍`;
    button.addEventListener('click',()=>{selectors(condition.key);list.hidden=true;selectAnalysis();});items.append(button);
  }
  list.append(items);list.hidden=false;$('empty-state').hidden=true;$('results').hidden=true;
  return true;
}
function rememberSelection(){
  const key=selectedKey();
  if(!selectionStorageKey||!key)return;
  try{localStorage.setItem(selectionStorageKey,JSON.stringify({key,window:historyWindow}));}catch{}
}
const noticeHost=window.parent.ServiceNotice||globalThis.ServiceNotice;
function status(message,error=false){
  const node=$('status');if(node.textContent!==message)node.textContent=message;node.classList.toggle('error',error);
  const hidden=Boolean(noticeHost)||!message;if(node.hidden!==hidden)node.hidden=hidden;
  noticeHost?.notify('analysis',{title:error?'分析提示':message.startsWith('所选 ')?'样本不足':'数据同步中',text:message});
}
function buttonProgress(value=null){
  $('analysis-form').setAttribute('aria-busy',String(value!==null));
}
function cancel(){endBacktest('cancelled');job++;analysisController?.abort();analysisController=null;pageController?.abort();if(pageController&&active)renderDetails();pageController=null;clearTimeout(poll);poll=null;analyzing=false;buttonProgress();$('results').removeAttribute('aria-busy');$('metrics').setAttribute('aria-busy','false');}
function clear(pending=false){
  const empty=$('empty-state');
  // Keep the frame's occupied height while a new selection is loading.
  // Otherwise the parent clamps its scroll position to the shortened page.
  empty.style.minHeight=pending?Math.max($('results').getBoundingClientRect().height,parseFloat(empty.style.minHeight)||0)+'px':'';
  cancel();active=null;page=1;$('results').hidden=true;empty.hidden=false;
  $('results').removeAttribute('aria-description');$('metrics').removeAttribute('aria-description');
  empty.textContent=pending?'':'请选择号码后统计';
}
async function read(url,signal){
  const finish=metrics?.start('request',metrics.endpoint(url,location.href));let outcome='ok',code=0,timedOut=false;
  const abort=new AbortController();requests.add(abort);const timeout=setTimeout(()=>{timedOut=true;abort.abort();},20000);
  const requestSignal=signal?AbortSignal.any([abort.signal,signal]):abort.signal;
  try{const response=await fetch(url,{cache:'no-store',signal:requestSignal});
    code=response.status||0;if(!response.ok)outcome='http-error';
    if(!response.ok){const body=await response.json().catch(()=>({})),error=Error(response.status===401?'登录已失效，请重新登录':response.status===403?'需要开通 VIP 后使用条件分析':body.detail||'组合数据暂不可用，请稍后重试');error.historyInvalid=[401,403].includes(response.status)||response.headers.get('X-Wuyou-History-Invalid')==='1';throw error;}
    try{return await response.json();}catch(error){outcome='invalid-json';throw error;}
  }catch(error){if(requestSignal.aborted)outcome=timedOut?'timeout':'cancelled';else if(outcome==='ok')outcome='network';throw error;}
  finally{clearTimeout(timeout);requests.delete(abort);finish?.(outcome,{status:code});}
}
function conditionForKey(key){
  const known=conditions.find(condition=>condition.key===key);if(known)return known;
  if(typeof key!=='string')return null;
  const [kinds,values,...extra]=key.split(':');if(extra.length||!values)return null;
  const types=kinds.split(','),seq=values.split('|'),quote=RollRules.sumAnalysisQuote(types,seq);
  return quote?{key,types,seq,...quote,analysisOnly:true}:null;
}
function updateLegs(){
  numberSelects.forEach((select,index)=>{select.closest('label').hidden=index>=Number($('leg-count').value);});
}
function updateFavorite(){
  const button=$('favorite-combination'),key=selectedKey(),condition=conditionForKey(key),number=RollRules.catalogNumber(key);
  if(!condition||!number){
    button.removeAttribute('data-favorite');button.disabled=true;button.setAttribute('aria-pressed','false');
    button.title='当前组合不在收藏目录内';button.querySelector('[data-favorite-text]').textContent='收藏条件';return;
  }
  button.dataset.favorite=key;button.dataset.name=number;button.title='';
  window.CombinationFavorites?.paint();
}
function selectors(preferredKey=null){
  const old=numberSelects.map(select=>select.value);
  const preferred=conditionForKey(preferredKey)||conditionForKey(savedSelection?.key)||
    conditions.find(c=>c.types.length===3)||conditions.find(c=>c.types.length===2);
  for(let i=0;i<numberSelects.length;i++){
    const options=Array.from({length:28},(_,value)=>new Option(String(value).padStart(2,'0'),String(value).padStart(2,'0')));
    if(i>0)options.push(new Option('全部','*'));
    numberSelects[i].replaceChildren(...options);
    const selected=preferred?(preferred.seq[i]===undefined?'00':String(preferred.seq[i]).padStart(2,'0')):(old[i]||'00');
    numberSelects[i].value=selected;
  }
  if(preferred)$('leg-count').value=String(preferred.seq.length);
  updateLegs();savedSelection=null;updateFavorite();
}
function currentCondition(){
  const key=selectedKey();
  return conditionForKey(key);
}
function applyRequestedSelection(){
  if(!requestedSelection)return;
  const {key}=requestedSelection;requestedSelection=null;
  const condition=conditionForKey(key);
  if(!condition)throw Error('所选组合已不在当前可分析范围内，请重新选择号码');
  selectors(key);
}
function readRouteSelection(){
  const host=window.parent,hash=window.CombinationHostHash||host.location.hash;
  if(!hash.startsWith('#combination-backtest?'))return;
  if(hash===lastRouteSelection)return;
  lastRouteSelection=hash;
  const params=new URLSearchParams(hash.slice(hash.indexOf('?')+1));
  const key=params.get('condition');
  if(!key||key.length>200)return;
  requestedSelection={key};runRequested=params.get('analyze')==='1';clear(true);
}
async function load(){
  if(loading||analyzing||pageController||disposed||!visible())return;loading=true;runRequested=false;
  try{
    if(!initialized){
      const [catalog,session]=await Promise.all([read('conditions.json'),read('/api/session')]);
      conditions=(catalog.conditions||[]).filter(c=>c.types?.length>=2&&c.types.length<=3&&c.types.every(type=>type==='sum'));
      restoreSelection(session);
      if(!selectionEdited)selectors(savedSelection?.key);
      initialized=true;
    }
    applyRequestedSelection();
    if(!currentCondition()){
      runRequested=false;clear();status('当前号码组合不在可统计范围内，请调整所选号码。',true);return;
    }
    rememberSelection();
    runRequested=false;
    await analyze(true);
  }catch(error){if(disposed||!visible())return;if(active&&!error.historyInvalid){const message='当前显示截至第 '+active.last[0]+' 期的保存数据；'+error.message;$('results').setAttribute('aria-description',message);status(message,true);return;}clear();status(error.name==='AbortError'?'读取数据超时，请重新选择号码重试':error.message,true);}
  finally{loading=false;if((requestedSelection||runRequested)&&!disposed)queueMicrotask(()=>load(false));}
}
function readyStatus(){
  const message=$('results').getAttribute('aria-description')||$('metrics').getAttribute('aria-description');
  status(message||'',Boolean(message));
}
async function analyze(preserve=false){
  const c=currentCondition();if(!c){clear();status('当前号码组合不在可统计范围内，请调整所选号码。',true);return;}
  const retained=preserve===true&&active&&activeCondition.key===c.key&&active.observation?.window===historyWindow;
  if(retained)cancel();else clear(true);
  const controller=new AbortController();analysisController=controller;
  let polls=0;const finish=metrics?.start('backtest','combination-backtest');
  finishBacktest=(outcome,extra)=>finish?.(outcome,{polls,...extra});
  const id=job,limit=String(historyWindow),deadline=Date.now()+120000;
  analyzing=true;$('empty-state').hidden=Boolean(retained);
  if(!retained){status('');buttonProgress(0);}$('results').setAttribute('aria-busy','true');
  async function update(){
    if(id!==job||disposed)return;
    if(!visible()){cancel();return;}
    try{
      polls++;
      const data=await read('occurrences.json?key='+encodeURIComponent(c.key)+'&limit='+limit+'&window='+limit+'&compact=1&page='+(retained?page:1),controller.signal);
      if(id!==job||disposed)return;
      if(!data.ready){if(Date.now()>=deadline)throw Error('出现记录等待超时，请稍后重试');if(!retained)buttonProgress(data.progress?.percent??0);poll=setTimeout(update,Math.min(2000,300*2**Math.min(polls-1,3)));return;}
      const observation=data.observation;
      if(!observation||observation.window!==Number(limit)||!Number.isSafeInteger(observation.samples)||observation.samples<0||Number(limit)>0&&observation.samples>Number(limit))throw Error('间隔样本口径不匹配，请刷新后重试');
      const changed=!retained||JSON.stringify(active)!==JSON.stringify(data);
      active=data;activeCondition=c;$('results').hidden=false;$('empty-state').hidden=true;$('empty-state').style.minHeight='';
      analyzing=false;$('results').removeAttribute('aria-busy');$('results').removeAttribute('aria-description');
      // The shared notice carries missing-history status for every page.
      buttonProgress();if(changed)render();readyStatus();
      endBacktest('ok',{polls});
    }catch(error){if(id!==job||disposed)return;endBacktest(error.name==='AbortError'?'timeout':'error',{polls});if(retained&&!error.historyInvalid){analyzing=false;$('results').removeAttribute('aria-busy');const message='当前显示截至第 '+active.last[0]+' 期的保存数据；'+error.message;$('results').setAttribute('aria-description',message);status(message,true);return;}clear();$('results').removeAttribute('aria-busy');status(error.name==='AbortError'?'读取数据超时，请重新选择号码重试':error.message,true);}
  }
  await update();
}
const metric=(label,value,unit='')=>'<div class="metric"><span>'+label+'</span><strong>'+escape(value)+(unit?'<small>'+unit+'</small>':'')+'</strong></div>';
const shortTime=value=>String(value).replace('T',' ').replace(/(\d{2}:\d{2}):\d{2}.*$/, '$1');
const recordTime=value=>'<time>'+escape(shortTime(value))+'</time>';
function historicalAverage(){return Number.isFinite(active?.historicalAverage)?active.historicalAverage:null;}
function render(){renderMetrics();renderChart();renderDetails();}
function renderMetrics(){
  if(!active)return;
  const box=$('metrics');
  const html=metric('出现次数',fmt(active.total,0),'次')+metric('赔率',fmt(activeCondition.odds,4),'倍')+metric('平均间隔',fmt(historicalAverage(),3),'期')+metric('最大间隔',fmt(active.historicalMaximum,0),'期');
  // Compare rendered markup without the existing maximum tooltip attribute.
  if(box.metricsHTML!==html){box.innerHTML=html;box.metricsHTML=html;box.lastElementChild.title='全部历史出现记录中的最大已完成间隔';}
  const label='条件出现统计；平均间隔、最大间隔按全部历史已完成间隔计算；未配置入场规则';if(box.getAttribute('aria-label')!==label)box.setAttribute('aria-label',label);
}
function renderDetails(){
  if(!active)return;
  const data={items:active.hits,index:active.page||1,pages:active.pages||1};page=data.index;
  const footer=document.querySelector('.detail-pagination');if(footer.hidden!==(data.pages<=1))footer.hidden=data.pages<=1;
  const content=activeCondition.types.map((type,i)=>type==='sum'?String(activeCondition.seq[i]).padStart(2,'0'):activeCondition.seq[i]).join(' ');
  const html=data.items.length?data.items.map(r=>'<tr><td>'+r.index+'</td><td>'+recordTime(r.end[1])+'</td><td>'+escape(content)+'</td><td><div class="gap-comparison"><b>'+fmt(r.gap,0)+'<small>期</small></b></div></td><td>'+(r.gap==null||!(historicalAverage()>0)?'—':Number((r.gap/historicalAverage()*100).toFixed(2))+'%')+'</td></tr>').join(''):'<tr><td colspan="5" class="empty">暂无完整出现记录</td></tr>';
  if($('detail-rows').innerHTML!==html)$('detail-rows').innerHTML=html;
  for(const [id,text] of [['detail-count','共 '+fmt(active.recordCount??active.hits.length,0)+' 条'],['detail-page',page+' / '+data.pages]])if($(id).textContent!==text)$(id).textContent=text;
  for(const [id,disabled] of [['detail-prev',page===1],['detail-next',page===data.pages]])if($(id).disabled!==disabled)$(id).disabled=disabled;
}
let chartSelection=null;
const gapBlues=[['#C7E2FF','#E2F0FF'],['#99C9FF','#CAE3FF'],['#68ACFF','#B0D4FF'],['#3D8CF6','#9AC3FA'],['#2169DE','#8CB1EE'],['#194DB9','#87A2DB'],['#153683','#8596BF']];
function renderChart(){
  if(!active)return;
  const d=active,el=$('gap-chart');
  let points=(d.chartHits||d.hits).filter(r=>r.gap!==null).map(r=>({value:r.gap,hit:r})).concat([{value:d.current,current:true}]);
  if(points.length>600){const source=points,step=(source.length-1)/599;points=Array.from({length:600},(_,i)=>source[Math.round(i*step)]);}
  if(!points.length){el.textContent='暂无已结束轮次';return;}
  const w=el.clientWidth,h=el.clientHeight,R=8,T=32,B=30;
  if(w<100)return;
  const reference=historicalAverage();
  const max=points.reduce((max,p)=>Math.max(max,p.value),Math.max(1,reference||0)),low=0;
  const standard=Number(activeCondition?.standardOdds),ratioAxis=Number.isFinite(standard)&&standard>0;
  const step=ratioAxis?Math.max(1,Math.ceil(max*1.12/standard/10)):null;
  const high=ratioAxis?Math.ceil(max*1.12/standard/step)*step*standard:max*1.12;
  const L=Math.max(w<500?24:32,fmt(ratioAxis?high/standard:high,0).length*6+12);
  const slot=(w-L-R)/points.length,labelStep=Math.max(1,Math.ceil(64/slot));
  const latestCompleted=points.findLastIndex(p=>!p.current);
  const x=i=>L+(i+.5)*slot,y=v=>T+(high-v)/(high-low)*(h-T-B);
  let svg='<svg style="width:'+w+'px;height:'+h+'px;max-width:none" viewBox="0 0 '+w+' '+h+'" role="img" aria-label="'+(ratioAxis?'出现间隔倍数，间隔除以标准倍率':'出现间隔，单位期')+'">';
  svg+='<defs>'+gapBlues.map((stops,i)=>'<linearGradient id="gap-blue-'+i+'" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="'+stops[0]+'"/><stop offset="1" stop-color="'+stops[1]+'"/></linearGradient>').join('')+'</defs>';
  const gridCount=ratioAxis?Math.round(high/standard/step):4;
  if(ratioAxis)svg+='<text class="gap-axis-unit" x="'+(L-8)+'" y="16" text-anchor="end">倍</text>';
  for(let i=0;i<=gridCount;i++){const v=low+(high-low)*i/gridCount;svg+='<line class="gap-grid" x1="'+L+'" x2="'+(w-R)+'" y1="'+y(v)+'" y2="'+y(v)+'" stroke="#D5E0F0" stroke-width="'+(i===0?1.5:1)+'"/>';if(ratioAxis||reference==null||Math.abs(y(v)-y(reference))>16)svg+='<text class="gap-axis-label" x="'+(L-8)+'" y="'+(y(v)+4)+'" text-anchor="end">'+fmt(ratioAxis?i*step:v,0)+'</text>';}

  let lastLabelRight=-Infinity;
  const currentLabelLeft=x(points.length-1)-fmt(points.at(-1).value,0).length*6-12;
  {const bw=Math.max(.5,Math.min(38,slot*.55));points.forEach((p,i)=>{
    const level=Number.isFinite(reference)&&reference>0?Math.min(gapBlues.length-1,Math.max(0,Math.floor(p.value/reference))):0;
    svg+='<rect class="gap-bar'+(p.current?' current-bar':'')+'"'+(p.current?'':' data-occurrence-index="'+p.hit.index+'" data-issue="'+p.hit.end[0]+'"')+' x="'+(x(i)-bw/2)+'" y="'+y(p.value)+'" width="'+bw+'" height="'+Math.max(1,y(0)-y(p.value))+'" rx="'+Math.min(3,bw/3)+'" fill="'+(p.current?'none':'url(#gap-blue-'+level+')')+'"'+(p.current?' stroke="#F59E0B" stroke-dasharray="4 3"':'')+'/>';
    const halfWidth=fmt(p.value,0).length*3;if(p.current||(p.value>=(d.average||max*.5)*1.3&&p.value>(points[i-1]?.value??0)&&p.value>=(points[i+1]?.value??0)&&x(i)-halfWidth>lastLabelRight+8&&x(i)+halfWidth<currentLabelLeft-8)){svg+='<text class="gap-value" x="'+x(i)+'" y="'+(y(p.value)-9)+'" text-anchor="'+(p.current?'end':'middle')+'" style="fill:#24559B">'+(p.current&&d.lowerBound?'≥ ':'')+fmt(p.value,0)+'</text>';lastLabelRight=x(i)+halfWidth;}if(!p.current&&(i===latestCompleted||i%labelStep===0&&(latestCompleted-i)*slot>=64))svg+='<text class="occurrence-index" x="'+x(i)+'" y="'+(h-10)+'" text-anchor="middle">'+p.hit.index+'</text>';});}

  if(reference!=null)svg+='<line class="average-line" data-value="'+reference+'" aria-label="全部历史平均间隔，仅供统计参考" x1="'+L+'" x2="'+(w-R)+'" y1="'+y(reference)+'" y2="'+y(reference)+'" stroke="#d97706" stroke-width="2" stroke-dasharray="6 4"/>';
  svg+='<g class="chart-crosshair" visibility="hidden" pointer-events="none"><line y1="'+T+'" y2="'+(h-B)+'"/><circle r="5"/></g></svg>';el.innerHTML=svg;
  el.tabIndex=0;el.setAttribute('role','group');el.setAttribute('aria-label','出现间隔，左右键查看，Escape关闭指示线');
  const cross=el.querySelector('.chart-crosshair'),tip=$('gap-readout'),bars=el.querySelectorAll('.gap-bar');
  const key=activeCondition?.key;
  const initial=chartSelection?.key===key?points.findIndex(p=>chartSelection.current?p.current:!p.current&&p.hit.index===chartSelection.index):-1;
  let selected=-1;
  const hide=()=>cross.setAttribute('visibility','hidden');
  function show(i){const next=Math.min(points.length-1,Math.max(0,i));cross.setAttribute('visibility',points[next].current?'hidden':'visible');if(selected===next)return;
    bars[selected]?.classList.remove('selected-data');selected=next;bars[selected].classList.add('selected-data');
    const p=points[selected],px=x(selected),py=y(p.value);cross.querySelector('line').setAttribute('x1',px);cross.querySelector('line').setAttribute('x2',px);cross.querySelector('circle').setAttribute('cx',px);cross.querySelector('circle').setAttribute('cy',py);
    chartSelection={key,current:!!p.current,index:p.hit?.index};
    const time=String(p.current?d.last[1]:p.hit.end[1]).replace(/(\d{2}:\d{2}):\d{2}$/, '$1');
    const readout='<strong class="readout-identity">'+(p.current?'当前遗漏':'第 '+p.hit.index+' 次出现')+'</strong><div class="readout-gap">'+(p.current&&d.lowerBound?'≥ ':'')+fmt(p.value,0)+'<small>期</small></div><time class="readout-time">'+escape(time)+'</time>';
    if(tip.innerHTML!==readout)tip.innerHTML=readout;
  }
  show(initial<0?points.length-1:initial);
  const coordinate=event=>{const bounds=el.querySelector('svg').getBoundingClientRect();return Math.max(L,Math.min(w-R,(event.clientX-bounds.left)*w/bounds.width));};
  function pointer(event){show(Math.max(0,Math.min(points.length-1,Math.floor((coordinate(event)-L)/slot))));}
  el.onpointermove=pointer;
  el.onpointerleave=()=>{if(document.activeElement!==el)hide();};
  el.onclick=e=>{el.focus({preventScroll:true});pointer(e);};el.onfocus=()=>show(selected);el.onblur=hide;
  el.onkeydown=e=>{if(e.key==='Escape')hide();else if(['ArrowLeft','ArrowRight','Home','End'].includes(e.key)){e.preventDefault();show(e.key==='Home'?0:e.key==='End'?points.length-1:selected+(e.key==='ArrowRight'?1:-1));}};

}
function selectAnalysis(){rememberSelection();clear(true);status('');runRequested=true;if(!loading)load();}
function selectionChanged(){selectionEdited=true;clear();$('condition-list').hidden=true;status('');updateFavorite();}
numberSelects.forEach(select=>select.addEventListener('change',selectionChanged));
$('leg-count').addEventListener('change',()=>{updateLegs();selectionChanged();});
$('history').addEventListener('change',()=>{historyWindow=Number($('history').value);selectionChanged();});
$('analysis-form').addEventListener('submit',event=>{event.preventDefault();if(!showMatchingConditions())selectAnalysis();});
$('favorite-combination').addEventListener('click',event=>{if(event.currentTarget.dataset.favorite)void CombinationFavorites.toggle(event.currentTarget);});

async function loadDetailPage(next){
  if(!active||analyzing||pageController||next<1||next>(active.pages||1)||next===page)return;
  const c=activeCondition,limit=active.observation.window,controller=new AbortController(),id=job;
  pageController=controller;let failure=null;
  $('detail-prev').disabled=$('detail-next').disabled=true;
  try{
    const data=await read('occurrences.json?key='+encodeURIComponent(c.key)+'&limit='+limit+'&window='+limit+'&compact=1&page='+next,controller.signal);
    if(id!==job||disposed||controller.signal.aborted)return;
    if(!data.ready||data.key!==c.key||data.observation?.window!==limit)throw Error('记录页读取失败，请重试');
    const changed=JSON.stringify([active.observation,active.chartHits,active.last])!==JSON.stringify([data.observation,data.chartHits,data.last]);
    active={...active,...data};page=data.page;
    if(changed){renderMetrics();renderChart();}
  }catch(error){failure=error.message;if(id===job&&error.historyInvalid){clear();status(failure,true);}}
  finally{
    if(pageController===controller)pageController=null;
    if(id===job&&!disposed&&active){renderDetails();if(failure)$('detail-page').textContent=failure;}
  }
}
$('detail-prev').addEventListener('click',()=>loadDetailPage(page-1));
$('detail-next').addEventListener('click',()=>loadDetailPage(page+1));

let width=0;const chartObserver=new ResizeObserver(()=>{const next=$('gap-chart').clientWidth;if(next===width)return;width=next;if(active&&(!window.CombinationActivity||CombinationActivity.visible()))renderChart();});chartObserver.observe($('gap-chart'));
function schedule(){clearTimeout(timer);if(disposed||!visible())return;timer=setTimeout(async()=>{await load();schedule();},10000);}
const resume=()=>{
  if(!(window.CombinationHostHash||window.parent.location.hash).startsWith('#combination-backtest?')){
    lastRouteSelection=null;requestedSelection=null;runRequested=false; // Keep the selected condition, results and page on return.
  }
  readRouteSelection();load();schedule();
};
window.addEventListener('combination-resume',resume);
window.addEventListener('condition-analysis-resume',resume);
window.addEventListener('storage',event=>{if(event.key===null||event.key===selectionStorageKey)load();});
const suspend=()=>{noticeHost?.clear('analysis');clearTimeout(timer);cancel();requests.forEach(request=>request.abort());};
window.addEventListener('combination-suspend',suspend);
window.addEventListener('condition-analysis-suspend',suspend);
window.addEventListener('pagehide',()=>{noticeHost?.clear('analysis');disposed=true;clearTimeout(timer);chartObserver.disconnect();cancel();requests.forEach(request=>request.abort());},{once:true});
selectors();readRouteSelection();load();schedule();
})();

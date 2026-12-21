(() => {
  'use strict';
  const filter = document.getElementById('condition-filter-view');
  let filterMode='all';
  const shortLabels = {'赔率区间':'赔率','赔率':'赔率','上次倍数':'上次','当前倍数':'当前'};
  const label = text => `<span class="filter-full-label">${text}</span><span class="filter-short-label">${shortLabels[text]||text}</span>`;
  const sortable = {'赔率':'odds','占比':'share','上次':'previous','当前':'current'};
  const heading = text => sortable[text] ? `<th scope="col" aria-sort="none"><button type="button" class="sort-button" data-sort="${sortable[text]}">${label(text)}<svg viewBox="0 0 10 16" aria-hidden="true" focusable="false"><path d="m5 2 4 5H1Z"/><path d="m5 14-4-5h8Z"/></svg></button></th>` : `<th scope="col"${text==='内容'?' class="filter-content-column"':''}>${text}</th>`;
  filter.innerHTML = `<section class="filter-results-card"><div class="filter-table-wrap"><table class="conditions-table"><thead><tr>${['编号','内容','赔率','占比','上次','当前','收藏'].map(heading).join('')}</tr></thead><tbody id="rows"></tbody></table></div><div class="filter-footer site-pagination-footer" hidden><span id="list-info" class="filter-total site-pagination-count" aria-live="polite"></span><div class="filter-pagination site-pagination"><button type="button" id="prev" data-page="prev" disabled>上一页</button><span id="page-info" class="on site-page-status" role="status" aria-live="polite">1</span><button type="button" id="next" data-page="next" disabled>下一页</button></div></div></section>`;
  let page=1,total=0,epoch=0,controller=null,timer=null,suspended=false,sort='odds',direction='desc',renderedQuery=null,displayedQuery=null,loadingQuery=null;
  const visible=()=>!suspended&&!filter.hidden&&(!window.CombinationActivity||CombinationActivity.visible());
  function paintSort(){filter.querySelectorAll('[data-sort]').forEach(button=>{const active=button.dataset.sort===sort;button.dataset.active=String(active);button.closest('th').setAttribute('aria-sort',active?(direction==='asc'?'ascending':'descending'):'none');button.querySelectorAll('path').forEach((path,index)=>path.classList.toggle('selected',active&&index===(direction==='asc'?0:1)));});}
  filter.querySelectorAll('[data-sort]').forEach(button=>button.addEventListener('click',()=>{direction=sort===button.dataset.sort&&direction==='desc'?'asc':'desc';sort=button.dataset.sort;page=1;paintSort();void load();}));
  paintSort();
  const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const emptyState=(title,hint,loading=false)=>'<tr><td colspan="7" class="filter-empty filter-state-cell"><div class="filter-state" role="status">'+(loading?'<span class="filter-state-icon" aria-hidden="true"><span></span></span>':'')+'<strong>'+esc(title)+'</strong><span class="filter-state-hint">'+esc(hint)+'</span></div></td></tr>';
  const fixed=(value,digits=2)=>value==null?'—':Number(value).toLocaleString('en-US',{useGrouping:false,maximumFractionDigits:digits,minimumFractionDigits:digits});
  const integer=value=>value==null?'—':Number(value).toLocaleString('en-US',{useGrouping:false,maximumFractionDigits:0,roundingMode:'trunc'});
  function clearResults(){
    renderedQuery=null;displayedQuery=null;total=0;filter.querySelector('.filter-footer').hidden=true;const tbody=filter.querySelector('tbody');if(tbody.childNodes.length)tbody.replaceChildren();
    const current=filter.querySelector('.filter-pagination .on');if(current.textContent)current.textContent='';
    filter.querySelectorAll('.filter-total').forEach(el=>{if(el.textContent)el.textContent='';});
  }
  async function load(){
    if(!visible())return;
    const query=new URLSearchParams({page,sort,direction,filter:filterMode}).toString();
    if(loadingQuery===query&&!controller?.signal.aborted)return;
    clearTimeout(timer);controller?.abort();controller=new AbortController();const token=++epoch;
    loadingQuery=query;
    let refreshDelay=15000;
    if(displayedQuery!==query)clearResults();
    if(displayedQuery!==query){filter.querySelector('table').setAttribute('aria-busy','true');filter.querySelectorAll('[data-page]').forEach(b=>{if(!b.disabled)b.disabled=true;});}
    try{
      const response=await fetch('/api/auto-simulation/filter?'+query,{credentials:'same-origin',cache:'no-store',signal:AbortSignal.any([controller.signal,AbortSignal.timeout(20000)])});
      const data=await response.json();if(!response.ok){if(token===epoch&&[401,403].includes(response.status))clearResults();throw Error(typeof data.detail==='string'?data.detail:'读取失败，请重试');}
      if(token!==epoch)return;
      const noFavorites=filterMode==='favorites'&&data.counts?.favorites===0;
      if(!noFavorites&&(!data.statisticsReady||!data.currentOmissionReady)){
        const historyPending=data.historyReady===false||data.historicalOnly;
        if(historyPending&&renderedQuery!==null)clearResults();
        if(renderedQuery!==query){
          const tbody=filter.querySelector('tbody'),html=historyPending?'<tr><td colspan="7" class="filter-empty" role="status">开奖历史正在同步，请稍候</td></tr>':emptyState('统计数据更新中','正在整理统计结果，请稍候',true);
          if(tbody.innerHTML!==html)tbody.innerHTML=html;
        }
        displayedQuery=query;
        refreshDelay=1000;return;
      }
      total=data.total;const footer=filter.querySelector('.filter-footer');if(footer.hidden!==(total<=25))footer.hidden=total<=25;if(page>1&&(page-1)*25>=total){page=Math.max(1,Math.ceil(total/25));return load();}
      render(data.items,filterMode==='favorites'&&data.counts?.favorites===0);renderedQuery=query;displayedQuery=query;filter.querySelectorAll('.filter-total').forEach(el=>{const text=`共 ${total} 个条件`;if(el.textContent!==text)el.textContent=text;});
      const current=filter.querySelector('.filter-pagination .on'),text=total?`${page} / ${Math.ceil(total/25)}`:'0 / 0';if(current.textContent!==text)current.textContent=text;
    }catch(error){if(token===epoch&&error.name!=='AbortError'){
      refreshDelay=3000;if(renderedQuery===query)return;
      filter.querySelector('tbody').innerHTML='<tr><td colspan="7" class="filter-empty">'+esc(error.message)+'</td></tr>';displayedQuery=query;
      total=0;filter.querySelector('.filter-footer').hidden=true;filter.querySelector('.filter-pagination .on').textContent='';
      filter.querySelectorAll('.filter-total').forEach(el=>el.textContent='');
    }}finally{if(token===epoch){loadingQuery=null;const table=filter.querySelector('table');if(table.getAttribute('aria-busy')==='true')table.setAttribute('aria-busy','false');for(const [name,disabled] of [['prev',renderedQuery!==query||page<=1],['next',renderedQuery!==query||page*25>=total]]){const button=filter.querySelector('[data-page="'+name+'"]');if(button.disabled!==disabled)button.disabled=disabled;}if(visible())timer=setTimeout(load,refreshDelay);}}
  }
  const link = key => '/#combination-backtest?' + new URLSearchParams({condition:key,occurrences:'100',multiple:'2'});
  function render(list,noFavorites) {
    const template=document.createElement('template');
    template.innerHTML=list.map(r=>`<tr data-key="${esc(r.key)}" data-condition-key="${esc(r.key)}"><td><a class="number" href="${esc(link(r.key))}" target="_top" aria-label="查看 ${esc(r.number)} 条件分析">${esc(r.number)}</a></td><td class="condition-content">${r.seq.map(v=>String(v).padStart(2,'0')).join(' ')}</td><td>${fixed(r.odds,0)}</td><td>${integer(r.intervalShare)}%</td><td>${fixed(r.previousMultiple)}</td><td>${fixed(r.currentMultiple)}</td><td>${CombinationFavorites.button(r.key,r.number)}</td></tr>`).join('')||(noFavorites?emptyState('暂无收藏','在“全部”中点击星标，即可收藏条件'):'<tr><td colspan="7" class="filter-empty">没有符合条件的结果</td></tr>');
    const tbody=filter.querySelector('tbody'),focused=tbody.contains(document.activeElement)?document.activeElement:null,old=new Map([...tbody.children].map(tr=>[tr.dataset.conditionKey,tr]));
    [...template.content.children].forEach((fresh,i)=>{
      let tr=old.get(fresh.dataset.conditionKey);
      if(tr){
        [...fresh.cells].forEach((cell,n)=>{if(tr.cells[n].innerHTML!==cell.innerHTML)tr.cells[n].innerHTML=cell.innerHTML;});
        old.delete(fresh.dataset.conditionKey);
      }else tr=fresh;
      if(tbody.children[i]!==tr)tbody.insertBefore(tr,tbody.children[i]||null);
    });
    old.forEach(tr=>tr.remove());
    if(focused?.isConnected&&document.activeElement!==focused)focused.focus({preventScroll:true});
    CombinationFavorites.paint();
  }
  filter.addEventListener('click',event=>{const button=event.target.closest('[data-favorite]');if(button)void CombinationFavorites.toggle(button);});
  document.querySelectorAll('[data-filter]').forEach(button=>button.addEventListener('click',()=>{
    filterMode=button.dataset.filter;page=1;
    document.querySelectorAll('[data-filter]').forEach(item=>item.setAttribute('aria-pressed',String(item===button)));
    void load();
  }));
  window.addEventListener('combination-favorites-change',()=>{if(filterMode==='favorites'){controller?.abort();loadingQuery=null;void load();}else CombinationFavorites.paint();});
  window.addEventListener('combination-resume',()=>{suspended=false;void load();});
  filter.querySelectorAll('[data-page]').forEach(button=>button.addEventListener('click',()=>{page+=button.dataset.page==='next'?1:-1;void load();}));
  window.addEventListener('combination-suspend',()=>{suspended=true;clearTimeout(timer);controller?.abort();epoch++;});
  void load();
})();

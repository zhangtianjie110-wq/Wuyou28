'use strict';

window.DrawTrends = (() => {
  const esc = value => String(value ?? '').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const categories = ['大','小','单','双','大单','大双','小单','小双'];
  function classify(value){
    const size = value >= 14 ? '大' : '小';
    const parity = value % 2 === 0 ? '双' : '单';
    return [size, parity, size + parity];
  }
  function summarize(rows){
    return categories.map(name=>{
      const indices = rows.flatMap((row,index)=>classify(row.result).includes(name)?[index]:[]);
      return {name, count:indices.length, gap:indices[0] ?? rows.length, unseen:indices.length===0};
    });
  }
  function render(result,limit){
    const rows = result.items.filter(row=>Number.isInteger(row.result)&&row.result>=0&&row.result<=27&&/^\d\s*\+\s*\d\s*\+\s*\d(?:\s*=\s*\d+)?$/.test(row.number||'')).slice(0,limit||100);
    const body = rows.map((row,index)=>{
      const matches = classify(row.result);
      const digits=row.number.split('=')[0].split('+').map(v=>v.trim());
      const rawTime=String(row.time||'').replace('T',' '),time=rawTime.length>=19?rawTime.slice(11,19):rawTime;
      return `<tr class="${index===0?'tr-latest':''}"><td class="tr-issue">${esc(row.nbr)}</td><td class="tr-time">${esc(time)}</td><td class="tr-result"><span class="tr-equation">${digits.map(value=>`<b class="tr-ball">${esc(value)}</b>`).join('<i>+</i>')}<i>=</i><b class="tr-total">${row.result}</b></span></td><td><div class="tr-result-tags"><span class="${matches[0]==='大'?'is-red':'is-blue'}">${matches[0]}</span><span class="${matches[1]==='双'?'is-red':'is-blue'}">${matches[1]}</span></div></td></tr>`;
    }).join('');
    return `<section class="trends-page" aria-label="开奖记录"><div class="tr-scroll" tabindex="0" role="region" aria-label="最近100期开奖记录，最新一期在上"><table class="tr-table" aria-label="最近100期开奖记录"><colgroup><col class="tr-issue-col"><col class="tr-time-col"><col class="tr-result-col"><col class="tr-tags-col"></colgroup><thead><tr>${['期号','时间','号码','组合'].map(name=>`<th scope="col">${name}</th>`).join('')}</tr></thead><tbody class="tr-records">${body||'<tr><td colspan="4" class="tr-empty" role="status">暂无开奖记录</td></tr>'}</tbody></table></div></section>`;
  }
  function update(host,result,limit){
    const template=document.createElement('template');template.innerHTML=render(result,limit);
    const tbody=host.querySelector('.tr-records'),fresh=template.content.querySelector('.tr-records');
    const key=row=>row.querySelector('.tr-issue')?.textContent;
    const old=new Map([...tbody.children].map(row=>[key(row),row]));
    [...fresh.children].forEach((next,index)=>{
      let row=old.get(key(next));
      if(row){
        if(row.className!==next.className)row.className=next.className;
        [...next.cells].forEach((cell,i)=>{if(row.cells[i].innerHTML!==cell.innerHTML)row.cells[i].innerHTML=cell.innerHTML;});
        old.delete(key(next));
      }else row=next;
      if(tbody.children[index]!==row)tbody.insertBefore(row,tbody.children[index]||null);
    });
    old.forEach(row=>row.remove());
  }
  return {render, update, summarize, classify};
})();

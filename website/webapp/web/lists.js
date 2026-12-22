/* 遗漏页和条件页 */
'use strict';
/* ========== 遗漏页（#5 键帽） ========== */
function pageMiss() {
  const tail = S.missKind == 'tail';
  const list = tail ? TAILMISS : MISS;
  return `<div class="wrap"><div class="toolbar glass bar1"><div class="pills glass"><button data-miss="sum" class="${tail ? '' : 'on'}">和值</button><button data-miss="tail" class="${tail ? 'on' : ''}">尾数</button></div>
 </div>${
   ST('miss') ??
   `
 <div class="grid" style="grid-template-columns:repeat(${tail ? 5 : 7},1fr)">${list
   .map(x => {
     const t = tierP(x.p);
     return `<div class="key ${tail ? 'cn ' : ''}t${t} ${tail && x.n == missTail() ? 'pick' : ''}" style="height:96px" ${tail ? `data-tailmiss="${x.n}"` : `data-ana="${x.n}"`}><div class="k1" style="font-size:32px">${tail ? '尾' + x.n : pad(x.n)}</div><div class="k2" style="font-size:16px;margin-top:5px">${x.p}%</div></div>`;
   })
   .join('')}</div>${tail ? tailNext() : ''}`
 }</div>`;
}
/* 尾数下面：上一期是这个尾数时，下一期各尾数的遗漏；默认看最新一期的尾数，点上面的尾数切换 */
const missTail = () => S.missTail ?? (W28.sumAt(W28.n) ?? 0) % 10;
function tailNext() {
  const a = missTail();
  return `<div class="h2" style="font-size:16px;margin:34px 4px 16px">上一期尾${a}，下一期开出<span class="cap" style="margin-left:10px">${S.missTail == null ? '最新一期就是尾' + a + '，' : ''}点上面的尾数可以切换</span></div>
 <div class="grid" style="grid-template-columns:repeat(5,1fr)">${TAILS.slice(a * 10, a * 10 + 10)
   .map(
     c =>
       `<div class="key cn t${tierM(c.m)}" style="height:96px" data-cond="${c.key}"><div class="k1" style="font-size:26px">尾${a} 尾${c.tail % 10}</div><div class="k2" style="font-size:16px;margin-top:5px">${Math.round(c.m * 100)}%</div></div>`,
   )
   .join('')}</div>`;
}
function condList(f = S.filter) {
  let L;
  if (S.condKind == 'fav') L = S.fav.map(k => W28.condition(k)).filter(Boolean);
  else if (S.condKind == 'tail') L = TAILS.slice();
  else {
    L = COND[S.condKind];
    if (S.condFirst >= 0) L = L.filter(c => c.nums[0] == S.condFirst);
  }
  if (fOn(f) && filtered()) L = L.filter(c => passes(c, f));
  return L.slice().sort((a, b) => (b.m - a.m) * -S.condDir || (a.id < b.id ? -1 : 1));
}
/* ========== 条件页（定稿：标签居中、首号 28 键、排序只切高低、8 列小卡片每页 48 个） ========== */
const nm = c => (c.tail != null ? '尾' + c.id : c.id);
const AR = d =>
  `<svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round">${d < 0 ? '<path d="M12 5v14M6 13l6 6 6-6"/>' : '<path d="M12 19V5M6 11l6-6 6 6"/>'}</svg>`;
function pageCond() {
  const L = condList(),
    k = S.condKind,
    per = 48,
    n = Math.max(1, Math.ceil(L.length / per)),
    p = Math.min(S.cpg || 1, n);
  const tabs = `<div class="pills glass">${[
    [2, '二串'],
    [3, '三串'],
    ['tail', '尾数'],
    ['fav', '收藏'],
  ]
    .map(t => `<button data-ck="${t[0]}" class="${k == t[0] ? 'on' : ''}">${t[1]}</button>`)
    .join('')}</div>`;
  const first =
    k == 2 || k == 3
      ? `<div class="glass rfirst">${R(28)
          .map(
            i =>
              `<span class="key s ${S.condFirst == i ? 't1' : ''}" data-first="${i}" style="height:36px;font:700 14px Inter;border-radius:10px;${S.condFirst == i ? '' : 'color:var(--ink2)'}">${pad(i)}</span>`,
          )
          .join('')}</div>`
      : '<div style="height:14px"></div>';
  const top = `<div class="toolbar glass bar1" style="display:grid;grid-template-columns:1fr auto 1fr;position:relative;z-index:50"><span></span>${tabs}<span style="display:flex;gap:10px;justify-content:flex-end">${filtered() ? `<button class="btn glass ${fOn(S.filter) ? 'on' : ''}" data-act="filter">${IC.filter}筛选</button>` : ''}<button class="btn glass" data-act="sort">${IC.sort}排序<span style="display:flex;color:var(--blue)">${AR(S.condDir)}</span></button></span></div>${first}`;
  const K = c => {
    const t = tierM(c.m);
    return `<div class="key ${t ? 't' + t : ''} kc${c.tail != null ? ' cn' : ''}" data-cond="${c.key}"><div class="k1" style="font-size:20px">${nm(c)}</div><div class="k2" style="font-size:14px;margin-top:4px">${Math.round(c.m * 100)}%</div></div>`;
  };
  return `<div class="wrap">${top}${
    ST('cond') ??
    (L.length
      ? `<div class="kg" style="grid-template-columns:repeat(8,1fr);gap:16px 14px">${L.slice((p - 1) * per, p * per)
          .map(K)
          .join('')}</div>${n > 1 ? pager(n, p, 'c') : ''}`
      : `<section class="glass" style="padding:60px;text-align:center"><div class="h2">${k == 'fav' ? '还没有收藏' : '没有符合的条件'}</div><div class="cap" style="margin-top:8px">${k == 'fav' ? '在分析页点「收藏」，这里就会出现' : '换个首号或者放宽筛选试试'}</div></section>`)
  }</div>`;
}
CLICK.miss = v => {
  S.missKind = v;
  render(true);
};
CLICK.tailmiss = v => {
  S.missTail = +v;
  render(true);
};
CLICK.ck = v => {
  Object.assign(S, { condKind: isNaN(+v) ? v : +v, condFirst: -1, cpg: 1 });
  render(true);
};
CLICK.first = v => {
  Object.assign(S, { condFirst: +v == S.condFirst ? -1 : +v, cpg: 1 });
  render(true);
};
ACT.sort = () => {
  Object.assign(S, { condDir: -S.condDir, cpg: 1 });
  W28.saveFilter(S.filter, S.condDir);
  toast(S.condDir < 0 ? '遗漏倍数从高到低' : '遗漏倍数从低到高');
  render(true);
};

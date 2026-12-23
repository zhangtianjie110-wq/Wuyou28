/* 分析页 */
'use strict';
/* ========== 分析页（#7 四块大数据键帽） ========== */
function anaData(a = S.ana) {
  const D = W28.analysis(a.nums, a.tail),
    c = a.tail != null || a.nums.length < 2 || !W28.inCatalog(a.nums.join('-')) ? null : findCond(a.nums);
  D.id = a.tail != null ? '尾' + W28.tailDigits(a.tail).join('') : c ? c.id : null;
  return D;
}
/* 出现时间：北京时间「月-日 时:分」，没取到时先显示省略号，取到后自动补上（/api/public/draw-times） */
const fmt = o => {
  const s = W28.timeOf(o.issue);
  return s ? s.slice(5, 16) : '…';
};
/* 取开奖时间：取到了重画；没取到就 10 秒后再试一次，不会连着请求 */
const NT = {};
function needTimes(id, issues, missing, draw) {
  W28.loadTimes(issues).then(got => {
    if (got) draw();
    else if (missing()) {
      clearTimeout(NT[id]);
      NT[id] = setTimeout(() => {
        if (missing()) needTimes(id, issues, missing, draw);
      }, 10000);
    }
  });
}
let ANA = null;
/* 四个数字块一样宽、一样的字号；最长的数字放不下时四个一起缩小 */
const bigSize = v => {
  const s = String(v),
    w = [...s].reduce((t, c) => t + (c == '.' ? 0.3 : 0.64), 0);
  return Math.min(50, Math.floor(150 / w));
};
function pageAna() {
  const D = (ANA = anaData()),
    a = S.ana;
  lsSet('wy28ana', JSON.stringify({ nums: a.nums, tail: a.tail }));
  const p = Math.round((D.cur / D.odds) * 100),
    t = tierP(p),
    fav = S.fav.includes(D.key);
  const n = a.count == 0 ? D.occ.length : Math.min(a.count, D.occ.length),
    show = D.occ.slice(-n);
  const numsCaps = D.tail
    ? [0, 1]
        .map(i => {
          const x = W28.tailDigits(a.tail)[i];
          return `<span class="key ${x == null ? '' : 't1'}" style="width:58px;height:58px;font:800 22px NotoSC;border-radius:16px" data-tpad="${i}">${x == null ? '＋' : '尾' + x}</span>`;
        })
        .join('')
    : a.nums
        .map(
          (x, i) =>
            `<span class="key t1" style="width:58px;height:58px;font:800 24px Inter;border-radius:16px" data-pad="${i}">${pad(x)}</span>`,
        )
        .join('');
  const big = [
    ['当前遗漏', D.cur, '期', t],
    ['出现次数', D.count, '次', 0],
    ['赔率', D.odds, '', 0],
    ['最大间隔', D.max, '期', 0],
  ];
  const size = Math.min(...big.map(x => bigSize(x[1])));
  const segs = ['一串', '二串', '三串', '尾数'];
  const segOn = D.tail ? 3 : a.nums.length - 1;
  const recAll = D.occ.slice().reverse().slice(0, a.recs),
    rN = Math.ceil(recAll.length / 60),
    rP = Math.min(S.rpg || 1, rN),
    rOff = (rP - 1) * 60,
    rec = recAll.slice(rOff, rOff + 60);
  return `<div class="wrap"><div class="toolbar glass bar1" style="display:grid;grid-template-columns:1fr auto 1fr"><span></span><div class="pills glass">${segs.map((x, i) => `<button data-seg="${i}" class="${i == segOn ? 'on' : ''}">${x}</button>`).join('')}</div>
  ${a.tail >= 100 ? '<span></span>' : `<button class="btn glass" data-act="star" style="justify-self:end">${IC.star(fav)}${fav ? '已收藏' : '收藏'}</button>`}</div>
  <div class="anacaps" style="display:flex;align-items:center;justify-content:center;gap:16px;margin:4px 0 26px">${numsCaps}</div>${
    ST('ana') ??
    `
 <div class="grid" style="grid-template-columns:repeat(4,minmax(0,1fr));gap:var(--gap);margin:6px 0 26px">${big.map(x => `<div class="key l t${x[3]}" style="height:132px"><div style="height:20px;font:500 13px/20px NotoSC;opacity:.75">${x[0]}</div><div class="big"><b style="font-size:${size}px">${x[1]}</b>${x[2] ? `<span>${x[2]}</span>` : ''}</div></div>`).join('')}</div>
 <section class="glass" style="padding:16px 26px 8px;margin-bottom:var(--gap)"><div style="display:flex;align-items:center;gap:10px;margin-bottom:6px"><span class="h2" style="font-size:16px">遗漏走势</span><span style="flex:1"></span><button class="btn glass" data-act="count">${cntLabel(a.count)}${IC.down}</button></div>
  ${chartHTML(240, D.key + ':' + a.count)}</section>
 <section class="glass" style="padding:16px 24px 26px"><div style="display:flex;align-items:center;gap:10px;margin-bottom:16px"><span class="h2" style="font-size:16px">出现记录</span><span style="flex:1"></span><button class="btn glass" data-act="recs">${cntLabel(S.ana.recs)}${IC.down}</button></div>
  <div class="grid" style="grid-template-columns:repeat(15,1fr);gap:16px 10px">${rec
    .map((o, i) => {
      const tt = tierP(o.p);
      return `<div class="key s t${tt}" style="height:50px" data-rec="${D.occ.length - 1 - i - rOff}"><b style="font:800 15px Inter;line-height:1">${o.p}%</b>${o.seq == null ? '<i class="badge" style="font-style:normal">当前</i>' : ''}</div>`;
    })
    .join('')}</div>${rN > 1 ? pager(rN, rP, 'r') : ''}</section>`
  }</div>`;
}

function cntSheet(kind) {
  const opts = kind == 'count' ? [100, 200, 500, 1000, 0] : [50, 100, 500, 1000],
    cur = kind == 'count' ? S.ana.count : S.ana.recs;
  openSheet(
    `<div class="h2" style="margin-bottom:18px">${kind == 'count' ? '显示次数' : '出现记录条数'}</div><div class="grid" style="grid-template-columns:repeat(${opts.length == 4 ? 2 : 3},minmax(0,1fr));gap:16px 12px">${opts.map(o => `<span class="key cn ${o == cur ? 't1' : ''}" style="height:72px;border-radius:20px;flex-direction:row;align-items:center;justify-content:center" data-cnt="${kind}:${o}"><span style="display:inline-flex;align-items:baseline;gap:4px;line-height:1"><b style="font:800 ${o ? 26 : 20}px Inter,NotoSC;line-height:1">${o || '全部'}</b>${o ? '<span style="font:600 12px NotoSC;opacity:.7;line-height:1">次</span>' : ''}</span></span>`).join('')}</div>`,
  );
}
function recSheet(i) {
  const o = ANA.occ[i];
  if (o.seq != null && !W28.timeOf(o.issue)) {
    const D = ANA,
      here = () => ANA.key === D.key && layer.querySelector('[data-recsheet="' + i + '"]');
    needTimes(
      'rec',
      [o.issue],
      () => here() && !W28.timeOf(o.issue),
      () => {
        if (here()) recSheet(i);
      },
    );
  }
  const t = tierP(o.p),
    nums = S.ana.tail != null ? W28.tailDigits(S.ana.tail).map(x => '尾' + x).join(' ') : S.ana.nums.map(pad).join(' ');
  openSheet(`<div data-recsheet="${i}" style="display:flex;align-items:center;gap:16px;margin-bottom:18px"><div class="key l t${t}" style="width:84px;height:84px;font:800 22px Inter;border-radius:20px">${o.p}%</div><div><div style="font:800 22px NotoSC">${o.seq ? '第 ' + o.seq + ' 次' : '当前'}</div><div class="cap">${o.seq ? '出现记录' : '还没开出'}</div></div></div>
 <div style="border-radius:18px;background:var(--panel)">${[
   ['序号', o.seq || '当前'],
   ['出现时间', o.seq ? fmt(o) : '还没开出'],
   ['内容', nums],
   ['间隔', o.gap + ' 期'],
   ['间隔 ÷ 赔率', `<span style="color:${t ? `var(--c${t})` : 'inherit'}">${o.p}%</span>`],
 ]
   .map(
     r =>
       `<div class="row"><span class="cap">${r[0]}</span><span style="flex:1"></span><b style="font:700 14.5px Inter,NotoSC">${r[1]}</b></div>`,
   )
   .join('')}
 <div class="row" style="height:62px"><span class="cap">下一期和值</span><span style="flex:1"></span>${o.next != null ? `<span class="key s t1" style="width:44px;height:40px;font:800 17px Inter" data-ana="${o.next}">${pad(o.next)}</span>` : '<b style="font:700 14px NotoSC;color:var(--blue)">还没开奖</b>'}</div></div>`);
}
function padSheet(slot) {
  openSheet(`<div style="display:flex;align-items:center;margin-bottom:16px"><span class="h2">选第 ${slot + 1} 个号码</span><span style="flex:1"></span><span class="cap">当前 ${pad(S.ana.nums[slot])}</span></div>
 <div class="grid" style="grid-template-columns:repeat(7,1fr);gap:14px 10px">${R(28)
   .map(
     i =>
       `<span class="key s ${S.ana.nums[slot] == i ? 't1' : ''}" style="height:44px;font:800 16px Inter" data-setnum="${slot}:${i}">${pad(i)}</span>`,
   )
   .join('')}</div>`);
}
/* 选尾数：第 1 个是上一期，第 2 个是这一期；只选一个就只看这个尾数 */
function tailSheet(slot) {
  const D = W28.tailDigits(S.ana.tail),
    key = (v, text, on) =>
      `<span class="key s cn ${on ? 't1' : ''}" style="height:52px;font:800 17px Inter,NotoSC" data-settail="${slot}:${v}">${text}</span>`;
  openSheet(`<div style="display:flex;align-items:center;margin-bottom:16px"><span class="h2">选第 ${slot + 1} 个尾数</span><span style="flex:1"></span><span class="cap">${D[slot] == null ? '现在只看一个尾数' : '当前 尾' + D[slot]}</span></div>
 <div class="grid" style="grid-template-columns:repeat(5,1fr);gap:14px 10px">${R(10)
   .map(i => key(i, '尾' + i, D[slot] == i))
   .join('')}</div>${slot && D.length == 2 ? `<div class="grid" style="margin-top:18px">${key('', `不选，只看尾${D[0]}`)}</div>` : ''}`);
}
CLICK.tail = v => analyse([], +v);
CLICK.tpad = v => tailSheet(+v);
CLICK.settail = v => {
  const [slot, x] = v.split(':'),
    D = W28.tailDigits(S.ana.tail);
  if (x === '') D.pop();
  else D[slot] = +x;
  closeSheet();
  analyse([], D.length == 1 ? 100 + D[0] : D[0] * 10 + D[1]);
};
CLICK.ana = v => {
  closeSheet();
  analyse([+v]);
};
/* 条件的写法：尾数 "t37"，号码组合 "5-22" */
CLICK.cond = v => {
  closeSheet();
  if (v[0] == 't') analyse([], +v.slice(1));
  else analyse(v.split('-').map(Number));
};
CLICK.seg = v => {
  const k = +v;
  if (k == 3) {
    // 从号码换成尾数：取最后两个号码的尾数，只有一个号码就只看它的尾数
    const D = S.ana.nums.slice(-2).map(x => x % 10);
    if (D.length) analyse([], D.length == 1 ? 100 + D[0] : D[0] * 10 + D[1]);
    return;
  }
  let nums = (S.ana.tail != null ? [5, 22] : S.ana.nums).slice(0, k + 1);
  while (nums.length < k + 1) {
    let x = (nums[nums.length - 1] + 7) % 28;
    while (nums.includes(x)) x = (x + 1) % 28;
    nums.push(x);
  }
  if (k && !findCond(nums)) {
    const c = COND[k + 1].find(c => c.nums[0] == nums[0]);
    if (c) nums = c.nums.slice();
  }
  Object.assign(S.ana, { tail: null, nums });
  S.rpg = 1;
  render(true);
};
CLICK.pad = v => padSheet(+v);
CLICK.setnum = v => {
  const [i, x] = v.split(':').map(Number);
  S.ana.nums[i] = x;
  S.rpg = 1;
  closeSheet();
  render(true);
};
CLICK.cnt = v => {
  const [k, x] = v.split(':');
  S.ana[k] = +x;
  lsSet('wy28' + k, x);
  S.rpg = 1;
  closeSheet();
  render(true);
};
CLICK.rec = v => recSheet(+v);
ACT.count = () => cntSheet('count');
ACT.recs = () => cntSheet('recs');
ACT.star = () => {
  toast(W28.toggleFav(ANA.key) ? '已收藏' : '已取消收藏');
  render(true);
};

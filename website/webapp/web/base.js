/* 公共部分：数据、状态、小部件、弹窗、只改有变化的地方（patch）。各页面在自己的文件里，最后由 app.js 接起来。 */
'use strict';
/* ========== 数据：真实开奖历史，统计口径和 App 一致（见 core.js） ========== */
const pad = n => String(n).padStart(2, '0');
const R = n => Array.from({ length: n }, (_, i) => i);
const tierP = p => (p >= 300 ? 3 : p >= 200 ? 2 : p >= 100 ? 1 : 0);
const tierM = m => tierP(Math.round(m * 100));
const lsGet = (k, d) => {
  try {
    const v = localStorage.getItem(k);
    return v == null ? d : v;
  } catch (e) {
    return d;
  }
};
const lsSet = (k, v) => {
  try {
    localStorage.setItem(k, v);
  } catch (e) {}
};
const maxGap = list => {
  let m = 0;
  for (const o of list) if (o.gap > m) m = o.gap;
  return m;
};
let MISS = [],
  TAILMISS = [],
  COND = { 1: [], 2: [], 3: [] },
  TAILS = [];
function refreshData() {
  if (!W28.n) return;
  MISS = W28.misses();
  TAILMISS = W28.tailMisses();
  COND = W28.conditions();
  TAILS = W28.tails();
}
/* 筛选：当前倍数、上次倍数、实际赔率、出现占比，四项同时生效（App：CondFilter / Model.passes） */
const F0 = () => ({ curLo: 0, curHi: null, lastLo: 0, lastHi: null, oddLo: 100, oddHi: null, shareK: 2.5, shareP: null, shareN: null });
const fOn = W28.filterOn;
const fSet = (f, i) =>
  [f.curLo != 0 || f.curHi != null, f.lastLo != 0 || f.lastHi != null, f.oddLo != 100 || f.oddHi != null, f.shareP != null, f.shareN != null][i];
const passes = W28.passes;
const findCond = nums => W28.condition(nums.join('-'));
const filtered = () => S.condKind != 'fav'; // 收藏不筛
/* 二串、三串、尾数共用一份筛选；尾数的赔率都是 100，实际赔率这一项对它不起作用 */
const kindFilter = f => (S.condKind == 'tail' ? { ...f, oddLo: 100, oddHi: null } : f);
/* 分析页看的组合记在浏览器里，刷新后还是它。
   keep、keepTail：号码和尾数各自最后看的，切换「一串、二串、三串、尾数」时用，切回来还是原来的 */
function anaSaved() {
  try {
    const a = JSON.parse(lsGet('wy28ana', '')),
      ok = (x, m) => Number.isInteger(x) && x >= 0 && x <= m,
      list = v => Array.isArray(v) && v.length >= 1 && v.length <= 3 && v.every(x => ok(x, 27)),
      keepTail = ok(a.keepTail, 99) ? a.keepTail : null;
    if (a.tail != null && ok(a.tail, 109)) return { nums: [], tail: a.tail, keep: list(a.keep) ? a.keep : [5, 22], keepTail };
    if (list(a.nums)) return { nums: a.nums, tail: null, keep: list(a.keep) ? a.keep : a.nums.slice(), keepTail };
  } catch (e) {}
  return { nums: [5, 22], tail: null, keep: [5, 22], keepTail: null };
}
/* 刷新前停在哪（标签、首号、页码、滚到的位置）：离开页面时记下来（app.js），只在这个标签页里有用 */
const BACK = (() => {
  try {
    const b = JSON.parse(sessionStorage.getItem('wy28back')) || {},
      num = (x, lo, hi) => (Number.isInteger(x) && x >= lo && x <= hi ? x : undefined),
      one = (x, L) => (L.includes(x) ? x : undefined);
    return {
      state: {
        missKind: one(b.missKind, ['sum', 'tail']) ?? 'sum',
        condKind: one(b.condKind, [2, 3, 'tail', 'fav']) ?? 2,
        condFirst: num(b.condFirst, -1, 27) ?? -1,
        msgKind: one(b.msgKind, ['fav', 'sys']),
        cpg: num(b.cpg, 1, 999),
        rpg: num(b.rpg, 1, 999),
        mpg: num(b.mpg, 1, 999),
      },
      day: num(b.day, 0, 2) ?? 0,
      hpg: num(b.hpg, 1, 99) ?? 1,
      page: b.page,
      y: num(b.y, 1, 1e6) ?? 0,
    };
  } catch (e) {
    return { state: { missKind: 'sum', condKind: 2, condFirst: -1 }, day: 0, hpg: 1, page: '', y: 0 };
  }
})();
/* ========== 状态 ========== */
const S = {
  page: 'home',
  ...BACK.state,
  condDir: -1,
  filter: F0(),
  ana: { ...anaSaved(), count: +lsGet('wy28count', 100), recs: +lsGet('wy28recs', 50) },
  user: null,
  want: '',
  load: 'loading',
  phase: 'count',
  maint: 0,
  late: false,
  offline: false,
  landed: null,
  msgNew: new Set(),
  get fav() {
    return W28.fav;
  },
  secs: 0,
  issue: 0,
  until: null,
};
/* ========== 小部件 ========== */
const SV = (p, s = 18, w = 2) =>
  `<svg width="${s}" height="${s}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="${w}" stroke-linecap="round" stroke-linejoin="round">${p}</svg>`;
const IC = {
  bell: SV('<path d="M6 9a6 6 0 1 1 12 0c0 6 2.5 7.5 2.5 7.5h-17S6 15 6 9M10 20a2 2 0 0 0 4 0"/>', 19, 1.9),
  filter: SV(
    '<path d="M4 6h9M17 6h3M4 12h3M11 12h9M4 18h11M19 18h1"/><circle cx="15" cy="6" r="2"/><circle cx="9" cy="12" r="2"/><circle cx="17" cy="18" r="2"/>',
    17,
  ),
  sort: SV('<path d="M7 4v16M3 16l4 4 4-4M17 20V4M13 8l4-4 4 4"/>', 17),
  down: SV('<path d="m6 9 6 6 6-6"/>', 14, 2.2),
  star: f =>
    SV('<path d="m12 3 2.8 5.7 6.2.9-4.5 4.4 1 6.2L12 17.3 6.5 20.2l1-6.2L3 9.6l6.2-.9z"/>', 18)
      .replace('fill="none"', `fill="${f ? '#f5b400' : 'none'}"`)
      .replace('stroke="currentColor"', `stroke="${f ? '#f5b400' : 'currentColor'}"`),
};
function toast(t) {
  document.querySelectorAll('.toast').forEach(x => x.remove());
  const d = document.createElement('div');
  d.className = 'toast';
  d.textContent = t;
  document.body.appendChild(d);
  setTimeout(() => d.remove(), 1600);
}
const esc = s => String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
const mmss = s => pad(Math.floor(s / 60)) + ':' + pad(s % 60);
const badPassword = p =>
  p.length < 10 || p.length > 64 ? '新密码需要 10～64 个字符' : p !== p.trim() ? '密码不能以空格开头或结尾' : '';
/* ========== 点击 ==========
   整个网站只有一处监听点击（app.js）。带 data-名字 的元素被点到时，执行这里登记的同名处理；data-act 再按值分。 */
const CLICK = {},
  ACT = {};
/* ========== 翻页条 ==========
   PAGERS：每种列表的「页码存在哪、翻完看哪个元素」；key 见各处的 pager(总页数, 当前页, key) */
const PAGERS = { c: ['cpg', '.kg'], r: ['rpg', '[data-rec]'], m: ['mpg', '.mrow'] };
function pager(n, p, key) {
  let L = R(n).map(i => i + 1);
  if (n > 7) {
    const a = Math.max(2, Math.min(p - 1, n - 4)),
      b = Math.min(n - 1, Math.max(p + 1, 5));
    L = [1, ...(a > 2 ? ['…'] : []), ...L.slice(a - 1, b), ...(b < n - 1 ? ['…'] : []), n];
  }
  const k = (x, v, on, off) =>
    `<button class="key s pg${on ? ' t1' : ''}" ${off ? 'disabled' : `data-pg="${key}:${v}"`}>${x}</button>`;
  return `<div class="pager">${k('‹', p - 1, 0, p <= 1)}${L.map(x => (x == '…' ? '<span class="pgdot">…</span>' : k(x, x, x == p))).join('')}${k('›', p + 1, 0, p >= n)}</div>`;
}
CLICK.pg = v => {
  const [key, p] = v.split(':');
  if (key == 'h') return homePage(+p);
  const [name, first] = PAGERS[key];
  S[name] = +p;
  render(true);
  const t = document.querySelector(first);
  if (t && t.getBoundingClientRect().top < 0) t.scrollIntoView({ block: 'center' });
};
/* ========== 弹层 ========== */
const layer = document.getElementById('layer');
const openSheet = h => {
  layer.innerHTML = `<div class="mask" data-close="1"><div class="sheet">${h}</div></div>`;
};
const closeSheet = () => (layer.innerHTML = '');
/* 在弹窗里按下、拖到外面松手不算点了外面 */
let DOWN = null;
addEventListener(
  'pointerdown',
  e => {
    DOWN = e.target;
  },
  true,
);
/* 弹窗开着时，滚轮只滚弹窗里能滚的部分，不带动后面的页面 */
addEventListener(
  'wheel',
  e => {
    const box = document.getElementById('acct') || layer.firstElementChild;
    if (!box || e.ctrlKey) return;
    for (let el = e.target; el && box.contains(el); el = el.parentElement) {
      if (
        el.scrollHeight > el.clientHeight + 1 &&
        /auto|scroll/.test(getComputedStyle(el).overflowY) &&
        (e.deltaY < 0 ? el.scrollTop > 0 : el.scrollTop + el.clientHeight < el.scrollHeight - 1)
      )
        return;
    }
    e.preventDefault();
  },
  { passive: false },
);
/* 弹窗里的输入框：打开就能打字，按回车等于点「确定」 */
function sheetInput(id, ok) {
  const i = document.getElementById(id);
  i.focus();
  i.select();
  layer.querySelectorAll('.sheet input').forEach(x =>
    x.addEventListener('keydown', e => {
      if (e.key == 'Enter' && !e.isComposing) {
        e.preventDefault();
        ok();
      }
    }),
  );
}
/* ========== 只改有变化的地方 ==========
   同一页重画时逐个对比新旧内容，只改不一样的：鼠标悬停、正在播的动画、输入框、走势图位置都不受影响。
   data-keep 相同的整块不动（走势图自己管）；data-fresh 的每次换新（开奖动画从时间算画面，要干净的球）。 */
function patch(el, html) {
  const t = document.createElement('template');
  t.innerHTML = html;
  morph(el, t.content);
}
function morph(a, b) {
  let x = a.firstChild;
  for (const y of [...b.childNodes]) {
    const next = x && x.nextSibling;
    if (!x) a.append(y);
    else if (!alike(x, y)) x.replaceWith(y);
    else if (x.nodeType != 1) {
      if (x.data != y.data) x.data = y.data;
    } else if (!x.dataset.keep) {
      for (const { name } of [...x.attributes]) if (!y.hasAttribute(name)) x.removeAttribute(name);
      for (const { name, value } of y.attributes) if (x.getAttribute(name) != value) x.setAttribute(name, value);
      morph(x, y);
    }
    x = next;
  }
  while (x) {
    const next = x.nextSibling;
    x.remove();
    x = next;
  }
}
const alike = (x, y) =>
  x.nodeName == y.nodeName &&
  (x.nodeType != 1 || (x.dataset.keep == y.dataset.keep && x.dataset.fresh == null && y.dataset.fresh == null));
/* ========== 加载 / 空 / 失败 ========== */
const SIC = {
  empty: SV(
    '<path d="M4 13h4l2 3h4l2-3h4"/><path d="M5.5 6.5 4 13v5a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-5l-1.5-6.5A2 2 0 0 0 16.6 5H7.4a2 2 0 0 0-1.9 1.5z"/>',
    28,
    1.8,
  ),
  err: SV('<path d="M2 8.5a15 15 0 0 1 20 0M5.5 12a10 10 0 0 1 13 0M9 15.5a5 5 0 0 1 6 0"/><path d="m4 4 16 16"/>', 28, 2),
};
const EMPTY = { home: '暂无开奖记录', miss: '暂无遗漏数据', cond: '暂无条件', ana: '这个组合还没出现过' };
function stBox(kind, pad) {
  const e = kind == 'error';
  return `<section class="glass stbox" style="padding:${pad}"><div class="stic ${e ? 'err' : ''}">${e ? SIC.err : SIC.empty}</div><div class="h2" style="font-size:17px">${e ? '加载失败' : EMPTY[S.page]}</div>${e ? `<button class="btn glass" data-act="retry" style="color:var(--blue);margin-top:4px">重试</button>` : ''}</section>`;
}
const skLine = (w, h = 10, r = 5) => `<i class="sk" style="display:block;width:${w};height:${h}px;border-radius:${r}px"></i>`;
const skKeys = (n, cols, h, gap, r = 16) =>
  `<div class="grid" style="grid-template-columns:repeat(${cols},minmax(0,1fr));gap:${gap}">${R(n)
    .map(
      () =>
        `<div class="skkey" style="height:${h}px;border-radius:${r}px">${skLine('46%', h > 90 ? 22 : 16, 6)}${skLine('30%', 8, 4)}</div>`,
    )
    .join('')}</div>`;
function ST(kind) {
  const s = kind == 'ana' && S.load == 'ok' && ANA && !ANA.count ? 'empty' : S.load;
  if (s == 'ok') return null;
  if (s != 'loading') return stBox(s, '84px 40px');
  if (kind == 'miss') return skKeys(S.missKind == 'tail' ? 10 : 28, S.missKind == 'tail' ? 5 : 7, 112, '22px 18px', 16);
  if (kind == 'cond') return skKeys(30, 10, 100, '20px 16px', 16);
  if (kind == 'home') {
    const b = 72;
    return `<section class="glass" style="padding:20px 36px 22px;border-radius:32px"><div style="display:flex;justify-content:space-between">${skLine('120px', 16)}${skLine('100px', 16)}</div>
  <div style="display:flex;align-items:center;justify-content:space-between;margin:14px 120px 18px">${R(4)
    .map(() => `<i class="sk" style="width:${b}px;height:${b}px;border-radius:50%"></i>`)
    .join('<span style="width:14px"></span>')}</div>${skLine('100%', 6, 3)}</section>
  <section class="glass" style="padding:0 0 10px;margin-top:28px"><div class="hhead"><span class="h2" style="font-size:20px">开奖历史</span></div>${R(
    8,
  )
    .map(
      k =>
        `<div style="display:flex;align-items:center;height:66px;margin:0 34px;${k ? 'border-top:1px solid var(--line)' : ''}"><div style="display:flex;flex-direction:column;gap:6px">${skLine('90px', 11)}${skLine('60px', 8)}</div><span style="flex:1"></span><span style="display:flex;gap:8px">${R(
          4,
        )
          .map(() => `<i class="sk" style="width:44px;height:42px;border-radius:12px"></i>`)
          .join(
            '',
          )}</span><span style="width:60px"></span><i class="sk" style="width:52px;height:30px;border-radius:9px"></i></div>`,
    )
    .join('')}</section>`;
  }
  if (kind == 'ana') {
    return `<div class="grid" style="grid-template-columns:repeat(4,minmax(0,1fr));gap:var(--gap);margin:6px 0 26px">${R(4)
      .map(
        () =>
          `<div class="skkey" style="height:132px;border-radius:24px;align-items:flex-start;padding:0 24px">${skLine('40%', 10)}${skLine('60%', 40, 8)}</div>`,
      )
      .join('')}</div>
  <section class="glass" style="padding:16px 26px 16px;margin-bottom:var(--gap)"><span class="h2" style="font-size:16px">遗漏走势</span><div style="display:flex;align-items:flex-end;gap:5px;height:196px;margin-top:12px">${R(
    60,
  )
    .map(i => `<i class="sk" style="flex:1;height:${18 + Math.abs(Math.sin(i * 1.7)) * 60}%;border-radius:4px 4px 2px 2px"></i>`)
    .join('')}</div></section>
  <section class="glass" style="padding:16px 24px 26px"><span class="h2" style="font-size:16px">出现记录</span><div style="margin-top:16px">${skKeys(15, 15, 58, '16px 10px', 12)}</div></section>`;
  }
  return '';
}
ACT.retry = () => {
  S.load = 'loading';
  render(true);
  W28.retry();
};

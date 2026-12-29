/* 菜单、换页、点击分发、键盘、数据更新，最后启动 */
'use strict';
/* ========== 渲染与路由 ========== */
const PAGES = { home: pageHome, miss: pageMiss, cond: pageCond, ana: pageAna, msg: pageMsg, me: pageMe, login: pageAuth };

const NI = {
  home: '<path d="M3 11.5 12 4l9 7.5"/><path d="M5.5 9.5V20h13V9.5"/><path d="M10 20v-5.5h4V20"/>',
  miss: '<rect x="3.5" y="3.5" width="7" height="7" rx="2"/><rect x="13.5" y="3.5" width="7" height="7" rx="2"/><rect x="3.5" y="13.5" width="7" height="7" rx="2"/><rect x="13.5" y="13.5" width="7" height="7" rx="2"/>',
  cond: '<path d="M8 6h12M8 12h12M8 18h12"/><circle cx="4" cy="6" r="1"/><circle cx="4" cy="12" r="1"/><circle cx="4" cy="18" r="1"/>',
  ana: '<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>',
};
const nic = (k, w = 20) =>
  `<svg width="${w}" height="${w}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${NI[k]}</svg>`;
function topNav() {
  const T = [
    ['home', '首页'],
    ['miss', '遗漏'],
    ['cond', '条件'],
    ['ana', '分析'],
  ];
  return `<header class="tn"><span><a href="#me" class="tn-c glass ${S.page == 'me' ? 'on' : ''}" title="我的"><span class="av"></span></a></span><nav class="tn-pill glass">${T.map(([k, n]) => `<a href="#${k}" class="${S.page == k ? 'on' : ''}">${nic(k, 18)}${n}</a>`).join('')}</nav><span style="display:flex;justify-content:flex-end"><a href="#msg" class="tn-c tn-bell glass ${S.page == 'msg' ? 'on' : ''}" title="消息">${IC.bell}${hasNews() ? '<i></i>' : ''}</a></span></header>`;
}
/* 画当前页。换了页（或在登录页）整页重画，同一页只改有变化的地方 */
let shown = '';
function render(keepScroll) {
  if (!S.user && S.page != 'login') {
    S.want = S.page;
    S.page = 'login';
    history.replaceState(null, '', '#login');
  }
  const app = document.getElementById('app'),
    y = scrollY;
  if (S.page == 'login') renderLogin(app);
  else {
    if (S.page == 'msg') msgRead();
    const html = `<div class="lay">${topNav()}<main>${PAGES[S.page]()}</main></div>`;
    if (S.page == shown) patch(app, html);
    else app.innerHTML = html;
  }
  shown = S.page;
  if (S.page == 'ana') initChart();
  drawSetup();
  if (keepScroll && scrollY != y) scrollTo(0, y);
  scrollBack();
}
/* 登录页重画时留住光标 */
function renderLogin(app) {
  const at = document.activeElement,
    id = at?.closest('#app input')?.id,
    range = id && [at.selectionStart, at.selectionEnd];
  app.innerHTML = `<main>${pageAuth()}</main>`;
  bindAuth();
  const i = id && document.getElementById(id);
  if (!i) return;
  i.focus({ preventScroll: true });
  i.setSelectionRange(...range);
}
/* ========== 换页 ==========
   浏览器「返回」时回到离开时的位置；点菜单和按钮进来的从顶部开始 */
const POS = {};
let navAt = 0;
history.scrollRestoration = 'manual';
addEventListener('scroll', () => (POS[S.page] = scrollY), { passive: true });
/* 刷新后滚回原来的位置：等内容够长了再滚；自己先动了，或者过了 10 秒，就不滚了 */
let backTo = BACK.y;
function scrollBack() {
  if (!backTo || S.load != 'ok' || S.page != BACK.page) return;
  if (document.documentElement.scrollHeight - innerHeight < backTo - 1) return;
  scrollTo(0, backTo);
  backTo = 0;
}
for (const name of ['wheel', 'pointerdown', 'keydown', 'hashchange'])
  addEventListener(name, () => (backTo = 0), { passive: true, capture: true });
setTimeout(() => (backTo = 0), 10000);
addEventListener('pagehide', () => {
  const { page, missKind, condKind, condFirst, msgKind, cpg, rpg, mpg } = S;
  try {
    sessionStorage.setItem(
      'wy28back',
      JSON.stringify({ page, missKind, condKind, condFirst, msgKind, cpg, rpg, mpg, day: H.day, hpg: H.pg, y: Math.round(scrollY) }),
    );
  } catch (e) {}
});
function setPage() {
  const p = location.hash.slice(1);
  S.page = Object.hasOwn(PAGES, p) && !(p == 'login' && S.user) ? p : 'home';
}
function go(p) {
  navAt = performance.now();
  if (location.hash != '#' + p) location.hash = p;
  else {
    S.page = p;
    render();
    scrollTo(0, 0);
  }
}
function pageEnter() {
  if (S.page == 'msg') {
    S.msgNew.clear();
    W28.messages().catch(() => {}); // 手机上读过、删过的，打开时取最新的
  }
  if (S.page == 'me') meLoad();
}
addEventListener('hashchange', () => {
  const was = S.page;
  setPage();
  if (S.page == 'login' && was != 'login') {
    AU.err = {};
    newCaptcha();
  }
  const y = performance.now() - navAt < 500 ? 0 : POS[S.page] || 0;
  navAt = 0;
  HOLD = null;
  closeSheet();
  pageEnter();
  render();
  scrollTo(0, y);
});
function analyse(nums, tail = null) {
  Object.assign(S.ana, { nums, tail });
  if (nums.length) Object.assign(S.ana, { keep: nums.slice(), keepTail: null });
  else if (tail < 100) S.ana.keepTail = tail; // 单个尾数不记：从号码点「尾数」一直是两个
  S.rpg = 1;
  go('ana');
}
addEventListener('resize', () => {
  if (S.page == 'ana') initChart();
});
/* ========== 点击和键盘 ========== */
CLICK.act = (v, el) => ACT[v](el);
CLICK.close = (v, el, e) => {
  if (e.target == el && (DOWN == el || !el.classList.contains('mask'))) closeSheet();
};
const CLICKS = Object.keys(CLICK)
  .map(k => `[data-${k}]`)
  .join();
document.addEventListener('click', e => {
  if (e.target.closest('a[href^="#"]')) navAt = performance.now();
  // 鼠标点过的按钮直接 blur：不然接着按一个键，浏览器会在按钮外面画一个框（focus-visible）
  if (e.detail) e.target.closest('button,a')?.blur();
  const el = e.target.closest(CLICKS);
  if (!el) return;
  const k = Object.keys(CLICK).find(k => el.dataset[k] != null);
  CLICK[k](el.dataset[k], el, e);
});
addEventListener('keydown', e => {
  if (e.key == 'Escape') {
    closeSheet();
    document.activeElement?.blur();
    return;
  }
  const typing = /INPUT|TEXTAREA/.test(document.activeElement?.tagName || '');
  if (typing || e.metaKey || e.ctrlKey || e.altKey || !S.user || document.getElementById('acct')) return;
  if (/^[1-4]$/.test(e.key)) {
    e.preventDefault();
    closeSheet();
    go(['home', 'miss', 'cond', 'ana'][+e.key - 1]);
  } else if (e.key == '?') {
    e.preventDefault();
    helpSheet();
  } else if (S.page == 'ana' && (e.key == 's' || e.key == 'S')) document.querySelector('[data-act=star]')?.click();
});
function helpSheet() {
  openSheet(
    `<div class="h2" style="margin-bottom:16px">键盘快捷键</div><div style="border-radius:18px;background:var(--panel)">${[
      ['1 2 3 4', '切到 首页 / 遗漏 / 条件 / 分析'],
      ['S', '在分析页收藏 / 取消收藏'],
      ['Esc', '关闭弹窗'],
      ['?', '打开这张表'],
    ]
      .map(
        r =>
          `<div class="row"><span>${r[0]
            .split(' ')
            .map(k => `<kbd>${k}</kbd>`)
            .join(' ')}</span><span style="flex:1"></span><span class="cap" style="color:var(--ink2)">${r[1]}</span></div>`,
      )
      .join('')}</div>`,
  );
}
/* ========== 数据和倒计时（照 App：Model.updateTime / pollIfNeeded / animateDraw） ========== */
let rollT = 0;
function tick() {
  if (!S.user || S.load != 'ok') return;
  const t = W28.timing(),
    ph = S.phase == 'roll' ? 'roll' : t.waiting ? 'wait' : 'count';
  const changed = ph != S.phase || t.maint > 0 != S.maint > 0 || t.late != S.late || t.offline != S.offline;
  Object.assign(S, { secs: t.secs, maint: t.maint, late: t.late, offline: t.offline, until: t.until, phase: ph });
  if (S.page != 'home') return;
  if (changed) return rh();
  const c = document.getElementById('cd');
  if (c) {
    c.textContent = mmss(S.secs);
    document.getElementById('cdbar').style.width = (Math.max(0, 210 - S.secs) / 210) * 100 + '%';
  }
  const m = document.getElementById('mt');
  if (m) m.textContent = mmss(S.maint);
}
setInterval(tick, 1000);
/* 数据更新后重画当前页；登录页不动 */
function live() {
  if (!S.user || S.page == 'login') return;
  render(true);
}
W28.on('state', st => {
  S.load = st;
  if (st == 'ok') {
    refreshData();
    S.issue = W28.n;
    tick();
  }
  live();
});
W28.on('history', () => {
  const before = S.issue,
    prev = (W28.recent.find(x => x.issue == before) || W28.recent[0]).digits;
  holdList();
  refreshData();
  S.issue = W28.n;
  if (before && S.issue == before + 1 && S.page == 'home' && !S.maint && !noMotion()) {
    S.phase = 'roll';
    drawResult(prev);
    rh();
    clearTimeout(rollT);
    rollT = setTimeout(() => {
      drawStop();
      S.phase = 'count';
      S.landed = S.issue;
      tick();
      rh();
      rollT = setTimeout(() => {
        S.landed = null;
      }, 1600);
    }, DA.END * 1000);
  } else {
    if (S.phase != 'roll') S.phase = 'count';
    tick();
    live();
  }
  homeTop();
  W28.messages().catch(() => {});
});
W28.on('fav', () => live());
W28.on('messages', () => live());
W28.on('error', m => toast(m));
W28.on('signedout', m => {
  toLogin(S.page == 'login' ? S.want : S.page);
  toast(m || '登录已失效，请重新登录');
});
/* 登录后取一次消息，每次开奖后再取。R108 以前「全部删除」只记在这台电脑上，第一次时发到服务器 */
function loadMessages() {
  const cut = +lsGet('wy28msgcut', 0);
  W28.messages(...(cut ? ['delete', { through: cut }] : []))
    .then(() => ['wy28msgcut', 'wy28seen'].forEach(k => localStorage.removeItem(k)))
    .catch(() => {});
}
/* 登录以后：下载开奖历史，拿收藏和账号上保存的筛选 */
function signedIn(user) {
  S.user = user.username;
  Object.assign(ME, { profile: null, inv: null, newCode: '', busy: false, all: false, sure: 0 });
  W28.start();
  W28.syncFavorites();
  loadMessages();
  W28.loadFilter().then(r => {
    if (!r) return;
    S.filter = { ...F0(), ...r.filter };
    S.condDir = r.sort;
    live();
  });
  if (!H.date) {
    H.day = BACK.day;
    homeLoad(true);
    H.pg = BACK.hpg;
  }
}
/* ========== 网站更新了 ==========
   开着的页面每 10 分钟、以及切回来时看一次首页引用的文件有没有变，变了就提示刷新 */
const filesOf = html => (html.match(/\/web\/[\w.-]+\?v=\w+/g) || []).sort().join();
const FILES = filesOf(document.documentElement.outerHTML);
let checked = Date.now();
async function checkVersion() {
  if (document.hidden || !FILES || document.getElementById('newver') || Date.now() - checked < 60000) return;
  checked = Date.now();
  try {
    const r = await fetch('/', { cache: 'no-store' }),
      now = r.ok ? filesOf(await r.text()) : '';
    if (!now || now == FILES) return;
    document.body.insertAdjacentHTML('beforeend', '<button id="newver" data-act="reload">有新版本，点这里刷新</button>');
  } catch (e) {}
}
ACT.reload = () => location.reload();
setInterval(checkVersion, 600000);
document.addEventListener('visibilitychange', () => {
  if (document.hidden) return;
  checkVersion();
  if (S.user) W28.messages().catch(() => {}); // 离开时在手机上读过的，红点一起消掉
});
/* ========== 启动 ========== */
(async () => {
  try {
    const u = await W28.session();
    if (u) signedIn(u);
  } catch (e) {
    AU.fail = '连不上服务器，请检查网络后刷新';
  }
  setPage();
  pageEnter();
  render();
})();

/* 首页：开奖卡、开奖动画、开奖历史 */
'use strict';
/* ========== 开奖卡（照 App 的节奏） ==========
   倒计时到 0 → 「开奖中」：跳动蓝点、空球、进度条来回流动；
   倒计时到 0 起四个球里的数字一直滚，出结果 → 从左到右逐个停住，和值最后停（全程约 2 秒，见 DA）；
   然后上一期从上方落进开奖历史，蓝底 1.5 秒内褪掉。维护和延迟时卡片大小不变，里面换成状态说明。 */
const DIC = {
  wrench: SV(
    '<path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z"/>',
    20,
    2,
  ),
  clock: SV('<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>', 48, 2),
};
function drawCard() {
  const d = curDigits(),
    sum = d[0] + d[1] + d[2],
    ph = S.phase || 'count',
    drawing = ph != 'count',
    wait = ph == 'wait';
  const op = c => `<span class="op" style="font-size:26px;width:24px">${c}</span>`;
  const vals = [...d, sum];
  const balls = vals.map(
    (x, i) => `<span class="ball${i == 3 ? ' hot' : ''}" style="--s:72px"><span class="bd">${wait ? '' : x}</span></span>`,
  );
  const face =
    S.maint > 0
      ? `<div class="dface"><div style="display:flex;align-items:center;gap:7px;color:#e8850c">${DIC.wrench}<b style="font:700 17px NotoSC;color:var(--ink)">系统维护中</b></div><div class="num" id="mt" style="font:700 64px Inter;color:var(--blue);margin:10px 0 2px;letter-spacing:-.02em">${mmss(S.maint)}</div><div class="cap">${S.until || '--:--'} 恢复开奖</div></div>`
      : S.late
        ? `<div class="dface"><span style="color:#e8850c;display:flex">${DIC.clock}</span><b style="font:700 22px NotoSC;margin-top:12px">开奖结果延迟</b><div class="cap" style="margin-top:8px">第 ${S.issue + 1} 期　出结果后自动更新</div></div>`
        : S.offline
          ? `<div class="dface"><span style="color:#e5362c;display:flex">${SIC.err.replace(/width="28" height="28"/, 'width="44" height="44"')}</span><b style="font:700 22px NotoSC;margin-top:12px">网络连接失败</b><div class="cap" style="margin-top:8px">正在自动重连，连上后自动更新</div></div>`
          : '';
  const hide = face ? 'visibility:hidden' : '';
  return `<section class="glass" id="dcard" ${drawing ? 'data-fresh="1" ' : ''}style="padding:20px 36px 22px;border-radius:32px;overflow:hidden">${face}
  <div style="display:flex;align-items:baseline;${hide}"><span style="font:600 16px NotoSC">第 <span class="num">${wait ? S.issue + 1 : S.issue}</span> 期</span><span style="flex:1"></span>${drawing ? `<span style="display:flex;align-items:center;gap:8px;align-self:center"><i class="pdot"></i><b style="font:700 17px NotoSC;color:var(--blue)">开奖中</b></span>` : `<span style="font:600 16px NotoSC">下期 <span class="num" id="cd">${mmss(S.secs)}</span></span>`}</div>
  <div class="balls" style="display:flex;align-items:center;justify-content:space-between;margin:14px 120px 18px;${hide}">${balls.slice(0, 3).join(op('+'))}${op('=')}${balls[3]}</div>
  <div class="bar${drawing ? ' flow' : ''}" style="${hide}"><b id="cdbar" style="width:${(Math.max(0, 210 - S.secs) / 210) * 100}%"></b></div></section>`;
}
/* 开奖动画「数字滚轮」：画面只由时间算出来（w = 开始等结果后的秒数，r = 结果到了以后的秒数，没到是 -1）。
   首页中途重画，会从同一时刻接着滚，不会从头再播；等多久都一直滚，结果到了才逐个停。 */
const DA = { on: false, w0: 0, r0: 0, prev: null, raf: 0, END: 2.1, STOP: [0.55, 0.88, 1.21, 1.72] };
const noMotion = () => matchMedia('(prefers-reduced-motion: reduce)').matches;
const full = d => [...d, d[0] + d[1] + d[2]];
function drawStart(prev) {
  DA.on = true;
  DA.w0 = performance.now();
  DA.r0 = 0;
  DA.prev = full(prev);
}
function drawResult(prev) {
  if (!DA.on) drawStart(prev);
  DA.r0 = performance.now();
}
function drawStop() {
  DA.on = false;
  cancelAnimationFrame(DA.raf);
  DA.raf = 0;
}
/* 第 i 个球滚到第几格：0.5 秒内加速到匀速；停的时候用三次曲线从当时的位置和速度滑到结果 */
function reelAt(i, val, w, r) {
  const N = i == 3 ? 28 : 10,
    V = i == 3 ? 17 : 15,
    wrap = x => ((x % N) + N) % N,
    t0 = t => Math.max(0, t - i * 0.07);
  const pos = t => DA.prev[i] + (t < 0.5 ? V * t * t : V * (t - 0.25)),
    vel = t => V * Math.min(1, t / 0.5);
  if (r < 0) return { N, p: pos(t0(w)), v: vel(t0(w)), z: -1 };
  const T = DA.STOP[i],
    t = t0(w - r),
    p = pos(t),
    v = vel(t),
    far = Math.ceil(p + Math.max(v, 8) * T * 0.42),
    end = far + wrap(val - far),
    q = Math.min(1, r / T);
  return q == 1
    ? { N, p: end, v: 0, z: r - T }
    : {
        N,
        p: p * (2 * q ** 3 - 3 * q * q + 1) + v * T * (q ** 3 - 2 * q * q + q) + end * (3 * q * q - 2 * q ** 3),
        v: v * (1 - q),
        z: -1,
      };
}
function drawFrame(balls, vals, w, r) {
  balls.forEach((b, i) => {
    const { N, p, v, z } = reelAt(i, vals[i], w, r),
      n = Math.floor(p),
      f = p - n,
      win = b.lastElementChild,
      h = b.offsetHeight * 0.82;
    [n, n + 1].forEach((x, k) => {
      const c = win.children[k],
        t = String(x % N);
      if (c.textContent != t) c.textContent = t;
      c.style.transform = `translateY(${(f - k) * h}px) scaleY(${1 + v * 0.012})`;
    });
    win.style.opacity = 1 - v * 0.022;
    b.style.transform = `scale(${z < 0 ? 1 : 1 + Math.exp(-8 * z) * Math.sin(17 * z) * 0.17})`;
  });
}
/* 每次重画后调用：把动画接到新画出来的球上 */
function drawSetup() {
  cancelAnimationFrame(DA.raf);
  DA.raf = 0;
  const ph = S.phase;
  if (ph != 'wait' && ph != 'roll') {
    DA.on = false;
    return;
  }
  const row = document.querySelector('#dcard .balls');
  if (!row || noMotion()) return;
  if (ph == 'wait' && !DA.on) drawStart(curDigits());
  if (!DA.on) return;
  const balls = [...row.querySelectorAll('.ball')],
    vals = full(curDigits());
  balls.forEach(b => {
    b.firstElementChild.style.opacity = 0;
    const h = document.createElement('span');
    h.className = 'bw';
    h.setAttribute('aria-hidden', 'true');
    h.innerHTML = '<i></i><i></i>';
    b.append(h);
  });
  document.getElementById('cdbar').style.animationDelay = (DA.w0 - performance.now()) / 1000 + 's';
  const run = () => {
    const now = performance.now();
    drawFrame(balls, vals, (now - DA.w0) / 1000, DA.r0 ? (now - DA.r0) / 1000 : -1);
    DA.raf = row.isConnected ? requestAnimationFrame(run) : 0;
  };
  run();
}
const rh = () => {
  if (S.page == 'home') render(true);
};
/* ========== 首页 ========== */
/* 首页开奖历史：/api/public/draws 取今天（北京时间）的开奖，一页 30 期，翻页。
   最新一期在上面的开奖卡里，列表从上一期开始。 */
const HPG = 30;
const H = { day: 0, date: '', items: [], total: null, page: 0, done: false, busy: false, err: false, pg: 1 };
function curDigits() {
  const d = W28.recent.find(x => x.issue == S.issue) || W28.recent[0];
  return d ? d.digits : [0, 0, 0];
}
const HDAYS = ['今天', '昨天', '前天'];
function homeList() {
  if (H.day) return H.items;
  const cut = S.phase == 'roll' ? S.issue - 1 : S.issue;
  return H.items.filter(r => r.issue < cut);
}
function homeCount() {
  if (H.total == null) return 0;
  if (H.day) return H.total;
  const top = H.items[0];
  return Math.max(0, H.total - (top && top.issue >= (S.phase == 'roll' ? S.issue - 1 : S.issue) ? 1 : 0));
}
function homeMerge(items) {
  const m = new Map(H.items.map(x => [x.issue, x]));
  items.forEach(x => m.set(x.issue, x));
  H.items = [...m.values()].sort((a, b) => b.issue - a.issue);
}
/* 取到能显示第 H.pg 页为止（服务器一次最多 100 条） */
async function homeLoad(reset) {
  if (reset) {
    Object.assign(H, { items: [], total: null, page: 0, done: false, err: false, pg: 1, date: W28.beijingDay(H.day) });
  }
  if (H.busy === H.date) return;
  const date = (H.busy = H.date),
    day = H.day;
  H.err = false;
  try {
    while (!H.done && homeList().length < H.pg * HPG) {
      const r = await W28.draws(day, H.page + 1, 100);
      if (date != H.date) return;
      H.page++;
      H.total = r.total;
      homeMerge(r.items);
      H.done = H.items.length >= r.total || !r.items.length;
    }
  } catch (e) {
    if (date == H.date) H.err = true;
  } finally {
    if (H.busy === date) H.busy = false;
  }
  rh();
}
async function homeTop() {
  if (H.date && H.date != W28.beijingDay(H.day)) return homeLoad(true);
  if (H.day) return;
  const date = H.date;
  try {
    const r = await W28.draws(0, 1, 100);
    if (date != H.date) return;
    H.total = r.total;
    homeMerge(r.items);
  } catch (e) {}
  rh();
}
const combo = s => `<span class="tg ${s >= 14 ? 'da' : 'xi'}">${s >= 14 ? '大' : '小'}${s % 2 ? '单' : '双'}</span>`;
function homeBody() {
  const cols = '1fr 1fr 1.6fr 1fr 1fr';
  let n = Math.max(1, Math.ceil(homeCount() / HPG));
  if (H.total != null && H.pg > n) H.pg = n;
  /* 换日期、翻页要等的时候：先留着原来的列表（变淡），新的到了再换，页面高度不变 */
  let rows = homeList().slice((H.pg - 1) * HPG, H.pg * HPG);
  const wait = H.busy && H.view && (H.total == null || rows.length < Math.min(HPG, homeCount() - (H.pg - 1) * HPG));
  if (wait) {
    rows = H.view.rows;
    if (H.total == null) n = H.view.n;
  } else H.view = rows.length ? { rows, n } : null;
  const msg = t => `<div class="cap" style="text-align:center;padding:40px 0 30px">${t}</div>`;
  const body = rows.length
    ? rows
        .map((r, k) => {
          const x = r.digits,
            sm = r.sum,
            land = !wait && !H.day && H.pg == 1 && k == 0 && S.landed == S.issue;
          return `<div class="${land ? 'land' : ''}" style="display:grid;grid-template-columns:${cols};align-items:center;justify-items:center;text-align:center;height:66px;margin:0 34px;${k ? 'border-top:1px solid var(--line)' : ''}">
  <span class="num" style="font-size:15px">${r.issue}</span><span class="num" style="font-size:14px;color:var(--muted);font-weight:500">${r.time.slice(0, 5)}</span>
  <span style="display:flex;gap:8px;align-items:center">${x.map(v => `<span class="key s" style="width:44px;height:42px;font:700 19px Inter;color:var(--ink2);cursor:default">${v}</span>`).join('<span class="op" style="font-size:16px;width:12px">+</span>')}</span>
  <span><span class="key s" style="width:56px;height:42px;font:800 19px Inter;color:var(--ink);cursor:default">${pad(sm)}</span></span><span>${combo(sm)}</span></div>`;
        })
        .join('')
    : H.err
      ? msg('没取到开奖记录，<button class="lnk" data-act="homeRetry">点这里重试</button>')
      : H.busy || H.total == null
        ? msg('加载中…')
        : !homeCount()
          ? msg(H.day ? HDAYS[H.day] + '没有开奖记录' : '今天还没有更早的开奖，<button class="lnk" data-hday="1">看昨天</button>')
          : msg('加载中…');
  return `<section class="glass" id="hist" style="padding:0 0 10px;margin-top:28px"><div class="hhead"><span class="h2" style="font-size:20px">开奖历史</span><span style="flex:1"></span><div class="pills" style="background:var(--kbd)">${HDAYS.map((x, i) => `<button data-hday="${i}" class="${H.day == i ? 'on' : ''}">${x}</button>`).join('')}</div></div>
 <div style="display:grid;grid-template-columns:${cols};margin:8px 34px 4px;justify-items:center;text-align:center" class="th"><span>期号</span><span>时间</span><span>号码</span><span>和值</span><span>组合</span></div>
 ${wait ? `<div style="opacity:.45">${body}</div>` : body}</section>${n > 1 ? pager(n, H.pg, 'h') : ''}`;
}
function pageHome() {
  return `<div class="wrap">${ST('home') ?? `${drawCard()}${homeBody()}`}</div>`;
}
CLICK.hday = v => {
  if (H.day != +v) {
    H.day = +v;
    homeLoad(true);
  }
  render(true);
};
function homePage(p) {
  H.pg = p;
  homeLoad();
  render(true);
  const h = document.getElementById('hist');
  if (h.getBoundingClientRect().top < 0) h.scrollIntoView({ block: 'start' });
}
ACT.homeRetry = () => {
  homeLoad();
  render(true);
};

/* 分析页的走势图 */
'use strict';
/* ========== 走势图：App 同款 ==========
   快划左右滚动（带惯性）；按住或慢慢拖，白卡跟着手指（时间、次数、间隔、倍数），拖到边上自动往那边翻；
   轻点选中/取消；松手 1.5 秒后白卡淡出。电脑上鼠标悬停也能看。 */
let G = null;
const cntLabel = n => (n ? `最近 ${n} 次` : '全部');
/* keep：看的号码和显示次数；没变就不重画，保留滑到的位置 */
function chartHTML(h, keep) {
  return `<div class="gc" id="gc" data-keep="${keep}"><div class="gc-view" id="gcv" style="height:${h}px"><div class="gc-track" id="gct"></div><i class="gc-avg" id="gca"></i><span class="cap gc-avgl" id="gcal"></span><div class="gc-guide" id="gcg"></div><i class="gc-dot" id="gcd"></i><div class="gc-card" id="gcc"></div></div><div class="cap gc-foot"><span id="gcl"></span><span style="flex:1"></span><span id="gcm"></span><span style="flex:1"></span><span id="gcr"></span></div></div>`;
}
function initChart() {
  const v = document.getElementById('gcv');
  if (!v) return;
  const D = ANA,
    old = G && G.el == v ? G : null; // 同一张图：新开奖、收藏、改窗口大小后，还停在原来看的地方
  const n = S.ana.count == 0 ? D.occ.length : Math.min(S.ana.count, D.occ.length);
  const data = D.occ.slice(-n),
    W = v.clientWidth,
    H = v.clientHeight,
    minStep = 6,
    step = Math.max(minStep, W / n),
    bw = Math.max(1.5, Math.min(16, step * 0.7)),
    avg = D.odds;
  const peak = maxGap(data),
    k = Math.min(6, Math.max(2, Math.ceil(peak / avg))),
    top = 50,
    yh = v => Math.min(v / (k * avg), 1) * (H - top);
  const max = Math.max(0, n * step - W);
  const base = D.occ.length - n;
  if (old && old.W == W && old.last == W28.n && old.n == n) return;
  clearTimeout(old?.hide);
  if (old) gcStop();
  G = { base, last: W28.n, n, data, W, H, step, bw, avg, k, top, yh, max, off: max, sel: null, el: v };
  if (old && old.off < old.max - 1) G.off = (old.base + old.off / old.step - base) * step;
  if (old && old.sel != null && old.sel + old.base >= base) G.sel = old.sel + old.base - base;
  const tr = document.getElementById('gct');
  tr.style.width = n * step + 'px';
  G.bar = (o, i) => {
    const t = tierP(o.p),
      cur = o.seq == null,
      h = Math.max(3, yh(o.gap));
    return `<i data-i="${i}" style="left:${i * step + (step - bw) / 2}px;width:${bw}px;height:${h}px;background:${cur ? 'repeating-linear-gradient(135deg,#0a5fe0 0 4px,#3d86f2 4px 8px)' : t ? `var(--t${t})` : 'var(--bar0)'}"${o.gap > k * avg ? ' class="cut"' : ''}></i>`;
  };
  G.ra = null;
  W28.loadTimes(
    data
      .slice(-200)
      .map(o => o.issue)
      .concat(D.occ.slice(-S.ana.recs).map(o => o.issue)),
  );
  const ay = H - yh(avg);
  document.getElementById('gca').style.top = ay + 'px';
  const al = document.getElementById('gcal');
  al.textContent = '1 倍';
  al.style.top = ay - 9 + 'px';
  document.getElementById('gcm').textContent = `1 倍 = 赔率 ${avg} 期`;
  gcPlace();
  if (!old) bindChart(v);
  if (G.sel != null && !v.matches(':hover')) gcFade();
}
const gcName = o => (o.seq == null ? '当前' : '第 ' + o.seq + ' 次');
const gcIdx = x => Math.max(0, Math.min(G.n - 1, Math.floor((x + G.off) / G.step)));
function gcBars() {
  const a = Math.max(0, Math.floor((G.off - G.W) / G.step)),
    b = Math.min(G.n, Math.ceil((G.off + 2 * G.W) / G.step));
  if (G.ra != null && a >= G.ra && b <= G.rb) return;
  const A = Math.max(0, a - 300),
    B = Math.min(G.n, b + 300);
  G.ra = A;
  G.rb = B;
  let h = '';
  for (let i = A; i < B; i++) h += G.bar(G.data[i], i);
  document.getElementById('gct').innerHTML = h;
}
function gcPlace() {
  if (!G) return;
  G.off = Math.max(0, Math.min(G.max, G.off));
  gcBars();
  document.getElementById('gct').style.transform = `translateX(${-G.off}px)`;
  const a = Math.min(G.n - 1, Math.ceil(G.off / G.step - 0.3)),
    b = Math.max(0, Math.floor((G.off + G.W) / G.step - 0.7));
  document.getElementById('gcl').textContent = gcName(G.data[a]);
  const r = document.getElementById('gcr'),
    last = b >= G.n - 1;
  r.innerHTML = last ? '<b>当前</b>' : gcName(G.data[b]);
  gcCard();
}

function tipHTML(o, tint, r) {
  const tm = o.seq == null ? '当前 还没开出' : fmt(o),
    sq = o.seq ?? '当前';
  return `<div class="t1b" style="color:${tint}">${r}<small>倍</small></div><div class="t1s">第 ${sq} 次　间隔 ${o.gap} 期</div><div class="t1s" style="opacity:.7">${tm}</div>`;
}
function gcCard() {
  const c = document.getElementById('gcc'),
    g = document.getElementById('gcg'),
    dt = document.getElementById('gcd'),
    wrap = document.getElementById('gc');
  if (!c) return;
  const i = G.sel;
  wrap.classList.toggle('sel', i != null);
  document.querySelectorAll('#gct i.on').forEach(x => x.classList.remove('on'));
  if (i == null) {
    c.style.display = g.style.display = dt.style.display = 'none';
    return;
  }
  document.querySelector(`#gct i[data-i="${i}"]`)?.classList.add('on');
  const o = G.data[i],
    x = i * G.step + G.step / 2 - G.off;
  if (x < -G.step || x > G.W + G.step) {
    c.style.display = g.style.display = dt.style.display = 'none';
    return;
  }
  const ratio = o.gap / G.avg,
    tint = ratio >= 3 ? 'var(--c3)' : ratio >= 2 ? 'var(--c2)' : ratio >= 1 ? 'var(--c1)' : 'var(--muted)',
    r = String(Math.round(ratio * 100) / 100);
  const w = Math.min(G.W - 4, 214);
  c.style.width = w + 'px';
  c.style.left = Math.max(2, Math.min(G.W - w - 2, x - w / 2)) + 'px';
  if (o.seq != null && !W28.timeOf(o.issue)) {
    const want = i,
      g = G;
    needTimes(
      'chart',
      G.data.slice(Math.max(0, i - 250), i + 250).map(x => x.issue),
      () => G === g && G.sel === want && !W28.timeOf(o.issue),
      () => {
        if (G === g && G.sel === want) gcCard();
      },
    );
  }
  c.className = 'gc-card';
  c.innerHTML = tipHTML(o, tint, r);
  g.style.left = x + 'px';
  dt.style.left = x + 'px';
  dt.style.top = Math.max(G.top, G.H - G.yh(o.gap)) + 'px';
  dt.style.borderColor = tint;
  c.style.display = g.style.display = dt.style.display = 'block';
}
function gcFade() {
  clearTimeout(G.hide);
  const c = document.getElementById('gcc');
  c.classList.remove('fade');
  if (G.sel == null) return;
  G.hide = setTimeout(() => {
    c.classList.add('fade');
    G.hide = setTimeout(() => {
      G.sel = null;
      c.classList.remove('fade');
      gcCard();
    }, 300);
  }, 1500);
}
function gcStop() {
  cancelAnimationFrame(G.raf);
  G.raf = null;
}
function bindChart(v) {
  let T = null;
  const px = e => e.clientX - v.getBoundingClientRect().left;
  const loop = () => {
    const now = performance.now(),
      dt = Math.min(40, now - G.last);
    G.last = now;
    if (T && T.kind == 'scrub') {
      const way = T.x < 28 ? -1 : T.x > G.W - 28 ? 1 : 0;
      if (way) {
        G.off += ((way * Math.max(4, G.step * 1.2)) / 16) * dt;
        G.sel = gcIdx(T.x);
        gcPlace();
      }
      G.raf = requestAnimationFrame(loop);
      return;
    }
    if (G.vel) {
      G.off -= G.vel * dt;
      G.vel *= Math.pow(0.994, dt);
      if (Math.abs(G.vel) < 0.02 || G.off <= 0 || G.off >= G.max) G.vel = 0;
      gcPlace();
      if (G.vel) {
        G.raf = requestAnimationFrame(loop);
        return;
      }
    }
    G.raf = null;
  };
  const run = () => {
    if (!G.raf) {
      G.last = performance.now();
      G.raf = requestAnimationFrame(loop);
    }
  };
  v.addEventListener(
    'wheel',
    e => {
      const x = e.shiftKey && !e.deltaX ? e.deltaY : e.deltaX;
      if (Math.abs(x) <= Math.abs(e.shiftKey ? 0 : e.deltaY)) return;
      e.preventDefault();
      gcStop();
      G.vel = 0;
      G.off += x;
      G.sel = null;
      gcPlace();
    },
    { passive: false },
  );
  v.addEventListener('pointerdown', e => {
    if (e.button) return;
    gcStop();
    G.vel = 0;
    clearTimeout(G.hide);
    document.getElementById('gcc').classList.remove('fade');
    T = { x0: px(e), x: px(e), t0: performance.now(), off0: G.off, kind: null, hist: [[performance.now(), px(e)]] };
    v.setPointerCapture(e.pointerId);
    T.hold = setTimeout(() => {
      if (T && !T.kind) {
        T.kind = 'scrub';
        G.sel = gcIdx(T.x);
        gcCard();
        run();
      }
    }, 280);
  });
  v.addEventListener('pointermove', e => {
    const x = px(e);
    if (!T) {
      if (e.pointerType == 'mouse') {
        clearTimeout(G.hide);
        document.getElementById('gcc').classList.remove('fade');
        G.sel = gcIdx(x);
        gcCard();
      }
      return;
    }
    T.x = x;
    T.hist.push([performance.now(), x]);
    if (T.hist.length > 6) T.hist.shift();
    const dx = x - T.x0;
    if (!T.kind) {
      if (Math.abs(dx) < 6) return;
      clearTimeout(T.hold);
      const ms = performance.now() - T.t0;
      T.kind = ms < 160 && Math.abs(dx) / Math.max(1, ms) > 0.25 ? 'pan' : 'scrub';
      if (T.kind == 'scrub') run();
      v.classList.toggle('drag', T.kind == 'pan');
    }
    if (T.kind == 'pan') {
      G.off = T.off0 - dx;
      gcPlace();
    } else {
      G.sel = gcIdx(x);
      gcCard();
    }
  });
  const up = e => {
    if (!T) return;
    clearTimeout(T.hold);
    v.classList.remove('drag');
    const t = T;
    T = null;
    if (!t.kind) {
      const i = gcIdx(t.x);
      G.sel = G.sel === i && e.pointerType != 'mouse' ? null : i;
      gcCard();
    } else if (t.kind == 'pan') {
      const h = t.hist,
        a = h[0],
        b = h[h.length - 1],
        dt = b[0] - a[0];
      G.vel = dt > 0 ? (b[1] - a[1]) / dt : 0;
      run();
    }
    if (e.pointerType != 'mouse' || !v.matches(':hover')) gcFade();
  };
  v.addEventListener('pointerup', up);
  v.addEventListener('pointercancel', up);
  v.addEventListener('pointerleave', e => {
    if (!T && e.pointerType == 'mouse') gcFade();
  });
}

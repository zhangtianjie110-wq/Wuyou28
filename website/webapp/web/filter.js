/* 筛选弹窗 */
'use strict';
/* 筛选弹窗：标签 + 滚轮（App 同款）；「最近出现」只有一个滚轮，决定「出现占比」看最近几次，选了就生效 */
const stepsOf = (a, b, s) => {
  const o = [];
  for (let v = a; v <= b + 1e-9; v += s) o.push(Math.round(v * 100) / 100);
  return o;
};
const MULT = stepsOf(0, 10, 0.5),
  TIMES = [null, 50, 100, 200, 300, 500, 1000, 2000, 5000],
  ODDS = [...stepsOf(100, 900, 100), ...stepsOf(1000, 20000, 500)];
const trim = v => String(Math.round(v * 100) / 100);
const WK = {
  m: { txt: v => (v == null ? '不限' : trim(v)), hint: '0～1000 的倍数，最多两位小数' },
  o: { txt: v => (v == null ? '不限' : trim(v)), hint: '100～20000 的整数' },
  k: { txt: v => trim(v) + ' 倍', hint: '大于 0、不超过 10 的倍数' },
  n: { txt: v => (v == null ? '全部' : v + ' 次'), hint: '1～10000 的整数' },
  p: { txt: v => (v == null ? '不限' : trim(v) + '%'), hint: '30～100' },
};
let FD = null;
/* 只选了「最近出现」时自动带上的最低占比：间隔不超过 k 倍赔率的平均比例，大约留下一半条件（2.5 倍是 92%） */
const usualShare = k => Math.min(99, Math.max(30, Math.round(100 * (1 - Math.exp(-k)))));
function fSpec(side) {
  const lo = side == 0,
    f = FD,
    tab = FD._tab;
  if (tab == 0)
    return {
      title: lo ? '最小倍数' : '最大倍数',
      k: 'm',
      vals: lo ? MULT : [null, ...MULT],
      get: () => (lo ? f.curLo : f.curHi),
      set: v => {
        if (lo) f.curLo = v ?? 0;
        else f.curHi = v;
      },
    };
  if (tab == 1)
    return {
      title: lo ? '最小倍数' : '最大倍数',
      k: 'm',
      vals: lo ? MULT : [null, ...MULT],
      get: () => (lo ? f.lastLo : f.lastHi),
      set: v => {
        if (lo) f.lastLo = v ?? 0;
        else f.lastHi = v;
      },
    };
  if (tab == 2)
    return {
      title: lo ? '最小赔率' : '最大赔率',
      k: 'o',
      vals: lo ? ODDS : [null, ...ODDS],
      get: () => (lo ? f.oddLo : f.oddHi),
      set: v => {
        if (lo) f.oddLo = v ?? 100;
        else f.oddHi = v;
      },
    };
  if (tab == 4)
    return {
      title: '最近出现次数',
      k: 'n',
      vals: TIMES,
      get: () => f.shareN,
      set: v => {
        f.shareN = v;
        if (v != null && f.shareP == null) {
          f.shareP = usualShare(f.shareK);
          f._auto = true;
        } else if (v == null && f._auto) {
          f.shareP = null;
          f._auto = false;
        }
      },
    };
  return lo
    ? {
        title: '统计倍数',
        k: 'k',
        vals: stepsOf(0.1, 10, 0.1),
        get: () => f.shareK,
        set: v => {
          f.shareK = v ?? 2.5;
        },
      }
    : {
        title: '最低占比',
        k: 'p',
        vals: [null, ...stepsOf(30, 100, 1)],
        get: () => f.shareP,
        set: v => {
          // 不限 = 不筛占比，「最近出现」也跟着取消；再选回来时恢复原来的次数
          if (v == null) [f._times, f.shareN] = [f.shareN ?? f._times, null];
          else if (f.shareP == null && f._times != null) f.shareN = f._times;
          f.shareP = v;
          f._auto = false;
        },
      };
}
function keepOrder(side) {
  const f = FD;
  for (const [a, b] of [
    ['curLo', 'curHi'],
    ['lastLo', 'lastHi'],
    ['oddLo', 'oddHi'],
  ]) {
    if (f[b] != null && f[a] > f[b]) {
      if (side == 0) f[b] = f[a];
      else f[a] = f[b];
    }
  }
}
const TABN = ['当前倍数', '上次倍数', '实际赔率', '出现占比', '最近出现'];
const tabHTML = i => TABN[i] + (fSet(FD, i) ? '<i></i>' : '');
/* 滚轮下面的说明：现在选的是什么意思，有没有起作用，次数不够的有多少 */
function noteHTML(L) {
  if (FD._tab == 2) return '尾数的赔率都是 100，这一项不会筛掉尾数<br>选了只对二串、三串起作用';
  const { shareK: k, shareP: p, shareN: n } = FD;
  const recent = FD._tab == 4;
  if (p == null) return recent ? '选了次数就马上筛选' : '最低占比是「不限」，这一项不筛选';
  const few = n == null ? 0 : L.filter(c => c.times < n).length,
    more = [few ? `${few} 个还没出现够 ${n} 次，按实际次数算` : '', recent ? '倍数和占比在「出现占比」里改' : ''].filter(Boolean).join('；');
  return `${n == null ? '按全部历史算' : `按最近 ${n} 次出现算`}：至少 ${trim(p)}% 的间隔不超过赔率的 ${trim(k)} 倍${more ? '<br>' + more : ''}`;
}
function drawCount() {
  const L = condList(FD),
    note = document.getElementById('fnote');
  document.getElementById('fcount').textContent = `查看 ${L.length} 个条件`;
  if (note) note.innerHTML = noteHTML(L);
}
function wheelHTML(side) {
  const s = fSpec(side);
  let vals = s.vals.slice();
  const cur = s.get();
  if (!vals.some(v => v === cur)) {
    vals.push(cur);
    vals.sort((a, b) => (a ?? -1) - (b ?? -1));
  }
  return `<div class="fw"><div class="cap" style="font-size:12px;margin-bottom:8px;text-align:center">${s.title}</div><div class="fw-box"><div class="fw-sel"></div><div class="fw-list" data-side="${side}">${vals.map(v => `<div class="fw-i${v === cur ? ' on' : ''}" data-fw="${v == null ? '' : v}">${WK[s.k].txt(v)}</div>`).join('')}</div></div></div>`;
}
ACT.filter = () => {
  FD = JSON.parse(JSON.stringify(S.filter));
  FD._tab = S.filterTab || 0;
  // 有次数、没有最低占比（以前存的，或者在 App 上改过）不起作用，当成没选
  if (FD.shareP == null) FD.shareN = null;
  FD._auto = FD.shareN != null && FD.shareP === usualShare(FD.shareK);
  drawFilter();
};
function drawFilter() {
  const share = FD._tab >= 3,
    note = share || (FD._tab == 2 && S.condKind == 'tail');
  openSheet(`<div style="display:flex;align-items:center;margin-bottom:18px"><span class="h2">筛选条件</span></div>
 <div style="display:flex;gap:8px;padding:5px;border-radius:999px;background:var(--kbd)">${TABN.map((_, i) => `<button class="ftab ${i == FD._tab ? 'on' : ''}" data-ftab="${i}">${tabHTML(i)}</button>`).join('')}</div>
 <div style="display:flex;gap:12px;margin-top:8px;align-items:center">${wheelHTML(0)}${FD._tab == 4 ? '' : `<span style="font:600 18px Inter;color:var(--faint);margin-top:24px">${share ? '' : '~'}</span>${wheelHTML(1)}`}</div>${note ? '<div class="cap" id="fnote" style="height:40px;margin-top:14px;font-size:12px;line-height:20px;text-align:center"></div>' : ''}
 <div style="display:flex;gap:12px;margin-top:${note ? 10 : 20}px"><button class="fbtn g" data-act="freset">重置</button><button class="fbtn p" data-act="fapply" id="fcount"></button></div>`);
  layer.querySelector('.sheet').style.width = '520px';
  drawCount();
  layer.querySelectorAll('.fw-list').forEach(el => {
    const on = el.querySelector('.on');
    el.scrollTop = fwTop(el, on);
    el.addEventListener(
      'scroll',
      () => {
        clearTimeout(el._tm);
        el._tm = setTimeout(() => settle(el), 120);
        if (!el._goal) mark(el);
      },
      { passive: true },
    );
    el.addEventListener('pointerdown', () => {
      el._goal = null;
    });
    el.addEventListener('wheel', e => fwWheel(el, e), { passive: false });
  });
}
/* 滚轮：鼠标滚一格走一个数；触控板连续滑动按距离走，最快每 80 毫秒一个数，不跟着惯性一路冲到底 */
const fwTop = (el, i) => i.offsetTop - el.clientHeight / 2 + i.offsetHeight / 2;
const fwVal = i => (i.dataset.fw === '' ? null : +i.dataset.fw);
function fwMove(el, i) {
  el._goal = i;
  el.querySelectorAll('.fw-i.on').forEach(x => x !== i && x.classList.remove('on'));
  i.classList.add('on');
  el.scrollTo({ top: fwTop(el, i), behavior: 'smooth' });
}
function fwWheel(el, e) {
  if (e.ctrlKey) return;
  e.preventDefault();
  const d = e.deltaY * (e.deltaMode == 1 ? 20 : e.deltaMode == 2 ? 190 : 1);
  if (!d) return;
  const now = performance.now(),
    dir = d > 0 ? 1 : -1,
    fresh = now - (el._wt || 0) > 150 || dir !== el._wd;
  el._wt = now;
  el._wd = dir;
  el._wa = fresh ? 0 : (el._wa || 0) + Math.abs(d);
  if (!fresh && (el._wa < 40 || now - el._ws < 80)) return;
  el._wa = 0;
  el._ws = now;
  const items = [...el.children],
    cur = el._goal || mark(el),
    next = items[items.indexOf(cur) + dir];
  if (next) fwPick(el, next);
}
function fwPick(el, item) {
  fwMove(el, item);
  fwSet(el, fwVal(item));
}
/* 还在滚动时就点「查看」或换标签：先把停在中间的数字算进去 */
function fwFlush() {
  layer.querySelectorAll('.fw-list').forEach(el => {
    clearTimeout(el._tm);
    settle(el);
  });
}
function mark(el) {
  const mid = el.scrollTop + el.clientHeight / 2;
  let best = null,
    bd = 1e9;
  el.querySelectorAll('.fw-i').forEach(i => {
    const d = Math.abs(i.offsetTop + i.offsetHeight / 2 - mid);
    if (d < bd) {
      bd = d;
      best = i;
    }
  });
  el.querySelectorAll('.fw-i.on').forEach(i => i !== best && i.classList.remove('on'));
  best.classList.add('on');
  return best;
}
function settle(el) {
  if (!el.isConnected) return;
  const item = el._goal || mark(el);
  // 动画还没走到就记着要去哪，不然会把路过的数字当成选中的
  if (Math.abs(el.scrollTop - fwTop(el, item)) < 2) el._goal = null;
  fwSet(el, fwVal(item));
}
function fwSet(el, v) {
  const side = +el.dataset.side,
    s = fSpec(side);
  if (s.get() === v) return;
  s.set(v);
  if (FD._tab < 3) {
    keepOrder(side);
    const other = layer.querySelector(`.fw-list[data-side="${1 - side}"]`),
      ov = fSpec(1 - side).get(),
      want = [...other.children].find(i => fwVal(i) === ov);
    if (!want) return drawFilter();
    if ((other._goal || other.querySelector('.on')) !== want) fwMove(other, want);
  }
  drawCount();
  layer.querySelectorAll('.ftab').forEach(b => {
    b.innerHTML = tabHTML(+b.dataset.ftab);
  });
}
function typeIn(item) {
  const el = item.parentNode,
    side = +el.dataset.side,
    s = fSpec(side);
  const box = el.parentNode;
  const inp = document.createElement('input');
  inp.className = 'fw-input';
  inp.value = s.get() == null ? '' : trim(s.get());
  inp.placeholder = s.k == 'n' ? '全部' : '不限';
  box.appendChild(inp);
  inp.focus();
  inp.select();
  const done = ok => {
    if (inp._done || !inp.isConnected) return;
    inp._done = 1;
    const raw = inp.value.replace(/[%倍次期,， ]/g, '');
    inp.remove();
    if (!ok) return;
    let v = null;
    if (raw !== '' && raw !== '不限' && raw !== '全部') {
      if (!/^\d+(\.\d{1,2})?$/.test(raw)) return toast('请输入' + WK[s.k].hint);
      v = +raw;
      if (s.k == 'o' && (v < 100 || v > 20000 || v % 1)) return toast('请输入' + WK.o.hint);
      if (s.k == 'p' && (v < 30 || v > 100)) return toast('请输入' + WK.p.hint);
      if (s.k == 'n' && (v < 1 || v > 10000 || v % 1)) return toast('请输入' + WK.n.hint);
      if (s.k == 'm' && v > 1000) return toast('请输入' + WK.m.hint);
      if (s.k == 'k' && (v <= 0 || v > 10)) return toast('请输入' + WK.k.hint);
    } else if (s.k == 'k') return;
    s.set(v);
    keepOrder(side);
    drawFilter();
  };
  inp.addEventListener('keydown', e => {
    if (e.key == 'Enter') done(true);
    if (e.key == 'Escape') {
      e.stopPropagation();
      done(false);
    }
  });
  inp.addEventListener('blur', () => done(true));
}
CLICK.fw = (v, item) => (item.classList.contains('on') ? typeIn(item) : fwPick(item.parentNode, item));
CLICK.ftab = v => {
  fwFlush();
  FD._tab = S.filterTab = +v;
  drawFilter();
};
ACT.freset = () => {
  FD = { ...F0(), _tab: FD._tab };
  drawFilter();
};
ACT.fapply = () => {
  fwFlush();
  const { _tab, _auto, _times, ...f } = FD;
  S.filter = f;
  S.cpg = 1;
  closeSheet();
  W28.saveFilter(S.filter, S.condDir);
  render(true);
};

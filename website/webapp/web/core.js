/* 无忧28 网页版：数据层
 *
 * - 开奖历史：/api/public/draw-history（和 App 一样，第一次下载全部和值，之后只拉增量；存在 IndexedDB）
 * - 统计：逐行照搬 App 的 HistoryIndex / oddsTenths / passes / occurrences（Sources/Data/HistoryIndex.swift、Model.swift、Conditions.swift）
 * - 账号：/api/session、/api/auth/captcha、/api/login、/api/logout
 * - 收藏：/api/app/favorites（App 的写法 "13"、"00 13"、"01 02 03"、"尾37"，带收藏时的期号）
 * - 筛选：/api/app/condition-filter（R100 新增，和 App 的 CondFilter 字段一样；R109 多一个 shareN「最近出现」，只有网页用）
 * - 出现时间：/api/public/draw-times（R100 新增，一次最多 500 期）
 * 百分比和倍数（R104）：全站统一用「遗漏或间隔 ÷ 赔率」，条件页、筛选、分析页、走势图都一样。
 * 页面里用的写法：号码组合 "5-22"、单个和值 "13"、尾数 "t37"；只在和服务器来回时换成 App 的写法。
 */
'use strict';
const W28 = (() => {
  const pad2 = n => String(n).padStart(2, '0');

  /* ---------- 赔率（App：oddsTenths） ---------- */
  const WAYS = Array.from({length: 28}, (_, s) => {
    let c = 0;
    for (let a = 0; a < 10; a++) for (let b = 0; b < 10; b++) { const d = s - a - b; if (d >= 0 && d < 10) c++ }
    return c;
  });
  /** 赔率只留一位小数，多余的直接舍去：1000 ÷ 组合数，串投相乘后再舍 */
  const oddsTenths = nums => Math.floor(nums.reduce(t => t * 1000, 10) / nums.reduce((t, n) => t * WAYS[n], 1));
  const odds = nums => oddsTenths(nums) / 10;

  /* ---------- 历史索引（App：HistoryIndex） ---------- */
  const OFF = [0, 0, 28, 812], TAIL = 28 + 784 + 21952, NB = TAIL + 100;   // 最后 100 格是尾数（上一期尾 a、这一期尾 b）
  let sums = new Uint8Array(1 << 22), n = 0;          // sums[i] = 第 i+1 期的和值
  const last = new Int32Array(NB), count = new Int32Array(NB), prev = new Int32Array(NB);
  let rev = 0;                                         // 历史每变一次加 1，统计缓存跟着失效

  function record(b, issue) {
    if (count[b]) prev[b] = issue - last[b];
    last[b] = issue; count[b]++;
  }
  function append(values) {
    if (n + values.length > sums.length) {
      const grown = new Uint8Array(Math.max(sums.length * 2, n + values.length + 65536));
      grown.set(sums.subarray(0, n)); sums = grown;
    }
    for (let k = 0; k < values.length; k++) {
      const v = values[k], issue = n + 1;
      record(v, issue);
      if (n > 0) {
        const p = sums[n - 1], pair = p * 28 + v;
        record(TAIL + p % 10 * 10 + v % 10, issue);
        record(28 + pair, issue);
        if (issue >= 3) record(812 + sums[n - 2] * 784 + pair, issue);
      }
      sums[n++] = v;
    }
    if (values.length) { rev++; cache.clear() }
  }
  function reset() {
    n = 0; rev++; cache.clear();
    for (const a of [last, count, prev]) a.fill(0);
  }
  const bucket = nums => OFF[nums.length] + nums.reduce((t, x) => t * 28 + x, 0);

  /** 出现占比：最近 times 次出现里（null = 全部），间隔 ≤ k × 赔率 的比例；不够 times 次的按实际次数算。
   *  从新到旧一次扫完全部历史，算出所有条件的占比 */
  const bucketTenths = b => b < 28 ? oddsTenths([b]) : b < 812 ? oddsTenths([Math.floor((b - 28) / 28), (b - 28) % 28])
    : b >= TAIL ? 1000 : oddsTenths([Math.floor((b - 812) / 784), Math.floor((b - 812) / 28) % 28, (b - 812) % 28]);
  const shareCache = new Map();
  function shares(k, times) {
    const key = rev + ':' + k + ':' + times, most = times == null ? Infinity : times;
    if (shareCache.has(key)) return shareCache.get(key);
    const limit = new Float64Array(NB), seen = new Int32Array(NB), used = new Int32Array(NB), hit = new Int32Array(NB);
    // 用整数相乘再除：直接用小数乘，2.3 × 100 会变成 229.99999，刚好隔 230 期的那次就漏算了
    const hundredths = Math.round(k * 100);
    for (let b = 0; b < NB; b++) limit[b] = Math.floor(hundredths * bucketTenths(b) / 1000);
    const step = (b, issue) => {
      if (seen[b] && used[b] < most) { used[b]++; if (seen[b] - issue <= limit[b]) hit[b]++ }
      seen[b] = issue;
    };
    for (let i = n - 1; i >= 0; i--) {
      const v = sums[i], issue = i + 1;
      step(v, issue);
      if (i > 0) {
        const p = sums[i - 1], pair = p * 28 + v;
        step(28 + pair, issue);
        step(TAIL + p % 10 * 10 + v % 10, issue);
        if (i > 1) step(812 + sums[i - 2] * 784 + pair, issue);
      }
    }
    const result = new Float64Array(NB);
    for (let b = 0; b < NB; b++) result[b] = used[b] ? 100 * hit[b] / used[b] : 0;
    shareCache.clear(); shareCache.set(key, result);
    return result;
  }

  /** 尾数的写法：0～99 是上一期尾 a、这一期尾 b（条件页的「尾37」）；100～109 是只看一个尾数（遗漏页的「尾7」），只能分析，不能收藏 */
  const tailDigits = t => t >= 100 ? [t - 100] : [Math.floor(t / 10), t % 10];

  /** 一个号码组合（或尾数）每次开出的期号，从旧到新 */
  function hitsOf(nums, tail) {
    const out = [];
    if (tail >= 100) {
      for (let i = 0; i < n; i++) if (sums[i] % 10 === tail - 100) out.push(i + 1);
    } else if (tail != null) {
      const [a, b] = tailDigits(tail);
      for (let i = 1; i < n; i++) if (sums[i - 1] % 10 === a && sums[i] % 10 === b) out.push(i + 1);
    } else if (nums.length === 1) {
      const a = nums[0];
      for (let i = 0; i < n; i++) if (sums[i] === a) out.push(i + 1);
    } else if (nums.length === 2) {
      const [a, b] = nums;
      for (let i = 1; i < n; i++) if (sums[i] === b && sums[i - 1] === a) out.push(i + 1);
    } else {
      const [a, b, c] = nums;
      for (let i = 2; i < n; i++) if (sums[i] === c && sums[i - 1] === b && sums[i - 2] === a) out.push(i + 1);
    }
    return out;
  }

  /** 分析页的数据（App：stats + occurrences）。occ 从旧到新，最后一项是当前遗漏（seq 为 null） */
  const cache = new Map();
  function analysis(nums, tail) {
    const key = tail != null ? 't' + tail : nums.join('-');
    if (cache.has(key)) return cache.get(key);
    const hits = hitsOf(nums, tail), cnt = hits.length;
    const oddsValue = tail != null ? 10 ** tailDigits(tail).length : odds(nums);
    const current = n - (cnt ? hits[cnt - 1] : 0);
    let maximum = 0;
    const occ = [];
    const pct = g => Math.round(g / oddsValue * 100);
    for (let s = 2; s <= cnt; s++) {
      const gap = hits[s - 1] - hits[s - 2], issue = hits[s - 1];
      if (gap > maximum) maximum = gap;
      occ.push({seq: s, issue, gap, p: pct(gap), next: issue < n ? sums[issue] : null});
    }
    occ.push({seq: null, issue: n, gap: current, p: pct(current), next: null});
    const result = {key, odds: oddsValue, cur: current, count: cnt, max: maximum, occ,
                    tail: tail != null};
    if (cache.size > 12) cache.delete(cache.keys().next().value);
    cache.set(key, result);
    return result;
  }

  /* ---------- 条件（App：ConditionCatalog + Condition） ---------- */
  const CATALOG = W28_CONDITION_IDS.split(',').map(s => {
    const nums = [];
    for (let i = 4; i < s.length; i += 2) nums.push(+s.slice(i, i + 2));
    return {id: s.slice(0, 4), nums};
  });
  const IDS = new Map(CATALOG.map(c => [c.nums.join('-'), c.id]));
  let condRev = -1, conds = null, tails = null, condByKey = null;

  function condItem(id, nums) {
    return {id, nums, key: nums.join('-'), ...figures(bucket(nums), oddsTenths(nums))};
  }
  function figures(b, tenths) {
    const cur = n - last[b], times = gap => gap * 10 / tenths;      // 整数相除，刚好 2.3 倍就是 2.3
    return {b, odds: tenths / 10, cur, m: times(cur), last: count[b] > 1 ? times(prev[b]) : null, times: count[b]};
  }
  function buildConditions() {
    if (condRev === rev) return;
    conds = {1: [], 2: [], 3: []};
    for (let s = 0; s < 28; s++) conds[1].push(condItem(pad2(s), [s]));
    for (const c of CATALOG) conds[c.nums.length].push(condItem(c.id, c.nums));
    // 尾数：上一期尾 a、这一期尾 b，赔率 100，倍数 = 当前遗漏 ÷ 100（App：TailGrid）
    tails = Array.from({length: 100}, (_, i) => ({id: pad2(i), tail: i, nums: [], key: 't' + i, ...figures(TAIL + i, 1000)}));
    condByKey = new Map();
    for (const k of [1, 2, 3]) for (const c of conds[k]) condByKey.set(c.key, c);
    for (const t of tails) condByKey.set(t.key, t);
    condRev = rev;
  }

  /** 按 key 取条件；不在条件库里的号码（分析页可以自己选）临时算一个，编号位置显示号码 */
  function conditionOf(key) {
    buildConditions();
    const known = condByKey.get(key);
    if (known || !/^\d+(-\d+){0,2}$/.test(key)) return known;
    const nums = key.split('-').map(Number);
    if (nums.some(x => x > 27)) return undefined;
    const item = condItem(nums.map(pad2).join(' '), nums);
    condByKey.set(key, item);
    return item;
  }

  /** 筛选规则（四项同时生效） */
  function passes(c, f) {
    if (!filterOn(f)) return true;
    const inRange = (v, lo, hi, base) => (lo === base && hi == null) || (v >= lo && v <= (hi == null ? Infinity : hi));
    if (!inRange(c.m, f.curLo, f.curHi, 0)) return false;
    if ((f.lastLo !== 0 || f.lastHi != null) && (c.last == null || !inRange(c.last, f.lastLo, f.lastHi, 0))) return false;
    if ((f.oddLo !== 100 || f.oddHi != null) && !inRange(c.odds, f.oddLo, f.oddHi, 100)) return false;
    if (f.shareP != null && shares(f.shareK, f.shareN)[c.b] < f.shareP) return false;
    return true;
  }
  const filterOn = f => !!f && (f.curLo !== 0 || f.curHi != null || f.lastLo !== 0 || f.lastHi != null || f.oddLo !== 100 || f.oddHi != null || f.shareP != null);

  /* ---------- 遗漏 ---------- */
  function misses() {
    return Array.from({length: 28}, (_, s) => {
      const cur = n - last[s];
      return {n: s, cur, p: Math.round(cur / odds([s]) * 100)};
    });
  }
  /** 尾数 0～9：最近一次和值个位是 t 到现在隔了几期（App 没有这一项；百分比 = 遗漏 ÷ 10） */
  function tailMisses() {
    const seen = new Array(10).fill(-1);
    let left = 10;
    for (let i = n - 1; i >= 0 && left; i--) { const t = sums[i] % 10; if (seen[t] < 0) { seen[t] = n - 1 - i; left-- } }
    return seen.map((cur, t) => { cur = cur < 0 ? n : cur; return {n: t, cur, p: cur * 10} });
  }

  /* ---------- 和服务器来回 ---------- */
  let csrf = '';
  const listeners = {};
  const on = (name, fn) => (listeners[name] ||= []).push(fn);
  const emit = (name, value) => (listeners[name] || []).forEach(fn => { try { fn(value) } catch (e) { console.error(e) } });

  async function api(path, {method = 'GET', body, timeout = 15000} = {}) {
    const headers = {};
    if (body !== undefined) headers['Content-Type'] = 'application/json';
    if (method !== 'GET') headers['X-CSRF-Token'] = csrf;
    // 超时就放弃：请求卡住时，开奖更新不会跟着一直停住
    const stop = new AbortController(), timer = setTimeout(() => stop.abort(), timeout);
    let response, data = null;
    try {
      response = await fetch(path, {method, headers, body: body === undefined ? undefined : JSON.stringify(body),
                                    credentials: 'same-origin', cache: 'no-store', signal: stop.signal});
      try { data = await response.json() } catch (e) { if (response.ok) throw e }     // 出错时的内容不一定是 JSON
    } catch (e) { const error = new Error('网络连接失败'); error.status = 0; throw error }
    finally { clearTimeout(timer) }
    if (!response.ok) {
      const error = new Error(data && typeof data.detail === 'string' ? data.detail : '服务器出错（' + response.status + '）');
      error.status = response.status;
      if (response.status === 401 && user) { user = null; active = false; emit('signedout', error.message) }
      throw error;
    }
    return data;
  }

  /* ---------- 开奖历史（App：LiveFeed） ---------- */
  let recent = [];            // 最近 100 期 {issue, minutes, digits}，新的在前
  let deadline = 0;           // 本期倒计时结束的时间（毫秒）
  let serverOverdue = false;  // 服务器自己也认为本期已过点
  let maintenanceUntil = null;
  let state = 'loading';      // loading / ok / error
  let failures = 0;           // 连续几次没连上服务器
  let active = false;          // 登录以后才下载和更新开奖历史，退出就停
  let polling = null, pollTimer = 0, retryDelay = 2, cachedLast = 0;

  const DB = 'wuyou28-web', STORE = 'history';
  function idb(mode, work) {
    return new Promise(resolve => {
      let open;
      try { open = indexedDB.open(DB, 1) } catch (e) { return resolve(null) }
      open.onupgradeneeded = () => open.result.createObjectStore(STORE);
      open.onerror = () => resolve(null);
      open.onsuccess = () => {
        const db = open.result, tx = db.transaction(STORE, mode), req = work(tx.objectStore(STORE));
        tx.oncomplete = () => { db.close(); resolve(req ? req.result : null) };
        tx.onerror = tx.onabort = () => { db.close(); resolve(null) };
      };
    });
  }
  async function readCache() {
    const saved = await idb('readonly', s => s.get('v1'));
    if (!saved || !(saved.sums instanceof Uint8Array) || saved.sums.length !== saved.last || !Array.isArray(saved.recent)) return false;
    for (const v of saved.sums) if (v > 27) return false;
    reset(); append(saved.sums); recent = saved.recent; cachedLast = saved.last;
    return true;
  }
  function writeCache() {
    if (n - cachedLast < 64 && cachedLast) return;
    const copy = sums.slice(0, n), total = n;
    idb('readwrite', s => s.put({last: total, sums: copy, recent}, 'v1')).then(() => { cachedLast = total });
  }

  const decode = b64 => { const raw = atob(b64), out = new Uint8Array(raw.length); for (let i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i); return out };
  function valid(snap, after) {
    if (snap.after !== after || !(snap.last > 0) || snap.last < after) return false;
    const delta = decode(snap.sums);
    if (snap.last - after !== delta.length || delta.some(v => v > 27)) return false;
    if (!(snap.recent.length === Math.min(100, snap.last) || (after === snap.last && !snap.recent.length))) return false;
    for (let i = 0; i < snap.recent.length; i++) {
      const d = snap.recent[i], index = d.issue - 1;
      if (d.issue !== snap.last - i || !(d.minutes >= 0 && d.minutes < 1440) || d.digits.length !== 3) return false;
      const sum = index < after ? sums[index] : delta[index - after];
      if (d.digits[0] + d.digits[1] + d.digits[2] !== sum) return false;
    }
    snap.delta = delta;
    return true;
  }

  const FULL = 180000;        // 整份历史约 2.6 MB，网速慢时要多等一会
  async function refresh() {
    const before = recent.length ? recent[0].issue : 0, started = Date.now();
    let snap = await api('/api/public/draw-history?after=' + n, {timeout: n ? 15000 : FULL});
    if (!valid(snap, n)) {
      // 和本地缓存对不上：整份重新下载（App 也是这样）
      snap = await api('/api/public/draw-history?after=0', {timeout: FULL});
      if (!valid(snap, 0)) throw new Error('开奖历史校验失败');
      reset();
    }
    const received = Date.now();
    if (snap.delta.length) append(snap.delta);
    if (snap.recent.length) recent = snap.recent;
    const elapsed = received - started, next = received + snap.seconds * 1000 - (elapsed < 120000 ? elapsed / 2 : 0);
    const same = recent.length && recent[0].issue === before && !snap.maintenanceUntil;
    deadline = same && deadline && deadline < next ? deadline : next;     // App：DrawTiming.deadline
    serverOverdue = next - received < 1000;
    maintenanceUntil = snap.maintenanceUntil || null;
    if (snap.delta.length) writeCache();
    const was = state;
    state = 'ok';
    if (was !== 'ok') emit('state', state);
    if (snap.delta.length) emit('history', {issue: n, previous: before});
  }

  function schedule(ms) { clearTimeout(pollTimer); pollTimer = setTimeout(poll, ms) }
  async function poll() {
    if (!active) return null;
    if (polling) return polling;
    polling = (async () => {
      try {
        await refresh();
        retryDelay = 2; failures = 0;
        const left = (deadline - Date.now()) / 1000, t = timing();
        schedule(1000 * (t.late ? 10 : t.maint > 0 ? 120 : left <= 0 ? 3 : Math.min(45, Math.max(1, left + .5))));
      } catch (e) {
        failures++;
        if (!n) { state = 'error'; emit('state', state) }
        schedule(retryDelay * 1000); retryDelay = Math.min(60, retryDelay * 2);
      } finally { polling = null }
    })();
    return polling;
  }
  async function start() {
    active = true;
    if (!n && await readCache()) { state = 'ok'; emit('state', state); emit('history', {issue: n, previous: 0}) }
    return poll();
  }
  function retry() { if (state === 'error') { state = 'loading'; emit('state', state) } retryDelay = 2; return poll() }
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible' && n) { poll(); if (user) syncFavorites() } });

  addEventListener('online', () => { retryDelay = 2; if (n || state === 'error') poll() });

  /** 倒计时状态（App：updateTime + DrawTiming.delayed）：倒计时到 0 后 60 秒还没有结果才算延迟 */
  function timing() {
    const now = Date.now(), remaining = deadline ? Math.max(0, Math.ceil((deadline - now) / 1000)) : 0;
    if (maintenanceUntil) return {secs: 0, maint: remaining, late: false, offline: false, waiting: false, until: maintenanceUntil};
    const expired = remaining === 0 && deadline > 0;
    const offline = navigator.onLine === false || (expired && failures >= 2);     // 断网：不再一直显示「开奖中」
    const late = !offline && expired && serverOverdue && now - deadline >= 60000;
    return {secs: remaining, maint: 0, late, offline, waiting: expired && !late && !offline};
  }

  /* ---------- 开奖时间（R100：/api/public/draw-times） ---------- */
  const times = new Map(), pending = new Map(), blocked = new Map();   // blocked：没取到的，过一会才再试
  /** 期号 → "YYYY-MM-DD HH:MM:SS"（北京时间）；没取到前是 undefined */
  const timeOf = issue => times.get(issue);
  /** 返回 true 表示有新取到的时间 */
  async function loadTimes(issues) {
    const now = Date.now(), before = times.size;
    const want = [...new Set(issues)].filter(i => i > 0 && !times.has(i) && !pending.has(i) && !(blocked.get(i) > now));
    const jobs = [...new Set(issues)].filter(i => pending.has(i)).map(i => pending.get(i));
    for (let i = 0; i < want.length; i += 500) {
      const part = want.slice(i, i + 500);
      const job = api('/api/public/draw-times?issues=' + part.join(',')).then(r => {
        for (const item of r.items) { times.set(item.issue, item.time); blocked.delete(item.issue) }
        for (const x of part) if (!times.has(x)) blocked.set(x, Date.now() + 9000);
      }).catch(() => { for (const x of part) blocked.set(x, Date.now() + 9000) }).finally(() => part.forEach(x => pending.delete(x)));
      part.forEach(x => pending.set(x, job));
      jobs.push(job);
    }
    await Promise.all(jobs);
    return times.size > before;
  }

  /* ---------- 首页开奖历史（/api/public/draws） ---------- */
  const beijingDay = back => new Intl.DateTimeFormat('en-CA', {timeZone: 'Asia/Shanghai'}).format(Date.now() - back * 86400000);
  async function draws(back, page, size = 100) {
    const r = await api(`/api/public/draws?day=${beijingDay(back)}&page=${page}&page_size=${size}`);
    return {total: r.total, items: r.items.map(x => {
      const digits = String(x.number).split('=')[0].split('+').map(Number);
      return {issue: +x.nbr, time: String(x.time).slice(11, 19), digits, sum: +x.result};
    })};
  }

  /* ---------- 账号 ---------- */
  let user = null;
  async function session() {
    try {
      const r = await api('/api/session');
      csrf = r.csrf; user = r.user;
    } catch (e) {
      if (e.status !== 401) throw e;
      user = null;
    }
    return user;
  }
  const captcha = () => api('/api/auth/captcha?purpose=login');
  async function login(username, password, remember, captchaId, code) {
    const r = await api('/api/login', {method: 'POST', body: {username, password, remember, captcha_id: captchaId, captcha_code: code}});
    csrf = r.csrf; user = r.user; msgs = [];
    return user;
  }
  /** 退出登录。服务器没有确认就抛出错误、保持登录（登录标记只有服务器能清掉，不能假装已经退出） */
  async function logout() {
    const was = user;
    user = null;                                       // 先清掉：改密码后旧登录已失效，不再多弹「请先登录」
    try { await api('/api/logout', {method: 'POST'}) } catch (e) {
      if (e.status !== 401) { user = was; throw e }    // 401：已经失效，等于退出了
    }
    active = false; csrf = ''; fav = []; msgs = []; emit('fav', fav);
  }

  /* ---------- 收藏（/api/app/favorites） ---------- */
  let fav = [];
  const toApp = key => key[0] === 't' ? '尾' + pad2(+key.slice(1)) : key.split('-').map(x => pad2(+x)).join(' ');
  function fromApp(key) {
    if (/^尾\d\d$/.test(key)) return 't' + (+key.slice(1));
    const nums = key.split(' ').map(Number);
    if (!(nums.length >= 1 && nums.length <= 3) || nums.some(x => !(x >= 0 && x <= 27)) || nums.map(pad2).join(' ') !== key) return null;
    return nums.join('-');
  }
  let favQueue = Promise.resolve();
  function syncFavorites() {
    favQueue = favQueue.then(async () => {
      const r = await api('/api/app/favorites');
      apply(r);
    }).catch(() => {});
    return favQueue;
  }
  function apply(r) {
    const keys = [];
    for (const k of r.keys) {
      const u = fromApp(k);
      if (u && !keys.includes(u)) keys.push(u);
    }
    fav = keys; emit('fav', fav);
  }
  /** 收藏 / 取消收藏；先改本地，失败了改回来 */
  function toggleFav(key) {
    const saved = !fav.includes(key);
    fav = saved ? [...fav, key] : fav.filter(k => k !== key);
    emit('fav', fav);
    const job = favQueue.then(() => api('/api/app/favorites', {method: 'PATCH', body: {key: toApp(key), saved, ...(saved ? {start: n} : {})}}))
      .then(r => { apply(r); return true })
      .catch(e => { fav = saved ? fav.filter(k => k !== key) : [...fav, key]; emit('fav', fav); emit('error', '收藏没有保存：' + e.message); return false });
    favQueue = job.catch(() => {});
    return saved;
  }

  /* ---------- 筛选同步（/api/app/condition-filter） ---------- */
  const FIELDS = ['curLo', 'curHi', 'lastLo', 'lastHi', 'oddLo', 'oddHi', 'shareK', 'shareP', 'shareN'];
  async function loadFilter() {
    try {
      const r = await api('/api/app/condition-filter');
      return {filter: r.filter, sort: r.sort === 'asc' ? 1 : -1};
    } catch (e) { return null }
  }
  function saveFilter(filter, dir) {
    const body = {filter: filterOn(filter) || filter.shareN != null ? Object.fromEntries(FIELDS.map(k => [k, filter[k]])) : null, sort: dir > 0 ? 'asc' : 'desc'};
    return api('/api/app/condition-filter', {method: 'PUT', body}).catch(e => emit('error', '筛选没有同步到账号：' + e.message));
  }

  /* ---------- 消息：收藏的组合开出（存在账号上，和 App 是同一份：/api/app/messages） ---------- */
  let msgs = [], msgJob = Promise.resolve();
  function messages(action, body) {
    const who = user;
    msgJob = msgJob.catch(() => {}).then(async () => {
      if (!who || who !== user) return;                  // 换了账号，上一个人的不用了
      const r = await api('/api/app/messages' + (action ? '/' + action : ''), action ? {method: 'POST', body} : undefined);
      if (who !== user) return;
      msgs = r.items.map(m => ({...m, key: fromApp(m.key)})).filter(m => m.key);
      for (const m of msgs) times.set(m.issue, m.time);
      emit('messages', msgs);
    });
    return msgJob;
  }

  return {
    on,
    get n() { return n }, get recent() { return recent },
    get user() { return user }, get fav() { return fav },
    analysis, tailDigits, misses, tailMisses, passes, filterOn,
    conditions() { buildConditions(); return conds },
    tails() { buildConditions(); return tails },
    condition: conditionOf, inCatalog: key => IDS.has(key),
    start, retry, poll, timing,
    timeOf, loadTimes, draws, beijingDay,
    session, captcha, login, logout, api,
    syncFavorites, toggleFav, loadFilter, saveFilter, messages, get msgs() { return msgs },
  };
})();

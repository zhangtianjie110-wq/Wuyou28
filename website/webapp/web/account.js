/* 账号设置：修改密码；管理员另有邀请码和用户管理（R102，接旧主站同样的接口） */
'use strict';
const W28Account = (() => {
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'})[c]);
  const day = t => t ? new Intl.DateTimeFormat('zh-CN', {timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false}).format(t * 1000) : '';
  const CSS = `
#acct{position:fixed;inset:0;z-index:90;display:flex;align-items:center;justify-content:center;background:rgba(10,14,24,.38);backdrop-filter:blur(6px)}
#acct .box{width:min(560px,calc(100vw - 32px));max-height:min(720px,calc(100vh - 48px));overflow:auto;background:var(--pop,#fff);color:var(--ink,#111);border-radius:20px;box-shadow:0 24px 60px rgba(0,0,0,.25);padding:20px 22px 22px;font:14px/1.5 Inter,NotoSC,system-ui,sans-serif}
#acct .hd{display:flex;align-items:center;justify-content:space-between;margin-bottom:12px}
#acct h2{font:700 18px Inter,NotoSC,sans-serif;margin:0}
#acct .x{border:0;background:none;font-size:22px;line-height:1;color:var(--muted,#888);cursor:pointer;padding:4px 8px}
#acct .tabs{display:flex;gap:6px;margin-bottom:16px;background:var(--line,rgba(0,0,0,.06));padding:4px;border-radius:12px}
#acct .tabs button{flex:1;border:0;background:none;padding:8px 0;border-radius:9px;font:600 13px Inter,NotoSC,sans-serif;color:var(--ink2,#444);cursor:pointer}
#acct .tabs button.on{background:var(--pop,#fff);color:var(--blue,#0a5fe0);box-shadow:0 1px 4px rgba(0,0,0,.08)}
#acct label{display:block;font-size:12px;color:var(--muted,#888);margin:10px 0 4px}
#acct input{width:100%;box-sizing:border-box;border:1px solid var(--line2,rgba(0,0,0,.18));border-radius:10px;padding:10px 12px;font:14px Inter,NotoSC,sans-serif;background:transparent;color:inherit}
#acct .go{margin-top:16px;width:100%;border:0;border-radius:12px;padding:11px 0;background:var(--blue,#0a5fe0);color:#fff;font:600 14px Inter,NotoSC,sans-serif;cursor:pointer}
#acct .go[disabled]{opacity:.6;cursor:default}
#acct .sm{border:1px solid var(--line2,rgba(0,0,0,.18));background:none;color:inherit;border-radius:8px;padding:4px 10px;font:12px Inter,NotoSC,sans-serif;cursor:pointer;white-space:nowrap}
#acct .sm.red{color:#e5362c;border-color:rgba(229,54,44,.4)}
#acct .sm.sure{background:#e5362c;color:#fff;border-color:#e5362c}
#acct .msg{margin-top:10px;font-size:13px;min-height:18px}
#acct .msg.err{color:#e5362c}#acct .msg.ok{color:#18a058}
#acct .row{display:flex;align-items:center;gap:10px;height:auto;padding:10px 0;border-top:1px solid var(--line,rgba(0,0,0,.08))}
#acct .row .grow{flex:1;min-width:0}
#acct .row .cap{font-size:12px;color:var(--muted,#888)}
#acct .code{font:600 13px ui-monospace,Menlo,monospace;word-break:break-all;background:var(--line,rgba(0,0,0,.06));padding:10px 12px;border-radius:10px;margin-top:10px}
#acct .empty{color:var(--muted,#888);padding:14px 0;text-align:center}
@media (max-width:760px){#acct{align-items:flex-end}#acct .box{width:100vw;max-height:88vh;border-radius:20px 20px 0 0;padding-bottom:calc(22px + env(safe-area-inset-bottom))}}`;
  let tab = 'pw', box = null, state = {};

  function open(start = 'pw') {
    if (!document.getElementById('acct-css')) {
      const s = document.createElement('style'); s.id = 'acct-css'; s.textContent = CSS; document.head.appendChild(s);
    }
    close();
    tab = start; state = {};
    drawn = '';
    box = document.createElement('div'); box.id = 'acct';
    box.addEventListener('pointerdown', e => { if (e.target === box) box.dataset.down = 1; else delete box.dataset.down });
    box.addEventListener('click', onClick);
    box.addEventListener('submit', onSubmit);
    document.body.appendChild(box);
    draw();
  }
  function close() { document.getElementById('acct')?.remove(); box = null }

  /* 用邀请码注册（公开注册已关闭；没登录时从登录页打开） */
  function register() {
    open(); tab = 'reg'; state = {}; newCap(); draw();
  }
  function newCap() {
    state.cap = null;
    W28.api('/api/auth/captcha?purpose=register').then(r => { state.cap = r; draw() }).catch(e => { state.err = e.message; draw() });
  }
  function regView() {
    const f = state.form || {};
    const field = (n, label, type, extra = '') => `<label>${label}</label><input name="${n}" type="${type}" value="${type === 'password' ? '' : esc(f[n] || '')}" autocomplete="off" ${extra}>`;
    return `<form data-form="reg">${field('inv', '邀请码（向管理员索取）', 'text', 'required maxlength="128"')}
${field('user', '账号（字母开头，5～12 位字母、数字或下划线）', 'text', 'required maxlength="12" autocapitalize="none" spellcheck="false"')}
${field('pw', '密码（10～64 个字符）', 'password', 'required maxlength="256"')}${field('pw2', '确认密码', 'password', 'required maxlength="256"')}
<label>验证码：算出图片里的结果</label><div style="display:flex;gap:10px;align-items:center"><input name="cap" type="text" inputmode="numeric" maxlength="2" required style="flex:1">
<button type="button" data-ac="cap" title="换一张" style="border:0;background:none;padding:0;cursor:pointer;height:46px">${state.cap ? `<img src="${state.cap.image}" alt="验证码" style="height:46px;border-radius:8px">` : '…'}</button></div>
<button class="go" ${state.busy ? 'disabled' : ''}>注册并登录</button><div class="msg ${state.err ? 'err' : 'ok'}">${esc(state.err || state.ok || '')}</div></form>`;
  }
  const admin = () => W28.user && W28.user.role === 'admin';

  /* 重画时留住已经填的内容和光标（验证码图片加载出来、填错重试时不清空） */
  let drawn = '';
  function draw() {
    if (!box) return;
    const id = () => tab + (state.reset || '') + '/' + (state.vip || '');
    const keep = drawn === id() ? [...box.querySelectorAll('input')].map(i => [i.name, i.value, i === document.activeElement]) : null;
    paint(); drawn = id();
    const inputs = [...box.querySelectorAll('input')];
    if (!keep) { inputs[0]?.focus(); return }
    for (const [name, value, focused] of keep) {
      const i = inputs.find(x => x.name === name);
      if (i) { if (!(name === 'cap' && state.capUsed)) i.value = value; if (focused) i.focus() }
    }
    state.capUsed = false;
  }
  function paint() {
    const tabs = tab !== 'reg' && admin() ? [['pw', '修改密码'], ['inv', '邀请码'], ['users', '用户管理']] : [];
    const title = tab === 'reg' ? '用邀请码注册' : '账号设置';
    box.innerHTML = `<div class="box" role="dialog" aria-modal="true" aria-label="${title}"><div class="hd"><h2>${title}</h2><button class="x" data-ac="close" aria-label="关闭">×</button></div>
${tabs.length ? `<div class="tabs">${tabs.map(([k, t]) => `<button data-ac="tab" data-k="${k}" class="${tab === k ? 'on' : ''}">${t}</button>`).join('')}</div>` : ''}
${tab === 'reg' ? regView() : tab === 'pw' ? pwView() : tab === 'inv' ? invView() : usersView()}</div>`;
  }

  function pwView() {
    return `<form data-form="pw"><label>当前密码</label><input type="password" name="cur" autocomplete="current-password" required maxlength="256">
<label>新密码（10～64 个字符）</label><input type="password" name="pw" autocomplete="new-password" required maxlength="256">
<label>确认新密码</label><input type="password" name="pw2" autocomplete="new-password" required maxlength="256">
<button class="go" ${state.busy ? 'disabled' : ''}>确认修改</button><div class="msg ${state.err ? 'err' : 'ok'}">${esc(state.err || state.ok || '修改成功后需要重新登录')}</div></form>`;
  }

  function invView() {
    if (!state.inv) { load('inv'); return '<div class="empty">加载中…</div>' }
    const now = Date.now() / 1000;
    const fresh = state.newCode ? `<div class="code">${esc(state.newCode)}</div><div class="msg ok">新邀请码只显示这一次，7 天内有效。<button class="sm" data-ac="copy">复制</button></div>` : '';
    const rows = state.inv.map(i => {
      const status = i.used_by ? '已被 ' + esc(i.used_by) + ' 使用' : i.expires <= now ? '已失效' : '有效，' + day(i.expires) + ' 到期';
      const live = !i.used_by && i.expires > now;
      return `<div class="row"><div class="grow"><div>邀请码 #${i.id}</div><div class="cap">${day(i.created)} 生成　${status}</div></div>${live ? `<button class="sm red" data-ac="revoke" data-id="${i.id}">作废</button>` : ''}</div>`;
    }).join('');
    return `<button class="go" style="margin-top:0" data-ac="invite" ${state.busy ? 'disabled' : ''}>生成新邀请码</button>${fresh}
<div class="msg err">${esc(state.err || '')}</div>${rows || '<div class="empty">还没有邀请码</div>'}`;
  }

  const vipOn = u => u.vip_expires > Date.now() / 1000;
  function usersView() {
    if (!state.users) { load('users'); return '<div class="empty">加载中…</div>' }
    const rows = state.users.map(u => {
      const isAdmin = u.id === 1 || u.role === 'admin';
      const reset = state.reset === u.id ? `<form data-form="reset" data-id="${u.id}" style="display:flex;gap:8px;margin-top:8px"><input type="password" name="pw" placeholder="新密码（10～64 个字符）" autocomplete="new-password" maxlength="256" required><button class="sm">确定</button></form>`
        : state.vip === u.id ? `<form data-form="vip" data-id="${u.id}" style="display:flex;gap:8px;margin-top:8px"><input type="number" name="days" min="1" max="3650" value="30" placeholder="天数" required style="width:120px"><button class="sm">${vipOn(u) ? '续费' : '开通'}</button>${vipOn(u) ? `<button class="sm red" type="button" data-ac="vipoff" data-id="${u.id}">取消会员</button>` : ''}</form>` : '';
      const vip = isAdmin ? '' : vipOn(u) ? `　会员到期 ${day(u.vip_expires).slice(0, 10)}` : '　非会员';
      return `<div class="row" style="flex-wrap:wrap"><div class="grow"><div>${esc(u.username)}${isAdmin ? '（管理员）' : ''}</div><div class="cap">${day(u.created)} 注册　${u.disabled ? '已禁用' : '正常'}${vip}</div></div>
${isAdmin ? '' : `<button class="sm" data-ac="vip" data-id="${u.id}">会员</button><button class="sm" data-ac="reset" data-id="${u.id}">重置密码</button><button class="sm ${u.disabled ? '' : 'red'}" data-ac="toggle" data-id="${u.id}" data-off="${u.disabled ? 0 : 1}">${u.disabled ? '启用' : '禁用'}</button>`}<div style="flex-basis:100%">${reset}</div></div>`;
    }).join('');
    return `<div class="msg ${state.err ? 'err' : 'ok'}" style="margin-top:0">${esc(state.err || state.ok || '')}</div>${rows || '<div class="empty">没有用户</div>'}`;
  }

  async function load(what) {
    if (state.loading === what) return;
    state.loading = what;
    try {
      const r = await W28.api(what === 'inv' ? '/api/admin/invitations' : '/api/admin/users');
      state[what] = r.items;
    } catch (e) { state[what] = []; state.err = e.message }
    state.loading = null; draw();
  }

  async function run(job, after) {
    state.busy = true; state.err = ''; state.ok = ''; draw();
    try { await job(); after && after() } catch (e) { state.err = e.message }
    state.busy = false; draw();
  }

  function onClick(e) {
    if (e.target === box) { if (box.dataset.down) close(); return }
    const b = e.target.closest('[data-ac]'); if (!b) return;
    const id = +b.dataset.id;
    /* 禁用、取消会员、作废：第一次点变成「确定…？」，3 秒内再点一次才执行 */
    if ((b.dataset.ac === 'toggle' && b.dataset.off === '1' || b.dataset.ac === 'vipoff' || b.dataset.ac === 'revoke') && !b.dataset.sure) {
      const text = b.textContent; b.dataset.sure = 1; b.textContent = '确定' + text + '？'; b.classList.add('sure');
      setTimeout(() => { if (b.isConnected) { delete b.dataset.sure; b.textContent = text; b.classList.remove('sure') } }, 3000);
      return;
    }
    switch (b.dataset.ac) {
      case 'close': return close();
      case 'cap': return newCap();
      case 'tab': tab = b.dataset.k; state = {}; return draw();
      case 'copy': navigator.clipboard?.writeText(state.newCode).then(() => { b.textContent = '已复制' }, () => {}); return;
      case 'invite': return run(async () => { const r = await W28.api('/api/admin/invitations', {method: 'POST'}); state.newCode = r.code; state.inv = null });
      case 'revoke': return run(async () => { await W28.api('/api/admin/invitations/' + id, {method: 'DELETE'}); state.inv = null; state.newCode = '' });
      case 'reset': state.reset = state.reset === id ? null : id; state.vip = null; state.ok = state.err = ''; return draw();
      case 'vip': state.vip = state.vip === id ? null : id; state.reset = null; state.ok = state.err = ''; return draw();
      case 'vipoff': return run(() => W28.api(`/api/admin/users/${id}/vip`, {method: 'POST', body: {days: 0}}),
        () => { state.vip = null; state.users = null; state.ok = '已取消会员' });
      case 'toggle': return run(async () => {
        await W28.api('/api/admin/users/' + id, {method: 'PATCH', body: {disabled: b.dataset.off === '1'}});
        state.users = null; state.okLater = b.dataset.off === '1' ? '已禁用' : '已启用';
      }, () => { state.ok = state.okLater });
    }
  }

  function onSubmit(e) {
    e.preventDefault();
    const f = e.target, v = n => f.elements[n]?.value ?? '';
    const bad = p => p.length < 10 || p.length > 64 ? '新密码需要 10～64 个字符' : p !== p.trim() ? '密码不能以空格开头或结尾' : '';
    if (f.dataset.form === 'pw') {
      const err = !v('cur') ? '请输入当前密码' : bad(v('pw')) || (v('pw') !== v('pw2') ? '两次输入的新密码不一致' : '');
      if (err) { state.err = err; state.ok = ''; return draw() }
      return run(() => W28.api('/api/settings/password', {method: 'POST', body: {current_password: v('cur'), new_password: v('pw')}}),
        () => { state.ok = '密码已修改，请重新登录'; W28.logout().then(() => setTimeout(() => { location.hash = 'login'; location.reload() }, 1200)) });
    }
    if (f.dataset.form === 'reg') {
      state.form = {inv: v('inv'), user: v('user')};
      const u = v('user').trim();
      const err = !v('inv').trim() ? '请输入邀请码' : !/^[A-Za-z][A-Za-z0-9_]{4,11}$/.test(u) ? '账号需要字母开头，5～12 位字母、数字或下划线'
        : bad(v('pw')) || (v('pw') !== v('pw2') ? '两次输入的密码不一致' : '') || (!v('cap').trim() ? '请输入验证码' : !state.cap ? '验证码还没加载出来，点图片换一张' : '');
      if (err) { state.err = err; state.ok = ''; return draw() }
      const body = {username: u, password: v('pw'), confirm_password: v('pw2'), invitation: v('inv').trim(),
                    captcha_id: state.cap.id, captcha_code: v('cap').trim()};
      return run(() => W28.api('/api/register', {method: 'POST', body}),
        () => { state.ok = '注册成功，正在进入…'; setTimeout(() => { location.hash = 'home'; location.reload() }, 600) })
        .then(() => { if (state.err) { state.capUsed = true; newCap() } });
    }
    if (f.dataset.form === 'vip') {
      const id = +f.dataset.id, days = Math.floor(+v('days'));
      if (!(days >= 1 && days <= 3650)) { state.err = '天数需要在 1～3650 之间'; return draw() }
      return run(() => W28.api(`/api/admin/users/${id}/vip`, {method: 'POST', body: {days}}),
        () => { state.vip = null; state.users = null; state.ok = `已开通 ${days} 天会员` });
    }
    if (f.dataset.form === 'reset') {
      const id = +f.dataset.id, err = bad(v('pw'));
      if (err) { state.err = err; return draw() }
      return run(() => W28.api(`/api/admin/users/${id}/password`, {method: 'POST', body: {password: v('pw')}}),
        () => { state.reset = null; state.ok = '密码已重置，对方需要用新密码重新登录' });
    }
  }

  document.addEventListener('keydown', e => { if (e.key === 'Escape' && box) close() });
  return {open, close, register};
})();

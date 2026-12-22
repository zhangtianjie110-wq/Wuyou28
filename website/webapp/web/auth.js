/* 登录页 */
'use strict';
/* ========== 登录（定稿 1a：居中玻璃卡） ========== */
const AU = { user: '', pw: '', cap: '', remember: true, showPw: false, err: {}, q: null };
function newCaptcha() {
  AU.q = null;
  AU.cap = '';
  if (AU.qBusy) return;
  AU.qBusy = 1;
  W28.captcha()
    .then(r => {
      AU.q = r;
    })
    .catch(e => {
      AU.q = null;
      if (e.status == 429) AU.fail = e.message;
    })
    .finally(() => {
      AU.qBusy = 0;
      if (S.page != 'login') return;
      const b = document.querySelector('#auform .capt');
      if (b && !AU.fail) b.innerHTML = capImg();
      else render(true);
    });
}
const capImg = () => (AU.q ? `<img src="${AU.q.image}" alt="验证码">` : '…');
const AIC = {
  user: SV('<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>'),
  lock: SV('<rect x="4" y="10" width="16" height="11" rx="3"/><path d="M8 10V7a4 4 0 0 1 8 0v3"/>'),
  shield: SV('<path d="M12 3 4 6v6c0 5 3.5 8 8 9 4.5-1 8-4 8-9V6z"/><path d="m9 12 2 2 4-4"/>'),
  eye: SV('<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>'),
  check: SV('<path d="m5 12 5 5 9-10"/>', 14, 3),
};
function authField(id, ic, ph, type, auto, extra = '') {
  const e = AU.err[id];
  return `<div><label class="fld ${e ? 'err' : ''}">${ic}<input id="au-${id}" name="${id}" type="${type}" placeholder="${ph}" value="${esc(AU[id])}" autocomplete="${auto}">${extra}</label>${e ? `<div class="err-t">${e}</div>` : ''}</div>`;
}
function pageAuth() {
  if (!AU.q && !AU.qBusy) setTimeout(newCaptcha);
  const eye = `<button type="button" class="eye" data-act="au-eye" aria-label="显示密码">${AIC.eye}</button>`,
    cap = `<button type="button" class="capt" data-act="au-q" title="点一下换一张">${capImg()}</button>`;
  return `<div class="authwrap"><a class="authlogo" href="#home"><span class="mark">28</span>无忧28</a>
 <section class="glass authcard"><div style="display:flex;flex-direction:column;align-items:center;gap:10px;margin-bottom:24px"><span class="mark" style="width:64px;height:64px;border-radius:18px;font:800 24px/64px Inter">28</span><div style="font:800 26px NotoSC">欢迎回来</div></div>
 ${AU.fail ? `<div class="aubanner">${SIC.err.replace(/width="28" height="28"/, 'width="18" height="18"')}${esc(AU.fail)}</div>` : ''}<form id="auform" style="display:flex;flex-direction:column;gap:14px" novalidate>
 ${authField('user', AIC.user, '账号', 'text', 'username')}${authField('pw', AIC.lock, '密码', AU.showPw ? 'text' : 'password', 'current-password', eye)}${authField('cap', AIC.shield, '验证码：算出右边的结果', 'text', 'off', cap)}
  <div style="display:flex;align-items:center;font:500 13.5px NotoSC;color:var(--ink2);padding:2px 4px"><button type="button" class="chk ${AU.remember ? '' : 'off'}" data-act="au-rem">${AIC.check}</button><span style="margin-left:8px">记住登录状态（7 天）</span><span style="flex:1"></span><button type="button" class="lnk" data-act="au-forgot">忘记密码？</button></div>
  <button class="cta" type="submit" style="margin-top:6px">登录</button>
  <div style="text-align:center;font:500 13.5px NotoSC;color:var(--ink2)">有邀请码？<button type="button" class="lnk" data-act="au-reg">注册账号</button></div>
 </form></section></div>`;
}
function authSubmit() {
  for (const k of ['user', 'pw', 'cap']) AU[k] = document.getElementById('au-' + k).value; // 浏览器自动填的不一定触发输入事件
  const e = {},
    u = AU.user.trim();
  if (!u) e.user = '请输入账号';
  if (!AU.pw) e.pw = '请输入密码';
  if (AU.cap.trim() === '') e.cap = '请输入验证码';
  else if (!AU.q) e.cap = '验证码还没加载出来，点右边换一张';
  AU.err = e;
  AU.fail = false;
  if (Object.keys(e).length) return render(true);
  const btn = document.querySelector('.cta');
  btn.classList.add('busy');
  btn.innerHTML = '<i class="spin"></i>登录中';
  W28.login(u, AU.pw, AU.remember, AU.q.id, AU.cap.trim())
    .then(user => {
      Object.assign(AU, { pw: '', cap: '', err: {}, q: null, fail: false });
      signedIn(user);
      location.hash = S.want || 'home';
      setTimeout(() => toast('登录成功'), 50);
    })
    .catch(err => {
      if (err.status == 401) AU.err = { pw: err.message };
      else if (err.status == 400 && /验证码/.test(err.message)) AU.err = { cap: err.message + '，已换一张' };
      else AU.fail = err.status == 0 ? '登录失败，请检查网络后重试' : err.message;
      newCaptcha();
      render(true);
    });
}
function bindAuth() {
  const f = document.getElementById('auform');
  if (!f) return;
  f.onsubmit = e => {
    e.preventDefault();
    authSubmit();
  };
  f.querySelectorAll('input').forEach(i =>
    i.addEventListener('input', () => {
      const k = i.id.slice(3);
      AU[k] = i.value;
      if (AU.err[k]) {
        delete AU.err[k];
        i.closest('.fld').classList.remove('err');
        const n = i.closest('.fld').nextElementSibling;
        if (n && /err-t/.test(n.className)) n.remove();
      }
    }),
  );
}
/* 退到登录页。want：登录后要回到的页面 */
function toLogin(want = '') {
  S.user = null;
  S.want = want;
  AU.fail = false;
  closeSheet();
  if (S.page != 'login') location.hash = 'login';
  else render();
}
ACT.logout = () =>
  W28.logout().then(
    () => toLogin(),
    () => toast('没有退出成功，请检查网络后重试'),
  );
ACT['au-reg'] = () => W28Account.register();
ACT['au-q'] = () => {
  newCaptcha();
  render(true);
};
ACT['au-eye'] = () => {
  AU.showPw = !AU.showPw;
  render(true);
};
ACT['au-rem'] = () => {
  AU.remember = !AU.remember;
  render(true);
};
ACT['au-forgot'] = () => toast('忘记密码请联系管理员重置');

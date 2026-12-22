/* 弹窗：用邀请码注册（登录页打开）、用户管理（管理员在「我的」页打开） */
'use strict';
const W28Account = (() => {
  const day = t =>
    t
      ? new Intl.DateTimeFormat('zh-CN', {
          timeZone: 'Asia/Shanghai',
          year: 'numeric',
          month: '2-digit',
          day: '2-digit',
          hour: '2-digit',
          minute: '2-digit',
          hour12: false,
        }).format(t * 1000)
      : '';
  let tab = '',
    box = null,
    state = {}; // tab：reg 注册，users 用户管理

  function open(start) {
    close();
    tab = start;
    state = {};
    drawn = '';
    box = document.createElement('div');
    box.id = 'acct';
    box.addEventListener('pointerdown', e => {
      if (e.target === box) box.dataset.down = 1;
      else delete box.dataset.down;
    });
    box.addEventListener('click', onClick);
    box.addEventListener('submit', onSubmit);
    document.body.appendChild(box);
    draw();
  }
  function close() {
    document.getElementById('acct')?.remove();
    box = null;
  }

  /* 用邀请码注册（公开注册已关闭；没登录时从登录页打开） */
  function register() {
    open('reg');
    newCap();
  }
  function newCap() {
    state.cap = null;
    W28.api('/api/auth/captcha?purpose=register')
      .then(r => {
        state.cap = r;
        draw();
      })
      .catch(e => {
        state.err = e.message;
        draw();
      });
  }
  function regView() {
    const f = state.form || {};
    const field = (n, label, type, extra = '') =>
      `<label>${label}</label><input name="${n}" type="${type}" value="${type === 'password' ? '' : esc(f[n] || '')}" autocomplete="off" ${extra}>`;
    return `<form data-form="reg">${field('inv', '邀请码（向管理员索取）', 'text', 'required maxlength="128"')}
${field('user', '账号（字母开头，5～12 位字母、数字或下划线）', 'text', 'required maxlength="12" autocapitalize="none" spellcheck="false"')}
${field('pw', '密码（10～64 个字符）', 'password', 'required maxlength="256"')}${field('pw2', '确认密码', 'password', 'required maxlength="256"')}
<label>验证码：算出图片里的结果</label><div style="display:flex;gap:10px;align-items:center"><input name="cap" type="text" inputmode="numeric" maxlength="2" required style="flex:1">
<button type="button" data-ac="cap" title="换一张" style="border:0;background:none;padding:0;cursor:pointer;height:46px">${state.cap ? `<img src="${state.cap.image}" alt="验证码" style="height:46px;border-radius:8px">` : '…'}</button></div>
<button class="go" ${state.busy ? 'disabled' : ''}>注册并登录</button><div class="msg ${state.err ? 'err' : 'ok'}">${esc(state.err || state.ok || '')}</div></form>`;
  }
  /* 重画时留住已经填的内容和光标（验证码图片加载出来、填错重试时不清空） */
  let drawn = '';
  function draw() {
    if (!box) return;
    const id = () => tab + (state.reset || '');
    const keep =
      drawn === id() ? [...box.querySelectorAll('input')].map(i => [i.name, i.value, i === document.activeElement]) : null;
    paint();
    drawn = id();
    const inputs = [...box.querySelectorAll('input')];
    if (!keep) {
      inputs[0]?.focus();
      return;
    }
    for (const [name, value, focused] of keep) {
      const i = inputs.find(x => x.name === name);
      if (i) {
        if (!(name === 'cap' && state.capUsed)) i.value = value;
        if (focused) i.focus();
      }
    }
    state.capUsed = false;
  }
  function paint() {
    const title = tab === 'reg' ? '用邀请码注册' : '用户管理';
    box.innerHTML = `<div class="box" role="dialog" aria-modal="true" aria-label="${title}"><div class="hd"><h2>${title}</h2><button class="x" data-ac="close" aria-label="关闭">×</button></div>
${tab === 'reg' ? regView() : usersView()}</div>`;
  }

  function usersView() {
    if (!state.users) {
      load();
      return '<div class="empty">加载中…</div>';
    }
    const rows = state.users
      .map(u => {
        const isAdmin = u.id === 1 || u.role === 'admin';
        const reset =
          state.reset === u.id
            ? `<form data-form="reset" data-id="${u.id}" style="display:flex;gap:8px;margin-top:8px"><input type="password" name="pw" placeholder="新密码（10～64 个字符）" autocomplete="new-password" maxlength="256" required><button class="sm">确定</button></form>`
            : '';
        return `<div class="row" style="flex-wrap:wrap"><div class="grow"><div>${esc(u.username)}${isAdmin ? '（管理员）' : ''}</div><div class="cap">${day(u.created)} 注册　${u.disabled ? '已禁用' : '正常'}</div></div>
${isAdmin ? '' : `<button class="sm" data-ac="reset" data-id="${u.id}">重置密码</button><button class="sm ${u.disabled ? '' : 'red'}" data-ac="toggle" data-id="${u.id}" data-off="${u.disabled ? 0 : 1}">${u.disabled ? '启用' : '禁用'}</button>`}<div style="flex-basis:100%">${reset}</div></div>`;
      })
      .join('');
    return `<div class="msg ${state.err ? 'err' : 'ok'}" style="margin-top:0">${esc(state.err || state.ok || '')}</div>${rows || '<div class="empty">没有用户</div>'}`;
  }

  async function load() {
    if (state.loading) return;
    state.loading = true;
    try {
      state.users = (await W28.api('/api/admin/users')).items;
    } catch (e) {
      state.users = [];
      state.err = e.message;
    }
    state.loading = false;
    draw();
  }

  async function run(job, after) {
    state.busy = true;
    state.err = '';
    state.ok = '';
    draw();
    try {
      await job();
      after && after();
    } catch (e) {
      state.err = e.message;
    }
    state.busy = false;
    draw();
  }

  function onClick(e) {
    if (e.target === box) {
      if (box.dataset.down) close();
      return;
    }
    const b = e.target.closest('[data-ac]');
    if (!b) return;
    const id = +b.dataset.id;
    /* 禁用：第一次点变成「确定…？」，3 秒内再点一次才执行 */
    if (b.dataset.ac === 'toggle' && b.dataset.off === '1' && !b.dataset.sure) {
      const text = b.textContent;
      b.dataset.sure = 1;
      b.textContent = '确定' + text + '？';
      b.classList.add('sure');
      setTimeout(() => {
        if (b.isConnected) {
          delete b.dataset.sure;
          b.textContent = text;
          b.classList.remove('sure');
        }
      }, 3000);
      return;
    }
    switch (b.dataset.ac) {
      case 'close':
        return close();
      case 'cap':
        return newCap();
      case 'reset':
        state.reset = state.reset === id ? null : id;
        state.ok = state.err = '';
        return draw();
      case 'toggle':
        return run(
          async () => {
            await W28.api('/api/admin/users/' + id, { method: 'PATCH', body: { disabled: b.dataset.off === '1' } });
            state.users = null;
            state.okLater = b.dataset.off === '1' ? '已禁用' : '已启用';
          },
          () => {
            state.ok = state.okLater;
          },
        );
    }
  }

  function onSubmit(e) {
    e.preventDefault();
    const f = e.target,
      v = n => f.elements[n]?.value ?? '';
    if (f.dataset.form === 'reg') {
      state.form = { inv: v('inv'), user: v('user') };
      const u = v('user').trim();
      const err = !v('inv').trim()
        ? '请输入邀请码'
        : !/^[A-Za-z][A-Za-z0-9_]{4,11}$/.test(u)
          ? '账号需要字母开头，5～12 位字母、数字或下划线'
          : badPassword(v('pw')) ||
            (v('pw') !== v('pw2') ? '两次输入的密码不一致' : '') ||
            (!v('cap').trim() ? '请输入验证码' : !state.cap ? '验证码还没加载出来，点图片换一张' : '');
      if (err) {
        state.err = err;
        state.ok = '';
        return draw();
      }
      const body = {
        username: u,
        password: v('pw'),
        confirm_password: v('pw2'),
        invitation: v('inv').trim(),
        captcha_id: state.cap.id,
        captcha_code: v('cap').trim(),
      };
      return run(
        () => W28.api('/api/register', { method: 'POST', body }),
        () => {
          state.ok = '注册成功，正在进入…';
          setTimeout(() => {
            location.hash = 'home';
            location.reload();
          }, 600);
        },
      ).then(() => {
        if (state.err) {
          state.capUsed = true;
          newCap();
        }
      });
    }
    if (f.dataset.form === 'reset') {
      const id = +f.dataset.id,
        err = badPassword(v('pw'));
      if (err) {
        state.err = err;
        return draw();
      }
      return run(
        () => W28.api(`/api/admin/users/${id}/password`, { method: 'POST', body: { password: v('pw') } }),
        () => {
          state.reset = null;
          state.ok = '密码已重置，对方需要用新密码重新登录';
        },
      );
    }
  }

  document.addEventListener('keydown', e => {
    if (e.key === 'Escape' && box) close();
  });
  return { users: () => open('users'), register };
})();

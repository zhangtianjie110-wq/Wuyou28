/* 我的页：账号信息、昵称、改密码；管理员还有邀请码和用户管理（account.js） */
'use strict';
const ME = { profile: null, inv: null, newCode: '', busy: false, all: false, sure: 0 };
const isAdmin = () => W28.user && W28.user.role == 'admin';
const meDraw = () => {
  if (S.page == 'me') render(true);
};
function meLoad() {
  if (!S.user) return;
  W28.api('/api/account')
    .then(r => {
      ME.profile = r.profile;
      meDraw();
    })
    .catch(() => {});
  if (isAdmin())
    W28.api('/api/admin/invitations')
      .then(r => {
        ME.inv = r.items;
        meDraw();
      })
      .catch(() => {});
}
const mday = t => {
  const d = new Date(t * 1000 + 8 * 3600000);
  return d.getUTCMonth() + 1 + '月' + d.getUTCDate() + '日';
};
function invRow(v) {
  const now = Date.now() / 1000,
    dead = v.expires <= now;
  const [state, text] = v.used_by
    ? ['已使用', v.used_by + ' 注册']
    : dead
      ? ['已过期', mday(v.expires) + ' 过期']
      : ['未使用', '还剩 ' + Math.max(1, Math.ceil((v.expires - now) / 86400)) + ' 天'];
  const drop =
    v.used_by || dead
      ? ''
      : `<button class="sm red ${ME.sure == v.id ? 'sure' : ''}" data-inv="${v.id}">${ME.sure == v.id ? '确定作废？' : '作废'}</button>`;
  return `<div class="row mrw"><b class="mcode">#${v.id}</b><span class="mst ${drop ? 'on' : ''}">${state}</span><span style="flex:1"></span><span class="cap">${esc(text)}</span>${drop}</div>`;
}
function invBox() {
  const list = ME.inv || [],
    top = 8;
  const fresh = ME.newCode
    ? `<div class="row mrw"><b class="mcode" style="width:auto;letter-spacing:.02em;font-size:14px">${esc(ME.newCode)}</b><span class="mst on" style="margin-left:12px">新生成</span><span style="flex:1"></span><span class="cap">只显示这一次，请复制保存</span><button class="btn glass" data-act="copyinv" style="height:32px;font-size:12.5px;margin-left:12px">复制</button></div>`
    : '';
  const rows = (ME.all ? list : list.slice(0, top)).map(invRow).join('');
  const more =
    list.length > top
      ? `<div class="row mrw" style="justify-content:center"><button class="lnk" data-act="allinv">${ME.all ? '收起' : `显示全部 ${list.length} 个`}</button></div>`
      : '';
  return `<div class="mh" style="display:flex;align-items:center">邀请码<span style="flex:1"></span><button class="btn glass" data-act="geninv" style="height:34px;font-size:12.5px">生成邀请码</button></div><section class="glass mbox">${fresh}${rows || (fresh ? '' : `<div class="row mrw"><span class="cap">${ME.inv ? '还没有邀请码' : '加载中…'}</span></div>`)}${more}</section>`;
}
function pageMe() {
  const u = W28.user || {},
    nick = ME.profile?.nickname || S.user || '',
    admin = isAdmin();
  const row = (name, value, act) =>
    `<div class="row mrw" data-act="${act}" style="cursor:pointer"><span class="mk">${name}</span><span style="flex:1"></span><b class="mv">${value}</b><span class="mgo">${MIC.chev}</span></div>`;
  const days = u.created ? Math.max(1, Math.ceil((Date.now() / 1000 - u.created) / 86400)) : 0;
  const stats = [
    ['收藏', S.fav.length, '个', 'favs'],
    ['已注册', days, '天'],
  ];
  if (admin) stats.push(['已邀请', (ME.inv || []).filter(v => v.used_by).length, '人']);
  return `<div class="wrap">
 <section class="glass mhero"><span class="av" style="width:76px;height:76px;flex:none"></span><div style="flex:1;min-width:0"><div style="display:flex;align-items:center;gap:10px"><b style="font:800 24px Inter,NotoSC">${esc(nick)}</b>${admin ? '<span class="role">管理员</span>' : ''}</div><div class="cap" style="margin-top:6px;font-size:14px">账号 ${esc(u.username || S.user || '')}${admin ? '　管理员账号' : ''}</div></div></section>
 <div class="grid" style="grid-template-columns:repeat(${stats.length},1fr);gap:16px;margin:0 0 24px">${stats.map(([name, n, unit, act]) => `<div class="key mstat" ${act ? `data-act="${act}" style="cursor:pointer"` : ''}><div class="k1">${n}<small>${unit}</small></div><div class="k2">${name}</div></div>`).join('')}</div>
 <div class="mh">账号安全</div><section class="glass mbox">${row('昵称', esc(nick), 'nick')}${row('登录密码', '修改', 'pwd')}</section>
 ${admin ? `${invBox()}<div class="mh">管理</div><section class="glass mbox">${row('用户管理', '打开', 'users')}</section>` : ''}
 <div style="display:flex;justify-content:center;margin:28px 0 8px"><button class="key mbtn" data-act="logout" style="color:#e5362c;width:200px">退出登录</button></div></div>`;
}
function pwdSheet(err = '') {
  const keep = ['cur', 'pw', 'pw2'].map(k => document.getElementById('pf-' + k)?.value || '');
  openSheet(
    `<div class="h2" style="margin-bottom:18px">修改密码</div><form id="pwdf" style="display:grid;gap:12px">${[
      ['cur', '当前密码', 'current-password'],
      ['pw', '新密码（10～64 个字符）', 'new-password'],
      ['pw2', '再输一次新密码', 'new-password'],
    ]
      .map(
        p =>
          `<label class="fld"><input id="pf-${p[0]}" type="password" placeholder="${p[1]}" maxlength="256" autocomplete="${p[2]}"></label>`,
      )
      .join(
        '',
      )}${err ? `<div class="err-t">${esc(err)}</div>` : ''}</form><div style="display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-top:20px"><button class="key mbtn" data-close="1" style="width:auto">取消</button><button class="key t1 mbtn" data-act="pwdok" style="width:auto">确定</button></div>`,
  );
  ['cur', 'pw', 'pw2'].forEach((k, i) => (document.getElementById('pf-' + k).value = keep[i]));
  sheetInput('pf-' + (/当前/.test(err) || !err ? 'cur' : 'pw'), pwdSave);
}
function nickSheet(err = '') {
  const keep = document.getElementById('nick')?.value;
  openSheet(
    `<div class="h2" style="margin-bottom:18px">修改昵称<span class="cap" style="margin-left:10px">最多 8 个字</span></div><label class="fld"><input id="nick" value="${esc(keep ?? (ME.profile?.nickname || S.user || ''))}" maxlength="20"></label>${err ? `<div class="err-t">${esc(err)}</div>` : ''}<div style="display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-top:20px"><button class="key mbtn" data-close="1" style="width:auto">取消</button><button class="key t1 mbtn" data-act="nickok" style="width:auto">确定</button></div>`,
  );
  sheetInput('nick', nickSave);
}
function pwdSave() {
  const v = k => document.getElementById('pf-' + k).value;
  const err = !v('cur') ? '请输入当前密码' : badPassword(v('pw')) || (v('pw') !== v('pw2') ? '两次输入的新密码不一致' : '');
  if (err) return pwdSheet(err);
  W28.api('/api/settings/password', { method: 'POST', body: { current_password: v('cur'), new_password: v('pw') } })
    .then(() => {
      // 改完密码，所有登录都已失效；这里只是清掉浏览器里的登录信息
      const done = () => {
        toLogin();
        toast('密码已修改，请重新登录');
      };
      W28.logout().then(done, done);
    })
    .catch(e => pwdSheet(e.message));
}
function nickSave() {
  const n = document.getElementById('nick').value.trim();
  if (!n) return nickSheet('请输入昵称');
  const len = window.Intl && Intl.Segmenter ? [...new Intl.Segmenter('zh').segment(n)].length : [...n].length;
  if (len > 8) return nickSheet(`昵称最多 8 个字，现在是 ${len} 个`);
  W28.api('/api/account/profile', { method: 'POST', body: { nickname: n } })
    .then(r => {
      ME.profile = r.profile;
      closeSheet();
      render(true);
      toast('昵称已修改');
    })
    .catch(e => nickSheet(e.message));
}
ACT.nick = () => nickSheet();
ACT.nickok = nickSave;
ACT.pwd = () => pwdSheet();
ACT.pwdok = pwdSave;
ACT.users = () => W28Account.users();
ACT.favs = () => {
  S.condKind = 'fav';
  go('cond');
};
ACT.allinv = () => {
  ME.all = !ME.all;
  render(true);
};
ACT.geninv = () => {
  if (ME.busy) return;
  ME.busy = true;
  W28.api('/api/admin/invitations', { method: 'POST' })
    .then(r => {
      ME.newCode = r.code;
      toast('邀请码已生成');
      meLoad();
    })
    .catch(e => toast(e.message))
    .finally(() => {
      ME.busy = false;
      meDraw();
    });
};
ACT.copyinv = () => {
  const fail = () => toast('复制失败，请手动选中复制');
  if (navigator.clipboard) navigator.clipboard.writeText(ME.newCode).then(() => toast('邀请码已复制'), fail);
  else fail();
};
/* 作废：第一次点变成「确定作废？」，3 秒内再点一次才执行 */
CLICK.inv = v => {
  const id = +v;
  if (ME.sure != id) {
    ME.sure = id;
    setTimeout(() => {
      if (ME.sure == id) ME.sure = 0;
      meDraw();
    }, 3000);
    return render(true);
  }
  ME.sure = 0;
  W28.api('/api/admin/invitations/' + id, { method: 'DELETE' })
    .then(() => {
      ME.newCode = '';
      toast('邀请码已作废');
      meLoad();
    })
    .catch(e => {
      toast(e.message);
      meDraw();
    });
};

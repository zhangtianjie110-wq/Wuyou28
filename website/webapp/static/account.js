'use strict';
window.AccountCenter=(()=>{
  let active=null;
  function unmount(){if(!active)return;const view=active;active=null;view.alive=false;if(view.dialog.open)view.dialog.close();}
  const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const date=value=>new Date(value*1000).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false});
  const symbols={lock:'<rect x="5" y="10" width="14" height="11" rx="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3M12 14v3"/>',star:'<path d="m12 3 2.8 5.7 6.2.9-4.5 4.4 1.1 6.2-5.6-3-5.6 3 1.1-6.2L3 9.6l6.2-.9Z"/>',invite:'<rect x="3" y="5" width="18" height="14" rx="2"/><path d="m3 6 9 7 9-7"/>',users:'<circle cx="9" cy="8" r="3"/><path d="M3 21v-3a6 6 0 0 1 12 0v3M16 5a3 3 0 0 1 0 6M17 14a5 5 0 0 1 4 5v2"/>',edit:'<path d="m16 3 5 5M4 20l4-1L21 6l-4-4L4 15Z"/>',arrow:'<path d="m9 6 6 6-6 6"/>',logout:'<path d="M9 4H4v16h5m5-13 5 5-5 5M8 12h12"/>'};
  const icon=name=>`<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${symbols[name]}</svg>`;
  const entry=(symbol,title,value,view)=>`<button type="button" class="account-entry" data-account-view="${view}"><span class="account-entry-icon">${icon(symbol)}</span><span>${title}</span><small>${value}</small>${icon('arrow')}</button>`;
  function compressAvatar(bitmap){
    const canvas=document.createElement('canvas'),context=canvas.getContext('2d');
    const side=Math.min(bitmap.width,bitmap.height);
    // Bound the encoded payload too: textured images can stay large at a fixed resolution.
    for(const size of [256,192,128,96]){
      canvas.width=canvas.height=size;context.fillStyle='#fff';context.fillRect(0,0,size,size);
      context.drawImage(bitmap,(bitmap.width-side)/2,(bitmap.height-side)/2,side,side,0,0,size,size);
      for(const quality of [.88,.75,.6,.45]){
        const encoded=canvas.toDataURL('image/jpeg',quality);
        if(encoded.length<=12000)return encoded;
      }
    }
    throw new Error('图片压缩失败，请重新选择头像');
  }
  async function mount(host,{api,post,heading,panel,current,toast,onChange,initialAccount}){
    const {user,profile:storedProfile}=initialAccount??await api('/api/account');
    const profile={nickname:user.username,avatar_image:'',...storedProfile};
    const avatarMarkup=(data,preview=false)=>/^data:image\/(jpeg|png|webp);base64,/.test(data.avatar_image||'')?`<img src="${esc(data.avatar_image)}" alt="${preview?'头像预览':'个人头像'}">`:`<span aria-hidden="true">${esc(Array.from(data.nickname||user.username)[0].toUpperCase())}</span>`;
    const admin=user.role==='admin';
    const [users,invitations]=await Promise.all([admin?api('/api/admin/users'):{items:[]},admin?api('/api/admin/invitations'):{items:[]}]);
    if(!current())return;
    unmount();
    const passwordField=(id,label,placeholder,autocomplete,description='')=>`<div class="account-password-field"><label for="${id}">${label}</label><div class="account-password-input"><input id="${id}" type="password" autocomplete="${autocomplete}" placeholder="${placeholder}" required maxlength="256"${description?` aria-describedby="${description}"`:''}><button type="button" class="account-password-toggle" data-account-password-toggle="${id}" data-password-label="${label}" aria-controls="${id}" aria-label="显示${label}" aria-pressed="false"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><path d="M2 12s3.5-6 10-6 10 6 10 6-3.5 6-10 6S2 12 2 12Z"/><circle cx="12" cy="12" r="2.5"/><path class="account-password-eye-slash" d="m3 3 18 18"/></svg></button></div>${id==='account-new-password'?'<small id="account-password-help" class="muted">10～20个字符</small>':''}${id==='account-confirm-password'?'<p id="account-password-field-error" class="form-error" role="alert" hidden></p>':''}</div>`;
    const password=`<form id="account-password-form" class="account-password">${passwordField('account-current-password','当前密码','请输入当前密码','current-password')}${passwordField('account-new-password','新密码','请输入 10～20 个字符','new-password','account-password-help')}${passwordField('account-confirm-password','确认新密码','请再次输入新密码','new-password','account-password-field-error')}<p class="account-password-notice">修改成功后，需重新登录。</p><div class="account-password-actions"><button type="button" class="button account-password-cancel" data-account-close>取消</button><button type="submit" class="primary">确认修改</button></div></form>`;
    const inviteRows=items=>items.map(i=>`<tr><td data-label="编号">${i.id}</td><td data-label="生成时间">${date(i.created)}</td><td data-label="有效期至">${i.expires?date(i.expires):'已撤销'}</td><td data-label="状态">${i.used_by?'已使用 · '+esc(i.used_by):!i.expires?'已撤销':i.expires*1000<Date.now()?'已过期':'未使用'}</td><td data-label="操作">${!i.used_by&&i.expires*1000>Date.now()?`<button type="button" class="text-button" data-account-revoke="${i.id}">撤销</button>`:'—'}</td></tr>`).join('');
    const invitePanel=admin?panel('邀请码',`<div class="panel-body"><p class="account-invite-help">每个邀请码仅能注册一个账号，7天内有效。邀请码仅生成后显示，请及时复制保存。</p><div id="account-invite-code" class="account-invite-code" hidden><label class="sr-only" for="account-new-invite">新邀请码</label><input id="account-new-invite" readonly><button type="button" class="button" data-account-copy>复制</button></div><button type="button" class="primary" data-account-invite>生成邀请码</button></div><div class="table-wrap" role="region" aria-label="邀请码列表" tabindex="0"><table><thead><tr><th>编号</th><th>生成时间</th><th>有效期至</th><th>状态</th><th>操作</th></tr></thead><tbody id="account-invite-rows">${inviteRows(invitations.items)||'<tr><td colspan="5" class="muted">暂无邀请码</td></tr>'}</tbody></table></div>`):'';
    const userRows=()=>users.items.map(u=>`<tr><td data-label="账号">${esc(u.username)}</td><td data-label="角色">${u.role==='admin'?'管理员':'普通用户'}</td><td data-label="注册时间">${date(u.created)}</td><td data-label="状态">${u.disabled?'已禁用':'正常'}</td><td data-label="操作">${u.role==='admin'?'—':`<div class="column-actions"><button class="text-button" data-account-toggle="${u.id}" data-disabled="${u.disabled?'0':'1'}">${u.disabled?'启用':'禁用'}</button><button class="text-button" data-account-reset="${u.id}">重置密码</button></div>`}</td></tr>`).join('');
    const rows=userRows();
    const userPanel=admin?panel('用户管理',`<div class="table-wrap" role="region" aria-label="用户列表" tabindex="0"><table><thead><tr>${['账号','角色','注册时间','状态','操作'].map(h=>`<th>${h}</th>`).join('')}</tr></thead><tbody>${rows}</tbody></table></div><form id="account-reset-form" class="account-reset" hidden><h3 id="account-reset-title"></h3><div class="form-row"><label class="sr-only" for="account-reset-password">新密码</label><input id="account-reset-password" type="password" autocomplete="new-password" required maxlength="256" placeholder="10～20个字符的新密码"><button class="primary" type="submit">确认重置</button><button class="button" type="button" data-account-reset-cancel>取消</button></div></form>`):'';
    const membership=`<section class="account-membership" aria-labelledby="account-membership-title"><div class="account-membership-main"><span class="account-membership-icon" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none"><path d="m3 7 4.5 3L12 4l4.5 6L21 7l-2 11H5Z" fill="currentColor"/><path d="M6 21h12" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg></span><div class="account-membership-copy"><div class="account-membership-title"><h2 id="account-membership-title">VIP 会员</h2><span class="account-membership-state" data-vip-membership-status></span></div><p data-vip-membership-note></p><div class="account-membership-benefits"><span>条件中心</span><span>条件分析</span></div></div></div><a class="account-membership-action" href="#vip" data-vip-membership-action>开通会员</a></section>`;
    const home=`<div data-account-screen="home"><div class="account-profile-top"><div class="account-summary"><button type="button" class="account-avatar account-avatar-edit" data-account-view="profile" aria-label="修改头像和昵称"><span data-profile-avatar>${avatarMarkup(profile)}</span><span class="account-avatar-camera" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M8 5 6 8H3v12h18V8h-3l-2-3Z"/><circle cx="12" cy="13" r="4"/></svg></span></button><div class="account-profile-details"><div class="account-name"><strong data-profile-nickname>${esc(profile.nickname)}</strong><span class="vip-mark" aria-label="VIP会员"><img class="vip-crown" src="/static/vip-crown.svg?v=20261112-crown-1" width="62" height="22" alt="" aria-hidden="true"></span><button type="button" class="account-edit-profile" data-account-view="profile" aria-label="修改昵称" aria-haspopup="dialog">${icon('edit')}</button></div><p class="account-profile-meta"><span class="account-role${admin?'':' account-role-ordinary'}">${admin?'管理员':'普通用户'}</span><span>UID：${String(user.id).padStart(6,'0')}</span></p></div></div></div>${membership}<div class="account-entries">${entry('lock','账号安全','已设置密码','security')}${admin?entry('invite','邀请码管理','管理员','invitations')+entry('users','用户管理',users.items.length+' 个账号','users'):''}</div><div class="account-logout-wrap"><button type="button" class="account-logout" data-action="logout">${icon('logout')}退出登录</button></div></div>`;
    const profileForm=`<form id="account-profile-form" class="account-profile-form"><div class="account-edit-avatar" id="account-avatar-preview">${avatarMarkup(profile,true)}</div><div class="account-avatar-actions"><button type="button" class="button" data-profile-upload>更换头像</button><button type="button" class="text-button" data-profile-avatar-reset>恢复默认</button></div><input type="file" id="account-avatar-file" accept="image/jpeg,image/png,image/webp" hidden><p class="account-avatar-help">支持 JPG、PNG、WebP，图片不超过5MB</p><div class="account-nickname-field"><label for="account-nickname">昵称</label><input id="account-nickname" value="${esc(profile.nickname)}" required autocomplete="nickname" aria-describedby="account-nickname-help"><small id="account-nickname-help"><span>1～8个字</span><span id="account-nickname-count" class="account-nickname-count">${TextRules.count(profile.nickname)}/8</span></small></div><button type="submit" class="primary">保存修改</button></form>`;
    const screen=(name,content)=>`<div data-account-screen="${name}" hidden>${content}</div>`;
    const previousView=new URLSearchParams(location.hash.split('?')[1]||'').get('view')||'home';
    host.innerHTML=`<div class="account-center account-centered"><section class="account-unified">${home}</section><dialog id="account-dialog" class="account-dialog" aria-labelledby="account-dialog-title"><div class="account-dialog-head"><div class="account-dialog-heading"><span class="account-security-icon" aria-hidden="true">${icon('lock')}</span><div><h2 id="account-dialog-title"></h2><p class="account-security-subtitle">修改登录密码</p></div></div><button type="button" class="icon-button dialog-close" data-account-close aria-label="关闭弹窗">×</button></div><div class="account-dialog-body"><p id="account-error" class="account-error" role="alert" tabindex="-1" hidden></p>${screen('profile',profileForm)}${screen('security',password)}${admin?screen('invitations',invitePanel)+screen('users',userPanel):''}</div><div class="account-dialog-footer"><button type="button" class="primary" data-account-close>完成</button></div></dialog></div>`;
    VipIdentity.apply(host.querySelector('.account-unified'),user);
    const dialog=host.querySelector('#account-dialog'),view={dialog,alive:true,opener:null,profileDraft:{...profile},avatarVersion:0,avatarPending:false};active=view;
    // A failed refresh keeps this mounted view usable until its replacement commits.
    const live=()=>view.alive&&dialog.isConnected;
    void window.WuyouMiniApp?.mountAccount(host,{api,post,toast,current:live}).catch(()=>{});
    const titles={profile:'编辑资料',security:'账号安全',invitations:'邀请码管理',users:'用户管理'};
    host.querySelectorAll('[data-account-view]').forEach(button=>button.setAttribute('aria-haspopup','dialog'));
    const updateNicknameCount=()=>TextRules.update(host.querySelector('#account-nickname'));
    const resetForms=()=>{host.querySelector('#account-password-form').reset();host.querySelectorAll('[data-account-password-toggle]').forEach(button=>{host.querySelector('#'+button.dataset.accountPasswordToggle).type='password';button.setAttribute('aria-pressed','false');button.setAttribute('aria-label','显示'+button.dataset.passwordLabel);});host.querySelector('#account-password-field-error').hidden=true;host.querySelector('#account-confirm-password').removeAttribute('aria-invalid');const reset=host.querySelector('#account-reset-form');if(reset){reset.reset();reset.hidden=true;}view.avatarVersion++;view.avatarPending=false;view.profileDraft={...profile};host.querySelector('#account-nickname').value=profile.nickname;updateNicknameCount();host.querySelector('#account-avatar-file').value='';host.querySelector('#account-avatar-preview').innerHTML=avatarMarkup(profile,true);host.querySelector('#account-profile-form button[type="submit"]').disabled=false;};
    const showView=(name,opener)=>{
      if(name==='home'){dialog.close();return;}
      const target=dialog.querySelector(`[data-account-screen="${name}"]`);if(!target)return;
      if(opener)view.opener=opener;
      dialog.querySelectorAll('[data-account-screen]').forEach(el=>el.hidden=el!==target);
      resetForms();host.querySelector('#account-error').hidden=true;
      host.querySelector('#account-dialog-title').textContent=titles[name];dialog.dataset.view=name;
      history.replaceState(null,'',location.pathname+location.search+'#profile?view='+name);
      if(!dialog.open){
        view.scroll={x:window.scrollX,y:window.scrollY};
        dialog.showModal();
        window.scrollTo(view.scroll.x,view.scroll.y);
      }
      (target.querySelector('input:not([readonly]):not([type="file"])')||dialog.querySelector('[data-account-close]')).focus({preventScroll:true});
    };
    dialog.addEventListener('close',()=>{
      if(!live()||dialog.open)return;
      resetForms();host.querySelector('#account-error').hidden=true;
      history.replaceState(null,'',location.pathname+location.search+'#profile');
      if(view.opener?.isConnected)view.opener.focus({preventScroll:true});
      if(view.scroll)window.scrollTo(view.scroll.x,view.scroll.y);
    });
    dialog.addEventListener('click',event=>{if(event.target!==dialog)return;const r=dialog.getBoundingClientRect();if(event.clientX<r.left||event.clientX>r.right||event.clientY<r.top||event.clientY>r.bottom)dialog.close();});
    const error=host.querySelector('#account-error');
    async function busy(button,work){if(button.disabled)return;button.disabled=true;error.hidden=true;try{await work();}catch(e){if(!live())return;if(!dialog.open){toast(e.message);return;}error.hidden=false;error.textContent=e.message;error.scrollIntoView({block:'nearest'});error.focus();}finally{button.disabled=false;}}
    host.onclick=event=>{
      const button=event.target.closest('button');if(!button)return;
      if(button.hasAttribute('data-account-close')){dialog.close();return;}
      if(button.hasAttribute('data-account-password-toggle')){const input=host.querySelector('#'+button.dataset.accountPasswordToggle),visible=input.type==='password';input.type=visible?'text':'password';button.setAttribute('aria-pressed',String(visible));button.setAttribute('aria-label',(visible?'隐藏':'显示')+button.dataset.passwordLabel);return;}
      if(button.dataset.accountView){showView(button.dataset.accountView,button);return;}
      if(button.hasAttribute('data-profile-upload')){host.querySelector('#account-avatar-file').click();return;}
      if(button.hasAttribute('data-profile-avatar-reset')){view.avatarVersion++;view.avatarPending=false;view.profileDraft.avatar_image='';host.querySelector('#account-avatar-file').value='';host.querySelector('#account-avatar-preview').innerHTML=avatarMarkup({...view.profileDraft,nickname:host.querySelector('#account-nickname').value},true);host.querySelector('#account-profile-form button[type="submit"]').disabled=false;return;}
      if(button.hasAttribute('data-account-invite'))busy(button,async()=>{const invite=await post('/api/admin/invitations',{});if(!live())return;host.querySelector('#account-new-invite').value=invite.code;host.querySelector('#account-invite-code').hidden=false;const list=await api('/api/admin/invitations');if(!live())return;invitations.items=list.items;host.querySelector('#account-invite-rows').innerHTML=inviteRows(list.items);});
      if(button.hasAttribute('data-account-revoke'))busy(button,async()=>{await post('/api/admin/invitations/'+button.dataset.accountRevoke,{},'DELETE');const list=await api('/api/admin/invitations');if(!live())return;invitations.items=list.items;host.querySelector('#account-invite-rows').innerHTML=inviteRows(list.items);toast('邀请码已撤销');});
      if(button.hasAttribute('data-account-copy'))busy(button,async()=>{const input=host.querySelector('#account-new-invite');try{await navigator.clipboard.writeText(input.value);toast('邀请码已复制');}catch(e){input.focus();input.select();toast('请复制选中的邀请码');}});
      if(button.hasAttribute('data-account-toggle'))busy(button,async()=>{const identity=button.dataset.accountToggle,disabled=button.dataset.disabled==='1';await post('/api/admin/users/'+identity,{disabled},'PATCH');const list=await api('/api/admin/users');if(!live())return;users.items=list.items;host.querySelector('[data-account-screen="users"] tbody').innerHTML=userRows();host.querySelector(`[data-account-toggle="${identity}"]`)?.focus({preventScroll:true});toast(disabled?'账号已禁用':'账号已启用');});
      if(button.hasAttribute('data-account-reset')){const form=host.querySelector('#account-reset-form');form.dataset.userId=button.dataset.accountReset;form.reset();form.hidden=false;host.querySelector('#account-reset-title').textContent='重置密码 · '+users.items.find(u=>String(u.id)===button.dataset.accountReset).username;host.querySelector('#account-reset-password').focus();}
      if(button.hasAttribute('data-account-reset-cancel')){host.querySelector('#account-reset-form').reset();host.querySelector('#account-reset-form').hidden=true;}
    };
    host.oninput=event=>{if(event.target.id==='account-nickname')updateNicknameCount();if(event.target.closest('#account-password-form')){host.querySelector('#account-password-field-error').hidden=true;host.querySelector('#account-confirm-password').removeAttribute('aria-invalid');}if(event.target.id==='account-nickname'&&!view.profileDraft.avatar_image)host.querySelector('#account-avatar-preview').innerHTML=avatarMarkup({...view.profileDraft,nickname:event.target.value},true);};
    host.onchange=async event=>{
      if(event.target.id!=='account-avatar-file')return;
      const file=event.target.files?.[0];if(!file)return;
      const version=++view.avatarVersion,save=host.querySelector('#account-profile-form button[type="submit"]');
      view.avatarPending=true;save.disabled=true;error.hidden=true;
      let bitmap;
      try{
        if(file.size>5*1024*1024)throw new Error('请选择不超过5MB的头像图片');
        if(!['image/jpeg','image/png','image/webp'].includes(file.type))throw new Error('请选择 JPG、PNG 或 WebP 图片');
        bitmap=await createImageBitmap(file);
        if(!live()||version!==view.avatarVersion)return;
        view.profileDraft.avatar_image=compressAvatar(bitmap);
        host.querySelector('#account-avatar-preview').innerHTML=avatarMarkup(view.profileDraft,true);
      }catch(e){if(live()&&version===view.avatarVersion){error.hidden=false;error.textContent=e.message.startsWith('请选择')||e.message.startsWith('图片压缩')?e.message:'图片无法读取，请重新选择';error.focus();}}
      finally{bitmap?.close();if(live()&&version===view.avatarVersion){view.avatarPending=false;save.disabled=false;}}
    };
    host.onsubmit=event=>{
      const form=event.target;if(!['account-profile-form','account-password-form','account-reset-form'].includes(form.id))return;
      event.preventDefault();event.stopPropagation();
      if(form.id==='account-profile-form'&&view.avatarPending)return;
      busy(form.querySelector('button[type="submit"]'),async()=>{
        if(form.id==='account-profile-form'){
          const nickname=host.querySelector('#account-nickname').value.trim();
          if(!nickname)throw new Error('请输入昵称');
          const body={nickname};if(view.profileDraft.avatar_image!==profile.avatar_image)body.avatar_image=view.profileDraft.avatar_image;
          const saved=await post('/api/account/profile',body);if(!live())return;
          Object.assign(profile,saved.profile);host.querySelector('[data-profile-nickname]').textContent=profile.nickname;host.querySelector('[data-profile-avatar]').innerHTML=avatarMarkup(profile);
          window.dispatchEvent(new CustomEvent('account-profile-updated',{detail:profile}));
          if(dialog.open&&dialog.dataset.view==='profile')dialog.close();toast('个人资料已保存');
        }
        else if(form.id==='account-reset-form'){await post('/api/admin/users/'+form.dataset.userId+'/password',{password:host.querySelector('#account-reset-password').value});form.reset();form.hidden=true;toast('密码已重置，该账号需重新登录');}
        else{const password=host.querySelector('#account-new-password').value;if(password!==host.querySelector('#account-confirm-password').value){const confirm=host.querySelector('#account-confirm-password'),inline=host.querySelector('#account-password-field-error');inline.textContent='两次新密码不一致';inline.hidden=false;confirm.setAttribute('aria-invalid','true');confirm.focus();return;}await post('/api/settings/password',{current_password:host.querySelector('#account-current-password').value,new_password:password});form.reset();toast('密码已修改，请重新登录');window.dispatchEvent(new Event('account-password-changed'));}
      });
    };
    if(previousView!=='home'){if(Object.hasOwn(titles,previousView))showView(previousView);else history.replaceState(null,'',location.pathname+location.search+'#profile');}
  }
  return {mount,unmount};
})();

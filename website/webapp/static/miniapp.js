'use strict';
window.WuyouMiniApp = (() => {
  const entry = document.documentElement.hasAttribute('data-miniapp');
  let tg = null, signedOut = false;
  let config = null, configRequest = null, configLoaded = false;
  function loadConfig(retry = false) {
    if (!entry) return Promise.resolve(null);
    if (configRequest) return configRequest;
    if (configLoaded && !retry) return Promise.resolve(config);
    configRequest = WebsiteNetwork.requestJSON('/api/miniapp/config', {cache:'no-store'}, 4000)
      .then(({response, result}) => {
        if (!response.ok || typeof result?.enabled !== 'boolean') return null;
        config = result;
        return result;
      }).catch(() => null).finally(() => {configLoaded = true; configRequest = null;});
    return configRequest;
  }
  let notifyReady = () => {};
  const sdk = entry ? new Promise(resolve => {
    const script = document.createElement('script');
    script.src = 'https://telegram.org/js/telegram-web-app.js';
    script.onload = () => resolve(window.Telegram?.WebApp || null);
    script.onerror = () => resolve(null);
    document.head.append(script);
  }).then(app => {
    // SDK presence in an ordinary browser is not authenticated Telegram context.
    if (!app?.initData) return null;
    tg = app;
    if (location.hash.startsWith('#tgWebApp')) {
      history.replaceState(null, '', location.pathname + location.search + '#trends');
    }
    tg.ready(); tg.expand();
    const refreshViewport = () => {
      window.dispatchEvent(new Event('resize'));
      if (window.parent !== window) window.parent.dispatchEvent(new Event('resize'));
    };
    if (typeof tg.onEvent === 'function') {
      for (const event of ['viewportChanged', 'safeAreaChanged', 'contentSafeAreaChanged']) {
        tg.onEvent(event, refreshViewport);
      }
    }
    if (tg.isVersionAtLeast('6.1')) {
      tg.setHeaderColor('#e9e5dc'); tg.setBackgroundColor('#e9e5dc');
    }
    if (tg.isVersionAtLeast('7.10')) tg.setBottomBarColor('#e9e5dc');
    const routes = [];
    let previous = location.hash || '#trends', returning = false;
    const layerDocument=()=>{
      if(document.querySelector('dialog[open]'))return document;
      return document.querySelector('.combination-frame:not(.combination-frame-preload)')?.contentDocument||document;
    };
    const syncBack = () => {
      if (layerDocument().querySelector('dialog[open]') || !['', '#trends'].includes(location.hash)) tg.BackButton.show();
      else tg.BackButton.hide();
    };
    tg.BackButton.onClick(() => {
      const owner=layerDocument();
      if(!owner.dispatchEvent(new CustomEvent('wuyou-dismiss-overlay',{cancelable:true}))){syncBack();return;}
      const dialog = [...owner.querySelectorAll('dialog[open]')].at(-1);
      if (dialog) {
        if (dialog.dispatchEvent(new owner.defaultView.Event('cancel', {cancelable:true}))) dialog.close();
      } else {
        returning = true;
        const target = routes.pop() || '#trends';
        if (location.hash === target) returning = false;
        else location.hash = target;
      }
      syncBack();
    });
    window.addEventListener('hashchange', () => {
      if (!returning && previous !== location.hash) routes.push(previous);
      returning = false; previous = location.hash; syncBack();
    });
    const observer = new MutationObserver(syncBack);
    observer.observe(document.body, {subtree:true, attributes:true, attributeFilter:['open']});
    syncBack();
    notifyReady(tg);
    return tg;
  }) : Promise.resolve(null);
  const ready = Promise.race([sdk, new Promise(resolve => setTimeout(() => resolve(null), 6000))]);

  async function resume(interactive = false) {
    if (signedOut && !interactive) return null;
    const [initial, settings] = await Promise.all([ready, loadConfig(interactive)]);
    const app = tg || initial;
    if (interactive && app && !settings) throw Error('小程序配置暂时无法读取，请重试 Telegram 登录');
    if (!app || !settings?.enabled || (signedOut && !interactive)) return null;
    const controller = new AbortController(), timer = setTimeout(() => controller.abort(), 8000);
    try {
      const {response, result} = await WebsiteNetwork.requestJSON('/api/miniapp/auth', {
        method:'POST', credentials:'same-origin', cache:'no-store', signal:controller.signal,
        headers:{'Content-Type':'application/json', 'X-Wuyou-Miniapp':'1'},
        body:JSON.stringify({init_data:app.initData, interactive})
      }, 8000);
      if (!response.ok) {
        if (interactive) throw Error(result.detail || 'Telegram 登录失败');
        return null;
      }
      // A Telegram Web browser may reject third-party cookies. Verify persistence
      // before showing account data; never pretend a rejected cookie signed in.
      const {response:check, result:session} = await WebsiteNetwork.requestJSON('/api/session', {credentials:'same-origin', cache:'no-store',
        headers:{'X-Wuyou-Miniapp':'1'}, signal:controller.signal}, 8000);
      if (!check.ok) throw Error('当前浏览器未允许小程序登录，请在 Telegram 手机客户端打开');
      if (session.user?.id !== result.user?.id) throw Error('登录状态不一致，请关闭后重新打开');
      signedOut = false;
      return session;
    } finally {clearTimeout(timer);}
  }

  async function mountAccount(host, {api, post, toast, current}) {
    const status = await api('/api/account/miniapp');
    if (!current() || !status.enabled) return;
    const entries = host.querySelector('.account-entries');
    if (!entries) return;
    const button = document.createElement('button');
    button.type = 'button'; button.className = 'account-entry';
    button.setAttribute('aria-haspopup', 'dialog');
    // All identity text is assigned through textContent, including Telegram IDs.
    button.innerHTML = '<span class="account-entry-icon" aria-hidden="true">↗</span><span>Telegram 小程序</span><small></small><span aria-hidden="true">›</span>';
    const label = button.querySelector('small');
    label.textContent = status.requires_rebind ? '需要重新绑定' : status.linked ? '已绑定' : '未绑定';
    entries.append(button);
    const dialog = document.createElement('dialog');
    dialog.className = 'miniapp-dialog'; dialog.setAttribute('aria-labelledby','miniapp-bind-title');
    dialog.innerHTML = '<form><div class="miniapp-dialog-heading"><h2 id="miniapp-bind-title">Telegram 小程序</h2><button type="button" class="icon-button" data-miniapp-close aria-label="关闭">×</button></div><p data-miniapp-status></p><a data-miniapp-open target="_blank" rel="noopener noreferrer">在 Telegram 中打开</a><label for="miniapp-password">当前网站密码</label><input id="miniapp-password" type="password" autocomplete="current-password" required maxlength="256"><p class="form-error" role="alert" tabindex="-1" data-miniapp-error></p><button type="submit" class="primary" data-miniapp-save></button></form>';
    host.append(dialog);
    const form = dialog.querySelector('form'), input = dialog.querySelector('input');
    const save = dialog.querySelector('[data-miniapp-save]'), error = dialog.querySelector('[data-miniapp-error]');
    const open = dialog.querySelector('[data-miniapp-open]');
    open.href = 'https://t.me/' + encodeURIComponent(status.bot_username);
    const unlink = status.linked && !status.requires_rebind;
    save.textContent = unlink ? '确认解除绑定' : '确认绑定';
    let app = tg || await ready;
    if (!current() || !button.isConnected) return;
    const canBind = !!app?.initData;
    dialog.querySelector('[data-miniapp-status]').textContent = status.requires_rebind
      ? '网站密码已修改，请重新验证绑定。'
      : status.linked ? '已绑定 Telegram ID：' + status.telegram_id
      : canBind ? '绑定后，可使用当前 Telegram 身份登录此网站账号。' : '请从 Telegram 小程序打开，再登录此网站账号完成绑定。';
    save.hidden = input.hidden = !unlink && !canBind;
    dialog.querySelector('label').hidden = input.hidden;
    input.required = !input.hidden;
    sdk.then(late => {
      if (!late || app || !current() || !button.isConnected) return;
      app = late;
      if (!unlink) {
        if (!status.requires_rebind) dialog.querySelector('[data-miniapp-status]').textContent = '绑定后，可使用当前 Telegram 身份登录此网站账号。';
        save.hidden = input.hidden = dialog.querySelector('label').hidden = false;
        input.required = true;
      }
    });
    button.addEventListener('click', () => {
      form.reset(); error.textContent = ''; dialog.showModal();
      (input.hidden ? open : input).focus({preventScroll:true});
    });
    dialog.querySelector('[data-miniapp-close]').addEventListener('click', () => dialog.close());
    dialog.addEventListener('close', () => {form.reset(); if (button.isConnected) button.focus({preventScroll:true});});
    form.addEventListener('submit', async event => {
      event.preventDefault(); event.stopPropagation();
      if (save.disabled) return;
      save.disabled = true; error.textContent = '';
      try {
        const body = {password:input.value};
        if (!unlink) body.init_data = app.initData;
        await post('/api/account/miniapp', body, unlink ? 'DELETE' : 'POST');
        if (!current() || !dialog.isConnected) return;
        dialog.close();
        toast(unlink ? 'Telegram 绑定已解除' : 'Telegram 小程序已绑定');
        // Re-read sessions after unlink, which revokes Mini App login sessions.
        location.reload();
      } catch (e) {
        if (dialog.isConnected) {error.textContent = e.message; error.focus();}
      } finally {input.value = ''; save.disabled = false;}
    });
  }

  if (entry) {
    const button = document.createElement('button');
    button.type = 'button'; button.className = 'button miniapp-login';
    button.textContent = 'Telegram 登录'; button.hidden = true;
    const error = document.createElement('p');
    error.className = 'form-error'; error.setAttribute('role','alert'); error.tabIndex = -1;
    const form = document.querySelector('#login-form');
    form?.append(button, error);
    Promise.all([ready, loadConfig()]).then(([app, settings]) => {
      // A failed config read must leave an explicit retry available.
      button.hidden = !app || settings?.enabled === false;
    });
    notifyReady = app => loadConfig().then(settings => {button.hidden = !app || settings?.enabled === false;});
    if (tg) notifyReady(tg);
    button.addEventListener('click', async () => {
      button.disabled = true; error.textContent = '';
      try {
        const session = await resume(true);
        if (session) {history.replaceState(null, '', location.pathname + location.search + '#trends'); location.reload();}
        else throw Error('请在 Telegram 中打开小程序后重试');
      } catch (e) {error.textContent = e.message; error.focus();}
      finally {button.disabled = false;}
    });
  }
  return {entry, resume, mountAccount, signedOut:() => {signedOut = true;}};
})();

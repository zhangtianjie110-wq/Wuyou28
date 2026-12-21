/* 按屏幕宽度载入电脑版或手机版（两版页面结构不同，跨过 760px 时整页重新载入） */
'use strict';
(() => {
  const me = document.currentScript, query = matchMedia('(max-width: 760px)'), mobile = query.matches;
  try { document.documentElement.classList.toggle('dark', !!localStorage.getItem('wy28dark')) } catch (e) { /* 无痕模式 */ }
  const script = document.createElement('script');
  script.src = mobile ? me.dataset.mobile : me.dataset.desktop;
  document.body.appendChild(script);
  query.addEventListener('change', e => { if (e.matches !== mobile) location.reload() });
})();

/* 消息页 */
'use strict';
/* ========== 消息页 ==========
   收藏开奖：收藏的组合开出。消息存在账号上，电脑和手机看到的是同一份；打开消息页就算已读，删除也两边一起删。
   系统通知：服务器还没有通知接口，先显示空状态。 */
const MSV = d =>
  `<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${d}</svg>`;
const MIC = {
  bell: MSV('<path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9"/><path d="M10.3 21a1.94 1.94 0 0 0 3.4 0"/>'),
  trash: MSV('<path d="M4 7h16M10 11v6M14 11v6M6 7l1 12a2 2 0 0 0 2 2h6a2 2 0 0 0 2-2l1-12M9 7V4h6v3"/>'),
  chev: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="m9 6 6 6-6 6"/></svg>',
};
const favCap = k =>
  k[0] == 't'
    ? `尾${pad(+k.slice(1))}`
    : k
        .split('-')
        .map(x => pad(+x))
        .join(' ');
const favKind = k => (k[0] == 't' ? '尾数' : ['', '一串', '二串', '三串'][k.split('-').length]);
const MEMPTY = t =>
  `<section class="glass" style="padding:80px 20px;text-align:center"><div style="display:inline-flex;width:64px;height:64px;border-radius:20px;align-items:center;justify-content:center;background:var(--kbd);color:var(--faint)">${MIC.bell}</div><div class="cap" style="margin-top:16px;font-size:14px">${t}</div></section>`;
function favTier(k) {
  if (k[0] == 't') {
    const c = TAILS[+k.slice(1)];
    return c ? tierM(c.m) : 0;
  }
  if (!k.includes('-')) {
    const x = MISS[+k];
    return x ? tierP(x.p) : 0;
  }
  const c = W28.condition(k);
  return c ? tierM(c.m) : 0;
}
/* 看着「收藏开奖」时，新来的也算已读，铃铛不亮红点；这次打开时还没读的，行首留着小红点 */
function msgRead() {
  if (S.msgKind == 'sys' || document.hidden) return;
  const ids = W28.msgs.filter(m => !m.read).map(m => m.id);
  if (!ids.length) return;
  for (const m of W28.msgs) m.read = true;
  for (const id of ids) S.msgNew.add(id);
  W28.messages('read', { ids }).catch(() => {}); // 没有成功时，下次取回来还是未读，再标一次
}
const mfmt = s => {
  if (!s) return '…';
  const [d, t] = s.split(' '),
    hm = t.slice(0, 5);
  if (d == W28.beijingDay(0)) return hm;
  const [, m, dd] = d.split('-');
  return +m + '月' + +dd + '日 ' + hm;
};
function pageMsg() {
  const sys = S.msgKind == 'sys',
    all = sys ? [] : W28.msgs;
  const top = `<div class="toolbar glass bar1" style="display:grid;grid-template-columns:1fr auto 1fr"><span></span><div class="pills glass"><button data-mk="fav" class="${sys ? '' : 'on'}">收藏开奖</button><button data-mk="sys" class="${sys ? 'on' : ''}">系统通知</button></div><span style="display:flex;justify-content:flex-end"><button class="btn glass" data-act="delall" ${all.length ? '' : 'style="opacity:.45;pointer-events:none"'}>${MIC.trash}全部删除</button></span></div>`;
  if (sys) return `<div class="wrap">${top}${MEMPTY('没有系统通知')}</div>`;
  if (!all.length)
    return `<div class="wrap">${top}${MEMPTY(S.fav.length ? '没有消息。收藏的号码开出时会在这里提醒' : '还没有收藏。在分析页点「收藏」，开出时会在这里提醒')}</div>`;
  const N = Math.ceil(all.length / 20),
    P = Math.min(S.mpg || 1, N),
    L = all.slice((P - 1) * 20, P * 20);
  const want = L.map(m => m.issue).filter(i => !W28.timeOf(i));
  if (want.length)
    needTimes(
      'msg',
      want,
      () => S.page == 'msg' && want.some(i => !W28.timeOf(i)),
      () => {
        if (S.page == 'msg') render(true);
      },
    );
  return `<div class="wrap">${top}<section class="glass" style="padding:6px 0">${L.map(m => `<div class="mrow" data-cond="${m.key}" style="cursor:pointer">${S.msgNew.has(m.id) ? '<i class="mdot"></i>' : ''}<span class="key s mcap t${favTier(m.key)}">${favCap(m.key)}</span><div style="flex:1;min-width:0"><div class="mt">收藏的${favKind(m.key)}开出了</div><div class="md">第 ${m.issue} 期</div></div><span class="mtm">${mfmt(W28.timeOf(m.issue))}</span></div>`).join('')}</section>${N > 1 ? pager(N, P, 'm') : ''}</div>`;
}
const hasNews = () => W28.msgs.some(m => !m.read);
CLICK.mk = v => {
  Object.assign(S, { msgKind: v, mpg: 1 });
  render(true);
};
ACT.delall = () => {
  S.mpg = 1;
  if (!W28.msgs.length) return;
  W28.messages('delete', { through: W28.msgs[0].issue }).then(
    () => toast('已全部删除'),
    e => toast('没有删除成功：' + e.message),
  );
};

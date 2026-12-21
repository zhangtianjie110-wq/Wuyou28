const { chromium, devices } = require('playwright');
(async () => {
  const b = await chromium.launch();
  const pinned = new Date('2026-11-13T19:05:00+08:00');
  for (const [name, opts] of [['desktop', { viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 }], ['mobile', devices['iPhone 13']]]) {
    const ctx = await b.newContext({ ...opts, timezoneId: 'Asia/Shanghai', locale: 'zh-CN' });
    await ctx.clock.install({ time: pinned });
    const p = await ctx.newPage();
    const errs = []; p.on('pageerror', e => errs.push(e.message));
    await p.goto('http://127.0.0.1:8799/web/', { waitUntil: 'load' });
    await p.waitForSelector('#auform', { timeout: 15000 });
    await p.waitForSelector('.capt img', { timeout: 15000 });
    await p.fill('#au-user', 'admin'); await p.fill('#au-pw', 'Admin-Local-2026'); await p.fill('#au-cap', '8');
    await p.click('.cta');
    await p.waitForSelector('#dcard', { timeout: 90000 });
    await p.clock.runFor(5000);
    await p.waitForTimeout(3000);
    await p.screenshot({ path: `/tmp/shots/maint_${name}.png` });
    const text = await p.evaluate(() => document.body.innerText);
    console.log(name, 'errors', errs.length, errs.slice(0,2), '维护' , text.includes('维护'), JSON.stringify(text.slice(0, 200)));
    await ctx.close();
  }
  await b.close();
})();

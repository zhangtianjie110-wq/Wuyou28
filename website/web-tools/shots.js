// 本地走一遍：登录 → 首页 → 遗漏 → 条件 → 分析，截图并收集控制台报错
const { chromium } = require('playwright');
const base = process.env.BASE || 'http://127.0.0.1:8787/web/';
const out = process.env.OUT || '/root/shots';
(async () => {
  const browser = await chromium.launch();
  for (const [name, opts] of [['电脑', { viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 }],
                              ['手机', { viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true }]]) {
    if (process.env.ONLY && process.env.ONLY !== name) continue;
    const ctx = await browser.newContext(opts);
    const page = await ctx.newPage();
    const errors = [];
    page.on('console', m => { if (m.type() === 'error' || m.type() === 'warning') errors.push(m.text()) });
    page.on('pageerror', e => errors.push('pageerror: ' + e.message));
    const t0 = Date.now();
    await page.goto(base);
    await page.waitForSelector('#auform', { timeout: 15000 });
    await page.waitForSelector('.capt img', { timeout: 15000 });
    await page.screenshot({ path: `${out}/${name}_0_登录.png` });
    await page.fill('#au-user', 'admin');
    await page.fill('#au-pw', 'Admin-Local-2026');
    await page.fill('#au-cap', '8');
    await page.click('.cta');
    await page.waitForSelector('#dcard', { timeout: 60000 });
    console.log(name, 'home ready in', Date.now() - t0, 'ms');
    await page.waitForTimeout(1500);
    await page.screenshot({ path: `${out}/${name}_1_首页.png` });
    for (const [hash, label] of [['miss', '2_遗漏'], ['cond', '3_条件'], ['ana', '4_分析']]) {
      const t = Date.now();
      await page.evaluate(h => location.hash = h, hash);
      await page.waitForTimeout(1200);
      console.log(name, hash, Date.now() - t, 'ms');
      await page.screenshot({ path: `${out}/${name}_${label}.png` });
    }
    console.log(name, 'errors:', JSON.stringify(errors, null, 1));
    await ctx.close();
  }
  await browser.close();
})();

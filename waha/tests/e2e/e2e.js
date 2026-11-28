// اختبار شامل للواجهة في المتصفح (iPhone + iPad). شغّل أولاً: python tests/e2e/serve_fake_ai.py 8765
const { chromium, devices } = require('playwright');
const fs = require('fs');
const OUT = process.env.SHOTS || 'shots';
fs.mkdirSync(OUT, { recursive: true });

(async () => {
  const b = await chromium.launch();
  const ctx = await b.newContext({ ...devices['iPhone 13'], locale: 'ar-EG' });
  const p = await ctx.newPage();
  const errors = [];
  p.on('pageerror', (e) => errors.push('pageerror: ' + e.message));
  p.on('console', (m) => { if (m.type() === 'error' && !m.text().includes('fonts.g') && !m.text().includes('INTERNET_DISCONNECTED')) errors.push('console: ' + m.text()); });
  const base = 'http://127.0.0.1:8765';

  await p.goto(base + '/');
  await p.fill('[name=username]', 'owner');
  await p.fill('[name=password]', 'secret-pass');
  await p.fill('[name=password2]', 'secret-pass');
  await p.fill('[name=pin]', '1234');
  await p.screenshot({ path: OUT + '/01-setup.png' });
  await p.click('button.btn.gold');
  await p.waitForSelector('#chat-form');
  await p.screenshot({ path: OUT + '/02-chat.png' });

  // المحادثة: اقتراح ثم موافقة
  await p.fill('#msg', 'المطبخ صرف 1500 لحمة و800 فراخ و450 أرز');
  await p.click('#send');
  await p.waitForSelector('.proposal');
  await p.screenshot({ path: OUT + '/03-proposal.png' });
  await p.click('.proposal [data-act=ok]');
  await p.waitForSelector('.proposal.st-confirmed');
  console.log('chat confirm ok');

  // تسجيل يدوي مع فرق بين الإجمالي والأصناف
  await p.goto(base + '/#/record');
  await p.waitForSelector('#tx-form');
  await p.selectOption('#f-dept', 'market');
  await p.selectOption('#f-kind', 'expense');
  await p.fill('.item-row .i-name', 'أكياس');
  await p.fill('.item-row .i-qty', '10');
  await p.fill('.item-row .i-price', '5');
  await p.fill('#f-total', '60');
  await p.waitForSelector('#mismatch:not([hidden])');
  await p.screenshot({ path: OUT + '/04-record-mismatch.png', fullPage: true });
  await p.fill('#f-diffnote', 'شريط لاصق 10');
  await p.click('#save-btn');
  await p.waitForSelector('.toast-success');
  console.log('manual record ok');

  // بدون إنترنت: الحفظ على الجهاز ثم المزامنة
  await ctx.setOffline(true);
  await p.selectOption('#f-dept', 'bathroom');
  await p.selectOption('#f-kind', 'revenue');
  await p.fill('#f-total', '300');
  await p.click('#save-btn');
  await p.waitForSelector('.toast-warn');
  console.log('offline queued:', await p.textContent('#outbox-badge'));
  await ctx.setOffline(false);
  await p.evaluate(() => window.dispatchEvent(new Event('online')));
  await p.waitForFunction(() => document.querySelector('#outbox-badge').hidden === true, null, { timeout: 15000 });
  console.log('synced ok');

  for (const r of ['dashboard', 'transactions', 'shifts', 'inventory', 'workers', 'reports', 'search', 'audit', 'settings']) {
    await p.goto(base + '/#/' + r);
    await p.waitForTimeout(900);
    const txt = await p.textContent('#view');
    if (/undefined|NaN|\[object/.test(txt)) errors.push(r + ': suspicious text');
    await p.screenshot({ path: OUT + `/10-${r}.png`, fullPage: true });
  }
  await p.goto(base + '/#/reports/daily');
  await p.waitForSelector('#rep-out .card');
  console.log('report shows 2,750:', (await p.textContent('#rep-out')).includes('2,750'));
  console.log('report shows 300 bathroom (synced):', (await p.textContent('#rep-out')).includes('300'));

  const t = await b.newContext({ ...devices['iPad Pro 11'], locale: 'ar-EG' });
  const tp = await t.newPage();
  tp.on('pageerror', (e) => errors.push('tablet pageerror: ' + e.message));
  const tok = await p.evaluate(() => localStorage.getItem('waha_token'));
  await tp.addInitScript((t) => localStorage.setItem('waha_token', t), tok);
  await tp.goto(base + '/#/dashboard');
  await tp.waitForTimeout(1200);
  await tp.screenshot({ path: OUT + '/20-tablet-dashboard.png' });
  console.log('ERRORS:', JSON.stringify(errors, null, 1));
  await b.close();
  process.exit(errors.length ? 1 : 0);
})().catch((e) => { console.error('FAIL', e); process.exit(1); });

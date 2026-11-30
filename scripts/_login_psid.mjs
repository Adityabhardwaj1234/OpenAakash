import { chromium } from 'playwright';
const b = await chromium.launch({ headless: true });
const ctx = await b.newContext({ locale:'en-IN' });
const p = await ctx.newPage();
p.on('request', r => { if (/user\/session/.test(r.url())) { console.log('REQ hdrs', JSON.stringify(r.headers())); console.log('BODY', r.postData()); } });
p.on('response', async r => { if (/user\/session/.test(r.url())) console.log('RESP', r.status(), (await r.text()).slice(0,200)); });
await p.goto('https://www.aakash.ac.in/lms/login/', { waitUntil:'networkidle' });
// switch to PSID mode
const psidBtn = p.locator('button', { hasText: 'PSID' }).first();
if (await psidBtn.count()) { await psidBtn.click(); await p.waitForTimeout(1200); }
const attrs = await p.evaluate(()=>{ const i=document.querySelector('#psid_or_mobile'); return i? {maxlength:i.getAttribute('maxlength'), type:i.type, placeholder:i.placeholder}:null; });
console.log('input attrs', JSON.stringify(attrs));
await p.fill('#psid_or_mobile', '00014243774');
console.log('typed value:', await p.inputValue('#psid_or_mobile'));
await p.fill('#password', 'Ad@170712');
await p.click('button[type=submit]');
await p.waitForTimeout(9000);
console.log('URL', p.url());
await b.close();

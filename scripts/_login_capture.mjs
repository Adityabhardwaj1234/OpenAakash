import { chromium } from 'playwright';
import fs from 'node:fs';
const b = await chromium.launch();
const ctx = await b.newContext({ locale:'en-IN' });
const p = await ctx.newPage();
p.on('request', r => {
  if (/user\/session/.test(r.url())) {
    console.log('REQ', r.method(), r.url());
    console.log('HEADERS', JSON.stringify(r.headers(), null, 1));
    console.log('BODY', r.postData());
  }
});
p.on('response', async r => {
  if (/user\/session/.test(r.url())) {
    console.log('RESP', r.status(), (await r.text()).slice(0, 300));
    const ck = (await ctx.cookies()).filter(c=>/aakash/.test(c.domain));
    fs.writeFileSync('.live.json', JSON.stringify(ck));
  }
});
const env = fs.readFileSync('.env','utf8');
const id = /PSID\s*=\s*(\S+)/.exec(env)?.[1];
const pw = /PASSWORD\s*=\s*(\S+)/.exec(env)?.[1];
await p.goto('https://www.aakash.ac.in/lms/login/', { waitUntil:'networkidle' });
await p.fill('#psid_or_mobile', '9015943385');
await p.fill('#password', pw);
await p.click('button[type=submit]');
await p.waitForTimeout(9000);
console.log('URL after:', p.url());
await b.close();

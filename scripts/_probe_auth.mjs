import { openSession, LMS } from './lib/session.mjs';
const { ctx, page, close } = await openSession({ headless: true });
let tok=null; page.on('request', r=>{const h=r.headers(); if(h['access-token']) tok=h['access-token'];});
await page.goto(`${LMS}/lms/student/home/`, { waitUntil:'domcontentloaded' });
await page.waitForTimeout(6000);
console.log('token', tok?.slice(0,8), 'url', page.url());
const res = await page.evaluate(async (t) => {
  const url='https://session-service.aakash.ac.in/prod/sess/api/v1/user/';
  const out={};
  for (const [label, init] of [
    ['creds+noheader', {credentials:'include'}],
    ['header+creds', {credentials:'include', headers:{'access-token':t,'x-client-id':'a6fbf1d2-27c3-46e1-b149-0380e506b763'}}],
    ['header+nocreds', {credentials:'omit', headers:{'access-token':t,'x-client-id':'a6fbf1d2-27c3-46e1-b149-0380e506b763'}}],
  ]) {
    try { const r = await fetch(url, init); out[label]=r.status+':'+(await r.text()).slice(0,60); } catch(e){ out[label]='ERR '+e.message; }
  }
  return out;
}, tok);
console.log(JSON.stringify(res, null, 1));
await close();

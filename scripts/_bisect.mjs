import { chromium } from 'playwright';
const b = await chromium.launch();
const ctx = await b.newContext({ locale:'en-IN' });
const p = await ctx.newPage();
await p.goto('https://www.aakash.ac.in/lms/login/', { waitUntil:'networkidle' });
const url = 'https://session-service.aakash.ac.in/prod/sess/api/v2/user/session/';
const body = JSON.stringify({ psid_or_mobile:'00014243774', password:'Ad@170712', profile:'student' });
const cases = {
  bare: {},
  withOrigin: { Origin:'https://www.aakash.ac.in' },
  withSecFetch: { 'sec-fetch-dest':'empty', 'sec-fetch-mode':'cors', 'sec-fetch-site':'same-site' },
  withAccept: { Accept:'application/json, text/plain, */*' },
  all: { Origin:'https://www.aakash.ac.in', 'sec-fetch-dest':'empty', 'sec-fetch-mode':'cors', 'sec-fetch-site':'same-site', Accept:'application/json, text/plain, */*' },
};
const out = await p.evaluate(async ({url, body, cases}) => {
  const res = {};
  for (const [name, extra] of Object.entries(cases)) {
    const r = await fetch(url, { method:'POST', headers:{ 'content-type':'application/json', 'x-client-id':'a6fbf1d2-27c3-46e1-b149-0380e506b763', ...extra }, body });
    res[name] = r.status; await new Promise(s=>setTimeout(s,800));
  }
  return res;
}, { url, body, cases });
console.log(JSON.stringify(out, null, 1));
await b.close();

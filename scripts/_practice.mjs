import { openSession, assertLoggedIn, LMS } from './lib/session.mjs';
const { ctx, page, close } = await openSession({ headless: true });
await assertLoggedIn(ctx, page);
const seen = new Set();
page.on('response', async r => {
  const u = r.url();
  if (!/session-service|chl\/api|tests|question/i.test(u)) return;
  if (/twa\.netcore|google|\.(png|jpg|svg|css|js)/.test(u) || seen.has(u)) return;
  seen.add(u);
  const ct = (await r.headers())['content-type']||'';
  let body=''; if (/json/.test(ct)) body=(await r.text().catch(()=>''));
  console.log('\n>>>', r.status(), r.request().method(), u.replace('https://session-service.aakash.ac.in',''));
  if (body) console.log('    ', body.replace(/\s+/g,' ').slice(0,1400));
});
await page.goto(`${LMS}/lms/student/itutor/subject/physics/chapter/75835/?tab=Practice&subtab=JCAP`, { waitUntil:'domcontentloaded' });
await page.waitForTimeout(6000);
// click the first "Start"
const box = await page.evaluate(()=>{
  const hits=[...document.querySelectorAll('button,div,span')].filter(e=>/^\s*Start\s*$/i.test((e.textContent||'').trim())).map(e=>({e,len:(e.textContent||'').trim().length}));
  const p=hits[0]?.e; if(!p) return null; p.scrollIntoView({block:'center'}); const r=p.getBoundingClientRect(); return {x:r.x+r.width/2,y:r.y+r.height/2};
});
console.log('start btn:', JSON.stringify(box));
if (box) { await page.mouse.click(box.x, box.y); await page.waitForTimeout(10000); }
console.log('\nURL now:', page.url());
console.log('--- TEXT ---', (await page.evaluate(()=>document.body.innerText)).replace(/\n+/g,' | ').slice(0,1500));
await page.screenshot({ path: 'artifacts/shots/test-start.png' });
await close();

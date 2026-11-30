import { openSession, assertLoggedIn, LMS } from './lib/session.mjs';
const { ctx, page, close } = await openSession({ headless: true });
await assertLoggedIn(ctx, page);
const url = `${LMS}/lms/student/itutor/subject/physics/chapter/75835/practiceTest/15350/?assetId=86822&attemptId=&title=JCAPS-01%20-%20Sound%20(Class-09)&practiceType=JCAP&userClass=9&stage=&language=EN&assetType=practice`;
page.on('response', async r => {
  const u=r.url();
  if (/twa\.netcore|google|\.(png|jpg|jpeg|svg|css|woff2?)(\?|$)/.test(u)) return;
  const ct=(await r.headers())['content-type']||'';
  if (!/json/.test(ct)) { if(/learn\.aakashitutor|chl\/api/.test(u)) console.log('  [nonjson]', r.status(), u.slice(0,120)); return; }
  const b=(await r.text().catch(()=>''));
  console.log('\n>>>',r.status(),u.slice(0,130));
  console.log('   ',b.replace(/\s+/g,' ').slice(0,1000));
});
console.log('goto', url);
await page.goto(url, { waitUntil:'domcontentloaded' });
await page.waitForTimeout(12000);
console.log('\nURL:', page.url(), '| pages:', ctx.pages().map(p=>p.url().slice(0,100)));
console.log('TEXT:', (await page.evaluate(()=>document.body.innerText)).replace(/\n+/g,' | ').slice(0,900));
await page.screenshot({ path:'artifacts/shots/practice2.png' });
await close();

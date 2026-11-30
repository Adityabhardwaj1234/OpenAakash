import { openSession, assertLoggedIn, LMS } from './lib/session.mjs';
const { ctx, page, close } = await openSession({ headless: true });
await assertLoggedIn(ctx, page);
await page.goto(`${LMS}/lms/student/home/`, { waitUntil:'domcontentloaded' });
await page.waitForTimeout(3000);
const { ace_token, refresh_token } = await page.evaluate(()=>({ace_token:localStorage.getItem('ace_token'), refresh_token:localStorage.getItem('refresh_token')}));
console.log('token', ace_token?.slice(0,8), 'refresh', refresh_token?.slice(0,8));

const q = new URLSearchParams({
  token: ace_token, refreshToken: refresh_token, attemptId: '',
  courseId: '259', subjectId: '22663', subjectName: 'Physics',
  chapterName: 'Sound Waves', nodeId: '75835', assetId: '86822', packageId: '67',
  testId: '15350', app: 'itutor', practiceType: 'JCAP', userClass: '9', stage: '',
  assetType: 'practice', language: 'EN', showBookmark: 'true', persona: 'regular',
  testType: '', paramVersion: 'v2', practiceSource: 'itutor',
});
const tp = 'https://practice.aakash.ac.in/testpanel/index.html?' + q.toString();
console.log('goto', tp.slice(0,120)+'...');
page.on('response', async r => {
  const u=r.url();
  if (/twa\.netcore|google|\.(png|jpg|jpeg|svg|css|woff2?|gif)(\?|$)/.test(u)) return;
  const ct=(await r.headers())['content-type']||'';
  if (!/json/.test(ct)) return;
  const b=(await r.text().catch(()=>''));
  console.log('\n>>>', r.status(), u.replace('https://','').slice(0,150));
  console.log('   ', b.replace(/\s+/g,' ').slice(0,900));
});
await page.goto(tp, { waitUntil:'domcontentloaded' }).catch(e=>console.log('nav',e.message));
await page.waitForTimeout(20000);
console.log('\nURL:', page.url().slice(0,120));
console.log('TEXT:', (await page.evaluate(()=>document.body.innerText)).replace(/\s+/g,' ').slice(0,700));
await close();

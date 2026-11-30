import { openSession, assertLoggedIn, LMS } from './lib/session.mjs';
const { ctx, page, close } = await openSession({ headless: true });
await assertLoggedIn(ctx, page);
await page.goto(`${LMS}/lms/student/home/`, { waitUntil:'domcontentloaded' });
await page.waitForTimeout(3000);
const { ace_token, refresh_token } = await page.evaluate(()=>({ace_token:localStorage.getItem('ace_token'), refresh_token:localStorage.getItem('refresh_token')}));
const q = new URLSearchParams({ token: ace_token, refreshToken: refresh_token, attemptId:'', courseId:'259', subjectId:'22663', subjectName:'Physics', chapterName:'Sound Waves', nodeId:'75835', assetId:'86822', packageId:'67', testId:'15350', app:'itutor', practiceType:'JCAP', userClass:'9', stage:'', assetType:'practice', language:'EN', showBookmark:'true', persona:'regular', testType:'', paramVersion:'v2', practiceSource:'itutor' });
const rows=[];
page.on('request', r => { if(/qbank/.test(r.url())) rows.push([r.method(), r.url().replace('https://session-service.aakash.ac.in',''), r.postData()||'']); });
await page.goto('https://practice.aakash.ac.in/testpanel/index.html?'+q.toString(), { waitUntil:'domcontentloaded' });
await page.waitForTimeout(15000);
const seen=new Set();
for (const [m,u,b] of rows){ const k=u.split('?')[0]+b; if(seen.has(k))continue; seen.add(k); console.log('\n'+m+' '+u.slice(0,400)); if(b) console.log('   BODY: '+b.slice(0,300)); }
await close();

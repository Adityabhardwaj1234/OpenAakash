import { openSession, assertLoggedIn, LMS } from './lib/session.mjs';
const { ctx, page, close } = await openSession({ headless: true });
await assertLoggedIn(ctx, page);
const url = `${LMS}/lms/student/itutor/subject/physics/chapter/75835/practiceTest/15350/?assetId=86822&attemptId=&title=JCAPS-01&practiceType=JCAP&userClass=9&language=EN&assetType=practice`;
await page.goto(url, { waitUntil:'domcontentloaded' });
await page.waitForTimeout(10000);
const d = await page.evaluate(()=>({
  body: document.body.innerText.slice(0,500),
  iframes: [...document.querySelectorAll('iframe')].map(f=>({src:f.src, w:f.width, h:f.height})),
  buttons: [...document.querySelectorAll('button')].map(b=>b.innerText.trim()).filter(Boolean),
  html: document.body.innerHTML.slice(0, 3000),
}));
console.log(JSON.stringify(d, null, 1).slice(0, 3500));
await close();

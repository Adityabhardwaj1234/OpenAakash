import { openSession, assertLoggedIn, LMS } from './lib/session.mjs';
const { ctx, page, close } = await openSession({ headless: true });
await assertLoggedIn(ctx, page);
const hits=[];
ctx.on('request', r => { const u=r.url(); if(/practice\.aakash|qbank|testpanel/.test(u)) hits.push(r.method()+' '+u); });
const url = `${LMS}/lms/student/itutor/subject/physics/chapter/75835/practiceTest/15350/?assetId=86822&attemptId=&title=JCAPS-01&practiceType=JCAP&userClass=9&language=EN&assetType=practice`;
await page.goto(url, { waitUntil:'domcontentloaded' });
await page.waitForTimeout(8000);
// click Start if present
await page.evaluate(()=>{ const b=[...document.querySelectorAll('button,div,a')].find(e=>/^\s*(Start|Start Test|Resume)\s*$/i.test((e.textContent||'').trim())); if(b){b.scrollIntoView({block:'center'});} });
const btn = await page.evaluate(()=>{ const b=[...document.querySelectorAll('button,div,a')].find(e=>/^\s*(Start|Start Test|Resume|Begin)\s*$/i.test((e.textContent||'').trim())); if(!b) return null; const r=b.getBoundingClientRect(); return {x:r.x+r.width/2,y:r.y+r.height/2,t:b.textContent.trim()}; });
console.log('btn', JSON.stringify(btn));
if (btn) await page.mouse.click(btn.x, btn.y);
await page.waitForTimeout(20000);
console.log('\nPAGES:', ctx.pages().map(p=>p.url().slice(0,160)));
for (const p of ctx.pages()) {
  const ifr = await p.evaluate(()=>[...document.querySelectorAll('iframe')].map(f=>f.src)).catch(()=>[]);
  if (ifr.length) console.log('IFRAMES on', p.url().slice(0,80), JSON.stringify(ifr).slice(0,400));
}
console.log('\n=== practice/qbank requests ===');
[...new Set(hits)].slice(0,40).forEach(h=>console.log(' ', h.slice(0,200)));
await close();

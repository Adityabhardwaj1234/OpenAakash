import { openSession, assertLoggedIn, LMS } from './lib/session.mjs';
const { ctx, page, close } = await openSession({ headless: true });
await assertLoggedIn(ctx, page);
await page.goto(`${LMS}/lms/student/home/`, { waitUntil:'domcontentloaded' });
await page.waitForTimeout(4000);
const store = await page.evaluate(()=>{
  const ls={}, ss={};
  for(let i=0;i<localStorage.length;i++){const k=localStorage.key(i); ls[k]=String(localStorage.getItem(k)).slice(0,60);}
  for(let i=0;i<sessionStorage.length;i++){const k=sessionStorage.key(i); ss[k]=String(sessionStorage.getItem(k)).slice(0,60);}
  return {ls, ss};
});
console.log('LOCALSTORAGE:', JSON.stringify(store.ls, null, 1));
console.log('SESSIONSTORAGE:', JSON.stringify(store.ss));
const cookies = (await ctx.cookies()).filter(c=>/aakash/.test(c.domain)).map(c=>c.name+'='+c.value.slice(0,12)+'..('+c.value.length+')');
console.log('COOKIES:', cookies.join(' '));
await close();

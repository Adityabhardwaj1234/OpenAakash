import { openSession, LMS } from './lib/session.mjs';
const { ctx, page, close } = await openSession({ headless: true });
let done=false;
page.on('request', async r => {
  if (done || !/prod\/sess\/api\/v1\/user\/?$/.test(r.url())) return;
  done=true;
  const h = await r.allHeaders().catch(()=>({}));
  console.log(JSON.stringify(h, null, 1));
});
await page.goto(`${LMS}/lms/student/home/`, { waitUntil:'domcontentloaded' });
await page.waitForTimeout(8000);
console.log('url:', page.url());
await close();

import { openSession, LMS } from './lib/session.mjs';
import fs from 'node:fs';
import { spawnSync } from 'node:child_process';
const { ctx, page, close } = await openSession({ headless: true });
let tok = null;
page.on('request', r => { const h = r.headers(); if (h['access-token']) tok = h['access-token']; });
await page.goto(`${LMS}/lms/student/itutor/subject/physics/`, { waitUntil:'domcontentloaded' });
await page.waitForTimeout(6000);
const cookies = (await ctx.cookies()).filter(c => /aakash/.test(c.domain));
console.log('live token', tok?.slice(0,8), '| url', page.url());
fs.writeFileSync('.pair.json', JSON.stringify({ token: tok, cookies }));
// run python while the browser is still open (token stays fresh)
const r = spawnSync('python', ['aakash.py','--token', tok, '--dry-run','--package','9-basic','--subject','physics','--chapter','4','--yes','--kinds','ebook'], { encoding:'utf8', env: {...process.env} });
console.log('--- python stdout ---'); console.log(r.stdout?.slice(0,1500));
console.log('--- python stderr ---'); console.log((r.stderr||'').slice(0,600));
await close();

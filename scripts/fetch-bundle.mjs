#!/usr/bin/env node
/**
 * fetch-bundle.mjs — snapshot the shipped LMS JavaScript for static analysis.
 *
 * The Aakash LMS is a Next.js SPA. Walking the eBook viewer + chapter routes and
 * saving every chunk they reference gives REA a concrete artifact tree to
 * analyse, so claims about the reader (PDF password handling, HLS setup, API
 * routes) can be backed by code rather than by inference from traffic.
 *
 * Usage: node scripts/fetch-bundle.mjs [--out re/js]
 */
import fs from 'node:fs';
import path from 'node:path';
import { openSession, assertLoggedIn, LMS, saveState } from './lib/session.mjs';
import { P, ensureDir, logger } from './lib/util.mjs';

const argv = process.argv.slice(2);
const val = (f, d) => { const i = argv.indexOf(f); return i >= 0 ? argv[i + 1] : d; };
const OUT = ensureDir(P(...val('--out', 're/js').split('/')));
const log = logger('fetch-bundle', P('logs', 'bundle.log'));

const ROUTES = [
  '/lms/student/itutor/subject/physics/',
  '/lms/student/itutor/subject/physics/chapter/75835/?tab=Ebook&subtab=General%3AGeneral',
  '/lms/student/itutor/subject/physics/chapter/75835/ebook/126350/',
  '/lms/student/itutor/subject/physics/chapter/75835/video/78448/',
];

const { ctx, page, close } = await openSession({ headless: true });
await assertLoggedIn(ctx, page);

const urls = new Set();
page.on('response', (res) => {
  const u = res.url();
  if (/\.js(\?|$)/.test(u) && /aakash\.ac\.in/.test(u)) urls.add(u);
});

for (const r of ROUTES) {
  log('visit', r);
  await page.goto(LMS + r, { waitUntil: 'domcontentloaded' }).catch(e => log('warn', e.message));
  await page.waitForTimeout(6000);
}

log(`found ${urls.size} scripts`);
let saved = 0, bytes = 0;
for (const u of urls) {
  const name = decodeURIComponent(new URL(u).pathname).split('/').pop();
  const dir = path.join(OUT, new URL(u).pathname.split('/').slice(0, -1).join('/').slice(1) || '_');
  ensureDir(dir);
  const buf = await ctx.request.get(u).then(r => r.ok() ? r.body() : null).catch(() => null);
  if (!buf) { log('skip', u); continue; }
  fs.writeFileSync(path.join(dir, name), buf);
  saved++; bytes += buf.length;
}
log(`saved ${saved} scripts (${(bytes / 1024 / 1024).toFixed(2)} MB) -> ${OUT}`);
await saveState(ctx);
await close();

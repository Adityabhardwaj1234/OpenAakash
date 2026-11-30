#!/usr/bin/env node
/**
 * discover.mjs — drive the real itutor UI and observe the delivery pipeline.
 *
 * Walks: subject page -> chapter card -> content tabs -> video -> ebook,
 * recording network traffic + screenshots at each step. This is how we learn
 * *how* content is delivered (which API lists assets, which CDN streams them,
 * what the video manifest looks like, how PDFs are signed) instead of guessing.
 *
 * Usage:
 *   node scripts/discover.mjs                        # chapter "Sound Waves" in physics
 *   node scripts/discover.mjs --chapter "Gravitation"
 *   node scripts/discover.mjs --headful              # watch it work
 *   node scripts/discover.mjs --dump                 # only inventory clickables + DOM
 *
 * Output: artifacts/discover-<ts>.json, artifacts/shots/<step>.png
 */
import { openSession, assertLoggedIn, LMS, saveState } from './lib/session.mjs';
import { P, ensureDir, writeJson, logger, nowIso } from './lib/util.mjs';

const argv = process.argv.slice(2);
const val = (f, d) => { const i = argv.indexOf(f); return i >= 0 ? argv[i + 1] : d; };
const SUBJECT = val('--subject', 'physics');
const CHAPTER_HINT = val('--chapter', 'Sound Waves');
const headless = !argv.includes('--headful');
const DUMP = argv.includes('--dump');

const log = logger('discover', P('logs', 'discover.log'));
const SHOTS = ensureDir(P('artifacts', 'shots'));
const out = { at: nowIso(), subject: SUBJECT, chapterHint: CHAPTER_HINT, steps: [] };

const { ctx, page, close } = await openSession({ headless });
await assertLoggedIn(ctx, page);

const MEDIA_RE = /\.(m3u8|mpd|ts|m4s|mp4|webm|pdf|vtt|srt)(\?|$)/i;
const IMG_RE = /\.(jpg|jpeg|png|webp)(\?|$)/i;

function recorder(label) {
  const step = { label, at: nowIso(), url: page.url(), requests: [], apis: [], dom: null };
  const onResp = async (res) => {
    try {
      const url = res.url();
      if (/^(data|blob):/.test(url)) return;
      const req = res.request();
      const h = await res.allHeaders().catch(() => ({}));
      const ct = h['content-type'] || '';
      const rec = { m: req.method(), url, status: res.status(), type: req.resourceType(), ct, len: h['content-length'] ? Number(h['content-length']) : null };
      if (MEDIA_RE.test(url) || /mpegurl|video\/|pdf|dash\+xml/.test(ct)) {
        rec.h = Object.fromEntries(Object.entries(h).filter(([k]) => !/^(date|age|alt-svc|connection|keep-alive|transfer-encoding|server-timing)$/i.test(k)));
      }
      step.requests.push(rec);
      if (/json/.test(ct) && /aakash\.ac\.in|amazonaws|cloudfront/.test(url) && !/twa\.netcore|google-analytics/.test(url)) {
        const body = await res.text().catch(() => '');
        if (body && body.length < 400000) step.apis.push({ url, status: res.status(), body });
      }
    } catch {}
  };
  page.on('response', onResp);
  step.stop = async (shotName) => {
    page.off('response', onResp);
    step.url = page.url();
    if (shotName) await page.screenshot({ path: `${SHOTS}/${shotName}.png`, fullPage: false }).catch(() => {});
    step.dom = await page.evaluate(() => ({
      url: location.href,
      text: document.body.innerText.slice(0, 9000),
      videos: [...document.querySelectorAll('video,source')].map(v => ({ tag: v.tagName, src: v.currentSrc || v.src, type: v.type || '', poster: v.poster || '' })),
      iframes: [...document.querySelectorAll('iframe,embed,object')].map(f => f.src || f.data),
      links: [...document.querySelectorAll('a[href]')].map(a => ({ href: a.getAttribute('href'), text: (a.innerText || '').trim().slice(0, 80) })).slice(0, 80),
    })).catch(e => ({ error: e.message }));
    out.steps.push(step);
    const xhr = step.requests.filter(r => /xhr|fetch/.test(r.type));
    const media = step.requests.filter(r => MEDIA_RE.test(r.url) || /mpegurl|video\/|pdf/.test(r.ct));
    log(`[${label}] ${step.requests.length} reqs | ${xhr.length} xhr | ${media.length} media | ${step.apis.length} json | url=${step.url}`);
    return step;
  };
  return step;
}

/** Click the *smallest* element whose text contains `needle` (scrolls it into view first). */
async function clickPhrase(needle, { wait = 4000, nth = 0 } = {}) {
  const found = await page.evaluate(([needle, nth]) => {
    const all = [...document.querySelectorAll('div,span,p,h1,h2,h3,h4,h5,button,a,li,section,article')];
    const hits = all
      .filter(e => {
        const t = (e.textContent || '').trim();
        if (!t.includes(needle)) return false;
        const r = e.getBoundingClientRect();
        return r.width > 4 && r.height > 4;
      })
      .map(e => ({ e, len: (e.textContent || '').trim().length }));
    hits.sort((a, b) => a.len - b.len);
    const pick = hits[nth]?.e;
    if (!pick) return null;
    pick.scrollIntoView({ block: 'center', inline: 'center' });
    const r = pick.getBoundingClientRect();
    return { x: r.x + r.width / 2, y: r.y + r.height / 2, len: hits[nth].len, cls: pick.className?.toString?.().slice(0, 80), tag: pick.tagName };
  }, [needle, nth]).catch(() => null);
  if (!found) { log(`clickPhrase miss: "${needle}"`); return false; }
  await page.waitForTimeout(400);
  const box = await page.evaluate(([needle, nth]) => {
    const all = [...document.querySelectorAll('div,span,p,h1,h2,h3,h4,h5,button,a,li,section,article')];
    const hits = all
      .filter(e => (e.textContent || '').trim().includes(needle))
      .map(e => ({ e, len: (e.textContent || '').trim().length }));
    hits.sort((a, b) => a.len - b.len);
    const pick = hits[nth]?.e;
    if (!pick) return null;
    const r = pick.getBoundingClientRect();
    return { x: r.x + r.width / 2, y: r.y + r.height / 2 };
  }, [needle, nth]).catch(() => null);
  if (!box) return false;
  log(`clickPhrase "${needle}" -> ${found.tag}.${found.cls} at ${Math.round(box.x)},${Math.round(box.y)} (len ${found.len})`);
  await page.mouse.click(box.x, box.y);
  await page.waitForTimeout(wait);
  return true;
}

async function dumpClickables(tag) {
  const inv = await page.evaluate(() => {
    const cand = [...document.querySelectorAll('div,span,button,a,li,img')];
    return cand.map(e => {
      const t = (e.textContent || '').trim();
      const r = e.getBoundingClientRect();
      if (r.width < 20 || r.height < 20) return null;
      return { tag: e.tagName, cls: (e.className?.toString?.() || '').slice(0, 60), len: t.length, text: t.slice(0, 70), x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height) };
    }).filter(Boolean).filter(o => o.len > 0 && o.len < 90).slice(0, 120);
  });
  out[`clickables-${tag}`] = inv;
  log(`inventory[${tag}]: ${inv.length} candidates`);
  return inv;
}

// ---------------------------------------------------------------- step 0 ----
await page.goto(`${LMS}/lms/student/itutor/subject/${SUBJECT}/`, { waitUntil: 'domcontentloaded' });
await page.waitForTimeout(6000);
await dumpClickables('subject');

if (DUMP) {
  writeJson(P('artifacts', 'dump.json'), out);
  await close();
  process.exit(0);
}

// ---------------------------------------------------------------- step 1 ----
// Enter the chapter.
let step = recorder('chapter-open');
const entered = await clickPhrase(CHAPTER_HINT, { wait: 6000 });
await page.waitForTimeout(2000);
await step.stop('01-chapter');
log('entered chapter:', entered, '->', page.url());

// ---------------------------------------------------------------- step 2 ----
// Sweep the content tabs on the chapter screen.
const tabsTried = [];
for (const tab of ['Videos', 'Video', 'eBooks', 'eBook', 'E-Books', 'Practice', 'Notes']) {
  const before = page.url();
  const s = recorder(`tab:${tab}`);
  const hit = await clickPhrase(tab, { wait: 4000 });
  const st = await s.stop(`02-tab-${tab.replace(/\W+/g, '')}`);
  if (hit) tabsTried.push({ tab, url: st.url, xhr: st.requests.filter(r => /xhr|fetch/.test(r.type)).map(r => `${r.status} ${r.url}`) });
}
out.tabsTried = tabsTried;

// ---------------------------------------------------------------- step 3 ----
// Open a video lesson.
step = recorder('video-open');
const vOpened = await clickPhrase('Play', { wait: 5000 })
  || await clickPhrase('Watch', { wait: 5000 })
  || await clickPhrase('01', { wait: 5000 });
await page.waitForTimeout(8000);
const vstep = await step.stop('03-video');
out.videoOpened = vOpened;

// Any popup/player tab?
const extraPages = ctx.pages().filter(p => p !== page);
for (const [i, p] of extraPages.entries()) {
  const s = { label: `player-tab-${i}`, at: nowIso(), url: p.url(), requests: [], apis: [], dom: null };
  const onR = async (res) => { try { s.requests.push({ m: res.request().method(), url: res.url(), status: res.status(), type: res.request().resourceType(), ct: (await res.allHeaders())['content-type'] }); } catch {} };
  p.on('response', onR);
  await p.waitForTimeout(9000);
  await p.screenshot({ path: `${SHOTS}/04-player-tab-${i}.png` }).catch(() => {});
  s.dom = await p.evaluate(() => ({ url: location.href, videos: [...document.querySelectorAll('video,source')].map(v => ({ src: v.currentSrc || v.src })), iframes: [...document.querySelectorAll('iframe')].map(f => f.src) })).catch(() => null);
  out.steps.push(s);
  log(`[player-tab-${i}] ${s.requests.length} reqs url=${s.url}`);
}

// ---------------------------------------------------------------- step 4 ----
// Open an ebook.
await page.goto(`${LMS}/lms/student/itutor/subject/${SUBJECT}/`, { waitUntil: 'domcontentloaded' });
await page.waitForTimeout(4500);
await clickPhrase(CHAPTER_HINT, { wait: 5000 });
step = recorder('ebook-open');
await clickPhrase('eBook', { wait: 3500 });
const eOpened = await clickPhrase('Read', { wait: 5000 }) || await clickPhrase('View', { wait: 5000 }) || await clickPhrase('Open', { wait: 5000 });
await page.waitForTimeout(7000);
await step.stop('05-ebook');
out.ebookOpened = eOpened;

for (const [i, p] of ctx.pages().filter(p => p !== page).entries()) {
  const s = { label: `reader-tab-${i}`, at: nowIso(), url: p.url(), requests: [], apis: [], dom: null };
  const onR = async (res) => { try { s.requests.push({ m: res.request().method(), url: res.url(), status: res.status(), type: res.request().resourceType(), ct: (await res.allHeaders())['content-type'] }); } catch {} };
  p.on('response', onR);
  await p.waitForTimeout(9000);
  await p.screenshot({ path: `${SHOTS}/06-reader-tab-${i}.png` }).catch(() => {});
  s.dom = await p.evaluate(() => ({ url: location.href, iframes: [...document.querySelectorAll('iframe')].map(f => f.src) })).catch(() => null);
  out.steps.push(s);
}

const file = writeJson(P('artifacts', `discover-${Date.now()}.json`), out);
log('wrote', file);
await saveState(ctx);
await close();

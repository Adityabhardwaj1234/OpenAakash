#!/usr/bin/env node
/**
 * probe-asset.mjs — resolve how a single video / ebook asset is delivered.
 *
 * Opens a chapter's Video and Ebook tabs straight from the URL (no card hunting),
 * clicks the first asset of each type, and records:
 *   - the listing API      (chapter assets)
 *   - any per-asset API    (playback / page-image manifests)
 *   - the media exchange   (m3u8 / mpd / mp4 / pdf) with full response headers
 *   - the rendered player  (<video> sources, iframes, screenshots)
 *
 * Usage:
 *   node scripts/probe-asset.mjs --chapter 75835 --package 67 --course 259
 *   node scripts/probe-asset.mjs --chapter 75835 --kind ebook
 */
import { openSession, assertLoggedIn, LMS, saveState } from './lib/session.mjs';
import { P, ensureDir, writeJson, logger, nowIso } from './lib/util.mjs';

const argv = process.argv.slice(2);
const val = (f, d) => { const i = argv.indexOf(f); return i >= 0 ? argv[i + 1] : d; };
const CHAPTER = val('--chapter', '75835');
const PKG = val('--package', '67');
const COURSE = val('--course', '259');
const SUBJECT = val('--subject', 'physics');
const KINDS = val('--kind', 'video,ebook').split(',');
const headless = !argv.includes('--headful');

const log = logger('probe-asset', P('logs', 'probe-asset.log'));
const SHOTS = ensureDir(P('artifacts', 'shots'));
const out = { at: nowIso(), chapter: CHAPTER, steps: [] };

const { ctx, page, close } = await openSession({ headless });
await assertLoggedIn(ctx, page);

const MEDIA_RE = /\.(m3u8|mpd|ts|m4s|mp4|m4a|webm|pdf|json\.gz|jpg|jpeg|png|webp|vtt|srt)(\?|$)/i;

function recorder(label) {
  const step = { label, at: nowIso(), url: '', requests: [], apis: [] };
  const onResp = async (res) => {
    try {
      const url = res.url();
      if (/^(data|blob):/.test(url)) return;
      const req = res.request();
      const h = await res.allHeaders().catch(() => ({}));
      const ct = h['content-type'] || '';
      const rec = { m: req.method(), url, status: res.status(), type: req.resourceType(), ct, len: h['content-length'] ? Number(h['content-length']) : null };
      if (MEDIA_RE.test(url) || /mpegurl|video\/|audio\/|pdf|dash|image\//.test(ct)) {
        rec.h = Object.fromEntries(Object.entries(h).filter(([k]) => !/^(date|age|alt-svc|connection|keep-alive|transfer-encoding|server-timing|x-amz-id-2)$/i.test(k)));
      }
      step.requests.push(rec);
      if (/json/.test(ct) && /aakash\.ac\.in|amazonaws|cloudfront/.test(url) && !/twa\.netcore|google-analytics/.test(url)) {
        const body = await res.text().catch(() => '');
        if (body && body.length < 500000) step.apis.push({ url, status: res.status(), body });
      }
    } catch {}
  };
  page.on('response', onResp);
  step.stop = async (shot) => {
    page.off('response', onResp);
    step.url = page.url();
    if (shot) await page.screenshot({ path: `${SHOTS}/${shot}.png` }).catch(() => {});
    step.dom = await page.evaluate(() => ({
      url: location.href,
      text: document.body.innerText.slice(0, 4000),
      videos: [...document.querySelectorAll('video,source')].map(v => ({ tag: v.tagName, src: v.currentSrc || v.src, type: v.type || '' })),
      iframes: [...document.querySelectorAll('iframe,embed,object')].map(f => f.src || f.data),
      canvases: document.querySelectorAll('canvas').length,
      imgs: [...document.querySelectorAll('img')].map(i => i.currentSrc || i.src).filter(s => s && !s.startsWith('data:')).slice(0, 25),
    })).catch(e => ({ error: e.message }));
    out.steps.push(step);
    log(`[${label}] ${step.requests.length} reqs | ${step.requests.filter(r => MEDIA_RE.test(r.url)).length} media | ${step.apis.length} json | ${step.url}`);
    return step;
  };
  return step;
}

/** Click the smallest element containing `needle`, scrolling it into view first. */
async function clickPhrase(needle, { wait = 4000, nth = 0 } = {}) {
  const ok = await page.evaluate(([needle, nth]) => {
    const hits = [...document.querySelectorAll('div,span,p,h1,h2,h3,h4,h5,button,a,li,section,article,img')]
      .filter(e => (e.textContent || '').trim().includes(needle))
      .map(e => ({ e, len: (e.textContent || '').trim().length }))
      .sort((a, b) => a.len - b.len);
    const pick = hits[nth]?.e;
    if (!pick) return false;
    pick.scrollIntoView({ block: 'center' });
    return true;
  }, [needle, nth]).catch(() => false);
  if (!ok) { log('miss', needle); return false; }
  await page.waitForTimeout(400);
  const box = await page.evaluate(([needle, nth]) => {
    const hits = [...document.querySelectorAll('div,span,p,h1,h2,h3,h4,h5,button,a,li,section,article,img')]
      .filter(e => (e.textContent || '').trim().includes(needle))
      .map(e => ({ e, len: (e.textContent || '').trim().length }))
      .sort((a, b) => a.len - b.len);
    const pick = hits[nth]?.e;
    if (!pick) return null;
    const r = pick.getBoundingClientRect();
    return { x: r.x + r.width / 2, y: r.y + r.height / 2, tag: pick.tagName, cls: (pick.className?.toString?.() || '').slice(0, 60) };
  }, [needle, nth]).catch(() => null);
  if (!box) return false;
  log(`click "${needle}" -> ${box.tag}.${box.cls}`);
  await page.mouse.click(box.x, box.y);
  await page.waitForTimeout(wait);
  return true;
}

// --------------------------------------------------------------- videos -----
if (KINDS.includes('video')) {
  const s = recorder('video-tab');
  await page.goto(`${LMS}/lms/student/itutor/subject/${SUBJECT}/chapter/${CHAPTER}/?tab=Video&subtab=all`, { waitUntil: 'domcontentloaded' });
  await page.waitForTimeout(7000);
  await s.stop('10-video-tab');

  const s2 = recorder('video-play');
  // The first asset row: click its title area (top of the list, below the tabs).
  const clicked = await clickPhrase('Motion', { wait: 3000 })
    || await page.mouse.click(700, 300).then(() => true);
  await page.waitForTimeout(9000);
  await s2.stop('11-video-player');

  for (const [i, p] of ctx.pages().filter(p => p !== page).entries()) {
    const st = { label: `video-popup-${i}`, at: nowIso(), url: p.url(), requests: [], apis: [] };
    p.on('response', async (res) => {
      try {
        const h = await res.allHeaders();
        st.requests.push({ m: res.request().method(), url: res.url(), status: res.status(), type: res.request().resourceType(), ct: h['content-type'] });
      } catch {}
    });
    await p.waitForTimeout(9000);
    await p.screenshot({ path: `${SHOTS}/12-video-popup-${i}.png` }).catch(() => {});
    st.dom = await p.evaluate(() => ({ url: location.href, videos: [...document.querySelectorAll('video,source')].map(v => ({ src: v.currentSrc || v.src })), iframes: [...document.querySelectorAll('iframe')].map(f => f.src) })).catch(() => null);
    out.steps.push(st);
  }
}

// --------------------------------------------------------------- ebooks -----
if (KINDS.includes('ebook')) {
  const s = recorder('ebook-tab');
  await page.goto(`${LMS}/lms/student/itutor/subject/${SUBJECT}/chapter/${CHAPTER}/?tab=Ebook&subtab=General%3AGeneral`, { waitUntil: 'domcontentloaded' });
  await page.waitForTimeout(7000);
  await s.stop('20-ebook-tab');

  const s2 = recorder('ebook-open');
  const clicked = await clickPhrase('FDN', { wait: 3000 })
    || await page.mouse.click(700, 300).then(() => true);
  await page.waitForTimeout(9000);
  await s2.stop('21-ebook-viewer');

  for (const [i, p] of ctx.pages().filter(p => p !== page).entries()) {
    const st = { label: `ebook-popup-${i}`, at: nowIso(), url: p.url(), requests: [], apis: [] };
    p.on('response', async (res) => {
      try {
        const h = await res.allHeaders();
        st.requests.push({ m: res.request().method(), url: res.url(), status: res.status(), type: res.request().resourceType(), ct: h['content-type'] });
      } catch {}
    });
    await p.waitForTimeout(9000);
    await p.screenshot({ path: `${SHOTS}/22-ebook-popup-${i}.png` }).catch(() => {});
    st.dom = await p.evaluate(() => ({ url: location.href, iframes: [...document.querySelectorAll('iframe')].map(f => f.src) })).catch(() => null);
    out.steps.push(st);
  }
}

const file = writeJson(P('artifacts', `probe-asset-${CHAPTER}-${Date.now()}.json`), out);
log('wrote', file);
await saveState(ctx);
await close();

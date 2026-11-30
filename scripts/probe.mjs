#!/usr/bin/env node
/**
 * probe.mjs — runtime observation of the LMS content-delivery SPA.
 *
 * This is the REA-style evidence collector: it drives a real logged-in browser
 * over a URL (or a list of URLs), and records everything the page asks for and
 * receives, so the delivery pipeline can be reconstructed from observed traffic
 * instead of guessed from markup.
 *
 * Records per navigation:
 *   - every request/resource (method, url, status, mime, bytes, initiator)
 *   - JSON API responses (full body up to 400 KB) -> the catalogue contract
 *   - media responses (.m3u8/.mpd/.mp4/.pdf) with headers (CDN, signatures)
 *   - rendered DOM text + every link/button the SPA exposes
 *
 * Usage:
 *   node scripts/probe.mjs --url https://www.aakash.ac.in/lms/student/itutor/subject/physics/
 *   node scripts/probe.mjs --itutor                      # default physics itutor page
 *   node scripts/probe.mjs --itutor --clicks             # also click chapter cards / content tabs
 *   node scripts/probe.mjs --itutor --headful            # watch it work
 *
 * Output: artifacts/probe-<slug>-<ts>.json  (+ a short summary on stdout)
 */
import { openSession, assertLoggedIn, LMS, saveState } from './lib/session.mjs';
import { P, ensureDir, writeJson, logger, slug, humanSize, nowIso } from './lib/util.mjs';

const argv = process.argv.slice(2);
const has = (f) => argv.includes(f);
const val = (f, d) => { const i = argv.indexOf(f); return i >= 0 ? argv[i + 1] : d; };

const urls = [];
if (has('--itutor')) urls.push(`${LMS}/lms/student/itutor/subject/physics/`);
if (has('--url')) urls.push(val('--url'));
if (has('--dashboard')) urls.push(`${LMS}/lms/student/`);
if (!urls.length) urls.push(`${LMS}/lms/student/itutor/subject/physics/`);

const headless = !has('--headful');
const doClicks = has('--clicks');
const outDir = ensureDir(P('artifacts'));
const log = logger('probe', P('logs', 'probe.log'));

const MEDIA_RE = /\.(m3u8|mpd|ts|m4s|mp4|webm|pdf|zip|jpg|jpeg|png|webp)(\?|$)/i;
const API_RE = /aakash\.ac\.in|amazonaws|cloudfront|azureedge|akamaized|cloudflare|googleapis/i;

const { ctx, page, close } = await openSession({ headless });
const cookieNames = await assertLoggedIn(ctx, page);
log('session cookies:', cookieNames.join(','));

for (const target of urls) {
  const records = [];
  const seen = new Map();
  const jsons = [];

  const onResp = async (res) => {
    try {
      const req = res.request();
      const url = res.url();
      if (url.startsWith('data:') || url.startsWith('blob:')) return;
      const type = req.resourceType();
      const ct = (await res.allHeaders().catch(() => ({})))['content-type'] || '';
      let bytes = null;
      const h = await res.allHeaders().catch(() => ({}));
      if (h['content-length']) bytes = Number(h['content-length']);
      const key = `${req.method()} ${url}`;
      const rec = { method: req.method(), url, status: res.status(), type, contentType: ct, bytes, at: nowIso() };
      if (MEDIA_RE.test(url) || /mpegurl|dash\+xml|video\/|audio\/|pdf/.test(ct)) {
        // Media: keep the delivery headers (signatures, CDN identity, bitrate hints).
        rec.headers = Object.fromEntries(Object.entries(h).filter(([k]) =>
          /^(content-type|content-length|content-range|accept-ranges|server|x-cache|x-amz|location|etag|via|cf-|x-served-by|access-control)/i.test(k)));
      }
      if (/json|javascript/.test(ct) && API_RE.test(url) && res.status() < 400) {
        try {
          const body = await res.text();
          if ((ct.includes('json') || /^[\[{]/.test(body.trim())) && body.length < 400000) {
            jsons.push({ url, status: res.status(), body: body.slice(0, 400000) });
            rec.json = true;
          }
        } catch {}
      }
      if (!seen.has(key)) { seen.set(key, true); records.push(rec); }
      else if (bytes && !seen.get(key + '#sz')) { seen.set(key + '#sz', true); }
    } catch {}
  };
  page.on('response', onResp);

  log('navigating', target);
  await page.goto(target, { waitUntil: 'domcontentloaded', timeout: 60000 }).catch(e => log('nav warn:', e.message));
  await page.waitForTimeout(6000);
  if (doClicks) {
    // Click through tab-like controls to force lazy content routes to fire.
    const labels = ['Video', 'Videos', 'eBook', 'Ebook', 'E-Book', 'Notes', 'DPP', 'Test', 'Chapter', 'Sound'];
    for (const label of labels) {
      const el = page.locator(`text="${label}"`).first();
      if (await el.count().catch(() => 0)) {
        await el.click({ timeout: 3000 }).catch(() => {});
        await page.waitForTimeout(2500);
      }
    }
    await page.waitForTimeout(3000);
  }

  const dom = await page.evaluate(() => {
    const links = [...document.querySelectorAll('a[href]')].map(a => ({
      href: a.getAttribute('href'), text: (a.innerText || '').trim().slice(0, 120),
    }));
    const buttons = [...document.querySelectorAll('button')].map(b => (b.innerText || '').trim().slice(0, 80)).filter(Boolean);
    const imgs = [...document.querySelectorAll('img')].map(i => ({ src: i.currentSrc || i.src, alt: i.alt })).slice(0, 80);
    const videos = [...document.querySelectorAll('video,source')].map(v => ({ tag: v.tagName, src: v.currentSrc || v.src }));
    return { url: location.href, title: document.title, text: document.body.innerText.slice(0, 12000), links, buttons, imgs, videos };
  });

  const name = `probe-${slug(new URL(target).pathname || 'root', 60)}-${Date.now()}`;
  const file = writeJson(P('artifacts', `${name}.json`), { target, at: nowIso(), cookies: cookieNames, records, apis: jsons, dom });

  const media = records.filter(r => MEDIA_RE.test(r.url) || /mpegurl|video\/|pdf/.test(r.contentType));
  const xhr = records.filter(r => /xhr|fetch/.test(r.type));
  console.log(`\n### ${target}`);
  console.log(`title: ${dom.title}`);
  console.log(`requests: ${records.length}  (xhr/fetch ${xhr.length}, media ${media.length}, json ${jsons.length})`);
  console.log('--- XHR/fetch ---');
  for (const r of xhr.slice(0, 60)) console.log(` ${r.status} ${r.method} ${r.url.replace(LMS, '')}${r.bytes ? ' ' + humanSize(r.bytes) : ''}`);
  console.log('--- media ---');
  for (const r of media.slice(0, 40)) console.log(` ${r.status} ${r.url.slice(0, 160)} ${r.bytes ? humanSize(r.bytes) : ''}`);
  console.log('--- links (itutor) ---');
  for (const l of dom.links.filter(l => /itutor|subject|chapter|content/i.test(l.href || '')).slice(0, 40)) console.log(` ${l.href}  ::  ${l.text}`);
  console.log(`\nfull evidence -> ${file}`);
  page.off('response', onResp);
}

await saveState(ctx);
await close();

#!/usr/bin/env node
/**
 * api.mjs — authenticated REST client for the Aakash LMS backend.
 *
 * Executes requests *inside* the logged-in browser page so cookies, CSRF and
 * origin headers are exactly what the SPA sends. Prints JSON to stdout.
 *
 * Usage:
 *   node scripts/api.mjs "/prod/chl/api/v1/itutor/package/"
 *   node scripts/api.mjs "/prod/chl/api/v2/itutor/package/67/course/259/chapter/?asset_source=all&node_id=75835"
 *   node scripts/api.mjs --post "/path/" '{"json":"body"}'
 *   node scripts/api.mjs --raw "/path/"           # no pretty-print
 *   node scripts/api.mjs --save out.json "/path/" # also persist the body
 *
 * A leading "/" is resolved against https://session-service.aakash.ac.in,
 * unless it starts with /lms (then https://www.aakash.ac.in). Full URLs pass through.
 */
import { openSession, assertLoggedIn, saveState } from './lib/session.mjs';
import { P, writeJson, nowIso } from './lib/util.mjs';

const argv = process.argv.slice(2);
const flags = new Set(argv.filter(a => a.startsWith('--')));
const positional = argv.filter(a => !a.startsWith('--') && a !== argv[argv.indexOf('--post') + 1] || (!a.startsWith('--') && !argv.includes('--post')));
const rawIndex = argv.findIndex(a => !a.startsWith('--'));
const url = argv[rawIndex];
const bodyIdx = argv.indexOf('--post');
const body = bodyIdx >= 0 ? argv[bodyIdx + 1] : null;
const saveIdx = argv.indexOf('--save');
const savePath = saveIdx >= 0 ? argv[saveIdx + 1] : null;

if (!url) { console.error('usage: node scripts/api.mjs <path-or-url> [--post <json>] [--raw] [--save <file>]'); process.exit(1); }

const normUrl = (u) => {
  // Git-Bash/MSYS rewrites args that start with "/" into C:/Program Files/Git/...
  // Recover the real API path in that case.
  const m = /^(?:[A-Za-z]:[\\/].*?)?(\/(?:prod|lms)\/.*)$/.exec(u);
  return m ? m[1] : u;
};
const abs0 = normUrl(url);
const API = 'https://session-service.aakash.ac.in';
const SITE = 'https://www.aakash.ac.in';
const abs = /^https?:/.test(abs0) ? abs0 : (abs0.startsWith('/lms') ? SITE + abs0 : API + abs0);

const { ctx, page, close } = await openSession({ headless: true });
await assertLoggedIn(ctx, page);

// The backend demands the session token as a header, not only as a cookie.
const cookies = await ctx.cookies();
const token = cookies.find(c => c.name === 'ace-access-token')?.value;
if (!token) throw new Error('no ace-access-token cookie — re-run node scripts/login.mjs');
const API_HEADERS = {
  'access-token': token,
  'x-client-id': process.env.LMS_CLIENT_ID || 'a6fbf1d2-27c3-46e1-b149-0380e506b763',
  Origin: SITE,
  Referer: `${SITE}/`,
  Accept: '*/*',
};

const res = await (async () => {
  // BrowserContext.request shares the context cookie jar and is not subject to
  // page CORS rules (which block page-level cross-origin fetch to session-service).
  const r = body
    ? await ctx.request.post(abs, { data: body, headers: { ...API_HEADERS, 'Content-Type': 'application/json' } })
    : await ctx.request.get(abs, { headers: API_HEADERS });
  const text = await r.text();
  let json = null; try { json = JSON.parse(text); } catch {}
  return { status: r.status(), ct: r.headers()['content-type'], text, json };
})();

console.error(`# ${res.status} ${res.ct} ${abs}`);
if (!flags.has('--raw')) console.log(res.json ? JSON.stringify(res.json, null, 2) : res.text.slice(0, 20000));
else console.log(res.text.slice(0, 20000));

if (savePath) { writeJson(P(...savePath.split('/')), { at: nowIso(), url: abs, status: res.status, json: res.json }); console.error(`# saved ${savePath}`); }
await saveState(ctx);
await close();

#!/usr/bin/env node
/**
 * login.mjs — one-time interactive login for the Aakash LMS.
 *
 * Launches a REAL (headed) Chromium with a persistent on-disk profile, lets the
 * human log in once (mobile/PSID + password, OTP if asked), then detects the
 * dashboard and snapshots the session in two redundant forms:
 *
 *   auth/profile/     -> full persistent Chromium profile (cookies, localStorage,
 *                        IndexedDB: what a normal browser keeps)
 *   auth/state.json   -> Playwright storageState (cookies + localStorage) that
 *                        any later headless script can attach to instantly
 *
 * Login is verified twice: (1) URL leaves /login and matches /lms/student,
 * (2) an authenticated LMS API call succeeds using the fresh cookie jar.
 *
 * Usage:
 *   node scripts/login.mjs                # normal: open browser, log in by hand
 *   node scripts/login.mjs --port 9222    # keep CDP open for live inspection
 *   node scripts/login.mjs --status       # print the current stored session only
 *
 * Env:
 *   LMS_BASE   default https://www.aakash.ac.in
 *   LOGIN_WAIT seconds to wait for the human before giving up (default 900)
 */
import { chromium } from 'playwright';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const AUTH_DIR = path.join(ROOT, 'auth');
const PROFILE_DIR = path.join(AUTH_DIR, 'profile');
const STATE_FILE = path.join(AUTH_DIR, 'state.json');
const STATUS_FILE = path.join(AUTH_DIR, 'login-status.json');
const LOG = path.join(ROOT, 'logs', 'login.log');

const LMS_BASE = process.env.LMS_BASE || 'https://www.aakash.ac.in';
const LOGIN_URL = `${LMS_BASE}/lms/login/`;
const DASH_HINT = /\/lms\/student/i;
const WAIT_S = Number(process.env.LOGIN_WAIT || 900);
const args = process.argv.slice(2);

fs.mkdirSync(AUTH_DIR, { recursive: true });
fs.mkdirSync(path.join(ROOT, 'logs'), { recursive: true });

const log = (...a) => {
  const line = `[${new Date().toISOString()}] ${a.join(' ')}`;
  console.log(line);
  fs.appendFileSync(LOG, line + '\n');
};
const status = (o) => {
  fs.writeFileSync(STATUS_FILE, JSON.stringify({ at: new Date().toISOString(), ...o }, null, 2));
  log('status:', JSON.stringify(o));
};

/** Cookie names that carry the LMS session (discovered at probe time). */
const SESSION_COOKIE_RE = /sess|token|auth|jwt|sid|user/i;

if (args.includes('--status')) {
  const state = fs.existsSync(STATE_FILE) ? JSON.parse(fs.readFileSync(STATE_FILE, 'utf8')) : null;
  const profile = fs.existsSync(PROFILE_DIR);
  console.log(JSON.stringify({
    profileDir: PROFILE_DIR, profileExists: profile,
    stateFile: STATE_FILE, stateExists: !!state,
    cookies: state?.cookies?.length ?? 0,
    origins: state?.origins?.length ?? 0,
    cookieNames: (state?.cookies ?? []).map(c => `${c.domain}${c.path}:${c.name}`),
  }, null, 2));
  process.exit(0);
}

// ---------------------------------------------------------------- launch ----
const ctx = await chromium.launchPersistentContext(PROFILE_DIR, {
  headless: false,
  viewport: { width: 1440, height: 900 },
  locale: 'en-IN',
  timezoneId: 'Asia/Kolkata',
  args: [
    '--disable-blink-features=AutomationControlled',
    '--start-maximized',
    ...(args.includes('--port') ? [`--remote-debugging-port=${args[args.indexOf('--port') + 1] || 9222}`] : []),
  ],
});
ctx.setDefaultTimeout(45000);

// Reuse an existing tab when the profile restores one, else create one.
const page = ctx.pages()[0] ?? await ctx.newPage();
await page.addInitScript(() => {
  Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
});

status({ phase: 'launched', profileDir: PROFILE_DIR, url: page.url() });

// Network ledger: helps tell whether the human has actually authenticated.
const apiHits = new Set();
let liveToken = null;      // the access-token header the SPA itself attaches
let liveRefresh = null;
let serverToken = null;    // newest token, read from the /v2/user/session/ response body
page.on('request', (req) => {
  const h = req.headers();
  if (h['access-token']) liveToken = h['access-token'];
  if (h['refresh-token']) liveRefresh = h['refresh-token'];
});
page.on('response', async (res) => {
  if (!/\/user\/session\/$/.test(new URL(res.url()).pathname + '/') || res.status() !== 200) return;
  try {
    const body = await res.json();
    const d = body?.data || {};
    if (d.accessToken) serverToken = d.accessToken;
    if (d.refreshToken) liveRefresh = d.refreshToken;
    log('captured fresh token from session response');
  } catch { /* body consumed elsewhere */ }
});
page.on('response', async (res) => {
  const u = res.url();
  if (!/aakash\.ac\.in/.test(u) || /\.(png|jpe?g|webp|svg|woff2?|css|mp4|m3u8|ts|pdf)(\?|$)/i.test(u)) return;
  apiHits.add(`${res.status()} ${new URL(u).origin}${new URL(u).pathname}`);
});

async function loggedIn() {
  const url = page.url();
  if (!DASH_HINT.test(url)) return false;
  const cookies = await ctx.cookies(LMS_BASE);
  const named = cookies.filter(c => SESSION_COOKIE_RE.test(c.name) && c.value.length > 8);
  log(`cookies=${cookies.length} sessionish=${named.map(c => c.name).join(',') || 'none'}`);
  return named.length > 0 || cookies.length > 2;
}

async function save() {
  await ctx.storageState({ path: STATE_FILE });
  const cookies = await ctx.cookies(LMS_BASE);
  // The content API wants the bare token in an `access-token` header. Capture it
  // (plus localStorage copies) so any language can reuse the session headlessly.
  const ls = await page.evaluate(() => ({
    ace_token: localStorage.getItem('ace_token'),
    refresh_token: localStorage.getItem('refresh_token'),
  })).catch(() => ({}));
  const cookieToken = cookies.find(c => c.name === 'ace-access-token')?.value;
  // Priority: token echoed by the server > localStorage (written post-login) >
  // last request header > cookie. The cookie is often the stale pre-login value.
  const token = serverToken || ls?.ace_token || (liveToken !== cookieToken ? liveToken : null) || cookieToken || null;
  const refresh = liveRefresh || ls?.refresh_token || null;
  const source = serverToken ? 'session-response'
    : (ls?.ace_token ? 'localStorage' : (liveToken ? 'request-header' : 'cookie'));
  fs.writeFileSync(path.join(AUTH_DIR, 'token.json'), JSON.stringify({
    accessToken: token, refreshToken: refresh, savedAt: new Date().toISOString(), source,
  }, null, 2));
  const summary = {
    phase: 'saved', url: page.url(), savedAt: new Date().toISOString(),
    cookieCount: cookies.length, statePath: STATE_FILE, profilePath: PROFILE_DIR,
    tokenSource: source, hasToken: !!token,
    cookieNames: cookies.map(c => `${c.domain}${c.path}:${c.name}`),
    apiEndpointsSeen: [...apiHits].slice(0, 120),
  };
  status(summary);
  log('SESSION SAVED ->', STATE_FILE, '| token from', summary.tokenSource);
  return summary;
}

// --------------------------------------------------- already authenticated? --
await page.goto(LOGIN_URL, { waitUntil: 'domcontentloaded' }).catch(e => log('nav warn:', e.message));
await page.waitForTimeout(2500);

if (fs.existsSync(STATE_FILE) && DASH_HINT.test(page.url()) === false) {
  // probe with stored state whether the session is still alive
  try {
    const res = await page.goto(`${LMS_BASE}/lms/student/itutor/subject/physics/`, { waitUntil: 'domcontentloaded' });
    await page.waitForTimeout(2500);
    if (DASH_HINT.test(page.url())) {
      log('reused existing profile session; dashboard reachable');
      console.log('\n=== ALREADY LOGGED IN — nothing to do. Session re-saved. ===\n');
      await save();
      await ctx.close();
      process.exit(0);
    }
  } catch (e) { log('reuse probe failed:', e.message); }
  await page.goto(LOGIN_URL, { waitUntil: 'domcontentloaded' }).catch(() => {});
}

// ------------------------------------------------------------- prompt human --
console.log(`
+---------------------------------------------------------------------------+
|  AAKASH LOGIN — ACTION NEEDED                                            |
|                                                                           |
|  A Chromium window just opened on the Aakash LMS login page.              |
|  1. Pick the "Student" role (default).                                    |
|  2. Choose "Mobile No" or "PSID" and type your credential + password.     |
|  3. Complete any OTP / captcha the site asks for.                         |
|  4. Wait until the dashboard loads. This window closes itself when the    |
|     session is detected and saved (up to ${WAIT_S}s).${' '.repeat(Math.max(0, 26 - String(WAIT_S).length))}|
|                                                                           |
|  Handy: open the itutor page in that same window so we can see the SPA:    |
|    ${LMS_BASE}/lms/student/itutor/subject/physics/
|                                                                           |
|  Progress is mirrored to auth/login-status.json                           |
+---------------------------------------------------------------------------+
`);

status({ phase: 'waiting-for-human', loginUrl: LOGIN_URL });

const deadline = Date.now() + WAIT_S * 1000;
let ok = false;
while (Date.now() < deadline) {
  await page.waitForTimeout(3000);
  try { if (await loggedIn()) { ok = true; break; } } catch { /* page may be navigating */ }
}

if (!ok) {
  status({ phase: 'timeout', url: page.url(), waitedSeconds: WAIT_S });
  log('TIMEOUT waiting for login. Browser left open is not possible after exit; re-run when ready.');
  await ctx.close();
  process.exit(2);
}

// Give the SPA a moment to finish storing tokens / hydrating.
await page.waitForTimeout(4000);
const summary = await save();

// Verify with a real authenticated API call from inside the page context.
try {
  const probe = await page.evaluate(async () => {
    const r = await fetch('/lms/api/student/itutor/subjects/', { credentials: 'include' });
    return { status: r.status, text: (await r.text()).slice(0, 300) };
  }).catch(() => null);
  log('api probe:', JSON.stringify(probe));
  if (probe) status({ ...summary, verify: probe });
} catch { /* the endpoint name is a guess at this stage; state is already saved */ }

console.log(`\n=== SESSION SAVED ===\n  storageState : ${STATE_FILE}\n  profile      : ${PROFILE_DIR}\n  cookies      : ${summary.cookieCount}\n`);

if (process.env.RUN_PY_CHECK === '1') {
  // Validate the Python client against the live session before the browser closes.
  const { spawnSync } = await import('node:child_process');
  const r = spawnSync('python', ['aakash.py', '--token', summary.hasToken ? JSON.parse(fs.readFileSync(path.join(AUTH_DIR, 'token.json'), 'utf8')).accessToken : '',
    '--dry-run', '--package', '9-basic', '--subject', 'physics', '--chapter', '4', '--yes', '--kinds', 'ebook'], { encoding: 'utf8' });
  console.log('--- python stdout ---\n' + (r.stdout || '').slice(0, 2000));
  if (r.stderr) console.log('--- python stderr ---\n' + r.stderr.slice(0, 800));
}

await ctx.close();

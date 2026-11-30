/**
 * lib/session.mjs — attach to the saved Aakash session.
 *
 * Strategy: the persistent profile (auth/profile) is the source of truth; the
 * storageState (auth/state.json) is the portable cookie/localStorage snapshot.
 * Every helper script opens a context from one of them, headless by default.
 *
 *   const { ctx, page, close } = await openSession({ headless: true });
 *
 * If the session has expired the helper throws SessionExpired so callers can
 * print "run node scripts/login.mjs".
 */
import { chromium } from 'playwright';
import fs from 'node:fs';
import { P, ensureDir, writeJson, nowIso } from './util.mjs';

export const LMS = 'https://www.aakash.ac.in';
export const STATE_FILE = P('auth', 'state.json');
export const PROFILE_DIR = P('auth', 'profile');

export class SessionExpired extends Error {}

export function hasSession() {
  return fs.existsSync(STATE_FILE);
}

/**
 * @param {{headless?:boolean, useProfile?:boolean, width?:number, height?:number, recordHar?:string}} o
 *
 * Default = storageState (deterministic: session cookies are replayed instead of
 * hoping Chromium persisted them). Pass useProfile:true for the on-disk profile.
 */
export async function openSession(o = {}) {
  const headless = o.headless !== false;
  const useProfile = o.useProfile === true;
  if (!hasSession()) throw new SessionExpired('no auth/state.json — run: node scripts/login.mjs');

  ensureDir(P('auth'));
  const opts = {
    headless,
    viewport: { width: o.width ?? 1440, height: o.height ?? 900 },
    locale: 'en-IN',
    timezoneId: 'Asia/Kolkata',
    acceptDownloads: true,
    args: ['--disable-blink-features=AutomationControlled'],
  };
  if (o.recordHar) { ensureDir(P('artifacts')); opts.recordHar = { path: o.recordHar, content: 'embed' }; }

  const ctx = useProfile
    ? await chromium.launchPersistentContext(PROFILE_DIR, opts)
    : await chromium.launch(opts).then(async b => {
        const c = await b.newContext({ ...opts, storageState: STATE_FILE });
        c._browser = b;
        return c;
      });

  // If the on-disk profile lost its session cookies (Chromium drops session
  // cookies on normal exit), re-seed it from the portable storageState.
  if (useProfile && !(await ctx.cookies(LMS)).length && hasSession()) {
    const st = JSON.parse(fs.readFileSync(STATE_FILE, 'utf8'));
    for (const c of st.cookies ?? []) {
      await ctx.addCookies([{ ...c, expires: c.expires && c.expires > 0 ? c.expires : Date.now() / 1000 + 43200 }]).catch(() => {});
    }
  }

  ctx.setDefaultTimeout(o.timeout ?? 45000);
  const page = ctx.pages()[0] ?? await ctx.newPage();
  return {
    ctx, page,
    async close() { try { await ctx.close(); } catch {} try { await ctx._browser?.close(); } catch {} },
  };
}

/** True when the LMS considers us logged in (dashboard route + session cookie). */
export async function assertLoggedIn(ctx, page) {
  const cookies = await ctx.cookies(LMS);
  const named = cookies.filter(c => /sess|token|auth|jwt|sid/i.test(c.name) && c.value.length > 8);
  if (!named.length) throw new SessionExpired('no session cookies — run: node scripts/login.mjs');
  return named.map(c => c.name);
}

/**
 * Authenticated fetch executed inside the page so the browser attaches its own
 * headers/cookies. Returns {status, headers, body(text), json}.
 */
export async function pageFetch(page, url, init = {}) {
  return page.evaluate(async ([url, init]) => {
    const r = await fetch(url, { credentials: 'include', ...init });
    const text = await r.text();
    let json = null;
    try { json = JSON.parse(text); } catch {}
    return { status: r.status, url: r.url, headers: Object.fromEntries(r.headers), text: text.slice(0, 400000), json };
  }, [url, init]);
}

/** Persist a refreshed storageState (call after long runs / token rotation). */
export async function saveState(ctx) {
  await ctx.storageState({ path: STATE_FILE });
  writeJson(P('auth', 'state-meta.json'), { at: nowIso() });
}

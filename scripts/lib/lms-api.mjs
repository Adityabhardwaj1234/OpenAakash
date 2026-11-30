/**
 * lib/lms-api.mjs — authenticated client for the Aakash iTutor content API.
 *
 * Reconstructed from observed traffic (see artifacts/probe-*.json). Every route
 * below is what the SPA itself calls; the extra piece is two headers the
 * backend requires on top of the session cookie:
 *
 *   access-token : value of the `ace-access-token` cookie
 *   x-client-id  : static SPA client id
 *
 * Routes:
 *   GET /prod/chl/api/v1/itutor/package/                                   packages
 *   GET /prod/chl/api/v1/itutor/package/{pkg}/subject/?class=&course_id=   subjects
 *   GET /prod/chl/api/v2/itutor/package/{pkg}/course/{c}/chapter/?asset_source=all&node_id={ch}
 *                                                                          chapter assets
 *   GET /prod/chl/api/v1/itutor/package/{pkg}/course/{c}/chapter/{ch}/asset/{a}/?asset_type=ebook
 *                                                                          ebook: {url, license}
 *   GET /prod/chl/api/v1/itutor/package/{pkg}/course/{c}/chapter/{ch}/asset/{a}/?asset_source=CMS&asset_type=video
 *                                                                          video: {hls, auth_token, segments}
 *   GET https://keygen.aakash.ac.in/getLicense                             AES-128 segment key
 *       headers: assetid, authorization=<auth_token>, origin
 */
import { openSession, assertLoggedIn, LMS } from './session.mjs';

const API = 'https://session-service.aakash.ac.in';
const CLIENT_ID = process.env.LMS_CLIENT_ID || 'a6fbf1d2-27c3-46e1-b149-0380e506b763';

const sleep = (ms) => new Promise(r => setTimeout(r, ms));

export class ApiError extends Error {
  constructor(status, url, body) {
    super(`HTTP ${status} ${url} :: ${String(body).slice(0, 200)}`);
    this.status = status;
  }
}

/**
 * Opens a logged-in browser context and returns a bound client.
 * @param {{headless?:boolean}} o
 */
export async function createClient(o = {}) {
  const { ctx, page, close } = await openSession({ headless: o.headless !== false });
  await assertLoggedIn(ctx, page);
  const token = (await ctx.cookies()).find(c => c.name === 'ace-access-token')?.value;
  if (!token) throw new Error('missing ace-access-token cookie — run node scripts/login.mjs');

  const headers = {
    'access-token': token,
    'x-client-id': CLIENT_ID,
    Origin: LMS,
    Referer: `${LMS}/`,
    Accept: '*/*',
  };

  /** GET JSON with retries; throws ApiError on non-2xx. */
  async function getJson(path, { retries = 4 } = {}) {
    const url = path.startsWith('http') ? path : API + path;
    let last;
    for (let i = 0; i <= retries; i++) {
      const res = await ctx.request.get(url, { headers, failOnStatusCode: false });
      if (res.ok()) {
        const json = await res.json().catch(() => null);
        if (json) return json;
      } else {
        last = new ApiError(res.status(), url, await res.text().catch(() => ''));
        if (res.status() < 500 && res.status() !== 429) throw last;
      }
      await sleep(400 * 2 ** i);
    }
    throw last ?? new ApiError(0, url, 'no response');
  }

  /** Raw GET (media, HLS, keys) with retries; returns Buffer. */
  async function getBuf(url, extraHeaders = {}, { retries = 5, timeout = 120000 } = {}) {
    let last;
    for (let i = 0; i <= retries; i++) {
      try {
        const res = await ctx.request.get(url, {
          headers: { ...headers, ...extraHeaders },
          timeout,
          failOnStatusCode: false,
        });
        if (res.ok()) return Buffer.from(await res.body());
        last = new ApiError(res.status(), url, await res.text().catch(() => ''));
        if (res.status() === 404) return null; // genuinely absent
      } catch (e) { last = e; }
      await sleep(500 * 2 ** i);
    }
    throw last ?? new ApiError(0, url, 'no response');
  }

  return {
    ctx, page, headers, close,

    listPackages: () => getJson('/prod/chl/api/v1/itutor/package/'),

    listSubjects: (pkg, courseId) =>
      getJson(`/prod/chl/api/v1/itutor/package/${pkg}/subject/?class=&course_id=${courseId || ''}`),

    /** All assets of one chapter (videos, ebooks, practice). */
    chapterAssets: (pkg, course, chapter) =>
      getJson(`/prod/chl/api/v2/itutor/package/${pkg}/course/${course}/chapter/?asset_source=all&node_id=${chapter}`),

    /** Playback descriptor for one video: { hls, auth_token, segments, total_duration }. */
    videoAsset: (pkg, course, chapter, asset) =>
      getJson(`/prod/chl/api/v1/itutor/package/${pkg}/course/${course}/chapter/${chapter}/asset/${asset}/?asset_source=CMS&asset_source_id=&asset_type=video`),

    /** Reader descriptor for one ebook: { url, license }. */
    ebookAsset: (pkg, course, chapter, asset) =>
      getJson(`/prod/chl/api/v1/itutor/package/${pkg}/course/${course}/chapter/${chapter}/asset/${asset}/?asset_source=&asset_source_id=&asset_type=ebook`),

    /** 16-byte AES-128 key for one video. */
    async licenseKey(assetId, authToken) {
      const buf = await getBuf('https://keygen.aakash.ac.in/getLicense', {
        assetid: String(assetId),
        authorization: authToken,
      }, { retries: 6 });
      if (!buf || buf.length !== 16) throw new Error(`bad key (${buf?.length} bytes) for asset ${assetId}`);
      return buf;
    },

    getBuf,
    getText: async (url, h) => (await getBuf(url, h, { retries: 6, timeout: 60000 }))?.toString('utf8') ?? '',
  };
}

# Aakash iTutor — content delivery system, as observed

Reverse-engineered from the live application (account: PSID 00014243774, Class 10 course
holder with Class 9 packages). Everything below is either **observed** (live network
exchange), **static** (read out of the shipped JavaScript, corroborated with REA), or
**inferred** — each claim is labelled.

---

## 1. Stack

| Layer | What it is | Evidence |
|---|---|---|
| Front end | Next.js SPA under `https://www.aakash.ac.in/lms/` (pages router, `_next/static/chunks/*`) | observed |
| Session/auth | `session-service.aakash.ac.in/prod/sess/*`; JWT in cookie `ace-access-token`, mirrored into an `access-token` request header | observed |
| Content API | `session-service.aakash.ac.in/prod/chl/*` ("chapter/learning") | observed |
| Video | Shaka Player + HLS (AES-128), manifests on CloudFront `d3vo8rtp78h2dc.cloudfront.net` | static + observed |
| Video key | `https://keygen.aakash.ac.in/getLicense` (custom licence server) | observed + static |
| eBook | Native PDFs on the same CloudFront distribution, encrypted with a per-file password | observed + static |
| Images/icons | `content-aakash.s3.ap-south-1.amazonaws.com` and CloudFront | observed |

The backend requires **two headers on every `/prod/chl` call** besides the cookie:

```
access-token: <value of the ace-access-token cookie>
x-client-id:  a6fbf1d2-27c3-46e1-b149-0380e506b763      (static SPA client id)
```

Without them the API answers `401 {"message":"Unauthorized"}` even with valid cookies.

---

## 2. Catalogue API (4 calls cover the whole library)

```
GET /prod/chl/api/v1/itutor/package/
      -> packages[]; each package carries class, stream and its full course list
         (course id, slug, subject name, chapter count, icon)

GET /prod/chl/api/v1/itutor/package/{pkg}/subject/?class=&course_id={course}
      -> chapters[] (id, sequence, name, icon, per-type counts, progress)
         NOTE: course_id is mandatory; omitting it is a 400.

GET /prod/chl/api/v2/itutor/package/{pkg}/course/{course}/chapter/?asset_source=all&node_id={chapter}
      -> chapter.assets = { videos[], ebooks[], audios[], practice[] }
         Videos: id, title, total_duration, tag (Concept | Olympiad), sequence, topics[]
         Ebooks: id, title, total_duration (= page count), tag, sequence
         (no media URLs here — the list is metadata only)

GET /prod/chl/api/v1/itutor/package/{pkg}/course/{course}/chapter/{chapter}/asset/{assetId}/?asset_type=…
      -> the playback/reader descriptor (below)
```

### Packages seen on this account

| id | folder | title | class | stream |
|---|---|---|---|---|
| 67 | `9-basic` | Class 9 CBSE for Foundation | 9 | SOF (Foundation) |
| 189 | `9-advanced` | Class 09 for Olympiad-CBSE | 9 | SOF |
| 64 | `10-basic` | Class 10 CBSE for Foundation | 10 | SOF |
| 188 | `10-advanced` | Class 10 for Olympiad-CBSE | 10 | SOF |

The two "advanced" packages are split into olympiad tracks that share a subject slug
(`…_Physics(NSEJS)` vs `…_Physics(INJSO)`), so folders are disambiguated as
`physics` / `physics-injso` (see `subjectDirMap` in `scripts/lib/util.mjs`).

---

## 3. eBook delivery

`?asset_type=ebook` returns:

```json
{ "url": "https://d3vo8rtp78h2dc.cloudfront.net/Media/AssetLibrary/Ebook/14690/CBSE26-IX-PHY-M-2_Ch-4_Sound Waves-….pdf",
  "license": "U2ZySWk3NGxMeVVuaVJQQTZYR3F4emdvRHM0N0hicVU=" }
```

* The PDF is a plain public CloudFront object (~20 MB, HTTP range requests).
* It **is** encrypted — PDF 1.6, `Standard` security handler, `/V 1 /R 3 /Length 40`
  (40-bit RC4), with a **per-file random user password**.
* `license` is that password, base64-encoded and regenerated per request.
  `base64decode(license)` → `SfrIi74lLyUniRPA6XGqxzgoDs47HbqU`.

**Static confirmation (REA evidence `ev_4681000b50b6520513fe349501b52467f0f18650b9431233ec0e13c74cb26484`,
authority `shipped-artifact`).** In chunk `8129-e958a78455a0f290.js` the reader component
destructures `{url, license}` (source offsets 10377, 13144, 26581) and hands the decoded
value to pdf.js through react-pdf's password callback:

```js
onPassword: e => e(atob(license))     // column 11139
```

So the reader is not "unlocking" anything clever — pdf.js simply receives the password.
`scripts/pdf-unlock.py` does the same thing offline with pikepdf/libqpdf and rewrites the
file with `/Encrypt` removed, so the PDFs in `…/ebooks/` open in any viewer without a prompt.
The password is also recorded per file in `manifest.json` and `PASSWORDS.txt` (the originals
are re-fetchable and still open with it).

---

## 4. Video delivery

`?asset_source=CMS&asset_type=video` returns:

```json
{ "hls": "https://d3vo8rtp78h2dc.cloudfront.net/Media/SOE/233362204/hls/233362204.m3u8",
  "video_type": "ENCRYPTED_ENCODED",
  "auth_token": "<RS256 JWT, jti=ITutor-preview, asset_id=78448, 5-minute expiry>",
  "segments": [ { "title": "...", "start_time": 1, "end_time": 475 } ] }
```

`asset_source` is **required** (`CMS`); omitting or guessing it returns
`400 {"message":"Invalid Params"}`. Ebooks conversely require `asset_source` to be empty.

### Manifest ladder

```
master.m3u8
├── 240p/index.m3u8   BANDWIDTH=655600    RESOLUTION=426x240
├── 480p/index.m3u8   BANDWIDTH=1460800   RESOLUTION=854x480
└── 720p/index.m3u8   BANDWIDTH=3440800   RESOLUTION=1280x720     <- Foundation packages
720p + 1080p (1920x1080)                                            <- Olympiad packages
```

The master playlist is **public** (no cookie, no token). The highest rendition the CDN
serves is 1080p for olympiad content and 720p for foundation content — there is no
higher tier to ask for, so "maximum resolution" = the highest `RESOLUTION=` in the master.

### Encryption

Each variant playlist carries one AES-128 key:

```
#EXT-X-KEY:METHOD=AES-128,URI="https://keygen.aakash.ac.in/getLicense",IV=0x49dac396d02c472ab6b770c436da8d16
```

The `.ts` segments themselves are **public CloudFront objects**. Only the key is gated, and
the licence server wants three things:

```
GET https://keygen.aakash.ac.in/getLicense
    assetid:       78448
    authorization: <auth_token from the asset descriptor>
    origin:        https://www.aakash.ac.in
-> 200, 16 raw bytes  (the AES-128 key)
```

Missing `origin` → `400 {"error":"origin is missing"}`; missing `assetid` → `400 {"error":"AssetId missing"}`.

**Static confirmation.** The player is Shaka (`c.Player`, `c.polyfill.installAll()`,
`NetworkingEngine`) and it registers a request filter that stamps the key request
(`chunk 01ad2ff4.069c95eb657d76d2.js`, offset ~929,700):

```js
if (e == c.net.NetworkingEngine.RequestType.KEY) {
  let e = { assetId: …, authorization: K.current?.authToken ?? "", source: … };
  for (let n in e) t.headers[n] = e[n];
}
```

REA records this chunk as evidence `ev_bbc9086b59ec0fe23876156e339a54b3a8dd749762bba0e49f0409860e222fab`
(authority `shipped-artifact`, 307,997 AST nodes). That projection reports
`coverage.status = "partial"` with 20,000 truncated call/object-flow unknowns — expected for a
single 932 KB minified bundle — so the citation above is the source text at that offset read
directly, with REA confirming the artifact identity rather than the flow.

Because `auth_token` expires in 5 minutes, the descriptor is fetched **immediately before**
downloading a video; the key is fetched **first**, then segments run in parallel (the key
never expires once issued).

---

## 5. Resulting download strategy

Ebook  → `GET descriptor` → `GET url` (PDF bytes) → `pikepdf` decrypt with `license` → done.

Video  → `GET descriptor` → fetch key (3 headers) → fetch master + variant playlist →
         pick highest `RESOLUTION` → download N `.ts` in parallel →
         write a local playlist referencing a local `key_*.key` file →
         `ffmpeg -allowed_extensions ALL -i local.m3u8 -c copy -bsf:a aac_adtstoasc -f mp4 out.part`
         → rename. Result: H.264 + AAC MP4, correct duration, verified by decoding.

Nothing is re-encoded, so the output is bit-for-bit the CDN's encode.

---

## 6. Evidence index (see also 7-9 above)

| Artifact | What it holds |
|---|---|
| `artifacts/probe-*.json` | raw request/response ledgers per page and DOM dumps |
| `artifacts/probe-asset-75835-*.json` | ebook open: 22 media exchanges incl. PDF range requests |
| `artifacts/rea-reader.json` | REA evidence `ev_4681000b…`, 3 chunks, 43,613 AST nodes, 156 findings |
| `artifacts/rea-js.json` | REA evidence `ev_f0e9254f…`, whole 43-chunk bundle (hit a result-budget cap) |
| `artifacts/rea-player.json` | REA evidence `ev_bbc9086b…` for the Shaka player chunk (coverage: partial) |
| `data/packages.json`, `data/catalog.json` | catalogue snapshots |
| `data/*/manifest.json` | per-chapter provenance: ids, ids of assets, sha256, resolution, password |

---

## 7. Session lifecycle (important)

The access token is short-lived (~2 minutes) and **not** refreshable from a cookie.
Observed sequence on every page load:

```
GET  /prod/sess/api/v1/user/            401   (cookie token is stale)
GET  /prod/sess/api/v1/user/session/    401
POST /prod/sess/api/v2/user/session/    200   (only with psid+mobile + password in the body)
```

`POST /prod/sess/api/v2/user/session/` body:

```json
{"psid_or_mobile":"…","password":"…","country_code":"+91","profile":"student"}
```

and the response carries `data.accessToken` / `data.refreshToken`. A token copied out
of the cookie jar is therefore usually the *pre-login* value and 401s; the usable one is
the `accessToken` in that response. `refreshToken` exists but no endpoint consumes it —
re-posting credentials is the refresh. `aakash.py` therefore re-logins automatically on
401/403 whenever the password is known.

Because the token expires during long runs, segments (public) and key URLs
(`auth_token`, 5-minute JWT) are fetched immediately after their descriptor.

---

## 8. Practice questions (question bank)

Practice assets are not files — they are live tests rendered by
`https://practice.aakash.ac.in/testpanel/index.html`, launched from
`/prod/chl/api/v1/itutor/qbank/config/` (`{heartbeat, url, analytics_url}`) with the
token in the query string.

```
POST /prod/chl/api/v1/itutor/user/qbank/attempt/
     {"attempt_id":null,"course_id":"…","subject_id":"…","node_id":"<chapter>",
      "asset_id":"<practice asset>","package_id":"…","test_id":"…","filter":"start"}
     -> {"data":{"attempt_id":"…"}}

GET  /prod/chl/api/v1/itutor/qbank/{assetId}/questions/?attempt_id=…&course_id=…&feature=
     &firstUnattemptedQuestions=0&language=EN&limit=10&node_id=…&offset=0&test_id=…
     -> questions[]: id, text (HTML), choices[{text, choiceId, is_answer, explanation}],
        type (SCMCQ), difficulty, answer[], topic_id, video_solutions[], ai_hints[]
```

The answer key (`answer`, `choices[].is_answer`) and AI hints come back with the paper,
so a full solution copy needs no separate submission step. Practice assets without a
`test_id` (Micro Assignment, Adv. Level QB) carry no paper and are skipped.

---

## 9. Watermarks and fingerprints — measured, not assumed

| Surface | Finding |
|---|---|
| eBook PDFs | no watermark annotations (`/Annots` empty), no per-user text; metadata is only Adobe InDesign producer/creator + XMP. Only the RC4 layer marks the file. |
| Videos | no per-user burnt-in ID. A constant bright patch is detectable at the lower-left (≈ x145–203, y588–636 at 720p) across different videos — consistent with a small static logo. |
| Practice HTML | branding is only page chrome; question bodies are clean. |

So "stripping" is: PDF → drop docinfo/XMP/watermark annotations; video → remux with
`-map_metadata -1` (lossless) and, optionally, auto-detected `delogo` (the only lossy
step, CRF-controlled); HTML → drop footer/brand rows.

---

## 10. Overlay geometry (the numbers `--strip visual` uses)

The video overlay is a fixed graphic in the **top-right corner**: a small logo above a
copyright line. It is identical in every frame of every video, which is what makes it
detectable: sample ~4 frames from 2-3 different videos, keep pixels that stay bright in
*all* of them, restrict to the four corner bands, and cluster rows/columns into boxes.

| measurement (1080p source) | value |
|---|---|
| logo box | `x=1761 y=7 w=61 h=44` |
| copyright line | `x=1678 y=121 w=227 h=18` |
| merged delogo boxes | `96x44+1120+2` and `153x50+1113+43` at 720p |
| effect of removal | edge energy inside the boxes 20.4 / 53.6 → 0.6 / 1.5; rest of the frame differs by 0.01% |

Re-encode settings: `libx264 -preset veryfast -crf 20 -pix_fmt yuv420p`, audio copied,
`-map_metadata -1`. Measured 0.35x realtime for 720p (0.82x with `-preset slow`), which is
the only lossy step in the whole pipeline. Detection results are cached in
`<leaf>/.overlay.json` and per-file strip state in `<leaf>/.sanitized.json` so nothing is
ever encoded twice.

## 11. Login payload, exactly

PSID and mobile use the **same** endpoint but not the same body. Sending `country_code`
with a PSID makes the handler answer `500 {"data":null,"message":"Something went wrong!"}`;
sending an 11-character PSID into the mobile-length field truncates it and yields
`400 … seems to be incorrect`. Working bodies:

```json
{"psid_or_mobile":"00014243774","password":"…","profile":"student"}                    // PSID
{"psid_or_mobile":"9015943385","password":"…","country_code":"+91","profile":"student"} // mobile
```

Headers: `content-type: application/json` **and** `x-client-id: a6fbf1d2-…`. Without
`x-client-id` the same body returns 500. The response carries `access_token`,
`refresh_token`, `web_session_key`/`web_session_value` (the `SSESS…` cookie) and
`aakash_login_value`; the client stores the cookie itself so the token is enough.

## 12. Portability notes

Windows consoles default to cp1252, so the tool forces UTF-8 on stdout/stderr, enables
VT100 sequences through `SetConsoleMode` when available, and falls back to ASCII glyphs
otherwise. Folder picking uses tkinter when a display exists and falls back to a typed
path. `--diagnose` reports ffmpeg/pikepdf/reportlab/numpy availability and then really
downloads one asset of each kind, so "it downloaded nothing" is answerable in one command.

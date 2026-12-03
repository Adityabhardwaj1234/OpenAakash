# Usage

Two entry points, one engine.

| Tool | Shape | Use it when |
|---|---|---|
| `aakash.py` | single self-contained file | you want to hand it to someone: it needs nothing but Python |
| `run.py` | wires every script in the repo together | you want the full flow, with each step inspectable |

Both drive the same `AakashClient` / `Downloader` classes and produce the same folder
layout, so a library cloned by one is resumable by the other.

---

## 1. Prerequisites

```bash
python -m pip install pikepdf reportlab numpy pillow     # everything optional except ffmpeg
```

* **ffmpeg** — needed for every video. Found via `FFMPEG=…`, `PATH`,
  `node_modules/ffmpeg-static`, `imageio-ffmpeg`, `~/.aakash/bin` and the usual system
  locations. If it is missing the tool offers to fetch a static build
  (`--install-ffmpeg` does it non-interactively), and videos fail *before* any bytes are
  downloaded rather than after.
* **pikepdf** — eBook decryption and PDF watermark removal. Without it the PDF is still
  saved, just still locked and watermarked.
* **reportlab** — practice PDFs. Without it you get the HTML replica only.
* **numpy + pillow** — automatic overlays detection for `--strip visual`.
* **tkinter** — the native folder picker (falls back to typing a path).

Check a machine in one command:

```bash
python aakash.py --diagnose
```

It prints a table of what is present and then really downloads one video, one eBook and
one practice paper, listing the files it wrote. If a device "downloads nothing", this
says which component is missing instead of leaving you with empty folders.

---

## 2. Credentials

Either a `.env` next to the script:

```ini
PSID=00014243774
PASSWORD=your-password
```

…or environment variables `AAKASH_PSID` / `AAKASH_PASSWORD`, or `--psid` / `--password`,
or `--token` to reuse a captured session. `.env` is git-ignored; `.env.example` is the
template. With nothing configured the tool prompts for both (password is not echoed).

The session token is cached in `.aakash_session.json` (mode 0600) and re-issued
automatically on `401`, so a long run never dies halfway.

---

## 3. `aakash.py` — the standalone tool

```bash
python aakash.py            # numbered wizard, end to end
python aakash.py --list     # catalogue only: modes · classes · subjects · chapters
```

The wizard is **number-only**: every menu — including `all` and `none` — is an entry in
the list, and every prompt takes several numbers:

```
Modes
  #  mode         title                         class     subjects
  1  9-basic      Class 9 CBSE for Foundation   class 9   7
  2  9-advanced   Class 09 for Olympiad-CBSE    class 9   8
  3  10-basic     Class 10 CBSE for Foundation  class 10  7
  4  10-advanced  Class 10 for Olympiad-CBSE    class 10  8
  5  all   - select everything
  0  none  - select nothing
? Modes (e.g. 1 3 5, or 2-4) [1-4]:
```

So `1 3 5`, `2-4`, `7 9 11`, or `0` all work, at every level (modes, subjects,
chapters, kinds, formats).

The classes shown are the **mode's** class, not the account's — a class 9 student who
also sees class 10 material gets both listed correctly.

Options, in order:

1. **Output folder** — the file explorer opens; type a path if it is unavailable.
2. **Kinds** — videos / eBooks / practice (any combination, or none).
3. **Quality cap** — 240 / 480 / 720 / 1080 / best (the ladder above the cap is ignored).
4. **Strip level** — `none` / `metadata` / `visual` (default `visual`, see §5).
5. **eBook password** — remove it or keep it (only asked when eBooks were chosen).
6. **Practice formats** — HTML, PDF, both (only asked when practice was chosen).
7. **Parallelism** and an optional **duration cap** (only asked when videos were chosen).

Questions you skipped are not asked: choosing only eBooks goes straight from the strip
level to the summary.

Then a summary table with per-subject counts and an estimated size, and a final menu:
start / change selection / quit. Downloads show a pip-style bar:

```
  downloading / [=========>            ]  38%  1.04GB/2.73GB  1.7MB/s  11:20  41/163  09-pitch.mp4
```

and finish with a per-chapter table (videos, eBooks, practice, bytes, failures).

### Non-interactive

```bash
python aakash.py --psid 00014243774 --package 9-basic --subject physics --chapter 4 -y
python aakash.py --package 10-basic --subject chemistry --chapter 3-5 --kinds ebook -y
python aakash.py --dry-run --package 9-advanced --subject biology -y     # estimate only
```

| flag | default | meaning |
|---|---|---|
| `--package` | – | mode folder or id; repeatable |
| `--subject` | all | subject folder; repeatable |
| `--chapter` | all | chapter number, id or name fragment; repeatable |
| `--kinds` | `video,ebook,practice` | what to fetch |
| `--max-height` | best | rendition cap |
| `--max-minutes` | 0 | skip videos longer than N minutes |
| `--limit` | 0 | keep at most N assets of each kind per chapter (trials) |
| `--strip` | `visual` | `none` / `metadata` / `visual` |
| `--no-strip-html` | off | keep comments/branding in practice HTML |
| `--formats` | `html,pdf` | practice output |
| `--parallel` | 2 | videos at once |
| `--no-decrypt` | off | keep eBook PDFs encrypted |
| `--force` | off | re-download even if present |
| `--verify` | off | re-hash existing files against their manifest |
| `--browse` | off | pick the output folder in the file explorer |
| `--out` | `library` | output root |
| `--install-ffmpeg` | off | fetch a static ffmpeg into `~/.aakash/bin` |
| `--diagnose` | off | environment table + one-asset trial |
| `--selftest` | off | 19 offline checks (no network) |

---

## 4. `run.py` — the wired runner

Runs the repo as a pipeline and leaves state on disk at every step:

```
auth → catalogue → selection → media → practice → sanitize → report → verify
```

```bash
python run.py                                       # interactive wizard
python run.py --yes --mode 9-basic --subject physics --chapter 4 --out library
python run.py --strip visual --kinds video --limit 2 # trial: two videos, overlay removed
python run.py --browser-login                        # force the Chromium login
python run.py --only sanitize                        # re-run one stage
python run.py --verify                               # re-hash everything
```

It uses `aakash.py` for the work, `scripts/login.mjs` when an account needs an OTP, and
`pipeline/stage*.py` for sanitize/report, sharing `pipeline/state/*.json` between them.
`--browser-login`, `--evidence` (refresh the REA dumps in `artifacts/`) and the stage
filters are runner-only; everything else mirrors `aakash.py`.

The pipeline stages can also be used alone:

```bash
python pipeline/stage2_catalog.py --mode 9-basic
python pipeline/stage4_media.py --kind ebook
python pipeline/stage6_sanitize.py --mode visual --crf 20
python pipeline/stage7_report.py --out library
```

| stage | reads | writes |
|---|---|---|
| 1 `auth` | flags / `auth/token.json` | `state/auth.json` |
| 2 `catalog` | `state/auth.json` | `state/catalog.json` |
| 3 `select` | `state/catalog.json` | `state/selection.json` |
| 4 `media` | auth + selection | media files, `state/manifest.json` |
| 5 `practice` | auth + selection | HTML/PDF, `state/practice.json` |
| 6 `sanitize` | manifests | `state/sanitize.json` |
| 7 `report` | all of the above | `state/report.json`, `<out>/INDEX.md` |

---

## 5. Strip levels

Cumulative, applied at download time and remembered per file in `.sanitized.json`, so a
re-run never re-encodes what is already clean.

| level | video | eBook PDF | practice HTML |
|---|---|---|---|
| `none` | untouched | untouched | untouched |
| `metadata` | remux, `-map_metadata -1` (lossless, no re-encode) | docinfo + XMP removed | generator comments removed |
| `visual` | + overlay box(es) blurred with `delogo`, re-encoded (only lossy step) | + `/Artifact /Subtype /Watermark` blocks and watermark annotations removed, text untouched | + footer/branding lines removed |

Facts behind the video step, measured on the library: the overlay sits in the top-right
corner (logo ~`0.875W,0.004H,0.075W,0.062H`, copyright line below it), is identical in
every frame of every video, and is detected by comparing frames across clips. Detection
result for 1080p: `96x44+1120+2` and `153x50+1113+43` at 720p. Removing it drops the
edge energy inside those boxes from ~20 and ~54 to ~1 (i.e. the pixels are gone) while
the rest of the frame stays pixel-identical.

`visual` costs CPU: ~0.35x realtime per video at `-preset veryfast -crf 20` (a 6-minute
720p lecture ≈ 2 minutes). `metadata` costs nothing.

---

## 6. Output layout

```
<out>/<mode>/<subject>/videos/ch04-sound-waves-…/01-production-and-propagation-of-sound.mp4
<out>/<mode>/<subject>/ebooks/ch04-sound-waves-…/48-nsejs-physics-ch-7-wave-motion-and-sound.pdf
<out>/<mode>/<subject>/practice/ch04-sound-waves-…/01-jcaps-01-sound-class-09.html
                                                  /01-jcaps-01-sound-class-09.pdf
                                                  /img/01-01.png          (question figures)
                                                  /manifest.json
                                                  /.sanitized.json        (per-file strip level)
```

Only the kinds you asked for get folders — cloning eBooks alone leaves no empty
`videos/` or `practice/` behind, and a folder is created only once it holds a file.

Each leaf has its **own** `manifest.json` (only the files that live there) with ids,
source URLs, sha256, resolutions, page counts and the per-file PDF password, plus
`.sanitized.json` recording what was stripped. Multi-track olympiad subjects get a
suffix (`physics`, `physics-injso`) so nothing collides.

---

## 7. Resume, verify, repair

* Re-running is safe: finished files are skipped, `.part` leftovers are replaced,
  `--force` starts over.
* `--verify` re-hashes everything a manifest claims and prints only problems.
* Video check: `ffmpeg -i file.mp4 -f null -` (decodes every frame, exits 0).
* eBook check: `python -c "from pypdf import PdfReader as R; r=R('f.pdf'); print(r.is_encrypted, len(r.pages))"`.
* Locked PDFs: the password sits in `manifest.json` and `PASSWORDS.txt`; it is
  `base64(license)` from that asset's descriptor and never changes per file.

---

## 8. Troubleshooting

| symptom | cause / fix |
|---|---|
| no videos at all, eBooks fine | ffmpeg missing — the run says so up front; accept the offer or run `--install-ffmpeg` |
| folders contain only `manifest.json` | nothing was written — run `--diagnose`; usually a duration cap (`--max-minutes`) filtered every video |
| a file is blank / 0 bytes | it is re-fetched automatically once and then reported as failed instead of being kept |
| `login failed: … incorrect` | wrong credential, or the account needs an OTP: use `run.py --browser-login` once |
| `401 Invalid Session ID` mid-run | token expired; the client re-logins by itself when it has the password |
| `ffmpeg not found` | install ffmpeg, `npm i` for ffmpeg-static, or set `FFMPEG=` |
| eBooks still locked | `pikepdf` missing (password is still recorded) |
| no practice PDF | `reportlab` missing; HTML is still produced |
| overlay still visible | the level was `metadata`; use `--strip visual` |
| `cannot reach …` | DNS/network: check VPN/firewall, the message names the host |
| `?` characters in chapter names | console not UTF-8; the tool forces it when it can, otherwise falls back to ASCII safely |

---

## 9. As a library

```python
from aakash import AakashClient, Downloader, Options

client = AakashClient(psid="…", password="…", session_file=".aakash_session.json")
client.login()

pkg = client.package("9-basic")
subject = client.subject(pkg, "physics")
chapters = client.chapters(pkg, subject)
print([(c["sequence"], c["name"]) for c in chapters][:3])

opts = Options(out_dir="library", kinds=("video", "ebook"), strip="visual",
               max_height=1080, video_concurrency=3)
dl = Downloader(client, opts)
dl.chapter(pkg, subject, chapters[3])
print(dl.stats, dl.results)
```

Useful names: `Package`, `Subject`, `Question`, `Option`, `Variant`, `Options`,
`Progress`, `Hls`, `Downloader`, `ConsoleApp`, `check_deps`, `preflight`, `verify_library`,
`detect_logo_box`, `delogo_mp4`, `pdf_sanitize`, `html_sanitize`, `secure_write`.

---

## 10. Safety and manners

* Keep-alive connections, 16-socket cap, `Retry-After` honoured, exponential backoff with
  jitter — no burst hammering.
* Browser-shaped headers and a normal TLS stack, so traffic matches the web app.
* Only the metadata API and the licence endpoint need the session; CDN objects are public.
* Credentials live in `.env` (git-ignored) and the token cache is `0600`; nothing is
  committed. Logs print a redacted token (`77e7...8ff6`).
* `--parallel` above ~4 mostly competes with itself; the CDN caps around 1.7 MB/s per
  client here.

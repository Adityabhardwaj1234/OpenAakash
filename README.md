# OpenAakash

A working clone of the Aakash iTutor study library — videos, eBooks and practice
question papers — plus the reverse-engineered map of how the LMS actually delivers them.

Built against the **modern** LMS (`www.aakash.ac.in/lms` + `practice.aakash.ac.in`); the
legacy `learn.aakashitutor.com` host is not used.

```
9-basic/physics/videos/ch04-sound-waves-characteristics-and-applications/01-production-and-propagation-of-sound.mp4
9-basic/physics/ebooks/ch04-sound-waves-characteristics-and-applications/48-nsejs-physics-ch-7-wave-motion-and-sound.pdf
9-basic/physics/practice/ch04-sound-waves-characteristics-and-applications/01-jcaps-01-sound-class-09.html
9-basic/physics/practice/ch04-sound-waves-characteristics-and-applications/01-jcaps-01-sound-class-09.pdf
```

## Quick start

```bash
python -m pip install pikepdf reportlab numpy pillow    # optional extras
cp .env.example .env      # then put your PSID and password in .env

python aakash.py --diagnose     # what this machine can do + a real one-asset trial
python aakash.py --install-ffmpeg   # only if the diagnostics say ffmpeg is missing
python aakash.py                # numbered wizard: modes → subjects → chapters → options
```

No `.env`? It prompts. On another person's machine only `python aakash.py` is needed —
one file, no imports beyond the stdlib (extras are optional and reported up front).

Non-interactive:

```bash
python aakash.py --package 9-basic --subject physics --chapter 4 --strip visual -y
python run.py    --mode 9-basic --subject physics --chapter 4 --out library -y
```

## Documentation

| Document | Contents |
|---|---|
| **[docs/USAGE.md](docs/USAGE.md)** | every flag, the numbered menus, strip levels, output layout, resume/verify, troubleshooting, library API |
| **[docs/system-analysis.md](docs/system-analysis.md)** | the delivery system: routes, HLS ladder, key server, PDF password scheme, session lifecycle, question bank, watermark evidence |
| **[example-clone/](example-clone/)** | a finished sample to inspect: watermark-free video, decrypted eBooks, both practice formats |

## What gets pulled

* **Videos** — HLS, highest rendition the CDN offers (720p on foundation tracks, 1080p on
  olympiad), AES-128 keyed, stream-copied to MP4. Never re-encoded unless you ask for
  overlay removal.
* **eBooks** — native PDFs; the per-file RC4 password is fetched and removed, the visible
  Aakash watermark is deleted from the content stream, and the password is kept in
  `manifest.json` + `PASSWORDS.txt`.
* **Practice** — question, options, answer key, explanations and AI hints, with figures
  downloaded locally, rendered twice: a self-contained HTML replica of the test panel and
  a print-ready PDF.

Every leaf gets a `manifest.json` (ids, source URLs, sha256, resolutions, page counts) and
a `.sanitized.json` (what was stripped), so re-runs skip finished files and never re-encode
what is already clean.

## The two tools

**`aakash.py`** — one self-contained file: `AakashClient` + `Downloader` + numbered wizard
+ library API. Everything else in the repo is optional around it.

**`run.py`** — wires the whole repo together: password login with a browser fallback
(`scripts/login.mjs`), live catalogue, selection, media, practice, `pipeline/stage*.py`
for sanitize/report, then a sha256 verify. State lands in `pipeline/state/` at each step.

## Strip levels

| | video | eBook | practice HTML |
|---|---|---|---|
| `none` | as served | as served | as served |
| `metadata` | metadata remuxed away (lossless) | docinfo + XMP gone | comments gone |
| `visual` (default) | + burnt-in overlay blurred (`delogo`) | + `/Artifact /Subtype /Watermark` logo removed | + branding footer gone |

Measured, not assumed: the video overlay is a constant top-right box (detected by
comparing frames across clips), and removing it takes the edge energy inside that box
from ~20/~54 down to ~1 while the rest of the frame stays pixel-identical.

## Status

`9-basic/physics` chapter 4 — *Sound Waves: Characteristics and Applications* — complete:
30 videos (720p/1080p), 4 eBooks (15/9/30/14 pages, decrypted, watermark-free) and the
chapter's 4 practice papers (35 questions). A trimmed copy — 2 videos, all eBooks, all
practice papers — lives in `example-clone/`, already stripped.

## Repo layout

```
aakash.py                 standalone tool + library (no local imports)
run.py                    runner that wires every script in the repo
pipeline/                 seven chained stages + shared JSON state
scripts/                  browser-side helpers (login, probes, REA capture, JS snapshot)
docs/                     system analysis + usage
config/packages.json      package id -> folder mapping
artifacts/                captured evidence: network ledgers, REA dumps, frames
re/                       snapshotted LMS JavaScript used as REA input
example-clone/            sample output
```

Credentials are never committed: `.env`, `auth/`, `data/`, `logs/`, `pipeline/state/` are
ignored, and `.env.example` is the template.

## Credit

Reverse-engineered for personal study use from a legitimate student enrolment. Aakash
content remains the property of Aakash Educational Services Ltd.

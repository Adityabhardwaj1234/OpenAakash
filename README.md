# OpenAakash

A working clone of the Aakash iTutor study library — videos, eBooks and practice
question sets — plus the reverse-engineered map of how the LMS actually delivers them.

Built against the **modern** LMS (`www.aakash.ac.in/lms` + `practice.aakash.ac.in`); the
legacy `learn.aakashitutor.com` host is not used.

```
9-basic/physics/videos/ch04-sound-waves-characteristics-and-applications/01-production-and-propagation-of-sound.mp4
9-basic/physics/ebooks/ch04-sound-waves-characteristics-and-applications/51-fdn-09-phy-sound-waves-….pdf
9-basic/physics/practice/ch04-sound-waves-characteristics-and-applications/01-jcaps-01-sound-class-09.html
9-basic/physics/practice/ch04-sound-waves-characteristics-and-applications/01-jcaps-01-sound-class-09.pdf
```

## Documentation

| Document | Contents |
|---|---|
| **[docs/system-analysis.md](docs/system-analysis.md)** | the delivery system: API routes, HLS ladder, AES-128 key server, PDF password scheme, session lifecycle, question bank, watermark findings, REA evidence IDs |
| **[docs/USAGE.md](docs/USAGE.md)** | every flag of both tools, library API, output layout, resume/verify, troubleshooting |
| **[example-clone/](example-clone/)** | a finished sample (2 videos + eBooks + practice sets) showing the exact layout |

## Tools

**`aakash.py`** — standalone, importable, interactive. Signs in with PSID/mobile +
password, lists the modes the account can see, lets you pick modes → subjects → chapters →
asset kinds, shows a size estimate, then downloads with live progress.

```bash
python -m pip install pikepdf reportlab      # eBook decryption + practice PDFs
python aakash.py
```

**`pipeline/`** — the same engine as seven chained, individually re-runnable stages that
pass JSON state through `pipeline/state/`:

```bash
python pipeline/run_all.py --yes --mode 9-basic --subject physics --chapter 4 --out library
```

Both need **ffmpeg** on `PATH` (or `FFMPEG=…`). Neither re-encodes video unless you ask
for watermark removal.

## What gets pulled

* **Videos** — HLS, highest rendition the CDN offers (1080p on olympiad tracks, 720p on
  foundation), AES-128 keyed, stream-copied to MP4. Never re-encoded by default.
* **eBooks** — native PDFs; the per-file RC4 password is fetched, the layer stripped, and
  the password kept in `manifest.json` + `PASSWORDS.txt`.
* **Practice** — question, options, answer key, explanations and AI hints, rendered twice:
  a self-contained HTML replica of the test UI and a print-ready PDF.

Every leaf gets a `manifest.json` with ids, source URLs, sha256, resolutions and page
counts. Finished files are skipped on re-run; interrupted ones resume.

## Session

The access token lives about two minutes, so the tools log in per run and `aakash.py`
re-authenticates automatically on `401` when it has the password.
`node scripts/login.mjs` does a browser login (for OTP/captcha accounts) and caches a
token in `auth/token.json`, which both tools accept via `--token`.

## Status

`9-basic/physics` chapter 4 — *Sound Waves: Characteristics and Applications* — complete:
30 videos (720p/1080p, 2.96 GB), 4 eBooks (15/9/30/14 pages, decrypted), and the practice
sets for that chapter. A trimmed copy lives in `example-clone/`; the full run is not
committed (see `.gitignore`).

## Layout of this repo

```
aakash.py                 standalone tool / library
pipeline/                 chained stages + shared JSON state
scripts/                  browser-side tools (login, probes, API calls, JS snapshot, REA fetch)
docs/                     system analysis + usage
config/packages.json      package id -> folder mapping
artifacts/                captured evidence: network ledgers, REA JSON, frames
re/                       snapshotted LMS JavaScript used as REA input
example-clone/            sample output
```

## Credit

Reverse-engineered for personal study use from a legitimate student enrolment. Aakash
content remains the property of Aakash Educational Services Ltd.

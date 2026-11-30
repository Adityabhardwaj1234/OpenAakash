# Usage

Two tools ship here. Both talk to the same API, produce the same folder layout, and
share `aakash.py` as the engine.

| Tool | Shape | Use it when |
|---|---|---|
| `aakash.py` | one file, interactive | you want to click through a selection and download |
| `pipeline/` | seven chained stages | you want each step inspectable/resumable in a shell pipeline |

Everything needs **ffmpeg** on `PATH` (or `FFMPEG=/path/to/ffmpeg`). eBook decryption
needs `pikepdf`, practice PDFs need `reportlab`, automatic watermark-box detection needs
`numpy` + `pillow`:

```bash
python -m pip install pikepdf reportlab numpy pillow
```

---

## 1. `aakash.py` — interactive installer

```bash
python aakash.py
```

Then:

1. **Sign in** — PSID/mobile and password (`getpass`, not echoed). The token is cached in
   `.aakash_session.json` (mode 0600) so later runs skip the prompt while it lasts.
2. **Modes** — every package the account can see, e.g. `1) 9-basic  2) 9-advanced
   3) 10-basic  4) 10-advanced`. `1,3` or `all`.
3. **Subjects** — per mode, with chapter counts.
4. **Chapters** — per subject, numbered, with a green `have` mark on anything already
   cloned and a `videos/ebooks/practice` count column.
5. **Options** — output folder, asset kinds, max height, strip mode, decrypt, practice
   formats, parallelism, optional duration cap.
6. **Summary** — per-row asset counts and an estimated total size, plus the exact option
   set. Then `[s]tart / [e]dit options / [c]hange selection / [q]uit`.
7. **Download** — live progress (files, bytes, speed, elapsed, current segment) and a
   closing line with files, size, skipped and failed counts.

### Flags (skip the prompts)

```bash
python aakash.py --list                                     # catalogue only
python aakash.py --psid 00012345678 --dry-run --package 9-basic --subject physics -y
python aakash.py --psid … --package 9-basic --subject physics --chapter 4 -y
python aakash.py --token <access-token> --package 10-basic --subject chemistry --chapter 3-5 -y
```

| flag | default | meaning |
|---|---|---|
| `--package` | – | mode folder or id; repeatable |
| `--subject` | all | subject folder; repeatable |
| `--chapter` | all | chapter number, id or name fragment; repeatable |
| `--kinds` | `video,ebook,practice` | asset kinds |
| `--max-height` | best | rendition cap (240/480/720/1080); best is chosen otherwise |
| `--max-minutes` | 0 | skip videos longer than N minutes (size control) |
| `--strip` | `metadata` | `none` / `metadata` (lossless) / `visual` (delogo re-encode) |
| `--formats` | `html,pdf` | practice output formats |
| `--parallel` | 2 | videos downloaded at once |
| `--no-decrypt` | off | keep eBook PDFs encrypted |
| `--force` | off | re-download even if present |
| `--out` | `library` | output root |
| `--session` | `.aakash_session.json` | token cache path |
| `--dry-run` | off | estimate only |
| `--yes` / `-y` | off | never prompt |

With `--yes` and no `--package`, the tool still runs the interactive selector.

---

## 2. `pipeline/` — chained stages

Each stage is its own program, reads the previous stage's JSON from `pipeline/state/`,
and writes its own. Anything can be re-run in isolation; nothing is hidden in memory.

```bash
python pipeline/run_all.py                                  # whole chain, interactive
python pipeline/run_all.py --yes --mode 9-basic --subject physics --chapter 4 --out library
python pipeline/run_all.py --from media --to report --out library
python pipeline/run_all.py --only sanitize --strip visual
```

| stage | reads | writes |
|---|---|---|
| 1 `auth` | flags / `auth/token.json` | `state/auth.json` |
| 2 `catalog` | `state/auth.json` | `state/catalog.json` |
| 3 `select` | `state/catalog.json` | `state/selection.json` |
| 4 `media` | `state/auth.json`, `state/selection.json` | media files, `state/manifest.json` |
| 5 `practice` | `state/auth.json`, `state/selection.json` | HTML/PDF, `state/practice.json` |
| 6 `sanitize` | `state/manifest.json`, `state/practice.json` | `state/sanitize.json` |
| 7 `report` | all of the above | `state/report.json`, `<out>/INDEX.md` |

Run one alone:

```bash
python pipeline/stage2_catalog.py --mode 9-basic
python pipeline/stage4_media.py --kind ebook
python pipeline/stage6_sanitize.py --mode visual --crf 17
```

---

## 3. As a library

```python
from aakash import AakashClient, Downloader, Options

client = AakashClient(psid="00014243774", password="…", session_file=".aakash_session.json")
client.login()                                  # or AakashClient(token="…")

for pkg in client.packages():                   # every visible mode
    print(pkg.dir, pkg.title, [s.dir for s in pkg.subjects])

physics = client.subject(client.package("9-basic"), "physics")
for chapter in client.chapters(client.package("9-basic"), physics):
    print(chapter["sequence"], chapter["name"])

opts = Options(out_dir="library", kinds=("video", "ebook"), max_height=1080,
               strip="visual", video_concurrency=3)
Downloader(client, opts).chapter(client.package("9-basic"), "physics", "Sound Waves")
```

Credentials may also come from `AAKASH_PSID` / `AAKASH_PASSWORD`, so a wrapper script can
build the client with no arguments:

```python
import os, aakash
os.environ["AAKASH_PSID"] = "00014243774"
os.environ["AAKASH_PASSWORD"] = "…"
client = aakash.AakashClient(); client.login()
```

Useful objects: `Package`, `Subject`, `Question`, `Option`, `Variant`, `Options`,
`Progress`, `Hls`, `Downloader`, `ConsoleApp`.

---

## 4. Output layout

```
<out>/<mode>/<subject>/videos/ch04-sound-waves-…/01-production-and-propagation-of-sound.mp4
<out>/<mode>/<subject>/ebooks/ch04-sound-waves-…/51-fdn-09-phy-sound-waves-….pdf
<out>/<mode>/<subject>/practice/ch04-sound-waves-…/01-jcaps-01-sound-class-09.html
                                                    /01-jcaps-01-sound-class-09.pdf
                                                    /manifest.json
```

`manifest.json` in every leaf records package/subject/chapter ids, source URLs, sha256,
resolution ladder, page counts and the per-file PDF password. Multi-track olympiad
subjects get a suffix (`physics`, `physics-injso`) so nothing collides.

---

## 5. Resume, verify, repair

* Re-running the same command is safe: finished files are skipped, `.part` leftovers are
  replaced. `--force` re-downloads and keeps temp dirs.
* Verify a video: `ffmpeg -i file.mp4 -f null -` (decodes every frame, exits 0).
* Verify an eBook: `python -c "from pypdf import PdfReader as R; r=R('f.pdf'); print(r.is_encrypted, len(r.pages))"`.
* Missing passwords on locked PDFs: `PASSWORDS.txt` sits beside them; the value is
  `base64(license)` from that asset's descriptor and is stable per file.

---

## 6. Troubleshooting

| symptom | cause / fix |
|---|---|
| `login failed: … incorrect` | wrong credential, or the account needs an OTP — do a browser login (`node scripts/login.mjs`) once |
| `401 Invalid Session ID` mid-run | token lived ~2 min; re-run (it caches) or supply `--password` so it can re-login by itself |
| `ffmpeg not found` | install ffmpeg or set `FFMPEG=`; the repo also uses `node_modules/ffmpeg-static` |
| eBooks stay locked | `pikepdf` not installed (the password is still written to `PASSWORDS.txt`) |
| no practice PDF | `reportlab` not installed; HTML is still produced |
| `delogo` skipped | `numpy`/`pillow` missing, or no static logo patch found — pass nothing, it is best-effort |
| a chapter says `no test_id` | Micro Assignment / Adv. Level QB have no online paper to clone |

---

## 7. Notes on politeness and safety

* Keep-alive connections, a 16-socket cap, `Retry-After` honoured, exponential backoff
  with jitter — no burst hammering.
* Real browser header set (`Origin`, `Referer`, `sec-fetch-*`, `sec-ch-ua`) and a normal
  TLS stack, so the traffic looks like the web app.
* Only the licence endpoint and the metadata API need the session; CDN objects are public.
* `--parallel` above ~4 mostly competes with itself on one connection's bandwidth.

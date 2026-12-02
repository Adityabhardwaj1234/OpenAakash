#!/usr/bin/env python3
"""
stage 6 — strip metadata, copyright lines and watermarks from what stages 4/5 wrote.

Reads   : pipeline/state/manifest.json, pipeline/state/practice.json
Writes  : pipeline/state/sanitize.json  (per-file report; files are edited in place)

Modes per file:
  metadata  videos: remux copy with -map_metadata -1 (lossless, no re-encode)
            PDFs  : drop docinfo + XMP + watermark/stamp annotations
            HTML  : drop trailing copyright rows
  visual    additionally detect a burnt-in logo box and run ffmpeg delogo over it
            (re-encodes the video at CRF 18 — the only lossy step in the pipeline)

Run     : python pipeline/stage6_sanitize.py --mode metadata
          python pipeline/stage6_sanitize.py --mode visual --crf 17
"""
from __future__ import annotations

import argparse
import os
import re
import sys

import state
import aakash

COPYRIGHT = re.compile(r"(©|\(c\)|copyright|all rights reserved|aesl|aakash educational)", re.I)


def scrub_html(path: str) -> dict:
    """Remove footer lines that only carry branding/copyright."""
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    except OSError as exc:
        return {"file": path, "error": str(exc)}
    original = text
    text = re.sub(r'<footer>.*?</footer>', "", text, flags=re.S)
    lines = [ln for ln in text.splitlines() if not (COPYRIGHT.search(ln) and "<" in ln and len(ln) < 240)]
    out = "\n".join(lines)
    if out != original:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(out)
    return {"file": os.path.basename(path), "html_lines_removed": len(text.splitlines()) - len(lines)}


def sanitize_video(path: str, visual: bool, crf: int) -> dict:
    if visual:
        folder = os.path.dirname(path)
        clip = [p for p in sorted(fs for fs in os.listdir(folder) if fs.endswith(".mp4"))][:3]
        boxes = aakash.detect_logo_box([os.path.join(folder, c) for c in clip] or [path])
        if boxes:
            aakash.delogo_mp4(path, path + ".san.mp4", boxes, crf=crf)
            os.replace(path + ".san.mp4", path)
            return {"file": os.path.basename(path), "delogo_boxes": [list(b) for b in boxes],
                    "reencoded": True}
        return {"file": os.path.basename(path), "delogo_boxes": []}
    tmp = path + ".san.mp4"
    aakash.remux_mp4(path, tmp, strip_metadata=True)
    os.replace(tmp, path)
    return {"file": os.path.basename(path), "metadata_stripped": True}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="stage 6: sanitize")
    ap.add_argument("--mode", choices=("metadata", "visual"), default="metadata")
    ap.add_argument("--force", action="store_true", help="also redo already-clean files")
    ap.add_argument("--crf", type=int, default=20, help="x264 CRF for overlay removal")
    args = ap.parse_args(argv)

    files = []
    for stage in ("manifest", "practice"):
        data = state.load(stage) or {}
        for entry in data.get("entries", []):
            for key in ("videos", "ebooks"):
                for item in entry.get(key, []) or []:
                    if item.get("file"):
                        files.append(item["file"])
            if entry.get("file"):
                files.append(entry["file"])
            files.extend(entry.get("files") or [])

    if not files:
        print("nothing to sanitize — run stage 4/5 first", file=sys.stderr)
        return 1

    report = {"runAt": state.now(), "mode": args.mode, "results": []}
    for path in dict.fromkeys(files):
        if not os.path.exists(path):
            report["results"].append({"file": path, "missing": True})
            continue
        folder, name = os.path.dirname(path), os.path.basename(path)
        if not args.force and aakash.already_stripped(folder, name, args.mode):
            report["results"].append({"file": name, "skipped": "already " +
                                      str(aakash.sanitized_level(folder, name))})
            continue
        ext = os.path.splitext(path)[1].lower()
        try:
            if ext in (".mp4", ".mkv", ".webm"):
                res = sanitize_video(path, args.mode == "visual", args.crf)
            elif ext == ".pdf":
                res = aakash.pdf_sanitize(path, visual=args.mode == "visual")
            elif ext in (".html", ".htm"):
                res = aakash.html_sanitize(path, visual=args.mode == "visual")
            else:
                continue
            res["bytes"] = os.path.getsize(path)
            aakash.mark_sanitized(folder, name, args.mode)
            report["results"].append(res)
            print(f"  ~ {os.path.basename(path)}")
        except Exception as exc:
            report["results"].append({"file": path, "error": str(exc)})
            print(f"  ! {os.path.basename(path)}: {exc}", file=sys.stderr)

    state.save("sanitize", report)
    print(f"\nstage 6: {len(report['results'])} files processed ({args.mode}) -> {state.path('sanitize')}")
    return 0


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    raise SystemExit(main())

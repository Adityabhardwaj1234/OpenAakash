#!/usr/bin/env python3
"""
stage 7 — roll everything up into an index and a report.

Reads   : pipeline/state/{catalog,manifest,practice,sanitize}.json
Writes  : pipeline/state/report.json and <out>/INDEX.md

Run     : python pipeline/stage7_report.py
"""
from __future__ import annotations

import argparse
import os
import sys
from collections import Counter

import state
import aakash


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="stage 7: report")
    ap.add_argument("--out", default=None, help="also write INDEX.md here")
    args = ap.parse_args(argv)

    catalog = state.load("catalog") or {}
    manifest = state.load("manifest") or {}
    practice = state.load("practice") or {}
    sanitize = state.load("sanitize") or {}

    rows, per_mode, per_kind, seen = [], Counter(), Counter(), set()
    total_bytes = 0

    for entry in manifest.get("entries", []):
        for kind, key in (("video", "videos"), ("ebook", "ebooks")):
            for item in entry.get(key) or []:
                if not item.get("file") or item["file"] in seen:
                    continue
                seen.add(item["file"])
                size = item.get("bytes") or 0
                total_bytes += size
                per_mode[entry["mode"]] += size
                per_kind[kind] += size
                rows.append([entry["mode"], entry["subject"], entry["chapter"]["name"],
                             kind, os.path.basename(item.get("file") or "?"),
                             aakash.human(size), item.get("resolution") or "",
                             "yes" if item.get("decrypted") else ""])

    for entry in practice.get("entries", []):
        if not entry.get("file") or entry["file"] in seen:
            continue
        seen.add(entry["file"])
        size = entry.get("bytes") or 0
        total_bytes += size
        per_mode[entry["mode"]] += size
        per_kind["practice"] += size
        rows.append([entry["mode"], entry["subject"], entry.get("chapter", ""), "practice",
                     os.path.basename(entry.get("file") or "?"), aakash.human(size),
                     f"{entry.get('questions')}q", ""])

    report = {
        "builtAt": state.now(),
        "modes": len(catalog.get("modes") or []),
        "files": len(rows),
        "bytes": total_bytes,
        "byMode": {k: v for k, v in per_mode.items()},
        "byKind": {k: v for k, v in per_kind.items()},
        "sanitized": len(sanitize.get("results") or []),
        "rows": len(rows),
    }
    state.save("report", report)

    aakash.show_table(rows[:400], ["mode", "subject", "chapter", "kind", "file", "size", "info", ""],
                      align="lllllrl")
    print(f"\n{len(rows)} files · {aakash.human(total_bytes)} total")
    for kind, size in per_kind.items():
        print(f"  {kind}: {aakash.human(size)}")

    out_dir = args.out
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
        target = os.path.join(out_dir, "INDEX.md")
        with open(target, "w", encoding="utf-8") as fh:
            fh.write("# Cloned library index\n\n")
            fh.write(f"Built {report['builtAt']} · {len(rows)} files · {aakash.human(total_bytes)}\n\n")
            fh.write("| mode | subject | chapter | kind | file | size |\n|---|---|---|---|---|---|\n")
            for r in rows:
                fh.write("| " + " | ".join(str(c) for c in r[:6]) + " |\n")
        print(f"index -> {target}")
    return 0


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    raise SystemExit(main())

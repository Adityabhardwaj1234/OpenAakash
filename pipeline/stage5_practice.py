#!/usr/bin/env python3
"""
stage 5 — practice question sets as HTML (app-UI replica) and PDF.

Reads   : pipeline/state/auth.json, pipeline/state/selection.json
Writes  : <out>/<mode>/<subject>/practice/ch<NN>-<chapter>/NN-<title>.{html,pdf}
          pipeline/state/practice.json

Run     : python pipeline/stage5_practice.py
          python pipeline/stage5_practice.py --format html
"""
from __future__ import annotations

import argparse
import os
import sys
import time

import state
import aakash


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="stage 5: practice sets")
    ap.add_argument("--format", default="html,pdf")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args(argv)

    selection = state.require("selection", "run: python pipeline/stage3_select.py")
    auth = state.require("auth", "run: python pipeline/stage1_auth.py")
    client = aakash.AakashClient(token=auth["accessToken"])
    client.user = auth.get("user") or {}

    saved = selection.get("options") or {}
    opts = aakash.Options(
        out_dir=saved.get("out_dir", "library"),
        kinds=("practice",),
        strip=saved.get("strip", "metadata"),
        practice_formats=tuple(f.strip() for f in args.format.split(",") if f.strip()),
        resume=not args.force,
    )
    dl = aakash.Downloader(client, opts, log=print)
    log = {"runAt": state.now(), "entries": []}
    t0 = time.time()

    for mode in selection["modes"]:
        try:
            pkg = client.package(mode["dir"])
        except KeyError as exc:
            print(f"  mode {mode['dir']} gone: {exc}", file=sys.stderr)
            continue
        for sub in mode["subjects"]:
            try:
                subject = client.subject(pkg, sub["dir"])
            except KeyError as exc:
                print(f"  subject {sub['dir']} gone: {exc}", file=sys.stderr)
                continue
            for ch in sub["chapters"]:
                assets = client.assets(pkg, subject, int(ch["id"])).get("assets") or {}
                for item in assets.get("practice") or []:
                    try:
                        entry = dl.download_practice(pkg, subject, ch, item, aakash.Progress(1))
                        log["entries"].append({"mode": pkg.dir, "subject": subject.dir,
                                               "chapter": ch["name"], **entry})
                    except Exception as exc:
                        print(f"  practice {item.get('title')} failed: {exc}", file=sys.stderr)

    log["totals"] = dl.stats
    state.save("practice", log)
    print(f"\nstage 5: {dl.stats['files']} sets, {aakash.human(dl.stats['bytes'])}, "
          f"failed {dl.stats['failed']} in {aakash.hms(time.time() - t0)}")
    return 0 if not dl.stats["failed"] else 1


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    raise SystemExit(main())

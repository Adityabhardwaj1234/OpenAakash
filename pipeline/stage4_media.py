#!/usr/bin/env python3
"""
stage 4 — download videos (max-resolution HLS) and eBooks (PDF, decrypted).

Reads   : pipeline/state/auth.json, pipeline/state/selection.json
Writes  : <out>/<mode>/<subject>/{videos,ebooks}/ch<NN>-<chapter>/...
          pipeline/state/manifest.json

Run     : python pipeline/stage4_media.py
          python pipeline/stage4_media.py --kind video --force
"""
from __future__ import annotations

import argparse
import os
import sys
import time

import state
import aakash


def client_from_state() -> aakash.AakashClient:
    auth = state.require("auth", "run: python pipeline/stage1_auth.py")
    client = aakash.AakashClient(token=auth["accessToken"])
    client.user = auth.get("user") or {}
    return client


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="stage 4: videos + ebooks")
    ap.add_argument("--kind", default="video,ebook", help="video,ebook or both")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args(argv)

    selection = state.require("selection", "run: python pipeline/stage3_select.py")
    client = client_from_state()

    saved = selection.get("options") or {}
    opts = aakash.Options(
        out_dir=saved.get("out_dir", "library"),
        kinds=tuple(k.strip() for k in args.kind.split(",") if k.strip()),
        max_height=int(saved.get("max_height") or 0),
        video_concurrency=int(saved.get("video_concurrency") or 2),
        segment_concurrency=int(saved.get("segment_concurrency") or 8),
        strip=saved.get("strip", "metadata"),
        decrypt_ebooks=bool(saved.get("decrypt_ebooks", True)),
        resume=not args.force,
    )

    dl = aakash.Downloader(client, opts, log=print)
    manifest = {"runAt": state.now(), "kinds": list(opts.kinds), "entries": []}
    t0 = time.time()

    for mode in selection["modes"]:
        try:
            pkg = client.package(mode["dir"])
        except KeyError as exc:
            print(f"  mode {mode['dir']} no longer available: {exc}", file=sys.stderr)
            continue
        for sub in mode["subjects"]:
            try:
                subject = client.subject(pkg, sub["dir"])
            except KeyError as exc:
                print(f"  subject {sub['dir']} vanished: {exc}", file=sys.stderr)
                continue
            for ch in sub["chapters"]:
                try:
                    entry = dl.chapter(pkg, subject, int(ch["id"]))
                    manifest["entries"].append({
                        "mode": pkg.dir, "subject": subject.dir,
                        "chapter": entry["chapter"],
                        "videos": entry["videos"], "ebooks": entry["ebooks"],
                    })
                except Exception as exc:
                    print(f"  chapter {ch['name']} failed: {exc}", file=sys.stderr)

    manifest["totals"] = dl.stats
    state.save("manifest", manifest)
    print(f"\nstage 4: {dl.stats['files']} files, {aakash.human(dl.stats['bytes'])}, "
          f"skipped {dl.stats['skipped']}, failed {dl.stats['failed']} in {aakash.hms(time.time() - t0)}")
    return 0 if not dl.stats["failed"] else 1


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    raise SystemExit(main())

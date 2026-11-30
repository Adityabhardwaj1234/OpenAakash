#!/usr/bin/env python3
"""
stage 2 — build the full catalogue (no media downloaded).

Reads   : pipeline/state/auth.json
Writes  : pipeline/state/catalog.json

    modes[]  -> id, dir, title, class, stream
      subjects[] -> id, dir, name, chapters[]
        chapters[] -> id, sequence, name, counts{videos,ebooks,practice}

Run     : python pipeline/stage2_catalog.py
          python pipeline/stage2_catalog.py --mode 9-basic     # one mode only
"""
from __future__ import annotations

import argparse
import os
import sys

import state
import aakash


def build_client() -> aakash.AakashClient:
    auth = state.require("auth", "run: python pipeline/stage1_auth.py")
    client = aakash.AakashClient(token=auth["accessToken"])
    client.user = auth.get("user") or {}
    return client


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="stage 2: catalogue")
    ap.add_argument("--mode", action="append", help="limit to a mode folder (9-basic, ...)")
    args = ap.parse_args(argv)

    client = build_client()
    catalog = {"builtAt": state.now(), "modes": []}

    for pkg in client.packages():
        if args.mode and pkg.dir not in args.mode:
            continue
        entry = {"id": pkg.id, "dir": pkg.dir, "title": pkg.title,
                 "class": pkg.klass, "stream": pkg.stream, "subjects": []}
        for subj in pkg.subjects:
            chapters = client.chapters(pkg, subj)
            sub_entry = {"id": subj.id, "dir": subj.dir, "name": subj.name, "chapters": []}
            for ch in chapters:
                assets = client.assets(pkg, subj, int(ch["id"])).get("assets") or {}
                sub_entry["chapters"].append({
                    "id": ch["id"], "sequence": ch["sequence"], "name": ch["name"],
                    "videos": len(assets.get("videos") or []),
                    "ebooks": len(assets.get("ebooks") or []),
                    "practice": len(assets.get("practice") or []),
                })
            entry["subjects"].append(sub_entry)
            print(f"  {pkg.dir}/{subj.dir}: {len(chapters)} chapters")
        catalog["modes"].append(entry)

    state.save("catalog", catalog)
    total_ch = sum(len(s["chapters"]) for m in catalog["modes"] for s in m["subjects"])
    print(f"catalogue: {len(catalog['modes'])} modes, {total_ch} chapters -> {state.path('catalog')}")
    return 0


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    raise SystemExit(main())

#!/usr/bin/env python3
"""
run_all.py — run the pipeline stages in order, sharing state between them.

Every stage is a separate program that reads the previous stage's JSON and writes
its own; this orchestrator just chains them, so a failure at any step leaves the
rest of the chain untouched and resumable.

    python pipeline/run_all.py                       # full run, interactive selection
    python pipeline/run_all.py --yes --mode 9-basic \
        --subject physics --chapter 4 --out library  # unattended
    python pipeline/run_all.py --from media --to report --out library
    python pipeline/run_all.py --only sanitize

Stage names: auth, catalog, select, media, practice, sanitize, report
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time

import state
import aakash

ORDER = [name for name, _ in state.STAGES]


def run_stage(name: str, extra: list[str]) -> int:
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), f"stage{ORDER.index(name) + 1}_{name}.py")
    if not os.path.exists(script):
        print(f"missing {script}", file=sys.stderr)
        return 1
    print(f"\n{aakash.C.bold(aakash.C.mag('▶ stage ' + name))}  {dict(state.STAGES)[name]}")
    proc = subprocess.run([sys.executable, script, *extra])
    if proc.returncode != 0:
        print(aakash.C.red(f"stage {name} exited {proc.returncode} — chain stopped"), file=sys.stderr)
    return proc.returncode


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="run the whole clone pipeline")
    ap.add_argument("--from", dest="first", choices=ORDER, default=ORDER[0])
    ap.add_argument("--to", dest="last", choices=ORDER, default=ORDER[-1])
    ap.add_argument("--only", action="append", choices=ORDER)
    ap.add_argument("--out", default="library")
    ap.add_argument("--mode", action="append")
    ap.add_argument("--subject", action="append")
    ap.add_argument("--chapter", action="append")
    ap.add_argument("--kinds", default="video,ebook,practice")
    ap.add_argument("--max-height", type=int, default=0)
    ap.add_argument("--strip", choices=("none", "metadata", "visual"), default="metadata")
    ap.add_argument("--psid")
    ap.add_argument("--password")
    ap.add_argument("--yes", "-y", action="store_true")
    args = ap.parse_args(argv)

    if args.only:
        chain = [s for s in ORDER if s in args.only]
    else:
        chain = ORDER[ORDER.index(args.first):ORDER.index(args.last) + 1]

    stage_args: dict[str, list[str]] = {
        "auth": [x for x in ("--psid", args.psid) if x] + [x for x in ("--password", args.password) if x],
        "catalog": [],
        "select": (["--yes"] if args.yes else []),
        "media": [],
        "practice": [],
        "sanitize": [],
        "report": ["--out", args.out],
    }
    if args.yes:
        select = stage_args["select"]
        for ref in args.mode or []:
            select += ["--mode", ref]
        for ref in args.subject or []:
            select += ["--subject", ref]
        for ref in args.chapter or []:
            select += ["--chapter", ref]
        select += ["--kinds", args.kinds, "--out", args.out, "--strip", args.strip]
        if args.max_height:
            select += ["--max-height", str(args.max_height)]
    if args.strip == "visual":
        stage_args["sanitize"] = ["--mode", "visual"]

    print(aakash.C.bold(f"chain: {' -> '.join(chain)}"))
    t0 = time.time()
    for name in chain:
        if run_stage(name, stage_args.get(name, [])) != 0:
            return 1
    print(aakash.C.green(f"\npipeline finished in {aakash.hms(time.time() - t0)}"))
    print(aakash.C.dim(f"  report: {state.path('report')}"))
    return 0


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    raise SystemExit(main())

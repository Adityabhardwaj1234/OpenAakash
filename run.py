#!/usr/bin/env python3
"""
run.py — one entry point for the whole repository (the "dependent" runner).

`aakash.py` is deliberately self-contained. This file is the opposite: it wires the
pieces of the repo that live in separate processes so a single command can drive the
entire flow, keeping every intermediate artefact on disk.

    ┌─ stage 1  auth        aakash.AakashClient        (scripts/login.mjs as fallback)
    ├─ stage 2  catalogue   live API                  -> pipeline/state/catalog.json
    ├─ stage 3  selection   flags or the numbered UI   -> pipeline/state/selection.json
    ├─ stage 4  media       videos + eBooks            -> <out>/…  + state/manifest.json
    ├─ stage 5  practice    question papers            -> <out>/…  + state/practice.json
    ├─ stage 6  sanitize    pipeline/stage6_sanitize.py (metadata | visual)
    ├─ stage 7  report      pipeline/stage7_report.py  -> <out>/INDEX.md
    └─ verify               cheap sha256 audit of everything a manifest claims

Examples
    python run.py                                  # interactive, top to bottom
    python run.py --yes --mode 9-basic --subject physics --chapter 4 --out library
    python run.py --only sanitize --strip visual
    python run.py --browser-login                   # force the Chromium login
    python run.py --evidence                        # also refresh artifacts/ dumps
    python run.py --verify                          # just re-hash the library
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "pipeline"))

import aakash                                    # noqa: E402
import state as pstate                           # noqa: E402

STAGES = ["auth", "catalog", "select", "media", "practice", "sanitize", "report"]


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def step(title, detail=""):
    print()
    print(aakash.C.bold(aakash.C.mag("  ▸ " + title)) + (aakash.C.dim("  " + detail) if detail else ""))


def run_node(script, *args, timeout=900):
    """Run one of the scripts/*.mjs helpers; returns (ok, stdout+stderr tail)."""
    cmd = ["node", os.path.join(HERE, "scripts", script), *args]
    try:
        proc = subprocess.run(cmd, cwd=HERE, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        return False, "node is not installed"
    except subprocess.TimeoutExpired:
        return False, f"{script} timed out after {timeout}s"
    tail = (proc.stdout or "").strip().splitlines()[-6:]
    return proc.returncode == 0, "\n".join(tail)


def run_stage(name, extra=(), timeout=None):
    number = STAGES.index(name) + 1
    path = os.path.join(HERE, "pipeline", f"stage{number}_{name}.py")
    if not os.path.exists(path):
        print(aakash.C.red(f"  missing {path}"))
        return 1
    step(f"{name}", pstate.STAGES[STAGES.index(name)][1] if number <= len(pstate.STAGES) else "")
    return subprocess.run([sys.executable, path, *extra], cwd=HERE).returncode


def sync_pipeline_state(out_dir):
    """Mirror the files just written into pipeline/state so stages 6-7 can see them.

    aakash.Downloader writes a manifest per leaf folder; the pipeline stages read one
    combined JSON. Rebuilding it from disk keeps both worlds honest after a run that
    skipped stage 4/5.
    """
    entries, practice, seen = [], [], set()
    for dirpath, _dirs, files in os.walk(out_dir):
        if "manifest.json" not in files:
            continue
        try:
            manifest = json.load(open(os.path.join(dirpath, "manifest.json"), encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        entry = {"mode": (manifest.get("package") or {}).get("dir", ""),
                 "subject": (manifest.get("subject") or {}).get("dir", ""),
                 "chapter": {"id": (manifest.get("chapter") or {}).get("id"),
                             "sequence": (manifest.get("chapter") or {}).get("sequence"),
                             "name": (manifest.get("chapter") or {}).get("name")},
                 "videos": manifest.get("videos") or [],
                 "ebooks": manifest.get("ebooks") or []}
        if entry["videos"] or entry["ebooks"]:
            entries.append(entry)
        for item in manifest.get("practice") or []:
            wanted = item.get("files") or ([item["file"]] if item.get("file") else [])
            present = [p for p in wanted if os.path.exists(p)]
            if not present or present[0] in seen:
                continue
            seen.add(present[0])
            practice.append({"mode": entry["mode"], "subject": entry["subject"],
                             "chapter": str(entry["chapter"].get("name") or ""),
                             "file": present[0], "files": present,
                             "bytes": sum(os.path.getsize(p) for p in present),
                             "questions": item.get("questions")})
    pstate.save("manifest", {"entries": entries, "out": out_dir, "at": pstate.now()})
    pstate.save("practice", {"entries": practice, "out": out_dir, "at": pstate.now()})
    return len(entries), len(practice)


def login_client(args):
    """
    Prefer the password login (works headlessly); fall back to the Chromium window
    for accounts that need an OTP, reusing whatever token that window captured.
    """
    client = aakash.AakashClient(psid=args.psid, password=args.password,
                                 session_file=args.session, token=args.token)
    if args.browser_login or not (client.psid and client.password):
        step("auth", "browser window")
        ok, tail = run_node("login.mjs")
        print(aakash.C.dim("  " + (tail or "").replace("\n", "\n  ")))
        if not ok:
            print(aakash.C.yellow("  browser login did not complete — trying stored token"))
        client = aakash.AakashClient(session_file=args.session)
        client._seed_from_browser_state()
    step("auth", "password login" if client.psid else "cached token")
    try:
        client.login()
    except aakash.AuthError as exc:
        if not args.browser_login and client.psid:
            print(aakash.C.yellow(f"  {exc} — falling back to the browser window"))
            ok, tail = run_node("login.mjs")
            client = aakash.AakashClient(session_file=args.session)
            client._seed_from_browser_state()
            client.login()
        else:
            raise
    u = client.user or {}
    name = f"{u.get('first_name') or ''} {u.get('last_name') or ''}".strip()
    print(aakash.C.green(f"  ok · {name or 'student'} · PSID {u.get('psid', '?')}"
                         f" · token {aakash.redact(client.token)}"))
    return client


def pick(client, args):
    """Resolve --mode/--subject/--chapter into [(pkg, subject, [chapters])]."""
    if not args.mode:
        # no flags: run the numbered UI, which returns its own plan
        aakash.ConsoleApp(client).run()
        return None
    picks = []
    for pref in args.mode:
        pkg = client.package(pref)
        for sref in args.subject or [s.dir for s in pkg.subjects]:
            try:
                subject = client.subject(pkg, sref)
            except KeyError:
                print(aakash.C.yellow(f"  subject {sref!r} not in {pkg.dir}"))
                continue
            chapters = client.chapters(pkg, subject)
            if args.chapter:
                wanted = []
                for cref in args.chapter:
                    wanted += [c for c in chapters if str(c["id"]) == str(cref)
                               or str(c["sequence"]) == str(cref)
                               or str(cref).lower() in str(c["name"]).lower()]
                chapters = list({int(c["id"]): c for c in wanted}.values())
            if chapters:
                picks.append((pkg, subject, chapters))
    return picks


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
def run_node_engine(args, picks):
    """Alternative engine: the original Node implementation, same folder layout.

    Kept because it is the implementation the REA work produced first, and it is handy
    to compare two independent implementations against the same API.
    """
    step("download", "node scripts/download.mjs")
    for pkg, subject, chapters in picks:
        for chapter in chapters:
            cmd = ["--package", str(pkg.id), "--subject", subject.dir,
                   "--chapter", str(chapter["id"]), "--kind", args.kinds,
                   "--parallel", str(args.parallel)]
            if args.max_height:
                cmd += ["--max-height", str(args.max_height)]
            if args.force:
                cmd += ["--force"]
            ok, tail = run_node("download.mjs", *cmd, timeout=7200)
            body = (tail or "").replace(chr(10), chr(10) + "  ")
            print(aakash.C.dim("  " + body))
            if not ok:
                print(aakash.C.red(f"  download.mjs failed for {chapter.get('name')}"))
    if args.strip != "none":
        run_stage("sanitize", ["--mode", "visual" if args.strip == "visual" else "metadata"])
    run_stage("report", ["--out", args.out])
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="drive the whole repo end to end",
                                formatter_class=argparse.RawDescriptionHelpFormatter,
                                epilog="Run without arguments for the interactive flow.")
    ap.add_argument("--out", default="library")
    ap.add_argument("--mode", action="append")
    ap.add_argument("--subject", action="append")
    ap.add_argument("--chapter", action="append")
    ap.add_argument("--kinds", default="video,ebook,practice")
    ap.add_argument("--max-height", type=int, default=0)
    ap.add_argument("--max-minutes", type=int, default=0)
    ap.add_argument("--strip", choices=("none", "metadata", "visual"), default="metadata")
    ap.add_argument("--formats", default="html,pdf")
    ap.add_argument("--parallel", type=int, default=2)
    ap.add_argument("--limit", type=int, default=0, help="max assets of each kind per chapter")
    ap.add_argument("--no-decrypt", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--verify", action="store_true")
    ap.add_argument("--browse", action="store_true")
    ap.add_argument("--browser-login", action="store_true")
    ap.add_argument("--evidence", action="store_true",
                    help="refresh the REA evidence dumps in artifacts/ (needs a file id)")
    ap.add_argument("--node-engine", action="store_true",
                    help="use the Node downloader (scripts/download.mjs) instead of the Python one")
    ap.add_argument("--only", action="append", choices=STAGES)
    ap.add_argument("--psid")
    ap.add_argument("--password")
    ap.add_argument("--token")
    ap.add_argument("--session", default=".aakash_session.json")
    ap.add_argument("--yes", "-y", action="store_true")
    args = ap.parse_args(argv)

    t0 = time.time()
    print(aakash.C.bold(aakash.C.mag("\n  OpenAakash" )) + aakash.C.dim(f"  runner {aakash.__version__}"))

    if args.verify and not args.mode:
        rows, ok, bad = aakash.verify_library(args.out)
        if rows:
            aakash.show_table(rows, ["kind", "file", "state", "size"])
        print(f"\n  {ok} files verified, {bad} problem(s) under {os.path.abspath(args.out)}")
        return 0 if not bad else 1

    if args.browse:
        picked = aakash.pick_folder(args.out)
        if picked:
            args.out = picked
            print(f"  output {args.out}")

    client = login_client(args)

    # ---- catalogue (always live, never cached) ---------------------------
    step("catalog", "packages → subjects → chapters from the API")
    packages = client.packages()
    print(aakash.C.dim(f"  {len(packages)} modes: " + ", ".join(f"{p.dir}({p.klass})"
                                                               for p in packages)))

    picks = pick(client, args)
    if picks is None:            # the UI already downloaded
        return 0
    if not picks:
        print(aakash.C.red("  nothing matched your filters"))
        return 1

    if args.node_engine:
        return run_node_engine(args, picks)

    options = aakash.Options(
        out_dir=args.out,
        kinds=tuple(k.strip() for k in args.kinds.split(",") if k.strip()),
        max_height=args.max_height,
        max_video_seconds=args.max_minutes * 60,
        video_concurrency=args.parallel,
        strip=args.strip,
        decrypt_ebooks=not args.no_decrypt,
        practice_formats=tuple(f.strip() for f in args.formats.split(",") if f.strip()),
        resume=not args.force,
        verify=args.verify,
        limit_assets=args.limit)

    dl = aakash.Downloader(client, options, log=print)
    total_assets, estimate = 0, 0
    planned = []
    for pkg, subject, chapters in picks:
        plan = dl.plan(pkg, subject, chapters)
        plan["estimate"] = dl.estimate_bytes(plan["items"])
        planned.append(plan)
        total_assets += len(plan["items"])
        estimate += plan["estimate"]
    aakash.show_table([[p["package"].dir, p["subject"].dir, str(len(p["chapters"])),
                        str(len(p["items"])), aakash.human(p["estimate"])] for p in planned],
                      ["mode", "subject", "chapters", "assets", "est. size"],
                      align="llrrr")
    print(f"\n  {total_assets} assets · ~{aakash.human(estimate)} · strip={options.strip} · "
          f"out={os.path.abspath(options.out_dir)}")

    if not args.yes:
        if not aakash.ask_yes("Start downloading", True):
            print("  cancelled")
            return 0

    # ---- media + practice -------------------------------------------------
    dl.global_progress = aakash.Progress(total_files=total_assets,
                                        label=aakash.C.dim("downloading"),
                                        total_bytes=estimate)
    for plan in planned:
        for chapter in plan["chapters"]:
            try:
                dl.chapter(plan["package"], plan["subject"], chapter)
            except Exception as exc:
                print(aakash.C.red(f"  chapter {chapter.get('name')} failed: {exc}"))
    dl.global_progress.done()
    aakash.print_results(dl, time.time() - t0)

    # ---- state so the pipeline stages agree with what just happened -------
    pstate.save("auth", {"accessToken": client.token, "refreshToken": client.refresh_token,
                         "user": client.user, "savedAt": pstate.now()})
    synced = sync_pipeline_state(options.out_dir)
    print(aakash.C.dim(f"  pipeline state: {synced[0]} chapter(s), "
                                    f"{synced[1]} practice file(s)"))
    pstate.save("selection", {"out": args.out, "options": options.as_dict(),
                              "picks": [[p["package"].dir, p["subject"].dir,
                                         [c["id"] for c in p["chapters"]]] for p in planned]})

    # ---- sanitize / report ------------------------------------------------
    if args.strip != "none":
        run_stage("sanitize", ["--mode", "visual" if args.strip == "visual" else "metadata"])
    run_stage("report", ["--out", args.out])

    if args.verify:
        rows, ok, bad = aakash.verify_library(args.out)
        if rows:
            aakash.show_table(rows, ["kind", "file", "state", "size"])
        print(f"  {ok} files verified, {bad} problem(s)")

    if args.evidence:
        step("evidence", "REA dumps (optional)")
        for script, extra in (("discover.mjs", []), ("probe.mjs", []), ("harvest.mjs", [])):
            ok, tail = run_node(script, *extra)
            print(aakash.C.dim(f"  {script}: {'ok' if ok else 'skipped'}"))

    print(aakash.C.green(f"\n  finished in {aakash.hms(time.time() - t0)}"))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\n  interrupted")
        raise SystemExit(130)

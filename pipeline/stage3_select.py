#!/usr/bin/env python3
"""
stage 3 — choose what to clone and how.

Reads   : pipeline/state/catalog.json
Writes  : pipeline/state/selection.json

Interactive (default) walks modes -> subjects -> chapters, then options.
Non-interactive accepts flags so the whole pipeline can run unattended.

Run     : python pipeline/stage3_select.py
          python pipeline/stage3_select.py --mode 9-basic --subject physics \
                 --chapter 4 --kinds video,ebook,practice --yes
"""
from __future__ import annotations

import argparse
import os
import sys

import state
import aakash


def interactive(catalog: dict) -> dict:
    modes = catalog["modes"]
    rows = [[str(i), m["dir"], m["title"], f"class {m['class']}",
             f"{len(m['subjects'])} subjects"] for i, m in enumerate(modes, 1)]
    picked = aakash.menu("Modes", [[m["dir"], m["title"][:38], f"class {m.get('class')}",
                                    str(len(m.get("subjects") or []))] for m in modes],
                         ["mode", "title", "class", "subjects"], prompt="Modes", default="all")
    picked_modes = [modes[i] for i in picked]

    selection = {"createdAt": state.now(), "modes": [], "options": {}}
    for mode in picked_modes:
        print(f"\n{aakash.C.bold(mode['dir'])} — {mode['title']}")
        rows = [[str(i), s["dir"], s["name"], f"{len(s['chapters'])} chapters"]
                for i, s in enumerate(mode["subjects"], 1)]
        aakash.show_table(rows, ["#", "folder", "subject", "size"])
        idx = aakash.parse_selection(aakash.ask("Select subjects (all)", "all"),
                                     len(mode["subjects"]))
        entry = {"dir": mode["dir"], "id": mode["id"], "subjects": []}
        for i in idx:
            subj = mode["subjects"][i]
            print(f"\n{mode['dir']} / {subj['dir']} — {len(subj['chapters'])} chapters")
            rows = [[str(j), f"{int(c['sequence']):02d}", str(c["name"])[:52],
                     f"{c['videos']}v/{c['ebooks']}e/{c['practice']}p"]
                    for j, c in enumerate(subj["chapters"], 1)]
            aakash.show_table(rows, ["#", "ch", "name", "assets"])
            spec = aakash.ask("Select chapters (all / 4 5-6 / none)", "all")
            if spec.strip().lower() in ("none", "-", "0"):
                continue
            ch_idx = aakash.parse_selection(spec, len(subj["chapters"]))
            entry["subjects"].append({
                "dir": subj["dir"], "id": subj["id"],
                "chapters": [subj["chapters"][j] for j in ch_idx],
            })
        selection["modes"].append(entry)

    opts = aakash.Options()
    picked = aakash.pick_folder(opts.out_dir)
    opts.out_dir = picked or aakash.ask("Output folder", opts.out_dir)
    opts.max_height = int(aakash.re.sub(r"\D", "", aakash.ask(
        "Max video height 240/480/720/1080/best", "best")) or 0)
    opts.strip = aakash.ask("Strip watermarks none/metadata/visual", opts.strip)
    opts.decrypt_ebooks = aakash.ask_yes("Remove eBook PDF password", True)
    selection["options"] = opts.as_dict()
    return selection


def from_flags(catalog: dict, args) -> dict:
    opts = aakash.Options(out_dir=args.out,
                          kinds=tuple(k.strip() for k in args.kinds.split(",") if k.strip()),
                          max_height=args.max_height,
                          strip=args.strip,
                          decrypt_ebooks=not args.no_decrypt)
    selection = {"createdAt": state.now(), "modes": [], "options": opts.as_dict()}
    for mode in catalog["modes"]:
        if args.mode and mode["dir"] not in args.mode:
            continue
        entry = {"dir": mode["dir"], "id": mode["id"], "subjects": []}
        for subj in mode["subjects"]:
            if args.subject and subj["dir"] not in args.subject:
                continue
            chapters = subj["chapters"]
            if args.chapter:
                wanted = []
                for cref in args.chapter:
                    wanted += [c for c in chapters if str(c["id"]) == str(cref)
                               or str(c["sequence"]) == str(cref)
                               or str(cref).lower() in str(c["name"]).lower()]
                chapters = list({int(c["id"]): c for c in wanted}.values())
            if chapters:
                entry["subjects"].append({"dir": subj["dir"], "id": subj["id"],
                                          "chapters": chapters})
        if entry["subjects"]:
            selection["modes"].append(entry)
    return selection


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="stage 3: selection")
    ap.add_argument("--mode", action="append")
    ap.add_argument("--subject", action="append")
    ap.add_argument("--chapter", action="append")
    ap.add_argument("--kinds", default="video,ebook,practice")
    ap.add_argument("--out", default="library")
    ap.add_argument("--max-height", type=int, default=0)
    ap.add_argument("--strip", choices=("none", "metadata", "visual"), default="metadata")
    ap.add_argument("--no-decrypt", action="store_true")
    ap.add_argument("--yes", "-y", action="store_true")
    args = ap.parse_args(argv)

    catalog = state.require("catalog", "run: python pipeline/stage2_catalog.py")
    selection = from_flags(catalog, args) if args.yes else interactive(catalog)

    total = sum(len(s["chapters"]) for m in selection["modes"] for s in m["subjects"])
    if not total:
        print("nothing selected", file=sys.stderr)
        return 1
    state.save("selection", selection)
    print(f"\nselection: {len(selection['modes'])} modes, {total} chapters -> {state.path('selection')}")
    return 0


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    raise SystemExit(main())

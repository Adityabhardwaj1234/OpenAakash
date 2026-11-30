"""
pipeline state — the single source of truth shared by every stage.

Each stage in this package is runnable on its own and reads/writes one JSON file
in `pipeline/state/`. That makes the chain inspectable, resumable and debuggable:
you can re-run stage 4 without repeating the login, or hand-edit a selection.

    state/auth.json        accessToken, refreshToken, user profile
    state/catalog.json     packages -> subjects -> chapters -> asset ids
    state/selection.json   what the operator chose (modes/subjects/chapters + options)
    state/manifest.json    what stage4/5 actually wrote (paths, bytes, ids, sha256)
    state/sanitize.json    what stage6 changed per file
    state/report.json      final roll-up (totals, per-kind, per-mode)

The files are plain JSON on purpose: no database, no hidden global state.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from typing import Any

# Make the repository root importable so stages can `import aakash`.
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

STATE_DIR = os.path.join(ROOT, "pipeline", "state")

STAGES = [
    ("auth",      "Sign in and cache the session token"),
    ("catalog",   "Fetch modes -> subjects -> chapters -> assets"),
    ("select",    "Choose what to clone (interactive or from flags)"),
    ("media",     "Download videos (HLS, max resolution) and eBooks (PDF)"),
    ("practice",  "Fetch practice question sets as HTML + PDF"),
    ("sanitize",  "Strip metadata, copyright lines and watermarks"),
    ("report",    "Write the index and print the final numbers"),
]


def path(stage: str) -> str:
    return os.path.join(STATE_DIR, f"{stage}.json")


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def load(stage: str, default: Any = None) -> Any:
    try:
        with open(path(stage), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, json.JSONDecodeError):
        return default


def save(stage: str, data: Any) -> str:
    os.makedirs(STATE_DIR, exist_ok=True)
    target = path(stage)
    with open(target + ".part", "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, default=str)
    os.replace(target + ".part", target)
    return target


def require(stage: str, hint: str) -> Any:
    data = load(stage)
    if not data:
        raise SystemExit(f"missing {path(stage)} — {hint}")
    return data

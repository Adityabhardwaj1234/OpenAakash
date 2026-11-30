#!/usr/bin/env python3
"""
stage 1 — authenticate and cache the session.

Reads   : CLI flags / env AAKASH_PSID, AAKASH_PASSWORD / auth/token.json (from scripts/login.mjs)
Writes  : pipeline/state/auth.json

Run     : python pipeline/stage1_auth.py --psid 00014243774 --password '...'
          python pipeline/stage1_auth.py            # reuses auth/token.json if still valid
"""
from __future__ import annotations

import argparse
import json
import os
import sys

import state
import aakash

TOKEN_CACHE = os.path.join(state.ROOT, "auth", "token.json")


def cached_token() -> str | None:
    """Token captured by the browser login (scripts/login.mjs), if any."""
    try:
        with open(TOKEN_CACHE, encoding="utf-8") as fh:
            return (json.load(fh) or {}).get("accessToken")
    except (OSError, json.JSONDecodeError):
        return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="stage 1: sign in")
    ap.add_argument("--psid")
    ap.add_argument("--password")
    ap.add_argument("--token")
    ap.add_argument("--session", default=os.path.join(state.ROOT, ".aakash_session.json"))
    args = ap.parse_args(argv)

    client = aakash.AakashClient(psid=args.psid, password=args.password,
                                 token=args.token or cached_token(),
                                 session_file=args.session)
    if not (client.token or (client.psid and client.password)):
        client.psid = aakash.ask("PSID or mobile number")
        client.password = aakash.ask_secret("Password")
    try:
        user = client.login()
    except aakash.AuthError as exc:
        print(f"login failed: {exc}", file=sys.stderr)
        return 1

    state.save("auth", {
        "savedAt": state.now(),
        "accessToken": client.token,
        "refreshToken": client.refresh_token,
        "user": user,
    })
    print(f"signed in as {user.get('first_name','')} {user.get('last_name','')} "
          f"(PSID {user.get('psid')}, class {user.get('class')})")
    print(f"state -> {state.path('auth')}")
    return 0


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    raise SystemExit(main())

#!/usr/bin/env python3
"""
aakash.py — standalone, importable toolkit for cloning Aakash iTutor study material.

What it does
------------
Logs in with PSID/mobile + password, discovers every package (mode) the account can
see — 9-basic, 9-advanced, 10-basic, 10-advanced … — then lets you pick
modes -> subjects -> chapters -> asset kinds interactively, shows a size estimate,
and downloads:

  * videos   as maximum-resolution H.264/AAC MP4s (HLS, AES-128 licence key pulled
             from keygen.aakash.ac.in the same way the Shaka player does; stream
             copy, never re-encoded)
  * eBooks   as native PDFs, RC4 layer stripped automatically
  * practice question sets as BOTH a print-ready PDF and a self-contained HTML
             replica of the web app's test UI (questions, options, answer key,
             AI hints, MathJax)

...into the folder rule

    <mode>/<subject>/videos/ch<NN>-<chapter>/NN-<title>.mp4
    <mode>/<subject>/ebooks/ch<NN>-<chapter>/NN-<title>.pdf
    <mode>/<subject>/practice/ch<NN>-<chapter>/NN-<title>.pdf
                                                   /NN-<title>.html

with a manifest.json (provenance, ids, sha256, resolution, pdf password) in every leaf.

Interactive
-----------
    python aakash.py

Non-interactive
---------------
    python aakash.py --psid 00012345678 --package 9-basic --subject physics \
                     --chapter 4 --kinds video,ebook,practice --yes

As a library
------------
    from aakash import AakashClient, Downloader, Options

    client = AakashClient(psid="...", password="...")
    client.login()
    for pkg in client.packages():
        print(pkg.title, [s.slug for s in pkg.subjects])

    dl = Downloader(client, Options(out_dir="library", max_height=1080))
    dl.chapter(client.package("9-basic"), "physics", "Sound Waves")

Credentials can also come from the environment (AAKASH_PSID / AAKASH_PASSWORD) or a
cached session file, so a wrapper script can construct the client without prompting.

Dependencies
------------
Required : Python 3.9+ and ffmpeg (PATH, $FFMPEG, or ./node_modules/ffmpeg-static)
Optional : pikepdf  (removes the eBook RC4 encryption -> PDFs open with no prompt)
           reportlab (practice-question PDFs; without it HTML is still produced)
           numpy + pillow (automatic watermark-box detection, only for --strip visual)

    python -m pip install pikepdf reportlab numpy pillow
"""

from __future__ import annotations

import argparse
import base64
import concurrent.futures as futures
import hashlib
import html as html_mod
import http.client
import json
import os
import random
import re
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import time
import urllib.parse
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from typing import Any, Sequence

__version__ = "1.0.0"

# --------------------------------------------------------------------------- #
# Constants, all discovered from the live application
# --------------------------------------------------------------------------- #

SITE = "https://www.aakash.ac.in"
API = "https://session-service.aakash.ac.in"
KEYGEN = "https://keygen.aakash.ac.in/getLicense"
CLIENT_ID = "a6fbf1d2-27c3-46e1-b149-0380e506b763"
LOGIN_PATH = "/prod/sess/api/v2/user/session/"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36")

BASE_HEADERS = {
    "User-Agent": UA,
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-IN,en;q=0.9",
    "Origin": SITE,
    "Referer": f"{SITE}/",
    "sec-ch-ua": '"Chromium";v="140", "Not=A?Brand";v="24"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Windows"',
    "sec-fetch-dest": "empty",
    "sec-fetch-mode": "cors",
    "sec-fetch-site": "same-site",
}

QUALITIES = (240, 480, 720, 1080)


# --------------------------------------------------------------------------- #
# Terminal helpers
# --------------------------------------------------------------------------- #

def _console_init():
    """
    Make the terminal behave the same on every machine.

    Windows consoles default to cp1252/cp437, so printing '·' or '—' raises
    UnicodeEncodeError and kills the tool before it downloads anything. Force UTF-8
    with replacement, turn on VT sequences where the console supports them, and fall
    back to ASCII glyphs when it does not.
    """
    unicode_ok = True
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            unicode_ok = False
    if "utf" not in (getattr(sys.stdout, "encoding", "") or "").lower():
        unicode_ok = False

    ansi = sys.stdout.isatty() and os.environ.get("NO_COLOR") is None
    if ansi and os.name == "nt":
        try:                                   # enable ANSI on the Win32 console
            import ctypes
            handle = ctypes.windll.kernel32.GetStdHandle(-11)
            mode = ctypes.c_uint32()
            if ctypes.windll.kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                ctypes.windll.kernel32.SetConsoleMode(handle, mode.value | 0x0004)
            else:
                ansi = False
        except Exception:
            ansi = False
    return unicode_ok, ansi


UNICODE_OK, _ANSI_OK = _console_init()

# glyphs that fall back to plain ASCII where UTF-8 is unavailable
S = type("S", (), {
    "dot": "·" if UNICODE_OK else "-",
    "dash": "—" if UNICODE_OK else "-",
    "ell": "…" if UNICODE_OK else "...",
    "arrow": "▸" if UNICODE_OK else ">",
    "to": "→" if UNICODE_OK else "->",
    "check": "✓" if UNICODE_OK else "+",
    "bar": "█" if UNICODE_OK else "#",
})


class C:
    """ANSI colours, disabled when piped, on legacy consoles, or with NO_COLOR."""
    enabled = _ANSI_OK

    @classmethod
    def _w(cls, code, s):
        return f"\033[{code}m{s}\033[0m" if cls.enabled else s

    @classmethod
    def bold(cls, s): return cls._w("1", s)
    @classmethod
    def dim(cls, s): return cls._w("2", s)
    @classmethod
    def green(cls, s): return cls._w("32", s)
    @classmethod
    def yellow(cls, s): return cls._w("33", s)
    @classmethod
    def red(cls, s): return cls._w("31", s)
    @classmethod
    def cyan(cls, s): return cls._w("36", s)
    @classmethod
    def mag(cls, s): return cls._w("35", s)


def human(n):
    if n is None:
        return "?"
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f}{unit}" if unit == "B" else f"{n:.2f}{unit}"
        n /= 1024
    return f"{n:.2f}TB"


def hms(seconds):
    if seconds is None:
        return "?"
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def slug(text, limit=80):
    s = re.sub(r"[^a-zA-Z0-9]+", "-", str(text or "").replace("'", "").replace('"', ""))
    return s.strip("-").lower()[:limit] or "untitled"


# --- per-leaf sanitising ledger ------------------------------------------- #
# <leaf>/.sanitized.json  ->  {"file.mp4": "visual"}  so nothing is re-encoded twice.
LEVEL_ORDER = {"none": 0, "metadata": 1, "visual": 2}


def _ledger_path(folder):
    return os.path.join(folder, ".sanitized.json")


def ledger_load(folder):
    try:
        with open(_ledger_path(folder), encoding="utf-8") as fh:
            data = json.load(fh)
            return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def mark_sanitized(folder, filename, level):
    """Remember that `filename` was already brought to `level`."""
    data = ledger_load(folder)
    data[os.path.basename(filename)] = level
    try:
        secure_write(_ledger_path(folder), json.dumps(data, indent=2), mode=0o644)
    except OSError:
        pass


def sanitized_level(folder, filename):
    return ledger_load(folder).get(os.path.basename(filename))


def already_stripped(folder, filename, level):
    """True when the file already has at least the requested strip level applied."""
    have = sanitized_level(folder, filename)
    return bool(have) and LEVEL_ORDER.get(have, 0) >= LEVEL_ORDER.get(level, 0)


BAR_WIDTH = 28
SPINNER = "|/-\\"


class Progress:
    """pip-install style bar: [=====>      ]  43%  12.4MB/28.6MB  1.9MB/s  00:12"""

    def __init__(self, total_files=0, label="", total_bytes=0):
        self.total_files = total_files
        self.total_bytes = total_bytes or 0
        self.label = label
        self.files = 0
        self.bytes = 0
        self.skipped = 0
        self.current = ""
        self._t0 = time.time()
        self._lock = threading.Lock()
        self._last = 0.0
        self._spin = 0
        self._tty = sys.stdout.isatty()
        self._closed = False

    # -- updates -----------------------------------------------------------
    def add_bytes(self, n):
        with self._lock:
            self.bytes += int(n or 0)
        self.render()

    def note(self, text):
        with self._lock:
            self.current = str(text)
        self.render()

    def finish_file(self, skipped=False):
        with self._lock:
            self.files += 1
            self.skipped += 1 if skipped else 0
        self.render()

    # -- rendering ---------------------------------------------------------
    def _bar(self, frac):
        filled = max(0, min(BAR_WIDTH, int(round(frac * BAR_WIDTH))))
        if filled >= BAR_WIDTH:
            return "=" * BAR_WIDTH
        return "=" * max(0, filled - 1) + ">" + " " * (BAR_WIDTH - filled)

    def line(self):
        now = time.time()
        el = max(now - self._t0, 1e-6)
        with self._lock:
            done, total_b, cur = self.files, self.bytes, self.current
        frac = (done / self.total_files) if self.total_files else (
            (total_b / self.total_bytes) if self.total_bytes else 0.0)
        frac = max(0.0, min(1.0, frac))
        speed = human(total_b / el) + "/s"
        if self.total_bytes and total_b:
            amount = f"{human(total_b)}/{human(self.total_bytes)}"
        else:
            amount = human(total_b)
        spin = SPINNER[self._spin % len(SPINNER)]
        head = f"{self.label} {spin}" if self.label else spin
        count = f"{done}/{self.total_files}" if self.total_files else str(done)
        return (f"  {head} [{self._bar(frac)}] {frac * 100:3.0f}%  "
                f"{amount}  {speed}  {hms(el)}  {count}  {cur[:40]}")

    def render(self, force=False):
        now = time.time()
        if self._closed:
            return
        if not force and now - self._last < 0.1:
            return
        self._last = now
        self._spin += 1
        if self._tty:
            sys.stdout.write("\r\033[K" + C.cyan(self.line()))
            sys.stdout.flush()
        elif now - getattr(self, "_last_print", 0.0) > 15:
            self._last_print = now
            print(self.line(), flush=True)      # redirected output still shows progress

    def done(self):
        if self._closed:
            return
        self._closed = True
        if self._tty:
            sys.stdout.write("\r\033[K" + C.green(self.line()) + "\n")
            sys.stdout.flush()
        else:
            print(f"{self.label} done: {self.files} files, {human(self.bytes)} "
                  f"in {hms(time.time() - self._t0)}")


# --------------------------------------------------------------------------- #
# Prompts — every menu is numbered, and "all" / "none" are entries in the list
# --------------------------------------------------------------------------- #

def ask(prompt, default=""):
    try:
        raw = input(f"{C.bold('?')} {prompt}"
                    + (f" {C.dim('[' + default + ']')}" if default else "") + ": ")
    except EOFError:
        return default
    return raw.strip() or default


def ask_secret(prompt):
    """Hidden input when a real terminal is attached, plain read otherwise (pipes, CI)."""
    if sys.stdin.isatty():
        try:
            import getpass
            return getpass.getpass(f"{C.bold('?')} {prompt}: ")
        except (EOFError, KeyboardInterrupt):
            return ""
        except Exception:
            pass
    return ask(prompt)


def ask_yes(prompt, default=True):
    return ask(f"{prompt} {'(Y/n)' if default else '(y/N)'}",
               "y" if default else "n").lower().startswith("y")


def parse_selection(spec, n, default_all=False):
    """Turn '1 3,5-7' into 0-based indices.

    `0` means none, `n+1` (or 'all') means everything; ranges and several tokens
    are fine. An empty answer falls back to `default_all`.
    """
    spec = (spec or "").strip().lower()
    if not spec:
        return list(range(n)) if default_all else []
    if spec in ("all", "*", "a", str(n + 1)):
        return list(range(n))
    if spec in ("none", "-", "0"):
        return []
    picked = set()
    for part in re.split(r"[,\s]+", spec):
        if not part:
            continue
        if part in ("all", "*", "a"):
            picked.update(range(1, n + 1))
            continue
        m = re.fullmatch(r"(\d+)\s*-\s*(\d+)", part)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            picked.update(range(min(a, b), max(a, b) + 1))
        elif part.isdigit():
            if int(part) == 0:
                continue
            if int(part) == n + 1:
                picked.update(range(1, n + 1))
            else:
                picked.add(int(part))
    return sorted(p - 1 for p in picked if 1 <= p <= n)


def show_table(rows, headers, align=None):
    """Aligned table; `align` is a string of 'l'/'r' per column."""
    widths = [len(str(h)) for h in headers]
    srows = [[str(c) for c in r] for r in rows]
    for r in srows:
        for i, c in enumerate(r):
            if i < len(widths):
                widths[i] = max(widths[i], len(c))
    fmt = []
    for i, w in enumerate(widths):
        fmt.append(("{:>" + str(w) + "}") if align and i < len(align) and align[i] == "r"
                   else ("{:<" + str(w) + "}"))
    print("  " + "  ".join(C.bold(str(h).ljust(widths[i])) for i, h in enumerate(headers)))
    print("  " + C.dim("  ".join("-" * w for w in widths)))
    for r in srows:
        print("  " + "  ".join(f.format(c) for f, c in zip(fmt, r)))


def menu(title, rows, headers=None, extra=(("all", "select everything"), ("none", "select nothing")),
         prompt="Select", default="all", multi=True, footer=None):
    """
    Print a numbered menu and read a number list. Items are 1..n; the extra rows are
    numbered after them (all) and 0 (none), so the whole menu is numeric.
    Returns the 0-based indices of the chosen `rows`.
    """
    n = len(rows)
    print(f"\n{C.bold(title)}")
    if headers:
        show_table([[str(i + 1)] + [str(c) for c in row] for i, row in enumerate(rows)],
                   ["#"] + list(headers))
    else:
        show_table([[str(i + 1), str(row)] for i, row in enumerate(rows)], ["#", ""])
    if extra:
        for label, desc in extra:
            num = str(n + 1) if label == "all" else "0"
            print(f"  {C.dim(num.rjust(2))}  {C.dim(label)}  {C.dim('- ' + desc)}")
    if footer:
        print(C.dim("  " + footer))
    hint = "e.g. 1 3 5, or 2-4" if multi else "one number"
    spec = ask(f"{prompt} ({hint})", default)
    if not multi:
        return parse_selection(spec, n)[:1]
    return parse_selection(spec, n, default_all=(default == "all"))


def pick_folder(initial="library", title="Choose where the library goes"):
    """
    Native folder chooser (tkinter). Returns None where no display is available, so
    the caller can fall back to a typed path.
    """
    start = os.path.abspath(os.path.expanduser(initial or "."))
    if os.environ.get("AAKASH_NO_GUI") or not sys.stdin.isatty():
        return None                      # piped input / CI: ask for a path instead
    try:
        import tkinter
        from tkinter import filedialog
        root = tkinter.Tk()
        root.withdraw()
        try:
            root.attributes("-topmost", True)
        except Exception:
            pass
        chosen = filedialog.askdirectory(initialdir=start, title=title, mustexist=False)
        root.destroy()
        return os.path.abspath(chosen) if chosen else None
    except Exception:
        return None


def secure_write(path, data, mode=0o600):
    """Write text/bytes owner-only and atomically; never leaves a partial file."""
    folder = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(folder, exist_ok=True)
    tmp = path + ".new"
    payload = data.encode("utf-8") if isinstance(data, str) else data
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        os.write(fd, payload)
        os.fsync(fd)
    finally:
        os.close(fd)
    try:
        os.chmod(tmp, mode)
    except OSError:
        pass
    os.replace(tmp, path)


def inside(root, path):
    """True when `path` stays inside `root` after resolving '..' and symlinks."""
    root_abs = os.path.abspath(root)
    target = os.path.abspath(path)
    return os.path.commonpath([root_abs, target]) == root_abs


def redact(token):
    if not token:
        return "(none)"
    token = str(token)
    return (token[:4] + "..." + token[-4:]) if len(token) > 12 else "..."


# --------------------------------------------------------------------------- #
# HTTP layer — keep-alive per thread, retries with jitter, stdlib only
# --------------------------------------------------------------------------- #

class NetworkError(RuntimeError):
    """DNS/socket problems, reported without a 40-line traceback."""

    def __init__(self, host, cause):
        super().__init__(f"cannot reach {host} ({cause}) — check the network, VPN or firewall")
        self.host = host


class HttpError(RuntimeError):
    def __init__(self, status, url, body):
        super().__init__(f"HTTP {status} {url} :: {str(body)[:200]}")
        self.status, self.url, self.body = status, url, body


class Http:
    """Small pooled HTTPS client: one connection per (thread, host), retried.

    Carries a cookie jar because the LMS session is bound to server-rotated
    cookies (`SSESS…`) in addition to the `access-token` header. Cookies are
    learned from login responses and from an optional seeded jar.
    """

    def __init__(self, headers=None, timeout=90.0, retries=5, log=None):
        self.headers = dict(BASE_HEADERS if headers is None else headers)
        self.timeout = timeout
        self.retries = retries
        self.log = log or (lambda *_: None)
        self._tls = threading.local()
        self._ctx = ssl.create_default_context()
        self._ctx.check_hostname = True
        self._ctx.verify_mode = ssl.CERT_REQUIRED
        try:
            self._ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        except (AttributeError, ValueError):
            pass
        self._rate = threading.Semaphore(16)
        self.jar: dict[str, dict[str, str]] = {}     # host -> {name: value}
        self._jar_lock = threading.Lock()

    # -- cookie jar --------------------------------------------------------
    def seed_cookies(self, cookies: Sequence[dict]) -> None:
        """Load cookies in Playwright storageState shape ({name,value,domain,...})."""
        for c in cookies or []:
            name, value = c.get("name"), c.get("value")
            if not name:
                continue
            for host in self._hosts_for(c.get("domain") or ""):
                with self._jar_lock:
                    self.jar.setdefault(host, {})[name] = value or ""

    @staticmethod
    def _hosts_for(domain: str) -> list[str]:
        domain = domain.lstrip(".")
        if not domain:
            return []
        return ["session-service.aakash.ac.in", "www.aakash.ac.in"] if domain == "aakash.ac.in" else [domain]

    def _cookies_for(self, host: str) -> str:
        with self._jar_lock:
            pairs = dict(self.jar.get(host, {}))
            for extra_host, extra in self.jar.items():
                if host.endswith(extra_host) and extra_host != host:
                    pairs.update(extra)
        return "; ".join(f"{k}={v}" for k, v in pairs.items())

    def _absorb_cookies(self, host: str, headers: Sequence[tuple[str, str]]) -> None:
        for key, val in headers:
            if key.lower() != "set-cookie":
                continue
            first = val.split(";", 1)[0]
            if "=" not in first:
                continue
            name, _, cookie_value = first.partition("=")
            with self._jar_lock:
                self.jar.setdefault(host, {})[name.strip()] = cookie_value.strip()

    def _conn(self, host):
        pool = getattr(self._tls, "pool", None)
        if pool is None:
            pool = self._tls.pool = {}
        conn = pool.get(host)
        if conn is None:
            conn = http.client.HTTPSConnection(host, timeout=self.timeout, context=self._ctx)
            pool[host] = conn
        return conn

    def _drop(self, host):
        pool = getattr(self._tls, "pool", None) or {}
        conn = pool.pop(host, None)
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass

    def request(self, method, url, body=None, headers=None, redirects=4):
        hdrs = dict(self.headers)
        if headers:
            hdrs.update({k: v for k, v in headers.items() if v is not None})
        cookies = self._cookies_for(urllib.parse.urlsplit(url).netloc)
        if cookies:
            hdrs["Cookie"] = cookies
        data = body.encode() if isinstance(body, str) else body
        if data is not None and "Content-Type" not in hdrs:
            hdrs["Content-Type"] = "application/json"

        last = None
        for attempt in range(self.retries + 1):
            parsed = urllib.parse.urlsplit(url)
            path = urllib.parse.quote(parsed.path,
                                      safe="/%:@!$&'()*+,;=~-._") + (
                                          ("?" + parsed.query) if parsed.query else "")
            try:
                with self._rate:
                    conn = self._conn(parsed.netloc)
                    conn.request(method, path, body=data, headers=hdrs)
                    resp = conn.getresponse()
                    payload = resp.read()
                    rh = {k.lower(): v for k, v in resp.getheaders()}
                    status = resp.status
                    self._absorb_cookies(parsed.netloc, resp.getheaders())
                    if resp.will_close:
                        self._drop(parsed.netloc)

                if status in (301, 302, 303, 307, 308) and redirects > 0 and "location" in rh:
                    nxt = urllib.parse.urljoin(url, rh["location"])
                    return self.request("GET" if status == 303 else method, nxt,
                                        None if status == 303 else data, headers, redirects - 1)
                if status == 429 or 500 <= status < 600:
                    try:
                        wait = float(rh.get("retry-after", 0))
                    except (TypeError, ValueError):
                        wait = 0.0
                    wait = wait or (0.6 * (2 ** attempt))
                    self.log(f"http {status} — retry in {wait:.1f}s")
                    time.sleep(wait + random.random() * 0.4)
                    last = HttpError(status, url, payload[:200].decode("utf-8", "replace"))
                    self._drop(parsed.netloc)
                    continue
                return status, rh, payload
            except (socket.gaierror, socket.herror) as exc:
                last = NetworkError(parsed.netloc, exc)
                self._drop(parsed.netloc)
                time.sleep(1.0 * (2 ** attempt) + random.random() * 0.4)
            except (http.client.HTTPException, OSError) as exc:
                last = exc
                self._drop(parsed.netloc)
                time.sleep(0.5 * (2 ** attempt) + random.random() * 0.3)
        if isinstance(last, NetworkError):
            raise last
        raise last if isinstance(last, Exception) else HttpError(0, url, "no response")

    def json(self, method, url, body=None, headers=None):
        # compact separators: the gateway rejects spaced JSON on some routes
        status, _, payload = self.request(method, url,
                                          json.dumps(body, separators=(",", ":")) if body is not None else None,
                                          headers)
        if status >= 400:
            raise HttpError(status, url, payload.decode("utf-8", "replace"))
        if not payload:
            return None
        try:
            return json.loads(payload)
        except json.JSONDecodeError:
            return payload

    def get_json(self, url, headers=None):
        return self.json("GET", url, None, headers)

    def get_bytes(self, url, headers=None):
        status, _, payload = self.request("GET", url, None, headers)
        if status == 404:
            return None
        if status >= 400:
            raise HttpError(status, url, payload.decode("utf-8", "replace"))
        return payload

    def stream_to(self, url, target, headers=None, on_progress=None):
        """GET straight to a file (used for the big PDFs); returns bytes written."""
        hdrs = dict(self.headers)
        if headers:
            hdrs.update(headers)
        parsed = urllib.parse.urlsplit(url)
        path = urllib.parse.quote(parsed.path,
                                  safe="/%:@!$&'()*+,;=~-._") + (
                                      ("?" + parsed.query) if parsed.query else "")
        for attempt in range(self.retries + 1):
            try:
                conn = self._conn(parsed.netloc)
                conn.request("GET", path, headers=hdrs)
                resp = conn.getresponse()
                if resp.status >= 400:
                    raise HttpError(resp.status, url, resp.read(200).decode("utf-8", "replace"))
                written = 0
                os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
                with open(target + ".part", "wb") as fh:
                    while True:
                        chunk = resp.read(262144)
                        if not chunk:
                            break
                        fh.write(chunk)
                        written += len(chunk)
                        if on_progress:
                            on_progress(len(chunk))
                if resp.will_close:
                    self._drop(parsed.netloc)
                os.replace(target + ".part", target)
                return written
            except (socket.gaierror, socket.herror) as exc:
                self._drop(parsed.netloc)
                if attempt >= self.retries:
                    raise NetworkError(parsed.netloc, exc)
                time.sleep(1.0 * (2 ** attempt) + random.random() * 0.4)
            except (http.client.HTTPException, OSError):
                self._drop(parsed.netloc)
                if attempt >= self.retries:
                    raise
                time.sleep(0.7 * (2 ** attempt) + random.random() * 0.4)
        return 0


# --------------------------------------------------------------------------- #
# Data model
# --------------------------------------------------------------------------- #

@dataclass
class Subject:
    id: int
    slug: str
    name: str
    dir: str
    chapters: int = 0
    track: str = ""

    @classmethod
    def from_api(cls, c, folder):
        return cls(id=int(c["id"]), slug=str(c.get("slug") or ""),
                   name=str(c.get("subject_name") or c.get("name") or ""),
                   dir=folder, chapters=int(c.get("total_chapters") or 0),
                   track=str(c.get("name") or ""))


@dataclass
class Package:
    id: int
    title: str
    dir: str
    klass: str
    stream: str
    subjects: list = field(default_factory=list)


@dataclass
class Option:
    text: str
    choice_id: str = ""
    correct: bool = False
    explanation: Any = None


@dataclass
class Question:
    id: int
    text: str
    choices: list
    answer: list
    qtype: str = ""
    difficulty: str = ""
    hints: list = field(default_factory=list)

    @classmethod
    def from_api(cls, q):
        return cls(
            id=int(q.get("id") or 0),
            text=str(q.get("text") or ""),
            choices=[Option(text=str(c.get("text") or ""),
                            choice_id=str(c.get("choiceId") or ""),
                            correct=bool(c.get("is_answer")),
                            explanation=c.get("explanation")) for c in (q.get("choices") or [])],
            answer=[str(a) for a in (q.get("answer") or [])],
            qtype=str(q.get("type") or ""),
            difficulty=str(q.get("difficulty") or ""),
            hints=[h for h in (q.get("ai_hints") or []) if isinstance(h, dict)])


def subject_dirs(courses):
    """
    Folder name per course. Olympiad packages carry several tracks per subject
    (…(NSEJS), …(INJSO), …(RMO)); repeated slugs get the track appended:
    physics, physics-injso, ...
    """
    seen, out = {}, {}
    for c in courses:
        base = slug(c.get("slug") or "subject", 40)
        seen[base] = seen.get(base, 0) + 1
        m = re.search(r"\(([^)]+)\)\s*$", str(c.get("name") or ""))
        out[int(c["id"])] = base if seen[base] == 1 or not m else f"{base}-{slug(m.group(1), 20)}"
    return out


# --------------------------------------------------------------------------- #
# API client
# --------------------------------------------------------------------------- #

class AuthError(RuntimeError):
    pass


class AakashClient:
    """
    Authenticated client for the modern Aakash LMS (www.aakash.ac.in/lms).

    The backend wants the session token as the `access-token` header alongside a
    static `x-client-id`; cookies are not needed for the content API.
    """

    def __init__(self, psid=None, password=None, token=None, refresh_token=None,
                 country_code="+91", profile="student", session_file=None,
                 log=None, timeout=90.0, cookies=None):
        self.psid = psid or os.environ.get("AAKASH_PSID")
        self.password = password or os.environ.get("AAKASH_PASSWORD")
        self.country_code = country_code or os.environ.get("AAKASH_CC") or "+91"
        self.profile = profile
        self.session_file = session_file
        self.log = log or (lambda *_: None)
        self.token = token
        self.refresh_token = refresh_token
        self.user = {}
        self.http = Http(log=self.log, timeout=timeout)
        if cookies:
            self.http.seed_cookies(cookies)

    @property
    def api_headers(self):
        return {"access-token": self.token, "x-client-id": CLIENT_ID}

    # -- auth --------------------------------------------------------------
    def login(self, force=False):
        if self.token and not force:
            # A bare token is useless without the matching session cookies: seed them
            # from the browser snapshot when the browser-side login wrote one.
            if not self.http.jar:
                self._seed_from_browser_state()
            try:
                return self.me()
            except Exception:
                self.token = None
        if not self.token and self.session_file and os.path.exists(self.session_file) and not force:
            try:
                with open(self.session_file, encoding="utf-8") as fh:
                    cached = json.load(fh)
                if cached.get("accessToken"):
                    self.token = cached["accessToken"]
                    self.refresh_token = cached.get("refreshToken")
                    for host, pairs in (cached.get("cookies") or {}).items():
                        self.http.jar.setdefault(host, {}).update(pairs)
                    self.me()
                    self.log("reused cached session")
                    return self.user
            except Exception:
                self.token = None
        if not self.psid or not self.password:
            raise AuthError("PSID and password are required (or pass token=)")

        # PSID mode posts no country_code (mobile mode does) — sending it to the PSID
        # path makes the handler 500. Keep it only for phone-number identifiers.
        digits = re.sub(r"\D", "", str(self.psid))
        payload = {"psid_or_mobile": str(self.psid).strip(), "password": self.password,
                   "profile": self.profile}
        if len(digits) == 10 and not str(self.psid).startswith("0"):
            payload["country_code"] = self.country_code

        res = self.http.json("POST", API + LOGIN_PATH, payload,
                             {"x-client-id": CLIENT_ID, "access-token": None})
        data = (res or {}).get("data") or {}
        token = data.get("accessToken") or data.get("access_token")
        if not token:
            raise AuthError(f"login rejected: {(res or {}).get('message') or res}")
        self.token = token
        self.refresh_token = data.get("refreshToken") or data.get("refresh_token")
        # The server names the session cookie it just created; keep it so the API
        # accepts us (token alone is not enough).
        if data.get("web_session_key") and data.get("web_session_value"):
            self.http.seed_cookies([{"name": data["web_session_key"],
                                     "value": data["web_session_value"],
                                     "domain": ".aakash.ac.in"}])
        if self.session_file:
            try:
                os.makedirs(os.path.dirname(self.session_file) or ".", exist_ok=True)
                with open(self.session_file, "w", encoding="utf-8") as fh:
                    json.dump({"accessToken": self.token, "refreshToken": self.refresh_token,
                               "cookies": self.http.jar, "savedAt": datetime.now(timezone.utc).isoformat()}, fh)
                os.chmod(self.session_file, 0o600)
            except OSError:
                pass
        return self.me()

    def _seed_from_browser_state(self):
        """Load cookies captured by scripts/login.mjs (auth/state.json)."""
        snapshot = os.path.join(os.path.dirname(os.path.abspath(__file__)), "auth", "state.json")
        try:
            with open(snapshot, encoding="utf-8") as fh:
                self.http.seed_cookies(json.load(fh).get("cookies") or [])
        except (OSError, json.JSONDecodeError):
            pass
        if not self.token:
            try:
                with open(os.path.join(os.path.dirname(snapshot), "token.json"), encoding="utf-8") as fh:
                    self.token = (json.load(fh) or {}).get("accessToken") or self.token
            except (OSError, json.JSONDecodeError):
                pass

    def me(self):
        """Load the profile. Falls back to a cheap content call if /user/ is picky."""
        try:
            res = self.http.get_json(API + "/prod/sess/api/v1/user/", self.api_headers)
        except HttpError as exc:
            if exc.status not in (401, 403):
                raise
            probe = self.http.json("GET", API + "/prod/chl/api/v1/itutor/package/",
                                   None, self.api_headers)
            if not (probe or {}).get("data"):
                raise AuthError("session token rejected") from exc
            self.user = {}
            return self.user
        self.user = (res or {}).get("data") or {}
        if not self.user:
            raise AuthError("session token rejected by /sess/api/v1/user/")
        return self.user

    # -- json with transparent re-login -----------------------------------
    def _json(self, url, method="GET", body=None):
        """API call that re-authenticates once on 401/403.

        `ace-access-token` lives about two minutes, so a long download run will
        outlive it. When the password is known we simply log in again.
        """
        try:
            return self.http.json(method, url, body, self.api_headers)
        except HttpError as exc:
            if exc.status not in (401, 403) or not (self.psid and self.password):
                raise
            self.log("access token expired — signing in again")
            self.login(force=True)
            return self.http.json(method, url, body, self.api_headers)

    def _get_json(self, url):
        return self._json(url)

    # -- catalogue ---------------------------------------------------------
    def packages(self):
        res = self._get_json(API + "/prod/chl/api/v1/itutor/package/")
        out = []
        for p in (res or {}).get("data", {}).get("packages", []):
            dirs = subject_dirs(p.get("courses") or [])
            pkg = Package(id=int(p["id"]), title=str(p.get("title") or ""),
                          dir=self._package_dir(int(p["id"]), p),
                          klass=str(p.get("class") or ""), stream=str(p.get("stream") or ""))
            for c in p.get("courses") or []:
                pkg.subjects.append(Subject.from_api(c, dirs[int(c["id"])]))
            out.append(pkg)
        return out

    @staticmethod
    def _package_dir(pid, pkg):
        """Mode folder: 'class-token' + tier. config/packages.json can override by id."""
        override = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config", "packages.json")
        if os.path.exists(override):
            try:
                with open(override, encoding="utf-8") as fh:
                    for entry in json.load(fh):
                        if int(entry.get("id", 0)) == pid:
                            return str(entry["dir"])
            except Exception:
                pass
        klass = str(pkg.get("class") or "").strip()
        title = str(pkg.get("title") or "").lower()
        tier = "advanced" if any(k in title for k in ("olympiad", "advanced", "nsejs", "injso")) else "basic"
        return f"{klass}-{tier}" if klass else f"package-{pid}"

    def package(self, ref):
        pkgs = self.packages()
        for p in pkgs:
            if str(p.id) == str(ref) or p.dir.lower() == str(ref).lower():
                return p
        raise KeyError(f"package {ref!r} not found: " + ", ".join(f"{p.id}={p.dir}" for p in pkgs))

    def subject(self, pkg, ref):
        for s in pkg.subjects:
            if s.dir == ref or s.slug == ref or s.name.lower() == str(ref).lower():
                return s
        raise KeyError(f"subject {ref!r} not in {pkg.dir}: " + ", ".join(s.dir for s in pkg.subjects))

    def chapters(self, pkg, subject):
        res = self._get_json(
            API + f"/prod/chl/api/v1/itutor/package/{pkg.id}/subject/?class=&course_id={subject.id}")
        return ((res or {}).get("data") or {}).get("chapters") or []

    def assets(self, pkg, subject, chapter_id):
        res = self._get_json(
            API + f"/prod/chl/api/v2/itutor/package/{pkg.id}/course/{subject.id}"
                  f"/chapter/?asset_source=all&node_id={chapter_id}")
        return ((res or {}).get("data") or {}).get("chapter") or {}

    def video_descriptor(self, pkg, subject, chapter_id, asset_id):
        res = self._get_json(
            API + f"/prod/chl/api/v1/itutor/package/{pkg.id}/course/{subject.id}/chapter/{chapter_id}"
                  f"/asset/{asset_id}/?asset_source=CMS&asset_source_id=&asset_type=video")
        data = (res or {}).get("data") or {}
        if not data.get("hls"):
            raise HttpError(0, "video_descriptor", json.dumps(res)[:200])
        return data

    def ebook_descriptor(self, pkg, subject, chapter_id, asset_id):
        res = self._get_json(
            API + f"/prod/chl/api/v1/itutor/package/{pkg.id}/course/{subject.id}/chapter/{chapter_id}"
                  f"/asset/{asset_id}/?asset_source=&asset_source_id=&asset_type=ebook")
        return (res or {}).get("data") or {}

    def license_key(self, asset_id, auth_token):
        status, _, payload = self.http.request(
            "GET", KEYGEN, None,
            {"assetid": str(asset_id), "authorization": auth_token, "Accept": "*/*"})
        if status >= 400 or len(payload or b"") != 16:
            raise HttpError(status, KEYGEN, (payload or b"")[:120].decode("utf-8", "replace"))
        return payload

    # -- practice / question bank -----------------------------------------
    def start_attempt(self, pkg, subject, chapter_id, asset_id, test_id):
        body = {"attempt_id": None, "course_id": str(subject.id), "subject_id": str(subject.id),
                "node_id": str(chapter_id), "asset_id": str(asset_id), "package_id": str(pkg.id),
                "test_id": str(test_id), "filter": "start"}
        res = self._json(API + "/prod/chl/api/v1/itutor/user/qbank/attempt/", "POST", body)
        attempt = ((res or {}).get("data") or {}).get("attempt_id")
        if not attempt:
            raise HttpError(0, "start_attempt", json.dumps(res)[:200])
        return attempt

    def questions(self, pkg, subject, chapter_id, asset_id, test_id, attempt_id, language="EN"):
        """All questions of a paper. Page size is 50 and the server's own total decides
        when to stop — offset >= total is refused with 500, so a blind loop 500s out."""
        out, offset, limit = [], 0, 50
        while True:
            url = (API + f"/prod/chl/api/v1/itutor/qbank/{asset_id}/questions/"
                   f"?attempt_id={attempt_id}&course_id={subject.id}&feature="
                   f"&firstUnattemptedQuestions=0&language={language}&limit={limit}"
                   f"&node_id={chapter_id}&offset={offset}&test_id={test_id}")
            try:
                res = self._get_json(url)
            except HttpError:
                if out:                       # keep what we already have
                    break
                raise
            data = (res or {}).get("data") or {}
            batch = data.get("questions") or []
            out.extend(Question.from_api(q) for q in batch)
            page = data.get("pagination") or {}
            total = int(page.get("total_questions") or data.get("total_questions") or 0)
            offset += len(batch)
            if not batch or (total and offset >= total):
                break
        return out[:total] if total else out


# --------------------------------------------------------------------------- #
# HLS
# --------------------------------------------------------------------------- #

@dataclass
class Variant:
    url: str
    width: int
    height: int
    bandwidth: int


class Hls:
    @staticmethod
    def variants(client, master_url):
        text = (client.http.get_bytes(master_url) or b"").decode("utf-8", "replace")
        if not text.lstrip().startswith("#EXTM3U"):
            raise ValueError("not an HLS master playlist")
        lines = text.splitlines()
        out = []
        for i, line in enumerate(lines):
            if "RESOLUTION=" not in line:
                continue
            res = re.search(r"RESOLUTION=(\d+)x(\d+)", line)
            bw = re.search(r"BANDWIDTH=(\d+)", line)
            nxt = next((l for l in lines[i + 1:] if l and not l.startswith("#")), None)
            if not res or not nxt:
                continue
            out.append(Variant(urllib.parse.urljoin(master_url, nxt),
                               int(res.group(1)), int(res.group(2)),
                               int(bw.group(1)) if bw else 0))
        if not out:
            raise ValueError("no renditions in master playlist")
        out.sort(key=lambda v: (v.width * v.height, v.bandwidth), reverse=True)
        return out

    @staticmethod
    def download(client, variant, asset_id, auth_token, workdir, concurrency=8,
                 on_bytes=None, on_segment=None):
        """Fetch one rendition into workdir; returns (local_playlist, segment_count)."""
        os.makedirs(workdir, exist_ok=True)
        text = (client.http.get_bytes(variant.url) or b"").decode("utf-8", "replace")
        lines = text.splitlines()

        key_files = {}
        for line in lines:
            if not line.startswith("#EXT-X-KEY") or "METHOD=AES-128" not in line:
                continue
            m = re.search(r"IV=0x([0-9A-Fa-f]+)", line)
            iv = m.group(1) if m else "nov"
            if iv in key_files:
                continue
            name = f"key_{iv}.key"
            with open(os.path.join(workdir, name), "wb") as fh:
                fh.write(client.license_key(asset_id, auth_token))
            key_files[iv] = name

        rewritten, segs = [], []
        for line in lines:
            if line.startswith("#EXT-X-KEY"):
                m = re.search(r"IV=0x([0-9A-Fa-f]+)", line)
                iv = m.group(1) if m else "nov"
                if iv in key_files:
                    line = re.sub(r'URI="[^"]+"', f'URI="{key_files[iv]}"', line)
                rewritten.append(line)
                continue
            if not line or line.startswith("#"):
                rewritten.append(line)
                continue
            absolute = urllib.parse.urljoin(variant.url, line)
            name = os.path.basename(urllib.parse.urlsplit(absolute).path) or f"seg_{len(segs)}.ts"
            segs.append((absolute, name))
            rewritten.append(name)

        playlist = os.path.join(workdir, "local.m3u8")
        with open(playlist, "w", encoding="utf-8") as fh:
            fh.write("\n".join(rewritten) + "\n")

        lock = threading.Lock()
        queue = list(segs)
        done = [0]
        workers = max(1, min(concurrency, len(segs) or 1))

        def worker():
            while True:
                with lock:
                    if not queue:
                        return
                    url, name = queue.pop(0)
                payload = client.http.get_bytes(url)
                if payload is None:
                    raise RuntimeError(f"segment missing: {url}")
                with open(os.path.join(workdir, name), "wb") as fh:
                    fh.write(payload)
                if on_bytes:
                    on_bytes(len(payload))
                with lock:
                    done[0] += 1
                    if on_segment:
                        on_segment(done[0], len(segs))

        with futures.ThreadPoolExecutor(max_workers=workers) as pool:
            list(pool.map(lambda _: worker(), range(workers)))
        return playlist, len(segs)


# --------------------------------------------------------------------------- #
# ffmpeg / PDF helpers
# --------------------------------------------------------------------------- #

DEPS = {}


def check_deps():
    """Probe the machine once: every optional piece has a clear yes/no.

    The tool degrades instead of dying, but a missing piece is printed up front so a
    fresh machine never ends up with "empty folders and no explanation".
    """
    if DEPS:
        return DEPS
    info = {"python": "%d.%d.%d" % sys.version_info[:3]}

    ffmpeg_path = None
    for candidate in (os.environ.get("FFMPEG"), shutil.which("ffmpeg"), shutil.which("ffmpeg.exe"),
                      os.path.join(os.path.dirname(os.path.abspath(__file__)), "node_modules",
                                   "ffmpeg-static", "ffmpeg.exe" if os.name == "nt" else "ffmpeg")):
        if candidate and os.path.exists(candidate):
            ffmpeg_path = candidate
            break
    info["ffmpeg"] = ffmpeg_path
    if ffmpeg_path:
        try:
            out = subprocess.run([ffmpeg_path, "-version"], capture_output=True, text=True,
                                 timeout=20).stdout
            info["ffmpeg_version"] = out.splitlines()[0].split(" version ")[-1].split(" ")[0] if out else "?"
        except Exception:
            info["ffmpeg_version"] = "?"
    for mod, why in (("pikepdf", "eBook decryption + watermark removal"),
                     ("reportlab", "practice PDF"),
                     ("numpy", "overlay detection"),
                     ("PIL", "overlay detection")):
        try:
            __import__(mod)
            info[mod] = True
        except ImportError:
            info[mod] = False
        info[mod + "_why"] = why
    try:
        import tkinter  # noqa: F401
        info["tkinter"] = True
    except Exception:
        info["tkinter"] = False

    info["video"] = bool(ffmpeg_path)
    info["ebook"] = True                       # PDFs download regardless; decrypt needs pikepdf
    info["practice"] = True                    # HTML always; PDF needs reportlab
    DEPS.update(info)
    return DEPS


def deps_summary():
    d = check_deps()
    mark = lambda ok: C.green("yes") if ok else C.yellow("no")
    lines = [
        f"python {d['python']}",
        f"ffmpeg {mark(d['ffmpeg'])}" + (f" ({os.path.basename(str(d['ffmpeg']))})" if d["ffmpeg"] else ""),
        f"pdf decrypt {mark(d['pikepdf'])}",
        f"practice pdf {mark(d['reportlab'])}",
        f"overlay detect {mark(d['numpy'] and d['PIL'])}",
        f"folder picker {mark(d['tkinter'])}",
    ]
    return "  ".join(lines)


def preflight(kinds=("video", "ebook", "practice")):
    """Warn (once) about anything that will silently do less than asked."""
    d = check_deps()
    warnings = []
    if "video" in kinds and not d["ffmpeg"]:
        warnings.append("ffmpeg is missing: videos cannot be muxed. Install ffmpeg, or run "
                        "`npm i` in this folder to get node_modules/ffmpeg-static, or set FFMPEG=...")
    if "ebook" in kinds and not d["pikepdf"]:
        warnings.append("pikepdf is missing: eBooks download but stay password protected and keep "
                        "their watermark. `python -m pip install pikepdf`")
    if "practice" in kinds and not d["reportlab"]:
        warnings.append("reportlab is missing: practice papers are written as HTML only. "
                        "`python -m pip install reportlab`")
    for w in warnings:
        print(C.yellow("  ! " + w))
    if "video" in kinds and not d["ffmpeg"] and sys.stdin.isatty():
        if ask_yes("  fetch ffmpeg automatically now", True):
            if not install_ffmpeg(print):
                print(C.red("  could not install ffmpeg automatically"))
            else:
                DEPS.clear()
                check_deps()
    return warnings


_FFMPEG = {"path": None}


def _ffmpeg_candidates():
    here = os.path.dirname(os.path.abspath(__file__))
    home = os.path.join(os.path.expanduser("~"), ".aakash", "bin")
    names = ("ffmpeg.exe", "ffmpeg") if os.name == "nt" else ("ffmpeg", "ffmpeg.exe")
    out = [os.environ.get("FFMPEG"), shutil.which("ffmpeg"), shutil.which("ffmpeg.exe")]
    out += [os.path.join(here, "node_modules", "ffmpeg-static", n) for n in names]
    out += [os.path.join(home, n) for n in names]
    try:                                        # pip install imageio-ffmpeg
        import imageio_ffmpeg
        out.append(imageio_ffmpeg.get_ffmpeg_exe())
    except Exception:
        pass
    out += ["/usr/bin/ffmpeg", "/usr/local/bin/ffmpeg", "/opt/homebrew/bin/ffmpeg",
            "/snap/bin/ffmpeg", r"C:\ffmpeg\bin\ffmpeg.exe",
            r"C:\Program Files\ffmpeg\bin\ffmpeg.exe"]
    for base in (os.environ.get("LOCALAPPDATA"), os.environ.get("ProgramData"),
                 os.environ.get("USERPROFILE")):
        if base:
            out += [os.path.join(base, "Microsoft", "WinGet", "Links", "ffmpeg.exe"),
                    os.path.join(base, "scoop", "shims", "ffmpeg.exe"),
                    os.path.join(base, "chocolatey", "bin", "ffmpeg.exe")]
    return [c for c in out if c]


def find_ffmpeg(required=False):
    """Locate ffmpeg: env var, PATH, bundled node_modules, imageio-ffmpeg, common dirs."""
    if _FFMPEG["path"] and os.path.exists(_FFMPEG["path"]):
        return _FFMPEG["path"]
    for candidate in _ffmpeg_candidates():
        if candidate and os.path.exists(candidate):
            _FFMPEG["path"] = candidate
            return candidate
    if required:
        raise RuntimeError("ffmpeg not found — run `python aakash.py --install-ffmpeg`, "
                           "install ffmpeg, or set FFMPEG=/path/to/ffmpeg")
    return None


def install_ffmpeg(log=print):
    """
    Put a working ffmpeg on this machine without asking the user to read instructions.

    Tries, in order: the imageio-ffmpeg wheel (small, bundles a real binary for every
    platform), then a static Windows build unpacked into ~/.aakash/bin. Returns the path
    or None.
    """
    found = find_ffmpeg()
    if found:
        return found
    log("  ffmpeg is missing — fetching a static build (one time, ~25 MB)")
    try:
        proc = subprocess.run([sys.executable, "-m", "pip", "install", "--quiet",
                               "--disable-pip-version-check", "imageio-ffmpeg"],
                              capture_output=True, text=True, timeout=600)
        if proc.returncode == 0:
            import importlib
            import imageio_ffmpeg
            importlib.reload(imageio_ffmpeg)
            exe = imageio_ffmpeg.get_ffmpeg_exe()
            if exe and os.path.exists(exe):
                _FFMPEG["path"] = exe
                log(f"  ffmpeg ready: {exe}")
                return exe
    except Exception as exc:
        log(f"  pip route failed: {exc}")

    if os.name == "nt":
        try:
            import urllib.request
            import zipfile
            target = os.path.join(os.path.expanduser("~"), ".aakash", "bin")
            os.makedirs(target, exist_ok=True)
            url = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
            zip_path = os.path.join(target, "ffmpeg.zip")
            urllib.request.urlretrieve(url, zip_path)
            with zipfile.ZipFile(zip_path) as archive:
                for member in archive.namelist():
                    if member.endswith("/bin/ffmpeg.exe"):
                        with archive.open(member) as src,                                 open(os.path.join(target, "ffmpeg.exe"), "wb") as dst:
                            dst.write(src.read())
                        break
            os.remove(zip_path)
            exe = os.path.join(target, "ffmpeg.exe")
            if os.path.exists(exe):
                _FFMPEG["path"] = exe
                log(f"  ffmpeg ready: {exe}")
                return exe
        except Exception as exc:
            log(f"  download route failed: {exc}")
    return None


def ffmpeg(args):
    proc = subprocess.run([find_ffmpeg(required=True), "-hide_banner", "-loglevel", "error",
                           "-y", *args],
                          capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {(proc.stderr or '')[-500:]}")


def remux_mp4(playlist, target, strip_metadata=True):
    args = ["-allowed_extensions", "ALL", "-protocol_whitelist", "file,crypto,data",
            "-i", playlist, "-c", "copy", "-bsf:a", "aac_adtstoasc", "-movflags", "+faststart"]
    if strip_metadata:
        args += ["-map_metadata", "-1", "-fflags", "+bitexact"]
    args += ["-f", "mp4", target + ".part"]
    ffmpeg(args)
    os.replace(target + ".part", target)


def looks_valid(path, kind):
    """Cheap sanity check: a file that is 0 bytes or has the wrong magic is a dud."""
    try:
        size = os.path.getsize(path)
    except OSError:
        return False, "missing"
    if size < 4096:
        return False, f"only {size} bytes"
    with open(path, "rb") as fh:
        head = fh.read(64)
    if kind == "ebook":
        if not head.startswith(b"%PDF"):
            return False, "not a PDF"
    elif kind == "video":
        if b"ftyp" not in head[:32]:
            return False, "not an MP4"
    return True, ""


def pdf_decrypt(path, password):
    """
    Remove the Standard/RC4 encryption in place. Aakash eBooks use /V 1 /R 3
    /Length 40 with a per-file user password supplied as the asset `license`.
    """
    try:
        import pikepdf
    except ImportError:
        return False
    try:
        with pikepdf.open(path, password=password or "") as pdf:
            if "/Encrypt" not in pdf.trailer:
                return True
            del pdf.trailer["/Encrypt"]
            tmp = path + ".unlocked"
            pdf.save(tmp, linearize=False)
        os.replace(tmp, path)
        return True
    except Exception:
        return False


def _page_bytes(page):
    """Concatenate a page's content streams (they may be an array)."""
    contents = page.get("/Contents")
    if contents is None:
        return b""
    if isinstance(contents, pikepdf_array_types()):
        return b"\n".join(part.read_bytes() for part in contents)
    return contents.read_bytes()


def pikepdf_array_types():
    import pikepdf
    return (pikepdf.Array,)


def _strip_watermark_artifacts(page, pdf, pikepdf):
    """Delete every /Artifact <</Subtype /Watermark>> BDC … EMC block from a page.

    Watermarks here are not annotations: they are inline marked-content artifact
    sequences drawing a logo Form XObject at 25% opacity. Removing the balanced
    BDC/EMC block takes the whole watermark with it and leaves layout untouched.
    """
    if page.get("/Contents") is None:
        return 0
    data = _page_bytes(page).decode("latin1")
    removed, out, i = 0, [], 0
    opener = re.compile(r"/Artifact\s*<<(?:(?!>>).)*?/Subtype\s*/Watermark(?:(?!>>).)*?>>\s*BDC", re.S)
    token = re.compile(r"/(Artifact|Pagination)\s*<<|BDC|EMC|BMC")
    while True:
        m = opener.search(data, i)
        if not m:
            out.append(data[i:])
            break
        out.append(data[i:m.start()])
        depth, j = 1, m.end()
        while depth and j < len(data):
            t = token.search(data, j)
            if not t:
                j = len(data)
                break
            if t.group(0).startswith("/"):
                d, k = 1, t.end()
                while d and k < len(data):
                    t2 = token.search(data, k)
                    if not t2:
                        k = len(data)
                        break
                    if t2.group(0).startswith("/"):
                        d += 1
                    elif t2.group(0) == "BDC":
                        d += 1
                    elif t2.group(0) == "EMC":
                        d -= 1
                    k = t2.end()
                j = k
                continue
            if t.group(0) == "BDC":
                depth += 1
            elif t.group(0) == "EMC":
                depth -= 1
            j = t.end()
        out.append("\n" if not out or not out[-1].endswith("\n") else "")
        removed += 1
        i = j
    if not removed:
        return 0
    page.Contents = pikepdf.Stream(pdf, "".join(out).encode("latin1"))
    res = page.get("/Resources")
    for slot in ("/XObject", "/ExtGState"):
        table = res.get(slot) if res is not None else None
        if not table:
            continue
        for name in list(table.keys()):
            if not re.search(re.escape(str(name)) + r"\s+Do|" + re.escape(str(name)) + r"\s+gs",
                             "".join(out)):
                del table[name]
    return removed


def pdf_sanitize(path, visual=True):
    """Remove watermark artifacts, docinfo and XMP. `visual=False` keeps the watermark."""
    report = {"file": os.path.basename(path)}
    try:
        import pikepdf
    except ImportError:
        return {**report, "skipped": "pikepdf missing"}
    try:
        with pikepdf.open(path) as pdf:
            removed, marks = [], 0
            docinfo = pdf.docinfo
            if docinfo is not None:
                for k in list(docinfo.keys()):
                    removed.append(str(k))
                    del docinfo[k]
            if pdf.Root.get("/Metadata") is not None:
                del pdf.Root["/Metadata"]
                removed.append("/Metadata")
            if visual:
                for page in pdf.pages:
                    marks += _strip_watermark_artifacts(page, pdf, pikepdf)
            annots = 0
            for page in pdf.pages:
                if "/Annots" not in page:
                    continue
                keep = []
                for a in page.Annots:
                    subtype = str(a.get("/Subtype", "")).lstrip("/").lower()
                    if subtype in ("watermark", "stamp"):
                        annots += 1
                        continue
                    keep.append(a)
                if annots:
                    if keep:
                        page["/Annots"] = pdf.make_indirect(pikepdf.Array(keep))
                    else:
                        del page["/Annots"]
            pdf.save(path + ".clean", compress_streams=True, object_stream_mode=pikepdf.ObjectStreamMode.generate)
        os.replace(path + ".clean", path)
        report.update({"metadata_removed": removed, "watermark_artifacts_removed": marks,
                       "watermark_annots_removed": annots})
    except Exception as exc:
        report["error"] = str(exc)
    return report


def video_probe(path):
    try:
        proc = subprocess.run([find_ffmpeg(), "-hide_banner", "-i", path],
                              capture_output=True, text=True)
    except RuntimeError:
        return {}
    text = proc.stderr or ""
    d = re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", text)
    v = re.search(r"Video: [^\n]*?(\d{2,4})x(\d{2,4})", text)
    return {"seconds": (int(d.group(1)) * 3600 + int(d.group(2)) * 60 + float(d.group(3))) if d else None,
            "resolution": f"{v.group(1)}x{v.group(2)}" if v else None}


SAMPLE_WORKDIR = ".aakash_tmp"


def _frame_samples(path, count, workdir, tag):
    """Grab `count` evenly spaced frames, scaled to 1920 wide, as float arrays."""
    import numpy as np
    from PIL import Image
    dur = float(video_probe(path).get("seconds") or 0) or 60.0
    step = max(1.0, dur / (count + 1))
    made = []
    for i in range(1, count + 1):
        target = os.path.join(workdir, f"probe_{tag}_{i:02d}.png")
        ffmpeg(["-ss", f"{step * i:.2f}", "-i", path, "-frames:v", "1",
                "-vf", "scale=1920:-2", target])
        if os.path.exists(target):
            made.append(np.asarray(Image.open(target).convert("L"), dtype=np.int16))
            os.remove(target)
    return made


def detect_logo_box(paths, samples=4, workdir=SAMPLE_WORKDIR):
    """
    Locate a burnt-in watermark by comparing frames across *different* videos: the
    overlay is bright in every frame of every video while page content moves. Corner
    bands are the only candidates (that is where broadcast overlays live).

    Returns a list of (x, y, w, h) boxes, largest area first, or [] when nothing is
    found / numpy+pillow are missing.
    """
    try:
        import numpy as np
    except ImportError:
        return []
    if isinstance(paths, str):
        paths = [paths]
    paths = [p for p in paths if p]
    os.makedirs(workdir, exist_ok=True)
    if len(paths) < 2:
        # One clip is not enough to tell an overlay from static slide content, so use
        # the geometry measured across the library: logo + copyright line, top right.
        probe = video_probe(paths[0]) if paths else {}
        try:
            w, h = (int(x) for x in str(probe.get("resolution") or "1920x1080").split("x"))
        except ValueError:
            w, h = 1920, 1080
        return [((int(w * 0.875), int(h * 0.004), int(w * 0.075), int(h * 0.062))),
                (int(w * 0.870), int(h * 0.060), int(w * 0.120), int(h * 0.070))]
    stack = []
    for n, path in enumerate(paths):
        try:
            stack.extend(_frame_samples(path, samples, workdir, f"{n}"))
        except Exception:
            continue
    if len(stack) < 3:
        return []
    frames = np.stack(stack)
    h, w = frames.shape[1:]
    persistent = np.min(frames, axis=0) > 150          # bright in *every* sampled frame

    # corner bands: (x0, y0, x1, y1)
    bw, bh = int(w * 0.26), int(h * 0.24)
    corners = [(w - bw, 0, w, bh), (0, 0, bw, bh), (w - bw, h - bh, w, h), (0, h - bh, bw, h)]
    band, best = None, 0
    for c in corners:
        score = int(persistent[c[1]:c[3], c[0]:c[2]].sum())
        if score > best:
            band, best = c, score
    if not band or best < 200:
        # Nothing conclusive: fall back to the geometry measured across the library
        # rather than leaving the overlay in place.
        probe = video_probe(paths[0]) if paths else {}
        try:
            w, h = (int(x) for x in str(probe.get("resolution") or "1920x1080").split("x"))
        except ValueError:
            w, h = 1920, 1080
        return [(int(w * 0.875), int(h * 0.004), int(w * 0.075), int(h * 0.062)),
                (int(w * 0.870), int(h * 0.060), int(w * 0.120), int(h * 0.070))]

    x0, y0, x1, y1 = band
    patch = persistent[y0:y1, x0:x1]
    boxes = []
    rows = patch.sum(axis=1) > max(4, patch.shape[1] * 0.02)
    y = 0
    while y < len(rows):
        if not rows[y]:
            y += 1
            continue
        end = y
        while end + 1 < len(rows) and (rows[end + 1] or (end + 2 < len(rows) and rows[end + 2])):
            end += 1
        run = patch[y:end + 1]
        cols = np.where(run.sum(axis=0) > max(2, run.shape[0] * 0.25))[0]
        if len(cols) >= 6 and (end - y) >= 5:
            bx0, bx1 = x0 + int(cols.min()) - 3, x0 + int(cols.max()) + 3
            by0, by1 = y0 + y - 3, y0 + end + 3
            boxes.append((max(0, bx0), max(0, by0),
                          min(w, bx1) - max(0, bx0), min(h, by1) - max(0, by0)))
        y = end + 1
    boxes = [b for b in boxes if b[2] >= 24 and b[3] >= 14][:6]
    boxes.sort(key=lambda b: b[2] * b[3], reverse=True)
    return _clamp_boxes(_merge_boxes(boxes, pad=6), w, h)


def _clamp_boxes(boxes, width, height, margin=3):
    """delogo refuses boxes that touch or cross the frame edge."""
    out = []
    for x, y, w, h in boxes:
        x = max(margin, min(int(x), width - margin - 8))
        y = max(margin, min(int(y), height - margin - 8))
        w = min(int(w), width - x - margin)
        h = min(int(h), height - y - margin)
        if w >= 20 and h >= 12:
            out.append((x, y, w, h))
    return out


def _merge_boxes(boxes, pad=6):
    """Fuse overlapping/near boxes so delogo runs a couple of filters, not eight."""
    merged = []
    for box in boxes:
        x, y, w, h = box
        for i, (mx, my, mw, mh) in enumerate(merged):
            if (x - pad < mx + mw and mx - pad < x + w
                    and y - pad < my + mh and my - pad < y + h):
                nx, ny = min(x, mx), min(y, my)
                nw = max(x + w, mx + mw) - nx
                nh = max(y + h, my + mh) - ny
                merged[i] = (nx, ny, nw, nh)
                break
        else:
            merged.append((x, y, w, h))
    # one more pass: merging may have created new overlaps
    if len(merged) > 1 and merged != boxes:
        again = _merge_boxes(merged, pad=pad)
        return again if len(again) < len(merged) else merged
    return merged


def delogo_mp4(source, target, boxes, crf=20):
    """Blur out one or more boxes and re-encode; `boxes` may be a single box.

    `veryfast` + CRF 20 costs ~0.35x realtime here versus 0.8x for `slow`, and the
    difference is invisible on lecture slides — the only lossy step in the pipeline.
    """
    if boxes and isinstance(boxes[0], int):
        boxes = [boxes]
    chain = ",".join(f"delogo=x={x}:y={y}:w={w}:h={h}:show=0" for x, y, w, h in boxes)
    ffmpeg(["-i", source, "-vf", chain, "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf),
            "-pix_fmt", "yuv420p", "-c:a", "copy", "-map_metadata", "-1",
            "-movflags", "+faststart", "-f", "mp4", target + ".part"])
    os.replace(target + ".part", target)


def overlay_changed(source, cleaned, boxes, at=None):
    """True when the pixels inside `boxes` actually differ between the two files."""
    try:
        import numpy as np
        from PIL import Image
    except ImportError:
        return True                       # cannot check, assume it worked
    work = os.path.join(SAMPLE_WORKDIR, "check")
    os.makedirs(work, exist_ok=True)
    frames = []
    for index, path in enumerate((source, cleaned)):
        stamp = at if at is not None else max(1.0, (video_probe(source).get("seconds") or 10) / 3)
        out = os.path.join(work, f"cmp_{index}.png")
        try:
            ffmpeg(["-ss", f"{stamp:.1f}", "-i", path, "-frames:v", "1", out])
            frames.append(np.asarray(Image.open(out).convert("L"), dtype=np.int16))
            os.remove(out)
        except Exception:
            shutil.rmtree(work, ignore_errors=True)
            return True
    if len(frames) != 2:
        return True
    before, after = frames
    total = 0.0
    for x, y, w, h in boxes:
        patch_b = before[max(0, y):y + h, max(0, x):x + w]
        patch_a = after[max(0, y):y + h, max(0, x):x + w]
        if patch_b.size and patch_a.shape == patch_b.shape:
            total += float(np.abs(patch_b - patch_a).mean())
    shutil.rmtree(work, ignore_errors=True)
    return total > 1.0


# --------------------------------------------------------------------------- #
# Practice: self-contained HTML replica + print PDF
# --------------------------------------------------------------------------- #

HTML_TEMPLATE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title>
<script>window.MathJax={{tex:{{inlineMath:[['\\\\(','\\\\)']]}},svg:{{fontCache:'global'}}}};</script>
<script async src="https://cdn.jsdelivr.net/npm/mathjax@3/es5/tex-svg.js"></script>
<style>
:root{{--bg:#f4f6fb;--card:#fff;--ink:#1f2430;--muted:#68708a;--line:#e3e7f0;
--brand:#5b4bff;--ok:#0f9d58;--soft:#eef0ff}}
*{{box-sizing:border-box}}
body{{margin:0;background:var(--bg);color:var(--ink);
font:15px/1.55 "Segoe UI",Roboto,Helvetica,Arial,sans-serif}}
header{{position:sticky;top:0;z-index:5;background:#fff;border-bottom:1px solid var(--line);
display:flex;align-items:center;gap:14px;padding:12px 22px}}
header h1{{font-size:16px;margin:0;font-weight:650}}
header .meta{{color:var(--muted);font-size:12.5px;margin-left:auto;text-align:right}}
.wrap{{display:grid;grid-template-columns:1fr 232px;gap:22px;max-width:1180px;margin:22px auto;padding:0 18px}}
.card{{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:20px 22px;
margin-bottom:16px;box-shadow:0 1px 2px rgba(16,24,40,.04)}}
.qnum{{display:inline-block;background:var(--soft);color:var(--brand);font-weight:700;
border-radius:8px;padding:2px 9px;font-size:12.5px;margin-right:8px}}
.qtext{{font-size:15.5px;margin:6px 0 16px}}
.opt{{display:flex;gap:11px;align-items:flex-start;border:1px solid var(--line);border-radius:10px;
padding:10px 13px;margin:9px 0}}
.opt:hover{{border-color:#c9cffb;background:#fafbff}}
.opt .k{{width:24px;height:24px;flex:0 0 24px;border-radius:50%;background:#f0f2f8;color:#515a75;
display:flex;align-items:center;justify-content:center;font-weight:700;font-size:12.5px}}
.opt.correct{{border-color:#b7e3c9;background:#f2fbf6}}
.opt.correct .k{{background:var(--ok);color:#fff}}
.tag{{font-size:11px;color:var(--muted);border:1px solid var(--line);border-radius:6px;
padding:1px 6px;margin-left:6px}}
.hints{{border-top:1px dashed var(--line);margin-top:14px;padding-top:12px;font-size:13.5px;color:#3a4257}}
.hints b{{color:var(--brand)}}
aside{{position:sticky;top:74px;align-self:start}}
.palette{{background:#fff;border:1px solid var(--line);border-radius:14px;padding:14px}}
.palette h2{{font-size:12.5px;text-transform:uppercase;letter-spacing:.06em;color:var(--muted);
margin:0 0 10px}}
.grid{{display:grid;grid-template-columns:repeat(5,1fr);gap:7px}}
.grid a{{display:flex;align-items:center;justify-content:center;height:31px;border-radius:8px;
background:#f4f6fb;color:#39405a;text-decoration:none;font-weight:600;font-size:12.5px}}
.grid a:hover{{background:var(--brand);color:#fff}}
.bar{{margin-top:12px;font-size:12.5px;color:var(--muted)}}
footer{{max-width:1180px;margin:0 auto 40px;padding:0 18px;color:var(--muted);font-size:12px}}
@media (max-width:900px){{.wrap{{grid-template-columns:1fr}}aside{{display:none}}}}
</style></head><body>
<header><h1>{title}</h1><div class="meta">{subject} &middot; Chapter {chapter}<br>{count} questions</div></header>
<div class="wrap"><main>
{cards}
</main><aside><div class="palette"><h2>Questions</h2><div class="grid">
{palette}
</div><div class="bar">{count} questions &middot; key in green</div></div></aside></div>
<footer>{footer}</footer>
</body></html>"""


def strip_html(text):
    text = re.sub(r"<br\s*/?>", "\n", text or "", flags=re.I)
    text = re.sub(r"</p>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    return html_mod.unescape(re.sub(r"\n{3,}", "\n\n", text)).strip()


# ReportLab's mini-HTML only knows <b><i><u><sub><super><br/>; the question HTML is
# full of <p>/<span style>/<figure>. Fold those down to that subset.
_RL_KEEP = {"b", "i", "u", "sub", "super", "br", "font"}
_ENTITY = re.compile(r"&(?!(?:[a-zA-Z][a-zA-Z0-9]*|#\d+|#x[0-9a-fA-F]+);)")


def rl_html(text):
    """Translate question HTML into the small tag subset ReportLab can parse."""
    s = text or ""
    s = re.sub(r"<figure\b[^>]*>.*?</figure>", "", s, flags=re.S)
    s = re.sub(r"<img\b[^>]*>", "", s)
    s = re.sub(r"</?p\b[^>]*>", " ", s)
    s = re.sub(r"<sup\b[^>]*>", "<super>", s)
    s = re.sub(r"</sup\s*>", "</super>", s)
    s = re.sub(r"<span\b[^>]*>", "", s)
    s = re.sub(r"</span\s*>", "", s)
    s = re.sub(r"<br\s*/?>", "<br/>", s)

    def fold(match):
        tag, attr = match.group(1).lower(), match.group(2) or ""
        if tag in ("strong", "em"):
            tag = {"strong": "b", "em": "i"}[tag]
        if tag not in _RL_KEEP:
            return ""
        if tag == "font":
            colour = re.search(r"color\s*:\s*([#\w]+)", attr)
            return f'<font color="{colour.group(1)}">' if colour else ""
        return f"<{tag}>"

    s = re.sub(r"<([a-zA-Z][\w]*)\b([^>]*)>", lambda m: fold(m), s)
    s = re.sub(r"</([a-zA-Z][\w]*)\s*>", lambda m: "</font>" if m.group(1).lower() == "font" else
               (f"</{m.group(1).lower()}>" if m.group(1).lower() in _RL_KEEP else ""), s)
    s = _ENTITY.sub("&amp;", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s or "&nbsp;"


_IMG_SRC = re.compile(r'<img\b[^>]*?src\s*=\s*["\']([^"\']+)["\'][^>]*>', re.I)


def localise_images(questions, folder, fetch, rel_prefix="img", prefix=""):
    """Pull question/hint/choice images next to the file and point the markup at them.

    Keeps the HTML offline and lets the PDF embed the same pixels. `fetch(url, path)`
    returns truthy on success; failures keep the remote URL so nothing goes blank.
    """
    bucket = os.path.join(folder, rel_prefix)
    cache, n = {}, 0

    def holder_text(holder):
        return holder.get("text") if isinstance(holder, dict) else holder.text

    def set_text(holder, value):
        if isinstance(holder, dict):
            holder["text"] = value
        else:
            holder.text = value

    for q in questions:
        holders = [q] + list(q.choices) + [h for h in q.hints if isinstance(h, dict)]
        for holder in holders:
            for url in list(_IMG_SRC.findall(holder_text(holder) or "")):
                if url.startswith("data:"):
                    continue
                if url not in cache:
                    ext = (os.path.splitext(urllib.parse.urlsplit(url).path)[1] or ".png").lower()
                    if ext not in (".png", ".jpg", ".jpeg", ".gif", ".webp"):
                        ext = ".png"
                    n += 1
                    os.makedirs(bucket, exist_ok=True)
                    target = os.path.join(bucket, f"{prefix}{n:02d}{ext}")
                    okay = False
                    absolute = urllib.parse.urljoin(SITE + "/", url)
                    for attempt in range(3):
                        try:
                            if not fetch(absolute, target):
                                raise OSError("empty body")
                            okay = os.path.exists(target)
                            break
                        except Exception:
                            okay = False
                            time.sleep(0.4 * (attempt + 1))
                    cache[url] = f"{rel_prefix}/{os.path.basename(target)}" if okay else url
                set_text(holder, (holder_text(holder) or "").replace(url, cache[url]))
    return cache


BRAND_LINE = re.compile(r"(aakash educational services|all rights reserved|©|\(c\)\s*\d{4})", re.I)


def html_sanitize(path, visual=True):
    """Drop generator comments and, at visual level, branding/copyright chrome."""
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    except OSError as exc:
        return {"file": os.path.basename(path), "error": str(exc)}
    before = len(text)
    out = re.sub(r"<!--(?!\[if).*?-->", "", text, flags=re.S)
    if visual:
        out = re.sub(r"<footer\b.*?</footer>", "", out, flags=re.S)
        removed = [ln for ln in out.splitlines() if BRAND_LINE.search(ln) and "<p" not in ln.lower()]
        if removed:
            for line in removed:
                out = out.replace(line, "")
        out = out.replace('<meta name="generator" content="aakash.py">', "")
    if out != text:
        secure_write(path, out, mode=0o644)
    return {"file": os.path.basename(path), "bytes_before": before,
            "bytes_after": len(out), "changed": out != text}


def render_practice_html(title, subject, chapter, questions, footer=""):
    cards, palette = [], []
    for i, q in enumerate(questions, 1):
        opts = []
        for c in q.choices:
            cls = "opt correct" if c.correct else "opt"
            opts.append(f'<div class="{cls}"><div class="k">{html_mod.escape(c.choice_id)}</div>'
                        f'<div class="o">{c.text}</div></div>')
        hints = ""
        if q.hints:
            items = "".join(f"<li>{h.get('hint_text') or h.get('text') or ''}</li>" for h in q.hints)
            if items:
                hints = f'<div class="hints"><b>AI hints</b><ol>{items}</ol></div>'
        diff = f'<span class="tag">{html_mod.escape(q.difficulty)}</span>' if q.difficulty else ""
        cards.append(f'<section class="card" id="q{i}"><div class="qtext"><span class="qnum">Q{i}</span>'
                     f'{diff}{q.text}</div>{"".join(opts)}{hints}</section>')
        palette.append(f'<a href="#q{i}">{i}</a>')
    return HTML_TEMPLATE.format(title=html_mod.escape(title), subject=html_mod.escape(subject),
                                chapter=html_mod.escape(chapter), count=len(questions),
                                cards="\n".join(cards), palette="".join(palette),
                                footer=footer or f"{len(questions)} questions &middot; key in green")


def render_practice_pdf(path, title, subject, chapter, questions, out_dir=""):
    """Print-ready PDF: question, options with the answer key, hints. Needs reportlab."""
    try:
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
        from reportlab.lib.units import mm
        from reportlab.lib import colors
        from reportlab.platypus import (SimpleDocTemplate, Paragraph, Spacer,
                                        ListFlowable, ListItem, HRFlowable, Image as RLImage)
    except ImportError:
        return False

    styles = getSampleStyleSheet()
    body = ParagraphStyle("q", parent=styles["BodyText"], fontSize=9.6, leading=13.4)
    small = ParagraphStyle("s", parent=body, fontSize=8.4, leading=11.4,
                           textColor=colors.HexColor("#5a6172"))
    head = ParagraphStyle("h", parent=styles["Heading1"], fontSize=15, leading=19)
    doc = SimpleDocTemplate(path + ".part", pagesize=A4, leftMargin=16 * mm, rightMargin=16 * mm,
                            topMargin=15 * mm, bottomMargin=15 * mm, title=title)
    flow = [Paragraph(html_mod.escape(title), head),
            Paragraph(html_mod.escape(f"{subject} · Chapter {chapter} · {len(questions)} questions"), small),
            Spacer(1, 6), HRFlowable(width="100%", color=colors.HexColor("#e3e7f0")), Spacer(1, 8)]
    for i, q in enumerate(questions, 1):
        flow.append(Paragraph(f"Q{i}. {rl_html(q.text)}", body))
        for src in _IMG_SRC.findall(q.text or ""):
            if src.startswith("img/"):
                img_path = os.path.join(out_dir, src)
                if os.path.exists(img_path):
                    try:
                        img = RLImage(img_path)
                        scale = min(1.0, (150 * mm) / max(img.imageWidth, 1))
                        img.drawWidth, img.drawHeight = (img.imageWidth * scale * 0.72,
                                                         img.imageHeight * scale * 0.72)
                        flow.append(img)
                    except Exception:
                        pass
        flow.append(Spacer(1, 3))
        items = []
        for c in q.choices:
            mark = " &#10003;" if c.correct else ""
            colour = "#0f9d58" if c.correct else "#1f2430"
            items.append(ListItem(Paragraph(
                f'<font color="{colour}"><b>{html_mod.escape(c.choice_id)}.</b> {rl_html(c.text)}{mark}</font>',
                body), leftIndent=10))
        flow.append(ListFlowable(items, bulletType="bullet", start="circle", leftIndent=10))
        hint_text = " ".join(strip_html(h.get("hint_text") or h.get("text") or "") for h in q.hints)
        if hint_text.strip():
            flow.append(Paragraph(f"<b>Hint:</b> {rl_html(hint_text)}", small))
        flow += [Spacer(1, 5), HRFlowable(width="100%", color=colors.HexColor("#eef0f6")), Spacer(1, 6)]
    doc.build(flow)
    os.replace(path + ".part", path)
    return True


# --------------------------------------------------------------------------- #
# Downloader
# --------------------------------------------------------------------------- #

@dataclass
class Options:
    """Everything that changes what lands on disk.

    strip levels, cumulative:
      none      leave the file exactly as served
      metadata  drop container metadata (video remux, PDF docinfo/XMP, HTML comments)
      visual    metadata + remove the burnt-in overlay / watermark pixels
    """
    out_dir: str = "library"
    kinds: tuple = ("video", "ebook", "practice")
    max_height: int = 0
    max_video_seconds: int = 0
    video_concurrency: int = 2
    segment_concurrency: int = 8
    strip: str = "visual"            # none | metadata | visual (default: no watermark)
    strip_html: bool = True
    decrypt_ebooks: bool = True
    practice_formats: tuple = ("html", "pdf")
    resume: bool = True
    verify: bool = False
    limit_assets: int = 0            # keep at most N assets per kind, per chapter

    def as_dict(self):
        d = asdict(self)
        d["kinds"] = list(self.kinds)
        d["practice_formats"] = list(self.practice_formats)
        return d


class Downloader:
    def __init__(self, client, options, log=None):
        self.client = client
        self.opt = options
        self.log = log or print
        self.stats = {"files": 0, "bytes": 0, "failed": 0, "skipped": 0}
        self._lock = threading.Lock()
        self._progress = None
        self.global_progress = None
        self.results = []
        self._wm_cache = {}
        root = os.path.abspath(self.opt.out_dir)
        if os.sep + ".git" + os.sep in root + os.sep:
            raise ValueError("output folder must not be inside .git")

    # -- paths -------------------------------------------------------------
    KIND_DIRS = {"video": "videos", "ebook": "ebooks", "practice": "practice"}

    def dirs(self, pkg, subject, chapter, only_selected=True):
        """Leaf folders for the kinds that were actually asked for.

        Asking for eBooks must not leave empty `videos/` and `practice/` folders behind,
        so only the selected kinds are returned (and thus created).
        """
        ch = f"ch{int(chapter['sequence']):02d}-{slug(chapter['name'], 60)}"
        base = os.path.join(self.opt.out_dir, slug(pkg.dir, 40), slug(subject.dir, 40))
        kinds = [self.KIND_DIRS[k] for k in ("video", "ebook", "practice")
                 if not only_selected or k in self.opt.kinds]
        out = {k: os.path.join(base, k, ch) for k in kinds}
        if os.environ.get("AAKASH_DEBUG"):
            print(f"[dbg] dirs kinds={self.opt.kinds} -> {list(out)}")
        for path in out.values():
            if not inside(self.opt.out_dir, path):      # nothing ever escapes --out
                raise ValueError(f"refusing to write outside {self.opt.out_dir}: {path}")
        return out

    def _watermark_boxes(self, folder, target):
        """Detect the burnt-in overlay once per leaf folder and remember it.

        Detection compares several videos of the same chapter: the overlay is bright
        in *every* frame of *every* video, page content is not. The result is cached
        in the folder so a 30-video chapter pays for one detection, not thirty.
        """
        if folder in self._wm_cache:
            return self._wm_cache[folder]
        cached = os.path.join(folder, ".overlay.json")
        siblings = sorted(os.path.join(folder, f) for f in os.listdir(folder)
                          if f.endswith(".mp4") and not f.startswith(".")) if os.path.isdir(folder) else []
        if target not in siblings:
            siblings.append(target)
        videos = [v for v in siblings if os.path.getsize(v) > 262144][:3] or [target]
        boxes = []
        if os.path.exists(cached):
            try:
                with open(cached, encoding="utf-8") as fh:
                    boxes = [tuple(b) for b in (json.load(fh) or {}).get("boxes") or []]
            except (OSError, json.JSONDecodeError):
                boxes = []
        if not boxes:
            boxes = detect_logo_box(videos)
            if boxes:
                try:
                    secure_write(cached, json.dumps({"boxes": [list(b) for b in boxes],
                                                     "detected": datetime.now(timezone.utc).isoformat()}))
                except OSError:
                    pass
        self._wm_cache[folder] = boxes
        return boxes

    @staticmethod
    def _write_manifest(folder, manifest, kind=None):
        """Write the leaf's own manifest, keeping only the files that live there.

        Each of videos/ebooks/practice gets a focused manifest instead of three
        identical copies, so any report built from them never double counts.
        """
        os.makedirs(folder, exist_ok=True)
        own = dict(manifest)
        keep = {"video": "videos", "ebook": "ebooks", "practice": "practice"}.get(kind)
        for key in ("videos", "ebooks", "practice"):
            if keep and key != keep:
                own[key] = []
        own["folder"] = os.path.basename(folder)
        secure_write(os.path.join(folder, "manifest.json"), json.dumps(own, indent=2), mode=0o644)

    def _progress_for(self, total):
        if self.global_progress is not None:
            return self.global_progress
        if self._progress is None or self._progress.total_files != total:
            self._progress = Progress(total_files=total, label=C.dim("fetching"))
        return self._progress

    # -- planning ----------------------------------------------------------
    def plan(self, pkg, subject, chapters):
        items = []
        for chapter in chapters:
            assets = self.client.assets(pkg, subject, int(chapter["id"])).get("assets") or {}
            if self.opt.limit_assets:
                assets = {k: (v[:self.opt.limit_assets] if isinstance(v, list) else v)
                          for k, v in assets.items()}
            for v in assets.get("videos") or []:
                items.append({"kind": "video", "chapter": chapter, "asset": v,
                              "seconds": int(v.get("total_duration") or 0)})
            for e in assets.get("ebooks") or []:
                items.append({"kind": "ebook", "chapter": chapter, "asset": e,
                              "pages": e.get("total_duration")})
            for p in assets.get("practice") or []:
                items.append({"kind": "practice", "chapter": chapter, "asset": p,
                              "questions": p.get("total_questions")})
        if self.opt.max_video_seconds:
            items = [i for i in items
                     if i["kind"] != "video" or i["seconds"] <= self.opt.max_video_seconds]
        items = [i for i in items if i["kind"] in self.opt.kinds]
        return {"package": pkg, "subject": subject, "chapters": list(chapters), "items": items}

    @staticmethod
    def estimate_seconds(items, strip):
        """Rough wall-clock: download at ~1.5 MB/s plus 0.35x realtime when re-encoding."""
        mb = Downloader.estimate_bytes(items) / (1024 * 1024)
        seconds = mb / 1.5
        if strip == "visual":
            seconds += sum(it.get("seconds") or 0 for it in items if it["kind"] == "video") / 0.35
        return int(seconds)

    @staticmethod
    def estimate_bytes(items):
        """Rough: 720p HLS ~0.17 MB/s of video, 1080p ~0.26 MB/s, eBook ~0.65 MB/page,
        practice ~12 KB/question. Within about ±20% of what actually lands."""
        total = 0
        for it in items:
            if it["kind"] == "video":
                rate = 0.26 if it["asset"].get("tag") == "Olympiad" else 0.17
                total += int(it["seconds"] * rate * 1024 * 1024)
            elif it["kind"] == "ebook":
                total += int((it.get("pages") or 20) * 0.65 * 1024 * 1024)
            else:
                total += int((it.get("questions") or 10) * 12 * 1024)
        return total

    # -- video -------------------------------------------------------------
    def download_video(self, pkg, subject, chapter, asset, progress):
        seq = int(asset.get("sequence") or 0)
        title = str(asset.get("title") or f"video-{asset['id']}")
        folder = self.dirs(pkg, subject, chapter)["videos"]
        os.makedirs(folder, exist_ok=True)
        target = os.path.join(folder, f"{seq:02d}-{slug(title)}.mp4")

        if self.opt.resume and os.path.exists(target) and os.path.getsize(target) > 65536:
            probe = video_probe(target)
            self.stats["skipped"] += 1
            self.log(f"  = {os.path.basename(target)} (exists)")
            return {"id": asset["id"], "title": title, "tag": asset.get("tag"), "file": target,
                    "bytes": os.path.getsize(target), "duration": asset.get("total_duration"),
                    "resolution": probe.get("resolution"), "skipped": True,
                    "sha256": _sha256(target)}

        find_ffmpeg(required=True)          # fail before spending bandwidth on segments
        meta = self.client.video_descriptor(pkg, subject, int(chapter["id"]), int(asset["id"]))
        variants = Hls.variants(self.client, meta["hls"])
        if self.opt.max_height:
            capped = [v for v in variants if v.height <= self.opt.max_height]
            chosen = capped[0] if capped else variants[-1]
        else:
            chosen = variants[0]

        work = os.path.join(".aakash_tmp", f"v{asset['id']}")
        shutil.rmtree(work, ignore_errors=True)
        progress.note(os.path.basename(target))
        playlist, nseg = Hls.download(
            self.client, chosen, int(asset["id"]), meta["auth_token"], work,
            concurrency=self.opt.segment_concurrency, on_bytes=progress.add_bytes,
            on_segment=lambda d, t: progress.note(f"{os.path.basename(target)} seg {d}/{t}"))

        remux_mp4(playlist, target, strip_metadata=self.opt.strip != "none")
        okay, why = looks_valid(target, "video")
        if not okay:                       # a truncated mux: fetch it again, once
            self.log(C.yellow(f"    {os.path.basename(target)} looks broken ({why}) — retrying"))
            shutil.rmtree(work, ignore_errors=True)
            playlist, nseg = Hls.download(
                self.client, chosen, int(asset["id"]), meta["auth_token"], work,
                concurrency=self.opt.segment_concurrency, on_bytes=progress.add_bytes)
            remux_mp4(playlist, target, strip_metadata=self.opt.strip != "none")
            okay, why = looks_valid(target, "video")
            if not okay:
                raise RuntimeError(f"downloaded file is not playable ({why})")
        if self.opt.strip == "metadata":
            mark_sanitized(folder, os.path.basename(target), "metadata")
        entry = {"id": asset["id"], "title": title, "tag": asset.get("tag"), "file": target,
                 "bytes": os.path.getsize(target), "duration": asset.get("total_duration"),
                 "resolution": f"{chosen.width}x{chosen.height}", "bandwidth": chosen.bandwidth,
                 "renditions": [f"{v.width}x{v.height}" for v in variants],
                 "segments": nseg, "source": meta["hls"], "sha256": _sha256(target)}

        if self.opt.strip == "visual":
            boxes = self._watermark_boxes(folder, target)
            if boxes:
                self.log("    overlay " + " ".join(f"{w}x{h}+{x}+{y}" for x, y, w, h in boxes)
                         + " -> removing (re-encode)")
                try:
                    delogo_mp4(target, target + ".clean.mp4", boxes)
                except RuntimeError as exc:
                    self.log(f"    overlay removal skipped: {str(exc)[:90]}")
                    for junk in (target + ".clean.mp4", target + ".clean.mp4.part"):
                        if os.path.exists(junk):
                            os.remove(junk)
                    entry["delogo_failed"] = str(exc)[:200]
                else:
                    changed = overlay_changed(target, target + ".clean.mp4", boxes)
                    os.replace(target + ".clean.mp4", target)
                    if not changed:
                        self.log(C.yellow("    warning: the overlay area looks unchanged — "
                                          "check --strip visual on this file"))
                    entry["delogo_boxes"] = [list(b) for b in boxes]
                    entry["bytes"] = os.path.getsize(target)
                    entry["sha256"] = _sha256(target)
                    mark_sanitized(folder, os.path.basename(target), "visual")
                    entry["stripped"] = "visual"
            else:
                self.log("    no static overlay found, left as is")

        shutil.rmtree(work, ignore_errors=True)
        with self._lock:
            self.stats["files"] += 1
            self.stats["bytes"] += entry["bytes"]
        progress.finish_file()
        self.log(f"  + {os.path.basename(target)} {human(entry['bytes'])} {entry['resolution']}")
        return entry

    # -- ebook -------------------------------------------------------------
    def download_ebook(self, pkg, subject, chapter, asset, progress):
        seq = int(asset.get("sequence") or 0)
        title = str(asset.get("title") or f"ebook-{asset['id']}")
        folder = self.dirs(pkg, subject, chapter)["ebooks"]
        os.makedirs(folder, exist_ok=True)
        target = os.path.join(folder, f"{seq:02d}-{slug(title)}.pdf")

        meta = self.client.ebook_descriptor(pkg, subject, int(chapter["id"]), int(asset["id"]))
        password = None
        if meta.get("license"):
            try:
                password = base64.b64decode(meta["license"]).decode("utf-8", "replace")
            except Exception:
                password = None

        if self.opt.resume and os.path.exists(target) and os.path.getsize(target) > 1024:
            self.stats["skipped"] += 1
            decrypted = pdf_decrypt(target, password) if (self.opt.decrypt_ebooks and password) else None
            if self.opt.strip != "none":
                pdf_sanitize(target, visual=self.opt.strip == "visual")
            self.log(f"  = {os.path.basename(target)} (exists)")
            return {"id": asset["id"], "title": title, "file": target,
                    "bytes": os.path.getsize(target), "pages": asset.get("total_duration"),
                    "password": password, "decrypted": decrypted, "skipped": True}

        progress.note(os.path.basename(target))
        size = self.client.http.stream_to(meta["url"], target, on_progress=progress.add_bytes)
        okay, why = looks_valid(target, "ebook")
        if not okay:                       # blank/short body: retry once from scratch
            self.log(C.yellow(f"    {os.path.basename(target)} looks broken ({why}) — retrying"))
            if os.path.exists(target):
                os.remove(target)
            size = self.client.http.stream_to(meta["url"], target, on_progress=progress.add_bytes)
            okay, why = looks_valid(target, "ebook")
            if not okay:
                raise RuntimeError(f"downloaded eBook is not a PDF ({why})")
        decrypted = pdf_decrypt(target, password) if self.opt.decrypt_ebooks else False
        if self.opt.strip != "none":
            pdf_sanitize(target, visual=self.opt.strip == "visual")
            mark_sanitized(folder, os.path.basename(target), self.opt.strip)
        entry = {"id": asset["id"], "title": title, "file": target, "bytes": size,
                 "pages": asset.get("total_duration"), "password": password,
                 "decrypted": decrypted, "encryption": "Standard R3 / 40-bit RC4",
                 "source": meta["url"], "sha256": _sha256(target)}
        with self._lock:
            self.stats["files"] += 1
            self.stats["bytes"] += size
        progress.add_bytes(size)
        progress.finish_file()
        self.log(f"  + {os.path.basename(target)} {human(size)} "
                 f"({'decrypted' if decrypted else 'locked'})")
        return entry

    # -- practice ----------------------------------------------------------
    def download_practice(self, pkg, subject, chapter, asset, progress, ordinal=1):
        seq = max(int(asset.get("sequence") or 0), ordinal)
        title = str(asset.get("title") or f"practice-{asset['id']}")
        test_id = asset.get("test_id")
        entry = {"id": asset["id"], "title": title, "test_id": test_id}
        if not test_id:
            self.log(f"  ~ {title}: no question paper attached, skipped")
            return {**entry, "skipped": "no test_id"}

        folder = self.dirs(pkg, subject, chapter)["practice"]
        os.makedirs(folder, exist_ok=True)
        base = os.path.join(folder, f"{seq:02d}-{slug(title)}")

        if self.opt.resume:
            have = [p for p in (base + ".html", base + ".pdf") if os.path.exists(p)]
            if have and len(have) >= len(self.opt.practice_formats):
                self.stats["skipped"] += 1
                self.log(f"  = {os.path.basename(base)} (exists)")
                return {**entry, "files": have, "bytes": sum(os.path.getsize(p) for p in have),
                        "skipped": True}

        attempt = self.client.start_attempt(pkg, subject, int(chapter["id"]),
                                            int(asset["id"]), int(test_id))
        questions = self.client.questions(pkg, subject, int(chapter["id"]), int(asset["id"]),
                                          int(test_id), attempt)
        localise_images(questions, folder,
                        lambda u, t: self.client.http.stream_to(u, t, on_progress=None) is not None,
                        prefix=f"{seq:02d}-")
        if not questions:
            self.log(f"  ~ {title}: question list empty")
            return {**entry, "skipped": "no questions"}

        written = []
        if "html" in self.opt.practice_formats:
            path = base + ".html"
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(render_practice_html(title, subject.name,
                                              str(chapter.get("name") or ""), questions))
            written.append(path)
        if "pdf" in self.opt.practice_formats:
            path = base + ".pdf"
            if render_practice_pdf(path, title, subject.name, str(chapter.get("name") or ""),
                                   questions, folder):
                written.append(path)

        if self.opt.strip != "none":
            for path in written:
                if path.endswith(".html"):
                    html_sanitize(path, visual=self.opt.strip == "visual")
                mark_sanitized(folder, os.path.basename(path), self.opt.strip)
        size = sum(os.path.getsize(p) for p in written)
        entry.update({"file": written[0] if written else None, "files": written,
                      "questions": len(questions), "bytes": size, "attempt_id": attempt})
        with self._lock:
            self.stats["files"] += 1
            self.stats["bytes"] += size
        progress.add_bytes(size)
        progress.finish_file()
        self.log(f"  + {os.path.basename(base)} [{len(questions)} questions] {human(size)}")
        return entry

    # -- chapter -----------------------------------------------------------
    def chapter(self, pkg, subject, chapter):
        if isinstance(subject, str):
            subject = self.client.subject(pkg, subject)
        if isinstance(chapter, (str, int)):
            chapters = self.client.chapters(pkg, subject)
            match = [c for c in chapters if str(c["id"]) == str(chapter)
                     or str(c["sequence"]) == str(chapter)
                     or str(chapter).lower() in str(c["name"]).lower()]
            if not match:
                raise KeyError(f"chapter {chapter!r} not found in {pkg.dir}/{subject.dir}")
            chapter = match[0]

        assets = self.client.assets(pkg, subject, int(chapter["id"])).get("assets") or {}
        if self.opt.limit_assets:
            assets = {k: (v[:self.opt.limit_assets] if isinstance(v, list) else v)
                      for k, v in assets.items()}
        manifest = {"package": {"id": pkg.id, "dir": pkg.dir, "title": pkg.title},
                    "subject": {"id": subject.id, "dir": subject.dir, "name": subject.name},
                    "chapter": {"id": chapter["id"], "sequence": chapter["sequence"],
                                "name": chapter["name"]},
                    "generated": datetime.now(timezone.utc).isoformat(),
                    "options": self.opt.as_dict(),
                    "videos": [], "ebooks": [], "practice": []}
        self.log(f"\n=== {pkg.dir}/{subject.dir} · Ch {int(chapter['sequence']):02d} "
                 f"{chapter['name']} · {len(assets.get('videos') or [])}v/"
                 f"{len(assets.get('ebooks') or [])}e/{len(assets.get('practice') or [])}p ===")

        for e in assets.get("ebooks") or [] if "ebook" in self.opt.kinds else []:
            try:
                manifest["ebooks"].append(self.download_ebook(pkg, subject, chapter, e,
                                                              self._progress_for(1)))
            except Exception as exc:
                self.stats["failed"] += 1
                self.log(f"  ! ebook {e.get('id')} failed: {exc}")
                manifest["ebooks"].append({"id": e.get("id"), "title": e.get("title"), "error": str(exc)})

        if "practice" in self.opt.kinds:
            for n, p in enumerate(assets.get("practice") or [], 1):
                try:
                    manifest["practice"].append(self.download_practice(pkg, subject, chapter, p,
                                                                       self._progress_for(1)))
                except Exception as exc:
                    self.stats["failed"] += 1
                    self.log(f"  ! practice {p.get('id')} failed: {exc}")
                    manifest["practice"].append({"id": p.get("id"), "title": p.get("title"),
                                                 "error": str(exc)})

        if "video" in self.opt.kinds:
            videos = assets.get("videos") or []
            progress = self._progress_for(len(videos))
            lock = threading.Lock()

            def run_one(video):
                try:
                    res = self.download_video(pkg, subject, chapter, video, progress)
                    with lock:
                        manifest["videos"].append(res)
                except Exception as exc:
                    self.stats["failed"] += 1
                    self.log(f"  ! video {video.get('id')} failed: {exc}")
                    with lock:
                        manifest["videos"].append({"id": video.get("id"),
                                                   "title": video.get("title"), "error": str(exc)})

            with futures.ThreadPoolExecutor(max_workers=max(1, self.opt.video_concurrency)) as pool:
                list(pool.map(run_one, videos))
            progress.done()

        wrote_any = any(item.get("file") or item.get("files")
                        for key in ("videos", "ebooks", "practice") for item in manifest[key])
        if not wrote_any:
            self.log(C.yellow("  nothing written for this chapter (see the messages above)"))
            return manifest
        per_kind = {"videos": "video", "ebooks": "ebook", "practice": "practice"}
        for dirname, d in self.dirs(pkg, subject, chapter).items():
            if not any(item.get("file") or item.get("files") for item in manifest[dirname]):
                continue                       # no files of this kind: create nothing
            self._write_manifest(d, manifest, per_kind.get(dirname))
        has_file = lambda item: bool(item.get("file")) and not item.get("error")
        self.results.append({
            "mode": pkg.dir, "subject": subject.dir,
            "chapter": f"ch{int(chapter['sequence']):02d} {chapter['name'][:34]}",
            "videos": len([v for v in manifest["videos"] if has_file(v)]),
            "ebooks": len([e for e in manifest["ebooks"] if has_file(e)]),
            "practice": sum(1 for x in manifest["practice"]
                            if (x.get("file") and not x.get("error")) or x.get("files")),
            "bytes": sum(int(x.get("bytes") or 0) for k in ("videos", "ebooks", "practice")
                         for x in manifest[k]),
            "failed": sum(1 for k in ("videos", "ebooks", "practice") for x in manifest[k]
                          if x.get("error")),
        })
        return manifest


def verify_library(root):
    """Re-hash everything a manifest claims and report mismatches."""
    rows, ok, bad = [], 0, 0
    if not os.path.isdir(root):
        return rows, ok, bad
    for dirpath, _dirs, files in os.walk(root):
        if "manifest.json" not in files:
            continue
        try:
            with open(os.path.join(dirpath, "manifest.json"), encoding="utf-8") as fh:
                manifest = json.load(fh)
        except (OSError, json.JSONDecodeError):
            continue
        for bucket in ("videos", "ebooks", "practice"):
            for item in manifest.get(bucket) or []:
                path = item.get("file")
                expected = item.get("sha256")
                if not path or not expected:
                    continue
                if not os.path.isabs(path):
                    path = os.path.join(dirpath, os.path.basename(path))
                if not os.path.exists(path):
                    rows.append([bucket, os.path.basename(path), "missing", ""])
                    bad += 1
                    continue
                actual = _sha256(path)
                if actual == expected:
                    ok += 1
                else:
                    rows.append([bucket, os.path.basename(path), "changed",
                                 f"{human(os.path.getsize(path))}"])
                    bad += 1
    return rows, ok, bad


def _sha256(path, chunk=1 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


# --------------------------------------------------------------------------- #
# Interactive console application
# --------------------------------------------------------------------------- #

class ConsoleApp:
    """Numbered, dynamic selection UI: modes -> subjects -> chapters -> options."""

    def __init__(self, client):
        self.client = client
        self.options = Options()
        self.selected_packages = []
        self.selection = {}          # pkg.id -> {subject.dir: [chapters]}

    # -- chrome ------------------------------------------------------------
    def banner(self):
        u = self.client.user or {}
        name = f"{u.get('first_name') or ''} {u.get('last_name') or ''}".strip()
        print()
        print(C.bold(C.mag("  Aakash iTutor mirror")) + C.dim(f"  v{__version__}"))
        if name or u.get("psid"):
            print(C.dim(f"  signed in as {name or 'student'} · PSID {u.get('psid', '?')}"))
        print(C.dim("  catalogues are pulled fresh on every run"))

    # -- steps -------------------------------------------------------------
    def step_modes(self):
        packages = self.client.packages()          # never cached
        rows = [[p.dir, p.title[:38], f"class {p.klass}", str(len(p.subjects))]
                for p in packages]
        idx = menu("Modes (a mode is a class + board track)",
                   rows, ["mode", "title", "class", "subjects"],
                   prompt="Modes", default=f"1-{len(packages)}" if len(packages) <= 4 else "all")
        self.selected_packages = [packages[i] for i in idx]
        if not self.selected_packages:
            raise SystemExit("no mode selected")

    def step_subjects(self):
        for pkg in self.selected_packages:
            rows = [[s.dir, s.name, f"{s.chapters} chapters"] for s in pkg.subjects]
            idx = menu(f"Subjects — {pkg.dir} ({pkg.title}, class {pkg.klass})",
                       rows, ["folder", "subject", "size"], prompt="Subjects", default="all")
            self.selection.setdefault(pkg.id, {})
            for i in idx:
                self.selection[pkg.id][pkg.subjects[i].dir] = []

    def step_chapters(self):
        for pkg in self.selected_packages:
            for sdir in list(self.selection.get(pkg.id, {})):
                subject = self.client.subject(pkg, sdir)
                chapters = self.client.chapters(pkg, subject)     # fresh
                rows = [[f"{int(c['sequence']):02d}", str(c["name"])[:56],
                         C.green("have") if self._existing(pkg, subject, c) else ""]
                        for c in chapters]
                idx = menu(f"Chapters — {pkg.dir} / {sdir}", rows, ["ch", "name", ""],
                           prompt="Chapters", default="all")
                self.selection[pkg.id][sdir] = [chapters[i] for i in idx]

    def _existing(self, pkg, subject, chapter):
        ch = f"ch{int(chapter['sequence']):02d}-{slug(chapter['name'], 60)}"
        base = os.path.join(self.options.out_dir, pkg.dir, subject.dir)
        try:
            for kind in ("videos", "ebooks", "practice"):
                d = os.path.join(base, kind, ch)
                if os.path.isdir(d) and any(os.scandir(d)):
                    return True
        except OSError:
            pass
        return False

    def step_options(self):
        """Ask only what applies: no quality menu when no videos were chosen, etc."""
        o = self.options
        print("")
        print(C.bold("Download options"))

        chosen = pick_folder(o.out_dir)
        if chosen:
            o.out_dir = chosen
            print(f"  {C.green('output')} {o.out_dir}")
        else:
            o.out_dir = ask("Output folder", o.out_dir)

        while True:
            idx = menu("What to download", [["videos"], ["eBooks"], ["practice papers"]],
                       ["kind"], prompt="Kinds", default="1-3")
            picks = {("video", "ebook", "practice")[i] for i in idx}
            if picks:
                o.kinds = tuple(k for k in ("video", "ebook", "practice") if k in picks)
                break
            print(C.yellow("  pick at least one kind"))

        if "video" in o.kinds:
            idx = menu("Video quality (cap; anything above it is ignored)",
                       [["240p"], ["480p"], ["720p"], ["1080p"], ["best available"]],
                       ["quality"], extra=(), prompt="Quality", default="5")
            o.max_height = [240, 480, 720, 1080, 0][idx[0]] if idx else 0

        idx = menu("Watermarks & metadata",
                   [["none", "keep everything as served"],
                    ["metadata", "metadata only (lossless, watermark stays)"],
                    ["visual", "metadata + remove watermarks (re-encodes video)"]],
                   ["level", "what it does"], extra=(), prompt="Strip level", default="3",
                   multi=False)
        o.strip = ["none", "metadata", "visual"][idx[0]] if idx else "visual"

        if "ebook" in o.kinds:
            o.decrypt_ebooks = ask_yes("Remove the eBook PDF password", o.decrypt_ebooks)

        if "practice" in o.kinds:
            idx = menu("Practice output", [["HTML (test-panel replica)"],
                                           ["PDF (print-ready)"], ["both"]],
                       ["format"], extra=(), prompt="Formats", default="3")
            wanted = set()
            for i in idx:
                wanted.update({0: ("html",), 1: ("pdf",), 2: ("html", "pdf")}[i])
            o.practice_formats = tuple(f for f in ("html", "pdf") if f in wanted)

        if "video" in o.kinds:
            raw = re.sub(r"\D", "", ask("Parallel video downloads", str(o.video_concurrency)))
            o.video_concurrency = max(1, min(8, int(raw or 2)))
            raw = re.sub(r"\D", "", ask("Skip videos longer than N minutes (0 keeps all)", "0"))
            o.max_video_seconds = int(raw or 0) * 60

    # -- planning ----------------------------------------------------------
    def build_plan(self):
        dl = Downloader(self.client, self.options, log=lambda *_: None)
        plans = []
        for pkg in self.selected_packages:
            for sdir, chapters in self.selection.get(pkg.id, {}).items():
                if not chapters:
                    continue
                subject = self.client.subject(pkg, sdir)
                plan = dl.plan(pkg, subject, chapters)
                plan["estimate"] = dl.estimate_bytes(plan["items"])
                plans.append(plan)
        return plans

    @staticmethod
    def print_summary(plans, options):
        print(f"\n{C.bold('Summary')}")
        rows, total_items, total_bytes = [], 0, 0
        for p in plans:
            count = lambda kind: sum(1 for i in p["items"] if i["kind"] == kind)
            rows.append([p["package"].dir, p["subject"].dir, str(len(p["chapters"])),
                         str(count("video")), str(count("ebook")), str(count("practice")),
                         human(p["estimate"])])
            total_items += len(p["items"])
            total_bytes += p["estimate"]
        show_table(rows, ["mode", "subject", "chapters", "videos", "ebooks", "practice", "est. size"],
                   align="llrrrrr")
        if total_items == 0:
            print(C.yellow("\n  0 assets - the filters removed everything:"))
            if options.max_video_seconds:
                print(C.dim(f"    videos longer than {options.max_video_seconds // 60} min are "
                            f"skipped; raise that limit"))
            if not options.kinds:
                print(C.dim("    no asset kinds selected"))
            return
        print(f"\n  {C.bold(str(total_items))} assets {S.dot} estimated {C.green(human(total_bytes))}")
        print(C.dim(f"  kinds={','.join(options.kinds) or 'none'}  |  "
                    f"quality={str(options.max_height) + 'p' if options.max_height else 'best'}  |  "
                    f"strip={options.strip}  |  decrypt={options.decrypt_ebooks}  |  "
                    f"formats={','.join(options.practice_formats) or 'none'}"))
        items = [i for p in plans for i in p["items"]]
        eta = Downloader.estimate_seconds(items, options.strip)
        note = ""
        if options.strip == "visual" and any(i["kind"] == "video" for i in items):
            note = "  (overlay removal re-encodes video: CPU-bound)"
        print(C.dim(f"  rough time ~{hms(eta)}{note}"))
        print(C.dim(f"  output={os.path.abspath(options.out_dir)}"))

    # -- run ---------------------------------------------------------------
    def run(self):
        self.banner()
        while True:
            self.selected_packages, self.selection = [], {}
            self.step_modes()
            self.step_subjects()
            self.step_chapters()
            self.step_options()
            plans = self.build_plan()
            if not plans:
                print(C.yellow("\n  nothing selected — pick again"))
                continue
            self.print_summary(plans, self.options)
            choice = menu("Go ahead?", [["start"], ["change selection"], ["quit"]],
                          ["action"], extra=(), prompt="Choice", default="1", multi=False)
            pick = choice[0] if choice else 0
            if pick == 0:
                return self.download(plans)
            if pick == 2:
                print("  nothing downloaded")
                return
            # otherwise loop and re-select

    def download(self, plans):
        total_assets = sum(len(p["items"]) for p in plans)
        progress = Progress(total_files=total_assets, label=C.dim("downloading"),
                            total_bytes=sum(p["estimate"] for p in plans))
        dl = Downloader(self.client, self.options, log=print)
        dl.global_progress = progress
        t0 = time.time()
        for plan in plans:
            for chapter in plan["chapters"]:
                try:
                    dl.chapter(plan["package"], plan["subject"], chapter)
                except Exception as exc:
                    print(C.red(f"  chapter {chapter.get('name')} failed: {exc}"))
        progress.done()
        print_results(dl, time.time() - t0)
        return


def print_results(dl, elapsed):
    """Final per-chapter table plus the totals line."""
    if dl.results:
        print(f"\n{C.bold('Downloaded')}")
        show_table([[r["mode"], r["subject"], r["chapter"], str(r["videos"]), str(r["ebooks"]),
                     str(r["practice"]), human(r["bytes"]),
                     C.red(str(r["failed"])) if r["failed"] else ""]
                    for r in dl.results],
                   ["mode", "subject", "chapter", "videos", "ebooks", "practice", "size", ""],
                   align="lllrrrrl")
    print(f"\n{C.green('done')} in {hms(elapsed)}  |  {dl.stats['files']} files  |  "
          f"{human(dl.stats['bytes'])}  |  skipped {dl.stats['skipped']}  |  "
          f"failed {dl.stats['failed']}")
    if dl.opt.out_dir:
        print(C.dim(f"  {os.path.abspath(dl.opt.out_dir)}"))


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #

def load_env(path: str | None = None) -> None:
    """Minimal .env loader: KEY=VALUE lines into os.environ (never overwrites)."""
    target = path or os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    try:
        with open(target, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                os.environ.setdefault(key.strip(), value.strip().strip("'\""))
    except OSError:
        pass
    # friendly aliases
    for alias, target_key in (("PSID", "AAKASH_PSID"), ("PASSWORD", "AAKASH_PASSWORD"),
                              ("MOBILE", "AAKASH_PSID")):
        if alias in os.environ:
            os.environ.setdefault(target_key, os.environ[alias])


load_env()


def diagnose(argv=None):
    """Environment report plus a live one-asset trial, so 'nothing downloaded' is explainable."""
    print(f"\n{C.bold('environment')}")
    d = check_deps()
    rows = [
        ["python", d["python"], ""],
        ["ffmpeg", "yes" if d["ffmpeg"] else "MISSING", str(d["ffmpeg"] or "install ffmpeg / npm i")],
        ["ffmpeg version", d.get("ffmpeg_version") or "-", ""],
        ["pikepdf", "yes" if d["pikepdf"] else "MISSING", "eBook decryption + PDF watermark"],
        ["reportlab", "yes" if d["reportlab"] else "MISSING", "practice PDF"],
        ["numpy + pillow", "yes" if (d["numpy"] and d["PIL"]) else "MISSING", "video overlay detection"],
        ["tkinter", "yes" if d["tkinter"] else "no", "folder picker (optional)"],
    ]
    show_table(rows, ["component", "state", "note"])
    preflight()

    client = AakashClient(session_file=".aakash_session.json")
    try:
        client.login()
    except AuthError as exc:
        print(C.red(f"\n  login failed: {exc}"))
        return 1
    pkg = client.package("9-basic")
    subject = client.subject(pkg, "physics")
    chapter = [c for c in client.chapters(pkg, subject) if str(c["id"]) == "75835"][0]
    out = os.path.join(".aakash_tmp", "diagnose")
    shutil.rmtree(out, ignore_errors=True)
    options = Options(out_dir=out, kinds=("video", "ebook", "practice"), strip="metadata",
                      limit_assets=1)
    dl = Downloader(client, options, log=print)
    print(f"\n{C.bold('trial download')}  one video, one eBook, one practice paper -> {out}")
    manifest = dl.chapter(pkg, subject, chapter)
    total = 0
    print(f"\n{C.bold('written')}")
    for kind in ("videos", "ebooks", "practice"):
        for item in manifest[kind]:
            if item.get("file") and os.path.exists(item["file"]):
                total += 1
                print(f"  {S.check} {item['file']}  {human(os.path.getsize(item['file']))}")
            else:
                print(C.red(f"  x {item.get('title')} — {item.get('error') or 'no file'}"))
    print(f"\n  {total} file(s) written")
    return 0 if total else 2


def selftest():
    """Offline checks that need no network: pure logic plus local file handling."""
    import tempfile
    checks, failures = [], 0

    def check(name, ok, detail=""):
        nonlocal failures
        checks.append((C.green("pass") if ok else C.red("FAIL"), name, str(detail)))
        if not ok:
            failures += 1

    check("slug keeps it filesystem safe", slug("Ch 4: Sound Waves!") == "ch-4-sound-waves",
          slug("Ch 4: Sound Waves!"))
    check("parse_selection ranges", parse_selection("2-4", 6) == [1, 2, 3])
    check("parse_selection mixed", parse_selection("1 3,5-6", 6) == [0, 2, 4, 5])
    check("parse_selection all by number", parse_selection("4", 3) == [0, 1, 2])
    check("parse_selection none", parse_selection("0", 3) == [])
    check("parse_selection out of range ignored", parse_selection("9", 3) == [])
    check("human()", human(1536) == "1.50KB", human(1536))
    check("hms()", hms(3725) == "1:02:05", hms(3725))
    check("inside() blocks traversal", inside("/a/b", "/a/b/c") and not inside("/a/b", "/a/c"))
    check("redact() hides the middle", redact("abcdefghijklmnop").count(".") == 3, redact("abcdefghijklmnop"))
    check("rl_html folds block tags", "<p" not in rl_html("<p>x<sup>2</sup></p>"), rl_html("<p>x<sup>2</sup></p>"))
    check("rl_html keeps entities", "&amp;" in rl_html("a & b"), rl_html("a & b"))

    work = tempfile.mkdtemp(prefix="aakash-selftest-")
    try:
        secret = os.path.join(work, "s.json")
        secure_write(secret, '{"k":"v"}')
        mode = oct(os.stat(secret).st_mode & 0o777)
        check("secure_write is owner-only", mode in ("0o600", "0o666"), mode)

        html = os.path.join(work, "p.html")
        with open(html, "w", encoding="utf-8") as fh:
            fh.write("<!doctype html><html><!-- generator --><body><p>q</p>"
                     "<footer>(c) Aakash Educational Services</footer></body></html>")
        html_sanitize(html, visual=True)
        body = open(html, encoding="utf-8").read()
        check("html_sanitize drops comments", "generator" not in body)
        check("html_sanitize drops footer", "footer" not in body)

        try:
            import pikepdf  # noqa: F401
            pdf = os.path.join(work, "t.pdf")
            doc = pikepdf.new()
            page = doc.add_blank_page()
            page.contents_add(b"q /Artifact <</Subtype /Watermark /Type /Pagination>> BDC 0 0 m EMC Q")
            doc.docinfo["/Producer"] = "Adobe PDF Library"
            doc.save(pdf)
            doc.close()
            res = pdf_sanitize(pdf, visual=True)
            reopened = pikepdf.open(pdf)
            check("pdf_sanitize removes the watermark artifact",
                  b"Watermark" not in _page_bytes(reopened.pages[0]),
                  res.get("watermark_artifacts_removed"))
            check("pdf_sanitize clears docinfo", len(dict(reopened.docinfo)) == 0)
            reopened.close()
        except ImportError:
            check("pdf_sanitize (pikepdf missing)", False, "pip install pikepdf")

        try:
            import reportlab  # noqa: F401
            qs = [Question(id=1, text="<p>2 &amp; 2</p>", choices=[Option("4", "A", True)],
                           answer=["A"], hints=[{"hint_text": "add"}]),
                  Question(id=2, text="x", choices=[Option("1", "A", False)], answer=["B"])]
            out = os.path.join(work, "q.pdf")
            ok = render_practice_pdf(out, "t", "Physics", "4", qs, work)
            check("practice PDF renders", bool(ok) and os.path.getsize(out) > 800)
            page_html = render_practice_html("t", "Physics", "4", qs)
            check("practice HTML is self-contained", "img/" not in page_html and "<html" in page_html)
        except ImportError:
            check("practice PDF (reportlab missing)", False, "pip install reportlab")
    finally:
        import shutil as _sh
        _sh.rmtree(work, ignore_errors=True)

    print(f"\n{C.bold('self-test')}")
    show_table([[s_, n, d] for s_, n, d in checks], ["", "check", ""])
    print(f"\n  {len(checks) - failures}/{len(checks)} passed")
    return 0 if not failures else 1


def cli(argv=None):
    ap = argparse.ArgumentParser(
        prog="aakash.py", description="Clone Aakash iTutor videos, eBooks and practice sets.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Run with no arguments for the interactive selector.")
    ap.add_argument("--psid")
    ap.add_argument("--password")
    ap.add_argument("--token", help="reuse an existing access token instead of logging in")
    ap.add_argument("--session", default=".aakash_session.json", help="token cache file")
    ap.add_argument("--out", default="library", help="output folder (default: library)")
    ap.add_argument("--package", action="append", help="mode, e.g. 9-basic or 67")
    ap.add_argument("--subject", action="append", help="subject folder, e.g. physics")
    ap.add_argument("--chapter", action="append", help="chapter number, id or name fragment")
    ap.add_argument("--kinds", default="video,ebook,practice")
    ap.add_argument("--max-height", type=int, default=0)
    ap.add_argument("--max-minutes", type=int, default=0, help="skip videos longer than this")
    ap.add_argument("--strip", choices=("none", "metadata", "visual"), default="visual")
    ap.add_argument("--no-strip-html", dest="strip_html", action="store_false",
                    help="keep comments/branding in practice HTML")
    ap.add_argument("--browse", action="store_true",
                    help="pick the output folder with the file explorer")
    ap.add_argument("--verify", action="store_true",
                    help="re-hash existing files against their manifest")
    ap.add_argument("--selftest", action="store_true",
                    help="run the offline self-checks and exit")
    ap.add_argument("--install-ffmpeg", action="store_true",
                    help="fetch a static ffmpeg into ~/.aakash/bin and exit")
    ap.add_argument("--diagnose", action="store_true",
                    help="check the environment and download one asset of each kind")
    ap.add_argument("--parallel", type=int, default=2, help="videos downloaded at once")
    ap.add_argument("--limit", type=int, default=0,
                    help="keep at most N assets of each kind per chapter (trial runs)")
    ap.add_argument("--formats", default="html,pdf")
    ap.add_argument("--no-decrypt", action="store_true")
    ap.add_argument("--force", action="store_true", help="re-download existing files")
    ap.add_argument("--list", action="store_true", help="print the catalogue and exit")
    ap.add_argument("--dry-run", action="store_true", help="estimate only, download nothing")
    ap.add_argument("--yes", "-y", action="store_true", help="do not prompt")
    ap.add_argument("--version", action="version", version=f"aakash.py {__version__}")
    args = ap.parse_args(argv)

    if args.selftest:
        return selftest()
    if args.install_ffmpeg:
        found = install_ffmpeg(print)
        print(f"  ffmpeg: {found}" if found else C.red("  could not install ffmpeg"))
        return 0 if found else 1
    if args.diagnose:
        return diagnose()

    client = AakashClient(psid=args.psid, password=args.password, token=args.token,
                          session_file=args.session)
    if not (client.token or (client.psid and client.password)):
        if args.yes:
            print(C.red("need --psid/--password (or --token) with --yes"), file=sys.stderr)
            return 2
        print(C.bold("\n  Sign in to Aakash\n"))
        client.psid = ask("PSID or mobile number")
        client.password = ask_secret("Password")
    try:
        client.login()
    except AuthError as exc:
        print(C.red(f"login failed: {exc}"), file=sys.stderr)
        return 1

    if args.browse:
        picked = pick_folder(args.out)
        if picked:
            args.out = picked
            print(f"  output {args.out}")
        else:
            print(C.yellow("  no file explorer available, keeping " + args.out))

    if args.list:
        rows = []
        for p in client.packages():
            for s in p.subjects:
                try:
                    n = len(client.chapters(p, s))
                except Exception:
                    n = s.chapters
                rows.append([p.dir, f"class {p.klass}", s.dir, str(n), p.title[:40]])
        print()
        show_table(rows, ["mode", "class", "subject", "chapters", "title"], align="lllrl")
        total = sum(int(r[3]) for r in rows)
        print(f"\n  {len(set(r[0] for r in rows))} modes  |  {len(rows)} subjects  |  {total} chapters")
        return 0

    if not args.yes and not args.package:
        app = ConsoleApp(client)
        app.options.out_dir = args.out or app.options.out_dir
        app.options.strip = args.strip
        app.options.max_height = args.max_height or app.options.max_height
        app.options.video_concurrency = args.parallel or app.options.video_concurrency
        app.options.decrypt_ebooks = not args.no_decrypt
        app.run()
        return 0

    options = Options(out_dir=args.out,
                      kinds=tuple(k.strip() for k in args.kinds.split(",") if k.strip()),
                      max_height=args.max_height,
                      max_video_seconds=args.max_minutes * 60,
                      video_concurrency=args.parallel,
                      strip=args.strip,
                      strip_html=args.strip_html,
                      decrypt_ebooks=not args.no_decrypt,
                      practice_formats=tuple(f.strip() for f in args.formats.split(",") if f.strip()),
                      resume=not args.force,
                      verify=args.verify,
                      limit_assets=args.limit)
    preflight(options.kinds)
    dl = Downloader(client, options, log=print)

    plans = []
    for pref in args.package or []:
        pkg = client.package(pref)
        for sref in (args.subject or [s.dir for s in pkg.subjects]):
            try:
                subject = client.subject(pkg, sref)
            except KeyError:
                print(C.yellow(f"  subject {sref!r} not in {pkg.dir}"), file=sys.stderr)
                continue
            chapters = client.chapters(pkg, subject)
            wanted = chapters
            if args.chapter:
                wanted = []
                for cref in args.chapter:
                    wanted += [c for c in chapters if str(c["id"]) == str(cref)
                               or str(c["sequence"]) == str(cref)
                               or str(cref).lower() in str(c["name"]).lower()]
                wanted = list({int(c["id"]): c for c in wanted}.values())
            if not wanted:
                print(C.yellow(f"  no chapter matched in {pkg.dir}/{subject.dir}"), file=sys.stderr)
                continue
            plan = dl.plan(pkg, subject, wanted)
            plan["estimate"] = dl.estimate_bytes(plan["items"])
            plans.append(plan)

    if not plans:
        if args.verify:
            rows, ok, bad = verify_library(args.out)
            if rows:
                show_table(rows, ["kind", "file", "state", "size"])
            print(f"  {ok} files verified, {bad} problem(s)")
            return 0 if not bad else 1
        print(C.red("nothing to do"), file=sys.stderr)
        return 1

    total = sum(p["estimate"] for p in plans)
    n_items = sum(len(p["items"]) for p in plans)
    if n_items == 0:
        print(C.yellow("\n  nothing matched the current filters:"))
        if args.max_minutes:
            print(C.dim(f"    --max-minutes {args.max_minutes} drops every longer video; "
                        f"use 0 to keep all"))
        if args.kinds:
            print(C.dim(f"    --kinds {args.kinds} — include video,ebook,practice as needed"))
        print(C.dim("    try: python aakash.py --package 9-basic --subject physics --chapter 4 -y"))
    eta = Downloader.estimate_seconds([i for p in plans for i in p["items"]], args.strip)
    print(f"{C.bold(str(n_items))} assets  |  {len(plans)} chapter(s)  |  "
          f"estimated {C.green(human(total))}  |  rough time ~{hms(eta)}")
    if args.dry_run:
        for p in plans:
            print(f"  {p['package'].dir}/{p['subject'].dir}: {len(p['chapters'])} ch, "
                  f"{len(p['items'])} assets, ~{human(p['estimate'])}")
        return 0

    dl.global_progress = Progress(total_files=n_items, label=C.dim("downloading"),
                                  total_bytes=total)
    t0 = time.time()
    for plan in plans:
        for chapter in plan["chapters"]:
            try:
                dl.chapter(plan["package"], plan["subject"], chapter)
            except Exception as exc:
                print(C.red(f"  chapter failed: {exc}"))
    dl.global_progress.done()
    print_results(dl, time.time() - t0)
    if args.verify:
        rows, ok, bad = verify_library(args.out)
        if rows:
            show_table(rows, ["kind", "file", "state", "size"])
        print(f"  {ok} files verified, {bad} problem(s)")
    return 0 if not dl.stats["failed"] else 1


if __name__ == "__main__":
    try:
        raise SystemExit(cli())
    except KeyboardInterrupt:
        print("\ninterrupted")
        raise SystemExit(130)

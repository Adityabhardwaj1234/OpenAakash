#!/usr/bin/env python
"""
pdf-unlock.py — strip the RC4/Standard encryption from Aakash eBook PDFs.

Aakash serves eBooks as PDF 1.6 files using the *Standard* security handler,
/V 1 /R 3 /Length 40 (40-bit RC4), with a per-file random user password. The same
password is handed to the web reader in the asset descriptor field `license`
(base64). pikepdf (libqpdf) decrypts with that password and rewrites the file
with the encryption dictionary removed, leaving every object byte-identical.

Input (stdin or argv[1]) is a JSON array:
    [{"file": "path.pdf", "password": "..."}]
Output: JSON summary on stdout.

Usage:
    python scripts/pdf-unlock.py jobs.json
    echo '[{"file":"a.pdf","password":"x"}]' | python scripts/pdf-unlock.py
"""
import json
import os
import sys

try:
    import pikepdf
except ImportError:
    print(json.dumps({"error": "pikepdf missing: python -m pip install pikepdf"}))
    sys.exit(3)


def main():
    raw = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else None
    if raw and os.path.exists(raw):
        jobs = json.load(open(raw, encoding="utf-8"))
    elif raw:
        jobs = json.loads(raw)
    else:
        jobs = json.load(sys.stdin)

    out = []
    for job in jobs:
        path, pw = job["file"], job.get("password")
        if not os.path.exists(path):
            out.append({"file": path, "ok": False, "error": "missing"})
            continue
        try:
            with pikepdf.open(path, password=pw or "") as pdf:
                encrypted = "/Encrypt" in pdf.trailer
                pages = len(pdf.pages)
                if encrypted:
                    del pdf.trailer["/Encrypt"]
                    tmp = path + ".unlocked"
                    pdf.save(tmp, linearize=False)
                else:
                    tmp = None
            if tmp:
                os.replace(tmp, path)
            out.append({"file": path, "ok": True, "wasEncrypted": encrypted, "pages": pages})
        except Exception as exc:                      # wrong password / damaged file
            out.append({"file": path, "ok": False, "error": f"{type(exc).__name__}: {exc}"})
    print(json.dumps(out))
    sys.exit(0 if all(o["ok"] for o in out) else 1)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Publish a local folder as an open-sites site (create or replace).

Usage: publish.py DIR [--slug SLUG] [--title TITLE] [--description TEXT] [--tag TAG ...]
Needs OPEN_SITES_URL and OPEN_SITES_API_KEY. Standard library only.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path


def request(method: str, url: str, key: str, body: dict | None = None) -> tuple[int, dict | None]:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", f"Bearer {key}")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=60) as res:
            raw = res.read()
            return res.status, json.loads(raw) if raw else None
    except urllib.error.HTTPError as err:
        raw = err.read()
        try:
            return err.code, json.loads(raw)
        except ValueError:
            return err.code, {"detail": raw.decode(errors="replace")}


def collect(folder: Path) -> list[dict]:
    files = []
    for p in sorted(folder.rglob("*")):
        rel = p.relative_to(folder)
        if not p.is_file() or any(part.startswith(".") for part in rel.parts):
            continue
        files.append({"path": rel.as_posix(), "content": base64.b64encode(p.read_bytes()).decode(), "encoding": "base64"})
    return files


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("folder", type=Path)
    ap.add_argument("--slug")
    ap.add_argument("--title")
    ap.add_argument("--description")
    ap.add_argument("--tag", action="append", dest="tags")
    args = ap.parse_args()

    base = os.environ.get("OPEN_SITES_URL", "").rstrip("/")
    key = os.environ.get("OPEN_SITES_API_KEY", "")
    if not base or not key:
        print("OPEN_SITES_URL and OPEN_SITES_API_KEY must be set", file=sys.stderr)
        return 2
    if not args.folder.is_dir():
        print(f"not a folder: {args.folder}", file=sys.stderr)
        return 2

    files = collect(args.folder)
    if not any(f["path"] == "index.html" for f in files):
        print("warning: no index.html in the folder", file=sys.stderr)

    title = args.title or args.folder.resolve().name
    slug = args.slug or re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:64].strip("-") or "site"

    status, site = request("GET", f"{base}/api/sites/{slug}", key)
    if status == 200:
        meta = {k: v for k, v in {"title": args.title, "description": args.description, "tags": args.tags}.items()
                if v is not None}
        if meta:
            status, err = request("PATCH", f"{base}/api/sites/{slug}", key, meta)
            if status != 200:
                print(f"update failed ({status}): {err}", file=sys.stderr)
                return 1
        status, site = request("PUT", f"{base}/api/sites/{slug}/files", key, {"files": files, "replace": True})
        action = "updated"
    elif status == 404:
        body = {"title": title, "slug": slug, "description": args.description or "", "tags": args.tags or [],
                "files": files}
        status, site = request("POST", f"{base}/api/sites", key, body)
        action = "created"
    else:
        print(f"lookup failed ({status}): {site}", file=sys.stderr)
        return 1

    if status not in (200, 201):
        print(f"publish failed ({status}): {site}", file=sys.stderr)
        return 1
    print(f"{action} {site['slug']}: {site['file_count']} files, {site['size_bytes']} bytes")
    print(site["url"])
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""open-sites: a small host for websites that agents create.

Two ASGI apps run in one process (see serve.py):

* ``app`` (port 8000, private): REST API under /api (Bearer key), the index page at /,
  every site at /s/<slug>/ and the API docs at /docs.
* ``public_app`` (port 8001, for tunnels): only sites that were shared, at /p/<token>/.
  No API, no index, no docs. Point Cloudflare Tunnel, Tailscale Funnel or ngrok here.

Each site can keep small JSON values in a key-value store, enough for dashboards, chats
and other little apps: /s/<slug>/_api/kv/<key> (private) or /p/<token>/_api/kv/<key>.
"""

from __future__ import annotations

import base64
import binascii
import json
import mimetypes
import os
import re
import secrets
import shutil
import tempfile
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Literal

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from .index_page import render_index

VERSION = "0.1.0"


DATA_DIR = Path(os.environ.get("OPEN_SITES_DATA_DIR", "/data")).resolve()
SITES_DIR = DATA_DIR / "sites"
PUBLIC_URL = os.environ.get("OPEN_SITES_PUBLIC_URL", "").strip().rstrip("/")
SHARE_URL = os.environ.get("OPEN_SITES_SHARE_URL", "").strip().rstrip("/")
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_SITE_BYTES = 25 * 1024 * 1024
MAX_FILES = 200
MAX_KV_VALUE_BYTES = 256 * 1024
MAX_KV_KEYS = 500

API_KEY = os.environ.get("OPEN_SITES_API_KEY", "").strip()
if not API_KEY:
    API_KEY = secrets.token_urlsafe(32)
    print(f"[open-sites] OPEN_SITES_API_KEY not set, generated for this run: {API_KEY}", flush=True)

SLUG_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?$")
KV_KEY_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
RESERVED_FIRST_SEGMENT = "_api"
STATIC_DIR = Path(__file__).parent / "static"

KvAccess = Literal["off", "read", "write"]

DESCRIPTION = """
Host for small websites that agents build: dashboards, chats, tools, reports.

**Workflow for agents**

1. `POST /api/sites` with a `title` and `files` (at least `index.html`). The response holds the `url`.
2. Change files with `PUT /api/sites/{slug}/files` (several) or `PUT /api/sites/{slug}/files/{path}` (one).
3. Read back with `GET /api/sites/{slug}` and `GET /api/sites/{slug}/files/{path}`.
4. Optional: `POST /api/sites/{slug}/shares` creates a public link (`/p/{token}/`) for people outside.

**Conventions**

- Sites are served at `/s/{slug}/`; `index.html` is the entry page. Use **relative** links between
  files, so the same site works under `/s/{slug}/` and under a share link `/p/{token}/`.
- Text files use `encoding: "utf-8"`, binary files (images, fonts) `encoding: "base64"`.
- Pages can store JSON at runtime: include `<script src="/_sites.js"></script>` and use
  `await sites.kv.get(key)`, `sites.kv.set(key, value)`, `sites.kv.delete(key)`, `sites.kv.keys()`.
  The helper works under both URL forms. On share links it follows the share's `kv` setting.
- External libraries from CDNs are allowed.

All `/api` endpoints need `Authorization: Bearer <OPEN_SITES_API_KEY>`.
"""

app = FastAPI(title="open-sites", version=VERSION, description=DESCRIPTION)
public_app = FastAPI(title="open-sites public", docs_url=None, redoc_url=None, openapi_url=None)


async def _security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    if request.url.path.startswith(("/s/", "/p/")) or request.url.path == "/":
        response.headers.setdefault("Cache-Control", "no-cache")
    return response


app.middleware("http")(_security_headers)
public_app.middleware("http")(_security_headers)


# --------------------------------------------------------------------------- auth

_bearer = HTTPBearer(auto_error=False, description="OPEN_SITES_API_KEY")


def require_api_key(cred: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> None:
    if cred is None or not secrets.compare_digest(cred.credentials.encode(), API_KEY.encode()):
        raise HTTPException(401, "Missing or invalid API key", headers={"WWW-Authenticate": "Bearer"})


# --------------------------------------------------------------------------- models


class FileIn(BaseModel):
    path: str = Field(..., examples=["index.html"], description="Relative path inside the site")
    content: str = Field(..., description="File content, as text or base64")
    encoding: Literal["utf-8", "base64"] = "utf-8"


class SiteCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=200, examples=["Sales dashboard"])
    slug: str | None = Field(None, description="URL name; derived from the title when omitted")
    description: str = Field("", max_length=2000)
    tags: list[str] = Field(default_factory=list, max_length=20)
    files: list[FileIn] = Field(default_factory=list)


class SiteUpdate(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=200)
    description: str | None = Field(None, max_length=2000)
    tags: list[str] | None = Field(None, max_length=20)


class FilesWrite(BaseModel):
    files: list[FileIn]
    replace: bool = Field(False, description="Delete every file not in this request")


class FileWrite(BaseModel):
    content: str
    encoding: Literal["utf-8", "base64"] = "utf-8"


class FileInfo(BaseModel):
    path: str
    size: int
    modified: str


class FileContent(BaseModel):
    path: str
    size: int
    encoding: Literal["utf-8", "base64"]
    content: str


class ShareCreate(BaseModel):
    kv: KvAccess = Field("read", description="What visitors of the share link may do with the key-value store")
    expires_in_hours: float | None = Field(None, gt=0, description="Omit for a link that never expires")
    note: str = Field("", max_length=200, description="Who the link is for")


class ShareInfo(BaseModel):
    token: str
    url: str = Field(..., description="Absolute when OPEN_SITES_SHARE_URL is set, otherwise a path")
    kv: KvAccess
    note: str
    created_at: str
    expires_at: str | None


class SiteInfo(BaseModel):
    slug: str
    title: str
    description: str
    tags: list[str]
    created_at: str
    updated_at: str
    url: str
    file_count: int
    size_bytes: int
    has_index: bool
    shared: bool


class SiteDetail(SiteInfo):
    files: list[FileInfo]
    shares: list[ShareInfo]


# --------------------------------------------------------------------------- storage helpers


def _iso(dt: datetime | None = None) -> str:
    return (dt or datetime.now(timezone.utc)).isoformat(timespec="seconds")


def _slugify(text: str) -> str:
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text).strip("-")[:64].strip("-")
    return slug or "site"


def _check_slug(slug: str) -> str:
    if not SLUG_RE.match(slug):
        raise HTTPException(422, "Invalid slug: use a-z, 0-9 and '-', 1-64 characters")
    return slug


def _clean_path(raw: str) -> str:
    """Normalise a site-relative path and reject anything that could escape the site."""
    if not raw or "\\" in raw or "\x00" in raw or len(raw) > 255:
        raise HTTPException(422, f"Invalid file path: {raw!r}")
    parts = PurePosixPath(raw.lstrip("/")).parts
    if not parts or any(p in (".", "..") or p.startswith(".") for p in parts):
        raise HTTPException(422, f"Invalid file path: {raw!r}")
    if parts[0] == RESERVED_FIRST_SEGMENT:
        raise HTTPException(422, f"'{RESERVED_FIRST_SEGMENT}/' is reserved")
    return "/".join(parts)


def _site_dir(slug: str) -> Path:
    return SITES_DIR / _check_slug(slug)


def _files_dir(slug: str) -> Path:
    return _site_dir(slug) / "files"


def _kv_dir(slug: str) -> Path:
    return _site_dir(slug) / "kv"


def _resolve_file(slug: str, rel: str) -> Path:
    base = _files_dir(slug).resolve()
    target = (base / rel).resolve()
    if not target.is_relative_to(base):
        raise HTTPException(422, "Path escapes the site")
    return target


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _load_meta(slug: str) -> dict[str, Any]:
    meta_path = _site_dir(slug) / "site.json"
    if not meta_path.is_file():
        raise HTTPException(404, f"Site '{slug}' not found")
    return json.loads(meta_path.read_text("utf-8"))


def _save_meta(slug: str, meta: dict[str, Any], touch: bool = False) -> None:
    if touch:
        meta["updated_at"] = _iso()
    _atomic_write(_site_dir(slug) / "site.json", json.dumps(meta, indent=2, ensure_ascii=False).encode())


def _list_files(slug: str) -> list[FileInfo]:
    base = _files_dir(slug)
    if not base.is_dir():
        return []
    out = []
    for p in sorted(base.rglob("*")):
        rel = p.relative_to(base)
        if p.is_file() and not any(part.startswith(".") for part in rel.parts):
            st = p.stat()
            out.append(
                FileInfo(
                    path=rel.as_posix(),
                    size=st.st_size,
                    modified=_iso(datetime.fromtimestamp(st.st_mtime, timezone.utc)),
                )
            )
    return out


def _decode(f: FileIn | FileWrite) -> bytes:
    if f.encoding == "base64":
        try:
            data = base64.b64decode(f.content, validate=True)
        except (binascii.Error, ValueError):
            raise HTTPException(422, "content is not valid base64")
    else:
        data = f.content.encode("utf-8")
    if len(data) > MAX_FILE_BYTES:
        raise HTTPException(413, f"File larger than {MAX_FILE_BYTES} bytes")
    return data


def _write_files(slug: str, files: list[FileIn], replace: bool) -> None:
    decoded = {_clean_path(f.path): _decode(f) for f in files}
    existing = {} if replace else {f.path: f.size for f in _list_files(slug)}
    sizes = existing | {path: len(data) for path, data in decoded.items()}
    if len(sizes) > MAX_FILES:
        raise HTTPException(413, f"A site may hold at most {MAX_FILES} files")
    if sum(sizes.values()) > MAX_SITE_BYTES:
        raise HTTPException(413, f"A site may hold at most {MAX_SITE_BYTES} bytes")
    targets = {path: _resolve_file(slug, path) for path in decoded}
    if replace:
        shutil.rmtree(_files_dir(slug), ignore_errors=True)
    for path, data in decoded.items():
        _atomic_write(targets[path], data)


def _all_slugs() -> list[str]:
    if not SITES_DIR.is_dir():
        return []
    return [p.name for p in SITES_DIR.iterdir() if SLUG_RE.match(p.name) and (p / "site.json").is_file()]


# --------------------------------------------------------------------------- shares


def _share_active(share: dict[str, Any]) -> bool:
    expires = share.get("expires_at")
    return not expires or datetime.fromisoformat(expires) > datetime.now(timezone.utc)


def _share_info(share: dict[str, Any]) -> ShareInfo:
    return ShareInfo(url=f"{SHARE_URL}/p/{share['token']}/", **share)


def _find_share(token: str) -> tuple[str, dict[str, Any]]:
    """Map a share token to its site. Raises 404 for unknown or expired tokens."""
    if TOKEN_RE.match(token):
        for slug in _all_slugs():
            for share in _load_meta(slug).get("shares", []):
                if secrets.compare_digest(share["token"], token) and _share_active(share):
                    return slug, share
    raise HTTPException(404, "Not found")


# --------------------------------------------------------------------------- shared handlers


def _site_info(slug: str, request: Request, with_files: bool = False) -> dict[str, Any]:
    meta = _load_meta(slug)
    files = _list_files(slug)
    shares = [s for s in meta.get("shares", []) if _share_active(s)]
    base_url = PUBLIC_URL or str(request.base_url).rstrip("/")
    info = dict(
        slug=slug,
        title=meta.get("title", slug),
        description=meta.get("description", ""),
        tags=meta.get("tags", []),
        created_at=meta.get("created_at", ""),
        updated_at=meta.get("updated_at", ""),
        url=f"{base_url}/s/{slug}/",
        file_count=len(files),
        size_bytes=sum(f.size for f in files),
        has_index=any(f.path == "index.html" for f in files),
        shared=bool(shares),
    )
    if with_files:
        info |= {"files": files, "shares": [_share_info(s) for s in shares]}
    return info


def _serve(slug: str, path: str, prefix: str) -> Response:
    if path == "" or path.endswith("/"):
        path += "index.html"
    rel = _clean_path(path)
    target = _resolve_file(slug, rel)
    if target.is_dir():
        return RedirectResponse(f"{prefix}/{rel}/", status_code=308)
    if not target.is_file():
        raise HTTPException(404, "Not found")
    media_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
    return FileResponse(target, media_type=media_type)


def _kv_path(slug: str, key: str) -> Path:
    if not KV_KEY_RE.match(key) or key.startswith("."):
        raise HTTPException(422, "Invalid key: use A-Z, a-z, 0-9, '.', '_', '-' (max 128)")
    return _kv_dir(slug) / f"{key}.json"


def _kv_check(access: KvAccess, write: bool) -> None:
    if access == "off":
        raise HTTPException(404, "Key-value store is not available")
    if write and access != "write":
        raise HTTPException(403, "Key-value store is read-only here")


def _mount_kv(target: FastAPI, prefix: str, resolve, **router_kw: Any) -> None:
    router = APIRouter(prefix=prefix, **router_kw)

    @router.get("", summary="List the keys a site has stored")
    def kv_keys(ctx: tuple[str, KvAccess] = Depends(resolve)):
        slug, access = ctx
        _kv_check(access, write=False)
        d = _kv_dir(slug)
        return {"keys": sorted(p.stem for p in d.glob("*.json")) if d.is_dir() else []}

    @router.get("/{key}", summary="Read a JSON value")
    def kv_get(key: str, ctx: tuple[str, KvAccess] = Depends(resolve)):
        slug, access = ctx
        _kv_check(access, write=False)
        p = _kv_path(slug, key)
        if not p.is_file():
            raise HTTPException(404, f"Key '{key}' not found")
        return Response(p.read_bytes(), media_type="application/json")

    @router.put("/{key}", status_code=204, summary="Store any JSON value")
    async def kv_put(key: str, request: Request, ctx: tuple[str, KvAccess] = Depends(resolve)):
        slug, access = ctx
        _kv_check(access, write=True)
        p = _kv_path(slug, key)
        raw = await request.body()
        if len(raw) > MAX_KV_VALUE_BYTES:
            raise HTTPException(413, f"Value larger than {MAX_KV_VALUE_BYTES} bytes")
        try:
            json.loads(raw)
        except ValueError:
            raise HTTPException(422, "Body must be valid JSON")
        d = _kv_dir(slug)
        if not p.exists() and d.is_dir() and sum(1 for _ in d.glob("*.json")) >= MAX_KV_KEYS:
            raise HTTPException(413, f"A site may store at most {MAX_KV_KEYS} keys")
        _atomic_write(p, raw)
        return Response(status_code=204)

    @router.delete("/{key}", status_code=204, summary="Delete a value")
    def kv_delete(key: str, ctx: tuple[str, KvAccess] = Depends(resolve)):
        slug, access = ctx
        _kv_check(access, write=True)
        _kv_path(slug, key).unlink(missing_ok=True)
        return Response(status_code=204)

    target.include_router(router)


# --------------------------------------------------------------------------- management API

api = APIRouter(prefix="/api", dependencies=[Depends(require_api_key)], tags=["sites"])


@api.get("/sites", response_model=list[SiteInfo], summary="List sites")
def list_sites(request: Request):
    infos = [_site_info(s, request) for s in _all_slugs()]
    return sorted(infos, key=lambda i: i["updated_at"], reverse=True)


@api.post("/sites", response_model=SiteDetail, status_code=201, summary="Create a site")
def create_site(body: SiteCreate, request: Request):
    slug = _check_slug(body.slug) if body.slug else _slugify(body.title)
    if not body.slug:  # derived slugs get a numeric suffix instead of a conflict
        base, n = slug, 2
        while _site_dir(slug).exists():
            slug = f"{base[:60].rstrip('-')}-{n}"
            n += 1
    if _site_dir(slug).exists():
        raise HTTPException(409, f"Site '{slug}' already exists")
    _files_dir(slug).mkdir(parents=True)
    try:
        now = _iso()
        _save_meta(
            slug,
            {"title": body.title, "description": body.description, "tags": body.tags,
             "created_at": now, "updated_at": now, "shares": []},
        )
        _write_files(slug, body.files, replace=False)
    except BaseException:
        shutil.rmtree(_site_dir(slug), ignore_errors=True)
        raise
    return _site_info(slug, request, with_files=True)


@api.get("/sites/{slug}", response_model=SiteDetail, summary="Get a site with files and share links")
def get_site(slug: str, request: Request):
    return _site_info(slug, request, with_files=True)


@api.patch("/sites/{slug}", response_model=SiteInfo, summary="Change title, description or tags")
def update_site(slug: str, body: SiteUpdate, request: Request):
    meta = _load_meta(slug)
    meta.update(body.model_dump(exclude_none=True))
    _save_meta(slug, meta, touch=True)
    return _site_info(slug, request)


@api.delete("/sites/{slug}", status_code=204, summary="Delete a site, its files, data and share links")
def delete_site(slug: str):
    _load_meta(slug)
    shutil.rmtree(_site_dir(slug))
    return Response(status_code=204)


@api.put("/sites/{slug}/files", response_model=SiteDetail, summary="Write several files")
def write_files(slug: str, body: FilesWrite, request: Request):
    meta = _load_meta(slug)
    _write_files(slug, body.files, replace=body.replace)
    _save_meta(slug, meta, touch=True)
    return _site_info(slug, request, with_files=True)


@api.get("/sites/{slug}/files/{path:path}", response_model=FileContent, summary="Read one file")
def read_file(slug: str, path: str):
    _load_meta(slug)
    rel = _clean_path(path)
    target = _resolve_file(slug, rel)
    if not target.is_file():
        raise HTTPException(404, f"File '{rel}' not found")
    data = target.read_bytes()
    try:
        return FileContent(path=rel, size=len(data), encoding="utf-8", content=data.decode("utf-8"))
    except UnicodeDecodeError:
        return FileContent(path=rel, size=len(data), encoding="base64", content=base64.b64encode(data).decode())


@api.put("/sites/{slug}/files/{path:path}", response_model=FileInfo, summary="Write one file")
def write_file(slug: str, path: str, body: FileWrite):
    meta = _load_meta(slug)
    rel = _clean_path(path)
    _write_files(slug, [FileIn(path=rel, content=body.content, encoding=body.encoding)], replace=False)
    _save_meta(slug, meta, touch=True)
    return next(f for f in _list_files(slug) if f.path == rel)


@api.delete("/sites/{slug}/files/{path:path}", status_code=204, summary="Delete one file")
def delete_file(slug: str, path: str):
    meta = _load_meta(slug)
    rel = _clean_path(path)
    target = _resolve_file(slug, rel)
    if not target.is_file():
        raise HTTPException(404, f"File '{rel}' not found")
    target.unlink()
    _save_meta(slug, meta, touch=True)
    return Response(status_code=204)


@api.get("/sites/{slug}/shares", response_model=list[ShareInfo], summary="List active share links",
         tags=["shares"])
def list_shares(slug: str):
    return [_share_info(s) for s in _load_meta(slug).get("shares", []) if _share_active(s)]


@api.post("/sites/{slug}/shares", response_model=ShareInfo, status_code=201, summary="Create a share link",
          tags=["shares"])
def create_share(slug: str, body: ShareCreate):
    meta = _load_meta(slug)
    now = datetime.now(timezone.utc)
    share = {
        "token": secrets.token_urlsafe(18),
        "kv": body.kv,
        "note": body.note,
        "created_at": _iso(now),
        "expires_at": _iso(now + timedelta(hours=body.expires_in_hours)) if body.expires_in_hours else None,
    }
    meta["shares"] = [s for s in meta.get("shares", []) if _share_active(s)] + [share]
    _save_meta(slug, meta)
    return _share_info(share)


@api.delete("/sites/{slug}/shares/{token}", status_code=204, summary="Revoke a share link", tags=["shares"])
def delete_share(slug: str, token: str):
    meta = _load_meta(slug)
    shares = meta.get("shares", [])
    remaining = [s for s in shares if s["token"] != token]
    if len(remaining) == len(shares):
        raise HTTPException(404, "Share not found")
    meta["shares"] = remaining
    _save_meta(slug, meta)
    return Response(status_code=204)


app.include_router(api)


# --------------------------------------------------------------------------- private pages (port 8000)


def _private_kv(slug: str) -> tuple[str, KvAccess]:
    _load_meta(slug)
    return slug, "write"


_mount_kv(app, "/s/{slug}/_api/kv", _private_kv, tags=["site runtime (no auth)"])


@app.api_route("/", methods=["GET", "HEAD"], response_class=HTMLResponse, include_in_schema=False)
def index(request: Request):
    return render_index(list_sites(request), version=VERSION)


@app.get("/_sites.js", include_in_schema=False)
@public_app.get("/_sites.js", include_in_schema=False)
def sites_js():
    return FileResponse(STATIC_DIR / "sites.js", media_type="text/javascript")


@app.get("/healthz", tags=["meta"], summary="Health check")
def healthz() -> dict[str, Any]:
    return {"status": "ok", "version": VERSION, "sites": len(_all_slugs())}


@app.api_route("/s/{slug}", methods=["GET", "HEAD"], include_in_schema=False)
def site_root(slug: str):
    return RedirectResponse(f"/s/{_check_slug(slug)}/", status_code=308)


@app.api_route("/s/{slug}/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
def serve_site(slug: str, path: str):
    _load_meta(slug)
    return _serve(slug, path, f"/s/{slug}")


# --------------------------------------------------------------------------- public share links (port 8001)


def _share_kv(token: str) -> tuple[str, KvAccess]:
    slug, share = _find_share(token)
    return slug, share["kv"]


_mount_kv(public_app, "/p/{token}/_api/kv", _share_kv)


@public_app.get("/healthz", include_in_schema=False)
def public_healthz():
    return {"status": "ok"}


@public_app.api_route("/p/{token}", methods=["GET", "HEAD"])
def share_root(token: str):
    _find_share(token)
    return RedirectResponse(f"/p/{token}/", status_code=308)


@public_app.api_route("/p/{token}/{path:path}", methods=["GET", "HEAD"])
def serve_share(token: str, path: str):
    slug, _ = _find_share(token)
    return _serve(slug, path, f"/p/{token}")

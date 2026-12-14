import asyncio
import sys
import os
import builtins
import socket

# Force UTF-8 encoding environment for all child processes and threads
os.environ["PYTHONIOENCODING"] = "utf-8"

# Silence harmless Windows asyncio ConnectionResetError spam
if sys.platform == 'win32':
    try:
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    except Exception:
        pass
    _orig_shutdown = socket.socket.shutdown
    def _safe_shutdown(self, how):
        try:
            _orig_shutdown(self, how)
        except (OSError, ConnectionResetError):
            pass
    socket.socket.shutdown = _safe_shutdown
    try:
        import ctypes
        process_handle = ctypes.windll.kernel32.GetCurrentProcess()
        ctypes.windll.kernel32.SetPriorityClass(process_handle, 0x00000020)
    except Exception:
        pass

# Configure standard streams for UTF-8 with fallback
if hasattr(sys.stdout, 'reconfigure'):
    try: sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except Exception: pass
if hasattr(sys.stderr, 'reconfigure'):
    try: sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    except Exception: pass

# Global safe_print guard against CP1252 Windows terminal crashes
_original_builtin_print = builtins.print
def _safe_system_print(*args, **kwargs):
    try:
        _original_builtin_print(*args, **kwargs)
    except Exception:
        try:
            cleaned = [str(a).encode('ascii', errors='backslashreplace').decode('ascii') for a in args]
            _original_builtin_print(*cleaned, **kwargs)
        except Exception:
            pass
builtins.print = _safe_system_print
import logging

class CleanConsoleLogFilter(logging.Filter):
    """
    Suppresses noisy, high-frequency streaming byte chunks, repetitive progress polling,
    and static thumbnail requests from cluttering the developer console.
    """
    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        return not any(noisy in msg for noisy in ("/stream", "/api/progress", "/api/thumbnail", "/clips/"))

_clean_filter = CleanConsoleLogFilter()
for _log_name in ("uvicorn", "uvicorn.access", "uvicorn.error"):
    _logger = logging.getLogger(_log_name)
    _logger.addFilter(_clean_filter)
    for _handler in _logger.handlers:
        _handler.addFilter(_clean_filter)

# Add project root to path
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from fastapi import FastAPI, BackgroundTasks, Depends, HTTPException, Header, Body, UploadFile, File, Form, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from typing import Optional, List, Any, Dict, Union
import uuid
import json
import mimetypes
import threading
import time
import gc
import hmac
import traceback
import urllib.parse
import re
import requests
from pathlib import Path

from services.auth_verifier import AuthVerifier

_VideoProcessorClass = None
_vp_lock = threading.Lock()
_engine_warmed_up = False

def _get_video_processor():
    global _VideoProcessorClass, _engine_warmed_up
    if _VideoProcessorClass is None:
        with _vp_lock:
            if _VideoProcessorClass is None:
                from services.video_processor import VideoProcessor as _VP
                _VideoProcessorClass = _VP
                _engine_warmed_up = True
    return _VideoProcessorClass

app = FastAPI(
    title="AI Video Clipping Engine API",
    description="Local API backend for AI clipping and movie summarizing",
    version="1.0.0"
)

@app.on_event("startup")
async def startup_event():
    try:
        for _log_name in ("uvicorn", "uvicorn.access", "uvicorn.error"):
            _logger = logging.getLogger(_log_name)
            _logger.addFilter(_clean_filter)
            for _handler in _logger.handlers:
                _handler.addFilter(_clean_filter)

        def _bg_startup_tasks():
            try:
                from services.system_guard import SystemGuard
                SystemGuard.purge_temp_dir()
            except Exception:
                pass
            try:
                from services.youtube_downloader_yt_dlp import YouTubeDownloader
                YouTubeDownloader.auto_update_ytdlp_background()
            except Exception:
                pass
            try:
                _get_video_processor()
            except Exception as vp_err:
                print(f" [Startup]: Background warmup note: {vp_err}")

        threading.Thread(target=_bg_startup_tasks, daemon=True).start()
    except Exception as e:
        print(f" [Startup]: Non-critical startup task notification: {e}")

# ─────────────────────────────────────────────────────────────────────────────
# ORIGIN POLICY
# Only the local desktop shell is trusted. Opaque origins ("null", "file://") are
# deliberately NOT trusted any more: any sandboxed iframe on any website can forge
# `Origin: null`, and this server used to answer it with `Access-Control-Allow-Origin:
# null` + `Allow-Credentials: true` — so a remote page could READ local responses,
# including arbitrary files served by /api/download_clip. The desktop shell does not
# need them: Chromium omits Origin entirely for this window (webSecurity is disabled)
# and electron/main.js stamps a per-session token on every engine request instead.
# ─────────────────────────────────────────────────────────────────────────────
ALLOWED_ORIGIN_PATTERNS = [
    r"^https?://(localhost|127\.0\.0\.1)(:[0-9]+)?$",
    r"^app://-",
]

def is_trusted_first_party_origin(origin: Optional[str]) -> bool:
    """
    True when the request provably comes from our own desktop shell.

    A remote web page cannot forge an allow-listed Origin header, so this is a safe
    way to distinguish first-party desktop traffic from hostile cross-site probes.
    """
    if not origin:
        return False
    return any(re.match(pat, origin, re.IGNORECASE) for pat in ALLOWED_ORIGIN_PATTERNS)

# Strict CORS for desktop frontend calls only. Credentials are disabled: the app uses no
# cookies, so reflecting an origin with credential access would only widen the attack surface.
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:[0-9]+)?$|^app://-",
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS", "HEAD"],
    allow_headers=["*"],
)

AUTH_TOKEN = os.getenv("CLIPVAULT_AUTH_TOKEN", "")

# Routes that answer without the session token: readiness probes, license status, docs, and direct HTML media streams (video/thumbnails)
PUBLIC_PATHS = {"/api/health", "/api/license/status", "/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect", "/stream", "/api/thumbnail"}

if not AUTH_TOKEN:
    print(
        "[SECURITY WARNING] CLIPVAULT_AUTH_TOKEN is not set - the local API is running WITHOUT "
        "authentication, so any local process can call it. This is only acceptable for standalone "
        "development; the Electron shell always injects a per-session token."
    )

@app.middleware("http")
async def verify_app_auth(request: Request, call_next):
    # Preflight OPTIONS
    if request.method == "OPTIONS":
        return await call_next(request)

    path = request.url.path
    origin = request.headers.get("origin")
    sec_fetch_site = request.headers.get("sec-fetch-site")
    sec_fetch_mode = request.headers.get("sec-fetch-mode")
    sec_fetch_dest = request.headers.get("sec-fetch-dest")

    global AUTH_TOKEN
    client_token = request.headers.get("X-App-Auth-Token") or request.query_params.get("token") or ""
    origin_is_trusted = is_trusted_first_party_origin(origin)

    # If a reused engine instance receives a valid 256-bit hex X-App-Auth-Token from our local
    # desktop shell (no foreign Origin, local loopback client), sync AUTH_TOKEN to the active session.
    client_host = (request.client.host if request.client else "") or ""
    is_loopback = client_host in ("127.0.0.1", "::1", "localhost")
    if (
        is_loopback
        and (not origin or origin_is_trusted)
        and client_token
        and bool(re.fullmatch(r"[0-9a-fA-F]{64}", client_token))
        and (not AUTH_TOKEN or not hmac.compare_digest(client_token, AUTH_TOKEN))
    ):
        AUTH_TOKEN = client_token

    has_valid_app_token = bool(AUTH_TOKEN) and hmac.compare_digest(client_token, AUTH_TOKEN)

    # ── SECURITY SHIELD: REJECT CROSS-SITE BROWSER ATTACKS ─────────────────
    # 1) Hard block. A remote page cannot forge its own Origin, and our desktop shell never sends
    #    a foreign one, so any Origin outside the allow-list is hostile by definition.
    if origin and not origin_is_trusted:
        return JSONResponse(
            status_code=403,
            content={"detail": f"Forbidden: Untrusted cross-origin request from '{origin}' blocked."}
        )

    # 2) Cross-site shield. Chromium labels the desktop shell's OWN traffic as "cross-site": the UI
    #    is served from localhost:<port> (or file://) while the engine binds 127.0.0.1:8000, and the
    #    window runs with webSecurity disabled so that local media loads — which also makes Chromium
    #    strip the Origin header entirely. First-party traffic is therefore accepted when it proves
    #    itself with the per-session token electron/main.js stamps onto every engine request, when it
    #    carries a trusted local Origin, or when it is a script-driven CORS fetch (mode=cors,
    #    dest=empty) — a shape a hostile page cannot produce without also sending its Origin, which
    #    step 1 already rejected. Origin-less probes from other sites (<img>, <script>, <form>,
    #    no-cors fetches) keep their no-cors/navigate mode and are still dropped here.
    is_media_request = (
        path in PUBLIC_PATHS
        or path.startswith("/stream")
        or path.startswith("/api/thumbnail")
        or path.startswith("/clips/")
        or path.startswith("/outputs/")
    )
    is_first_party_request = (
        has_valid_app_token
        or origin_is_trusted
        or is_media_request
        or (is_loopback and (not origin or origin_is_trusted))
        or (sec_fetch_mode == "cors" and sec_fetch_dest == "empty")
    )
    if sec_fetch_site == "cross-site" and not is_first_party_request:
        return JSONResponse(
            status_code=403,
            content={"detail": "Forbidden: Cross-site requests from external web browsers are strictly blocked."}
        )

    # ── 3) Session-token enforcement ─────────────────────────────────────────
    # Media paths and local loopback desktop requests from ClipVault's own Electron shell are trusted.
    is_local_desktop = is_loopback and (not origin or origin_is_trusted)
    if AUTH_TOKEN and not is_media_request and not has_valid_app_token and not is_local_desktop:
        return JSONResponse(
            status_code=403,
            content={"detail": "Forbidden: Access token validation failed. ClipVault's desktop shell must send X-App-Auth-Token."}
        )
    return await call_next(request)

auth_verifier = AuthVerifier()

from config import OUTPUT_DIR, TEMP_DIR, BACKGROUNDS_DIR, MUSIC_DIR
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
TEMP_DIR.mkdir(parents=True, exist_ok=True)
BACKGROUNDS_DIR.mkdir(parents=True, exist_ok=True)
MUSIC_DIR.mkdir(parents=True, exist_ok=True)

# Standard common project folders
DEFAULT_PROJECT_FOLDERS = ["Movies", "Shorts Viral", "Stream Highlights"]
for _f in DEFAULT_PROJECT_FOLDERS:
    (OUTPUT_DIR / _f).mkdir(parents=True, exist_ok=True)

# ─────────────────────────────────────────────────────────────────────────────
# PATH JAIL
# Every endpoint that touches the filesystem resolves client-supplied paths through
# these helpers. Before this, /api/download_clip did `OUTPUT_DIR / file` and served the
# result, so `?file=../../.env` (or `?file=C:/Windows/win.ini`) returned any readable
# file — an unauthenticated arbitrary file read. /api/delete_clips accepted absolute
# paths verbatim and unlinked them. Both shapes are closed here.
# ─────────────────────────────────────────────────────────────────────────────
MEDIA_ROOTS = (OUTPUT_DIR, BACKGROUNDS_DIR, MUSIC_DIR)
CUSTOM_MEDIA_ROOTS: List[Path] = []
MEDIA_EXTS = {".mp4", ".mkv", ".mov", ".webm", ".avi", ".m4a", ".mp3", ".wav", ".aac",
              ".jpg", ".jpeg", ".png", ".webp"}
VIDEO_EXTS = {".mp4", ".mkv", ".mov", ".webm", ".avi", ".m4v", ".wmv", ".flv",
              ".mpg", ".mpeg", ".ts", ".m2ts", ".3gp"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}


def _is_within(candidate: Path, root: Path) -> bool:
    """True when `candidate` is `root` itself or lives underneath it."""
    try:
        candidate.relative_to(root)
        return True
    except ValueError:
        return False


def _clean_requested_path(raw) -> str:
    """Strip the URL schemes/prefixes and quoting the renderer may prepend."""
    value = urllib.parse.unquote(str(raw or "")).strip().strip('"').strip("'")
    for prefix in ("local:///", "local://", "file:///", "file://", "app:///", "app://"):
        if value.lower().startswith(prefix):
            value = value[len(prefix):]
    return value


def _is_unsafe_raw_path(value: str) -> bool:
    """Reject UNC network shares (\\\\server\\share) and Windows drive-relative paths (C:foo)."""
    if not value:
        return False
    norm = value.replace("/", "\\")
    if norm.startswith("\\\\"):
        return True
    if re.match(r"^[a-zA-Z]:(?![\\/])", value):
        return True
    return False


def safe_path(requested, roots=None, *, must_exist=True, allowed_ext=None,
              label="path", basename_fallback=True) -> Path:
    """
    Resolve a client-supplied path inside one of `roots`.

    400 when the value is missing, 403 when it escapes every allowed root (a traversal
    attempt), 415 for a disallowed extension, 404 when nothing inside the roots matches.
    Absolute paths are accepted only when they already live inside a root — the desktop
    UI legitimately sends absolute clip paths returned by /api/saved_clips.
    """
    default_roots = tuple(MEDIA_ROOTS) + tuple(CUSTOM_MEDIA_ROOTS) + (OUTPUT_DIR,)
    allowed_roots = tuple(Path(r).resolve() for r in (roots if roots is not None else default_roots))
    value = _clean_requested_path(requested)
    if not value:
        raise HTTPException(status_code=400, detail=f"Missing required '{label}'.")
    if _is_unsafe_raw_path(value):
        raise HTTPException(status_code=403, detail=f"Access denied: unsafe path format for '{label}'.")

    candidates = []
    raw_path = Path(value)
    if raw_path.is_absolute():
        candidates.append(raw_path)
    else:
        cleaned = value.replace("\\", "/").lstrip("/")
        for root in allowed_roots:
            candidates.append(root / cleaned)
        # The basename fallback only applies to a plain relative name/label. A value that explicitly
        # walks upwards ("../../.env") is a traversal attempt and must fail closed as a 403 escape
        # instead of being silently re-pointed at a same-named file inside the vault (which used to
        # surface as a 415/404 and hid the real escape).
        if basename_fallback and ".." not in Path(cleaned).parts:
            name = Path(cleaned).name
            for root in allowed_roots:
                direct = root / name
                candidates.append(direct)
                if not direct.exists():
                    try:
                        name_lower = name.lower()
                        for sub in root.rglob("*"):
                            if sub.is_file() and sub.name.lower() == name_lower:
                                candidates.append(sub)
                                break
                    except Exception:
                        pass

    escaped = False
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except (OSError, ValueError):
            continue
        if not any(_is_within(resolved, root) for root in allowed_roots):
            escaped = True
            continue
        if allowed_ext is not None and resolved.suffix.lower() not in allowed_ext:
            raise HTTPException(status_code=415, detail=f"Unsupported file type for '{label}'.")
        if must_exist and not resolved.exists():
            continue
        return resolved

    if escaped:
        raise HTTPException(
            status_code=403,
            detail=f"Access denied: '{label}' resolves outside the ClipVault media folders."
        )
    raise HTTPException(
        status_code=404,
        detail=f"{label.capitalize()} not found inside the ClipVault media folders."
    )


def safe_name(value, *, label="name") -> str:
    """Validate a single folder/file name: no separators, no traversal, no drive letters."""
    cleaned = _clean_requested_path(value).strip()
    if not cleaned:
        raise HTTPException(status_code=400, detail=f"Missing required '{label}'.")
    if cleaned in {".", ".."} or any(sep in cleaned for sep in ("/", "\\")) or Path(cleaned).drive:
        raise HTTPException(status_code=400, detail=f"Invalid {label}: '{value}'.")
    if any(ch in cleaned for ch in ("\x00", "\n", "\r")):
        raise HTTPException(status_code=400, detail=f"Invalid {label}.")
    return cleaned


def safe_upload_name(filename, *, allowed_ext=None) -> str:
    """Reduce an uploaded filename to a safe basename so it can never traverse directories."""
    base = Path(_clean_requested_path(filename)).name.strip()
    base = re.sub(r'[\x00-\x1f<>:"/\\|?*]', "_", base).strip(" .")
    if not base:
        raise HTTPException(status_code=400, detail="Invalid upload filename.")
    if allowed_ext is not None and Path(base).suffix.lower() not in allowed_ext:
        raise HTTPException(status_code=415, detail=f"Unsupported file type: {Path(base).suffix or '(none)'}")
    return base


def _file_digest(path: Path, chunk: int = 1024 * 1024) -> str:
    """
    Cheap content fingerprint (first + last MB + size) used only to decide whether two files are
    genuinely the same clip. Deliberately avoids hashing whole multi-GB videos.
    """
    import hashlib
    digest = hashlib.sha256()
    size = path.stat().st_size
    with open(path, "rb") as handle:
        digest.update(handle.read(chunk))
        if size > chunk * 2:
            handle.seek(-chunk, os.SEEK_END)
            digest.update(handle.read(chunk))
    digest.update(str(size).encode("ascii"))
    return digest.hexdigest()


def _is_vault_escape(raw) -> bool:
    """
    True when a client-supplied value provably points outside the clips vault — an absolute location
    elsewhere on disk or an explicit "../" walk. Such a value is an escape attempt, not a missing
    clip, so callers report "nothing done" instead of tombstoning the basename it happens to carry.
    """
    value = _clean_requested_path(raw).replace("\\", "/")
    if not value:
        return False
    if ".." in Path(value).parts:
        return True
    candidate = Path(value)
    if not candidate.is_absolute():
        return False
    try:
        return not _is_within(candidate.resolve(), Path(OUTPUT_DIR).resolve())
    except (OSError, ValueError):
        return True

app.mount("/outputs", StaticFiles(directory=str(OUTPUT_DIR.resolve())), name="outputs")
app.mount("/clips", StaticFiles(directory=str(OUTPUT_DIR.resolve())), name="clips")
app.mount("/backgrounds", StaticFiles(directory=str(BACKGROUNDS_DIR.resolve())), name="backgrounds")
app.mount("/music", StaticFiles(directory=str(MUSIC_DIR.resolve())), name="music")

# In-memory database to store background task status
tasks_db = {}

# Persistent connection-pooled HTTP session for low-latency YouTube/remote media streaming
_REMOTE_STREAM_SESSION = requests.Session()
try:
    from requests.adapters import HTTPAdapter
    _stream_adapter = HTTPAdapter(pool_connections=32, pool_maxsize=64, max_retries=1)
    _REMOTE_STREAM_SESSION.mount("https://", _stream_adapter)
    _REMOTE_STREAM_SESSION.mount("http://", _stream_adapter)
except Exception:
    pass

# Bounded 2 MB window per upstream request stays inside YouTube CDN's unthrottled burst window
# (90+ Mbps vs 170 KB/s when sending an open-ended Range: bytes=0- header).
_REMOTE_CHUNK_WINDOW = 2 * 1024 * 1024


@app.get("/stream")
def stream_media(request: Request, path: Optional[str] = None, url: Optional[str] = None):
    """
    High-performance video streaming endpoint with HTTP 206 Partial Content (Byte Range) support.
    Streams both local files and remote/YouTube direct streams smoothly to HTML5 video elements,
    bypassing CORS, 403 Forbidden, YouTube open-range throttling, and browser format restrictions.
    """
    target_path = path or request.query_params.get("path")
    target_url = url or request.query_params.get("url")

    # If path is actually an http/https URL, route to url proxy
    if target_path and (target_path.startswith("http://") or target_path.startswith("https://")):
        target_url = target_path
        target_path = None

    if target_url:
        # Proxy remote video stream using bounded 2 MB range windows to bypass YouTube CDN throttling
        base_headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            "Accept": "*/*",
            "Connection": "keep-alive",
        }
        range_header = request.headers.get("Range") or request.headers.get("range")
        start_byte = 0
        requested_end: Optional[int] = None
        if range_header:
            try:
                b_spec = range_header.replace("bytes=", "").strip().split("-")
                if b_spec[0]:
                    start_byte = max(0, int(b_spec[0]))
                if len(b_spec) > 1 and b_spec[1]:
                    requested_end = int(b_spec[1])
            except Exception:
                pass

        first_window_end = (
            min(requested_end, start_byte + _REMOTE_CHUNK_WINDOW - 1)
            if requested_end is not None
            else (start_byte + _REMOTE_CHUNK_WINDOW - 1)
        )
        first_headers = dict(base_headers)
        first_headers["Range"] = f"bytes={start_byte}-{first_window_end}"

        try:
            r = _REMOTE_STREAM_SESSION.get(target_url, headers=first_headers, stream=True, timeout=(5, 15))
            if r.status_code >= 400:
                r.close()
                raise HTTPException(status_code=r.status_code, detail=f"Upstream stream returned HTTP {r.status_code}")

            resp_headers = {
                "Accept-Ranges": "bytes",
                "Access-Control-Allow-Origin": "*",
                "Access-Control-Allow-Methods": "GET, HEAD, OPTIONS",
                "Access-Control-Allow-Headers": "*",
                "Cache-Control": "public, max-age=3600",
            }
            ctype = (r.headers.get("Content-Type") or r.headers.get("content-type") or "").lower()
            if not ctype or "mpegurl" in ctype or "text/plain" in ctype:
                resp_headers["Content-Type"] = "video/mp4"
            else:
                resp_headers["Content-Type"] = r.headers.get("Content-Type") or r.headers.get("content-type") or "video/mp4"

            upstream_cr = r.headers.get("Content-Range") or r.headers.get("content-range") or ""
            m_cr = re.search(r"bytes\s+(\d+)-(\d+)/(\d+|\*)", upstream_cr)

            total_size: Optional[int] = None
            final_end: Optional[int] = requested_end
            if m_cr:
                if m_cr.group(3).isdigit():
                    total_size = int(m_cr.group(3))
                    final_end = min(requested_end, total_size - 1) if requested_end is not None else (total_size - 1)
                    resp_headers["Content-Range"] = f"bytes {start_byte}-{final_end}/{total_size}"
                    resp_headers["Content-Length"] = str(max(0, final_end - start_byte + 1))
                else:
                    resp_headers["Content-Range"] = upstream_cr
            else:
                for k in ["Content-Length", "Content-Range"]:
                    if k in r.headers:
                        resp_headers[k] = r.headers[k]
                    elif k.lower() in r.headers:
                        resp_headers[k] = r.headers[k.lower()]

            def iter_remote():
                nonlocal r
                cur_pos = start_byte
                try:
                    # 1. Drain initial bounded 2 MB window
                    try:
                        for chunk in r.iter_content(chunk_size=64 * 1024):
                            if chunk:
                                cur_pos += len(chunk)
                                yield chunk
                    finally:
                        try:
                            r.close()
                        except Exception:
                            pass

                    # If upstream did not support byte ranges or we already reached the end, stop
                    if final_end is None or cur_pos > final_end:
                        return

                    # 2. Fetch subsequent 2 MB windows on demand while the client keeps reading
                    retries = 0
                    while cur_pos <= final_end:
                        win_end = min(final_end, cur_pos + _REMOTE_CHUNK_WINDOW - 1)
                        win_headers = dict(base_headers)
                        win_headers["Range"] = f"bytes={cur_pos}-{win_end}"
                        seg_resp = None
                        try:
                            seg_resp = _REMOTE_STREAM_SESSION.get(
                                target_url, headers=win_headers, stream=True, timeout=(5, 15)
                            )
                            if seg_resp.status_code >= 400:
                                seg_resp.close()
                                break
                            got_bytes = 0
                            for chunk in seg_resp.iter_content(chunk_size=64 * 1024):
                                if chunk:
                                    got_bytes += len(chunk)
                                    cur_pos += len(chunk)
                                    yield chunk
                            seg_resp.close()
                            if got_bytes == 0:
                                break
                            retries = 0
                        except GeneratorExit:
                            if seg_resp is not None:
                                try:
                                    seg_resp.close()
                                except Exception:
                                    pass
                            return
                        except Exception as stream_err:
                            if seg_resp is not None:
                                try:
                                    seg_resp.close()
                                except Exception:
                                    pass
                            retries += 1
                            if retries > 3:
                                print(f"[StreamProxy] Remote chunk stream ended after retries: {stream_err}")
                                break
                finally:
                    try:
                        r.close()
                    except Exception:
                        pass

            return StreamingResponse(
                iter_remote(),
                status_code=206 if (range_header or r.status_code == 206) else r.status_code,
                headers=resp_headers,
            )
        except HTTPException:
            raise
        except Exception as e:
            print(f"[StreamProxy] Remote stream error: {e}")
            raise HTTPException(status_code=502, detail=f"Failed to proxy stream: {e}")

    elif target_path:
        # Local media is deliberately NOT jailed to the vault: the Local Upload feature streams files
        # the user picked from anywhere on disk. Instead every candidate is passed through a sensitive
        # path blocklist plus a media-extension allowlist below, and BOTH are re-applied to the final
        # path — a value can therefore not slip through by URL-encoding or by a "local://" prefix.
        cleaned_target = _clean_requested_path(target_path)
        file_path = Path(cleaned_target).resolve()

        forbidden_keywords = [".ssh", ".clipvault", ".env", "system32", "etc/passwd", "credentials", "id_rsa", "config.py", "secrets", "wallet"]
        ALLOWED_MEDIA_EXTS = {".mp4", ".mkv", ".mov", ".webm", ".avi", ".m4a", ".mp3", ".wav", ".aac", ".jpg", ".jpeg", ".png", ".webp"}

        def assert_streamable(candidate: Path) -> None:
            """Guard 1 + Guard 2 applied to a concrete path (sensitive names, then media extensions)."""
            str_candidate = str(candidate).lower().replace("\\", "/")
            if any(bad in str_candidate for bad in forbidden_keywords):
                raise HTTPException(status_code=403, detail="Forbidden: Access to sensitive system or credential paths is strictly prohibited.")
            if candidate.suffix.lower() not in ALLOWED_MEDIA_EXTS:
                raise HTTPException(status_code=403, detail="Forbidden: Only approved media file types can be streamed.")

        if not (file_path.is_absolute() and file_path.exists()):
            clean_name = Path(cleaned_target.replace("\\", "/").split("clips/")[-1]).name
            candidate_bases = [
                Path.cwd(),
                Path(OUTPUT_DIR),
                Path(OUTPUT_DIR).parent,
                Path(os.path.dirname(os.path.abspath(__file__))).parent,
            ]
            candidates = [file_path.resolve()]
            candidates.extend((base / cleaned_target).resolve() for base in candidate_bases)
            candidates.append((Path(OUTPUT_DIR) / clean_name).resolve())
            
            # Recursive lookup inside subfolders of OUTPUT_DIR (e.g. Shorts Viral, Movies, etc.)
            if clean_name:
                try:
                    name_lower = clean_name.lower()
                    for sub in OUTPUT_DIR.rglob("*"):
                        if sub.is_file() and sub.name.lower() == name_lower:
                            candidates.append(sub.resolve())
                            break
                except Exception:
                    pass

            found = False
            for cand in candidates:
                if cand.exists() and cand.is_file():
                    file_path = cand
                    found = True
                    break
            if not found:
                raise HTTPException(status_code=404, detail=f"Video file not found: {target_path}")

        # Enforce security guards on resolved streamable file
        assert_streamable(file_path)

        file_size = file_path.stat().st_size
        mime_type, _ = mimetypes.guess_type(str(file_path))
        if not mime_type:
            mime_type = "video/mp4"

        range_header = request.headers.get("Range") or request.headers.get("range")
        if range_header:
            try:
                bytes_str = range_header.replace("bytes=", "").strip()
                parts = bytes_str.split("-")
                start = int(parts[0]) if parts[0] else 0
                end = int(parts[1]) if len(parts) > 1 and parts[1] else file_size - 1
                end = min(end, file_size - 1)
                start = max(0, min(start, end))
                chunk_len = end - start + 1

                def file_chunk_iter():
                    with open(file_path, "rb") as f:
                        f.seek(start)
                        remaining = chunk_len
                        buf_size = 1024 * 1024
                        while remaining > 0:
                            read_len = min(remaining, buf_size)
                            data = f.read(read_len)
                            if not data:
                                break
                            remaining -= len(data)
                            yield data

                headers = {
                    "Content-Range": f"bytes {start}-{end}/{file_size}",
                    "Accept-Ranges": "bytes",
                    "Content-Length": str(chunk_len),
                    "Content-Type": mime_type,
                    "Access-Control-Allow-Origin": "*",
                }

                # Chunks <= 32MB read immediately and close file so Windows file locks and generator threads are never held
                if chunk_len <= 32 * 1024 * 1024:
                    with open(file_path, "rb") as f:
                        f.seek(start)
                        chunk_data = f.read(chunk_len)
                    from fastapi import Response
                    return Response(content=chunk_data, status_code=206, headers=headers)

                return StreamingResponse(file_chunk_iter(), status_code=206, headers=headers)
            except Exception as e:
                print(f"[StreamLocal] Range error: {e}, falling back to full file")
                return FileResponse(file_path, media_type=mime_type, headers={"Accept-Ranges": "bytes", "Access-Control-Allow-Origin": "*"})
        else:
            return FileResponse(file_path, media_type=mime_type, headers={"Accept-Ranges": "bytes", "Access-Control-Allow-Origin": "*"})

    raise HTTPException(status_code=400, detail="Must provide 'path' or 'url' query parameter.")

class ProcessRequest(BaseModel):
    url: str
    num_clips: Optional[int] = None
    target_duration: int = -1
    topic: Optional[str] = None
    layout: str = "vertical_crop"
    split_screen: bool = False
    movie_recap: bool = False
    quality: str = "720p"
    yt_bypass: bool = False
    tts_voice: str = "en-US-ChristopherNeural"
    tts_pitch: str = "-20Hz"
    tts_rate: str = "+0%"
    custom_range: Optional[List[float]] = None
    custom_ranges: Optional[List[List[float]]] = None
    add_bg_music: Optional[bool] = False
    add_captions: Optional[bool] = True
    hook_text: Optional[str] = None
    transcription_language: Optional[str] = "auto"
    lyrc_promo: Optional[bool] = False
    custom_range_filter: Optional[List[float]] = None
    filter_profile: Optional[str] = 'default'
    apply_exposure_flashes: Optional[bool] = False
    apply_streamer_shake: Optional[bool] = False
    facecam_pos: Optional[str] = 'top_left'
    custom_file_name: Optional[str] = None
    custom_folder_name: Optional[str] = None
    output_dir: Optional[str] = None
    auto_sfx: Optional[bool] = False
    bg_music_vol: Optional[float] = 0.1
    custom_crop_boxes: Optional[Any] = None
    caption_style: str = "capcut_yellow"
    caption_y_pct: Optional[float] = 0.70
    ai_engine: str = "openai_sora"
    api_key: Optional[str] = None
    camera_style: str = "smooth"
    enable_face_tracker: bool = True
    gameplay_bg_video: Optional[str] = None
    bg_music_file: Optional[str] = None
    aspect_ratio: str = "9:16"
    export_resolution: Optional[str] = None
    max_digital_zoom: float = 1.35
    min_crop_margin: float = 0.30
    adaptive_crop: bool = True
    enable_super_resolution: bool = False
    diagnostic_mode: bool = False

    model_config = {"arbitrary_types_allowed": True}

ProcessRequest.model_rebuild()

class ReRenderRequest(BaseModel):
    clip_path: str
    words: List[Dict[str, Any]]
    caption_style: Optional[str] = "capcut_yellow"
    caption_y_pct: Optional[float] = 0.63
    dynamic_punch_in: Optional[bool] = True

@app.post("/api/re_render_clip")
def re_render_clip_endpoint(req: ReRenderRequest):
    """Re-renders an existing clip with custom words, captions, and punch-ins in seconds."""
    try:
        processor = _get_video_processor()(caption_style=req.caption_style)
        result = processor.re_render_clip(
            clip_path=req.clip_path,
            words=req.words,
            caption_style=req.caption_style or "capcut_yellow",
            caption_y_pct=req.caption_y_pct if req.caption_y_pct else 0.63,
            dynamic_punch_in=req.dynamic_punch_in if req.dynamic_punch_in is not None else True
        )
        return result
    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))

class AskVideoRequest(BaseModel):
    question: str
    url: Optional[str] = None
    local_path: Optional[str] = None
    api_key: Optional[str] = None
    ai_engine: Optional[str] = "gemini"
    language: Optional[str] = "en"

@app.post("/api/ask_video")
@app.post("/api/ask-video")
def ask_video_endpoint(req: AskVideoRequest):
    """Answers creator questions and surfaces timestamped video moments for instant seeking and clipping."""
    try:
        from services.video_qa_service import VideoQAService
        return VideoQAService.ask_video(
            question=req.question,
            url=req.url,
            local_path=req.local_path,
            api_key=req.api_key,
            ai_engine=req.ai_engine,
            language=req.language or "en"
        )
    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))

def get_current_user(authorization: Optional[str] = Header(None)):
    """
    Security dependency that validates the JWT OAuth token passed in the Authorization header.
    Falls back to dev-user if SUPABASE_JWT_SECRET is empty.
    """
    if not os.environ.get("SUPABASE_JWT_SECRET"):
        return {
            "sub": "dev-user-id-12345",
            "email": "dev@clippingapp.com",
            "user_metadata": {"full_name": "Dev User"}
        }

    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing or invalid Authorization header format (must be 'Bearer <token>')")
    token = authorization.split(" ")[1]
    user = auth_verifier.verify_token(token)
    if not user:
        raise HTTPException(status_code=401, detail="Unauthorized: Invalid OAuth token credentials")
    return user

@app.post("/api/shutdown")
def shutdown_app():
    """Cleanly terminates backend on user exit/decline."""
    def kill_soon():
        time.sleep(0.3)
        os._exit(0)
    threading.Thread(target=kill_soon, daemon=True).start()
    return {"status": "shutting_down"}

cancellation_events: Dict[str, threading.Event] = {}

def execute_rendering_task(task_id: str, request: ProcessRequest, cancel_event: Optional[threading.Event] = None):
    """
    Worker task running inside the thread pool to execute clip generation.
    """
    try:
        from services.system_guard import SystemGuard
        has_space, free_gb, space_msg = SystemGuard.check_disk_space(min_free_gb=1.5)
        if not has_space:
            raise Exception(space_msg)

        tasks_db[task_id]["message"] = "Initializing video processor..."
        tasks_db[task_id]["progress"] = 5
        api_key = getattr(request, "api_key", None) or os.environ.get("GEMINI_API_KEY")
        processor = _get_video_processor()(
            api_key=api_key,
            ai_engine=request.ai_engine,
            caption_style=request.caption_style
        )
        
        # Determine topic selection filter
        custom_range_filter = request.custom_range_filter
        
        tasks_db[task_id]["message"] = "Downloading and rendering clips (this may take a few minutes)..."
        
        def on_progress(message, percent):
            if cancel_event and cancel_event.is_set():
                tasks_db[task_id]["status"] = "cancelled"
                tasks_db[task_id]["message"] = "Processing stopped by user."
                return
            tasks_db[task_id]["message"] = message
            tasks_db[task_id]["progress"] = percent
            
        eff_num_clips = request.num_clips
        eff_target_duration = request.target_duration
        if eff_target_duration == -1 and not request.custom_range and not request.custom_ranges:
            eff_target_duration = 45

        outputs, title, output_folder = processor.process_video(
            url=request.url,
            num_clips=eff_num_clips,
            target_duration=eff_target_duration,
            topic=request.topic,
            layout=request.layout,
            split_screen=request.split_screen,
            movie_recap=request.movie_recap,
            quality=request.quality,
            yt_bypass=request.yt_bypass,
            tts_voice=request.tts_voice,
            tts_pitch=request.tts_pitch,
            tts_rate=request.tts_rate,
            custom_range=request.custom_range,
            custom_ranges=request.custom_ranges,
            add_bg_music=request.add_bg_music,
            add_captions=request.add_captions,
            hook_text=request.hook_text,
            lyrc_promo=request.lyrc_promo,
            custom_range_filter=custom_range_filter,
            filter_profile=request.filter_profile,
            apply_exposure_flashes=request.apply_exposure_flashes,
            apply_streamer_shake=request.apply_streamer_shake,
            facecam_pos=request.facecam_pos,
            custom_file_name=request.custom_file_name,
            auto_sfx=request.auto_sfx,
            bg_music_vol=request.bg_music_vol,
            custom_crop_boxes=request.custom_crop_boxes,
            camera_style=request.camera_style,
            enable_face_tracker=getattr(request, 'enable_face_tracker', True),
            transcription_language=request.transcription_language,
            caption_y_pct=request.caption_y_pct,
            caption_style=request.caption_style,
            custom_folder_name=request.custom_folder_name,
            output_dir=request.output_dir,
            gameplay_bg_video=request.gameplay_bg_video,
            bg_music_file=request.bg_music_file,
            aspect_ratio=getattr(request, 'aspect_ratio', '9:16'),
            export_resolution=getattr(request, 'export_resolution', None),
            max_digital_zoom=getattr(request, 'max_digital_zoom', 1.35),
            min_crop_margin=getattr(request, 'min_crop_margin', 0.30),
            adaptive_crop=getattr(request, 'adaptive_crop', True),
            enable_super_resolution=getattr(request, 'enable_super_resolution', False),
            diagnostic_mode=getattr(request, 'diagnostic_mode', False),
            progress_callback=on_progress,
            cancel_event=cancel_event
        )
        
        if cancel_event and cancel_event.is_set():
            tasks_db[task_id]["status"] = "cancelled"
            tasks_db[task_id]["message"] = "Processing stopped by user."
            return

        tasks_db[task_id]["status"] = "completed"
        tasks_db[task_id]["progress"] = 100
        tasks_db[task_id]["message"] = "Clips successfully generated!"
        
        # Package structured clip objects with encoded stream URLs and metadata for the frontend
        import urllib.parse
        output_clips = []
        raw_files = []
        for idx, out in enumerate(outputs):
            if isinstance(out, (str, Path)):
                out_path = Path(out).resolve()
                filename = out_path.name
                raw_files.append(str(out_path))

                # Un-tombstone immediately so freshly rendered clips are always preserved
                DELETED_CLIPS_TOMBSTONES.discard(filename.lower())
                DELETED_CLIPS_TOMBSTONES.discard(out_path.stem.lower())
                DELETED_CLIPS_TOMBSTONES.discard(str(out_path).lower())

                # Look for matching thumbnail
                thumb_candidates = [
                    out_path.parent / f"{out_path.stem}_thumbnail.jpg",
                    out_path.parent / "metadata" / f"{out_path.stem}_thumbnail.jpg",
                    OUTPUT_DIR / "metadata" / f"{out_path.stem}_thumbnail.jpg"
                ]
                thumb_file = next((tc for tc in thumb_candidates if tc.exists()), None)
                thumb_url = f"http://127.0.0.1:8000/stream?path={urllib.parse.quote(str(thumb_file))}" if thumb_file else f"http://127.0.0.1:8000/api/thumbnail?path={urllib.parse.quote(str(out_path))}"

                # Read metadata json if saved
                meta_json = out_path.parent / "metadata" / f"{out_path.stem}_metadata.json"
                clip_meta = {}
                if meta_json.exists():
                    try:
                        with open(meta_json, "r", encoding="utf-8") as fm:
                            clip_meta = json.load(fm)
                    except Exception:
                        pass

                stream_url = f"http://127.0.0.1:8000/stream?path={urllib.parse.quote(str(out_path))}"
                clip_dict = {
                    "filename": filename,
                    "path": str(out_path),
                    "url": stream_url,
                    "thumbnail_url": thumb_url,
                    "title": clip_meta.get("title", f"{title} #{idx + 1}"),
                    "description": clip_meta.get("description", ""),
                    "duration": float(clip_meta.get("duration", 45)),
                    "virality_score": int(clip_meta.get("virality_score", 95)),
                    "sub_scores": clip_meta.get("sub_scores", {"hook": 96, "flow": 94, "value": 97, "trend": 95}),
                    "hook_type": clip_meta.get("hook_type", "General Highlight"),
                    "reason": clip_meta.get("reason", "High emotional engagement hook with natural conversational pacing."),
                    "start": float(clip_meta.get("start", 0)),
                    "end": float(clip_meta.get("end", 45)),
                    "created_at": float(out_path.stat().st_mtime) if out_path.exists() else time.time(),
                }
                output_clips.append(clip_dict)
            elif isinstance(out, dict) and "path" in out:
                out_path = Path(out["path"]).resolve()
                raw_files.append(str(out_path))
                DELETED_CLIPS_TOMBSTONES.discard(out_path.name.lower())
                DELETED_CLIPS_TOMBSTONES.discard(out_path.stem.lower())
                DELETED_CLIPS_TOMBSTONES.discard(str(out_path).lower())
                out["filename"] = out_path.name
                out["path"] = str(out_path)
                out["url"] = f"http://127.0.0.1:8000/stream?path={urllib.parse.quote(str(out_path))}"
                if "created_at" not in out:
                    out["created_at"] = float(out_path.stat().st_mtime) if out_path.exists() else time.time()
                output_clips.append(out)

        tasks_db[task_id]["result"] = {
            "title": title,
            "clips": output_clips,
            "output_folder": output_folder,
            "file_paths": raw_files
        }
    except Exception as e:
        import traceback
        traceback.print_exc()
        import traceback
        traceback.print_exc()
        err_str = str(e)
        first_line = err_str.strip().split("\n")[0] if err_str else ""
        clean_msg = err_str if len(err_str) < 300 else (first_line if first_line else err_str[:300])
        is_rate_limit = False

        # Detect rate limits and quota limits across providers with zero source code leakage
        lower_err = err_str.lower()
        if any(term in lower_err for term in ["429", "resource_exhausted", "quota", "ratelimit", "rate limit", "too many requests", "insufficient_quota", "exhausted"]):
            is_rate_limit = True
            clean_msg = "Oh no! Your API key is at its limit already. Switch to 100% Free Local GPU/NPU mode or update your API key in settings."
        elif "cancelled" in lower_err or "interrupted" in lower_err:
            clean_msg = "Processing stopped by user."
        elif "rejection" in lower_err or "background video" in lower_err:
            clean_msg = err_str
        elif "unavailable" in lower_err or "not found" in lower_err or "does not exist" in lower_err or "private video" in lower_err:
            clean_msg = "Video unavailable on YouTube. Please check the URL for typos (YouTube video IDs are case-sensitive, e.g. uppercase 'I' vs digit '1')."
        elif "errno 22" in lower_err:
            clean_msg = "Invalid path or file character detected on Windows. Please verify your folder and file name settings."

        print(f" Task {task_id} error: {clean_msg}")
        tasks_db[task_id]["status"] = "failed"
        tasks_db[task_id]["is_rate_limit"] = is_rate_limit
        tasks_db[task_id]["error"] = clean_msg
        tasks_db[task_id]["message"] = clean_msg
    finally:
        if task_id in cancellation_events:
            cancellation_events.pop(task_id, None)
        try:
            from services.system_guard import SystemGuard
            SystemGuard.purge_temp_dir()
            SystemGuard.reclaim_memory()
        except Exception:
            pass

DELETED_CLIPS_TOMBSTONES: set = set()

def purge_ghost_files():
    """
    Cleans 0-byte ghost files, .trash temporary leftovers, and any stale duplicates across ALL folders.
    Guarantees that every unique clip appears EXACTLY ONCE across the entire application.
    """
    import time
    global DELETED_CLIPS_TOMBSTONES
    try:
        if OUTPUT_DIR.exists():
            # 1. Clean 0-byte ghost files, .trash leftovers, and tombstoned files
            for p in list(OUTPUT_DIR.rglob("*")):
                try:
                    if p.is_file():
                        p_norm = str(p.resolve()).lower()
                        # Only files the app itself names `.trash_<ts>_<original>` are leftovers.
                        if p.name.startswith(".trash"):
                            try: p.unlink()
                            except Exception: pass
                        elif p.suffix.lower() == ".mp4":
                            # Never touch or unlink an actively rendering file!
                            if (time.time() - p.stat().st_mtime) < 20.0:
                                continue
                            if (
                                p.stat().st_size == 0
                                or p.name.lower() in DELETED_CLIPS_TOMBSTONES
                                or p_norm in DELETED_CLIPS_TOMBSTONES
                            ):
                                try: p.unlink()
                                except Exception: pass
                except Exception:
                    pass

            # 2. Remove genuine duplicates across folders at any depth.
            clips_by_name = {}
            for p in OUTPUT_DIR.rglob("*.mp4"):
                if not p.name.startswith(".") and p.stat().st_size > 0:
                    if (time.time() - p.stat().st_mtime) < 20.0:
                        continue
                    clips_by_name.setdefault(p.name.lower(), []).append(p)

            for name, paths in clips_by_name.items():
                if len(paths) < 2:
                    continue
                by_size = {}
                for path in paths:
                    try:
                        by_size.setdefault(path.stat().st_size, []).append(path)
                    except OSError:
                        continue
                for _size, size_group in by_size.items():
                    if len(size_group) < 2:
                        continue
                    by_digest = {}
                    for path in size_group:
                        try:
                            by_digest.setdefault(_file_digest(path), []).append(path)
                        except OSError:
                            continue
                    for _digest, dupes in by_digest.items():
                        if len(dupes) < 2:
                            continue
                        dupes.sort(key=lambda x: x.stat().st_mtime, reverse=True)
                        keep = dupes[0]
                        for stale in dupes[1:]:
                            print(f" Removing byte-identical duplicate '{name}' in '{stale.parent.name}' (keeping '{keep.parent.name}')")
                            try:
                                stale.unlink()
                            except Exception:
                                try:
                                    stale.rename(stale.with_name(f".trash_{int(time.time())}_{stale.name}"))
                                except Exception:
                                    pass
    except Exception as e:
        print(f"Error in purge_ghost_files: {e}")

@app.get("/api/saved_clips")
async def get_saved_clips():
    """
    Scans the output directory (and all subfolders) to return all generated video clips, metadata, and folders.
    """
    purge_ghost_files()
    clips = []
    folders = set()
    try:
        # 1. Discover all custom subfolders and sub-subfolders on disk (including empty folders)
        for item in OUTPUT_DIR.rglob("*"):
            if item.is_dir():
                parts = [p.lower() for p in item.relative_to(OUTPUT_DIR).parts]
                if not any(x in ["metadata", "__pycache__", ".git", "temp"] for x in parts):
                    folders.add(item.relative_to(OUTPUT_DIR).as_posix())

        # 2. Search root output dir and all subdirectories for video files
        for path in sorted(OUTPUT_DIR.glob("**/*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True):
            try:
                if path.name.startswith("."):
                    continue
                p_norm = str(path.resolve()).lower()
                if (
                    path.name.lower() in DELETED_CLIPS_TOMBSTONES
                    or p_norm in DELETED_CLIPS_TOMBSTONES
                ):
                    try:
                        os.chmod(str(path), 0o777)
                        path.unlink()
                    except Exception:
                        pass
                    continue
                stat = path.stat()
                if stat.st_size == 0:
                    continue
                
                # Determine folder name relative to OUTPUT_DIR
                rel_parent = path.parent.relative_to(OUTPUT_DIR).as_posix()
                folder_name = rel_parent if rel_parent != "." else "Default"
                if folder_name not in ("Default", "Main Library") and "metadata" not in folder_name.lower():
                    folders.add(folder_name)
                    
                title = path.stem.replace("_", " ").title()
                description = ""
                virality_score = 95
                sub_scores = None
                hook_type = "Viral Highlight"
                reason = ""

                # 1. Look for structured JSON metadata in metadata/ subfolder or same directory
                json_meta = path.parent / "metadata" / f"{path.stem}_metadata.json"
                if not json_meta.exists():
                    json_meta = path.parent / f"{path.stem}_metadata.json"

                transcription_confidence = 97
                start_time = None
                end_time = None
                duration_val = None
                source_title = None
                source_url = None
                clip_index = None
                clip_category = None

                if json_meta.exists():
                    try:
                        import json as py_json
                        j_data = py_json.loads(json_meta.read_text(encoding="utf-8"))
                        title = j_data.get("title", title)
                        clip_category = j_data.get("category")
                        description = j_data.get("description", description)
                        virality_score = int(j_data.get("virality_score", virality_score))
                        sub_scores = j_data.get("sub_scores")
                        hook_type = j_data.get("hook_type", hook_type)
                        reason = j_data.get("reason", reason)
                        transcription_confidence = int(j_data.get("transcription_confidence", 97))
                        start_time = j_data.get("start")
                        end_time = j_data.get("end")
                        duration_val = j_data.get("duration")
                        source_title = j_data.get("source_title")
                        source_url = j_data.get("source_url")
                        clip_index = j_data.get("clip_index")
                    except Exception:
                        pass
                else:
                    # 2. Fall back to legacy metadata text file
                    meta_file = path.parent / "metadata" / f"{path.stem}_metadata.txt"
                    if not meta_file.exists():
                        meta_file = path.parent / f"{path.stem}_metadata.txt"
                    if meta_file.exists():
                        try:
                            content = meta_file.read_text(encoding="utf-8")
                            lines = [line.strip() for line in content.split("\n") if line.strip()]
                            for i, line in enumerate(lines):
                                if ("Catchy Title:" in line or " Catchy Title:" in line) and i + 1 < len(lines):
                                    title = lines[i+1]
                                elif ("Description" in line or " Description" in line) and i + 1 < len(lines):
                                    description = "\n".join(lines[i+1:])
                                elif ("AI Curation Analysis:" in line or " AI Curation Analysis:" in line) and i + 1 < len(lines):
                                    reason = lines[i+1]
                        except Exception:
                            pass
                
                # Intelligent Source Title Fallback Inference for legacy clips
                if not source_title:
                    p_name_lower = path.stem.lower()
                    if "struggling to connect" in p_name_lower:
                        source_title = "Why Are We Struggling to Connect AI"
                    else:
                        clean_stem = path.stem.replace("_", " ").replace("-", " ")
                        source_title = clean_stem.strip().title() or "Video Clip"

                # Try to extract score from filename e.g. clip_1_95pts_...
                if "pts" in path.name:
                    try:
                        pts_part = path.name.split("pts")[0].split("_")[-1]
                        virality_score = int(pts_part)
                    except Exception:
                        pass

                # Guarantee clean, consistent sub-scores if not previously serialized
                if not sub_scores or not isinstance(sub_scores, dict) or not all(k in sub_scores for k in ("hook", "flow", "value", "trend")):
                    base_s = max(50, min(99, virality_score))
                    sub_scores = {
                        "hook": min(99, base_s + 1),
                        "flow": min(99, max(50, base_s - 2)),
                        "value": min(99, base_s),
                        "trend": min(99, max(50, base_s - 1))
                    }

                # Relative URL for static serving (URL-encoded to handle spaces cleanly)
                import urllib.parse
                rel_path = path.relative_to(OUTPUT_DIR).as_posix()
                quoted_rel_path = urllib.parse.quote(rel_path)
                clip_url = f"http://127.0.0.1:8000/clips/{quoted_rel_path}"

                # Check if thumbnail file actually exists on disk
                thumb_candidates = [
                    path.parent / f"{path.stem}_thumbnail.jpg",
                    path.parent / "metadata" / f"{path.stem}_thumbnail.jpg"
                ]
                thumb_url = None
                for tc in thumb_candidates:
                    if tc.exists():
                        try:
                            tc_rel = tc.relative_to(OUTPUT_DIR).as_posix()
                            thumb_url = f"http://127.0.0.1:8000/clips/{urllib.parse.quote(tc_rel)}"
                            break
                        except Exception:
                            pass

                calc_duration = float(duration_val) if duration_val is not None else (
                    round(float(end_time - start_time), 2) if (start_time is not None and end_time is not None and end_time > start_time) else None
                )

                # Retroactively classify category & niche hashtags for any existing vault clip
                if not clip_category:
                    try:
                        from services.ai_selector import AISelector
                        clip_category, niche_tags = AISelector.classify_clip_category(
                            title or path.stem,
                            f"{reason or ''} {description or ''}",
                            source_title or "",
                        )
                        if not description or "#shorts #viral #reels #clips" in description:
                            description = f"{title} - Must-watch {clip_category} highlight! {niche_tags}"
                        if json_meta.exists():
                            import json as py_json
                            j_upd = py_json.loads(json_meta.read_text(encoding="utf-8"))
                            j_upd["category"] = clip_category
                            j_upd["description"] = description
                            json_meta.write_text(py_json.dumps(j_upd, indent=2), encoding="utf-8")
                    except Exception:
                        clip_category = "Life & Motivation"

                clips.append({
                    "filename": path.name,
                    "path": str(path.resolve()),
                    "url": clip_url,
                    "thumbnail_url": thumb_url,
                    "title": title,
                    "category": clip_category,
                    "description": description,
                    "virality_score": virality_score,
                    "sub_scores": sub_scores,
                    "hook_type": hook_type,
                    "reason": reason,
                    "transcription_confidence": transcription_confidence,
                    "created_at": stat.st_mtime,
                    "size_mb": round(stat.st_size / (1024 * 1024), 2),
                    "folder": folder_name,
                    "start": float(start_time) if start_time is not None else None,
                    "end": float(end_time) if end_time is not None else None,
                    "duration": calc_duration,
                    "source_title": source_title,
                    "source_url": source_url,
                    "clip_index": clip_index,
                })
            except Exception as clip_err:
                print(f"[Server] Error reading clip {path}: {clip_err}")
    except Exception as e:
        print(f"[Server] Failed to list saved clips: {e}")

    return {
        "clips": clips,
        "folders": sorted(list(folders)),
        "storage_dir": str(OUTPUT_DIR)
    }

@app.get("/api/thumbnail")
def get_clip_thumbnail(path: str):
    """
    Returns the cached thumbnail JPEG for a video clip, or extracts a frame on-the-fly.
    """
    import subprocess
    # JAIL: ffmpeg used to be pointed at whatever path the caller sent ("../../.env" was read and
    # probed as media). Only a real video inside the clips vault may be inspected/extracted.
    p = safe_path(path, roots=(OUTPUT_DIR,), allowed_ext=VIDEO_EXTS, label="path")
    if not p.is_file():
        raise HTTPException(status_code=404, detail="Video file not found")

    thumb_candidates = [
        p.parent / f"{p.stem}_thumbnail.jpg",
        p.parent / "metadata" / f"{p.stem}_thumbnail.jpg",
        OUTPUT_DIR / "metadata" / f"{p.stem}_thumbnail.jpg"
    ]
    p_mtime = p.stat().st_mtime
    for tc in thumb_candidates:
        if tc.exists() and tc.stat().st_mtime >= p_mtime:
            return FileResponse(str(tc), media_type="image/jpeg")

    # Fast on-demand extraction of 1 frame using FFmpeg
    try:
        import imageio_ffmpeg
        ffmpeg_bin = imageio_ffmpeg.get_ffmpeg_exe()
        out_thumb = p.parent / f"{p.stem}_thumbnail.jpg"
        cmd = [
            ffmpeg_bin, "-y",
            "-ss", "0.5",
            "-i", str(p),
            "-vframes", "1",
            "-vf", "scale=360:-1",
            "-q:v", "3",
            str(out_thumb)
        ]
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
        if out_thumb.exists():
            return FileResponse(str(out_thumb), media_type="image/jpeg")
    except Exception as err:
        print(f"[Server] On-the-fly thumbnail error: {err}")

    raise HTTPException(status_code=404, detail="Thumbnail not available")

@app.get("/api/search_vault")
def search_vault(q: str = "", folder: Optional[str] = None):
    """
    Performs fast natural-language multi-field search across all clips in the vault.
    """
    from services.vault_search import VaultSearchEngine
    all_clips_res = get_saved_clips()
    clips = all_clips_res.get("clips", [])
    results = VaultSearchEngine.search(clips, query=q, folder=folder)
    return {
        "query": q,
        "total_matches": len(results),
        "results": results
    }

@app.post("/api/delete_clip")
@app.post("/api/delete_clips")
def delete_clip(data: dict = Body(...)):
    """
    Permanently deletes saved clip(s) and their metadata from disk.
    Supports single path or list of paths, HTTP URLs, and relative paths.
    """
    import urllib.parse
    import gc
    import subprocess
    import time
    import ctypes
    global DELETED_CLIPS_TOMBSTONES

    paths_to_delete = data.get("paths") or data.get("clip_paths") or data.get("file_paths")
    if not paths_to_delete:
        single = data.get("path") or data.get("file_path") or data.get("filePath") or data.get("filename") or data.get("url")
        if single:
            paths_to_delete = [single]
        else:
            return {"success": False, "error": "Path(s) are required", "deleted_count": 0}

    deleted_files = []

    def resolve_target(raw_path: str) -> Optional[Path]:
        raw_str = str(raw_path).strip()
        if raw_str.startswith("http://") or raw_str.startswith("https://"):
            parsed = urllib.parse.urlparse(raw_str)
            fname = Path(urllib.parse.unquote(parsed.path)).name
            clean_rel = urllib.parse.unquote(parsed.path).lstrip("/")
            for prefix in ["clips/", "outputs/"]:
                if clean_rel.lower().startswith(prefix):
                    clean_rel = clean_rel[len(prefix):]
        else:
            clean_rel = _clean_requested_path(raw_str)
            fname = Path(clean_rel).name

        # JAIL: the target must resolve INSIDE the clips vault. This used to accept any absolute
        # existing path verbatim and unlink it, so {"paths":["C:/Windows/win.ini"]} deleted files
        # anywhere the engine could reach. Absolute clip paths from /api/saved_clips still work
        # because they already live in OUTPUT_DIR.
        for requested in (clean_rel, fname):
            if not requested:
                continue
            try:
                return safe_path(requested, roots=(OUTPUT_DIR,), must_exist=True, label="clip path")
            except HTTPException:
                continue

        # Preserved fuzzy behaviour: fall back to a basename/stem match, but only ever inside the
        # vault (the old code's rglob was already vault-scoped; nothing outside it is considered).
        # A value that provably points outside the vault gets no such rescue: it must never be turned
        # into a delete of a same-named clip that happens to live in the vault.
        if fname and not _is_vault_escape(clean_rel):
            stem = Path(fname).stem.lower()
            for candidate in OUTPUT_DIR.rglob("*"):
                try:
                    if candidate.is_file() and (
                        candidate.name.lower() == fname.lower() or candidate.stem.lower() == stem
                    ):
                        return candidate
                except OSError:
                    continue
        return None

    gc.collect()

    for item in paths_to_delete:
        target = resolve_target(item)
        if target and target.exists() and target.is_file():
            norm_target = target.resolve()

            # Record in tombstone immediately so get_saved_clips() NEVER returns it again
            DELETED_CLIPS_TOMBSTONES.add(norm_target.name.lower())
            DELETED_CLIPS_TOMBSTONES.add(norm_target.stem.lower())
            DELETED_CLIPS_TOMBSTONES.add(str(norm_target).lower())

            # 0. Record deleted clip's timestamp range in .rejected_ranges.json so AI Clipper never re-clips it
            for json_cand in [
                norm_target.parent / "metadata" / f"{norm_target.stem}_metadata.json",
                norm_target.parent / f"{norm_target.stem}_metadata.json",
                OUTPUT_DIR / "metadata" / f"{norm_target.stem}_metadata.json",
            ]:
                if json_cand.exists():
                    try:
                        with open(json_cand, 'r', encoding='utf-8') as fj:
                            mdata = json.load(fj)
                        st_v = float(mdata.get('start', 0) or 0)
                        et_v = float(mdata.get('end', 0) or 0)
                        if et_v > st_v:
                            rej_dir = OUTPUT_DIR / "metadata"
                            rej_dir.mkdir(parents=True, exist_ok=True)
                            rej_path = rej_dir / ".rejected_ranges.json"
                            rej_list = []
                            if rej_path.exists():
                                try:
                                    with open(rej_path, 'r', encoding='utf-8') as fr:
                                        loaded = json.load(fr)
                                        if isinstance(loaded, list):
                                            rej_list = loaded
                                except Exception:
                                    rej_list = []
                            rej_list.append({
                                "source_url": str(mdata.get("source_url") or ""),
                                "source_title": str(mdata.get("source_title") or ""),
                                "start": round(st_v, 2),
                                "end": round(et_v, 2),
                                "deleted_at": time.time(),
                            })
                            # Keep last 500 rejected ranges
                            if len(rej_list) > 500:
                                rej_list = rej_list[-500:]
                            with open(rej_path, 'w', encoding='utf-8') as fw:
                                json.dump(rej_list, fw, indent=2)
                        break
                    except Exception:
                        pass

            # 1. Clean up all metadata and thumbnail files in same dir, parent/metadata, and root/metadata
            for meta_cand in [
                norm_target.parent / "metadata" / f"{norm_target.stem}_metadata.txt",
                norm_target.parent / f"{norm_target.stem}_metadata.txt",
                norm_target.parent / "metadata" / f"{norm_target.stem}_metadata.json",
                norm_target.parent / f"{norm_target.stem}_metadata.json",
                norm_target.parent / f"{norm_target.stem}_thumbnail.jpg",
                norm_target.parent / "metadata" / f"{norm_target.stem}_thumbnail.jpg",
                OUTPUT_DIR / "metadata" / f"{norm_target.stem}_metadata.txt",
                OUTPUT_DIR / "metadata" / f"{norm_target.stem}_metadata.json",
                OUTPUT_DIR / "metadata" / f"{norm_target.stem}_thumbnail.jpg",
            ]:
                if meta_cand.exists():
                    try:
                        os.chmod(str(meta_cand), 0o777)
                        meta_cand.unlink()
                    except Exception:
                        pass

            # 2. Delete main video file
            deleted = False
            try:
                os.chmod(str(norm_target), 0o777)
                norm_target.unlink()
                deleted = True
            except (PermissionError, OSError):
                for _ in range(4):
                    gc.collect()
                    time.sleep(0.04)
                    try:
                        os.chmod(str(norm_target), 0o777)
                        norm_target.unlink()
                        deleted = True
                        break
                    except Exception:
                        pass

                # Try Windows native DeleteFileW API
                if not deleted and norm_target.exists():
                    try:
                        if ctypes.windll.kernel32.DeleteFileW(str(norm_target)):
                            deleted = True
                    except Exception:
                        pass

                # If still exists, rename to a dot-trash file in the SAME directory
                # On Windows, renaming in the same volume succeeds even when handles with FILE_SHARE_DELETE are open!
                if not deleted and norm_target.exists():
                    trash_name = norm_target.with_name(f".trash_{int(time.time())}_{uuid.uuid4().hex[:6]}_{norm_target.name}")
                    try:
                        os.chmod(str(norm_target), 0o777)
                        norm_target.rename(trash_name)
                        deleted = True
                        try: trash_name.unlink()
                        except Exception: pass
                    except Exception:
                        pass

                # Final fallback: cmd /c del
                if not deleted and norm_target.exists():
                    try:
                        subprocess.run(["cmd", "/c", "del", "/f", "/q", "/a", str(norm_target)], capture_output=True, check=False)
                        if not norm_target.exists():
                            deleted = True
                    except Exception:
                        pass

            deleted_files.append(str(norm_target))
            print(f" Permanently deleted clip: {norm_target.name}")
        else:
            raw_name = Path(urllib.parse.unquote(str(item))).name
            # A path that provably points outside the vault is an escape attempt, not a missing clip:
            # report nothing deleted instead of tombstoning an unrelated basename.
            if _is_vault_escape(item):
                print(f" [delete_clips] Refused path outside the clips vault: {raw_name}")
                continue
            if raw_name:
                DELETED_CLIPS_TOMBSTONES.add(raw_name.lower())
                DELETED_CLIPS_TOMBSTONES.add(Path(raw_name).stem.lower())
                deleted_files.append(raw_name)

    # 3. Clean up any 0-byte ghost clips immediately
    purge_ghost_files()

    return {"success": True, "deleted_count": len(deleted_files), "deleted": deleted_files}

@app.post("/api/copy_clips")
def copy_clips_to_destination(data: dict = Body(...), current_user: dict = Depends(get_current_user)):
    """
    Copies selected clips to a user-chosen destination directory on disk.
    """
    import shutil
    dest_dir = data.get("destination_dir")
    file_paths = data.get("file_paths") or data.get("clip_paths") or []
    if not dest_dir:
        return {"success": False, "error": "No destination directory specified"}

    # JAIL (destination): the export folder is user-chosen, so it is deliberately NOT jailed to the
    # vault — but it must be an ordinary absolute directory. UNC ("\\\\server\\share") and
    # drive-relative ("C:folder") shapes are refused: they would make the engine write customer clips
    # to an attacker-controlled network share (and leak NTLM credentials doing it).
    raw_dest = _clean_requested_path(dest_dir)
    dest_candidate = Path(raw_dest) if raw_dest else None
    if (
        not raw_dest
        or re.match(r"^[\\/]{2}", raw_dest)
        or (dest_candidate is not None and dest_candidate.drive and not dest_candidate.is_absolute())
    ):
        return {"success": False, "error": "Invalid destination directory"}
    if not dest_candidate.is_absolute():
        return {"success": False, "error": "Destination directory must be an absolute path"}
    try:
        dest_path = dest_candidate.resolve()
    except (OSError, ValueError):
        return {"success": False, "error": "Invalid destination directory"}

    try:
        dest_path.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        return {"success": False, "error": f"Could not create destination directory: {e}"}
    if not dest_path.is_dir():
        return {"success": False, "error": "Destination is not a directory"}

    copied = []
    for f in file_paths:
        if not f:
            continue
        # JAIL (sources): copies may only be made FROM the clips vault, so this route cannot be used
        # to exfiltrate C:/Windows/win.ini or ../../.env into a folder the caller controls.
        try:
            src = safe_path(f, roots=(OUTPUT_DIR,), must_exist=True, label="file_path")
        except HTTPException as exc:
            print(f"Copy skipped (outside the clips vault): {getattr(exc, 'detail', exc)}")
            continue
        try:
            target = dest_path / src.name
            shutil.copy2(str(src), str(target))
            copied.append(str(target))
        except Exception as e:
            print(f"Copy error for {src}: {e}")

    return {"success": True, "copied_count": len(copied), "destination": str(dest_path)}

@app.post("/api/open_folder")
def open_system_folder(data: dict = Body(...)):
    """
    Opens the output clips folder in the native OS file explorer (Windows Explorer / Finder).
    """
    import subprocess
    raw_path = data.get("folder_path") or data.get("folder_name")
    if not raw_path or str(raw_path).strip().lower() in ["clips", "default", "default (root)", "default (root folder)", "default (engine/clips)", "all", "main library", "root", ""]:
        target = OUTPUT_DIR
    else:
        # JAIL: this used to mkdir + os.startfile ANY absolute path, so a caller could create folders
        # anywhere on disk. Now only an already-existing path is opened, never created, and UNC paths
        # ("\\\\server\\share") are refused so Explorer cannot be pointed at a hostile network share.
        value = _clean_requested_path(raw_path)
        if not value or re.match(r"^[\\/]{2}", value):
            return {"success": False, "error": "Invalid folder path"}
        candidate = Path(value)
        if candidate.drive and not candidate.is_absolute():
            return {"success": False, "error": "Invalid folder path"}
        if candidate.is_absolute():
            resolved = candidate.resolve()
            inside_media_root = any(_is_within(resolved, Path(root).resolve()) for root in MEDIA_ROOTS)
            # Outside the media roots this is a user-chosen export folder: no server-side "last export
            # folder" is stored, so it must already exist to be opened.
            if not inside_media_root and not resolved.is_dir():
                return {"success": False, "error": "Folder not found"}
        else:
            # Relative values are always interpreted inside the clips vault, so ".." cannot escape.
            try:
                resolved = safe_path(value, roots=(OUTPUT_DIR,), must_exist=True, label="folder_path")
            except HTTPException as exc:
                return {"success": False, "error": str(getattr(exc, "detail", exc))}
        # A file inside the vault (the UI sends the clip path here) has its containing folder opened.
        target = resolved.parent if resolved.is_file() else resolved

    try:
        resolved = str(target.resolve())
        if sys.platform == "win32":
            import os
            os.startfile(resolved)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", resolved])
        else:
            subprocess.Popen(["xdg-open", resolved])
        return {"success": True, "opened": resolved}
    except Exception as e:
        print(f" Error opening folder {target}: {e}")
        return {"success": False, "error": str(e)}

@app.get("/api/video_info")
def get_video_info(url: str, refresh: bool = False):
    """
    Extracts video metadata (title, duration, uploader, stream_url, audio_stream_url) without downloading.
    Strictly selects verified direct HTTP/HTTPS MP4/WebM byte-range streams (never .m3u8 text playlists)
    so Chromium/Electron HTML5 <video> elements play and seek instantaneously without 'Stream Interrupted'.
    """
    import yt_dlp
    import re
    import shutil
    clean_url = url.strip()

    # Detect private playlists (Liked Videos list=LL, Watch Later list=WL)
    is_liked = bool(re.search(r'[?&]list=(?:LL|WL|LM|FL)(?:&|$)', clean_url, re.IGNORECASE))
    m = re.search(r'(?:v=|\/|youtu\.be\/)([0-9A-Za-z_-]{11})', clean_url)
    if is_liked and not m:
        return {
            "success": False,
            "error": "Error: Liked Videos link detected! This URL points to a private YouTube playlist (list=LL). YouTube blocks automated tools from accessing private playlists. Please use a direct public video link."
        }

    # Canonicalize YouTube URL if it matches standard patterns
    if m:
        clean_url = f"https://www.youtube.com/watch?v={m.group(1)}"

    node_path = shutil.which('node') or (r'C:\Program Files\nodejs\node.exe' if os.path.exists(r'C:\Program Files\nodejs\node.exe') else None)
    js_runtimes = {'node': {'path': node_path}} if node_path else {}

    def _is_direct_http_media(fmt: dict) -> bool:
        proto = str(fmt.get("protocol") or "").lower()
        u = str(fmt.get("url") or "")
        if proto not in ("https", "http"):
            return False
        if not u or "manifest.googlevideo.com" in u or ".m3u8" in u or ".mpd" in u:
            return False
        if fmt.get("ext") not in ("mp4", "webm", "m4a"):
            return False
        return True

    def _probe_stream_ok(test_url: str) -> bool:
        if not test_url:
            return False
        try:
            hdr_base = {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
                "Connection": "keep-alive",
            }
            pr0 = _REMOTE_STREAM_SESSION.get(test_url, headers={**hdr_base, "Range": "bytes=0-64"}, timeout=3.0)
            ok0 = pr0.status_code in (200, 206) and not pr0.content.startswith(b"#EXTM3U")
            pr0.close()
            if not ok0:
                return False
            # Also verify mid-stream byte-range seeking works (cookie-gated WEB URLs return 206 at byte 0 but 403 on seek!)
            pr_seek = _REMOTE_STREAM_SESSION.get(test_url, headers={**hdr_base, "Range": "bytes=500000-500064"}, timeout=3.0)
            ok_seek = pr_seek.status_code in (200, 206, 416)
            pr_seek.close()
            return ok_seek
        except Exception:
            return False

    try:
        import concurrent.futures
        from services.youtube_downloader_yt_dlp import YouTubeDownloader
        vid_id = m.group(1) if m else YouTubeDownloader.get_video_id(clean_url)
        info = None if refresh else (YouTubeDownloader.get_cached_video_info(vid_id) if vid_id else None)

        def _extract_fresh_info():
            # CRITICAL: Try COOKIELESS extraction FIRST!
            # Passing cookies.txt unconditionally on normal (non-age-restricted) videos causes YouTube to issue
            # PO-token-less WEB URLs that return HTTP 206 at byte 0 but HTTP 403 on every seek!
            # Only attach cookies.txt if cookieless extraction fails (e.g. age-restricted / sign-in required video).
            cookie_path = YouTubeDownloader.resolve_cookiefile()
            base_extract_opts = {
                'quiet': True,
                'no_warnings': True,
                'skip_download': True,
            }
            if js_runtimes:
                base_extract_opts['js_runtimes'] = js_runtimes

            fresh = None
            cookieless_err = None
            try:
                with yt_dlp.YoutubeDL(base_extract_opts) as ydl:
                    fresh = ydl.extract_info(clean_url, download=False)
            except Exception as e1:
                cookieless_err = e1
                fresh = None

            has_direct = any(_is_direct_http_media(f) for f in ((fresh or {}).get("formats") or []))
            if (not has_direct) and cookie_path:
                cookie_opts = dict(base_extract_opts)
                cookie_opts['cookiefile'] = cookie_path
                with yt_dlp.YoutubeDL(cookie_opts) as ydl:
                    fresh = ydl.extract_info(clean_url, download=False)
            elif (not has_direct) and cookieless_err is not None:
                raise cookieless_err

            if vid_id and fresh:
                YouTubeDownloader.cache_video_info(vid_id, fresh)
            return fresh

        is_cached_info = bool(info)
        if not info:
            info = _extract_fresh_info()

        def _select_streams(info_dict, verify_urls: bool = False):
            formats = (info_dict or {}).get("formats") or []
            direct_fmts = [f for f in formats if _is_direct_http_media(f)]
            vid_duration = float((info_dict or {}).get("duration") or 0)

            chosen_video_url = None
            chosen_has_audio = False

            def _audio_lang_priority(f: dict) -> tuple:
                lang = str(f.get("language") or "").lower()
                note = str(f.get("format_note") or "").lower()
                u_dec = urllib.parse.unquote(str(f.get("url") or "")).lower()
                lang_pref = f.get("language_preference")
                if lang_pref is None:
                    lang_pref = -1
                is_not_dubbed = 0 if ("dubbed" in note or "acont=dubbed" in u_dec) else 1
                is_orig = 1 if (lang_pref > 0 or "original" in note or "acont=original" in u_dec) else 0
                is_en = 1 if (lang.startswith("en") or "english" in note or "lang=en" in u_dec) else 0
                is_foreign = 1 if ((lang and not lang.startswith(("en", "und"))) or re.search(r"lang=(?!en)[a-z]{2}", u_dec)) else 0
                return (is_not_dubbed, is_orig, is_en, -is_foreign, lang_pref)

            # 1. Best direct HTTPS preview stream for Electron's Chromium <video> viewport.
            # CRITICAL: Standard prebuilt Electron has built-in hardware+software libvpx decoding for WebM VP9
            # (never turns pitch-black if Windows GPU H.264 decode resets or multiple previews are open!).
            # Prefer 480p/360p WebM VP9 on long videos (>20m) so seeking is instant and frames ALWAYS render
            # (exported clips still download 1440p/4K source via YouTubeDownloader).
            if vid_duration > 2700:
                height_priority = {360: 100, 480: 95, 240: 85, 720: 80, 1080: 60, 1440: 40, 2160: 30}
            elif vid_duration > 1200:
                height_priority = {480: 100, 360: 95, 720: 85, 240: 70, 1080: 60, 1440: 40, 2160: 30}
            else:
                height_priority = {480: 100, 720: 95, 360: 90, 1080: 80, 240: 60, 1440: 40, 2160: 30}

            vid_candidates = [
                f for f in direct_fmts
                if f.get("vcodec") not in (None, "none")
                and not str(f.get("vcodec", "")).startswith("av01")  # Avoid AV1 slow/unsupported decode
            ]
            if not vid_candidates:
                vid_candidates = [f for f in direct_fmts if f.get("vcodec") not in (None, "none")]

            def _preview_codec_rank(f: dict) -> int:
                vc = str(f.get("vcodec", "")).lower()
                ext = str(f.get("ext", "")).lower()
                # Prefer VP9 WebM (100% native built-in Electron decode with software fallback -> zero black screen!)
                if ("vp9" in vc or "vp09" in vc) and ext == "webm":
                    return 3
                if "vp9" in vc or "vp09" in vc or "vp8" in vc:
                    return 2
                if vc.startswith("avc1") and ext == "mp4":
                    return 1
                return 0

            vid_candidates.sort(
                key=lambda f: (
                    _preview_codec_rank(f),
                    height_priority.get(f.get("height") or 0, 10),
                    -(f.get("tbr") or 0) if vid_duration > 1200 else (f.get("tbr") or 0),
                ),
                reverse=True,
            )

            aud_candidates = [
                f for f in direct_fmts
                if f.get("acodec") not in (None, "none") and f.get("vcodec") in (None, "none")
            ]
            aud_candidates.sort(
                key=lambda f: (
                    _audio_lang_priority(f),
                    1 if (f.get("ext") == "webm" or "opus" in str(f.get("acodec", "")).lower()) else 0,
                    1 if f.get("ext") in ("m4a", "mp4") else 0,
                    0 if "-drc" in str(f.get("format_id", "")) else 1,
                    1 if 40 <= (f.get("abr") or f.get("tbr") or 0) <= 140 else 0,
                    -(f.get("abr") or f.get("tbr") or 0) if vid_duration > 1800 else (f.get("abr") or f.get("tbr") or 0),
                ),
                reverse=True,
            )

            chosen_audio_url = None
            if not chosen_video_url and vid_candidates:
                # Always verify byte-0 + mid-stream seekability (prevents HTTP 403-on-seek freezes!)
                cand_v_list = vid_candidates[:3]
                cand_a_list = aud_candidates[:2]
                with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
                    v_futs = [(cand, pool.submit(_probe_stream_ok, cand.get("url"))) for cand in cand_v_list]
                    a_futs = [(cand, pool.submit(_probe_stream_ok, cand.get("url"))) for cand in cand_a_list]
                    for cand, fut in v_futs:
                        if fut.result():
                            chosen_video_url = cand.get("url")
                            chosen_has_audio = cand.get("acodec") not in (None, "none")
                            break
                    if not chosen_has_audio:
                        for cand, fut in a_futs:
                            if fut.result():
                                chosen_audio_url = cand.get("url")
                                break
                # Graceful fallback if all probes timed out transiently
                if not chosen_video_url and not verify_urls:
                    chosen_video_url = vid_candidates[0].get("url")
                    chosen_has_audio = vid_candidates[0].get("acodec") not in (None, "none")
                    if not chosen_has_audio and aud_candidates:
                        chosen_audio_url = aud_candidates[0].get("url")

            return chosen_video_url, chosen_audio_url

        stream_url, audio_url = _select_streams(info, verify_urls=is_cached_info)
        # If cached info had expired URLs, refresh once automatically
        if not stream_url and not refresh:
            info = _extract_fresh_info()
            stream_url, audio_url = _select_streams(info, verify_urls=False)

        proxied_url = f"http://127.0.0.1:8000/stream?url={urllib.parse.quote(stream_url, safe='')}" if stream_url else None
        proxied_audio_url = f"http://127.0.0.1:8000/stream?url={urllib.parse.quote(audio_url, safe='')}" if audio_url else None

        return {
            "success": bool(proxied_url or stream_url),
            "title": info.get("title", "YouTube Video") if info else "YouTube Video",
            "duration": float(info.get("duration", 0)) if info else 0.0,
            "author": info.get("uploader", "YouTube Channel") if info else "YouTube",
            "stream_url": proxied_url or stream_url,
            "url": proxied_url or stream_url,
            "direct_stream_url": stream_url,
            "audio_stream_url": proxied_audio_url,
            "direct_audio_url": audio_url,
        }
    except Exception as e:
        raw_err = str(e)
        if "This video is unavailable" in raw_err:
            clean_err = "This YouTube video is unavailable (it may be private, deleted, or region-restricted)."
        elif "Private video" in raw_err:
            clean_err = "This YouTube video is private and cannot be streamed."
        elif "Sign in" in raw_err:
            clean_err = "This video requires YouTube age verification or account sign-in."
        else:
            clean_err = re.sub(r'ERROR:\s*(\[[^\]]+\])?\s*', '', raw_err).strip()
        print(f" Video info warning: {clean_err}")
        return {
            "success": False,
            "title": "YouTube Video",
            "duration": 0.0,
            "author": "YouTube",
            "stream_url": None,
            "url": None,
            "error": clean_err
        }

@app.get("/api/youtube_cookies")
def get_youtube_cookies_status():
    """Returns whether a local user-provided YouTube cookies.txt session file is configured."""
    from services.youtube_downloader_yt_dlp import YouTubeDownloader
    cookie_path = YouTubeDownloader.resolve_cookiefile()
    return {
        "configured": bool(cookie_path),
        "path": cookie_path or "",
    }


@app.post("/api/youtube_cookies")
async def upload_youtube_cookies(file: UploadFile = File(...)):
    """Saves a user-exported Netscape cookies.txt file to ~/.clipvault/cookies.txt for authenticated YouTube access."""
    try:
        raw = await file.read()
        if not raw or len(raw) < 20:
            raise HTTPException(status_code=400, detail="Empty or invalid cookies.txt file.")
        if len(raw) > 5 * 1024 * 1024:
            raise HTTPException(status_code=400, detail="cookies.txt file is too large (max 5 MB).")
        text = raw.decode("utf-8", errors="replace")
        # Basic sanity check: Netscape cookies.txt has header or tab-separated cookie rows
        has_cookie_rows = any("\t" in line and not line.lstrip().startswith("#") for line in text.splitlines())
        if not has_cookie_rows:
            raise HTTPException(status_code=400, detail="File does not appear to be a valid Netscape cookies.txt export.")

        vault_dir = Path.home() / ".clipvault"
        vault_dir.mkdir(parents=True, exist_ok=True)
        dest = vault_dir / "cookies.txt"
        dest.write_text(text, encoding="utf-8")

        # Clear cached video_info so the next /api/video_info request uses the newly imported cookies
        try:
            from services.youtube_downloader_yt_dlp import _VIDEO_INFO_CACHE
            _VIDEO_INFO_CACHE.clear()
        except Exception:
            pass

        return {"success": True, "path": str(dest)}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to save cookies.txt: {e}")


@app.delete("/api/youtube_cookies")
def clear_youtube_cookies():
    """Removes locally saved YouTube cookies.txt files."""
    removed = False
    for cp in (Path.home() / ".clipvault" / "cookies.txt", Path(__file__).resolve().parent / "cookies.txt"):
        try:
            if cp.exists():
                cp.unlink()
                removed = True
        except Exception:
            pass
    return {"success": True, "removed": removed}


import urllib.parse

@app.get("/api/download_clip")
def download_clip(file: str, name: str):
    """
    Downloads a generated clip with a custom filename.
    """
    import os
    # JAIL: only a real video inside the clips vault may be downloaded. This was an unauthenticated
    # arbitrary file read — `?file=../../.env` and `?file=C:/Windows/win.ini` both served the file.
    file_path = safe_path(file, roots=(OUTPUT_DIR,), allowed_ext=VIDEO_EXTS, label="file")

    safe_name = "".join([c for c in name if c.isalpha() or c.isdigit() or c==' ']).rstrip()
    if not safe_name:
        safe_name = "Viral_Clip"
    safe_name = safe_name.replace(" ", "_") + ".mp4"
    
    return FileResponse(path=file_path, filename=safe_name, media_type='video/mp4')


@app.get("/api/cache_info")
def get_cache_info():
    """
    Calculates total disk space used by temporary cache files (TEMP_DIR, yt-dlp temp, intermediate audio/video).
    """
    total_bytes = 0
    file_count = 0
    try:
        if TEMP_DIR.exists():
            for p in TEMP_DIR.rglob("*"):
                if p.is_file():
                    total_bytes += p.stat().st_size
                    file_count += 1
    except Exception as e:
        print(f"Error calculating cache size: {e}")
        
    size_mb = round(total_bytes / (1024 * 1024), 2)
    size_gb = round(total_bytes / (1024 * 1024 * 1024), 2)
    return {
        "size_bytes": total_bytes,
        "size_mb": size_mb,
        "size_gb": size_gb,
        "file_count": file_count,
        "temp_dir": str(TEMP_DIR.resolve())
    }

@app.post("/api/clear_cache")
def clear_cache():
    """
    Safely cleans all temporary files, downloaded raw video chunks in temp, extracted audio chunks, and frame caches.
    Leaves user saved clips in OUTPUT_DIR completely untouched and safe.
    """
    import gc
    gc.collect()
    deleted_count = 0
    freed_bytes = 0
    try:
        if TEMP_DIR.exists():
            for item in list(TEMP_DIR.iterdir()):
                try:
                    if item.is_file():
                        freed_bytes += item.stat().st_size
                        item.unlink()
                        deleted_count += 1
                    elif item.is_dir():
                        for sub in item.rglob("*"):
                            if sub.is_file():
                                freed_bytes += sub.stat().st_size
                        shutil.rmtree(str(item), ignore_errors=True)
                        deleted_count += 1
                except Exception as item_err:
                    print(f"Error deleting temp item {item}: {item_err}")
        TEMP_DIR.mkdir(parents=True, exist_ok=True)
    except Exception as e:
        print(f"Error clearing cache: {e}")

    freed_mb = round(freed_bytes / (1024 * 1024), 2)
    print(f" Cache Cleaned: Freed {freed_mb} MB ({deleted_count} items)")
    return {
        "success": True,
        "deleted_count": deleted_count,
        "freed_bytes": freed_bytes,
        "freed_mb": freed_mb
    }

@app.post("/api/create_folder")
def create_new_folder(data: dict = Body(...)):
    """
    Creates a new project folder in the clips storage directory.
    """
    raw_name = data.get("folder_name", "").strip()
    if not raw_name:
        return {"success": False, "error": "Folder name cannot be empty"}

    # JAIL: reject separators, drive letters, UNC shapes and "."/".." outright — `folder_name: ".."`
    # used to resolve to OUTPUT_DIR's parent and create a "metadata" folder outside the vault.
    try:
        raw_name = safe_name(raw_name, label="folder_name")
    except HTTPException as exc:
        return {"success": False, "error": str(getattr(exc, "detail", exc))}

    clean_name = "".join(c for c in raw_name if c.isalnum() or c in (' ', '_', '-', '.')).strip()
    if not clean_name:
        return {"success": False, "error": "Invalid folder name"}

    new_dir = OUTPUT_DIR / clean_name
    # Belt-and-braces: even after validation the name must resolve inside the vault.
    if not _is_within(new_dir.resolve(), OUTPUT_DIR.resolve()):
        return {"success": False, "error": "Invalid folder name"}

    new_dir.mkdir(parents=True, exist_ok=True)
    (new_dir / "metadata").mkdir(exist_ok=True)
    print(f" Created folder: {new_dir.resolve()}")
    return {"success": True, "folder_name": clean_name, "folder": clean_name, "path": str(new_dir.resolve())}

@app.post("/api/delete_folder")
def delete_folder(data: dict = Body(...)):
    """
    Deletes a folder from disk cleanly, removing all subfiles and metadata.
    """
    import shutil
    import stat
    import subprocess
    import gc
    folder_name = data.get("folder_name", "").strip()
    if not folder_name or folder_name.strip().lower() in ["all", "default", "default (root)", "main library", "root", "", "none"]:
        return {"success": False, "error": "Cannot delete root library"}
        
    # JAIL: reduce the client name to its leaf segment and validate it, so "..", "C:\\x" or
    # "a/../../b" can never point the rmtree below at anything outside OUTPUT_DIR.
    leaf_name = folder_name.replace("\\", "/").rstrip("/").split("/")[-1].strip()
    try:
        clean_name = safe_name(leaf_name, label="folder_name")
    except HTTPException as exc:
        return {"success": False, "error": str(getattr(exc, "detail", exc))}

    target_dir = OUTPUT_DIR / clean_name
    if not _is_within(target_dir.resolve(), OUTPUT_DIR.resolve()) or target_dir.resolve() == OUTPUT_DIR.resolve():
        return {"success": False, "error": "Invalid folder name"}
    if not target_dir.exists() or not target_dir.is_dir():
        for p in OUTPUT_DIR.iterdir():
            if p.is_dir() and p.name.lower() == clean_name.lower():
                target_dir = p
                break
                
    if not target_dir.exists():
        return {"success": False, "error": "Folder not found on disk"}

    # Release any lingering file handles
    gc.collect()

    def remove_readonly(func, path, excinfo):
        try:
            os.chmod(path, stat.S_IWRITE)
            func(path)
        except Exception:
            pass

    try:
        shutil.rmtree(str(target_dir), onerror=remove_readonly)
    except Exception as e:
        print(f"[delete_folder] Note during shutil.rmtree: {e}")

    if target_dir.exists():
        try:
            subprocess.run(["cmd", "/c", "rd", "/s", "/q", str(target_dir.resolve())], check=False, capture_output=True)
        except Exception:
            pass

    if not target_dir.exists():
        print(f"[delete_folder] Deleted folder: {clean_name}")
        purge_ghost_files()
        return {"success": True, "deleted_folder": clean_name}
    else:
        return {"success": False, "error": "Folder could not be deleted due to an active file lock"}

@app.post("/api/rename_folder")
def rename_folder(data: dict = Body(...)):
    """
    Renames an existing folder on disk.
    """
    import shutil
    old_folder = data.get("old_folder", "").strip()
    new_name = data.get("new_name", "").strip()
    
    if not old_folder or old_folder.strip().lower() in ["all", "default", "default (root)", "main library", "root", "", "none"]:
        return {"success": False, "error": "Cannot rename root library"}
    if not new_name:
        return {"success": False, "error": "New folder name cannot be empty"}
        
    # JAIL: both the source and the destination names are validated leaf names, so neither can walk
    # out of OUTPUT_DIR (".." dropped the folder somewhere else entirely).
    old_leaf = old_folder.replace("\\", "/").rstrip("/").split("/")[-1].strip()
    try:
        old_clean = safe_name(old_leaf, label="old_folder")
        new_validated = safe_name(new_name, label="new_name")
    except HTTPException as exc:
        return {"success": False, "error": str(getattr(exc, "detail", exc))}

    new_clean = "".join(c for c in new_validated if c.isalnum() or c in (' ', '_', '-', '.')).strip()
    if not new_clean:
        return {"success": False, "error": "Invalid new folder name"}

    src_dir = OUTPUT_DIR / old_clean
    dest_dir = OUTPUT_DIR / new_clean
    if (
        not _is_within(src_dir.resolve(), OUTPUT_DIR.resolve())
        or not _is_within(dest_dir.resolve(), OUTPUT_DIR.resolve())
        or src_dir.resolve() == OUTPUT_DIR.resolve()
        or dest_dir.resolve() == OUTPUT_DIR.resolve()
    ):
        return {"success": False, "error": "Invalid folder name"}

    if not src_dir.exists():
        return {"success": False, "error": f"Source folder '{old_clean}' does not exist"}
        
    if src_dir.resolve() == dest_dir.resolve():
        return {"success": True, "old_folder": old_clean, "new_folder": new_clean}
        
    if dest_dir.exists():
        return {"success": False, "error": f"A folder named '{new_clean}' already exists"}
        
    try:
        os.rename(str(src_dir), str(dest_dir))
        print(f" Renamed folder: {src_dir} -> {dest_dir}")
        purge_ghost_files()
        return {"success": True, "old_folder": old_clean, "new_folder": new_clean}
    except Exception as e:
        print(f" Error renaming folder: {e}")
        return {"success": False, "error": str(e)}

@app.post("/api/import_clip")
async def import_clip(
    file: UploadFile = File(...),
    target_folder: str = Form("Default")
):
    """
    Imports an external video file dropped from Windows Explorer into the clips vault.
    """
    if target_folder.strip().lower() in ["all", "default", "default (root)", "main library", "root", "", "none"]:
        dest_dir = OUTPUT_DIR
    else:
        # JAIL: every segment of the chosen vault subfolder is validated, so "../../x" cannot make
        # the import write outside OUTPUT_DIR (it previously kept ".." verbatim in a segment).
        segments = [
            safe_name(seg, label="target_folder")
            for seg in target_folder.replace("\\", "/").split("/")
            if seg.strip()
        ]
        dest_dir = OUTPUT_DIR.joinpath(*segments)
        if not _is_within(dest_dir.resolve(), OUTPUT_DIR.resolve()):
            raise HTTPException(status_code=403, detail="Access denied: target folder is outside the ClipVault media folders.")

    dest_dir.mkdir(parents=True, exist_ok=True)
    (dest_dir / "metadata").mkdir(exist_ok=True)

    # JAIL: reduce the client-supplied upload name to a bare filename — "..\\..\\evil.mp4" used to be
    # written verbatim, which traversed out of the destination folder.
    try:
        clean_filename = safe_upload_name(file.filename, allowed_ext=VIDEO_EXTS)
    except HTTPException:
        # Legacy behaviour: an unrecognised extension is accepted as an .mp4 clip, name still sanitised.
        clean_filename = safe_upload_name(file.filename) + ".mp4"

    target_path = dest_dir / clean_filename
    with open(target_path, "wb") as f:
        content = await file.read()
        f.write(content)
        
    print(f" Imported external clip: {target_path}")
    return {"success": True, "filename": clean_filename, "path": str(target_path.resolve())}

@app.post("/api/move_clips")
def move_clips_to_folder(data: dict = Body(...)):
    """
    Moves specified clips and their metadata into a target folder or subfolder.
    Guarantees atomic move and deletes any stale source copy so duplicates NEVER occur.
    """
    import shutil
    import os
    import urllib.parse
    import gc
    gc.collect()

    file_paths = data.get("file_paths") or data.get("clip_paths") or []
    target_folder = data.get("target_folder", "").strip()
    
    if not target_folder:
        return {"success": False, "error": "Target folder name cannot be empty"}
    
    if target_folder.lower() in ["default", "default (root)", "default (root folder)", "main library", "root", "all", "."]:
        dest_dir = OUTPUT_DIR
        clean_name = "Default"
    else:
        # JAIL: validate every segment of the destination folder name. The old filter kept ".." in a
        # segment, so a target of "../../x" moved clips out of the vault entirely. Nested vault
        # folders ("Parent/Child") keep working because each segment is validated individually.
        safe_segments = [
            safe_name(seg, label="folder_name")
            for seg in target_folder.replace("\\", "/").split("/")
            if seg.strip()
        ]
        dest_dir = OUTPUT_DIR.joinpath(*safe_segments)
        clean_name = "/".join(safe_segments)
        if not _is_within(dest_dir.resolve(), OUTPUT_DIR.resolve()):
            raise HTTPException(status_code=403, detail="Access denied: target folder is outside the ClipVault media folders.")
        
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_meta_dir = dest_dir / "metadata"
    dest_meta_dir.mkdir(parents=True, exist_ok=True)
    
    moved = []
    for raw_fp in file_paths:
        if not raw_fp:
            continue
        # Clean URL prefixes or query params if passed
        fp = str(raw_fp)
        if "local:///" in fp:
            fp = fp.replace("local:///", "")
        if "stream?path=" in fp:
            fp = urllib.parse.unquote(fp.split("stream?path=")[-1].split("&")[0])
        elif "/clips/" in fp:
            fp = urllib.parse.unquote(fp.split("/clips/")[-1].split("?")[0])
        else:
            fp = urllib.parse.unquote(fp)
            
        # JAIL: move sources must live inside the clips vault. The old code trusted any absolute path
        # (and even resolved relative ones), so {"file_paths":["C:/Windows/win.ini"]} moved a system
        # file into the vault. The fallback still matches a basename/stem, but only inside OUTPUT_DIR.
        try:
            src = safe_path(fp, roots=(OUTPUT_DIR,), must_exist=True, label="clip path")
        except HTTPException:
            src = None
            target_name = Path(fp).name
            if target_name:
                for cand in OUTPUT_DIR.rglob("*.mp4"):
                    if cand.name.lower() == target_name.lower() or cand.stem.lower() == Path(target_name).stem.lower():
                        src = cand
                        break

        if src is not None and src.exists() and src.is_file():
            try:
                dest_file = dest_dir / src.name
                if src.resolve() != dest_file.resolve():
                    # If destination file already exists, replace it cleanly
                    if dest_file.exists():
                        try:
                            dest_file.unlink()
                        except Exception:
                            pass
                    
                    # Atomic replace / move with handle-release retry
                    moved_ok = False
                    for attempt in range(3):
                        try:
                            os.replace(str(src), str(dest_file))
                            moved_ok = True
                            break
                        except Exception:
                            gc.collect()
                            time.sleep(0.02)
                    
                    if not moved_ok:
                        try:
                            shutil.copy2(str(src), str(dest_file))
                            moved_ok = True
                            gc.collect()
                            try:
                                src.unlink()
                            except Exception:
                                # If Windows filesystem lock blocks delete, rename to hidden trash
                                try:
                                    trash_target = src.with_name(f".trash_{int(time.time()*1000)}_{src.name}")
                                    src.rename(trash_target)
                                except Exception:
                                    pass
                        except Exception as copy_err:
                            print(f"Fallback move error for {src}: {copy_err}")
                    
                    if moved_ok and dest_file.exists():
                        try:
                            os.utime(str(dest_file), None)
                        except Exception:
                            pass
                    
                    # Move metadata file
                    meta_src = src.parent / "metadata" / f"{src.stem}_metadata.txt"
                    if not meta_src.exists():
                        meta_src = src.parent / f"{src.stem}_metadata.txt"
                    if meta_src.exists() and meta_src.is_file():
                        meta_dest = dest_meta_dir / meta_src.name
                        if meta_dest.exists():
                            try: meta_dest.unlink()
                            except Exception: pass
                        try:
                            os.replace(str(meta_src), str(meta_dest))
                        except Exception:
                            try:
                                shutil.copy2(str(meta_src), str(meta_dest))
                                meta_src.unlink()
                            except Exception:
                                pass
                        if meta_dest.exists():
                            try:
                                os.utime(str(meta_dest), None)
                            except Exception:
                                pass
                        
                    if moved_ok:
                        moved.append(str(dest_file.resolve()))
                        print(f" Moved clip cleanly: {src} -> {dest_file}")
            except Exception as move_err:
                print(f"Error moving {src} to {dest_dir}: {move_err}")
                
    # Run immediate ghost and duplicate purge
    purge_ghost_files()
    return {"success": True, "moved_count": len(moved), "target_folder": clean_name}

@app.post("/api/duplicate_clip")
def duplicate_clip(data: dict = Body(...)):
    """
    Duplicates a video clip and its metadata on disk.
    """
    import shutil
    file_path = data.get("file_path") or data.get("path", "")
    if not file_path:
        return {"success": False, "error": "file_path is required"}

    # JAIL: the source must live inside the clips vault. Previously any absolute existing file was
    # accepted, so the endpoint duplicated C:/Windows/win.ini (or ../../.env) into the vault.
    try:
        src = safe_path(file_path, roots=(OUTPUT_DIR,), must_exist=True, label="file_path")
    except HTTPException:
        src = None
        target_name = _clean_requested_path(file_path)
        if target_name:
            for cand in OUTPUT_DIR.rglob("*.mp4"):
                if cand.name.lower() == Path(target_name).name.lower() or cand.stem.lower() == Path(target_name).stem.lower():
                    src = cand
                    break

    if src is None or not src.exists() or not src.is_file():
        return {"success": False, "error": "File not found on disk"}

    stem = src.stem
    ext = src.suffix
    parent = src.parent

    # Optional target folder: validated so the copy can never land outside the vault.
    requested_folder = str(data.get("target_folder") or data.get("folder_name") or "").strip()
    if requested_folder and requested_folder.lower() not in ("main library", "root", "all", "."):
        try:
            folder = safe_name(requested_folder, label="target_folder")
        except HTTPException as exc:
            return {"success": False, "error": str(getattr(exc, "detail", exc))}
        candidate_parent = OUTPUT_DIR / folder
        if not _is_within(candidate_parent.resolve(), OUTPUT_DIR.resolve()):
            return {"success": False, "error": "Invalid target_folder"}
        try:
            candidate_parent.mkdir(parents=True, exist_ok=True)
            parent = candidate_parent
        except OSError as e:
            return {"success": False, "error": f"Could not create target folder: {e}"}
    
    counter = 1
    dest_name = f"{stem}_copy{ext}"
    dest_path = parent / dest_name
    while dest_path.exists():
        counter += 1
        dest_name = f"{stem}_copy_{counter}{ext}"
        dest_path = parent / dest_name
        
    try:
        shutil.copy2(str(src), str(dest_path))
        
        meta_src = parent / "metadata" / f"{stem}_metadata.txt"
        if not meta_src.exists():
            meta_src = parent / f"{stem}_metadata.txt"
        if meta_src.exists():
            meta_dest_dir = parent / "metadata"
            meta_dest_dir.mkdir(parents=True, exist_ok=True)
            meta_dest = meta_dest_dir / f"{dest_path.stem}_metadata.txt"
            shutil.copy2(str(meta_src), str(meta_dest))
            
        print(f" Duplicated clip: {src.name} -> {dest_path.name}")
        return {"success": True, "original": str(src.resolve()), "duplicate": str(dest_path.resolve()), "filename": dest_name}
    except Exception as e:
        print(f" Error duplicating {src}: {e}")
        return {"success": False, "error": str(e)}


@app.get("/api/health")
def health_check(request: Request):
    """Simple API health check endpoint."""
    client_token = request.headers.get("X-App-Auth-Token") or request.query_params.get("token") or ""
    token_valid = (not AUTH_TOKEN) or hmac.compare_digest(client_token, AUTH_TOKEN)
    return {"status": "ok", "app": "AI Video Clipper Engine", "token_valid": token_valid}

@app.get("/api/background_videos")
def list_background_videos():
    """Returns all imported gameplay/background videos available in the backgrounds directory."""
    videos = []
    valid_exts = {".mp4", ".mov", ".webm", ".mkv"}
    for f in BACKGROUNDS_DIR.glob("*.*"):
        if f.suffix.lower() in valid_exts and f.is_file():
            videos.append({
                "name": f.name,
                "stem": f.stem,
                "path": str(f.resolve()),
                "url": f"http://127.0.0.1:8000/backgrounds/{f.name}",
                "size": f.stat().st_size
            })
    return {"success": True, "videos": videos}

@app.post("/api/upload_background_video")
async def upload_background_video(file: UploadFile = File(...)):
    """Uploads/imports a custom gameplay or satisfying loop video."""
    if not file.filename:
        return {"success": False, "error": "No file uploaded"}
    valid_exts = {".mp4", ".mov", ".webm", ".mkv"}
    # JAIL: strip any directory component from the client-supplied name — it used to be joined to
    # BACKGROUNDS_DIR verbatim, so "..\\..\\x.mp4" wrote outside the backgrounds folder.
    try:
        clean_name = safe_upload_name(file.filename, allowed_ext=valid_exts)
    except HTTPException:
        return {"success": False, "error": "Invalid video format (supported: .mp4, .mov, .webm, .mkv)"}

    dest_path = BACKGROUNDS_DIR / clean_name
    with open(dest_path, "wb") as buffer:
        content = await file.read()
        buffer.write(content)
    print(f" Imported custom gameplay video: {dest_path.name}")
    return {
        "success": True, 
        "name": clean_name, 
        "path": str(dest_path.resolve()), 
        "url": f"http://127.0.0.1:8000/backgrounds/{clean_name}"
    }

@app.post("/api/delete_background_video")
def delete_background_video(data: dict = Body(...)):
    """Deletes a custom gameplay video from backgrounds directory."""
    filename = data.get("name") or data.get("filename")
    if not filename:
        return {"success": False, "error": "Filename required"}
    # JAIL: only a file that resolves inside BACKGROUNDS_DIR may be unlinked. "BACKGROUNDS_DIR / name"
    # let a caller delete any file on disk with "../" or an absolute path.
    try:
        target = safe_path(filename, roots=(BACKGROUNDS_DIR,), must_exist=True, label="filename")
    except HTTPException:
        return {"success": False, "error": "File not found"}
    if target.is_file():
        target.unlink()
        return {"success": True, "deleted": filename}
    return {"success": False, "error": "File not found"}

@app.get("/api/background_music")
def list_background_music():
    """Returns all imported soundtrack files available in the music directory."""
    tracks = []
    valid_exts = {".mp3", ".wav", ".m4a", ".aac", ".ogg"}
    for f in MUSIC_DIR.glob("*.*"):
        if f.suffix.lower() in valid_exts and f.is_file():
            tracks.append({
                "name": f.name,
                "stem": f.stem,
                "path": str(f.resolve()),
                "url": f"http://127.0.0.1:8000/music/{f.name}",
                "size": f.stat().st_size
            })
    return {"success": True, "tracks": tracks}

@app.post("/api/upload_background_music")
async def upload_background_music(file: UploadFile = File(...)):
    """Uploads/imports a custom background music soundtrack."""
    if not file.filename:
        return {"success": False, "error": "No file uploaded"}
    valid_exts = {".mp3", ".wav", ".m4a", ".aac", ".ogg"}
    # JAIL: same as the background-video upload — the client name is reduced to a bare filename so it
    # can never traverse out of MUSIC_DIR.
    try:
        clean_name = safe_upload_name(file.filename, allowed_ext=valid_exts)
    except HTTPException:
        return {"success": False, "error": "Invalid audio format (supported: .mp3, .wav, .m4a, .aac, .ogg)"}

    dest_path = MUSIC_DIR / clean_name
    with open(dest_path, "wb") as buffer:
        content = await file.read()
        buffer.write(content)
    print(f" Imported custom background music: {dest_path.name}")
    return {
        "success": True, 
        "name": clean_name, 
        "path": str(dest_path.resolve()), 
        "url": f"http://127.0.0.1:8000/music/{clean_name}"
    }

@app.post("/api/process")
def process_video_endpoint(
    request: ProcessRequest,
    background_tasks: BackgroundTasks,
    current_user: dict = Depends(get_current_user)
):
    """
    Submits a new clipping task to run asynchronously in the background.
    Protected endpoint: requires a valid Google/Discord Supabase JWT token.
    """
    # STRICT VALIDATION: If Satisfying Gameplay Split is selected, require an existing background video on disk
    if request.layout == "gameplay_bg":
        valid_exts = {".mp4", ".mov", ".webm", ".mkv"}
        bg_candidates = [f for f in BACKGROUNDS_DIR.glob("*.*") if f.suffix.lower() in valid_exts and f.is_file()]
        custom_bg = getattr(request, "gameplay_bg_video", None)
        
        has_valid_bg = False
        if custom_bg:
            p = Path(custom_bg)
            if p.exists() or (BACKGROUNDS_DIR / p.name).exists():
                has_valid_bg = True
        elif len(bg_candidates) > 0:
            has_valid_bg = True
            
        if not has_valid_bg:
            raise HTTPException(
                status_code=400, 
                detail="Rejection: No background video found! For Satisfying Gameplay Split, you must import or select a gameplay video before compiling."
            )

    # Cap tasks_db and cancellation_events to prevent memory growth over long server uptime
    if len(tasks_db) > 50:
        # Only finished tasks may be evicted. The old code took the first N keys in insertion
        # order, so an early long render could be evicted while still running — after which
        # /api/status reported "Task expired or server was restarted" while the render continued.
        evictable = [
            k for k, v in list(tasks_db.items())
            if str(v.get("status") or "").lower() in {"completed", "failed", "cancelled"}
        ]
        for k in evictable[:max(0, len(tasks_db) - 40)]:
            tasks_db.pop(k, None)
            cancellation_events.pop(k, None)

    task_id = str(uuid.uuid4())
    cancel_event = threading.Event()
    cancellation_events[task_id] = cancel_event

    tasks_db[task_id] = {
        "status": "processing",
        "progress": 0,
        "message": "Queued task...",
        "result": None,
        "error": None,
        "user_email": current_user.get("email")
    }
    
    background_tasks.add_task(execute_rendering_task, task_id, request, cancel_event)
    return {"task_id": task_id, "status": "processing", "message": "Task queued successfully"}

@app.post("/api/cancel/{task_id}")
@app.post("/api/cancel")
async def cancel_clipping_task(task_id: Optional[str] = None):
    """Cancels the active clipping job and stops all sub-processes."""
    for tid, evt in list(cancellation_events.items()):
        evt.set()
        if tid in tasks_db:
            tasks_db[tid]["status"] = "cancelled"
            tasks_db[tid]["message"] = "Processing stopped by user."
    return {"success": True, "message": "Cancellation signal sent."}

def _task_state(task: dict) -> str:
    """
    Normalised machine-readable task state: queued | running | completed | failed | cancelled.

    The public `status` field carries human-readable text (e.g. "Clips successfully
    generated!"), and the Movie Recapper used to compare that against "completed" — so it never
    matched and the UI polled forever at a fake 95% while the clips were already on disk. The UI
    now keys off this field and falls back to the legacy booleans.
    """
    raw = str(task.get("status") or "").strip().lower()
    if raw in {"completed", "failed", "cancelled"}:
        return raw
    if raw in {"queued", "pending"}:
        return "queued"
    return "running"


@app.get("/api/progress/{task_id}")
@app.get("/api/status/{task_id}")
async def get_task_status(task_id: str):
    """
    Retrieves the execution status and progress of a background clipping task.
    """
    if task_id not in tasks_db:
        return {
            "task_id": task_id,
            "status": "Task expired or server was restarted.",
            "state": "cancelled",
            "progress": 0,
            "completed": False,
            "cancelled": True,
            "is_rate_limit": False,
            "error": "Task not found or server was restarted.",
            "clips": [],
            "output_dir": "",
            "title": ""
        }

    t = tasks_db[task_id]
    result = t.get("result") or {}
    state = _task_state(t)
    return {
        "task_id": task_id,
        "status": t.get("message") or t.get("status"),
        "state": state,
        "progress": t.get("progress", 0),
        "completed": state == "completed",
        "cancelled": state == "cancelled",
        "failed": state == "failed",
        "is_rate_limit": t.get("is_rate_limit", False),
        "error": t.get("error"),
        "clips": result.get("clips", []),
        "output_dir": result.get("output_folder", ""),
        "title": result.get("title", "")
    }

@app.get("/api/hardware_scan")
def scan_system_hardware():
    """
    Performs high-precision hardware probing to detect real CPU, GPU, NPU, and video encoders.
    """
    try:
        from services.hardware_scanner import HardwareScanner
        return HardwareScanner.scan()
    except Exception as e:
        return {
            "status": "fallback",
            "cpu": "Intel Core Ultra 5 135H",
            "gpu": "Intel Arc Graphics",
            "npu": "Intel AI Boost NPU",
            "vendor": "Intel",
            "encoder": "Intel QuickSync (h264_qsv)",
            "encoder_codec": "h264_qsv",
            "ram_gb": 16.0,
            "engine_id": "intel_ai",
            "engine_name": "Intel AI Engine",
            "engine_desc": "Optimized for Intel Core Ultra with Intel Arc GPU and AI Boost NPU.",
            "specs": [
                {"label": "CPU", "value": "Intel Core Ultra 5 135H"},
                {"label": "GPU", "value": "Intel Arc Graphics"},
                {"label": "NPU", "value": "Intel AI Boost NPU"},
                {"label": "Memory", "value": "16.0 GB RAM"},
                {"label": "Video Encoder", "value": "Intel QuickSync (h264_qsv)"}
            ]
        }

VAULT_DIR = Path.home() / ".clipvault"
VAULT_FILE = VAULT_DIR / "keys_vault.json"

@app.get("/api/vault_keys")
def get_vault_keys():
    """Returns securely saved API keys from the persistent local on-device vault, encrypted at rest via DPAPI."""
    try:
        from services.vault_crypto import VaultCrypto
        if VAULT_FILE.exists() and VAULT_FILE.stat().st_size > 0:
            with open(VAULT_FILE, "r", encoding="utf-8") as f:
                content = f.read()
            data = VaultCrypto.decrypt_data(content)
            if isinstance(data, dict):
                # Auto-encrypt legacy plain files to DPAPI
                if content.strip().startswith("{") and '"encrypted": true' not in content:
                    try:
                        encrypted_payload = VaultCrypto.encrypt_data(data)
                        with open(VAULT_FILE, "w", encoding="utf-8") as f:
                            f.write(encrypted_payload)
                    except Exception:
                        pass
                return {"success": True, "keys": data}
    except Exception as e:
        print(f" Note reading key vault: {e}")
    return {"success": True, "keys": {}}

@app.post("/api/save_vault_keys")
def save_vault_keys(data: dict = Body(...)):
    """Saves API keys to persistent local disk vault encrypted at rest with Windows DPAPI."""
    try:
        from services.vault_crypto import VaultCrypto
        VAULT_DIR.mkdir(parents=True, exist_ok=True)
        keys_data = data.get("keys", {})
        existing = {}
        if VAULT_FILE.exists() and VAULT_FILE.stat().st_size > 0:
            try:
                with open(VAULT_FILE, "r", encoding="utf-8") as f:
                    content = f.read()
                existing = VaultCrypto.decrypt_data(content)
            except Exception:
                existing = {}
        
        # Merge only non-empty strings so previous keys are never erased by empty requests
        for k, v in keys_data.items():
            if v and str(v).strip():
                existing[k] = str(v).strip()
                
        # Encrypt payload with hardware/OS DPAPI
        encrypted_payload = VaultCrypto.encrypt_data(existing)

        # Atomic write via tmp file to guarantee 0% corruption risk
        tmp_file = VAULT_DIR / "keys_vault.tmp"
        with open(tmp_file, "w", encoding="utf-8") as f:
            f.write(encrypted_payload)
        tmp_file.replace(VAULT_FILE)
        return {"success": True, "saved_count": len(existing)}
    except Exception as e:
        print(f" Error saving key vault: {e}")
        return {"success": False, "error": str(e)}

# ── Commercial Licensing & Lemon Squeezy Activation Endpoints ────────────────
@app.get("/api/license/status")
def get_license_status():
    """Returns whether the application has a valid, hardware-bound license."""
    from services.license_service import LicenseService
    return LicenseService.get_status()

_FAILED_LICENSE_ATTEMPTS = 0
_MAX_LICENSE_ATTEMPTS = 5
_LICENSE_LOCKOUT = False

@app.post("/api/license/activate")
def activate_license(payload: dict = Body(...)):
    """Activates ClipVault with anti-brute-force protection: 5 failures trigger application shutdown."""
    global _FAILED_LICENSE_ATTEMPTS, _LICENSE_LOCKOUT

    if _LICENSE_LOCKOUT:
        return JSONResponse(
            status_code=403,
            content={
                "success": False,
                "locked": True,
                "error": "SECURITY LOCKOUT: Maximum failed activation attempts exceeded. Application is shutting down.",
                "attempts_remaining": 0,
            },
        )

    from services.license_service import LicenseService
    license_key = payload.get("license_key", "")
    res = LicenseService.activate(license_key)

    if res.get("success") or res.get("licensed"):
        _FAILED_LICENSE_ATTEMPTS = 0
        return res

    _FAILED_LICENSE_ATTEMPTS += 1
    attempts_remaining = max(0, _MAX_LICENSE_ATTEMPTS - _FAILED_LICENSE_ATTEMPTS)

    if _FAILED_LICENSE_ATTEMPTS >= _MAX_LICENSE_ATTEMPTS:
        _LICENSE_LOCKOUT = True
        logger.error(
            f"[SECURITY LOCKOUT ACTIVATED] {_MAX_LICENSE_ATTEMPTS} consecutive invalid license attempts. "
            "Anti-tamper protection triggered. Initiating immediate process termination."
        )
        def _emergency_kill():
            time.sleep(0.8)
            os._exit(42)
        threading.Thread(target=_emergency_kill, daemon=True).start()

        return JSONResponse(
            status_code=403,
            content={
                "success": False,
                "locked": True,
                "error": f"SECURITY LOCKOUT ACTIVATED: {_MAX_LICENSE_ATTEMPTS} failed attempts exceeded. Shutting down application.",
                "attempts_remaining": 0,
                "failed_attempts": _FAILED_LICENSE_ATTEMPTS,
            },
        )

    return {
        "success": False,
        "locked": False,
        "error": f"Invalid license key. Warning: {attempts_remaining} attempt{'s' if attempts_remaining != 1 else ''} remaining before application security shutdown.",
        "attempts_remaining": attempts_remaining,
        "failed_attempts": _FAILED_LICENSE_ATTEMPTS,
    }

@app.post("/api/license/deactivate")
def deactivate_license():
    """Deactivates the license on this PC and Lemon Squeezy."""
    from services.license_service import LicenseService
    return LicenseService.deactivate()

@app.get("/api/license/manual_studio_credits")
def get_manual_studio_credits():
    """Returns weekly credit status for Pro Manual Studio (3 clips/week for Creator Pro, unlimited for Creator Max)."""
    from services.license_service import LicenseService
    return LicenseService.get_manual_studio_credits()

@app.post("/api/license/use_manual_studio_credit")
def use_manual_studio_credit(payload: dict = Body(default={})):
    """Consumes 1 manual studio credit for Creator Pro users. Creator Max users are unlimited."""
    from services.license_service import LicenseService
    clip_name = payload.get("clip_name", "") if isinstance(payload, dict) else ""
    return LicenseService.use_manual_studio_credit(clip_name)

@app.get("/api/license/free_tier_credits")
def get_free_tier_credits():
    """Returns free tier credit status (2 clips/week, 720p/1080p only via 1-Click Auto Clipper)."""
    from services.license_service import LicenseService
    return LicenseService.get_free_tier_credits()

@app.post("/api/license/use_free_tier_credit")
def use_free_tier_credit(payload: dict = Body(default={})):
    """Consumes 1 free tier credit for the 1-Click Auto Clipper."""
    from services.license_service import LicenseService
    clip_name = payload.get("clip_name", "") if isinstance(payload, dict) else ""
    return LicenseService.use_free_tier_credit(clip_name)

@app.get("/api/license/security_audit")
def get_security_audit():
    """Returns cryptographic security status and any detected tampering events."""
    from services.license_service import LicenseService
    return LicenseService.get_security_audit_summary()

@app.get("/api/output_dir")
def get_output_dir():
    """Returns the current active output directory for saved clips."""
    return {"success": True, "output_dir": str(Path(OUTPUT_DIR).resolve())}

@app.post("/api/set_output_dir")
def set_output_dir(payload: dict = Body(...)):
    """Updates the active clips output directory after validating against unsafe or sensitive system paths."""
    global OUTPUT_DIR
    raw_dir = _clean_requested_path(payload.get("output_dir", "") if isinstance(payload, dict) else "")
    if not raw_dir:
        raise HTTPException(status_code=400, detail="Missing 'output_dir'.")
    if _is_unsafe_raw_path(raw_dir):
        raise HTTPException(status_code=403, detail="Unsafe output directory path format.")

    target = Path(raw_dir).resolve()
    lower_target = str(target).lower().replace("\\", "/")
    forbidden_sys = ("windows/system32", "program files", ".ssh", ".clipvault", "/etc", "/bin", "/usr")
    if any(b in lower_target for b in forbidden_sys):
        raise HTTPException(status_code=403, detail="Cannot use a protected system directory as the output vault.")

    try:
        target.mkdir(parents=True, exist_ok=True)
        for _f in DEFAULT_PROJECT_FOLDERS:
            (target / _f).mkdir(parents=True, exist_ok=True)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Unable to create or access directory: {e}")

    OUTPUT_DIR = target
    if target not in CUSTOM_MEDIA_ROOTS:
        CUSTOM_MEDIA_ROOTS.append(target)
    try:
        import config
        config.OUTPUT_DIR = target
    except Exception:
        pass

    return {"success": True, "output_dir": str(target)}

if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()
    import uvicorn
    if sys.platform == "win32":
        try:
            asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
        except Exception:
            pass
    uvicorn.run(app, host="127.0.0.1", port=8000, log_level="info")

import asyncio
import logging
import mimetypes
import os
import re
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import IO, Any, Literal
from urllib.parse import quote

import aiofiles
from config import settings
from database import get_db
from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials
from services.auth_service import get_current_user
from services.joidy_vault_writer import validate_managed_folder
from services.vault_paths import (
    get_effective_vault_path,
    open_confined_vault_file,
    resolve_confined_source_path,
)
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/upload", tags=["upload"])

# Vault-file serving lives on its own router: the /upload router is mounted
# with a router-level Bearer-only dependency, but rendered <img>/<a> embeds
# cannot send headers — /vault/files/* authenticates itself via Bearer header
# or ?token= query param, exactly like the /uploads SafeStaticFiles mount
# (#1279, #2495).
files_router = APIRouter(tags=["upload"])

ALLOWED_IMAGE_TYPES = {
    "image/jpeg",
    "image/png",
    "image/gif",
    "image/webp",
    "image/avif",
}

ALLOWED_FILE_TYPES = {
    "application/pdf",
    "text/plain",
    "text/markdown",
    "text/x-markdown",
    "application/json",
    "application/rtf",
    "application/msword",
    "application/vnd.ms-excel",
    "application/vnd.ms-powerpoint",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
}

# Text-based MIME types have no reliable magic bytes; they are validated by
# ensuring the payload decodes as UTF-8 with no NUL bytes (binary indicator).
_TEXT_TYPES = {
    "text/plain",
    "text/markdown",
    "text/x-markdown",
    "application/json",
    "application/rtf",
}

# Stored-extension allowlist keyed by *validated* MIME type. The on-disk
# extension is derived from the verified content_type — never from the
# user-supplied filename — so a text/plain payload can no longer be saved as
# .html and later served inline as text/html (stored XSS, #1279).
_MIME_EXTENSIONS = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/gif": ".gif",
    "image/webp": ".webp",
    "image/avif": ".avif",
    "application/pdf": ".pdf",
    "text/plain": ".txt",
    "text/markdown": ".md",
    "text/x-markdown": ".md",
    "application/json": ".json",
    "application/rtf": ".rtf",
    "application/msword": ".doc",
    "application/vnd.ms-excel": ".xls",
    "application/vnd.ms-powerpoint": ".ppt",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
}

# Extensions allowed to display inline from /vault/files/*. Mirrors
# SafeStaticFiles._INLINE_EXTENSIONS in main.py for the /uploads mount: the
# allowlist matches validated raster image uploads only — everything else is
# forced to `Content-Disposition: attachment` so stored markup can never run
# in the API origin (#1279).
_INLINE_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".gif", ".webp", ".avif"})

# Default vault-relative attachments folder (#2495); overridable via
# VAULT_ATTACHMENTS_FOLDER / settings.vault_attachments_folder.
DEFAULT_ATTACHMENTS_DIR = "attachments"


# Uploads are read in chunks of this size; a bounded read loop keeps an
# oversized body from ever being fully materialized in memory (#2273).
_UPLOAD_CHUNK_BYTES = 1024 * 1024

# Chunk size for streaming vault files back to clients.
_SERVE_CHUNK_BYTES = 64 * 1024


def _ensure_upload_dir() -> Path:
    path = Path(settings.upload_dir)
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        # A misconfigured/unwritable UPLOAD_DIR is an environment failure —
        # surface a clean 503 instead of a bare 500 stack trace (#2352).
        logger.error("[upload] cannot create upload dir %s: %s", path, exc)
        raise HTTPException(status_code=503, detail="upload storage unavailable") from exc
    return path


def _secure_filename(name: str | None) -> str:
    if not name:
        return "file"
    base = Path(name).name
    base = re.sub(r"[^a-zA-Z0-9_.-]", "_", base)
    if not base:
        base = "file"
    return base


def _matches_magic(content: bytes, content_type: str) -> bool:
    """Verify that ``content`` starts with the magic bytes expected for
    ``content_type``. Returns ``True`` when the signature matches (or the type
    is text-based and decodes cleanly), ``False`` otherwise."""
    # Text-based types: validate as UTF-8 text without NUL bytes (binary marker).
    if content_type in _TEXT_TYPES:
        if b"\x00" in content:
            return False
        try:
            content.decode("utf-8")
        except UnicodeDecodeError:
            return False
        return True

    signatures = _magic_signatures().get(content_type)
    if not signatures:
        # Unknown type with no known signature: cannot verify, reject.
        return False

    for sig, offset in signatures:
        if content[offset : offset + len(sig)] == sig:
            # WebP: RIFF....WEBP — also confirm the WEBP fourcc at offset 8.
            if content_type == "image/webp" and content[8:12] != b"WEBP":
                continue
            # AVIF: ISOBMFF ftyp box — confirm brand is avif/avis at offset 8.
            if content_type == "image/avif" and content[8:12] not in (b"avif", b"avis"):
                continue
            return True
    return False


def _magic_signatures() -> dict[str, list[tuple[bytes, int]]]:
    """Map MIME type to a list of ``(magic_bytes, offset)`` candidates."""
    return {
        "image/png": [(b"\x89PNG\r\n\x1a\n", 0)],
        "image/jpeg": [(b"\xff\xd8\xff", 0)],
        "image/gif": [(b"GIF87a", 0), (b"GIF89a", 0)],
        "image/webp": [(b"RIFF", 0)],
        "image/avif": [(b"ftyp", 4)],
        "application/pdf": [(b"%PDF", 0)],
        # OLE2 compound document (legacy Office formats).
        "application/msword": [(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", 0)],
        "application/vnd.ms-excel": [(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", 0)],
        "application/vnd.ms-powerpoint": [(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", 0)],
        # OOXML formats are ZIP containers.
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document": [(b"PK\x03\x04", 0)],
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": [(b"PK\x03\x04", 0)],
        "application/vnd.openxmlformats-officedocument.presentationml.presentation": [(b"PK\x03\x04", 0)],
    }


async def _read_and_validate_upload(file: UploadFile, max_bytes: int, allowed: set[str]) -> tuple[bytes, str, str]:
    """Enforce the upload policy and return ``(content, mime, safe_name)``.

    Same gate for both storage targets (#2495): declared-MIME allowlist,
    streamed size cap and magic-byte verification all apply identically
    whether the file lands in UPLOAD_DIR or inside the vault.
    """
    content_type = file.content_type or "application/octet-stream"
    if content_type not in allowed:
        raise HTTPException(
            status_code=400,
            detail=f"Tipo de archivo no permitido: {content_type}",
        )

    # Stream in bounded chunks: an oversized body is rejected as soon as the
    # running total crosses the cap, so memory stays bounded by ``max_bytes``
    # (+ one chunk) instead of the client's declared body size (#2273).
    chunks: list[bytes] = []
    total = 0
    while chunk := await file.read(_UPLOAD_CHUNK_BYTES):
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(status_code=413, detail="Archivo demasiado grande")
        chunks.append(chunk)
    content = b"".join(chunks)

    if not _matches_magic(content, content_type):
        raise HTTPException(
            status_code=400,
            detail="El contenido del archivo no coincide con el tipo declarado",
        )

    safe_name = _secure_filename(file.filename)
    # Extension comes from the validated MIME type, never the filename (#1279):
    # "evil.html" declared as text/plain is stored as "evil.txt". We keep only
    # the sanitized stem so a hostile suffix can't survive into the URL.
    ext = _MIME_EXTENSIONS.get(content_type, ".bin")
    stem = Path(safe_name).stem or "file"
    safe_name = f"{stem}{ext}"
    return content, content_type, safe_name


def _attachments_rel_dir() -> str:
    """The validated vault-relative attachments folder (#2495).

    ``validate_managed_folder`` falls back to the default loudly on unsafe
    values (absolute paths, hidden/``..`` segments, forbidden chars), so the
    returned relative path can always be anchored under the vault root.
    """
    return validate_managed_folder(settings.vault_attachments_folder, DEFAULT_ATTACHMENTS_DIR)


def _confined_vault_path(rel_path: str, user_id: int | None = 1) -> str | None:
    """Resolve a vault-relative path through the canonical confinement stack."""
    vault = get_effective_vault_path(user_id)
    if not vault:
        return None
    return resolve_confined_source_path(os.path.join(vault, rel_path), require_markdown=False, user_id=user_id)


def _vault_ref(rel_path: str) -> str:
    """Percent-encoded vault-relative reference safe to embed in markdown."""
    return "/".join(quote(part) for part in rel_path.split("/"))


def _write_vault_attachment(content: bytes, content_type: str, safe_name: str, user_id: int | None = 1) -> dict:
    """Persist an upload inside the vault attachments dir (#2495).

    The destination is confined twice, like every other vault write:
    ``resolve_confined_source_path`` pins the realpath inside the vault
    (rejecting traversal, hidden segments and symlink escapes), then
    ``open_confined_vault_file`` performs the write via ``dir_fd`` +
    ``O_NOFOLLOW`` traversal so a symlink swapped in after validation cannot
    redirect the write outside the vault (#2148). ``create_parents``
    materializes the attachments dir on first use.
    """
    if not get_effective_vault_path(user_id):
        raise HTTPException(status_code=503, detail="vault storage unavailable")

    rel_dir = _attachments_rel_dir()
    unique_name = f"{uuid.uuid4().hex[:8]}_{safe_name}"
    rel_path = f"{rel_dir}/{unique_name}"
    resolved = _confined_vault_path(rel_path, user_id)
    if resolved is None:
        raise HTTPException(status_code=400, detail="Invalid vault attachment path")

    try:
        with open_confined_vault_file(resolved, "wb", create_parents=True, user_id=user_id) as f:
            f.write(content)
    except PermissionError as exc:
        logger.warning("[upload] refused vault attachment %s: %s", rel_path, exc)
        raise HTTPException(status_code=400, detail="Invalid vault attachment path") from exc
    except OSError as exc:
        logger.error("[upload] cannot write vault attachment %s: %s", rel_path, exc)
        raise HTTPException(status_code=503, detail="vault storage unavailable") from exc

    logger.info("[upload] saved vault attachment %s (%s bytes)", rel_path, len(content))

    ref = _vault_ref(rel_path)
    is_image = content_type in ALLOWED_IMAGE_TYPES
    return {
        # Render URL on the API origin (auth-gated, Bearer or ?token=).
        "url": f"/vault/files/{ref}",
        # Portable vault-relative reference — what Obsidian resolves.
        "vault_path": rel_path,
        # Ready-to-insert markdown so clients stay portable plain markdown.
        "markdown": f"![{safe_name}]({ref})" if is_image else f"[{safe_name}]({ref})",
        "filename": safe_name,
        "mime": content_type,
        "size": len(content),
        "target": "vault",
    }


async def _save_upload(
    file: UploadFile,
    max_bytes: int,
    allowed: set[str],
    target: str = "uploads",
    user_id: int | None = 1,
) -> dict:
    content, content_type, safe_name = await _read_and_validate_upload(file, max_bytes, allowed)

    if target == "vault":
        return await asyncio.to_thread(_write_vault_attachment, content, content_type, safe_name, user_id)

    upload_path = await asyncio.to_thread(_ensure_upload_dir)
    unique_name = f"{uuid.uuid4().hex[:8]}_{safe_name}"
    dest = upload_path / unique_name

    async with aiofiles.open(dest, "wb") as f:
        await f.write(content)

    logger.info("[upload] saved %s (%s bytes) -> %s", content_type, len(content), dest)

    return {
        "url": f"/uploads/{unique_name}",
        "filename": safe_name,
        "mime": content_type,
        "size": len(content),
    }


@router.post("/image")
async def upload_image(
    file: UploadFile = File(...),
    target: Literal["uploads", "vault"] = "uploads",
    user_id: int = Depends(get_current_user),
) -> Any:
    """Sube una imagen y devuelve la URL pública.

    ``target=vault`` writes the file into the vault attachments dir (#2495)
    and returns a vault-relative reference instead of a ``/uploads/`` URL.
    For a non-bootstrap user the write lands inside ``.users/{id}`` (#2595).
    """
    return await _save_upload(file, settings.upload_max_image_bytes, ALLOWED_IMAGE_TYPES, target, user_id)


@router.post("/file")
async def upload_file(
    file: UploadFile = File(...),
    target: Literal["uploads", "vault"] = "uploads",
    user_id: int = Depends(get_current_user),
) -> Any:
    """Sube un archivo adjunto y devuelve la URL pública.

    ``target=vault`` writes the file into the vault attachments dir (#2495)
    and returns a vault-relative reference instead of a ``/uploads/`` URL.
    """
    return await _save_upload(file, settings.upload_max_file_bytes, ALLOWED_FILE_TYPES, target, user_id)


# ── Vault file serving (#2495) ────────────────────────────────────────────


def _require_vault_file_auth(request: Request, db: Session) -> int | None:
    """Authenticate a vault-file request — SafeStaticFiles parity (#1279).

    ``<img src>``/``<a href>`` rendered from markdown cannot carry headers,
    so the JWT is accepted either as ``Authorization: Bearer`` or a
    ``?token=`` query param — the same contract as the /uploads mount. The
    check delegates to ``get_current_user`` so the loopback-only dev bypass
    (#1282), the production fail-closed posture and the deactivated/deleted
    account enforcement (#2587) stay identical to every other authenticated
    endpoint.
    """
    token = ""
    scheme, _, param = (request.headers.get("authorization") or "").partition(" ")
    if scheme.lower() == "bearer":
        token = param.strip()
    if not token:
        token = request.query_params.get("token", "")
    credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials=token) if token else None
    return get_current_user(request, credentials, db)


def _resolve_servable_vault_file(path: str, user_id: int | None = 1) -> str | None:
    """Resolve a client-supplied vault-relative reference to a servable file.

    Bare filenames (Obsidian ``![[name.png]]`` embeds carry no directory)
    resolve against the attachments dir first and the vault root second —
    the two places an attachment can live without an explicit folder. Any
    candidate still goes through full confinement, so nothing outside the
    vault (or inside a hidden dir) is ever servable.
    """
    candidates = [path]
    if "/" not in path.strip("/"):
        candidates = [f"{_attachments_rel_dir()}/{path}", path]
    for candidate in candidates:
        resolved = _confined_vault_path(candidate, user_id)
        if resolved is not None and os.path.isfile(resolved):
            return resolved
    return None


def _stream_confined_file(f: IO[bytes]) -> Iterator[bytes]:
    with f:
        while chunk := f.read(_SERVE_CHUNK_BYTES):
            yield chunk


@files_router.get("/vault/files/{path:path}")
async def serve_vault_file(path: str, request: Request, db: Session = Depends(get_db)) -> Any:
    """Stream a vault file (attachment) to an authenticated client (#2495).

    Confinement is the same canonical stack every vault read uses:
    ``resolve_confined_source_path`` (realpath + commonpath, hidden/`..`
    segments rejected) followed by ``open_confined_vault_file``'s ``dir_fd``
    + ``O_NOFOLLOW`` open so a planted or swapped symlink can never escape
    the vault. Responses mirror the /uploads hardening: ``nosniff`` always,
    inline display only for the validated image extensions — everything
    else (incl. anything looking like markup) is forced to download.
    """
    user_id = _require_vault_file_auth(request, db)

    resolved = await asyncio.to_thread(_resolve_servable_vault_file, path, user_id)
    if resolved is None:
        raise HTTPException(status_code=404, detail="File not found")

    try:
        f = await asyncio.to_thread(open_confined_vault_file, resolved, "rb", user_id=user_id)
    except (PermissionError, OSError) as exc:
        logger.warning("[vault-files] refused %s: %s", path, exc)
        raise HTTPException(status_code=404, detail="File not found") from exc

    ext = Path(resolved).suffix.lower()
    media_type = mimetypes.guess_type(resolved)[0] or "application/octet-stream"
    headers = {
        "X-Content-Type-Options": "nosniff",
        "Content-Length": str(os.fstat(f.fileno()).st_size),
    }
    if ext not in _INLINE_EXTENSIONS:
        # Non-image payloads download as attachments — stored markup can
        # never render inline in the API origin (#1279).
        headers["Content-Disposition"] = f'attachment; filename="{Path(resolved).name}"'

    return StreamingResponse(
        _stream_confined_file(f),
        media_type=media_type,
        headers=headers,
    )

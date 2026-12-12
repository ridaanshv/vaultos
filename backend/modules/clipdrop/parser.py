from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

_STANDALONE_OTP_RE = re.compile(r"^\s*(\d{4,8})\s*$")
_CONTEXTUAL_OTP_RE = re.compile(
    r"(?:otp|code|pin|passcode|verification|verify|token|auth|login|security|one[-\s]?time)"
    r"[^\d\n]{0,30}\b(\d{4,8})\b"
    r"|\b(\d{4,8})\b[^\n]{0,30}(?:is your|otp|code|pin|passcode|verification|token)",
    re.IGNORECASE,
)
_GENERIC_CODE_FALLBACK_RE = re.compile(r"\b(\d{5,8})\b")
_URL_EXTRACT_RE = re.compile(r"\bhttps?://[^\s<>\"'`]+", re.IGNORECASE)
_DANGEROUS_SCHEME_RE = re.compile(r"^\s*(javascript|vbscript|data|file|blob)\s*:", re.IGNORECASE)

DEFAULT_OTP_TTL_SECONDS = 900
MAX_CLIP_TTL_SECONDS = 7 * 24 * 3600


def extract_safe_url(text: str) -> str | None:
    if not isinstance(text, str):
        return None
    trimmed = text.strip()
    if _DANGEROUS_SCHEME_RE.match(trimmed):
        return None
    match = _URL_EXTRACT_RE.search(trimmed)
    if not match:
        return None
    raw_url = match.group(0).rstrip(".,;!?")
    while raw_url.endswith(")"):
        if raw_url.count(")") <= raw_url.count("("):
            break
        raw_url = raw_url[:-1].rstrip(".,;!?")
    try:
        parsed = urlparse(raw_url)
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
            return None
        return raw_url
    except Exception:
        return None


def extract_otp(text: str) -> str | None:
    if not isinstance(text, str):
        return None
    trimmed = text.strip()
    if not trimmed or len(trimmed) > 1000:
        return None

    m_stand = _STANDALONE_OTP_RE.match(trimmed)
    if m_stand:
        return m_stand.group(1)

    m_ctx = _CONTEXTUAL_OTP_RE.search(trimmed)
    if m_ctx:
        return m_ctx.group(1) or m_ctx.group(2)

    if len(trimmed) <= 160 and not _URL_EXTRACT_RE.search(trimmed):
        m_gen = _GENERIC_CODE_FALLBACK_RE.search(trimmed)
        if m_gen:
            return m_gen.group(1)

    return None


def verify_image_magic_bytes(data: bytes, mime: str) -> bool:
    if not isinstance(data, (bytes, bytearray)) or len(data) < 4:
        return False
    norm = mime.split(";", 1)[0].strip().lower()
    if norm == "image/jpg":
        norm = "image/jpeg"
    if norm == "image/png":
        return len(data) >= 8 and data[:8] == b"\x89PNG\r\n\x1a\n"
    if norm == "image/jpeg":
        return len(data) >= 3 and data[:3] == b"\xff\xd8\xff"
    if norm == "image/gif":
        return len(data) >= 6 and data[:6] in (b"GIF87a", b"GIF89a")
    if norm == "image/webp":
        return len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    return True


def detect_clip_metadata(raw_content: str, requested_type: str | None = None) -> dict[str, Any]:
    trimmed = raw_content.strip()
    req = (requested_type or "AUTO").strip().upper()

    if req == "URL" and _DANGEROUS_SCHEME_RE.match(trimmed):
        raise ValueError("Unsafe URL scheme is not allowed.")

    detected_url = extract_safe_url(trimmed)
    detected_otp = extract_otp(trimmed)

    if req == "CODE":
        resolved_type = "CODE"
    elif req == "URL":
        if not detected_url:
            raise ValueError("Content does not contain a valid http:// or https:// URL.")
        resolved_type = "URL"
    elif req == "OTP":
        if not detected_otp:
            raise ValueError("Content does not contain a valid 4-8 digit OTP code.")
        resolved_type = "TEXT"
    elif req == "TEXT":
        resolved_type = "TEXT"
    else:
        # AUTO smart detection
        if _DANGEROUS_SCHEME_RE.match(trimmed):
            raise ValueError("Unsafe URL scheme is not allowed.")
        is_pure_url = bool(detected_url and (trimmed == detected_url or len(trimmed.split()) == 1))
        if is_pure_url and not detected_otp:
            resolved_type = "URL"
        else:
            resolved_type = "TEXT"

    auto_ttl_seconds = DEFAULT_OTP_TTL_SECONDS if detected_otp else None
    return {
        "clip_type": resolved_type,
        "text_content": trimmed,
        "otp_code": detected_otp,
        "detected_url": detected_url,
        "auto_ttl_seconds": auto_ttl_seconds,
    }

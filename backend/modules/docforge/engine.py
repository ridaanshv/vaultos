from __future__ import annotations

import asyncio
import html
import ipaddress
import math
import os
import re
import shutil
import socket
import tempfile
import wave
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup
from PIL import Image, ImageDraw, ImageOps
from pypdf import PdfReader, PdfWriter

from core.config import today_ist_str

TAILSCALE_V4 = ipaddress.ip_network("100.64.0.0/10")
TAILSCALE_V6 = ipaddress.ip_network("fd7a:115c:a1e0::/48")

_AMOUNT_PATTERNS = (
    re.compile(r"(?:₹|Rs\.?|INR)\s*([0-9,]+(?:\.[0-9]{1,2})?)", re.IGNORECASE),
    re.compile(r"(?:Total|Paid|Amount|Grand\s*Total)\s*[:\-]?\s*(?:₹|Rs\.?|INR)?\s*([0-9,]+(?:\.[0-9]{1,2})?)", re.IGNORECASE),
)
_UPI_REF_RE = re.compile(r"(?:UPI\s*Ref(?:\s*No)?|Ref(?:\s*No)?|UTR|Order\s*ID)\s*[:#\-]?\s*([A-Za-z0-9\-]{6,24})", re.IGNORECASE)
_DATE_RE = re.compile(r"\b(20\d{2}[-/]\d{2}[-/]\d{2}|\d{2}[-/]\d{2}[-/]20\d{2})\b")

WINRT_OCR_PS = r"""
param([string]$ImagePath)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]
function Await($WinRtTask, $ResultType) {
    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
    $netTask = $asTask.Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    $netTask.Result
}
[Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime] | Out-Null
[Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType = WindowsRuntime] | Out-Null
[Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime] | Out-Null
$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($ImagePath)) ([Windows.Storage.StorageFile])
$stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
$result = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Write-Output $result.Text
"""


def assert_path_within_root(target: Path, root: Path) -> Path:
    root_res = root.resolve()
    if target.is_symlink():
        raise PermissionError("Symlink input path is forbidden.")
    resolved = target.resolve()
    if not resolved.is_relative_to(root_res):
        raise PermissionError("Access outside VaultOS data directory is forbidden.")
    return resolved


def strip_exif_image(src_path: Path, dst_path: Path) -> dict[str, Any]:
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    original_bytes = src_path.stat().st_size
    with Image.open(src_path) as img:
        oriented = ImageOps.exif_transpose(img)
        ext = dst_path.suffix.lower()
        if ext in {".jpg", ".jpeg"}:
            clean = Image.new("RGB", oriented.size)
            clean.paste(oriented.convert("RGB"))
            clean.save(dst_path, format="JPEG", quality=90, optimize=True)
        elif ext == ".webp":
            clean = Image.new("RGBA" if oriented.mode in {"RGBA", "LA"} else "RGB", oriented.size)
            clean.paste(oriented.convert(clean.mode))
            clean.save(dst_path, format="WEBP", quality=88)
        else:
            mode = "RGBA" if oriented.mode in {"RGBA", "LA"} else "RGB"
            clean = Image.new(mode, oriented.size)
            clean.paste(oriented.convert(mode))
            clean.save(dst_path, format="PNG", optimize=True)
    return {
        "output_path": str(dst_path),
        "original_bytes": original_bytes,
        "clean_bytes": dst_path.stat().st_size,
    }


def convert_image(src_path: Path, dst_path: Path, target_format: str = "WEBP", quality: int = 85) -> dict[str, Any]:
    fmt = target_format.strip().upper()
    if fmt == "JPG":
        fmt = "JPEG"
    if fmt not in {"PNG", "JPEG", "WEBP", "BMP"}:
        raise ValueError(f"Unsupported image format: {target_format}")
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    original_bytes = src_path.stat().st_size
    with Image.open(src_path) as img:
        oriented = ImageOps.exif_transpose(img)
        if fmt == "JPEG":
            oriented.convert("RGB").save(dst_path, format="JPEG", quality=quality, optimize=True)
        elif fmt == "WEBP":
            oriented.convert("RGBA" if oriented.mode in {"RGBA", "LA"} else "RGB").save(
                dst_path, format="WEBP", quality=quality
            )
        else:
            oriented.save(dst_path, format=fmt)
    return {
        "output_path": str(dst_path),
        "format": fmt,
        "original_bytes": original_bytes,
        "output_bytes": dst_path.stat().st_size,
    }


def remove_background(src_path: Path, dst_path: Path, tolerance: int = 42) -> dict[str, Any]:
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        from rembg import remove as rembg_remove  # type: ignore

        raw = src_path.read_bytes()
        out = rembg_remove(raw)
        dst_path.write_bytes(out)
        return {"output_path": str(dst_path), "engine": "rembg", "output_bytes": dst_path.stat().st_size}
    except Exception:
        pass

    # Deterministic Pillow corner-sampled chroma/edge alpha matting fallback
    with Image.open(src_path) as img:
        rgba = ImageOps.exif_transpose(img).convert("RGBA")
        w, h = rgba.size
        px = rgba.load()
        corners = [
            px[0, 0][:3],
            px[max(0, w - 1), 0][:3],
            px[0, max(0, h - 1)][:3],
            px[max(0, w - 1), max(0, h - 1)][:3],
        ]
        bg_r = sum(c[0] for c in corners) / 4.0
        bg_g = sum(c[1] for c in corners) / 4.0
        bg_b = sum(c[2] for c in corners) / 4.0
        soft_edge = tolerance * 1.45

        for y in range(h):
            for x in range(w):
                r, g, b, a = px[x, y]
                dist = math.sqrt((r - bg_r) ** 2 + (g - bg_g) ** 2 + (b - bg_b) ** 2)
                if dist <= tolerance:
                    px[x, y] = (r, g, b, 0)
                elif dist < soft_edge:
                    ratio = (dist - tolerance) / (soft_edge - tolerance)
                    px[x, y] = (r, g, b, int(a * ratio))

        rgba.save(dst_path, format="PNG")
    return {
        "output_path": str(dst_path),
        "engine": "pillow_alpha_matte",
        "output_bytes": dst_path.stat().st_size,
    }


def images_or_text_to_pdf(src_paths: list[Path], dst_path: Path) -> dict[str, Any]:
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    pages: list[Image.Image] = []
    for p in src_paths:
        ext = p.suffix.lower()
        if ext in {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}:
            with Image.open(p) as im:
                pages.append(ImageOps.exif_transpose(im).convert("RGB"))
        else:
            text = p.read_text(encoding="utf-8", errors="replace")
            page = Image.new("RGB", (1240, 1754), color=(255, 255, 255))
            draw = ImageDraw.Draw(page)
            y = 70
            for raw_line in text.splitlines()[:65]:
                draw.text((70, y), raw_line[:110], fill=(24, 25, 27))
                y += 24
            pages.append(page)

    if not pages:
        raise ValueError("No valid images or text files supplied for PDF conversion.")

    first, rest = pages[0], pages[1:]
    first.save(dst_path, format="PDF", resolution=150.0, save_all=True, append_images=rest)
    return {
        "output_path": str(dst_path),
        "page_count": len(pages),
        "output_bytes": dst_path.stat().st_size,
    }


def pdf_merge(src_paths: list[Path], dst_path: Path) -> dict[str, Any]:
    if len(src_paths) < 2:
        raise ValueError("Provide at least two PDF files to merge.")
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    writer = PdfWriter()
    total_pages = 0
    for p in src_paths:
        reader = PdfReader(str(p))
        for page in reader.pages:
            writer.add_page(page)
            total_pages += 1
    with dst_path.open("wb") as fh:
        writer.write(fh)
    return {"output_path": str(dst_path), "page_count": total_pages, "output_bytes": dst_path.stat().st_size}


def pdf_split(src_path: Path, out_dir: Path, page_ranges: str) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    reader = PdfReader(str(src_path))
    num_pages = len(reader.pages)
    outputs: list[str] = []

    tokens = [t.strip() for t in page_ranges.split(",") if t.strip()]
    if not tokens:
        raise ValueError("Provide 1-based page ranges such as '1-2,3'.")

    for idx, tok in enumerate(tokens, start=1):
        if "-" in tok:
            s_str, e_str = tok.split("-", 1)
            start, end = int(s_str), int(e_str)
        else:
            start = end = int(tok)
        if start < 1 or end > num_pages or start > end:
            raise ValueError(f"Page range '{tok}' is out of bounds (document has {num_pages} pages).")
        writer = PdfWriter()
        for page_num in range(start - 1, end):
            writer.add_page(reader.pages[page_num])
        out_path = out_dir / f"{src_path.stem}-part{idx}.pdf"
        with out_path.open("wb") as fh:
            writer.write(fh)
        outputs.append(str(out_path))

    return {"output_paths": outputs, "parts": len(outputs)}


def pdf_compress(src_path: Path, dst_path: Path, preset: str = "ebook") -> dict[str, Any]:
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    original_bytes = src_path.stat().st_size
    preset_key = preset.strip().lower()
    quality_map = {"screen": 50, "ebook": 72, "printer": 88}
    img_quality = quality_map.get(preset_key, 72)

    reader = PdfReader(str(src_path))
    writer = PdfWriter()
    for page in reader.pages:
        writer.add_page(page)

    for page in writer.pages:
        try:
            page.compress_content_streams()
        except Exception:
            pass
        for img_obj in getattr(page, "images", []):
            try:
                img_obj.replace(img_obj.image, quality=img_quality)
            except Exception:
                pass

    with dst_path.open("wb") as fh:
        writer.write(fh)

    compressed_bytes = dst_path.stat().st_size
    saved_pct = round(((original_bytes - compressed_bytes) / original_bytes) * 100.0, 1) if original_bytes > 0 else 0.0
    return {
        "output_path": str(dst_path),
        "preset": preset_key,
        "original_bytes": original_bytes,
        "compressed_bytes": compressed_bytes,
        "saved_percent": saved_pct,
    }


async def extract_ocr_text(src_path: Path) -> dict[str, Any]:
    ext = src_path.suffix.lower()
    if ext == ".pdf":
        reader = PdfReader(str(src_path))
        chunks = [page.extract_text() or "" for page in reader.pages]
        combined = "\n\n".join(c.strip() for c in chunks if c.strip()).strip()
        return {"text": combined, "engine": "pypdf", "pages": len(reader.pages)}

    # Copy to local temp dir so Windows WinRT StorageFile works even when source is on SMB share V:
    tmp_file = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=ext or ".png") as tf:
            tmp_file = Path(tf.name)
        shutil.copy2(src_path, tmp_file)

        if os.name == "nt":
            proc = await asyncio.create_subprocess_exec(
                "powershell",
                "-NoProfile",
                "-Command",
                WINRT_OCR_PS,
                "-ImagePath",
                str(tmp_file),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=15.0)
            if proc.returncode == 0:
                text = stdout.decode("utf-8", errors="replace").strip()
                return {"text": text, "engine": "windows_media_ocr"}

        tesseract_bin = shutil.which("tesseract")
        if tesseract_bin:
            proc = await asyncio.create_subprocess_exec(
                tesseract_bin,
                str(tmp_file),
                "stdout",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=20.0)
            if proc.returncode == 0:
                return {"text": stdout.decode("utf-8", errors="replace").strip(), "engine": "tesseract"}

        return {"text": "", "engine": "none"}
    finally:
        if tmp_file and tmp_file.exists():
            try:
                tmp_file.unlink()
            except Exception:
                pass


def parse_snapreceipt(text: str, fallback_merchant: str = "Unknown Merchant") -> dict[str, Any]:
    amount_inr = 0.0
    for pattern in _AMOUNT_PATTERNS:
        match = pattern.search(text)
        if match:
            try:
                amount_inr = float(match.group(1).replace(",", ""))
                break
            except ValueError:
                pass

    ref_match = _UPI_REF_RE.search(text)
    payment_ref = ref_match.group(1) if ref_match else ""

    lower = text.lower()
    if "upi" in lower or "gpay" in lower or "phonepe" in lower or "paytm" in lower:
        payment_mode = "UPI"
    elif "card" in lower or "visa" in lower or "mastercard" in lower:
        payment_mode = "Card"
    elif "cash" in lower:
        payment_mode = "Cash"
    else:
        payment_mode = "UPI" if payment_ref else "Other"

    if any(k in lower for k in ("robu", "diode", "arduino", "esp32", "sensor", "resistor", "electronics")):
        category = "Electronics"
    elif any(k in lower for k in ("swiggy", "zomato", "cafe", "coffee", "restaurant", "pizza", "food")):
        category = "Food"
    elif any(k in lower for k in ("uber", "ola", "metro", "irctc", "flight", "fuel", "petrol")):
        category = "Travel"
    elif any(k in lower for k in ("electricity", "broadband", "airtel", "jio", "water", "bill")):
        category = "Utilities"
    else:
        category = "General"

    merchant = fallback_merchant
    paid_to = re.search(r"(?:Paid\s*to|Merchant|Store|Vendor)\s*[:\-]?\s*([A-Za-z0-9 .&_-]{2,48})", text, re.IGNORECASE)
    if paid_to:
        merchant = paid_to.group(1).strip()
    else:
        for line in text.splitlines():
            clean = line.strip()
            if len(clean) >= 3 and not re.match(r"^[0-9₹Rs.,:\-/ ]+$", clean):
                merchant = clean[:60]
                break

    date_match = _DATE_RE.search(text)
    tx_date = date_match.group(1).replace("/", "-") if date_match else today_ist_str()

    return {
        "merchant": merchant,
        "amount_inr": round(amount_inr, 2),
        "currency": "INR",
        "category": category,
        "payment_mode": payment_mode,
        "payment_ref": payment_ref,
        "transaction_date": tx_date,
    }


def assert_safe_public_url(url: str) -> str:
    parsed = urlparse(url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("Only public http:// and https:// URLs are allowed.")
    host = parsed.hostname.strip().lower()
    if host in {"localhost", "localhost.localdomain"} or host.endswith(".local") or host.endswith(".ts.net"):
        raise PermissionError("SSRF protection: local and Tailnet hostnames are blocked.")

    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))
    except socket.gaierror as exc:
        raise ValueError(f"Unable to resolve hostname '{host}'.") from exc

    for info in infos:
        ip_str = info[4][0]
        ip_obj = ipaddress.ip_address(ip_str)
        if (
            ip_obj.is_loopback
            or ip_obj.is_private
            or ip_obj.is_link_local
            or ip_obj.is_multicast
            or ip_obj.is_reserved
            or ip_obj.is_unspecified
            or (isinstance(ip_obj, ipaddress.IPv4Address) and ip_obj in TAILSCALE_V4)
            or (isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj in TAILSCALE_V6)
        ):
            raise PermissionError(f"SSRF protection: target IP '{ip_str}' is in a restricted network.")

    return url.strip()


_LINKROT_MAX_BYTES = 2 * 1024 * 1024  # 2 MB
_FORBIDDEN_ARCHIVE_TAGS = ("script", "iframe", "noscript", "object", "embed", "applet", "form", "base", "meta", "link", "svg", "math")
_URI_ATTRS = ("href", "src", "xlink:href", "action", "formaction")


def sanitize_archived_html(raw_html: str, title: str) -> tuple[str, list[str]]:
    soup = BeautifulSoup(raw_html[:_LINKROT_MAX_BYTES], "html.parser")
    for tag in soup(list(_FORBIDDEN_ARCHIVE_TAGS)):
        tag.decompose()

    for el in soup.find_all(True):
        for attr in list(el.attrs.keys()):
            lower_attr = attr.lower()
            if lower_attr.startswith("on"):
                del el.attrs[attr]
                continue
            val = el.attrs.get(attr)
            val_str = " ".join(val) if isinstance(val, list) else str(val or "")
            clean_val = val_str.strip().lower()
            if lower_attr == "style" and "url(" in clean_val:
                del el.attrs[attr]
            elif lower_attr in _URI_ATTRS and clean_val.startswith(("javascript:", "vbscript:", "data:text/html")):
                del el.attrs[attr]

    blocks: list[str] = []
    for el in soup.find_all(["h1", "h2", "h3", "p", "li"]):
        txt = " ".join(el.get_text(" ", strip=True).split())
        if len(txt) < 3:
            continue
        if el.name == "h1":
            blocks.append(f"# {txt}")
        elif el.name == "h2":
            blocks.append(f"## {txt}")
        elif el.name == "h3":
            blocks.append(f"### {txt}")
        elif el.name == "li":
            blocks.append(f"- {txt}")
        else:
            blocks.append(txt)

    safe_title = html.escape(title)
    body_markup = str(soup.body) if soup.body else html.escape(raw_html[:20000])
    standalone_html = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'/>"
        "<meta name='referrer' content='no-referrer'/>"
        "<meta http-equiv='Content-Security-Policy' content=\"default-src 'none'; style-src 'unsafe-inline'; img-src https: data:;\" />"
        f"<title>{safe_title}</title></head>"
        f"<body>{body_markup}</body></html>"
    )
    return standalone_html, blocks


async def archive_url_linkrot(url: str, web_archive_dir: Path, slug_id: str) -> dict[str, Any]:
    web_archive_dir.mkdir(parents=True, exist_ok=True)
    current_url = assert_safe_public_url(url)

    raw_bytes = bytearray()
    final_status = 0
    async with httpx.AsyncClient(timeout=12.0, follow_redirects=False, trust_env=False, headers={"User-Agent": "VaultOS-LinkRot/0.2"}) as client:
        for _ in range(4):
            async with client.stream("GET", current_url) as resp:
                final_status = resp.status_code
                if resp.status_code in {301, 302, 303, 307, 308} and resp.headers.get("location"):
                    next_url = urljoin(current_url, resp.headers["location"])
                    current_url = assert_safe_public_url(next_url)
                    continue
                if resp.status_code >= 400:
                    raise ValueError(f"Failed to fetch URL for archiving (HTTP {resp.status_code}).")
                async for chunk in resp.aiter_bytes(65536):
                    raw_bytes.extend(chunk)
                    if len(raw_bytes) > _LINKROT_MAX_BYTES:
                        raise ValueError("Archived page exceeds 2 MB limit.")
                break

    if final_status == 0 or final_status >= 400:
        raise ValueError(f"Failed to fetch URL for archiving (HTTP {final_status or 'no_response'}).")

    raw_html = raw_bytes.decode("utf-8", errors="replace")
    soup_title = BeautifulSoup(raw_html[:65536], "html.parser")
    title = (soup_title.title.string.strip() if soup_title.title and soup_title.title.string else current_url)[:140]
    standalone_html, blocks = sanitize_archived_html(raw_html, title)

    markdown_body = f"Source URL: {current_url}\n\n" + "\n\n".join(blocks[:120])
    snapshot_path = web_archive_dir / f"{today_ist_str()}-{slug_id}.html"
    snapshot_path.write_text(standalone_html, encoding="utf-8")

    return {
        "title": title,
        "final_url": current_url,
        "markdown_body": markdown_body,
        "html_snapshot_path": str(snapshot_path),
        "snapshot_bytes": snapshot_path.stat().st_size,
    }


def process_audio_lecture(src_path: Path, audio_archive_dir: Path, slug_id: str) -> dict[str, Any]:
    audio_archive_dir.mkdir(parents=True, exist_ok=True)
    ext = src_path.suffix.lower() or ".webm"
    archived_path = audio_archive_dir / f"{today_ist_str()}-{slug_id}{ext}"
    shutil.copy2(src_path, archived_path)

    duration_sec: float | None = None
    if ext == ".wav":
        try:
            with wave.open(str(archived_path), "rb") as wf:
                frames = wf.getnframes()
                rate = wf.getframerate()
                if rate > 0:
                    duration_sec = round(frames / float(rate), 2)
        except Exception:
            pass

    return {
        "archived_path": str(archived_path),
        "size_bytes": archived_path.stat().st_size,
        "duration_seconds": duration_sec,
        "transcription_engine": "archived_awaiting_whisper",
        "transcript": (
            f"Audio memo archived ({archived_path.name}, {archived_path.stat().st_size} bytes"
            + (f", {duration_sec}s" if duration_sec is not None else "")
            + "). Install faster-whisper and ffmpeg on the host for automatic speech-to-text."
        ),
    }

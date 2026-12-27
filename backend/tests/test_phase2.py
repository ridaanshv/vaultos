from __future__ import annotations

import asyncio
import io
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
from pypdf import PdfWriter
import pytest

from core.config import VaultOSConfig
from main import create_app


def _make_png_bytes(text: str = "VAULTOS 2026") -> bytes:
    img = Image.new("RGB", (320, 100), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.text((20, 35), text, fill=(10, 10, 10))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_jpeg_with_exif() -> bytes:
    img = Image.new("RGB", (80, 60), color=(168, 59, 24))
    exif = img.getexif()
    exif[271] = "VaultOS Test Camera"
    exif[272] = "GPS-Leak-Model"
    buf = io.BytesIO()
    img.save(buf, format="JPEG", exif=exif)
    return buf.getvalue()


def _make_pdf_bytes(num_pages: int = 2) -> bytes:
    writer = PdfWriter()
    for _ in range(num_pages):
        writer.add_blank_page(width=200, height=200)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


@pytest.fixture()
def client(tmp_path: Path):
    cfg = VaultOSConfig(
        repo_root=tmp_path,
        server={
            "host": "127.0.0.1",
            "port": 8480,
            "dev_mode": True,
            "funnel_path_prefix": "/public/s",
        },
        storage={
            "data_dir": "data",
            "database_file": "data/vaultos_phase2_test.db",
            "obsidian_vault_dir": "data/ObsidianVault",
            "home_vault_dir": "data/HomeVault",
            "frontend_dist_dir": "frontend_dist_missing",
        },
        memory={
            "hindsight_url": "http://127.0.0.1:19999",
            "hindsight_bank_id": "vaultos-phase2-test",
        },
        auth={
            "admin_logins": ["owner@tailnet.local"],
            "member_logins": ["family@tailnet.local"],
        },
    )
    app = create_app(cfg)
    app.state.vaultgate.enable_cli_funnel = False
    with TestClient(app) as tc:
        yield tc


def test_mod01_home_vault_upload_dedup_range_xss_rbac_and_magic(client: TestClient):
    # 1. Create folder and upload file
    mk = client.post("/api/vault/mkdir", json={"path": "Shared/docs"})
    assert mk.status_code == 201

    payload = b"0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    up1 = client.post(
        "/api/vault/upload",
        data={"path": "Shared/docs"},
        files={"file": ("sample.txt", payload, "text/plain")},
    )
    assert up1.status_code == 201
    f1 = up1.json()["file"]
    assert f1["is_duplicate"] is False

    # 2. Duplicate SHA-256 detection
    up2 = client.post(
        "/api/vault/upload",
        data={"path": "Shared/docs"},
        files={"file": ("sample_copy.txt", payload, "text/plain")},
    )
    assert up2.status_code == 201
    assert up2.json()["file"]["is_duplicate"] is True

    # 3. HTTP Range 206 streaming
    rng = client.get(
        "/api/vault/download?path=Shared/docs/sample.txt",
        headers={"Range": "bytes=0-9"},
    )
    assert rng.status_code == 206
    assert rng.content == b"0123456789"
    assert rng.headers["content-range"] == f"bytes 0-9/{len(payload)}"

    # 4. XSS guard forces attachment on .html
    up_html = client.post(
        "/api/vault/upload",
        data={"path": "Shared/docs"},
        files={"file": ("evil.html", b"<script>alert(1)</script>", "text/html")},
    )
    assert up_html.status_code == 201
    dl_html = client.get("/api/vault/download?path=Shared/docs/evil.html")
    assert dl_html.status_code == 200
    assert dl_html.headers["x-content-type-options"] == "nosniff"
    assert dl_html.headers["content-disposition"].startswith("attachment;")

    # 5. MEMBER role scoping: Shared/ allowed, private root path blocked
    member_headers = {"X-VaultOS-Dev-Role": "MEMBER"}
    ok_member = client.get("/api/vault/list?path=Shared/docs", headers=member_headers)
    assert ok_member.status_code == 200
    blocked_member = client.get("/api/vault/list?path=Private", headers=member_headers)
    assert blocked_member.status_code == 403

    # 6. Virtual Magic Folders watcher (to-pdf + bg-remove)
    cfg = client.app.state.config
    to_pdf_img = cfg.magic_root_path / "to-pdf" / "scan.png"
    to_pdf_img.write_bytes(_make_png_bytes("MAGIC PDF"))
    bg_img = cfg.magic_root_path / "bg-remove" / "sticker.png"
    bg_img.write_bytes(_make_png_bytes("MAGIC BG"))

    asyncio.run(client.app.state.magic_watcher.scan_once())
    ready_files = [p.name for p in (cfg.magic_root_path / "ready").iterdir()]
    assert any(name.endswith(".pdf") for name in ready_files)
    assert any(name.endswith(".png") for name in ready_files)
    assert not to_pdf_img.exists()
    assert not bg_img.exists()


def test_mod02_clipdrop_feed_fts5_clipboard_secret_filter_rbac_and_qr(client: TestClient):
    # Text & URL drops
    d1 = client.post(
        "/api/clipdrop/drop",
        json={"clip_type": "TEXT", "title": "Router Note", "text_content": "TailCore phase two verification token alpha"},
    )
    assert d1.status_code == 201
    clip_id = d1.json()["clip"]["clip_id"]

    # File drop to verify MEMBER file_path redaction while preserving has_file
    f_drop = client.post(
        "/api/clipdrop/drop-file",
        data={"title": "Shared Clip Image"},
        files={"file": ("clip_test.png", _make_png_bytes("CLIP TEST"), "image/png")},
    )
    assert f_drop.status_code == 201

    # FTS5 search finds the clip
    search = client.get("/api/omnibar/search?q=verification&mode=fast")
    assert search.status_code == 200
    assert any("Router Note" in hit["title"] or "verification" in hit["snippet"] for hit in search.json()["results"])

    # Clipboard Time Machine secret heuristic skips API keys
    secret_res = client.post(
        "/api/clipdrop/clipboard-history",
        json={"text_content": "OPENAI_API_KEY=sk-proj-1234567890abcdef1234567890"},
    )
    assert secret_res.status_code == 201
    assert secret_res.json().get("skipped") is True

    # Normal clipboard entry is saved, but hidden from MEMBER
    cb_ok = client.post(
        "/api/clipdrop/clipboard-history",
        json={"text_content": "Private owner desktop clipboard line"},
    )
    assert cb_ok.status_code == 201
    assert cb_ok.json().get("skipped") is not True

    member_headers = {"X-VaultOS-Dev-Role": "MEMBER"}
    member_feed = client.get("/api/clipdrop/feed?type=all", headers=member_headers)
    assert member_feed.status_code == 200
    member_clips = member_feed.json()["clips"]
    assert all(c["is_clipboard_auto"] == 0 for c in member_clips)
    assert all(c["file_path"] is None for c in member_clips)
    assert any(c["has_file"] for c in member_clips)

    admin_feed = client.get("/api/clipdrop/feed?type=all")
    assert admin_feed.status_code == 200
    assert any(c["file_path"] is not None for c in admin_feed.json()["clips"])

    # Dual-mode SVG QR (tailnet + funnel)
    qr_tail = client.get(f"/api/clipdrop/{clip_id}/qr?mode=tailnet")
    assert qr_tail.status_code == 200
    assert "<svg" in qr_tail.json()["qr_svg"]

    qr_funnel = client.get(f"/api/clipdrop/{clip_id}/qr?mode=funnel")
    assert qr_funnel.status_code == 200
    assert "<svg" in qr_funnel.json()["qr_svg"]
    assert "/public/s/" in qr_funnel.json()["url"]


def test_mod03_docforge_exif_pdf_snapreceipt_ocr_and_ssrf_guard(client: TestClient):
    # Upload test assets to Home Vault
    client.post(
        "/api/vault/upload",
        data={"path": "Shared"},
        files={"file": ("photo.jpg", _make_jpeg_with_exif(), "image/jpeg")},
    )
    client.post(
        "/api/vault/upload",
        data={"path": "Shared"},
        files={"file": ("doc1.pdf", _make_pdf_bytes(2), "application/pdf")},
    )
    client.post(
        "/api/vault/upload",
        data={"path": "Shared"},
        files={"file": ("doc2.pdf", _make_pdf_bytes(1), "application/pdf")},
    )
    client.post(
        "/api/vault/upload",
        data={"path": "Shared"},
        files={"file": ("note.png", _make_png_bytes("HELLO VAULTOS"), "image/png")},
    )

    # 1. EXIF strip
    exif_job = client.post(
        "/api/docforge/jobs",
        json={
            "job_type": "EXIF_STRIP",
            "input_payload": {"relative_vault_path": "Shared/photo.jpg"},
            "run_immediately": True,
        },
    )
    assert exif_job.status_code == 202
    assert exif_job.json()["job"]["status"] == "COMPLETED"
    stripped_path = Path(exif_job.json()["job"]["output_payload"]["output_path"])
    with Image.open(stripped_path) as im:
        assert len(im.getexif()) == 0

    # 2. PDF merge, split, compress
    merge_job = client.post(
        "/api/docforge/jobs",
        json={
            "job_type": "PDF_MERGE",
            "input_payload": {"relative_vault_paths": ["Shared/doc1.pdf", "Shared/doc2.pdf"]},
            "run_immediately": True,
        },
    )
    assert merge_job.status_code == 202
    assert merge_job.json()["job"]["output_payload"]["page_count"] == 3

    split_job = client.post(
        "/api/docforge/jobs",
        json={
            "job_type": "PDF_SPLIT",
            "input_payload": {"relative_vault_path": "Shared/doc1.pdf", "page_range": "1"},
            "run_immediately": True,
        },
    )
    assert split_job.status_code == 202
    assert split_job.json()["job"]["output_payload"]["parts"] == 1

    comp_job = client.post(
        "/api/docforge/jobs",
        json={
            "job_type": "PDF_COMPRESS",
            "input_payload": {"relative_vault_path": "Shared/doc1.pdf"},
            "run_immediately": True,
        },
    )
    assert comp_job.status_code == 202
    assert comp_job.json()["job"]["status"] == "COMPLETED"

    # 3. SnapReceipt expense ledger + Obsidian 03_Receipts_Ledger note
    exp_res = client.post(
        "/api/docforge/expenses",
        json={"merchant": "Swiggy Instamart", "amount_inr": 485.50, "category": "Groceries"},
    )
    assert exp_res.status_code == 201
    ledger = client.get("/api/docforge/expenses")
    assert ledger.status_code == 200
    assert ledger.json()["total_inr"] >= 485.50
    assert any(r["merchant"] == "Swiggy Instamart" for r in ledger.json()["expenses"])

    # 4. OCR extract job completes cleanly
    ocr_job = client.post(
        "/api/docforge/jobs",
        json={
            "job_type": "OCR_EXTRACT",
            "input_payload": {"relative_vault_path": "Shared/note.png"},
            "run_immediately": True,
        },
    )
    assert ocr_job.status_code == 202
    assert ocr_job.json()["job"]["status"] == "COMPLETED"

    # 5. LinkRot SSRF guard blocks loopback & Tailscale CGNAT IPs
    ssrf_loop = client.post(
        "/api/docforge/jobs",
        json={
            "job_type": "LINKROT_ARCHIVE",
            "input_payload": {"url": "http://127.0.0.1:8480/api/spine/status"},
            "run_immediately": True,
        },
    )
    assert ssrf_loop.status_code in (400, 403, 202)
    if ssrf_loop.status_code == 202:
        assert ssrf_loop.json()["job"]["status"] == "FAILED"

    ssrf_ts = client.post(
        "/api/docforge/jobs",
        json={
            "job_type": "LINKROT_ARCHIVE",
            "input_payload": {"url": "http://100.107.251.51:8480/api/spine/status"},
            "run_immediately": True,
        },
    )
    assert ssrf_ts.status_code in (400, 403, 202)
    if ssrf_ts.status_code == 202:
        assert ssrf_ts.json()["job"]["status"] == "FAILED"


    # 6. MEMBER can use DocForge on Shared/ files & expenses, cannot access Private/, missing files -> 404, Funnel -> 403
    member_headers = {"X-VaultOS-Dev-Role": "MEMBER"}
    assert client.get("/api/docforge/jobs", headers=member_headers).status_code == 200
    assert client.get("/api/docforge/expenses", headers=member_headers).status_code == 200
    m_job = client.post(
        "/api/docforge/jobs",
        headers=member_headers,
        json={
            "job_type": "EXIF_STRIP",
            "input_payload": {"relative_vault_path": "Shared/photo.jpg"},
            "run_immediately": True,
        },
    )
    assert m_job.status_code == 202
    assert m_job.json()["job"]["status"] == "COMPLETED"
    assert (
        client.post(
            "/api/docforge/jobs",
            headers=member_headers,
            json={
                "job_type": "EXIF_STRIP",
                "input_payload": {"relative_vault_path": "Private/secret.jpg"},
                "run_immediately": True,
            },
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/docforge/jobs",
            headers=member_headers,
            json={
                "job_type": "EXIF_STRIP",
                "input_payload": {"relative_vault_path": "Shared/does_not_exist.jpg"},
                "run_immediately": True,
            },
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/api/docforge/jobs",
            json={
                "job_type": "SNAPRECEIPT_PARSE",
                "input_payload": {"relative_vault_path": "Shared/missing_receipt.png"},
                "run_immediately": True,
            },
        ).status_code
        == 404
    )
    assert client.get("/api/docforge/jobs", headers={"Tailscale-Funnel-Request": "1"}).status_code == 403


def test_mod11_vaultgate_pin_lockout_burn_exif_dropbox_and_killswitch(client: TestClient):
    client.post(
        "/api/vault/upload",
        data={"path": "Shared"},
        files={"file": ("secret_pic.jpg", _make_jpeg_with_exif(), "image/jpeg")},
    )

    # 1. PIN lockout after 3 wrong attempts
    s1 = client.post(
        "/api/vaultgate/shares",
        json={
            "share_mode": "FILE_DOWNLOAD",
            "relative_vault_path": "Shared/secret_pic.jpg",
            "ttl_minutes": 15,
            "max_downloads": 1,
            "pin": "4829",
            "strip_exif": True,
        },
    )
    assert s1.status_code == 201
    token1 = s1.json()["share"]["token"]
    assert len(token1) == 22

    funnel_headers = {"Tailscale-Funnel-Request": "?1"}
    for _ in range(3):
        bad = client.post(
            f"/public/s/{token1}/verify-pin",
            data={"pin": "0000"},
            headers=funnel_headers,
            follow_redirects=False,
        )
        assert bad.status_code in (401, 403, 410)

    # Share must now be locked/revoked and WARN event logged
    after_lock = client.get(f"/public/s/{token1}", headers=funnel_headers)
    assert after_lock.status_code in (404, 410)
    events = client.get("/api/spine/events").json()["events"]
    assert any(e["severity"] == "WARN" and "LOCK" in e["event_type"] for e in events)

    # 2. Fresh PIN share: verify PIN -> download once (EXIF stripped) -> burned on 2nd download
    s2 = client.post(
        "/api/vaultgate/shares",
        json={
            "share_mode": "FILE_DOWNLOAD",
            "relative_vault_path": "Shared/secret_pic.jpg",
            "ttl_minutes": 15,
            "max_downloads": 1,
            "pin": "9153",
            "strip_exif": True,
        },
    )
    assert s2.status_code == 201
    token2 = s2.json()["share"]["token"]

    ok_pin = client.post(
        f"/public/s/{token2}/verify-pin",
        data={"pin": "9153"},
        headers=funnel_headers,
        follow_redirects=False,
    )
    assert ok_pin.status_code in (200, 303)

    dl1 = client.get(f"/public/s/{token2}/download", headers=funnel_headers)
    assert dl1.status_code == 200
    with Image.open(io.BytesIO(dl1.content)) as im:
        assert len(im.getexif()) == 0

    dl2 = client.get(f"/public/s/{token2}/download", headers=funnel_headers)
    assert dl2.status_code in (404, 410)

    # 3. Reverse DropBox upload + 413 oversize cap
    s3 = client.post(
        "/api/vaultgate/shares",
        json={
            "share_mode": "UPLOAD_DROPBOX",
            "display_title": "Client Assets",
            "ttl_minutes": 30,
            "max_downloads": 5,
            "max_upload_bytes": 2048,
        },
    )
    assert s3.status_code == 201
    token3 = s3.json()["share"]["token"]

    up_ok = client.post(
        f"/public/s/{token3}/upload",
        files={"file": ("guest_note.txt", b"Hello from external guest", "text/plain")},
        headers=funnel_headers,
    )
    assert up_ok.status_code in (200, 201)

    up_big = client.post(
        f"/public/s/{token3}/upload",
        files={"file": ("too_big.bin", b"X" * 4096, "application/octet-stream")},
        headers=funnel_headers,
    )
    assert up_big.status_code == 413

    # 4. Omnibar /clip + /share last-clip + /funnel off kill-switch
    c_cmd = client.post("/api/omnibar/command", json={"command": "/clip Omnibar phase 2 drop"})
    assert c_cmd.status_code == 200
    assert c_cmd.json()["status"] == "ok"

    sh_cmd = client.post("/api/omnibar/command", json={"command": "/share last-clip 15m"})
    assert sh_cmd.status_code == 200
    assert sh_cmd.json()["status"] == "ok"

    ks_cmd = client.post("/api/omnibar/command", json={"command": "/funnel off"})
    assert ks_cmd.status_code == 200
    assert ks_cmd.json()["status"] == "ok"
    assert client.get("/api/vaultgate/shares").json()["active_count"] == 0


def test_phase2_security_hardening(client: TestClient):
    from modules.docforge.engine import sanitize_archived_html

    # BUG-P2-01 & BUG-P2-02: Home Vault & Magic Folders JSON contract matches frontend
    listing = client.get("/api/vault/list")
    assert listing.status_code == 200
    body = listing.json()
    assert "entries" in body and "breadcrumbs" in body and "count" in body

    magic = client.get("/api/vault/magic-status")
    assert magic.status_code == 200
    mbody = magic.json()
    assert "running" in mbody and isinstance(mbody["folders"], dict) and "to-pdf" in mbody["folders"]

    # SEC-08: MEMBER cannot see Private/ vault files or auto-clipboard clips in Omnibar FTS5,
    # and cannot pin/QR an ADMIN auto-clipboard clip
    client.post("/api/vault/mkdir", json={"path": "Private"})
    client.post(
        "/api/vault/upload",
        data={"path": "Private"},
        files={"file": ("secret_tax_2026.txt", b"Private tax return", "text/plain")},
    )
    cb = client.post(
        "/api/clipdrop/clipboard-history",
        json={"text_content": "Confidential clipboard_token_xyz987"},
    )
    assert cb.status_code == 201
    auto_clip_id = cb.json()["clip_id"]

    member_headers = {"X-VaultOS-Dev-Role": "MEMBER"}
    s_priv = client.get("/api/omnibar/search?q=secret_tax_2026&mode=fast", headers=member_headers)
    assert s_priv.status_code == 200
    assert len(s_priv.json()["results"]) == 0

    s_cb = client.get("/api/omnibar/search?q=clipboard_token_xyz987&mode=fast", headers=member_headers)
    assert s_cb.status_code == 200
    assert len(s_cb.json()["results"]) == 0

    assert client.patch(f"/api/clipdrop/{auto_clip_id}/pin", headers=member_headers).status_code == 403
    assert client.get(f"/api/clipdrop/{auto_clip_id}/qr?mode=tailnet", headers=member_headers).status_code == 403

    # SEC-07: VaultGate forbids sharing auto-captured clipboard history publicly
    vg_auto = client.post(
        "/api/vaultgate/shares",
        json={"share_mode": "CLIP_VIEW", "clip_id": auto_clip_id, "ttl_minutes": 15},
    )
    assert vg_auto.status_code == 403

    # SEC-09: LinkRot HTML sanitizer strips on* handlers, javascript: URIs, <script>, <svg>, and adds CSP
    dirty = (
        "<html><body><h1>Article</h1>"
        "<script>alert(1)</script>"
        "<img src='https://example.com/a.png' onerror='fetch(1)' />"
        "<a href='javascript:alert(2)'>Bad Link</a>"
        "<svg onload='alert(3)'></svg>"
        "</body></html>"
    )
    clean_html, _ = sanitize_archived_html(dirty, "Article")
    assert "onerror" not in clean_html.lower()
    assert "onload" not in clean_html.lower()
    assert "javascript:" not in clean_html.lower()
    assert "<script" not in clean_html.lower()
    assert "<svg" not in clean_html.lower()
    assert "Content-Security-Policy" in clean_html

    # DevBridge dotenv endpoint returns HTTP 423 with Cache-Control: no-store while Dead-Drop is locked
    dd_locked = client.get("/api/devbridge/dotenv/vaultos")
    assert dd_locked.status_code == 423
    assert dd_locked.headers.get("cache-control") == "no-store"

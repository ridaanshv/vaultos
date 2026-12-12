from __future__ import annotations

import asyncio
import base64
from collections import defaultdict, deque
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import shutil
import time
from typing import Any

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field
import uvicorn

from core.config import VaultOSConfig
from core.event_bus import EventBus, SystemEvent
from modules.home_vault.service import HomeVaultService
from modules.home_vault.share_validation import (
    ShareBrowseError,
    list_safe_subfolders,
    persist_home_vault_roots,
    sync_mount_junctions,
    validate_candidate_share,
)

ADMIN_COOKIE_NAME = "hv_admin_session"
ADMIN_SESSION_MAX_AGE_SECONDS = 15 * 60  # 15 minutes sliding expiration
_ADMIN_RATE_LIMIT_MAX = 5
_ADMIN_RATE_LIMIT_WINDOW_S = 15 * 60
_PASSWORD_HASHER = PasswordHasher()


class SetupAdminRequest(BaseModel):
    password: str = Field(min_length=12, max_length=256)


class LoginAdminRequest(BaseModel):
    password: str = Field(min_length=1, max_length=256)


class AddShareRequest(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    path: str = Field(min_length=1, max_length=500)
    password: str = Field(min_length=1, max_length=256)


class RemoveShareRequest(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    password: str = Field(min_length=1, max_length=256)


def _disk_usage_safe(path_str: str) -> tuple[int | None, int | None]:
    try:
        u = shutil.disk_usage(path_str)
        return int(u.free), int(u.total)
    except OSError:
        return None, None


class _AdminAuthStore:
    def __init__(self, auth_path: Path) -> None:
        self.auth_path = auth_path
        self.revoked_sids: dict[str, float] = {}
        self.failed_attempts: dict[str, deque[float]] = defaultdict(deque)
        self._ephemeral_secret = secrets.token_hex(32)

    def _read(self) -> dict[str, str] | None:
        if not self.auth_path.exists():
            return None
        try:
            data = json.loads(self.auth_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("password_hash") and data.get("session_secret"):
                return {
                    "password_hash": str(data["password_hash"]),
                    "session_secret": str(data["session_secret"]),
                }
        except Exception:
            pass
        return None

    def is_initialized(self) -> bool:
        return self._read() is not None

    def initialize_password(self, password: str) -> None:
        if len(password) < 12:
            raise ValueError("Admin password must be at least 12 characters long.")
        if self.is_initialized():
            raise FileExistsError("HomeVault Admin password is already configured.")
        self.auth_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "password_hash": _PASSWORD_HASHER.hash(password),
            "session_secret": secrets.token_hex(32),
        }
        tmp = self.auth_path.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        os.replace(tmp, self.auth_path)

    def verify_password(self, password: str) -> bool:
        rec = self._read()
        if not rec or not password:
            return False
        try:
            return bool(_PASSWORD_HASHER.verify(rec["password_hash"], password))
        except (VerifyMismatchError, Exception):
            return False

    def _signing_key(self) -> bytes:
        rec = self._read()
        secret_hex = rec["session_secret"] if rec else self._ephemeral_secret
        return hmac.new(secret_hex.encode("utf-8"), b"hv-admin-session-v1", hashlib.sha256).digest()

    def _password_fingerprint(self) -> str:
        rec = self._read()
        if not rec:
            return ""
        return hashlib.sha256(rec["password_hash"].encode("utf-8")).hexdigest()[:16]

    def sign_session(self, sid: str, iat: float, last_active: float) -> str:
        payload = json.dumps(
            {
                "sid": sid,
                "iat": int(iat),
                "last_active": int(last_active),
                "fp": self._password_fingerprint(),
            },
            separators=(",", ":"),
        ).encode("utf-8")
        b64 = base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")
        sig = hmac.new(self._signing_key(), b64.encode("ascii"), hashlib.sha256).hexdigest()
        return f"{b64}.{sig}"

    def verify_session_token(self, token: str | None) -> dict[str, Any] | None:
        if not token or "." not in token:
            return None
        b64, sig = token.split(".", 1)
        expected = hmac.new(self._signing_key(), b64.encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        pad = "=" * ((4 - len(b64) % 4) % 4)
        try:
            data = json.loads(base64.urlsafe_b64decode(b64 + pad).decode("utf-8"))
        except Exception:
            return None
        sid = str(data.get("sid") or "")
        if not sid or sid in self.revoked_sids:
            return None
        if data.get("fp") != self._password_fingerprint():
            return None
        now = time.time()
        last_active = float(data.get("last_active") or 0)
        if last_active > now + 60 or (now - last_active) > ADMIN_SESSION_MAX_AGE_SECONDS:
            return None
        return data

    def revoke_session(self, sid: str) -> None:
        now = time.time()
        self.revoked_sids[sid] = now + ADMIN_SESSION_MAX_AGE_SECONDS
        expired = [k for k, exp in self.revoked_sids.items() if exp < now]
        for k in expired:
            del self.revoked_sids[k]

    def is_rate_limited(self, client_ip: str) -> bool:
        now = time.time()
        dq = self.failed_attempts[client_ip]
        cutoff = now - _ADMIN_RATE_LIMIT_WINDOW_S
        while dq and dq[0] <= cutoff:
            dq.popleft()
        return len(dq) >= _ADMIN_RATE_LIMIT_MAX

    def record_failure(self, client_ip: str) -> None:
        now = time.time()
        dq = self.failed_attempts[client_ip]
        dq.append(now)

    def clear_failures(self, client_ip: str) -> None:
        self.failed_attempts.pop(client_ip, None)


def create_home_vault_admin_app(
    config: VaultOSConfig,
    home_vault_service: HomeVaultService,
    event_bus: EventBus,
    *,
    expected_port: int | None = None,
    allow_testclient: bool = False,
) -> FastAPI:
    admin_port = expected_port if expected_port is not None else config.home_vault_admin.port
    auth_store = _AdminAuthStore(config.home_vault_admin_auth_path)
    static_dir = Path(__file__).resolve().parent / "admin_static"

    app = FastAPI(title="HomeVault Server-Only Admin", docs_url=None, redoc_url=None, openapi_url=None)

    def _set_security_headers(resp: Response) -> None:
        resp.headers["Cache-Control"] = "no-store"
        resp.headers["Pragma"] = "no-cache"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "img-src 'self' data:; object-src 'none'; frame-ancestors 'none'; "
            "base-uri 'self'; form-action 'self'"
        )

    @app.middleware("http")
    async def localhost_defense_in_depth(request: Request, call_next):
        client_host = request.client.host if request.client else ""
        allowed_ips = {"127.0.0.1", "::1"}
        if allow_testclient:
            allowed_ips.add("testclient")
        if client_host not in allowed_ips:
            resp = JSONResponse(
                status_code=403,
                content={"error": "HomeVault Admin accepts loopback (127.0.0.1) connections only."},
            )
            _set_security_headers(resp)
            return resp

        # Layer 2: Reject any proxied/forwarded/Tailscale headers
        for k in request.headers.keys():
            lk = k.lower()
            if (
                lk in {"forwarded", "x-forwarded-for", "x-forwarded-host", "x-forwarded-proto", "x-real-ip"}
                or lk.startswith("tailscale-")
            ):
                await event_bus.emit(
                    SystemEvent(
                        source_module="home_vault_admin",
                        event_type="HOMEVAULT_ADMIN_BLOCKED",
                        severity="WARN",
                        payload={"reason": "forwarded_header", "header": lk, "path": request.url.path},
                    )
                )
                resp = JSONResponse(
                    status_code=403,
                    content={"error": "Admin listener rejects proxied or forwarded requests. Access directly on 127.0.0.1."},
                )
                _set_security_headers(resp)
                return resp

        # Layer 3: Strict Host header validation (DNS rebinding protection)
        raw_host = request.headers.get("host", "").strip().lower()
        allowed_hosts = {f"127.0.0.1:{admin_port}", f"localhost:{admin_port}"}
        if allow_testclient:
            allowed_hosts.update({"testserver", "127.0.0.1", "localhost"})
        if raw_host not in allowed_hosts:
            await event_bus.emit(
                SystemEvent(
                    source_module="home_vault_admin",
                    event_type="HOMEVAULT_ADMIN_BLOCKED",
                    severity="WARN",
                    payload={"reason": "bad_host", "host": raw_host[:128], "path": request.url.path},
                )
            )
            resp = JSONResponse(status_code=403, content={"error": "Forbidden Host header on admin listener."})
            _set_security_headers(resp)
            return resp

        # Layer 4: Strict Origin validation
        raw_origin = request.headers.get("origin")
        if raw_origin is not None:
            norm_origin = raw_origin.strip().lower()
            allowed_origins = {f"http://127.0.0.1:{admin_port}", f"http://localhost:{admin_port}"}
            if allow_testclient:
                allowed_origins.update({"http://testserver", "http://127.0.0.1", "http://localhost"})
            if norm_origin not in allowed_origins:
                resp = JSONResponse(status_code=403, content={"error": "Forbidden Origin header on admin listener."})
                _set_security_headers(resp)
                return resp

        # Layer 5: Require custom CSRF header on all mutating requests
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            csrf_hdr = request.headers.get("x-vault-csrf", "")
            req_with = request.headers.get("x-requested-with", "")
            if csrf_hdr != "1" and req_with != "HomeVault":
                resp = JSONResponse(status_code=403, content={"error": "Missing required CSRF protection header."})
                _set_security_headers(resp)
                return resp

        response = await call_next(request)
        # Slide session cookie when valid session is active
        sid_data = getattr(request.state, "hv_admin_session", None)
        if sid_data and request.url.path != "/admin-api/logout":
            refreshed = auth_store.sign_session(
                sid=str(sid_data["sid"]),
                iat=float(sid_data["iat"]),
                last_active=time.time(),
            )
            response.set_cookie(
                key=ADMIN_COOKIE_NAME,
                value=refreshed,
                max_age=ADMIN_SESSION_MAX_AGE_SECONDS,
                httponly=True,
                secure=False,
                samesite="strict",
                path="/",
            )
        _set_security_headers(response)
        return response

    def _require_admin_session(request: Request) -> dict[str, Any]:
        token = request.cookies.get(ADMIN_COOKIE_NAME)
        data = auth_store.verify_session_token(token)
        if not data:
            raise HTTPException(status_code=401, detail="Admin session expired or not signed in.")
        request.state.hv_admin_session = data
        return data

    def _format_shares() -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for name, raw_path in config.storage.home_vault_roots.items():
            p = Path(raw_path)
            online = p.exists() and p.is_dir()
            free_b, total_b = _disk_usage_safe(raw_path) if online else (None, None)
            out.append(
                {
                    "name": name,
                    "path": str(p.resolve()) if online else raw_path,
                    "configuredPath": raw_path,
                    "online": online,
                    "freeBytes": free_b,
                    "totalBytes": total_b,
                }
            )
        return out

    @app.get("/admin-api/session")
    async def get_admin_session(request: Request) -> dict[str, Any]:
        token = request.cookies.get(ADMIN_COOKIE_NAME)
        sess = auth_store.verify_session_token(token)
        if sess:
            request.state.hv_admin_session = sess
        return {
            "initialized": auth_store.is_initialized(),
            "authenticated": bool(sess),
            "main_port": config.server.port,
            "admin_port": admin_port,
        }

    @app.post("/admin-api/setup")
    async def setup_admin_password(body: SetupAdminRequest, response: Response) -> dict[str, Any]:
        try:
            auth_store.initialize_password(body.password)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except FileExistsError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

        sid = secrets.token_hex(16)
        now = time.time()
        token = auth_store.sign_session(sid=sid, iat=now, last_active=now)
        response.set_cookie(
            key=ADMIN_COOKIE_NAME,
            value=token,
            max_age=ADMIN_SESSION_MAX_AGE_SECONDS,
            httponly=True,
            secure=False,
            samesite="strict",
            path="/",
        )
        return {"initialized": True, "authenticated": True}

    @app.post("/admin-api/login")
    async def login_admin(body: LoginAdminRequest, request: Request, response: Response) -> dict[str, Any]:
        if not auth_store.is_initialized():
            raise HTTPException(status_code=400, detail="Admin password not initialized yet. Run setup first.")
        ip = request.client.host if request.client else "127.0.0.1"
        if auth_store.is_rate_limited(ip):
            raise HTTPException(
                status_code=429,
                detail="Too many failed admin sign-in attempts. Wait 15 minutes before trying again.",
            )
        if not auth_store.verify_password(body.password):
            auth_store.record_failure(ip)
            raise HTTPException(status_code=401, detail="Incorrect HomeVault Admin password.")

        auth_store.clear_failures(ip)
        sid = secrets.token_hex(16)
        now = time.time()
        token = auth_store.sign_session(sid=sid, iat=now, last_active=now)
        response.set_cookie(
            key=ADMIN_COOKIE_NAME,
            value=token,
            max_age=ADMIN_SESSION_MAX_AGE_SECONDS,
            httponly=True,
            secure=False,
            samesite="strict",
            path="/",
        )
        return {"authenticated": True}

    @app.post("/admin-api/logout")
    async def logout_admin(request: Request, response: Response) -> dict[str, Any]:
        token = request.cookies.get(ADMIN_COOKIE_NAME)
        sess = auth_store.verify_session_token(token)
        if sess:
            auth_store.revoke_session(str(sess["sid"]))
        response.delete_cookie(key=ADMIN_COOKIE_NAME, path="/")
        return {"authenticated": False}

    @app.get("/admin-api/shares")
    async def list_admin_shares(request: Request) -> dict[str, Any]:
        _require_admin_session(request)
        return {"shares": _format_shares(), "main_port": config.server.port}

    @app.get("/admin-api/browse")
    async def browse_admin_folders(request: Request, path: str = "") -> dict[str, Any]:
        _require_admin_session(request)
        try:
            return list_safe_subfolders(path, repo_root=config.repo_root, data_dir=config.data_dir_path)
        except ShareBrowseError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    @app.post("/admin-api/shares/add")
    async def add_admin_share(body: AddShareRequest, request: Request) -> dict[str, Any]:
        _require_admin_session(request)
        if not auth_store.verify_password(body.password):
            raise HTTPException(status_code=401, detail="Password confirmation failed.")

        validation = validate_candidate_share(
            body.name,
            body.path,
            repo_root=config.repo_root,
            data_dir=config.data_dir_path,
            existing_roots=config.storage.home_vault_roots,
        )
        if not validation["valid"]:
            raise HTTPException(status_code=400, detail=validation["error"])

        updated = dict(config.storage.home_vault_roots)
        updated[validation["name"]] = validation["real_path"]
        persist_home_vault_roots(config, updated)
        if config.home_vault_admin.mount_dir:
            sync_mount_junctions(updated, config.home_vault_admin.mount_dir)

        await event_bus.emit(
            SystemEvent(
                source_module="home_vault_admin",
                event_type="HOMEVAULT_SHARE_ADDED",
                severity="INFO",
                payload={"name": validation["name"], "path": validation["real_path"]},
            )
        )
        return {
            "added": {"name": validation["name"], "path": validation["real_path"]},
            "shares": _format_shares(),
        }

    @app.post("/admin-api/shares/remove")
    async def remove_admin_share(body: RemoveShareRequest, request: Request) -> dict[str, Any]:
        _require_admin_session(request)
        if not auth_store.verify_password(body.password):
            raise HTTPException(status_code=401, detail="Password confirmation failed.")

        target_name = body.name.strip()
        if target_name not in config.storage.home_vault_roots:
            raise HTTPException(status_code=404, detail=f'Shared folder "{target_name}" was not found.')

        updated = dict(config.storage.home_vault_roots)
        removed_path = updated.pop(target_name)
        persist_home_vault_roots(config, updated)
        if config.home_vault_admin.mount_dir:
            sync_mount_junctions(updated, config.home_vault_admin.mount_dir)

        await event_bus.emit(
            SystemEvent(
                source_module="home_vault_admin",
                event_type="HOMEVAULT_SHARE_REMOVED",
                severity="INFO",
                payload={"name": target_name, "path": removed_path},
            )
        )
        return {"removed": target_name, "shares": _format_shares()}

    @app.get("/")
    async def serve_admin_index():
        return FileResponse(str(static_dir / "index.html"), media_type="text/html; charset=utf-8")

    @app.get("/admin.css")
    async def serve_admin_css():
        return FileResponse(str(static_dir / "admin.css"), media_type="text/css; charset=utf-8")

    @app.get("/admin.js")
    async def serve_admin_js():
        return FileResponse(str(static_dir / "admin.js"), media_type="application/javascript; charset=utf-8")

    return app


class HomeVaultAdminRunner:
    """Runs the localhost-only HomeVault Share Admin listener on an isolated port."""

    def __init__(
        self,
        config: VaultOSConfig,
        home_vault_service: HomeVaultService,
        event_bus: EventBus,
    ) -> None:
        self.config = config
        self.home_vault_service = home_vault_service
        self.event_bus = event_bus
        self._server: uvicorn.Server | None = None
        self._task: asyncio.Task[None] | None = None

    async def _check_tailscale_serve_exposure(self) -> None:
        port_str = str(self.config.home_vault_admin.port)
        try:
            proc = await asyncio.create_subprocess_exec(
                "tailscale",
                "serve",
                "status",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=3.0)
            out_text = stdout.decode("utf-8", errors="replace")
            if port_str in out_text:
                await self.event_bus.emit(
                    SystemEvent(
                        source_module="home_vault_admin",
                        event_type="HOMEVAULT_ADMIN_EXPOSED_WARNING",
                        severity="CRITICAL",
                        payload={
                            "port": self.config.home_vault_admin.port,
                            "message": f"CRITICAL: Port {port_str} appears in `tailscale serve status`. Remove it immediately to keep HomeVault Admin private on 127.0.0.1.",
                        },
                    )
                )
        except Exception:
            pass

    async def start(self) -> None:
        if not self.config.home_vault_admin.enabled or self._task is not None:
            return
        app = create_home_vault_admin_app(
            self.config,
            self.home_vault_service,
            self.event_bus,
            expected_port=self.config.home_vault_admin.port,
            allow_testclient=False,
        )
        uv_cfg = uvicorn.Config(
            app,
            host="127.0.0.1",
            port=self.config.home_vault_admin.port,
            log_level="warning",
            access_log=False,
        )
        self._server = uvicorn.Server(uv_cfg)
        self._server.install_signal_handlers = lambda: None  # type: ignore[method-assign]
        self._task = asyncio.create_task(self._server.serve(), name="homevault-localhost-admin")
        await self._check_tailscale_serve_exposure()

    async def stop(self) -> None:
        if self._server is not None:
            self._server.should_exit = True
        if self._task is not None:
            try:
                await asyncio.wait_for(self._task, timeout=5.0)
            except Exception:
                self._task.cancel()
            self._task = None
            self._server = None

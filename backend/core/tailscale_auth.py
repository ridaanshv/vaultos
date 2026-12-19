from __future__ import annotations

import asyncio
from collections import defaultdict, deque
import ipaddress
import json
import os
import re
import socket
import time
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

import httpx
from fastapi import Depends, HTTPException, Request, WebSocket, WebSocketException
from pydantic import BaseModel
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse, Response

from core.config import VaultOSConfig, now_ist_iso
from core.database import DatabaseManager

RoleType = Literal["ADMIN", "MEMBER", "PUBLIC_FUNNEL", "BLOCKED"]

PUBLIC_FUNNEL_ALLOWED_RE = re.compile(
    r"^/public/s/[A-Za-z0-9_-]+(/verify-pin|/download|/upload)?$"
)

TAILSCALE_V4_NET = ipaddress.ip_network("100.64.0.0/10")
TAILSCALE_V6_NET = ipaddress.ip_network("fd7a:115c:a1e0::/48")

FUNNEL_RATE_LIMIT_MAX = 10
FUNNEL_RATE_LIMIT_WINDOW_SECONDS = 60.0


class Identity(BaseModel):
    node_id: str
    tailscale_ip: str
    hostname: str
    user_login: str
    role: RoleType
    source: str


def is_tailscale_ip(ip_str: str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv4Address):
        return ip in TAILSCALE_V4_NET
    return ip in TAILSCALE_V6_NET


def is_loopback_ip(ip_str: str) -> bool:
    if ip_str in {"127.0.0.1", "::1", "localhost", "testclient"}:
        return True
    try:
        return ipaddress.ip_address(ip_str).is_loopback
    except ValueError:
        return False


def extract_hostname_from_host_header(raw_host: str) -> str:
    val = raw_host.strip().lower()
    if not val:
        return ""
    if val.startswith("["):
        end = val.find("]")
        return val[1:end] if end != -1 else val.strip("[]")
    return val.split(":", 1)[0]


class FunnelRateLimiter:
    """Sliding-window 10 req/min rate limiter per external client IP on PUBLIC_FUNNEL routes."""

    def __init__(
        self,
        max_requests: int = FUNNEL_RATE_LIMIT_MAX,
        window_seconds: float = FUNNEL_RATE_LIMIT_WINDOW_SECONDS,
    ) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, client_key: str) -> bool:
        now = time.monotonic()
        dq = self._hits[client_key]
        cutoff = now - self.window_seconds
        while dq and dq[0] <= cutoff:
            dq.popleft()
        if len(dq) >= self.max_requests:
            return False
        dq.append(now)
        return True


class TailscaleWhoIsResolver:
    def __init__(self, config: VaultOSConfig) -> None:
        self.config = config
        self._cache: dict[str, tuple[float, Identity]] = {}
        self._self_node_cache: tuple[float, dict[str, str]] | None = None

    async def _run_tailscale_cli_json(self, *args: str, timeout: float = 2.0) -> dict | None:
        try:
            proc = await asyncio.create_subprocess_exec(
                "tailscale",
                *args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
            if proc.returncode != 0 or not stdout:
                return None
            return json.loads(stdout.decode("utf-8", errors="replace"))
        except Exception:
            return None

    async def _query_linux_socket_whois(self, ip_str: str) -> dict | None:
        sock_path = self.config.tailscale.linux_socket_path
        if os.name == "nt" or not Path(sock_path).exists():
            return None
        try:
            transport = httpx.AsyncHTTPTransport(uds=sock_path)
            async with httpx.AsyncClient(transport=transport, timeout=2.0) as client:
                resp = await client.get(
                    f"http://local-tailscaled.sock/localapi/v0/whois?addr={ip_str}:0"
                )
                if resp.status_code == 200:
                    return resp.json()
        except Exception:
            return None
        return None

    async def get_local_self_node(self) -> dict[str, str]:
        now = time.monotonic()
        if self._self_node_cache and now - self._self_node_cache[0] < self.config.tailscale.whois_cache_ttl_seconds:
            return self._self_node_cache[1]

        data = await self._run_tailscale_cli_json("status", "--json", timeout=2.0)
        if isinstance(data, dict) and isinstance(data.get("Self"), dict):
            self_info = data["Self"]
            hostname = str(self_info.get("HostName") or socket.gethostname())
            ips = self_info.get("TailscaleIPs") or []
            ts_ip = str(ips[0]) if ips else "127.0.0.1"
            node_id = str(self_info.get("ID") or f"self-{hostname.lower()}")
            user_id = str(self_info.get("UserID") or "")
            users = data.get("User") or {}
            login = str(users.get(user_id, {}).get("LoginName") or "local-owner@tailnet")
            result = {
                "node_id": node_id,
                "tailscale_ip": ts_ip,
                "hostname": hostname,
                "user_login": login,
                "source": "tailscale_status_self",
            }
        else:
            hostname = socket.gethostname()
            result = {
                "node_id": f"local-{hostname.lower()}",
                "tailscale_ip": "127.0.0.1",
                "hostname": hostname,
                "user_login": "local-operator@localhost",
                "source": "loopback_fallback",
            }

        self._self_node_cache = (now, result)
        return result

    async def is_trusted_host(self, hostname: str) -> bool:
        if not hostname:
            return False
        clean = hostname.strip().lower().rstrip(".")
        static_allowed = {
            "127.0.0.1",
            "localhost",
            "::1",
            "testserver",
            self.config.server.host.lower(),
        }
        if clean in static_allowed:
            return True
        if clean.endswith(".ts.net") or is_tailscale_ip(clean):
            return True
        self_info = await self.get_local_self_node()
        if clean in {self_info["hostname"].lower(), self_info["tailscale_ip"].lower()}:
            return True
        return False

    def _assign_role(self, hostname: str, user_login: str, is_self: bool) -> RoleType:
        admin_logins = {x.lower() for x in self.config.tailscale.admin_logins}
        admin_nodes = {x.lower() for x in self.config.tailscale.admin_nodes}
        if not admin_logins and not admin_nodes:
            return "ADMIN" if is_self else "MEMBER"
        login_ok = (not admin_logins) or (user_login.lower() in admin_logins)
        node_ok = (not admin_nodes) or (hostname.lower() in admin_nodes)
        return "ADMIN" if (login_ok and node_ok) else "MEMBER"

    async def resolve(self, remote_ip: str, dev_role_header: str | None = None) -> Identity | None:
        now = time.monotonic()

        if is_loopback_ip(remote_ip):
            self_info = await self.get_local_self_node()
            role: RoleType = "ADMIN"
            source = self_info["source"]
            if self.config.server.dev_mode and dev_role_header:
                candidate = dev_role_header.strip().upper()
                if candidate in {"ADMIN", "MEMBER"}:
                    role = candidate  # type: ignore[assignment]
                    source = "dev_role_override"
            return Identity(
                node_id=self_info["node_id"],
                tailscale_ip=self_info["tailscale_ip"],
                hostname=self_info["hostname"],
                user_login=self_info["user_login"],
                role=role,
                source=source,
            )

        if not is_tailscale_ip(remote_ip):
            return None

        cached = self._cache.get(remote_ip)
        if cached and now - cached[0] < self.config.tailscale.whois_cache_ttl_seconds:
            return cached[1]

        whois = await self._query_linux_socket_whois(remote_ip)
        source = "tailscaled_unix_socket"
        if whois is None:
            whois = await self._run_tailscale_cli_json("whois", "--json", remote_ip, timeout=2.0)
            source = "tailscale_cli_whois"

        if isinstance(whois, dict):
            node = whois.get("Node") or {}
            profile = whois.get("UserProfile") or {}
            hostname = str(node.get("ComputedName") or node.get("Hostinfo", {}).get("Hostname") or remote_ip)
            node_id = str(node.get("StableID") or node.get("ID") or f"ts-{remote_ip}")
            user_login = str(profile.get("LoginName") or "tailnet-member@tailnet")
            self_info = await self.get_local_self_node()
            is_self = remote_ip == self_info["tailscale_ip"] and hostname.lower() == self_info["hostname"].lower()
            role = self._assign_role(hostname=hostname, user_login=user_login, is_self=is_self)
            identity = Identity(
                node_id=node_id,
                tailscale_ip=remote_ip,
                hostname=hostname,
                user_login=user_login,
                role=role,
                source=source,
            )
            self._cache[remote_ip] = (now, identity)
            return identity

        # Tailnet IP present but whois CLI unavailable: fall back conservatively to MEMBER
        identity = Identity(
            node_id=f"ts-{remote_ip}",
            tailscale_ip=remote_ip,
            hostname=remote_ip,
            user_login="unverified@tailnet",
            role="MEMBER",
            source="tailnet_ip_conservative_fallback",
        )
        self._cache[remote_ip] = (now, identity)
        return identity


class TailscaleWhoIsMiddleware(BaseHTTPMiddleware):
    def __init__(
        self,
        app,
        config: VaultOSConfig,
        db: DatabaseManager,
        resolver: TailscaleWhoIsResolver | None = None,
    ) -> None:
        super().__init__(app)
        self.config = config
        self.db = db
        self.resolver = resolver or TailscaleWhoIsResolver(config)
        self.funnel_limiter = FunnelRateLimiter()

    def _handle_public_funnel(self, request: Request, visitor_ip: str, source: str) -> Response | None:
        request.state.identity = Identity(
            node_id="public-funnel",
            tailscale_ip=visitor_ip or "external",
            hostname="external-funnel-visitor",
            user_login="public@funnel",
            role="PUBLIC_FUNNEL",
            source=source,
        )
        if not PUBLIC_FUNNEL_ALLOWED_RE.match(request.url.path):
            return JSONResponse(
                status_code=403,
                content={
                    "detail": "Forbidden: Tailscale Funnel requests are strictly jailed to /public/s/*.",
                    "role": "PUBLIC_FUNNEL",
                    "blocked_path": request.url.path,
                },
            )
        if not self.funnel_limiter.allow(visitor_ip or "external"):
            return JSONResponse(
                status_code=429,
                content={
                    "detail": "Rate limit exceeded for public Funnel airlock (max 10 req/min).",
                    "role": "PUBLIC_FUNNEL",
                },
                headers={"Retry-After": "60"},
            )
        return None

    async def dispatch(self, request: Request, call_next) -> Response:
        path = request.url.path

        # 1. Hard Funnel Jail check (first line of defense)
        funnel_header = request.headers.get("tailscale-funnel-request")
        if funnel_header is not None and funnel_header.strip() != "":
            visitor_ip = request.headers.get("x-forwarded-for", "external").split(",")[0].strip()
            denied = self._handle_public_funnel(request, visitor_ip, "tailscale_funnel_header")
            if denied is not None:
                return denied
            return await call_next(request)

        # 2. SEC-02: DNS Rebinding & Cross-Origin Localhost CSRF protection on private routes
        if not PUBLIC_FUNNEL_ALLOWED_RE.match(path):
            host_name = extract_hostname_from_host_header(request.headers.get("host", ""))
            if not await self.resolver.is_trusted_host(host_name):
                return JSONResponse(
                    status_code=403,
                    content={
                        "detail": "Forbidden: Untrusted Host header blocked (DNS rebinding protection).",
                        "blocked_host": host_name,
                    },
                )

        if path.startswith("/api/") or path == "/api":
            sec_fetch_site = request.headers.get("sec-fetch-site", "").strip().lower()
            if sec_fetch_site == "cross-site":
                return JSONResponse(
                    status_code=403,
                    content={"detail": "Forbidden: Cross-site browser requests to VaultOS API are blocked."},
                )
            origin = request.headers.get("origin")
            if origin:
                origin_host = (urlparse(origin).hostname or "").strip().lower()
                if not await self.resolver.is_trusted_host(origin_host):
                    return JSONResponse(
                        status_code=403,
                        content={"detail": "Forbidden: Untrusted Origin header blocked."},
                    )

        # 3. SEC-01: Reverse-proxy loopback awareness (tailscale serve / X-Forwarded-For)
        remote_ip = request.client.host if request.client else "127.0.0.1"
        has_proxy_headers = any(
            h in request.headers for h in ("x-forwarded-for", "forwarded", "tailscale-user-login")
        )

        if is_loopback_ip(remote_ip) and has_proxy_headers:
            xff_raw = request.headers.get("x-forwarded-for", "")
            xff_ip = xff_raw.split(",")[0].strip() if xff_raw else ""
            if xff_ip and is_tailscale_ip(xff_ip):
                identity = await self.resolver.resolve(xff_ip, dev_role_header=None)
            else:
                denied = self._handle_public_funnel(
                    request, xff_ip or "proxied-external", "untrusted_loopback_proxy"
                )
                if denied is not None:
                    return denied
                return await call_next(request)
        else:
            dev_role_header = request.headers.get("x-vaultos-dev-role")
            identity = await self.resolver.resolve(remote_ip, dev_role_header=dev_role_header)

        if identity is None or identity.role == "BLOCKED":
            return JSONResponse(
                status_code=403,
                content={
                    "detail": "Forbidden: Access requires a verified Tailscale Tailnet peer or authorized loopback.",
                    "remote_ip": remote_ip,
                },
            )

        request.state.identity = identity
        await self._record_device(identity, request.headers.get("user-agent"))
        return await call_next(request)

    async def _record_device(self, identity: Identity, user_agent: str | None) -> None:
        if identity.role == "PUBLIC_FUNNEL":
            return
        try:
            async with self.db.connect() as conn:
                await conn.execute(
                    """
                    INSERT INTO tailnet_devices (
                        node_id, tailscale_ip, hostname, user_login, role, last_seen_at, user_agent, is_online
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 1)
                    ON CONFLICT(node_id) DO UPDATE SET
                        tailscale_ip = excluded.tailscale_ip,
                        hostname = excluded.hostname,
                        user_login = excluded.user_login,
                        role = excluded.role,
                        last_seen_at = excluded.last_seen_at,
                        user_agent = excluded.user_agent,
                        is_online = 1
                    """,
                    (
                        identity.node_id,
                        identity.tailscale_ip,
                        identity.hostname,
                        identity.user_login,
                        identity.role,
                        now_ist_iso(),
                        (user_agent or "")[:240],
                    ),
                )
                await conn.commit()
        except Exception:
            pass


def get_identity(request: Request) -> Identity:
    identity = getattr(request.state, "identity", None)
    if identity is None:
        raise HTTPException(status_code=403, detail="Identity not resolved by SPINE-01 middleware.")
    return identity


def require_tailnet(identity: Identity = Depends(get_identity)) -> Identity:
    if identity.role not in {"ADMIN", "MEMBER"}:
        raise HTTPException(status_code=403, detail="Tailnet membership required.")
    return identity


def require_admin(identity: Identity = Depends(get_identity)) -> Identity:
    if identity.role != "ADMIN":
        raise HTTPException(status_code=403, detail="ADMIN role required for this operation.")
    return identity


async def _authenticate_websocket(websocket: WebSocket, allowed_roles: set[str]) -> Identity:
    """Explicit SPINE-01 guard for WebSocket upgrades (BaseHTTPMiddleware does not run on WS)."""
    headers = websocket.headers
    funnel_header = headers.get("tailscale-funnel-request")
    if funnel_header is not None and funnel_header.strip() != "":
        raise WebSocketException(code=1008, reason="Funnel requests cannot open private WebSockets.")

    resolver: TailscaleWhoIsResolver = getattr(websocket.app.state, "whois_resolver", None) or TailscaleWhoIsResolver(
        websocket.app.state.config
    )

    host_name = extract_hostname_from_host_header(headers.get("host", ""))
    if not await resolver.is_trusted_host(host_name):
        raise WebSocketException(code=1008, reason="Untrusted Host header.")

    origin = headers.get("origin")
    if origin:
        origin_host = (urlparse(origin).hostname or "").strip().lower()
        if not await resolver.is_trusted_host(origin_host):
            raise WebSocketException(code=1008, reason="Untrusted Origin header (CSWSH blocked).")

    remote_ip = websocket.client.host if websocket.client else "127.0.0.1"
    has_proxy_headers = any(h in headers for h in ("x-forwarded-for", "forwarded", "tailscale-user-login"))
    if is_loopback_ip(remote_ip) and has_proxy_headers:
        xff_raw = headers.get("x-forwarded-for", "")
        xff_ip = xff_raw.split(",")[0].strip() if xff_raw else ""
        if xff_ip and is_tailscale_ip(xff_ip):
            identity = await resolver.resolve(xff_ip, dev_role_header=None)
        else:
            raise WebSocketException(code=1008, reason="Untrusted proxied WebSocket peer.")
    else:
        identity = await resolver.resolve(remote_ip, dev_role_header=headers.get("x-vaultos-dev-role"))

    if identity is None or identity.role not in allowed_roles:
        role_label = "ADMIN" if allowed_roles == {"ADMIN"} else "Tailnet"
        raise WebSocketException(code=1008, reason=f"{role_label} identity required for WebSocket.")
    return identity


async def authenticate_websocket_admin(websocket: WebSocket) -> Identity:
    return await _authenticate_websocket(websocket, {"ADMIN"})


async def authenticate_websocket_tailnet(websocket: WebSocket) -> Identity:
    return await _authenticate_websocket(websocket, {"ADMIN", "MEMBER"})

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient
import pytest

from core.config import MemoryConfig, ServerConfig, StorageConfig, TailscaleConfig, VaultOSConfig
from main import create_app


@pytest.fixture()
def client(tmp_path: Path):
    repo_root = Path(__file__).resolve().parents[2]
    cfg = VaultOSConfig(
        repo_root=repo_root,
        server=ServerConfig(host="127.0.0.1", port=8480, dev_mode=True),
        storage=StorageConfig(
            data_dir=str(tmp_path / "vault_data"),
            database_filename="vaultos_device_telemetry_test.db",
            obsidian_subpath="storage/ObsidianVault",
        ),
        tailscale=TailscaleConfig(admin_logins=["owner@tailnet.local"]),
        memory=MemoryConfig(hindsight_url="http://127.0.0.1:19999", hindsight_bank_id="vaultos-telemetry-test"),
        watchdog={
            "fast_interval_seconds": 60,
            "enable_network_probes": False,
            "enable_web_terminal": False,
        },
    )
    app = create_app(cfg)
    app.state.vaultgate.enable_cli_funnel = False

    async def fake_cli_json(*args: str, timeout: float = 2.0):
        if args[:2] == ("status", "--json"):
            return {
                "Self": {
                    "ID": "node-host",
                    "HostName": "HOST-SERVER",
                    "TailscaleIPs": ["100.114.37.6"],
                    "UserID": "u1",
                },
                "User": {"u1": {"LoginName": "owner@tailnet.local"}},
            }
        if args[:2] == ("whois", "--json") and len(args) >= 3:
            ip = args[2]
            if ip == "100.107.251.51":
                return {
                    "Node": {"StableID": "node-laptop", "ComputedName": "my-laptop", "Hostinfo": {"Hostname": "MY-LAPTOP"}},
                    "UserProfile": {"LoginName": "owner@tailnet.local"},
                }
            if ip == "100.84.148.46":
                return {
                    "Node": {"StableID": "node-member", "ComputedName": "family-pc", "Hostinfo": {"Hostname": "FAMILY-PC"}},
                    "UserProfile": {"LoginName": "guest@tailnet.local"},
                }
        return None

    app.state.whois_resolver._run_tailscale_cli_json = AsyncMock(side_effect=fake_cli_json)
    with TestClient(app) as tc:
        yield tc


def test_per_device_telemetry_routing_and_rbac(client: TestClient):
    laptop_headers = {"X-Forwarded-For": "100.107.251.51"}
    member_headers = {"X-Forwarded-For": "100.84.148.46"}

    # 1. Host loopback shows host_server
    host_res = client.get("/api/watchdog/vitals")
    assert host_res.status_code == 200
    assert host_res.json()["telemetry_source"] == "host_server"

    # 2. Remote laptop without agent shows server_fallback
    fb_res = client.get("/api/watchdog/vitals", headers=laptop_headers)
    assert fb_res.status_code == 200
    assert fb_res.json()["telemetry_source"] == "server_fallback"
    assert fb_res.json()["server_hostname"] == "HOST-SERVER"

    # 3. Laptop posts its own telemetry
    post_res = client.post(
        "/api/watchdog/device-telemetry",
        headers=laptop_headers,
        json={
            "device_name": "MY-LAPTOP",
            "os": "Windows 11 Pro",
            "cpu_percent": 37.5,
            "cpu_per_core": [30.0, 45.0],
            "ram_used_percent": 61.2,
            "ram_total_gb": 16.0,
            "swap_used_percent": 12.0,
            "disk_vault_free_gb": 212.4,
            "disk_vault_total_gb": 512.0,
            "disk_smart_healthy": True,
            "disk_smart_summary": "Healthy (1 physical disk(s))",
            "power_source": "BATTERY_UPS",
            "battery_percent": 78.0,
            "lan_gateway_ping_ms": 2.4,
            "isp_wan_ping_ms": 14.2,
            "top_processes": [{"pid": 1234, "name": "chrome", "cpu_percent": 12.1, "memory_percent": 9.5}],
        },
    )
    assert post_res.status_code == 200
    assert post_res.json()["accepted"] is True

    # 4. Laptop now sees its own telemetry on /api/watchdog/vitals and /api/spine/status
    dev_res = client.get("/api/watchdog/vitals", headers=laptop_headers)
    assert dev_res.status_code == 200
    dev_data = dev_res.json()
    assert dev_data["telemetry_source"] == "client_agent"
    assert dev_data["device_hostname"] == "MY-LAPTOP"
    assert dev_data["cpu_percent"] == 37.5
    assert dev_data["battery_percent"] == 78.0
    assert dev_data["top_processes"][0]["name"] == "chrome"

    status_res = client.get("/api/spine/status", headers=laptop_headers)
    assert status_res.status_code == 200
    assert status_res.json()["host"]["telemetry_source"] == "client_agent"
    assert status_res.json()["host"]["cpu_percent"] == 37.5
    assert status_res.json()["host"]["disk_free_gb"] == 212.4

    # 5. Laptop can explicitly request host server telemetry via ?scope=server
    srv_res = client.get("/api/watchdog/vitals?scope=server", headers=laptop_headers)
    assert srv_res.status_code == 200
    assert srv_res.json()["telemetry_source"] == "host_server"

    # 6. MEMBER telemetry redacts top_processes
    client.post(
        "/api/watchdog/device-telemetry",
        headers=member_headers,
        json={
            "device_name": "FAMILY-PC",
            "os": "Windows 11 Home",
            "cpu_percent": 19.0,
            "ram_used_percent": 40.0,
            "ram_total_gb": 8.0,
            "disk_vault_free_gb": 100.0,
            "disk_vault_total_gb": 256.0,
            "top_processes": [{"pid": 999, "name": "secretproc", "cpu_percent": 5.0, "memory_percent": 4.0}],
        },
    )
    mem_res = client.get("/api/watchdog/vitals", headers=member_headers)
    assert mem_res.status_code == 200
    assert mem_res.json()["telemetry_source"] == "client_agent"
    assert "top_processes" not in mem_res.json()

    # 7. Agent script download replaces URL cleanly
    script_res = client.get(
        "/api/watchdog/agent-script",
        headers={"Host": "example-host.ts.net:8480"},
    )
    assert script_res.status_code == 200
    assert "https://example-host.ts.net:8480" in script_res.text

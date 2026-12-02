"""VaultOS (TailCore) Companion CLI (`vlt`)."""
from __future__ import annotations

import argparse
import getpass
import json
import os
from pathlib import Path
import sys

import httpx


def _base_url(cli_url: str | None) -> str:
    return (cli_url or os.environ.get("VAULTOS_URL") or "http://127.0.0.1:8480").rstrip("/")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="vlt", description="VaultOS Companion CLI over Tailscale")
    parser.add_argument("--url", default=None, help="VaultOS server URL (default: $VAULTOS_URL or http://127.0.0.1:8480)")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="Show VaultOS Spine & Watchdog status")

    p_clip = sub.add_parser("clip", help="Drop text or URL to ClipDrop")
    p_clip.add_argument("text", help="Text or URL to drop")

    p_share = sub.add_parser("share", help="Create a VaultGate Funnel share")
    p_share.add_argument("path", help="Relative Home Vault path")
    p_share.add_argument("--ttl", type=int, default=60, help="TTL in minutes (max 10080)")
    p_share.add_argument("--pin", default=None, help="Optional 4-6 digit PIN")

    p_wake = sub.add_parser("wake", help="Send Wake-on-LAN Magic Packet")
    p_wake.add_argument("mac", nargs="?", default=None, help="Optional MAC address (defaults to Main PC)")

    p_secret = sub.add_parser("secret", help="Dead-Drop encrypted secret operations")
    sec_sub = p_secret.add_subparsers(dest="secret_cmd", required=True)
    p_pull = sec_sub.add_parser("pull", help="Pull .env bundle for a project scope")
    p_pull.add_argument("--project", required=True, help="Dead-Drop project_scope")
    p_pull.add_argument("--out", default=None, help="Optional output file path (e.g. .env)")

    p_dev = sub.add_parser("dev", help="DevBridge workspace context sync")
    dev_sub = p_dev.add_subparsers(dest="dev_cmd", required=True)
    p_sync = dev_sub.add_parser("sync", help="Pull synced Antigravity context files for a project")
    p_sync.add_argument("--project", required=True, help="Project scope name")
    p_sync.add_argument("--dir", default=".", help="Destination directory")

    p_focus = sub.add_parser("focus", help="Toggle NetLens Focus-Mode DNS Shield")
    p_focus.add_argument("duration", help="Duration in minutes (e.g. 60) or 'off'")

    p_dns = sub.add_parser("dns", help="Test NetLens DNS policy for a domain")
    p_dns.add_argument("domain", help="Hostname to evaluate (e.g. doubleclick.net)")

    args = parser.parse_args(argv)
    base = _base_url(args.url)

    with httpx.Client(base_url=base, timeout=15.0) as client:
        if args.cmd == "status":
            r = client.get("/api/spine/status")
            r.raise_for_status()
            print(json.dumps(r.json(), indent=2))
            return 0

        if args.cmd == "clip":
            is_url = args.text.startswith(("http://", "https://"))
            r = client.post("/api/clipdrop/drop", json={"clip_type": "URL" if is_url else "TEXT", "text_content": args.text})
            r.raise_for_status()
            print(json.dumps(r.json(), indent=2))
            return 0

        if args.cmd == "share":
            r = client.post(
                "/api/vaultgate/shares",
                json={"share_mode": "FILE_DOWNLOAD", "relative_vault_path": args.path, "ttl_minutes": args.ttl, "pin": args.pin},
            )
            r.raise_for_status()
            data = r.json()["share"]
            print(f"Local URL:  {base}{data['local_url']}")
            print(f"Public URL: {data['public_url']}")
            return 0

        if args.cmd == "wake":
            payload = {"mac_address": args.mac} if args.mac else {}
            r = client.post("/api/lan/wake-main-pc", json=payload)
            r.raise_for_status()
            print(json.dumps(r.json(), indent=2))
            return 0

        if args.cmd == "secret" and args.secret_cmd == "pull":
            r = client.get("/api/deaddrop/dotenv", params={"scope": args.project})
            if r.status_code == 423:
                pw = getpass.getpass("Dead-Drop Master Passphrase: ")
                u = client.post("/api/deaddrop/unlock", json={"passphrase": pw})
                u.raise_for_status()
                r = client.get("/api/deaddrop/dotenv", params={"scope": args.project})
            r.raise_for_status()
            dotenv_txt = r.json()["dotenv"]
            if args.out:
                Path(args.out).write_text(dotenv_txt, encoding="utf-8")
                try:
                    os.chmod(args.out, 0o600)
                except OSError:
                    pass
                print(f"Wrote {args.out}")
            else:
                sys.stdout.write(dotenv_txt)
            return 0

        if args.cmd == "dev" and args.dev_cmd == "sync":
            out_dir = Path(args.dir).resolve()
            offset = 0
            while True:
                r = client.get(f"/api/devbridge/context/{args.project}", params={"offset": offset, "limit": 50})
                r.raise_for_status()
                data = r.json()
                for f in data.get("files", []):
                    dest = (out_dir / f["relative_path"]).resolve()
                    if not dest.is_relative_to(out_dir):
                        continue
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_text(f["content"], encoding="utf-8")
                    print(f"Synced {f['relative_path']}")
                if not data.get("has_more") or data.get("next_offset") is None:
                    break
                offset = int(data["next_offset"])
            return 0

        if args.cmd == "focus":
            if str(args.duration).lower() in {"off", "stop", "0"}:
                r = client.post("/api/netlens/focus", json={"enabled": False, "duration_minutes": 1})
            else:
                r = client.post("/api/netlens/focus", json={"enabled": True, "duration_minutes": int(args.duration)})
            r.raise_for_status()
            print(json.dumps(r.json(), indent=2))
            return 0

        if args.cmd == "dns":
            r = client.post("/api/netlens/resolve-test", json={"domain": args.domain, "query_type": "A"})
            r.raise_for_status()
            print(json.dumps(r.json(), indent=2))
            return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())

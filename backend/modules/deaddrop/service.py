from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import secrets
import time
from typing import Any

from argon2.low_level import Type, hash_secret_raw
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from ulid import ULID

from core.config import VaultOSConfig, now_ist_iso
from core.database import DatabaseManager
from core.event_bus import EventBus, SystemEvent

_VERIFIER_PLAINTEXT = b"VAULTOS_DEADDROP_V1_VERIFIER"
_VERIFIER_AAD = b"vaultos:deaddrop:verifier"
_SCOPE_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_KEY_RE = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")


class DeadDropLockedError(PermissionError):
    pass


class DeadDropLockoutError(PermissionError):
    pass


class DeadDropService:
    """
    MOD-07: Zero-knowledge Argon2id + AES-256-GCM secret vault.
    STRICT ISOLATION: Never touches ObsidianVault, SQLite FTS5, Hindsight, or VaultGate Funnel.
    """

    def __init__(self, config: VaultOSConfig, db: DatabaseManager, event_bus: EventBus) -> None:
        self.config = config
        self.db = db
        self.event_bus = event_bus
        self._kek: bytearray | None = None
        self._unlocked_until: float = 0.0
        self._unlock_lock = asyncio.Lock()
        self._failed_unlock_attempts: int = 0
        self._lockout_until_mono: float = 0.0
        self._state_seq: int = 0

    def _derive_kek_sync(self, passphrase: str, salt: bytes) -> bytes:
        return hash_secret_raw(
            secret=passphrase.encode("utf-8"),
            salt=salt,
            time_cost=self.config.deaddrop.argon2_time_cost,
            memory_cost=self.config.deaddrop.argon2_memory_cost,
            parallelism=self.config.deaddrop.argon2_parallelism,
            hash_len=32,
            type=Type.ID,
        )

    @staticmethod
    def _derive_record_dek(kek: bytes, record_salt: bytes) -> bytes:
        hkdf = HKDF(
            algorithm=hashes.SHA256(),
            length=32,
            salt=record_salt,
            info=b"vaultos-deaddrop-dek-v1",
        )
        return hkdf.derive(kek)

    def _wipe_kek(self) -> None:
        if self._kek is not None:
            for i in range(len(self._kek)):
                self._kek[i] = 0
            self._kek = None
        self._unlocked_until = 0.0

    def is_unlocked(self) -> bool:
        if self._kek is None:
            return False
        if time.monotonic() >= self._unlocked_until:
            self._wipe_kek()
            return False
        return True

    def _require_kek(self) -> bytes:
        if not self.is_unlocked() or self._kek is None:
            raise DeadDropLockedError("Dead-Drop vault is locked. Unlock with your Master Passphrase first.")
        self._unlocked_until = time.monotonic() + self.config.deaddrop.session_ttl_seconds
        return bytes(self._kek)

    def lock(self, reason: str = "manual") -> dict[str, Any]:
        self._state_seq += 1
        was_unlocked = self._kek is not None
        self._wipe_kek()
        return {"locked": True, "was_unlocked": was_unlocked, "reason": reason}

    async def unlock(self, passphrase: str) -> dict[str, Any]:
        async with self._unlock_lock:
            now_m = time.monotonic()
            if now_m < self._lockout_until_mono:
                retry_s = max(1, int(self._lockout_until_mono - now_m))
                raise DeadDropLockoutError(
                    f"Too many failed Master Passphrase attempts. Vault unlock locked out for {retry_s}s."
                )

            if not passphrase or len(passphrase) < 8:
                raise ValueError("Master Passphrase must be at least 8 characters.")

            start_seq = self._state_seq
            meta_path = self.config.deaddrop_meta_path
            meta_path.parent.mkdir(parents=True, exist_ok=True)
            initialized_now = False

            if not meta_path.exists():
                salt = secrets.token_bytes(32)
                kek = await asyncio.to_thread(self._derive_kek_sync, passphrase, salt)
                if self._state_seq != start_seq:
                    raise DeadDropLockedError("Unlock superseded by a concurrent lock request.")
                v_nonce = secrets.token_bytes(12)
                v_ct = AESGCM(kek).encrypt(v_nonce, _VERIFIER_PLAINTEXT, _VERIFIER_AAD)
                meta = {
                    "version": 1,
                    "kdf": "argon2id",
                    "salt_b64": base64.b64encode(salt).decode("ascii"),
                    "verifier_nonce_b64": base64.b64encode(v_nonce).decode("ascii"),
                    "verifier_ct_b64": base64.b64encode(v_ct).decode("ascii"),
                    "created_at": now_ist_iso(),
                }
                tmp_meta = meta_path.with_suffix(".json.tmp")
                tmp_meta.write_text(json.dumps(meta, indent=2), encoding="utf-8")
                try:
                    os.chmod(tmp_meta, 0o600)
                except OSError:
                    pass
                os.replace(tmp_meta, meta_path)
                initialized_now = True
            else:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                salt = base64.b64decode(meta["salt_b64"])
                v_nonce = base64.b64decode(meta["verifier_nonce_b64"])
                v_ct = base64.b64decode(meta["verifier_ct_b64"])
                kek = await asyncio.to_thread(self._derive_kek_sync, passphrase, salt)
                try:
                    plain = AESGCM(kek).decrypt(v_nonce, v_ct, _VERIFIER_AAD)
                    if plain != _VERIFIER_PLAINTEXT:
                        raise ValueError("Invalid Master Passphrase.")
                except (InvalidTag, ValueError) as exc:
                    self._failed_unlock_attempts += 1
                    if self._failed_unlock_attempts >= 5:
                        self._lockout_until_mono = time.monotonic() + 60.0
                        self._failed_unlock_attempts = 0
                        await self.event_bus.emit(
                            SystemEvent(
                                source_module="deaddrop",
                                event_type="DEADDROP_UNLOCK_LOCKOUT",
                                severity="WARN",
                                payload={
                                    "message": "Dead-Drop Master Passphrase unlock locked out for 60s after 5 failed attempts."
                                },
                            )
                        )
                        raise DeadDropLockoutError(
                            "Too many failed Master Passphrase attempts. Vault unlock locked out for 60s."
                        ) from exc
                    raise ValueError("Invalid Master Passphrase.") from exc
                if self._state_seq != start_seq:
                    raise DeadDropLockedError("Unlock superseded by a concurrent lock request.")

            # Complete all fallible status/event work BEFORE publishing the unlocked KEK in RAM
            async with self.db.connect() as conn:
                cnt_row = await (await conn.execute("SELECT COUNT(*) FROM deaddrop_secrets")).fetchone()
                secret_count = int(cnt_row[0]) if cnt_row else 0
                cur = await conn.execute("SELECT DISTINCT project_scope FROM deaddrop_secrets ORDER BY project_scope ASC")
                scopes = [str(r["project_scope"]) for r in await cur.fetchall()]

            if self._state_seq != start_seq:
                raise DeadDropLockedError("Unlock superseded by a concurrent lock request.")

            await self.event_bus.emit(
                SystemEvent(
                    source_module="deaddrop",
                    event_type="VAULT_INITIALIZED" if initialized_now else "VAULT_UNLOCKED",
                    severity="INFO",
                    payload={"message": "Dead-Drop vault unlocked in volatile RAM (zero plaintext persisted)."},
                )
            )

            if self._state_seq != start_seq:
                raise DeadDropLockedError("Unlock superseded by a concurrent lock request.")

            self._failed_unlock_attempts = 0
            self._lockout_until_mono = 0.0
            self._wipe_kek()
            self._kek = bytearray(kek)
            ttl = self.config.deaddrop.session_ttl_seconds
            self._unlocked_until = time.monotonic() + ttl
            self._state_seq += 1

            return {
                "initialized": True,
                "unlocked": True,
                "expires_in_seconds": ttl,
                "session_ttl_seconds": ttl,
                "secret_count": secret_count,
                "scopes": scopes,
            }

    async def get_status(self) -> dict[str, Any]:
        unlocked = self.is_unlocked()
        ttl_remaining = max(0, int(self._unlocked_until - time.monotonic())) if unlocked else 0
        async with self.db.connect() as conn:
            cnt_row = await (await conn.execute("SELECT COUNT(*) FROM deaddrop_secrets")).fetchone()
            secret_count = int(cnt_row[0]) if cnt_row else 0
            cur = await conn.execute("SELECT DISTINCT project_scope FROM deaddrop_secrets ORDER BY project_scope ASC")
            scopes = [str(r["project_scope"]) for r in await cur.fetchall()]
        return {
            "initialized": self.config.deaddrop_meta_path.exists(),
            "unlocked": unlocked,
            "expires_in_seconds": ttl_remaining,
            "session_ttl_seconds": self.config.deaddrop.session_ttl_seconds,
            "secret_count": secret_count,
            "scopes": scopes,
        }

    async def list_secrets(self, project_scope: str | None = None) -> list[dict[str, Any]]:
        async with self.db.connect() as conn:
            if project_scope:
                cur = await conn.execute(
                    """
                    SELECT secret_id, project_scope, secret_key_name, secret_type,
                           created_at, updated_at, last_accessed_by_node
                    FROM deaddrop_secrets
                    WHERE project_scope = ?
                    ORDER BY project_scope ASC, secret_key_name ASC
                    """,
                    (project_scope.strip(),),
                )
            else:
                cur = await conn.execute(
                    """
                    SELECT secret_id, project_scope, secret_key_name, secret_type,
                           created_at, updated_at, last_accessed_by_node
                    FROM deaddrop_secrets
                    ORDER BY project_scope ASC, secret_key_name ASC
                    """
                )
            return [dict(r) for r in await cur.fetchall()]

    async def count_by_scope(self) -> dict[str, int]:
        async with self.db.connect() as conn:
            cur = await conn.execute(
                "SELECT project_scope, COUNT(*) AS cnt FROM deaddrop_secrets GROUP BY project_scope"
            )
            return {str(r["project_scope"]): int(r["cnt"]) for r in await cur.fetchall()}

    async def upsert_secret(
        self,
        project_scope: str,
        secret_key_name: str,
        plaintext_value: str,
        secret_type: str = "KEY_VALUE",
        node_id: str | None = None,
    ) -> dict[str, Any]:
        kek = self._require_kek()
        scope = project_scope.strip()
        key_name = secret_key_name.strip()
        if not _SCOPE_RE.match(scope):
            raise ValueError("project_scope must match ^[A-Za-z0-9._-]{1,64}$.")
        if not _KEY_RE.match(key_name):
            raise ValueError("secret_key_name must match ^[A-Za-z0-9_.-]{1,128}$.")
        if secret_type not in {"KEY_VALUE", "DOTENV_BUNDLE", "SSH_KEY", "RECOVERY_NOTE"}:
            raise ValueError("Unsupported secret_type.")
        if not plaintext_value:
            raise ValueError("plaintext_value cannot be empty.")

        now = now_ist_iso()
        async with self.db.connect() as conn:
            existing = await (
                await conn.execute(
                    "SELECT secret_id FROM deaddrop_secrets WHERE project_scope = ? AND secret_key_name = ?",
                    (scope, key_name),
                )
            ).fetchone()
            secret_id = str(existing["secret_id"]) if existing else f"sec_{ULID()}"

            record_salt = secrets.token_bytes(16)
            nonce = secrets.token_bytes(12)
            dek = self._derive_record_dek(kek, record_salt)
            aad = f"{secret_id}:{scope}:{key_name}".encode("utf-8")
            combined = AESGCM(dek).encrypt(nonce, plaintext_value.encode("utf-8"), aad)
            ciphertext, auth_tag = combined[:-16], combined[-16:]

            ct_b64 = base64.b64encode(ciphertext).decode("ascii")
            nonce_b64 = base64.b64encode(nonce).decode("ascii")
            tag_b64 = base64.b64encode(auth_tag).decode("ascii")
            salt_b64 = base64.b64encode(record_salt).decode("ascii")

            if existing:
                await conn.execute(
                    """
                    UPDATE deaddrop_secrets
                    SET secret_type = ?, ciphertext_b64 = ?, nonce_b64 = ?, auth_tag_b64 = ?,
                        salt_b64 = ?, updated_at = ?, last_accessed_by_node = ?
                    WHERE secret_id = ?
                    """,
                    (secret_type, ct_b64, nonce_b64, tag_b64, salt_b64, now, node_id, secret_id),
                )
            else:
                await conn.execute(
                    """
                    INSERT INTO deaddrop_secrets (
                        secret_id, project_scope, secret_key_name, secret_type,
                        ciphertext_b64, nonce_b64, auth_tag_b64, salt_b64,
                        created_at, updated_at, last_accessed_by_node
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        secret_id,
                        scope,
                        key_name,
                        secret_type,
                        ct_b64,
                        nonce_b64,
                        tag_b64,
                        salt_b64,
                        now,
                        now,
                        node_id,
                    ),
                )
            await conn.commit()

        return {
            "secret_id": secret_id,
            "project_scope": scope,
            "secret_key_name": key_name,
            "secret_type": secret_type,
            "updated_at": now,
        }

    def _decrypt_row(self, kek: bytes, row: dict[str, Any]) -> str:
        record_salt = base64.b64decode(row["salt_b64"])
        nonce = base64.b64decode(row["nonce_b64"])
        ciphertext = base64.b64decode(row["ciphertext_b64"])
        auth_tag = base64.b64decode(row["auth_tag_b64"])
        dek = self._derive_record_dek(kek, record_salt)
        aad = f"{row['secret_id']}:{row['project_scope']}:{row['secret_key_name']}".encode("utf-8")
        plain = AESGCM(dek).decrypt(nonce, ciphertext + auth_tag, aad)
        return plain.decode("utf-8")

    async def reveal_secret(self, secret_id: str, node_id: str | None = None) -> dict[str, Any]:
        kek = self._require_kek()
        async with self.db.connect() as conn:
            row = await (
                await conn.execute("SELECT * FROM deaddrop_secrets WHERE secret_id = ?", (secret_id,))
            ).fetchone()
            if not row:
                raise FileNotFoundError(f"Secret not found: {secret_id}")
            item = dict(row)
            value = self._decrypt_row(kek, item)
            await conn.execute(
                "UPDATE deaddrop_secrets SET last_accessed_by_node = ? WHERE secret_id = ?",
                (node_id, secret_id),
            )
            await conn.commit()

        return {
            "secret_id": item["secret_id"],
            "project_scope": item["project_scope"],
            "secret_key_name": item["secret_key_name"],
            "secret_type": item["secret_type"],
            "value": value,
        }

    async def export_dotenv(self, project_scope: str, node_id: str | None = None) -> dict[str, Any]:
        kek = self._require_kek()
        scope = project_scope.strip()
        async with self.db.connect() as conn:
            cur = await conn.execute(
                "SELECT * FROM deaddrop_secrets WHERE project_scope = ? ORDER BY secret_key_name ASC",
                (scope,),
            )
            rows = [dict(r) for r in await cur.fetchall()]
            if rows and node_id:
                await conn.execute(
                    "UPDATE deaddrop_secrets SET last_accessed_by_node = ? WHERE project_scope = ?",
                    (node_id, scope),
                )
                await conn.commit()

        lines: list[str] = []
        for r in rows:
            val = self._decrypt_row(kek, r)
            if r["secret_type"] == "DOTENV_BUNDLE":
                lines.append(val.strip())
            elif r["secret_type"] == "KEY_VALUE":
                safe_val = val.replace("\\", "\\\\").replace('"', '\\"').replace("\r", "\\r").replace("\n", "\\n")
                lines.append(f'{r["secret_key_name"]}="{safe_val}"')

        return {
            "project_scope": scope,
            "count": len(rows),
            "dotenv": "\n".join(lines) + ("\n" if lines else ""),
        }

    async def delete_secret(self, secret_id: str) -> dict[str, Any]:
        self._require_kek()
        async with self.db.connect() as conn:
            cur = await conn.execute("DELETE FROM deaddrop_secrets WHERE secret_id = ?", (secret_id,))
            deleted = cur.rowcount > 0
            await conn.commit()
        if not deleted:
            raise FileNotFoundError(f"Secret not found: {secret_id}")
        return {"deleted": True, "secret_id": secret_id}

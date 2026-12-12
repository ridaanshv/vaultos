from __future__ import annotations

import os
from pathlib import Path
import re
import string
import subprocess
import tempfile
from typing import Any

import yaml

from core.config import VaultOSConfig

_SHARE_NAME_RE = re.compile(r"^[A-Za-z0-9 _-]+$")
_SHARE_NAME_MAX_LEN = 40
_DRIVE_ROOT_RE = re.compile(r"^[a-z]:\\$", re.IGNORECASE)
_ABS_WIN_PATH_RE = re.compile(r"^[a-zA-Z]:[\\/]")

_RESERVED_DEVICE_NAMES = frozenset(
    {
        "CON", "PRN", "AUX", "NUL",
        "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9",
        "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9",
    }
)

_HIDDEN_BROWSE_FOLDER_NAMES = frozenset(
    {
        "windows",
        "program files",
        "program files (x86)",
        "programdata",
        "$recycle.bin",
        "system volume information",
        "appdata",
        "recovery",
        "msocache",
        "perflogs",
        "$winreagent",
        "documents and settings",
    }
)


class ShareBrowseError(Exception):
    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


def _normalize_path(p: str | Path) -> str:
    raw = str(p or "").strip()
    if not raw:
        return ""
    resolved = os.path.abspath(raw)
    if os.name == "nt":
        drive, rest = os.path.splitdrive(resolved)
        if drive and rest in {"\\", "/", ""}:
            return f"{drive.lower()}\\"
        return resolved.rstrip("\\/").lower()
    return "/" if resolved == "/" else resolved.rstrip("/")


def _is_drive_or_fs_root(norm_path: str) -> bool:
    if os.name == "nt":
        return bool(_DRIVE_ROOT_RE.match(norm_path))
    return norm_path == "/"


def _is_subpath(child_norm: str, parent_norm: str) -> bool:
    if not child_norm or not parent_norm:
        return False
    if _is_drive_or_fs_root(parent_norm):
        return child_norm != parent_norm and child_norm.startswith(parent_norm)
    sep = "\\" if os.name == "nt" else "/"
    return child_norm.startswith(parent_norm + sep)


def _is_same_or_subpath(child_norm: str, parent_norm: str) -> bool:
    return bool(child_norm and parent_norm and (child_norm == parent_norm or _is_subpath(child_norm, parent_norm)))


def validate_share_name(name: Any) -> tuple[bool, str]:
    if not isinstance(name, str):
        return False, "Share display name must be a string."
    if "\x00" in name:
        return False, "Share display name contains an invalid null byte."
    trimmed = name.strip()
    if not trimmed:
        return False, "Share display name cannot be empty."
    if len(trimmed) > _SHARE_NAME_MAX_LEN:
        return False, f'Share display name "{trimmed}" exceeds maximum length of {_SHARE_NAME_MAX_LEN} characters.'
    if not _SHARE_NAME_RE.match(trimmed):
        return (
            False,
            f'Share display name "{trimmed}" is invalid. Use only letters, numbers, spaces, hyphens, and underscores.',
        )
    return True, trimmed


def _check_raw_path_syntax(raw_path: Any) -> str | None:
    if not isinstance(raw_path, str) or not raw_path.strip():
        return "Folder path must be a non-empty string."
    if "\x00" in raw_path:
        return "Folder path contains an invalid null byte."
    if raw_path.endswith(".") or raw_path.endswith(" "):
        return "Folder path cannot end with a trailing dot or space."
    trimmed = raw_path.strip()
    if trimmed.startswith("\\\\") or trimmed.startswith("//"):
        return "UNC network paths are not allowed. Specify a local drive path."
    if os.name == "nt":
        if not _ABS_WIN_PATH_RE.match(trimmed):
            return "Folder path must be an absolute Windows drive path (for example D:\\Vault)."
        if ":" in trimmed[2:]:
            return "Folder path cannot contain Alternate Data Streams (:)."
        after_root = trimmed[3:]
    else:
        if not trimmed.startswith("/"):
            return "Folder path must be an absolute path."
        after_root = trimmed.lstrip("/")

    for seg in [s for s in re.split(r"[\\/]+", after_root) if s]:
        if seg.endswith(".") or seg.endswith(" "):
            return f'Path segment "{seg}" cannot have a trailing dot or space.'
        base = seg.split(".", 1)[0].upper()
        if base in _RESERVED_DEVICE_NAMES:
            return f'Path segment "{seg}" is a reserved Windows device name.'
    return None


def _check_segments_safety(abs_path: str) -> str | None:
    after_root = abs_path[3:] if os.name == "nt" else abs_path.lstrip("/")
    for seg in [s for s in re.split(r"[\\/]+", after_root) if s]:
        if seg.endswith(".") or seg.endswith(" "):
            return f'Canonical path segment "{seg}" has a trailing dot or space.'
        base = seg.split(".", 1)[0].upper()
        if base in _RESERVED_DEVICE_NAMES:
            return f'Canonical path segment "{seg}" is a reserved Windows device name.'
        lower = seg.lower()
        if lower in {"$recycle.bin", "system volume information"}:
            return f'Cannot share system directory "{seg}".'
    return None


def _forbidden_system_trees() -> list[str]:
    if os.name == "nt":
        raw = [
            os.environ.get("SystemRoot") or "C:\\Windows",
            os.environ.get("ProgramFiles") or "C:\\Program Files",
            os.environ.get("ProgramFiles(x86)") or "C:\\Program Files (x86)",
            os.environ.get("ProgramData") or "C:\\ProgramData",
            "C:\\Windows",
            "C:\\Program Files",
            "C:\\Program Files (x86)",
            "C:\\ProgramData",
            "C:\\Recovery",
            "C:\\$Recycle.Bin",
            "C:\\System Volume Information",
        ]
        return [_normalize_path(p) for p in raw if p]
    return [_normalize_path(p) for p in ("/etc", "/usr", "/bin", "/sbin", "/boot", "/proc", "/sys", "/dev", "/var")]


def _temp_dir_norms() -> tuple[str, str]:
    tmp = tempfile.gettempdir()
    norm_tmp = _normalize_path(tmp)
    try:
        real_tmp = _normalize_path(os.path.realpath(tmp))
    except OSError:
        real_tmp = norm_tmp
    return norm_tmp, real_tmp


def _user_profile_norms() -> list[str]:
    cands = [os.path.expanduser("~"), os.environ.get("USERPROFILE", "")]
    return list(dict.fromkeys(_normalize_path(c) for c in cands if c))


def _check_path_against_policy(
    norm_target: str,
    display_target: str,
    repo_root: Path,
    data_dir: Path,
) -> str | None:
    if _is_drive_or_fs_root(norm_target):
        return f'Target "{display_target}" is a drive root. Refusing to share. Choose a subfolder instead.'

    if os.name == "nt":
        users_root = "c:\\users"
        if norm_target == users_root:
            return f'Target "{display_target}" is the C:\\Users root. Share a specific subfolder instead.'
        profiles = _user_profile_norms()
        for prof in profiles:
            if norm_target == prof:
                return f'Target "{display_target}" is a user profile root. Share a specific subfolder instead.'
        if _is_subpath(norm_target, users_root) and profiles:
            if not any(_is_same_or_subpath(norm_target, p) for p in profiles):
                return f'Target "{display_target}" overlaps with another user profile directory.'

        tmp_norm, real_tmp_norm = _temp_dir_norms()
        for prof in profiles:
            appdata = f"{prof}\\appdata"
            if _is_same_or_subpath(norm_target, appdata):
                if not (_is_same_or_subpath(norm_target, tmp_norm) or _is_same_or_subpath(norm_target, real_tmp_norm)):
                    return f'Target "{display_target}" overlaps with a protected AppData directory.'

    for sys_tree in _forbidden_system_trees():
        if _is_same_or_subpath(norm_target, sys_tree):
            return f'Target "{display_target}" overlaps with a protected system directory.'

    proj_norms = {_normalize_path(repo_root)}
    try:
        proj_norms.add(_normalize_path(repo_root.resolve()))
    except OSError:
        pass
    for proj in proj_norms:
        if _is_same_or_subpath(norm_target, proj) or _is_subpath(proj, norm_target):
            return f'Target "{display_target}" overlaps with the protected VaultOS application directory.'

    data_norms = {_normalize_path(data_dir)}
    try:
        data_norms.add(_normalize_path(data_dir.resolve()))
    except OSError:
        pass
    for dd in data_norms:
        if _is_same_or_subpath(norm_target, dd) or _is_subpath(dd, norm_target):
            return f'Target "{display_target}" overlaps with the protected VaultOS data directory.'

    return None


def validate_share_path(
    raw_path: str,
    *,
    repo_root: Path,
    data_dir: Path,
) -> dict[str, Any]:
    syntax_err = _check_raw_path_syntax(raw_path)
    if syntax_err:
        return {"valid": False, "error": syntax_err}

    resolved = os.path.abspath(raw_path.strip())
    seg_err = _check_segments_safety(resolved)
    if seg_err:
        return {"valid": False, "error": seg_err}

    policy_err = _check_path_against_policy(_normalize_path(resolved), resolved, repo_root, data_dir)
    if policy_err:
        return {"valid": False, "error": policy_err}

    p = Path(resolved)
    if not p.exists():
        return {"valid": False, "error": f'Folder "{resolved}" does not exist.'}
    if not p.is_dir():
        return {"valid": False, "error": f'Path "{resolved}" is not a directory.'}

    real_path = os.path.realpath(resolved)
    if real_path.startswith("\\\\?\\"):
        real_path = real_path[4:]
        if real_path.upper().startswith("UNC\\"):
            return {"valid": False, "error": "Folder resolves to a network UNC path, which is not allowed."}
    elif real_path.startswith("\\\\") or real_path.startswith("//"):
        return {"valid": False, "error": "Folder resolves to a network UNC path, which is not allowed."}

    real_seg_err = _check_segments_safety(real_path)
    if real_seg_err:
        return {"valid": False, "error": real_seg_err}

    real_policy_err = _check_path_against_policy(_normalize_path(real_path), real_path, repo_root, data_dir)
    if real_policy_err:
        return {"valid": False, "error": real_policy_err}

    return {"valid": True, "configured_path": resolved, "real_path": real_path}


def validate_candidate_share(
    name: str,
    raw_path: str,
    *,
    repo_root: Path,
    data_dir: Path,
    existing_roots: dict[str, str],
) -> dict[str, Any]:
    ok_name, name_or_err = validate_share_name(name)
    if not ok_name:
        return {"valid": False, "error": name_or_err}
    clean_name = name_or_err

    for ex_name in existing_roots:
        if ex_name.strip().lower() == clean_name.lower():
            return {"valid": False, "error": f'A shared folder named "{clean_name}" already exists.'}

    path_check = validate_share_path(raw_path, repo_root=repo_root, data_dir=data_dir)
    if not path_check["valid"]:
        return path_check

    cand_real = _normalize_path(path_check["real_path"])
    cand_conf = _normalize_path(path_check["configured_path"])

    for ex_name, ex_raw in existing_roots.items():
        ex_conf = _normalize_path(ex_raw)
        try:
            ex_real = _normalize_path(os.path.realpath(ex_raw))
        except OSError:
            ex_real = ex_conf
        if cand_real == ex_real or cand_conf == ex_conf:
            return {"valid": False, "error": f'This folder is already shared as "{ex_name}".'}
        if _is_subpath(cand_real, ex_real):
            return {
                "valid": False,
                "error": f'Cannot share "{path_check["real_path"]}" because it is inside existing shared folder "{ex_name}".',
            }
        if _is_subpath(ex_real, cand_real):
            return {
                "valid": False,
                "error": f'Cannot share "{path_check["real_path"]}" because it contains existing shared folder "{ex_name}".',
            }

    return {
        "valid": True,
        "name": clean_name,
        "configured_path": path_check["configured_path"],
        "real_path": path_check["real_path"],
    }


def _is_browse_denied(norm_dir: str, repo_root: Path, data_dir: Path) -> str | None:
    for sys_tree in _forbidden_system_trees():
        if _is_same_or_subpath(norm_dir, sys_tree):
            return "Browsing into protected system folders is not allowed."

    if os.name == "nt":
        for seg in [s for s in re.split(r"[\\/]+", norm_dir[3:]) if s]:
            if seg.lower() in {"$recycle.bin", "system volume information"}:
                return "Browsing into system folders is not allowed."

        users_root = "c:\\users"
        profiles = _user_profile_norms()
        if _is_subpath(norm_dir, users_root) and profiles:
            if not any(_is_same_or_subpath(norm_dir, p) for p in profiles):
                return "Browsing into another user profile is not allowed."

        tmp_norm, real_tmp_norm = _temp_dir_norms()
        for prof in profiles:
            appdata = f"{prof}\\appdata"
            if _is_same_or_subpath(norm_dir, appdata):
                if not (_is_same_or_subpath(norm_dir, tmp_norm) or _is_same_or_subpath(norm_dir, real_tmp_norm)):
                    return "Browsing into AppData is not allowed."

    if _is_same_or_subpath(norm_dir, _normalize_path(repo_root)):
        return "Browsing inside the VaultOS application directory is not allowed."
    if _is_same_or_subpath(norm_dir, _normalize_path(data_dir)):
        return "Browsing inside the VaultOS data directory is not allowed."
    return None


def list_safe_subfolders(raw_dir_path: str, *, repo_root: Path, data_dir: Path) -> dict[str, Any]:
    if not raw_dir_path or not raw_dir_path.strip():
        entries: list[dict[str, str]] = []
        if os.name == "nt":
            for letter in string.ascii_uppercase[2:]:  # C..Z
                root_p = f"{letter}:\\"
                if os.path.exists(root_p):
                    entries.append({"name": f"{letter}:", "path": root_p, "type": "drive"})
        else:
            entries.append({"name": "/", "path": "/", "type": "drive"})
        return {"currentPath": "", "parentPath": None, "entries": entries}

    norm_in = raw_dir_path.strip()
    if os.name == "nt" and re.match(r"^[a-zA-Z]:$", norm_in):
        norm_in = f"{norm_in}\\"

    syntax_err = _check_raw_path_syntax(norm_in)
    if syntax_err:
        raise ShareBrowseError(syntax_err, status_code=400)

    resolved = os.path.abspath(norm_in)
    deny_err = _is_browse_denied(_normalize_path(resolved), repo_root, data_dir)
    if deny_err:
        raise ShareBrowseError(deny_err, status_code=403)

    p = Path(resolved)
    if not p.exists():
        raise ShareBrowseError("Directory does not exist.", status_code=404)
    if not p.is_dir():
        raise ShareBrowseError("Path is not a directory.", status_code=400)

    real_dir = os.path.realpath(resolved)
    if real_dir.startswith("\\\\?\\"):
        real_dir = real_dir[4:]
    real_deny = _is_browse_denied(_normalize_path(real_dir), repo_root, data_dir)
    if real_deny:
        raise ShareBrowseError(real_deny, status_code=403)

    profiles = _user_profile_norms()
    is_users_root = os.name == "nt" and _normalize_path(real_dir) == "c:\\users"

    entries = []
    try:
        children = list(Path(real_dir).iterdir())
    except OSError as exc:
        raise ShareBrowseError("Permission denied reading directory.", status_code=403) from exc

    for child in children:
        if not child.is_dir():
            continue
        name = child.name
        if name.startswith(".") or name.startswith("$") or name.lower() in _HIDDEN_BROWSE_FOLDER_NAMES:
            continue
        child_full = str(child)
        norm_child = _normalize_path(child_full)
        if is_users_root and profiles and norm_child not in profiles:
            continue
        if _is_browse_denied(norm_child, repo_root, data_dir):
            continue
        try:
            child_real = os.path.realpath(child_full)
            if child_real.startswith("\\\\?\\"):
                child_real = child_real[4:]
        except OSError:
            continue
        if _is_browse_denied(_normalize_path(child_real), repo_root, data_dir):
            continue
        entries.append({"name": name, "path": child_full, "type": "folder"})

    entries.sort(key=lambda e: e["name"].lower())
    is_fs_root = _is_drive_or_fs_root(_normalize_path(real_dir))
    parent_path = "" if is_fs_root else str(Path(real_dir).parent)
    return {"currentPath": real_dir, "parentPath": parent_path, "entries": entries}


def persist_home_vault_roots(config: VaultOSConfig, new_roots: dict[str, str]) -> Path:
    """Persist updated storage.home_vault_roots to config/vaultos.yaml atomically."""
    clean_roots = {k: str(v).replace("\\", "/") for k, v in new_roots.items()}
    config.storage.home_vault_roots = clean_roots

    target_yaml = config.config_file_path or (config.repo_root / "config" / "vaultos.yaml")
    data: dict[str, Any] = {}
    if target_yaml.exists():
        loaded = yaml.safe_load(target_yaml.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            data = loaded
    else:
        example_yaml = config.repo_root / "config" / "vaultos.example.yaml"
        if example_yaml.exists():
            loaded = yaml.safe_load(example_yaml.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded

    if "storage" not in data or not isinstance(data["storage"], dict):
        data["storage"] = {}
    data["storage"]["home_vault_roots"] = clean_roots

    target_yaml.parent.mkdir(parents=True, exist_ok=True)
    tmp = target_yaml.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    os.replace(tmp, target_yaml)
    return target_yaml


def sync_mount_junctions(roots: dict[str, str], mount_dir_raw: str) -> dict[str, list[str]]:
    """Sync Windows NTFS directory junctions inside mount_dir for optional Explorer SMB mount."""
    synced: list[str] = []
    removed: list[str] = []
    if os.name != "nt" or not mount_dir_raw.strip():
        return {"synced": synced, "removed": removed}

    mount_dir = Path(mount_dir_raw.strip())
    mount_dir.mkdir(parents=True, exist_ok=True)
    desired = {name: os.path.abspath(target) for name, target in roots.items()}

    for entry in mount_dir.iterdir():
        if entry.name not in desired:
            try:
                if entry.is_symlink() or (entry.is_dir() and bool(entry.stat().st_file_attributes & 0x400)):
                    subprocess.run(["cmd", "/c", "rmdir", str(entry)], check=False, capture_output=True)
                    removed.append(entry.name)
            except OSError:
                continue

    for name, target in desired.items():
        if not os.path.isdir(target):
            continue
        link_path = mount_dir / name
        if link_path.exists():
            continue
        res = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link_path), target],
            check=False,
            capture_output=True,
        )
        if res.returncode == 0:
            synced.append(name)

    return {"synced": synced, "removed": removed}

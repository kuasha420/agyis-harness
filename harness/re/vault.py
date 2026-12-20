# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Immutable chmod 0444 PCAP Capture Vault & Overwrite Guard (ADR-028, PSL-RE-001)."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import sys
import tempfile
from typing import Any, Dict, List, Optional, Tuple

from harness.re.pcap_diff import iter_capture_frames
from harness.re.scaffold import get_dirtyroom_root
from harness.utils.state import atomic_write_json, utc_now_iso

_HASH_CHUNK_BYTES = 65536
_WRITE_TOOL_NAMES = frozenset({
    "write_file",
    "edit_file",
    "create_file",
    "replace_file_content",
    "multi_replace_file_content",
    "write_to_file",
    "delete_file",
})
_PATH_ARG_KEYS = ("Path", "path", "TargetFile", "target_file", "file_path", "filename", "dest", "destination")
_VAULT_PATH_RE = re.compile(r"(?:^|[\s'\"=/\\])(?:\.?dirtyroom[\\/])?pcaps[\\/]vault(?:[\\/]|$|\s|['\"])", re.I)
_VAULT_SEG_SPLIT_RE = re.compile(r"(?:&&|\|\||[;\n|])")
_REDIRECT_TO_VAULT_RE = re.compile(r"(?:1|2|&)?>>?\|?\s*['\"]?[^\s'\"]*pcaps[\\/]vault", re.I)
_MUTATOR_CMDS = frozenset({"rm", "mv", "chmod", "chown", "truncate", "shred", "unlink", "tee", "editcap"})
_CAPTURE_WRITE_CMDS = frozenset({"tshark", "tcpdump", "dumpcap"})
_COPY_CMDS = frozenset({"cp", "install"})


def _resolve_vault_dir(dirtyroom_root: Optional[Path] = None) -> Path:
    root = Path(dirtyroom_root) if dirtyroom_root is not None else get_dirtyroom_root()
    if root is None:
        raise ValueError("No .dirtyroom root found; pass dirtyroom_root or run 'agyis re init'.")
    return root / "pcaps" / "vault"


def _validate_safe_filename(name: str) -> str:
    if not name or name in (".", "..") or "/" in name or "\\" in name or "\x00" in name:
        raise ValueError(f"Unsafe capture filename '{name}'.")
    return name


def _load_manifest(vault_dir: Path) -> Dict[str, Any]:
    manifest_path = vault_dir / "vault_manifest.json"
    if not manifest_path.is_file():
        return {"schema_version": 1, "captures": {}}
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("captures"), dict):
            return data
    except (OSError, json.JSONDecodeError, ValueError):
        pass
    return {"schema_version": 1, "captures": {}}


def _hash_file(path: Path) -> Tuple[str, int]:
    h = hashlib.sha256()
    size = 0
    with open(path, "rb") as f:
        while True:
            chunk = f.read(_HASH_CHUNK_BYTES)
            if not chunk:
                break
            h.update(chunk)
            size += len(chunk)
    return h.hexdigest(), size


def _copy_readonly_atomic(src: Path, dest: Path) -> None:
    tmp_path: Optional[Path] = None
    try:
        with tempfile.NamedTemporaryFile(dir=dest.parent, prefix=".vault_stage_", delete=False) as tmp:
            tmp_path = Path(tmp.name)
            with open(src, "rb") as fin:
                while True:
                    chunk = fin.read(_HASH_CHUNK_BYTES)
                    if not chunk:
                        break
                    tmp.write(chunk)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.chmod(tmp_path, 0o444)
        os.replace(tmp_path, dest)
        tmp_path = None
    finally:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def register_capture(
    pcap_path: Path | str,
    *,
    label: str = "",
    notes: str = "",
    dirtyroom_root: Optional[Path] = None,
) -> Dict[str, Any]:
    """Register a capture in the immutable chmod 0444 vault and update vault_manifest.json."""
    src = Path(pcap_path)
    if not src.is_file() or src.is_symlink():
        return {"ok": False, "error": f"Capture file not found or is a symlink: '{src}'"}
    try:
        vault_dir = _resolve_vault_dir(dirtyroom_root)
        safe_name = _validate_safe_filename(src.name)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}

    vault_dir.mkdir(parents=True, exist_ok=True)
    sha256, size_bytes = _hash_file(src)
    manifest = _load_manifest(vault_dir)
    dest = vault_dir / safe_name

    if dest.exists():
        existing_sha, _ = _hash_file(dest)
        if existing_sha == sha256:
            return {
                "ok": True,
                "already_registered": True,
                "vault_path": str(dest),
                "entry": manifest["captures"].get(safe_name, {"filename": safe_name, "sha256": existing_sha}),
            }
        return {
            "ok": False,
            "error": (
                f"Refusing to overwrite existing vaulted capture '{safe_name}' with different content "
                f"(existing={existing_sha[:12]}..., incoming={sha256[:12]}...)"
            ),
        }

    packet_count = sum(1 for _ in iter_capture_frames(src))
    _copy_readonly_atomic(src, dest)
    entry = {
        "filename": safe_name,
        "sha256": sha256,
        "size_bytes": size_bytes,
        "packet_count": packet_count,
        "label": label,
        "notes": notes,
        "mode": "0o444",
        "registered_at": utc_now_iso(),
    }
    manifest["schema_version"] = 1
    manifest["captures"][safe_name] = entry
    atomic_write_json(vault_dir / "vault_manifest.json", manifest, indent=2, trailing_newline=True)
    return {"ok": True, "already_registered": False, "vault_path": str(dest), "entry": entry}


def list_captures(dirtyroom_root: Optional[Path] = None) -> Dict[str, Any]:
    """List vaulted captures with live existence and readonly (0444) bit status."""
    try:
        vault_dir = _resolve_vault_dir(dirtyroom_root)
    except ValueError as exc:
        return {"ok": False, "error": str(exc), "captures": [], "count": 0}
    manifest = _load_manifest(vault_dir)
    captures: List[Dict[str, Any]] = []
    for name in sorted(manifest["captures"]):
        entry = dict(manifest["captures"][name])
        fpath = vault_dir / name
        exists = fpath.exists() and not fpath.is_symlink()
        entry["exists"] = exists
        entry["readonly"] = bool(exists and (fpath.stat().st_mode & 0o222) == 0)
        captures.append(entry)
    return {"ok": True, "vault_dir": str(vault_dir), "count": len(captures), "captures": captures}


def verify_captures(
    filename: Optional[str] = None,
    dirtyroom_root: Optional[Path] = None,
) -> Dict[str, Any]:
    """Verify existence, byte size, zero write bits, and SHA-256 of vaulted captures."""
    try:
        vault_dir = _resolve_vault_dir(dirtyroom_root)
        if filename is not None:
            _validate_safe_filename(filename)
    except ValueError as exc:
        return {"ok": False, "error": str(exc), "verified": 0, "failed": 1, "results": []}

    manifest = _load_manifest(vault_dir)
    targets = [filename] if filename is not None else sorted(manifest["captures"])
    results: List[Dict[str, Any]] = []
    verified = failed = 0

    for name in targets:
        entry = manifest["captures"].get(name)
        issues: List[str] = []
        if entry is None:
            issues.append("not registered in vault_manifest.json")
        else:
            fpath = vault_dir / name
            if not fpath.exists() or fpath.is_symlink():
                issues.append("missing or replaced by symlink")
            else:
                st = fpath.stat()
                if st.st_size != entry.get("size_bytes"):
                    issues.append(f"size mismatch ({st.st_size} != {entry.get('size_bytes')})")
                if (st.st_mode & 0o222) != 0:
                    issues.append(f"writable mode detected ({oct(st.st_mode & 0o777)})")
                live_sha, _ = _hash_file(fpath)
                if live_sha != entry.get("sha256"):
                    issues.append(f"sha256 mismatch ({live_sha[:12]} != {str(entry.get('sha256'))[:12]})")
        ok = not issues
        if ok:
            verified += 1
        else:
            failed += 1
        results.append({"filename": name, "ok": ok, "issues": issues})

    return {"ok": failed == 0, "vault_dir": str(vault_dir), "verified": verified, "failed": failed, "results": results}


def _segment_mutates_vault(seg: str) -> Optional[str]:
    if not _VAULT_PATH_RE.search(seg):
        return None
    if _REDIRECT_TO_VAULT_RE.search(seg):
        return "shell redirection into immutable capture vault"
    try:
        tokens = shlex.split(seg, posix=True)
    except ValueError:
        tokens = seg.split()
    if not tokens:
        return None
    exe = os.path.basename(tokens[0]).lower()
    if exe in _MUTATOR_CMDS:
        return f"'{exe}' targeting immutable capture vault"
    if exe == "sed" and any(t == "-i" or t.startswith("-i") or t == "--in-place" for t in tokens[1:]):
        return "'sed -i' targeting immutable capture vault"
    if exe == "dd" and any(t.lower().startswith("of=") and _VAULT_PATH_RE.search(t[3:]) for t in tokens[1:]):
        return "'dd of=' targeting immutable capture vault"
    if exe in _CAPTURE_WRITE_CMDS:
        for i, tok in enumerate(tokens[1:], 1):
            if tok in ("-w", "--write") and i + 1 < len(tokens) and _VAULT_PATH_RE.search(tokens[i + 1]):
                return f"'{exe} -w' targeting immutable capture vault"
            if tok.startswith("--write=") and _VAULT_PATH_RE.search(tok.split("=", 1)[1]):
                return f"'{exe} --write=' targeting immutable capture vault"
    if exe in _COPY_CMDS:
        non_flags = [t for t in tokens[1:] if not t.startswith("-")]
        if len(non_flags) >= 2 and _VAULT_PATH_RE.search(non_flags[-1]):
            return f"'{exe}' destination targets immutable capture vault"
    return None


def check_vault_mutation_guard(
    tool_name: str,
    tool_args: Dict[str, Any],
    cmd: str = "",
) -> Optional[Dict[str, Any]]:
    """Deny shell commands or file-write tools that attempt to mutate pcaps/vault/."""
    t_low = (tool_name or "").strip().lower()
    if t_low in _WRITE_TOOL_NAMES and isinstance(tool_args, dict):
        for key in _PATH_ARG_KEYS:
            val = tool_args.get(key)
            if isinstance(val, str) and _VAULT_PATH_RE.search(val):
                return {
                    "decision": "deny",
                    "reason": f"Immutable capture vault guard: '{t_low}' cannot modify '{val}'.",
                }
        return None

    command_str = cmd or (
        str(tool_args.get("CommandLine") or tool_args.get("command") or "")
        if isinstance(tool_args, dict)
        else ""
    )
    if not command_str or not _VAULT_PATH_RE.search(command_str):
        return None
    for seg in _VAULT_SEG_SPLIT_RE.split(command_str):
        hit = _segment_mutates_vault(seg.strip())
        if hit:
            return {
                "decision": "deny",
                "reason": f"Immutable capture vault guard: blocked {hit} (use 'agyis re capture verify|list' or read-only tools).",
            }
    return None


def execute_cmd_capture(args: argparse.Namespace) -> int:
    """CLI handler for `agyis re capture {register,list,verify}`."""
    action = getattr(args, "capture_action", None) or getattr(args, "action", "list")
    use_json = bool(getattr(args, "json", False))

    if action == "register":
        target = getattr(args, "file", None) or getattr(args, "path", None)
        if not target:
            sys.stderr.write("Error: capture file path is required for 'register'.\n")
            return 1
        res = register_capture(target, label=getattr(args, "label", "") or "", notes=getattr(args, "notes", "") or "")
        print(json.dumps(res, indent=2) if use_json else (res.get("error") or f"registered {res['entry']['filename']} (sha256={res['entry']['sha256'][:12]})"))
        return 0 if res.get("ok") else 1

    if action == "verify":
        res = verify_captures(filename=getattr(args, "file", None) or getattr(args, "filename", None))
        if use_json:
            print(json.dumps(res, indent=2))
        else:
            print(f"vault verify: {res['verified']} ok, {res['failed']} failed")
            for item in res["results"]:
                if not item["ok"]:
                    print(f"  FAIL {item['filename']}: {', '.join(item['issues'])}")
        return 0 if res.get("ok") else 1

    res = list_captures()
    if use_json:
        print(json.dumps(res, indent=2))
    else:
        print(f"vault ({res['count']} capture(s)):")
        for c in res["captures"]:
            state = "ro" if c["readonly"] else ("WRITABLE" if c["exists"] else "MISSING")
            print(f"  {c['filename']}  {c['size_bytes']}B  {c.get('packet_count', '?')} pkts  [{state}]  {c['sha256'][:12]}")
    return 0 if res.get("ok") else 1


__all__ = [
    "check_vault_mutation_guard",
    "execute_cmd_capture",
    "list_captures",
    "register_capture",
    "verify_captures",
]

# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Zero-Token Per-CID Read Ledger & Bounded Zlib Snapshot Ring Buffer (v2.2 D2).

Implements Layers 1 & 2 of the PostToolUse read_file compactor:
- Compaction-epoch detection via direct `?mode=ro` SQLite `step_type = 23`
  query on the conversation DB (<0.4ms, fail-open `(0, -1)`).
- Bounded `zlib` snapshot ring buffer obeying `ReadCompactorPolicy`
  (`max_snapshot_files`, `max_snapshot_bytes`) with deterministic LRU eviction.
- Layer 1: Unchanged re-read dedup stub (~110B) matching `(mtime_ns, size_bytes, sha256)`.
- Escape Hatch: Consecutive-read force-hydrate bypassing stubbing so the model is never trapped.
- Layer 2: Changed-file unified diff stub when diff ratio < `diff_stub_max_ratio` (0.40).
"""

from __future__ import annotations

from dataclasses import dataclass
import difflib
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
from typing import Any, Dict, List, Optional, Tuple
import zlib

from harness.policy.models import ReadCompactorPolicy
from harness.utils.context import get_app_data_dir_candidates
from harness.utils.state import (
    atomic_write_bytes,
    atomic_write_json,
    get_state_dir,
    sanitize_conv_id,
)

_LEDGER_VERSION = 1
_SQLITE_TIMEOUT_SECONDS = 0.01
_PATH_ARG_KEYS = (
    "Path",
    "AbsolutePath",
    "path",
    "file_path",
    "FilePath",
    "target_file",
    "TargetFile",
)
_START_LINE_KEYS = ("StartLine", "start_line", "startLine")
_END_LINE_KEYS = ("EndLine", "end_line", "endLine")
_BYTE_OFFSET_KEYS = ("ByteOffset", "byte_offset", "byteOffset")
_BINARY_OPTION_KEYS = (
    "DocumentOptions",
    "ImageOptions",
    "AudioOptions",
    "VideoOptions",
    "SpreadsheetOptions",
)


@dataclass(frozen=True)
class ReadRequest:
    """Normalized read_file / view_file target and line-slice metadata."""

    raw_path: str
    canonical_path: str
    display_path: str
    start_line: Optional[int]
    end_line: Optional[int]
    byte_offset: Optional[int]
    is_sliced: bool
    is_binary_option: bool
    entry_key: str
    lines_label: str


@dataclass(frozen=True)
class ReadEvaluation:
    """Outcome of Layers 1 & 2 read-ledger evaluation for a single read_file call."""

    action: str  # "dedup" | "diff" | "force_hydrate" | "pass" | "bypass"
    output: str
    epoch: Tuple[int, int]
    invalidated: bool
    saved_bytes: int
    request: Optional[ReadRequest]


def _coerce_opt_int(val: Any) -> Optional[int]:
    if val is None or isinstance(val, bool):
        return None
    try:
        return int(val)
    except (TypeError, ValueError):
        return None


def _normalize_cid_stem(conv_id: str) -> str:
    cid = (conv_id or "").strip()
    for suffix in (".db", ".pb", ".jsonl"):
        if cid.endswith(suffix):
            cid = cid[: -len(suffix)]
    return cid


def _resolve_conversation_db(
    conv_id: str,
    *,
    db_dir: Optional[Path] = None,
    db_path: Optional[Path] = None,
) -> Optional[Path]:
    """Resolves conversation SQLite DB path (.db or .pb) fail-open."""
    if db_path is not None:
        cand = Path(db_path)
        return cand if cand.is_file() else None

    norm_cid = _normalize_cid_stem(conv_id)
    if not norm_cid or norm_cid == "default":
        return None

    candidate_dirs: List[Path] = []
    if db_dir is not None:
        candidate_dirs.append(Path(db_dir))
    else:
        env_dir = (
            os.environ.get("AGYIS_CONVERSATIONS_DIR")
            or os.environ.get("ANTIGRAVITY_CONVERSATIONS_DIR")
            or os.environ.get("GEMINI_CONVERSATIONS_DIR")
        )
        if env_dir and env_dir.strip():
            candidate_dirs.append(Path(env_dir.strip()))
        else:
            env_app = (os.environ.get("ANTIGRAVITY_APP_DATA_DIR") or "").strip()
            if env_app:
                candidate_dirs.append(Path(env_app) / "conversations")
            else:
                for app_dir in get_app_data_dir_candidates():
                    candidate_dirs.append(app_dir / "conversations")
                candidate_dirs.append(Path.home() / ".gemini" / "antigravity" / "conversations")

    for base in candidate_dirs:
        for ext in (".db", ".pb"):
            cand = base / f"{norm_cid}{ext}"
            try:
                if cand.is_file():
                    return cand
            except OSError:
                continue

    try:
        direct = Path(conv_id)
        if direct.is_file():
            return direct
    except OSError:
        pass
    return None


def detect_compaction_epoch(
    conv_id: str,
    *,
    db_dir: Optional[Path] = None,
    db_path: Optional[Path] = None,
) -> Tuple[int, int]:
    """Detects `(checkpoint_count, max_checkpoint_idx)` via direct `?mode=ro` SQLite query.

    Uses `SELECT COUNT(*), COALESCE(MAX(idx), -1) FROM steps WHERE step_type = 23`
    (with fallback to `step_index` if a schema uses `step_index`). Fail-open `(0, -1)`
    when DB is missing, unreadable, or locked.
    """
    resolved = _resolve_conversation_db(conv_id, db_dir=db_dir, db_path=db_path)
    if resolved is None:
        return (0, -1)

    conn: Optional[sqlite3.Connection] = None
    try:
        uri = f"{resolved.resolve().as_uri()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=_SQLITE_TIMEOUT_SECONDS)
        cur = conn.cursor()
        try:
            row = cur.execute(
                "SELECT COUNT(*), COALESCE(MAX(idx), -1) FROM steps WHERE step_type = 23"
            ).fetchone()
        except sqlite3.OperationalError as exc:
            if "no such column: idx" in str(exc).lower():
                row = cur.execute(
                    "SELECT COUNT(*), COALESCE(MAX(step_index), -1) FROM steps WHERE step_type = 23"
                ).fetchone()
            else:
                return (0, -1)
        if not row:
            return (0, -1)
        return (int(row[0] or 0), int(row[1] if row[1] is not None else -1))
    except (sqlite3.Error, OSError, ValueError):
        return (0, -1)
    finally:
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass


def extract_read_request(
    payload: Dict[str, Any],
    *,
    workspace_dir: Optional[Path] = None,
) -> Optional[ReadRequest]:
    """Extracts normalized path and slice parameters from a PostToolUse read_file payload."""
    tc = payload.get("toolCall") if isinstance(payload.get("toolCall"), dict) else {}
    args = tc.get("args") if isinstance(tc.get("args"), dict) else (
        tc.get("arguments") if isinstance(tc.get("arguments"), dict) else {}
    )

    raw_path = ""
    for src in (args, payload):
        if not isinstance(src, dict):
            continue
        for key in _PATH_ARG_KEYS:
            val = src.get(key)
            if isinstance(val, str) and val.strip():
                raw_path = val.strip()
                break
        if raw_path:
            break
    if not raw_path:
        return None

    start_line = next(
        (_coerce_opt_int(args.get(k)) for k in _START_LINE_KEYS if args.get(k) is not None),
        None,
    )
    end_line = next(
        (_coerce_opt_int(args.get(k)) for k in _END_LINE_KEYS if args.get(k) is not None),
        None,
    )
    byte_offset = next(
        (_coerce_opt_int(args.get(k)) for k in _BYTE_OFFSET_KEYS if args.get(k) is not None),
        None,
    )
    is_binary_option = any(args.get(k) is not None for k in _BINARY_OPTION_KEYS)
    is_sliced = (start_line is not None) or (end_line is not None) or (byte_offset is not None)

    path_obj = Path(raw_path)
    if not path_obj.is_absolute() and workspace_dir is not None:
        canonical = os.path.normpath(str(workspace_dir / path_obj))
    else:
        canonical = os.path.normpath(str(path_obj))

    display = raw_path
    if workspace_dir is not None:
        try:
            rel = os.path.relpath(canonical, str(workspace_dir))
            if not rel.startswith(".."):
                display = rel
        except ValueError:
            pass

    if start_line is not None and end_line is not None:
        lines_label = f"{start_line}-{end_line}"
    elif start_line is not None:
        lines_label = f"{start_line}-eof"
    elif end_line is not None:
        lines_label = f"1-{end_line}"
    else:
        lines_label = "all"
    if byte_offset is not None:
        lines_label = f"{lines_label}@b{byte_offset}"

    entry_key = f"{canonical}|{start_line if start_line is not None else ''}:{end_line if end_line is not None else ''}:{byte_offset if byte_offset is not None else ''}"
    return ReadRequest(
        raw_path=raw_path,
        canonical_path=canonical,
        display_path=display,
        start_line=start_line,
        end_line=end_line,
        byte_offset=byte_offset,
        is_sliced=is_sliced,
        is_binary_option=is_binary_option,
        entry_key=entry_key,
        lines_label=lines_label,
    )


def _ledger_paths(state_dir: Path, conv_id: str) -> Tuple[Path, Path, Path]:
    safe_cid = sanitize_conv_id(conv_id, default="default")
    root = state_dir / "read_ledger" / safe_cid
    return root, root / "index.json", root / "snaps"


def _empty_ledger(conv_id: str, epoch: Tuple[int, int]) -> Dict[str, Any]:
    return {
        "version": _LEDGER_VERSION,
        "cid": conv_id,
        "epoch": [epoch[0], epoch[1]],
        "entries": {},
        "lru_order": [],
        "total_snapshot_bytes": 0,
    }


def _load_ledger(index_path: Path, conv_id: str, epoch: Tuple[int, int]) -> Tuple[Dict[str, Any], bool]:
    """Loads persisted ledger JSON; returns (ledger_dict, epoch_changed)."""
    if not index_path.is_file():
        return _empty_ledger(conv_id, epoch), False
    try:
        raw = json.loads(index_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict) or raw.get("version") != _LEDGER_VERSION:
            return _empty_ledger(conv_id, epoch), True
        stored_epoch = raw.get("epoch")
        if not isinstance(stored_epoch, list) or len(stored_epoch) != 2 or tuple(stored_epoch) != epoch:
            return _empty_ledger(conv_id, epoch), True
        if not isinstance(raw.get("entries"), dict) or not isinstance(raw.get("lru_order"), list):
            return _empty_ledger(conv_id, epoch), True
        return raw, False
    except (OSError, json.JSONDecodeError, ValueError, TypeError) as exc:
        sys.stderr.write(f"[AGYIS READ LEDGER] Warning: Resetting unreadable ledger '{index_path}': {exc}\n")
        return _empty_ledger(conv_id, epoch), True


def _clear_snapshots_dir(snaps_dir: Path) -> None:
    if not snaps_dir.is_dir():
        return
    try:
        for child in snaps_dir.iterdir():
            if child.is_file():
                try:
                    child.unlink()
                except OSError:
                    pass
    except OSError:
        pass


def _touch_lru(ledger: Dict[str, Any], key: str) -> None:
    lru: List[str] = ledger["lru_order"]
    if key in lru:
        lru.remove(key)
    lru.append(key)


def _snapshot_filename(entry_key: str) -> str:
    return hashlib.sha256(entry_key.encode("utf-8", errors="replace")).hexdigest()[:24] + ".zlib"


def _read_snapshot_text(snaps_dir: Path, entry: Dict[str, Any]) -> Optional[str]:
    snap_name = entry.get("snapshot_file")
    if not isinstance(snap_name, str) or not snap_name:
        return None
    snap_path = snaps_dir / snap_name
    if not snap_path.is_file():
        return None
    try:
        compressed = snap_path.read_bytes()
        return zlib.decompress(compressed).decode("utf-8", errors="replace")
    except (OSError, zlib.error):
        return None


def _store_snapshot_and_evict(
    ledger: Dict[str, Any],
    snaps_dir: Path,
    entry_key: str,
    entry: Dict[str, Any],
    raw_bytes: bytes,
    *,
    max_snapshot_files: int,
    max_snapshot_bytes: int,
) -> None:
    """Stores zlib-compressed snapshot and enforces deterministic LRU file/byte caps."""
    entries: Dict[str, Dict[str, Any]] = ledger["entries"]
    lru: List[str] = ledger["lru_order"]

    old_entry = entries.get(entry_key)
    old_bytes = int(old_entry.get("snapshot_bytes") or 0) if isinstance(old_entry, dict) else 0
    old_file = old_entry.get("snapshot_file") if isinstance(old_entry, dict) else None
    total_bytes = max(0, int(ledger.get("total_snapshot_bytes") or 0) - old_bytes)

    compressed = zlib.compress(raw_bytes, level=6)
    comp_len = len(compressed)

    if comp_len <= max_snapshot_bytes:
        snap_name = _snapshot_filename(entry_key)
        try:
            snaps_dir.mkdir(parents=True, exist_ok=True)
            atomic_write_bytes(snaps_dir / snap_name, compressed, fsync=False)
            entry["snapshot_file"] = snap_name
            entry["snapshot_bytes"] = comp_len
            total_bytes += comp_len
        except OSError as exc:
            sys.stderr.write(f"[AGYIS READ LEDGER] Warning: Failed writing snapshot '{snap_name}': {exc}\n")
            entry["snapshot_file"] = None
            entry["snapshot_bytes"] = 0
    else:
        if isinstance(old_file, str) and old_file:
            try:
                (snaps_dir / old_file).unlink(missing_ok=True)
            except OSError:
                pass
        entry["snapshot_file"] = None
        entry["snapshot_bytes"] = 0

    entries[entry_key] = entry
    _touch_lru(ledger, entry_key)

    # Deterministic LRU eviction: evict oldest keys until both count and byte caps hold.
    idx = 0
    while (len(entries) > max_snapshot_files or total_bytes > max_snapshot_bytes) and idx < len(lru):
        victim_key = lru[idx]
        if victim_key == entry_key and len(entries) > 1:
            idx += 1
            continue
        lru.pop(idx)
        victim = entries.pop(victim_key, None)
        if isinstance(victim, dict):
            v_bytes = int(victim.get("snapshot_bytes") or 0)
            total_bytes = max(0, total_bytes - v_bytes)
            v_file = victim.get("snapshot_file")
            if isinstance(v_file, str) and v_file:
                try:
                    (snaps_dir / v_file).unlink(missing_ok=True)
                except OSError:
                    pass

    # Sync lru_order and recompute exact tracked snapshot bytes for strict accounting invariant.
    ledger["lru_order"] = [k for k in lru if k in entries]
    ledger["total_snapshot_bytes"] = sum(
        int(e.get("snapshot_bytes") or 0)
        for e in entries.values()
        if isinstance(e, dict)
    )


def _persist_ledger(index_path: Path, ledger: Dict[str, Any]) -> None:
    try:
        index_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(index_path, ledger, fsync=False)
    except OSError as exc:
        sys.stderr.write(f"[AGYIS READ LEDGER] Warning: Failed persisting ledger '{index_path}': {exc}\n")


def _compute_fingerprint(canonical_path: str, raw_bytes: bytes) -> Tuple[int, int, str]:
    sha = hashlib.sha256(raw_bytes).hexdigest()
    try:
        st = os.stat(canonical_path)
        return int(st.st_mtime_ns), int(st.st_size), sha
    except OSError:
        return -1, len(raw_bytes), sha


def _build_diff_stub(
    prev_text: str,
    raw_output: str,
    raw_bytes_len: int,
    display_path: str,
    max_ratio: float,
) -> Optional[Tuple[str, int]]:
    """Computes a bounded unified diff stub if its size is strictly below max_ratio of raw."""
    basename = os.path.basename(display_path) or "file"
    diff_lines = list(
        difflib.unified_diff(
            prev_text.splitlines(keepends=True),
            raw_output.splitlines(keepends=True),
            fromfile=f"a/{basename}",
            tofile=f"b/{basename}",
            n=3,
        )
    )
    if not diff_lines:
        return None
    diff_body = "".join(diff_lines)
    body_bytes = len(diff_body.encode("utf-8", errors="replace"))
    est_saved = max(0, raw_bytes_len - body_bytes)
    header = f"[AGYIS:READ_DIFF path={display_path} saved_bytes={est_saved}]\n"
    actual_saved = max(0, raw_bytes_len - (len(header.encode("utf-8", errors="replace")) + body_bytes))
    header = f"[AGYIS:READ_DIFF path={display_path} saved_bytes={actual_saved}]\n"
    stub = header + diff_body
    if len(stub) < len(raw_output) * max_ratio and len(stub) < len(raw_output):
        return stub, actual_saved
    return None


def evaluate_read(
    payload: Dict[str, Any],
    *,
    raw_output: str,
    conv_id: str,
    step_idx: int,
    policy: Optional[ReadCompactorPolicy] = None,
    state_dir: Optional[Path] = None,
    workspace_dir: Optional[Path] = None,
    db_dir: Optional[Path] = None,
    db_path: Optional[Path] = None,
) -> ReadEvaluation:
    """Evaluates Layers 1 & 2 (dedup, consecutive force-hydrate, unified diff) for read_file."""
    eff_policy = policy or ReadCompactorPolicy()
    req = extract_read_request(payload, workspace_dir=workspace_dir)
    if not eff_policy.enabled or req is None or req.is_binary_option or not raw_output:
        return ReadEvaluation(
            action="bypass",
            output=raw_output,
            epoch=(0, -1),
            invalidated=False,
            saved_bytes=0,
            request=req,
        )

    target_state_dir = state_dir or get_state_dir()
    epoch = detect_compaction_epoch(conv_id, db_dir=db_dir, db_path=db_path)
    _, index_path, snaps_dir = _ledger_paths(target_state_dir, conv_id)
    ledger, invalidated = _load_ledger(index_path, conv_id, epoch)
    if invalidated:
        _clear_snapshots_dir(snaps_dir)

    raw_bytes = raw_output.encode("utf-8", errors="replace")
    mtime_ns, size_bytes, content_sha = _compute_fingerprint(req.canonical_path, raw_bytes)
    entries: Dict[str, Dict[str, Any]] = ledger["entries"]
    existing = entries.get(req.entry_key)

    # Escape Hatch: consecutive unchanged re-read after dedup/diff stub -> force-hydrate raw content.
    if (
        isinstance(existing, dict)
        and existing.get("last_action") in ("dedup", "diff")
        and existing.get("sha256") == content_sha
    ):
        fresh_entry = {
            "path": req.canonical_path,
            "start_line": req.start_line,
            "end_line": req.end_line,
            "byte_offset": req.byte_offset,
            "mtime_ns": mtime_ns,
            "size_bytes": size_bytes,
            "sha256": content_sha,
            "hydrated_step": step_idx,
            "last_action": "force_hydrate",
        }
        _store_snapshot_and_evict(
            ledger,
            snaps_dir,
            req.entry_key,
            fresh_entry,
            raw_bytes,
            max_snapshot_files=eff_policy.max_snapshot_files,
            max_snapshot_bytes=eff_policy.max_snapshot_bytes,
        )
        _persist_ledger(index_path, ledger)
        return ReadEvaluation(
            action="force_hydrate",
            output=raw_output,
            epoch=epoch,
            invalidated=invalidated,
            saved_bytes=0,
            request=req,
        )

    # Layer 1: unchanged re-read dedup stub (~110B).
    if (
        eff_policy.dedup_enabled
        and isinstance(existing, dict)
        and existing.get("mtime_ns") == mtime_ns
        and existing.get("size_bytes") == size_bytes
        and existing.get("sha256") == content_sha
    ):
        unchanged_since = int(existing.get("hydrated_step") or 0)
        stub = (
            f"[AGYIS:READ_DEDUP path={req.display_path} lines={req.lines_label} "
            f'unchanged_since_step={unchanged_since} tip="re-read again to force full content"]'
        )
        if len(stub) < len(raw_output):
            existing["last_action"] = "dedup"
            _touch_lru(ledger, req.entry_key)
            _persist_ledger(index_path, ledger)
            saved = max(0, len(raw_bytes) - len(stub.encode("utf-8", errors="replace")))
            return ReadEvaluation(
                action="dedup",
                output=stub,
                epoch=epoch,
                invalidated=invalidated,
                saved_bytes=saved,
                request=req,
            )
        existing["last_action"] = "raw"
        _touch_lru(ledger, req.entry_key)
        _persist_ledger(index_path, ledger)
        return ReadEvaluation(
            action="pass",
            output=raw_output,
            epoch=epoch,
            invalidated=invalidated,
            saved_bytes=0,
            request=req,
        )

    # Layer 2: changed-file unified diff stub when ratio < diff_stub_max_ratio.
    if isinstance(existing, dict) and existing.get("sha256") != content_sha:
        prev_text = _read_snapshot_text(snaps_dir, existing)
        if prev_text is not None:
            diff_res = _build_diff_stub(
                prev_text,
                raw_output,
                len(raw_bytes),
                req.display_path,
                eff_policy.diff_stub_max_ratio,
            )
            if diff_res is not None:
                diff_stub, saved_bytes = diff_res
                diff_entry = {
                    "path": req.canonical_path,
                    "start_line": req.start_line,
                    "end_line": req.end_line,
                    "byte_offset": req.byte_offset,
                    "mtime_ns": mtime_ns,
                    "size_bytes": size_bytes,
                    "sha256": content_sha,
                    "hydrated_step": step_idx,
                    "last_action": "diff",
                }
                _store_snapshot_and_evict(
                    ledger,
                    snaps_dir,
                    req.entry_key,
                    diff_entry,
                    raw_bytes,
                    max_snapshot_files=eff_policy.max_snapshot_files,
                    max_snapshot_bytes=eff_policy.max_snapshot_bytes,
                )
                _persist_ledger(index_path, ledger)
                return ReadEvaluation(
                    action="diff",
                    output=diff_stub,
                    epoch=epoch,
                    invalidated=invalidated,
                    saved_bytes=saved_bytes,
                    request=req,
                )

    # First read, post-compact fresh read, or diff above ratio threshold -> store snapshot & pass.
    new_entry = {
        "path": req.canonical_path,
        "start_line": req.start_line,
        "end_line": req.end_line,
        "byte_offset": req.byte_offset,
        "mtime_ns": mtime_ns,
        "size_bytes": size_bytes,
        "sha256": content_sha,
        "hydrated_step": step_idx,
        "last_action": "raw",
    }
    _store_snapshot_and_evict(
        ledger,
        snaps_dir,
        req.entry_key,
        new_entry,
        raw_bytes,
        max_snapshot_files=eff_policy.max_snapshot_files,
        max_snapshot_bytes=eff_policy.max_snapshot_bytes,
    )
    _persist_ledger(index_path, ledger)
    return ReadEvaluation(
        action="pass",
        output=raw_output,
        epoch=epoch,
        invalidated=invalidated,
        saved_bytes=0,
        request=req,
    )


__all__ = [
    "ReadEvaluation",
    "ReadRequest",
    "detect_compaction_epoch",
    "evaluate_read",
    "extract_read_request",
]

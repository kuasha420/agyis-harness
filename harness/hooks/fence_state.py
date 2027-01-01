# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Verification State Lifecycle & Brain Directory Resolution for Completion Fence Hook (ADR-022).
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import hmac
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from typing import List, Optional

from harness.discovery import is_git_repo
from harness.hooks.fence_classifiers import (
    DECLARATIVE_SPEC_EXTENSIONS,
    TIER_RANKS,
    is_artifact_or_scratch_path,
    is_cleanroom_contract_file,
    is_code_file,
)
from harness.utils.git import collect_tree_sig_blobs, find_git_root, run_git_stdout
from harness.utils.state import get_state_dir

_ORIG_GET_STATE_DIR = get_state_dir
_TEST_RECEIPTS_FILENAME = "test_verification_receipts.json"
_MAX_TEST_RECEIPT_ENTRIES = 16
_DEFAULT_TEST_RECEIPT_MAX_AGE_S = 600.0
_MAX_UNTRACKED_HASH_FILES = 256
_MAX_UNTRACKED_FILE_BYTES = 4 * 1024 * 1024
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")


def _resolve_state_dir(state_dir: Path | None) -> Path:
    """Resolves state directory while honoring monkeypatches on fence_state or completion_fence_hook."""
    if state_dir is not None:
        return Path(state_dir)
    if get_state_dir is not _ORIG_GET_STATE_DIR:
        return Path(get_state_dir())
    facade = sys.modules.get("harness.hooks.completion_fence_hook")
    if facade is not None:
        facade_fn = getattr(facade, "get_state_dir", None)
        if callable(facade_fn) and facade_fn is not _ORIG_GET_STATE_DIR:
            return Path(facade_fn())
    return Path(get_state_dir())


def _has_explicit_state_override(state_dir: Path | None = None) -> bool:
    """Return True when state_dir is explicitly pinned via arg, env var, or test monkeypatch."""
    if state_dir is not None:
        return True
    if (os.environ.get("AGYIS_HARNESS_STATE_DIR") or "").strip():
        return True
    if get_state_dir is not _ORIG_GET_STATE_DIR:
        return True
    facade = sys.modules.get("harness.hooks.completion_fence_hook")
    if facade is not None:
        facade_fn = getattr(facade, "get_state_dir", None)
        if callable(facade_fn) and facade_fn is not _ORIG_GET_STATE_DIR:
            return True
    return False


def _repo_receipt_filename(repo_root: Path | str) -> str:
    """Return the deterministic repo-scoped mutation receipt filename."""
    digest = hashlib.sha256(str(Path(repo_root).resolve()).encode()).hexdigest()[:16]
    return f"mutation_receipt_{digest}.json"


def _iter_bridge_state_dirs(primary_dir: Path, explicit_override: bool) -> List[Path]:
    """Return deduplicated state dirs to bridge repo-scoped receipts across PLUGIN_DATA / /tmp."""
    if explicit_override:
        return [primary_dir]
    uid = os.getuid() if hasattr(os, "getuid") else 0
    candidates = [
        primary_dir,
        Path.home() / ".gemini" / "antigravity" / "plugin_data" / "agyis-harness" / "state",
        Path(f"/tmp/agyis_harness_state_{uid}"),
    ]
    result: List[Path] = []
    seen: set[Path] = set()
    for idx, cand in enumerate(candidates):
        if idx > 0 and not cand.is_dir():
            continue
        try:
            resolved = cand.resolve()
        except OSError:
            resolved = Path(os.path.abspath(str(cand)))
        if resolved not in seen:
            seen.add(resolved)
            result.append(cand)
    return result


def save_repo_mutation_receipt(
    repo_root: Path | str,
    receipt: Optional[dict],
    state_dir: Path | None = None,
) -> None:
    """Persist or clear a repo-scoped mutation receipt across bridged state directories."""
    from harness.utils.state import atomic_write_json

    primary_dir = _resolve_state_dir(state_dir)
    explicit_override = _has_explicit_state_override(state_dir)
    fname = _repo_receipt_filename(repo_root)
    for target_dir in _iter_bridge_state_dirs(primary_dir, explicit_override):
        receipt_path = target_dir / fname
        if isinstance(receipt, dict):
            try:
                atomic_write_json(receipt_path, receipt, indent=2)
            except OSError:
                try:
                    receipt_path.write_text(json.dumps(receipt, indent=2), encoding="utf-8")
                except OSError:
                    pass
        else:
            try:
                if receipt_path.exists():
                    receipt_path.unlink()
            except OSError:
                pass


def load_repo_mutation_receipt(
    repo_root: Path | str,
    state_dir: Path | None = None,
) -> Optional[dict]:
    """Load a repo-scoped mutation receipt from bridged state directories, if present."""
    primary_dir = _resolve_state_dir(state_dir)
    explicit_override = _has_explicit_state_override(state_dir)
    fname = _repo_receipt_filename(repo_root)
    for target_dir in _iter_bridge_state_dirs(primary_dir, explicit_override):
        receipt_path = target_dir / fname
        if not receipt_path.is_file():
            continue
        try:
            data = json.loads(receipt_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except (OSError, json.JSONDecodeError, ValueError):
            continue
    return None


def _resolve_git_repo_root(repo_root: Path | str) -> Optional[Path]:
    """Resolve canonical git repository or linked worktree root, returning None outside git."""
    try:
        target = Path(repo_root).expanduser().resolve()
    except (OSError, ValueError):
        return None
    target = target.parent if target.is_file() else target
    return find_git_root(target) if target.is_dir() else None


def _run_git_bytes(args: List[str], cwd: Path, timeout: float = 5.0) -> Optional[bytes]:
    """Run a bounded read-only git command returning raw stdout bytes on exit 0, else None."""
    try:
        proc = subprocess.run(
            ["git", "--no-optional-locks", *args], cwd=str(cwd),
            stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout, check=False,
        )
    except (subprocess.SubprocessError, OSError):
        return None
    return proc.stdout if proc.returncode == 0 else None


def compute_repo_tree_sig(repo_root: Path | str) -> Optional[str]:
    """Compute SHA-256 over HEAD, porcelain status, working diff, staged diff, and untracked files."""
    top = _resolve_git_repo_root(repo_root)
    if top is None:
        return None
    blobs = collect_tree_sig_blobs(top, _run_git_bytes)
    if blobs is None:
        return None
    head_b, status_b, diff_head_b, diff_cached_b = blobs
    hasher = hashlib.sha256()
    for label, blob in ((b"HEAD", head_b), (b"STATUS", status_b), (b"DIFF_HEAD", diff_head_b), (b"DIFF_CACHED", diff_cached_b)):
        hasher.update(label + b"\x00" + str(len(blob)).encode("ascii") + b"\x00" + blob + b"\x00")
    tokens = status_b.split(b"\x00")

    idx, hashed = 0, 0
    while idx < len(tokens) and hashed < _MAX_UNTRACKED_HASH_FILES:
        entry = tokens[idx]
        idx += 1
        if len(entry) < 4:
            continue
        xy = entry[:2]
        if xy[:1] in (b"R", b"C") or xy[1:2] in (b"R", b"C"):
            idx += 1
            continue
        if xy != b"??":
            continue
        rel_b = entry[3:]
        cand = top / os.fsdecode(rel_b)
        hasher.update(b"UNTRACKED\x00" + rel_b + b"\x00")
        try:
            if cand.is_symlink():
                link_b = os.fsencode(os.readlink(cand))
                hasher.update(b"L\x00" + str(len(link_b)).encode("ascii") + b"\x00" + link_b + b"\x00")
            elif cand.is_file():
                st = cand.stat()
                hasher.update(f"F:{st.st_size}:".encode("ascii"))
                rem = _MAX_UNTRACKED_FILE_BYTES
                with cand.open("rb") as fh:
                    while rem > 0 and (chunk := fh.read(min(65536, rem))):
                        hasher.update(chunk)
                        rem -= len(chunk)
                if st.st_size > _MAX_UNTRACKED_FILE_BYTES:
                    hasher.update(f":MTIME:{st.st_mtime_ns}".encode("ascii"))
                hasher.update(b"\x00")
        except OSError:
            hasher.update(b"ERR\x00")
        hashed += 1
    return hasher.hexdigest()


def _finite_ts(raw_ts: object) -> Optional[float]:
    if isinstance(raw_ts, (int, float)) and not isinstance(raw_ts, bool):
        val = float(raw_ts)
        return val if math.isfinite(val) else None
    return None


def _load_test_receipts_map(receipt_path: Path) -> dict[str, dict]:
    """Load bounded repo_root -> receipt mapping from test_verification_receipts.json."""
    if not receipt_path.is_file() or receipt_path.is_symlink():
        return {}
    try:
        raw = json.loads(receipt_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return {}
    entries = raw.get("entries") if isinstance(raw, dict) else None
    return {k: v for k, v in entries.items() if isinstance(k, str) and isinstance(v, dict)} if isinstance(entries, dict) else {}


def save_test_verification_receipt(
    repo_root: Path | str, *, tier: str, exit_code: int = 0, state_dir: Path | None = None, ts: Optional[float] = None,
) -> Optional[dict]:
    """Atomically write (0600, LRU <= 16) a tree-sig-bound exit-0 pkg/full receipt, or clear on failure."""
    from harness.utils.state import atomic_write_json

    top = _resolve_git_repo_root(repo_root)
    if top is None:
        return None
    repo_key = str(top)
    target_dirs = _iter_bridge_state_dirs(_resolve_state_dir(state_dir), _has_explicit_state_override(state_dir))
    valid_pass = isinstance(exit_code, int) and not isinstance(exit_code, bool) and exit_code == 0 and TIER_RANKS.get(tier or "", 0) >= TIER_RANKS["diff"]
    receipt: Optional[dict] = None
    if valid_pass:
        tree_sig = compute_repo_tree_sig(top)
        if not tree_sig:
            return None
        receipt = {"repo_root": repo_key, "tree_sig": tree_sig, "tier": tier, "exit_code": 0, "ts": float(time.time() if ts is None else ts)}

    for target_dir in target_dirs:
        rpath = target_dir / _TEST_RECEIPTS_FILENAME
        entries = _load_test_receipts_map(rpath)
        if receipt is None:
            if repo_key not in entries:
                continue
            entries.pop(repo_key, None)
        else:
            prev = entries.get(repo_key)
            if isinstance(prev, dict) and prev.get("tree_sig") == receipt["tree_sig"] and prev.get("exit_code") == 0 and TIER_RANKS.get(str(prev.get("tier") or ""), 0) > TIER_RANKS.get(tier or "", 0) and (_finite_ts(prev.get("ts")) or 0.0) >= (receipt["ts"] - _DEFAULT_TEST_RECEIPT_MAX_AGE_S):
                continue
            entries.pop(repo_key, None)
            entries[repo_key] = receipt
            if len(entries) > _MAX_TEST_RECEIPT_ENTRIES:
                entries = dict(sorted(entries.items(), key=lambda it: _finite_ts(it[1].get("ts")) or 0.0)[-_MAX_TEST_RECEIPT_ENTRIES:])
        try:
            atomic_write_json(rpath, {"version": 1, "entries": entries}, indent=2, mode=0o600, reject_symlink=True)
        except OSError:
            pass
    return receipt


def load_valid_test_receipt(
    repo_root: Path | str, *, state_dir: Path | None = None, max_age_s: float = _DEFAULT_TEST_RECEIPT_MAX_AGE_S, now: Optional[float] = None, min_tier: str = "pkg",
) -> Optional[dict]:
    """Return a fresh exit-0 receipt (>= min_tier) iff live repo tree_sig matches bit-for-bit."""
    top = _resolve_git_repo_root(repo_root)
    cur_now = float(time.time() if now is None else now)
    if top is None or not math.isfinite(cur_now) or not math.isfinite(float(max_age_s)) or max_age_s < 0:
        return None
    min_rank = TIER_RANKS.get(min_tier, TIER_RANKS["pkg"])
    repo_key = str(top)
    candidates: List[dict] = []
    for target_dir in _iter_bridge_state_dirs(_resolve_state_dir(state_dir), _has_explicit_state_override(state_dir)):
        entry = _load_test_receipts_map(target_dir / _TEST_RECEIPTS_FILENAME).get(repo_key)
        if not isinstance(entry, dict) or entry.get("repo_root") != repo_key:
            continue
        ec, tier, sig, ts_val = entry.get("exit_code"), entry.get("tier"), entry.get("tree_sig"), _finite_ts(entry.get("ts"))
        if not (isinstance(ec, int) and not isinstance(ec, bool) and ec == 0):
            continue
        if not isinstance(tier, str) or TIER_RANKS.get(tier, 0) < min_rank:
            continue
        if ts_val is not None and 0.0 <= cur_now - ts_val <= float(max_age_s) and isinstance(sig, str) and bool(_HEX64_RE.fullmatch(sig)):
            candidates.append(entry)
    live_sig = compute_repo_tree_sig(top) if candidates else None
    if not live_sig:
        return None
    for entry in sorted(candidates, key=lambda e: float(e["ts"]), reverse=True):
        if hmac.compare_digest(entry["tree_sig"], live_sig):
            return dict(entry)
    return None


def get_state_file(conv_id: str = "default", state_dir: Path | None = None) -> Path:
    """Returns the state file path for a specific conversation."""
    target_dir = _resolve_state_dir(state_dir)
    safe_conv_id = re.sub(r"[^a-zA-Z0-9_\-]", "_", conv_id)
    return target_dir / f"verification_state_{safe_conv_id}.json"


def _default_state(conv_id: str = "default") -> dict:
    """Return a clean baseline verification state dictionary."""
    return {
        "conversation_id": conv_id,
        "code_dirty": False,
        "spec_dirty": False,
        "handoff_modified": False,
        "verified_tier": None,
        "mutation_verified": False,  # agyis: no-mutant default false load
        "mutation_receipt": None,
        "surviving_mutants": [],
        "last_mutation_timestamp": None,
        "session_modified_files": [],
        "turn_mutated": False,
        "turn_modified_files": [],
        "active_turn_id": None,
        "last_modified_files": [],
        "block_count": 0,
        "gate2_block_count": 0,
        "last_verified_at": None,
        "last_dirtied_at": None,
        "cwd": None,
        "pending_background_tests": {},
        "processed_task_ids": [],
    }


def load_state(conv_id: str = "default", state_dir: Path | None = None) -> dict:
    """Loads state for conversation or returns clean baseline."""
    state_file = get_state_file(conv_id, state_dir)
    default_state = _default_state(conv_id)
    if state_file.exists():
        try:
            content = state_file.read_text(encoding="utf-8")
            data = json.loads(content)
            if isinstance(data, dict):
                return {
                    "conversation_id": str(data.get("conversation_id", conv_id)),
                    "code_dirty": bool(data.get("code_dirty", False)),
                    "spec_dirty": bool(data.get("spec_dirty", False)),
                    "handoff_modified": bool(data.get("handoff_modified", False)),
                    "verified_tier": data.get("verified_tier"),
                    "mutation_verified": bool(data.get("mutation_verified", False)),  # agyis: no-mutant load default false
                    "mutation_receipt": data.get("mutation_receipt") if isinstance(data.get("mutation_receipt"), dict) else None,
                    "surviving_mutants": list(data.get("surviving_mutants", [])),
                    "last_mutation_timestamp": data.get("last_mutation_timestamp"),
                    "session_modified_files": list(data.get("session_modified_files", [])),
                    "turn_mutated": bool(data.get("turn_mutated", False)),
                    "turn_modified_files": list(data.get("turn_modified_files", [])),
                    "active_turn_id": data.get("active_turn_id"),
                    "last_modified_files": list(data.get("last_modified_files", [])),
                    "block_count": int(data.get("block_count", 0)),
                    "gate2_block_count": int(data.get("gate2_block_count", 0)),
                    "last_verified_at": data.get("last_verified_at"),
                    "last_dirtied_at": data.get("last_dirtied_at"),
                    "cwd": data.get("cwd"),
                    "pending_background_tests": dict(data.get("pending_background_tests", {})),
                    "processed_task_ids": list(data.get("processed_task_ids", [])),
                }
        except (json.JSONDecodeError, OSError, ValueError):
            return default_state
    return default_state


def save_state(state: dict, conv_id: str = "default", state_dir: Path | None = None) -> None:
    """Saves state atomically to disk."""
    from harness.utils.state import atomic_write_json

    target_dir = _resolve_state_dir(state_dir)
    state_file = get_state_file(conv_id, target_dir)
    try:
        atomic_write_json(state_file, state, indent=2)
    except OSError:
        state_file.write_text(json.dumps(state, indent=2), encoding="utf-8")


def record_edit(
    file_path: str,
    conv_id: str = "default",
    state_dir: Path | None = None,
    cwd: Path | str | None = None,
    turn_id: str | None = None,
    artifact_dir: Path | str | None = None,
) -> dict:
    """
    Records a file edit. Phase-aware decoupling (ADR-028):
    - Cleanroom contracts (docs/specs/**, .agents/ledger/**) with declarative extensions
      (.md, .json, .yaml, etc.) set spec_dirty = True (pure spec dirty).
    - Non-declarative code files in specs (.py, .ts, .rs, etc.) trigger code_dirty = True
      and spec_dirty = True (DEF-01 code-in-specs dual dirty guard).
    - Code files outside specs set code_dirty = True.
    - Ephemeral scratch paths and Generative UI / session artifacts (.rea/**, decompiled/**,
      brain/<cid>/*, .agents/artifacts/*, artifact_dir/*, /scratch/) are filtered out.
    """
    state = load_state(conv_id=conv_id, state_dir=state_dir)
    effective_cwd = cwd if cwd is not None else state.get("cwd")

    if is_artifact_or_scratch_path(file_path, cwd=effective_cwd, artifact_dir=artifact_dir):
        return state

    if turn_id is not None:
        current_turn = state.get("active_turn_id")
        if current_turn is not None and turn_id != current_turn:
            state["active_turn_id"] = turn_id
            state["turn_mutated"] = False
            state["turn_modified_files"] = []
            state["handoff_modified"] = False
        elif current_turn is None:
            state["active_turn_id"] = turn_id

    p = Path(file_path)
    suffix = p.suffix.lower()
    p_name = p.name.lower()

    is_handoff = (p_name == "handoff.md" or (p_name.startswith("handoff") and p_name.endswith(".md")))
    if is_handoff:
        state["handoff_modified"] = True

    dirtied = False
    if is_cleanroom_contract_file(file_path):
        if suffix in DECLARATIVE_SPEC_EXTENSIONS:
            state["spec_dirty"] = True
            state["turn_mutated"] = True
            dirtied = True
        else:
            # Code-in-Specs guard (DEF-01): non-declarative code in specs triggers dual dirty state
            state["code_dirty"] = True
            state["spec_dirty"] = True
            state["turn_mutated"] = True
            dirtied = True
    elif is_code_file(file_path):
        state["code_dirty"] = True
        state["turn_mutated"] = True
        dirtied = True

    if dirtied:
        state["block_count"] = 0
        state["last_dirtied_at"] = datetime.now(timezone.utc).isoformat()
        state["verified_tier"] = None
        is_code = bool(is_code_file(file_path) or file_path == "<shell-mutation>" or (is_cleanroom_contract_file(file_path) and suffix not in DECLARATIVE_SPEC_EXTENSIONS))  # agyis: no-mutant code file check
        if is_code:
            state["mutation_verified"] = False  # agyis: no-mutant invalidate mutation
            state["mutation_receipt"] = None
            state["surviving_mutants"] = []
        modified = state.get("last_modified_files", [])
        if file_path not in modified:
            modified.append(file_path)
        state["last_modified_files"] = modified
        turn_mod = state.get("turn_modified_files", [])
        if file_path not in turn_mod:
            turn_mod.append(file_path)
        state["turn_modified_files"] = turn_mod
        sess_mod = state.get("session_modified_files", [])
        if file_path not in sess_mod and (is_code_file(file_path) or file_path == "<shell-mutation>"):
            sess_mod.append(file_path)
        state["session_modified_files"] = sess_mod
        if cwd is not None:
            state["cwd"] = str(cwd)
        save_state(state, conv_id=conv_id, state_dir=state_dir)
    elif is_handoff:
        modified = state.get("last_modified_files", [])
        if file_path not in modified:
            modified.append(file_path)
        state["last_modified_files"] = modified
        if cwd is not None:
            state["cwd"] = str(cwd)
        save_state(state, conv_id=conv_id, state_dir=state_dir)
    return state


def record_verification(
    success: bool = True,
    tier: str = "full",
    conv_id: str = "default",
    state_dir: Path | None = None,
    mutation_receipt: Optional[dict] = None,
) -> dict:
    """
    Records test verification results with verification tier tracking (RFC-051 Phase 2 R4).
    If successful:
    - If tier is 'spec', clears spec_dirty, updates verified_tier, and does NOT clear code_dirty.
    - Otherwise, clears code_dirty, spec_dirty, turn_mutated, resets last_modified_files,
      records verified_tier, and clears session_modified_files if tier in ('pkg', 'full').
    """
    state = load_state(conv_id=conv_id, state_dir=state_dir)
    if success:
        was_code_dirty = bool(state.get("code_dirty", False))
        existing_tier = state.get("verified_tier")
        if tier == "spec":
            state["spec_dirty"] = False
            state["last_verified_at"] = datetime.now(timezone.utc).isoformat()
            if TIER_RANKS.get(existing_tier or "", 0) < TIER_RANKS.get("spec", 0) or not existing_tier:
                state["verified_tier"] = "spec"
            state["last_modified_files"] = [
                f for f in state.get("last_modified_files", [])
                if not is_cleanroom_contract_file(f)
            ]
            state["turn_modified_files"] = [
                f for f in state.get("turn_modified_files", [])
                if not is_cleanroom_contract_file(f)
            ]
            if not state.get("code_dirty", False):
                if not state.get("turn_modified_files"):
                    state["turn_mutated"] = False
                state["block_count"] = 0
            save_state(state, conv_id=conv_id, state_dir=state_dir)
            return state

        state["code_dirty"] = False
        if tier == "full":
            state["spec_dirty"] = False
            state["turn_modified_files"] = []
            state["last_modified_files"] = []
        else:
            # Partial/code-only tiers (diff, affected, mutation, pkg) must NOT clear unverified spec_dirty state.
            keep_spec = bool(state.get("spec_dirty", False))
            state["last_modified_files"] = [
                f for f in state.get("last_modified_files", [])
                if keep_spec and is_cleanroom_contract_file(f)
            ]
            state["turn_modified_files"] = [
                f for f in state.get("turn_modified_files", [])
                if keep_spec and is_cleanroom_contract_file(f)
            ]
        if not state.get("spec_dirty", False):
            state["turn_mutated"] = False
            state["block_count"] = 0
        state["last_verified_at"] = datetime.now(timezone.utc).isoformat()
        if tier == "mutation":  # agyis: no-mutant tier string check
            state["mutation_verified"] = True
            if mutation_receipt is not None:
                state["mutation_receipt"] = mutation_receipt
            state["surviving_mutants"] = []
            state["last_mutation_timestamp"] = datetime.now(timezone.utc).isoformat()
            if TIER_RANKS.get(existing_tier or "", 0) < TIER_RANKS.get("mutation", 0):  # agyis: no-mutant semantically equivalent rank update
                state["verified_tier"] = "mutation"
        else:
            if was_code_dirty or TIER_RANKS.get(tier or "", 0) >= TIER_RANKS.get(existing_tier or "", 0):
                state["verified_tier"] = tier
        if state.get("verified_tier") in ("pkg", "full") and state.get("session_modified_files"):  # agyis: no-mutant pkg/full tier check
            if state.get("mutation_verified", False) or _is_git_clean_on_head(state.get("cwd"))[0]:  # agyis: no-mutant mutation_verified or clean HEAD check
                state["session_modified_files"] = []
        save_state(state, conv_id=conv_id, state_dir=state_dir)
    else:
        if tier == "spec":
            state["spec_dirty"] = True
            state["verified_tier"] = None
            save_state(state, conv_id=conv_id, state_dir=state_dir)
            return state
        state["code_dirty"] = True
        state["verified_tier"] = None
        if tier == "mutation":  # agyis: no-mutant failure mutation tier check
            state["mutation_verified"] = False  # agyis: no-mutant failure mutation invalidation
            state["mutation_receipt"] = None
        save_state(state, conv_id=conv_id, state_dir=state_dir)
    return state


def _clear_single_spec_dirty(
    conv_id: str = "default",
    state_dir: Path | None = None,
) -> dict:
    """Clears spec_dirty state for a single conversation ID."""
    state = load_state(conv_id=conv_id, state_dir=state_dir)
    state["spec_dirty"] = False
    if not state.get("code_dirty", False):
        state["last_modified_files"] = [
            f for f in state.get("last_modified_files", [])
            if not is_cleanroom_contract_file(f)
        ]
        state["turn_modified_files"] = [
            f for f in state.get("turn_modified_files", [])
            if not is_cleanroom_contract_file(f)
        ]
        if not state["turn_modified_files"]:
            state["turn_mutated"] = False
        state["block_count"] = 0
    state["last_verified_at"] = datetime.now(timezone.utc).isoformat()
    save_state(state, conv_id=conv_id, state_dir=state_dir)
    return state


def clear_spec_dirty(
    conv_id: str = "default",
    state_dir: Path | None = None,
    *,
    clear_all: bool = False,
) -> dict:
    """
    Clears spec_dirty state following cleanroom verification.
    If clear_all=True, clears spec_dirty across all verification_state_*.json files
    in the active state directory (used by headless CLI `agyis verify`).
    If code_dirty is False, removes cleanroom spec files from last_modified_files and resets block_count.
    """
    if not clear_all:
        return _clear_single_spec_dirty(conv_id=conv_id, state_dir=state_dir)

    target_dir = _resolve_state_dir(state_dir)
    target_state: Optional[dict] = None
    expected_file = get_state_file(conv_id, target_dir)
    seen_target = False
    if target_dir.is_dir():
        for state_file in sorted(target_dir.glob("verification_state_*.json")):
            if not state_file.is_file():
                continue
            stem_cid = state_file.stem[len("verification_state_"):]
            raw_cid = stem_cid
            try:
                loaded = json.loads(state_file.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    cand_cid = str(loaded.get("conversation_id") or "").strip()
                    if cand_cid and get_state_file(cand_cid, target_dir) == state_file:
                        raw_cid = cand_cid
            except (OSError, json.JSONDecodeError, ValueError):
                pass
            updated = _clear_single_spec_dirty(conv_id=raw_cid, state_dir=target_dir)
            if state_file == expected_file:
                target_state = updated
                seen_target = True
    if not seen_target:
        target_state = _clear_single_spec_dirty(conv_id=conv_id, state_dir=target_dir)
    return target_state or load_state(conv_id=conv_id, state_dir=state_dir)


def _is_git_clean_on_head(cwd: Path | str | None) -> tuple[bool, bool]:
    """Returns (code_clean_on_head, spec_clean_on_head) via a single git status probe."""
    if not cwd:
        return False, False
    target = Path(cwd)
    if not is_git_repo(target):
        return False, False
    status_out = run_git_stdout(["status", "--porcelain=v1", "--branch", "-uall"], cwd=target, strip=False)
    if status_out is None:
        return False, False
    lines = status_out.splitlines()
    if not lines:
        return False, False
    branch_hdr = lines[0]
    if branch_hdr.startswith("## No commits yet on ") or branch_hdr.startswith("## Initial commit on "):
        return False, False

    code_clean = True
    spec_clean = True
    for raw_line in lines[1:]:
        if not raw_line.strip():
            continue
        path_part = raw_line[3:].strip().strip('"')
        if "->" in path_part:
            path_part = path_part.split("->")[-1].strip().strip('"')
        if is_artifact_or_scratch_path(path_part, cwd=target):
            continue
        if is_cleanroom_contract_file(path_part):
            spec_clean = False
            if Path(path_part).suffix.lower() not in DECLARATIVE_SPEC_EXTENSIONS:
                code_clean = False
        elif is_code_file(path_part):
            code_clean = False
        if not code_clean and not spec_clean:
            break
    return code_clean, spec_clean


def reconcile_clean_git_state(
    state: dict,
    cwd: Path | str | None,
    *,
    conv_id: Optional[str] = None,
    state_dir: Path | None = None,
) -> bool:
    """Clears stale dirty flags and session_modified_files when git working tree is clean on HEAD."""
    if not (state.get("code_dirty") or state.get("spec_dirty") or state.get("session_modified_files")):
        return False
    code_clean, spec_clean = _is_git_clean_on_head(cwd)
    if not code_clean and not spec_clean:
        return False

    changed = False
    if code_clean:
        for flag in ("code_dirty",):
            if state.get(flag):
                state[flag] = False
                changed = True
        if state.get("session_modified_files"):
            state["session_modified_files"] = []
            changed = True
        if not spec_clean:
            for list_key in ("last_modified_files", "turn_modified_files"):
                orig = state.get(list_key, [])
                filtered = [f for f in orig if is_cleanroom_contract_file(f)]
                if len(filtered) != len(orig):
                    state[list_key] = filtered
                    changed = True
            if not state.get("turn_modified_files") and state.get("turn_mutated"):
                state["turn_mutated"] = False
                changed = True

    if code_clean and spec_clean:
        for flag in ("spec_dirty", "turn_mutated"):
            if state.get(flag):
                state[flag] = False
                changed = True
        for list_key in ("last_modified_files", "turn_modified_files"):
            if state.get(list_key):
                state[list_key] = []
                changed = True
        if state.get("block_count"):
            state["block_count"] = 0
            changed = True

    if changed and conv_id:
        save_state(state, conv_id=conv_id, state_dir=state_dir)
    return changed


def reset_state(
    conv_id: str = "default",
    state_dir: Path | None = None,
) -> dict:
    """Resets the verification state to clean baseline."""
    state = _default_state(conv_id)
    save_state(state, conv_id=conv_id, state_dir=state_dir)
    return state


def get_brain_dir(
    conv_id: str,
    payload: Optional[dict] = None,
    brain_dir: Optional[Path | str] = None,
) -> Optional[Path]:
    """
    Resolves the Antigravity conversation brain directory:
    1. Explicit brain_dir argument / override.
    2. payload['brain_dir'], payload['brainDirectory'], payload['artifactDirectoryPath'] or payload['transcriptPath'].
    3. Standard user location: ~/.gemini/antigravity/brain/<conv_id>.
    """
    if brain_dir:
        p = Path(brain_dir).resolve()
        if p.is_dir():
            return p

    if payload:
        for k in ("brain_dir", "brainDirectory", "brainPath"):
            val = payload.get(k)
            if val:
                p = Path(val).resolve()
                if p.is_dir():
                    return p
        artifact_path = payload.get("artifactDirectoryPath")
        if artifact_path:
            p = Path(artifact_path).resolve()
            if p.is_dir():
                return p
        transcript_path = payload.get("transcriptPath")
        if transcript_path:
            p = Path(transcript_path).resolve().parent.parent
            if p.is_dir():
                return p

    from harness.utils.context import get_brain_dir_candidates

    for base in get_brain_dir_candidates():
        candidate = base / conv_id
        if candidate.is_dir():
            return candidate

    return None

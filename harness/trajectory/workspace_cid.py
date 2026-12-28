# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Workspace-to-Conversation Resolution Helpers (ADR-035).

Leaf helper module extracted from `sqlite_reader.py` to enforce AFF
complexity and line-count limits.
"""

from __future__ import annotations

import os
from pathlib import Path
import sqlite3
from typing import Callable, List, Optional, Tuple, Union

from harness.utils.context import (
    get_app_data_dir_candidates,
    is_in_live_home_gemini,
    is_in_temp_dir,
)


def _workspace_path_variants(ws_str: str, ws_uri: str) -> Tuple[str, ...]:
    """Build lowercase path/URI match variants including macOS /private/{tmp,var} aliases."""
    cands: List[str] = [ws_uri.lower(), ws_str.lower()]
    for prefix in ("/private/var/", "/private/tmp/"):
        short = prefix[len("/private"):]
        low_s = ws_str.lower()
        if low_s.startswith(prefix):
            alt_s = short + low_s[len(prefix):]
            cands.append(alt_s)
            cands.append("file://" + alt_s)
        elif low_s.startswith(short):
            alt_s = prefix + low_s[len(short):]
            cands.append(alt_s)
            cands.append("file://" + alt_s)
    return tuple(dict.fromkeys(c for c in cands if c))


def workspace_matches_text(raw_text: str, ws_str: str, ws_uri: str) -> bool:
    """Returns True if raw_text mentions the workspace path or URI (case-insensitive)."""
    if not raw_text:
        return False
    low = raw_text.lower()
    return any(tok in low for tok in _workspace_path_variants(ws_str, ws_uri))


def _append_app_dir(app_dirs: List[Path], brain_dirs: List[Path], app_dir: Path) -> None:
    if app_dir not in app_dirs:
        app_dirs.append(app_dir)
    brain = app_dir / "brain"
    if brain not in brain_dirs:
        brain_dirs.append(brain)


def _append_brain_dir(app_dirs: List[Path], brain_dirs: List[Path], brain_dir: Path) -> None:
    if brain_dir not in brain_dirs:
        brain_dirs.append(brain_dir)
    if brain_dir.parent not in app_dirs:
        app_dirs.append(brain_dir.parent)


def resolve_workspace_dirs(
    ws_resolved: Path,
    app_data_dir: Optional[Union[Path, str]] = None,
    brain_dir: Optional[Union[Path, str]] = None,
) -> Tuple[List[Path], List[Path]]:
    """Resolves deduplicated (app_dirs, brain_dirs) respecting temp-dir host isolation."""
    app_dirs: List[Path] = []
    brain_dirs: List[Path] = []
    has_explicit = any(v is not None and str(v).strip() for v in (app_data_dir, brain_dir))
    if has_explicit:
        if app_data_dir is not None and str(app_data_dir).strip():
            _append_app_dir(app_dirs, brain_dirs, Path(os.path.expanduser(str(app_data_dir).strip())))
        if brain_dir is not None and str(brain_dir).strip():
            _append_brain_dir(app_dirs, brain_dirs, Path(os.path.expanduser(str(brain_dir).strip())))
        return app_dirs, brain_dirs

    agyis_app = (os.environ.get("AGYIS_APP_DATA_DIR") or "").strip()
    agyis_brain = (os.environ.get("AGYIS_BRAIN_DIR") or "").strip()
    if agyis_app or agyis_brain:
        if agyis_app:
            _append_app_dir(app_dirs, brain_dirs, Path(os.path.expanduser(agyis_app)))
        if agyis_brain:
            bp = Path(os.path.expanduser(agyis_brain))
            if bp not in brain_dirs:
                brain_dirs.append(bp)
        return app_dirs, brain_dirs

    state_env = os.environ.get("AGYIS_HARNESS_STATE_DIR", "").strip()
    isolated = (
        (is_in_temp_dir(Path(os.path.expanduser(state_env))) if state_env else False)
        or is_in_temp_dir(Path.cwd())
        or is_in_temp_dir(ws_resolved)
    )
    if val := (os.environ.get("ANTIGRAVITY_APP_DATA_DIR") or "").strip():
        p = Path(os.path.expanduser(val))
        if not (isolated and is_in_live_home_gemini(p)):
            _append_app_dir(app_dirs, brain_dirs, p)
    if val := (os.environ.get("ANTIGRAVITY_BRAIN_DIR") or "").strip():
        p = Path(os.path.expanduser(val))
        if not (isolated and is_in_live_home_gemini(p)) and p not in brain_dirs:
            brain_dirs.append(p)
    if not app_dirs and not brain_dirs and not isolated:
        for cand in get_app_data_dir_candidates():
            _append_app_dir(app_dirs, brain_dirs, cand)
    return app_dirs, brain_dirs


def query_summaries_cid_for_workspace(
    app_dirs: List[Path],
    ws_str: str,
    ws_uri: str,
    eff_timeout: float,
    normalize_cid_fn: Callable[[str], str],
) -> Optional[str]:
    """Queries conversation_summaries.db read-only for the newest matching conversation ID."""
    from harness.utils.sqlite import open_readonly_sqlite

    for app_dir in app_dirs:
        db_path = app_dir / "conversation_summaries.db"
        if not db_path.is_file():
            continue
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = open_readonly_sqlite(db_path, timeout=eff_timeout)
            cols = {r[1] for r in conn.execute("PRAGMA table_info(conversation_summaries)").fetchall()}
            if "conversation_id" not in cols or "workspace_uris" not in cols:
                continue
            order_col = "last_modified_time DESC" if "last_modified_time" in cols else "rowid DESC"
            killed_clause = "WHERE COALESCE(killed, 0) = 0" if "killed" in cols else ""
            rows = conn.execute(
                f"SELECT conversation_id, workspace_uris FROM conversation_summaries {killed_clause} ORDER BY {order_col} LIMIT 50"
            ).fetchall()
            for cid_raw, ws_uris_raw in rows:
                cid = normalize_cid_fn(str(cid_raw or ""))
                if cid and cid != "default" and workspace_matches_text(str(ws_uris_raw or ""), ws_str, ws_uri):
                    return cid
        except (sqlite3.Error, OSError, ValueError, TypeError):
            pass
        finally:
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
    return None


def scan_checkpoints_cid(ws_resolved: Path, normalize_cid_fn: Callable[[str], str]) -> Optional[str]:
    """Resolves newest non-ephemeral checkpoint directory name under workspace artifacts."""
    cp_dir = ws_resolved / ".agents" / "artifacts" / "checkpoints"
    if not cp_dir.is_dir():
        return None
    try:
        cp_cands = [
            (d.stat().st_mtime, d.name)
            for d in cp_dir.iterdir()
            if d.is_dir() and d.name not in ("session", "default", "test") and not d.name.startswith(".")
        ]
        if cp_cands:
            cp_cands.sort(reverse=True)
            return normalize_cid_fn(cp_cands[0][1])
    except OSError:
        pass
    return None


def scan_brain_dirs_for_workspace(
    brain_dirs: List[Path],
    ws_str: str,
    ws_uri: str,
    normalize_cid_fn: Callable[[str], str],
) -> Optional[str]:
    """Scans recent brain directories for metadata/transcripts referencing ws_str or ws_uri."""
    for bdir in brain_dirs:
        if not bdir.is_dir():
            continue
        try:
            entries: List[Tuple[float, Path]] = []
            for d in bdir.iterdir():
                if d.is_dir() and not d.name.startswith(".") and d.name not in ("default", "test"):
                    try:
                        entries.append((d.stat().st_mtime, d))
                    except OSError:
                        pass
            entries.sort(key=lambda item: item[0], reverse=True)
            for _, d in entries[:32]:
                cid = normalize_cid_fn(d.name)
                for probe in (
                    d / ".metadata",
                    d / ".agyis" / f"role_state_{cid}.json",
                    d / ".system_generated" / "logs" / "transcript.jsonl",
                ):
                    if not probe.is_file():
                        continue
                    try:
                        if workspace_matches_text(probe.read_text(encoding="utf-8", errors="ignore")[:8192], ws_str, ws_uri):
                            return cid
                    except OSError:
                        pass
        except OSError:
            pass
    return None

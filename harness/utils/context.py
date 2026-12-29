# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Centralized Context Engine for Agyis Harness (Issue #95 / ADR-031).
Provides single-source resolution for active conversation ID, brain directory,
and active workspace across all CLI commands and subagents.
"""

from __future__ import annotations

import errno
import json
import os
from pathlib import Path
import subprocess
import tempfile
from typing import Any, Dict, List, Mapping, Optional, Tuple, Union

from harness.utils.file_lock import is_lock_file_held

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]


def get_config_dir(
    config_dir: Optional[Union[Path, str]] = None,
    *,
    respect_plugins_env: bool = False,
) -> Path:
    """Resolves canonical Antigravity config directory (~/.gemini/config) with env overrides.

    Precedence:
    1. Explicit ``config_dir`` argument
    2. ``AGYIS_GEMINI_CONFIG_DIR`` (preferred non-colliding override for ``~/.gemini/config``)
    3. ``AGYIS_CONFIG_DIR`` (legacy backward-compatible fallback; note ``harness.telemetry.config``
       also reads ``AGYIS_CONFIG_DIR`` for ``~/.config/agyis``)
    4. ``AGYIS_PLUGINS_DIR`` parent derivation when ``respect_plugins_env=True``
    5. ``Path.home() / ".gemini" / "config"``
    """
    if config_dir is not None and str(config_dir).strip():
        return Path(str(config_dir).strip()).expanduser().resolve()
    env_gemini_cfg = os.environ.get("AGYIS_GEMINI_CONFIG_DIR")
    if env_gemini_cfg and env_gemini_cfg.strip():
        return Path(env_gemini_cfg.strip()).expanduser().resolve()
    env_cfg = os.environ.get("AGYIS_CONFIG_DIR")
    if env_cfg and env_cfg.strip():
        return Path(env_cfg.strip()).expanduser().resolve()
    if respect_plugins_env:
        env_plugins = os.environ.get("AGYIS_PLUGINS_DIR")
        if env_plugins and env_plugins.strip():
            pdir = Path(env_plugins.strip()).expanduser()
            if pdir.parent.name == "plugins":
                return pdir.parent.parent.resolve()
            return (pdir.parent / "config").resolve()
    return (Path.home() / ".gemini" / "config").expanduser().resolve()


def get_active_app_data_dir(
    app_data_dir: Optional[Union[Path, str]] = None,
    *,
    check_brain_env: bool = True,
    fallback_cli: bool = True,
) -> Path:
    """Resolves the active Antigravity appDataDir (~/.gemini/antigravity or ~/.gemini/antigravity-cli)."""
    if app_data_dir is not None and str(app_data_dir).strip():
        return Path(str(app_data_dir).strip()).expanduser()
    env_app_data = os.environ.get("ANTIGRAVITY_APP_DATA_DIR")
    if env_app_data and env_app_data.strip():
        return Path(env_app_data.strip()).expanduser()
    if check_brain_env:
        env_brain = os.environ.get("ANTIGRAVITY_BRAIN_DIR")
        if env_brain and env_brain.strip():
            return Path(env_brain.strip()).expanduser().parent
    primary = Path.home() / ".gemini" / "antigravity"
    if fallback_cli:
        cli_fallback = Path.home() / ".gemini" / "antigravity-cli"
        if not primary.exists() and cli_fallback.exists():
            return cli_fallback
    return primary


def get_app_data_dir_candidates() -> List[Path]:
    """Returns ordered Antigravity appDataDir search candidates (respecting explicit env overrides)."""
    env_app_data = os.environ.get("ANTIGRAVITY_APP_DATA_DIR")
    if env_app_data and env_app_data.strip():
        return [Path(env_app_data.strip())]
    env_brain = os.environ.get("ANTIGRAVITY_BRAIN_DIR")
    if env_brain and env_brain.strip():
        return [Path(env_brain.strip()).parent]
    return [
        Path.home() / ".gemini" / "antigravity",
        Path.home() / ".gemini" / "antigravity-cli",
    ]


def detect_presence_conversation_id(
    presence_dir: Optional[Union[Path, str]] = None,
) -> Optional[str]:
    """
    Detects the active root conversation ID by probing flock() on
    <appDataDir>/presence/<cid>.lock without blocking or holding any lock.
    """
    if presence_dir is not None and str(presence_dir).strip():
        p_dirs = [Path(presence_dir)]
    else:
        env_presence = os.environ.get("ANTIGRAVITY_PRESENCE_DIR")
        if env_presence and env_presence.strip():
            p_dirs = [Path(env_presence.strip())]
        else:
            p_dirs = [d / "presence" for d in get_app_data_dir_candidates()]

    locked: List[Tuple[float, str]] = []
    for p_dir in p_dirs:
        if not p_dir.is_dir():
            continue
        try:
            entries = list(p_dir.glob("*.lock"))
        except OSError:
            continue

        for lock_file in entries:
            cid = lock_file.stem.strip()
            if not cid:
                continue
            if fcntl is None:
                if is_lock_file_held(lock_file):
                    try:
                        mtime = lock_file.stat().st_mtime
                    except OSError:
                        mtime = 0.0
                    locked.append((mtime, cid))
                continue
            fd = -1
            try:
                fd = os.open(str(lock_file), os.O_RDONLY)
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    fcntl.flock(fd, fcntl.LOCK_UN)
                except BlockingIOError:
                    try:
                        mtime = lock_file.stat().st_mtime
                    except OSError:
                        mtime = 0.0
                    locked.append((mtime, cid))
                except OSError as exc:
                    if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK, errno.EACCES):
                        try:
                            mtime = lock_file.stat().st_mtime
                        except OSError:
                            mtime = 0.0
                        locked.append((mtime, cid))
            except OSError:
                continue
            finally:
                if fd >= 0:
                    try:
                        os.close(fd)
                    except OSError:
                        pass

    if not locked:
        return None
    locked.sort(key=lambda item: item[0], reverse=True)
    return locked[0][1]


def _extract_nonempty_str(mapping: Mapping[str, Any], *keys: str) -> Optional[str]:
    for key in keys:
        val = mapping.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def _extract_optional_int(mapping: Mapping[str, Any], *keys: str) -> Optional[int]:
    for key in keys:
        val = mapping.get(key)
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            return int(val)
        if isinstance(val, str) and val.strip().isdigit():
            return int(val.strip())
    return None


def parse_antigravity_source_metadata(
    env: Optional[Mapping[str, str]] = None,
) -> Dict[str, Any]:
    """
    Single-source parser for ANTIGRAVITY_SOURCE_METADATA JSON.
    Extracts conversation_id, root_conversation_id, step_index, and tool_name.
    Returns {} when missing or malformed.
    """
    source = os.environ if env is None else env
    raw = source.get("ANTIGRAVITY_SOURCE_METADATA")
    if not raw or not str(raw).strip():
        return {}
    try:
        meta = json.loads(raw)
    except (json.JSONDecodeError, TypeError, ValueError):
        return {}
    if not isinstance(meta, dict):
        return {}

    tool_dict = meta.get("tool")
    tool_map: Mapping[str, Any] = tool_dict if isinstance(tool_dict, dict) else {}
    tool_call = tool_map.get("toolCall")
    tc_map: Mapping[str, Any] = tool_call if isinstance(tool_call, dict) else {}

    conversation_id = (
        _extract_nonempty_str(tool_map, "conversationId", "conversation_id")
        or _extract_nonempty_str(meta, "conversationId", "conversation_id")
    )
    root_conversation_id = (
        _extract_nonempty_str(
            tool_map,
            "rootConversationId",
            "root_conversation_id",
            "antigravity.google/root_conversation_id",
        )
        or _extract_nonempty_str(
            meta,
            "rootConversationId",
            "root_conversation_id",
            "antigravity.google/root_conversation_id",
        )
    )
    step_index = _extract_optional_int(tool_map, "stepIndex", "step_index")
    if step_index is None:
        step_index = _extract_optional_int(meta, "stepIndex", "step_index")
    tool_name = (
        _extract_nonempty_str(tc_map, "name", "toolName", "tool_name")
        or _extract_nonempty_str(tool_map, "toolName", "tool_name", "name")
        or _extract_nonempty_str(meta, "toolName", "tool_name")
    )
    return {
        "conversation_id": conversation_id,
        "root_conversation_id": root_conversation_id,
        "step_index": step_index,
        "tool_name": tool_name,
    }


_ROOT_CONV_ID_KEYS = (
    "rootConversationId",
    "root_conversation_id",
    "antigravity.google/root_conversation_id",
)


def extract_payload_root_conversation_id(payload: Optional[Mapping[str, Any]]) -> Optional[str]:
    """Returns explicit rootConversationId from top-level or nested agent/subagent/metadata/context dicts."""
    if not isinstance(payload, Mapping):
        return None
    holders = [
        payload,
        *(
            pd
            for pk in ("agent", "subagent", "metadata", "context")
            if isinstance((pd := payload.get(pk)), Mapping)
        ),
    ]
    for holder in holders:
        val = _extract_nonempty_str(holder, *_ROOT_CONV_ID_KEYS)
        if val:
            return val
    return None


def is_child_from_root_conversation_id(
    payload: Optional[Mapping[str, Any]] = None,
    conv_id: str = "",
    *,
    env: Optional[Mapping[str, str]] = None,
) -> Optional[bool]:
    """O(1) child check comparing rootConversationId vs conversationId (Antigravity v2.42+).

    Returns:
      - True when both IDs are known and differ (definitely a child/subagent).
      - False when rootConversationId is known and equals conversationId.
      - None when rootConversationId or conversationId is absent (fall back to SQLite/lineage).
    """
    eff_cid = str(conv_id or "").strip()
    root_cid: Optional[str] = None
    if isinstance(payload, Mapping):
        holders = [
            payload,
            *(
                pd
                for pk in ("agent", "subagent", "metadata", "context")
                if isinstance((pd := payload.get(pk)), Mapping)
            ),
        ]
        if not eff_cid:
            for holder in holders:
                eff_cid = _extract_nonempty_str(holder, "conversationId", "conversation_id") or ""
                if eff_cid:
                    break
        root_cid = extract_payload_root_conversation_id(payload)
    if not root_cid:
        meta = parse_antigravity_source_metadata(env=env)
        meta_root = str(meta.get("root_conversation_id") or "").strip()
        meta_cid = str(meta.get("conversation_id") or "").strip()
        if meta_root and (not eff_cid or (meta_cid and meta_cid == eff_cid)):
            root_cid = meta_root
            if not eff_cid:
                eff_cid = meta_cid
    if not root_cid or not eff_cid:
        return None
    return root_cid.lower() != eff_cid.lower()


def get_active_conversation_id(
    explicit_id: Optional[str] = None,
    *,
    check_presence: bool = False,
) -> Optional[str]:
    """
    Resolves the active conversation/session ID using the canonical priority hierarchy:
    1. Explicitly provided conversation ID argument
    2. ANTIGRAVITY_CONVERSATION_ID
    3. ANTIGRAVITY_SOURCE_METADATA JSON parsing (tool.conversationId / conversationId / conversation_id)
    4. AGYIS_CONVERSATION_ID
    5. GEMINI_CONVERSATION_ID
    6. Optional flock() probe on <appDataDir>/presence/<cid>.lock (when check_presence=True)
    7. None fallback
    """
    if explicit_id is not None and str(explicit_id).strip():
        return str(explicit_id).strip()

    env_ag = os.environ.get("ANTIGRAVITY_CONVERSATION_ID")
    if env_ag and env_ag.strip():
        return env_ag.strip()

    meta_cid = parse_antigravity_source_metadata().get("conversation_id")
    if meta_cid:
        return meta_cid

    env_agyis = os.environ.get("AGYIS_CONVERSATION_ID")
    if env_agyis and env_agyis.strip():
        return env_agyis.strip()

    env_gemini = os.environ.get("GEMINI_CONVERSATION_ID")
    if env_gemini and env_gemini.strip():
        return env_gemini.strip()

    if check_presence:
        return detect_presence_conversation_id()

    return None


def get_active_brain_dir(explicit_dir: Optional[Union[Path, str]] = None) -> Path:
    """
    Resolves the active brain directory using the canonical priority hierarchy:
    1. explicit_dir (if truthy, return Path(explicit_dir))
    2. ANTIGRAVITY_BRAIN_DIR
    3. ANTIGRAVITY_APP_DATA_DIR / "brain"
    4. GEMINI_BRAIN_DIR
    5. Fallback: Path.home() / ".gemini" / "antigravity" / "brain"
    """
    if explicit_dir is not None and str(explicit_dir).strip():
        return Path(explicit_dir)

    env_brain = os.environ.get("ANTIGRAVITY_BRAIN_DIR")
    if env_brain and env_brain.strip():
        return Path(env_brain.strip())

    env_app_data = os.environ.get("ANTIGRAVITY_APP_DATA_DIR")
    if env_app_data and env_app_data.strip():
        return Path(env_app_data.strip()) / "brain"

    env_gemini_brain = os.environ.get("GEMINI_BRAIN_DIR")
    if env_gemini_brain and env_gemini_brain.strip():
        return Path(env_gemini_brain.strip())

    primary = Path.home() / ".gemini" / "antigravity" / "brain"
    cli_fallback = Path.home() / ".gemini" / "antigravity-cli" / "brain"
    if not primary.exists() and cli_fallback.exists():
        return cli_fallback
    return primary


def get_brain_dir_candidates(explicit_dir: Optional[Union[Path, str]] = None) -> List[Path]:
    """Returns ordered brain directory search candidates (respecting explicit arg/env overrides)."""
    if explicit_dir is not None and str(explicit_dir).strip():
        return [Path(explicit_dir)]
    if any(
        (os.environ.get(k) or "").strip()
        for k in ("ANTIGRAVITY_BRAIN_DIR", "ANTIGRAVITY_APP_DATA_DIR", "GEMINI_BRAIN_DIR")
    ):
        return [get_active_brain_dir()]
    return [d / "brain" for d in get_app_data_dir_candidates()]


def is_in_temp_dir(path_val: Path) -> bool:
    """Returns True if path_val resolves to or inside the system temporary directory."""
    try:
        tmp_root = Path(tempfile.gettempdir()).resolve()
        res = path_val.resolve()
        return res == tmp_root or tmp_root in res.parents
    except OSError:
        return False


def is_in_live_home_gemini(path_val: Path) -> bool:
    """Returns True if path_val resolves to or inside Path.home() / '.gemini'."""
    try:
        home_gemini = (Path.home() / ".gemini").resolve()
        res = path_val.resolve()
        return res == home_gemini or home_gemini in res.parents
    except OSError:
        return True


def get_active_workspace(explicit_ws: Optional[Union[Path, str]] = None) -> Path:
    """
    Resolves the active workspace directory using canonical priority:
    1. explicit_ws (if truthy, return Path(explicit_ws).resolve())
    2. Git top-level via subprocess `git rev-parse --show-toplevel` (fallback to cwd if git fails)
    3. Fallback: Path.cwd().resolve()
    """
    if explicit_ws is not None and str(explicit_ws).strip():
        return Path(explicit_ws).resolve()

    try:
        res = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode == 0 and res.stdout.strip():
            top_level = Path(res.stdout.strip())
            if top_level.is_dir():
                return top_level.resolve()
    except (subprocess.SubprocessError, OSError):
        pass

    return Path.cwd().resolve()


__all__ = [
    "get_config_dir",
    "get_active_app_data_dir",
    "get_app_data_dir_candidates",
    "detect_presence_conversation_id",
    "get_active_conversation_id",
    "get_active_brain_dir",
    "get_brain_dir_candidates",
    "get_active_workspace",
    "extract_payload_root_conversation_id",
    "is_child_from_root_conversation_id",
    "is_in_temp_dir",
    "is_in_live_home_gemini",
]

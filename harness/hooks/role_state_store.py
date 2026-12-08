# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Sticky Role State Store & Payload Helpers (#110, #111, v1.2.4).

Leaf submodule extracted from `role_pinning.py` for AFF compliance, handling
per-CID `role_state_<cid>.json` persistence/migration, schema normalization,
prompt snippet sanitization, and delegation tool inspection.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sys
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from harness.trajectory import (
    ROLE_DEEP_EXECUTION,
    ROLE_FLIGHT_DIRECTOR,
    ROLE_FORENSIC_AUDITOR,
    ROLE_SWARM_ORCHESTRATOR,
    TrajectoryMetrics,
    load_transcript_steps,
    normalize_cid,
    normalize_role_str,
    read_db_trajectory_state,
)
from harness.trajectory.sqlite_step_parser import (
    _is_sdk_injection_text,
    strip_compaction_summary_text,
)
from harness.utils.context import get_active_conversation_id
from harness.utils.state import atomic_write_json, sanitize_conv_id

DEFAULT_ROLE_PINNING_CADENCE: int = 10
_UUID_EXTRACT_RE = re.compile(r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})")
_CROSSTALK_ROLE_RE = re.compile(r"\[CROSSTALK-ROLE:\s*([A-Za-z0-9_:\-]+)\]", re.IGNORECASE)
_AGYIS_ROLE_RE = re.compile(r"\[AGYIS-ROLE:\s*([A-Za-z0-9_:\-]+)\]", re.IGNORECASE)
_WRAPPER_AGENT_NAMES = frozenset({"self", "research"})
_EPHEMERAL_CIDS = frozenset({"", "default", "test", "conv_test"})
_CANONICAL_ROLE_BUCKETS = frozenset({
    ROLE_FLIGHT_DIRECTOR,
    ROLE_SWARM_ORCHESTRATOR,
    ROLE_DEEP_EXECUTION,
    ROLE_FORENSIC_AUDITOR,
})
_DELEGATION_TOOL_NAMES = frozenset({"invoke_subagent", "manage_task", "schedule", "swarm", "run_workflow"})

NATIVE_SYSTEM_SLASH_COMMANDS: frozenset[str] = frozenset({
    "compact", "clear", "reset", "goal", "plan", "boost",
    "teamwork", "teamwork-preview", "grill-me", "browser",
    "schedule", "learn", "automation", "plugin",
    "context", "model", "usage", "quota", "thinking",
    "config", "skills", "swarm", "btw",
})

ORCHESTRATOR_KEYWORDS: Tuple[str, ...] = (
    "/cockpit-director", "/subagent-router", "/subagent-ladder",
    "/teamwork-preview", "/teamwork", "/plan", "/grill-me",
    "/boost", "/goal", "orchestrate", "coordinate swarm",
)

REVIEWER_AUDITOR_KEYWORDS: Tuple[str, ...] = (
    "code review", "hammer review", "read-only", "strictly read-only",
    "root cause analysis", "rca", "qa audit", "defects ledger",
    "audit report", "victory auditor",
)

CODING_KEYWORDS: Tuple[str, ...] = (
    "fix", "bug", "bugfix", "issue", "error", "repair", "patch",
    "implement", "refactor", "test", "tests", "unit test",
    "write code", "feature", "compile", "build", "coding",
    "debug", "modify", "update", "/fix", "/test", "/code",
)

TEST_RUNNER_KEYWORDS: Tuple[str, ...] = (
    "pytest", "unittest", "-m unittest", "cargo test", "go test",
    "npm test", "pnpm test", "yarn test", "jest", "vitest",
    "harness.cli test", "agyis test", "./agyis test",
    "python3 -m unittest", "python -m unittest",
)


def get_role_pinning_cadence(override: Optional[int] = None) -> int:
    """Returns effective cadence for intra-checkpoint periodic role re-anchors (default 10)."""
    for candidate in (override, os.environ.get("AGYIS_ROLE_PINNING_CADENCE")):
        if candidate is not None:
            try:
                val = int(str(candidate).strip())
                if val > 0:
                    return val
            except (ValueError, TypeError):
                pass
    return DEFAULT_ROLE_PINNING_CADENCE


def is_native_slash_command(text: str) -> bool:
    """Checks if user input begins with an Antigravity native system slash command."""
    if not text or not isinstance(text, str):
        return False
    cleaned = re.sub(r"</?USER_REQUEST>", "", text, flags=re.IGNORECASE).strip()
    cleaned = re.sub(r"<ADDITIONAL_METADATA>.*?</ADDITIONAL_METADATA>", "", cleaned, flags=re.DOTALL | re.IGNORECASE).strip()
    if not cleaned.startswith("/"):
        return False
    m = re.match(r"^/([a-zA-Z0-9_-]+)(?:\s|$)", cleaned)
    return bool(m and m.group(1).lower() in NATIVE_SYSTEM_SLASH_COMMANDS)


def normalize_sticky_role_state(data: Dict[str, Any]) -> Dict[str, Any]:
    """Normalizes sticky role state schema while preserving legacy fields."""
    out = dict(data)
    if not out.get("pinned_role") and out.get("role"):
        out["pinned_role"] = out.get("role")
    out["has_delegated"] = bool(out.get("has_delegated", False))
    out["pinned_prompt_emitted"] = bool(out.get("pinned_prompt_emitted", False))
    raw_step = out.get("last_reanchor_step")
    if isinstance(raw_step, (int, float)) and not isinstance(raw_step, bool):
        out["last_reanchor_step"] = int(raw_step)
    else:
        out["last_reanchor_step"] = None
    return out


def _read_sticky_file(path: Path, norm_cid: str) -> Optional[Dict[str, Any]]:
    try:
        if path.is_file() and 0 < path.stat().st_size <= 65_536:
            data = json.loads(path.read_text(encoding="utf-8", errors="ignore"))
            if isinstance(data, dict) and data.get("conversation_id") == norm_cid:
                return normalize_sticky_role_state(data)
    except (OSError, json.JSONDecodeError, ValueError, TypeError) as exc:
        sys.stderr.write(f"[AGYIS ROLE PINNING] Failed loading sticky role state '{path}': {exc}\n")
    return None


def save_sticky_role_state(state_dir: Optional[Path], state: Dict[str, Any]) -> None:
    """Atomically persists per-conversation sticky role state."""
    if not state_dir or not state.get("conversation_id"):
        return
    try:
        from harness.utils.state import atomic_write_json

        cid = normalize_cid(str(state["conversation_id"]))
        payload = normalize_sticky_role_state(state)
        target = state_dir / f"role_state_{cid}.json"
        atomic_write_json(target, payload)
    except OSError:
        pass


def migrate_sticky_role_state(
    canonical_dir: Path,
    fallback_dirs: Sequence[Path],
    conv_id: str,
) -> Optional[Dict[str, Any]]:
    """Migrates `role_state_<cid>.json` and auxiliary CID hook state files from fallback dirs into `canonical_dir`."""
    norm_cid = normalize_cid(conv_id)
    if norm_cid in _EPHEMERAL_CIDS:
        return None
    safe_cid = sanitize_conv_id(norm_cid)
    aux_files = (
        f".role_prompt_{safe_cid}.json",
        f".compaction_alert_{safe_cid}.json",
        f".horizon_alert_{safe_cid}.json",
    )
    canonical_file = canonical_dir / f"role_state_{norm_cid}.json"
    migrated_sticky: Optional[Dict[str, Any]] = None
    for fb_dir in fallback_dirs:
        if fb_dir == canonical_dir:
            continue
        for aux_name in aux_files:
            dst = canonical_dir / aux_name
            src = fb_dir / aux_name
            if dst.is_file() or not src.is_file():
                continue
            try:
                if 0 < src.stat().st_size <= 65_536:
                    parsed = json.loads(src.read_text(encoding="utf-8", errors="ignore"))
                    if isinstance(parsed, dict):
                        canonical_dir.mkdir(parents=True, exist_ok=True)
                        atomic_write_json(dst, parsed)
            except (OSError, json.JSONDecodeError, ValueError, TypeError):
                pass
        if migrated_sticky is None and not canonical_file.is_file():
            data = _read_sticky_file(fb_dir / f"role_state_{norm_cid}.json", norm_cid)
            if data is not None:
                save_sticky_role_state(canonical_dir, data)
                migrated_sticky = data
    return migrated_sticky


def load_sticky_role_state(
    state_dir: Optional[Path],
    conv_id: str,
    *,
    fallback_dirs: Optional[Sequence[Path]] = None,
) -> Optional[Dict[str, Any]]:
    """Loads persisted sticky role state for a conversation ID, migrating from fallback dirs if needed."""
    if not state_dir:
        return None
    norm_cid = normalize_cid(conv_id)
    data = _read_sticky_file(state_dir / f"role_state_{norm_cid}.json", norm_cid)
    if data is not None:
        return data
    if fallback_dirs:
        return migrate_sticky_role_state(state_dir, fallback_dirs, norm_cid)
    return None


def update_sticky_role_state(
    state_dir: Optional[Path],
    conv_id: str,
    **updates: Any,
) -> Optional[Dict[str, Any]]:
    """Atomically merges field updates into per-CID sticky role state."""
    norm_cid = normalize_cid(conv_id)
    if not state_dir or norm_cid in _EPHEMERAL_CIDS:
        return None
    current = load_sticky_role_state(state_dir, norm_cid) or {
        "conversation_id": norm_cid,
        "checkpoint": 0,
        "pinned_at": time.time(),
    }
    merged = dict(current)
    merged.update(updates)
    merged["conversation_id"] = norm_cid
    if "pinned_role" not in updates and merged.get("role") and not merged.get("pinned_role"):
        merged["pinned_role"] = merged["role"]
    save_sticky_role_state(state_dir, merged)
    return normalize_sticky_role_state(merged)


def _collect_search_paths(
    payload: Dict[str, Any],
    workspace_dir: Optional[Path] = None,
    *,
    include_cwd: bool = True,
) -> List[Path]:
    """Collects ordered unique workspace/artifact search paths from payload and optional CWD."""
    paths: List[Path] = []

    def _add(val: Any) -> None:
        s = val if isinstance(val, str) else (val.get("path") if isinstance(val, dict) else None)
        if isinstance(s, str) and s.strip() and (p := Path(os.path.expanduser(s.strip()))) not in paths:
            paths.append(p)

    if workspace_dir:
        _add(str(workspace_dir))
    for k in ("workspace", "worktree", "cwd", "workspacePath", "workspaceDir", "worktreePath", "path",
              "artifactDirectoryPath", "artifact_directory_path", "artifactDirectory", "artifact_dir"):
        _add(payload.get(k))
    for k in ("activeWorkspaces", "workspacePaths", "active_workspaces", "workspace_paths"):
        if isinstance((lst := payload.get(k)), (list, tuple)):
            for item in lst:
                _add(item)
    if include_cwd and Path.cwd() not in paths:
        paths.append(Path.cwd())
    return paths


def _read_role_json_file(cand: Path, expected_cid: str = "") -> Optional[str]:
    try:
        if cand.is_file() and 0 < cand.stat().st_size <= 65_536:
            data = json.loads(cand.read_text(encoding="utf-8", errors="ignore").strip() or "{}")
            if isinstance(data, dict):
                file_cid = str(data.get("conversation_id") or "").strip()
                if expected_cid and expected_cid != "default" and file_cid and file_cid != expected_cid:
                    return None
                for rk in ("role", "agent_role", "session_role", "archetype"):
                    if matched := normalize_role_str(data.get(rk)):
                        return matched
    except (OSError, json.JSONDecodeError, ValueError, TypeError) as exc:
        sys.stderr.write(f"[AGYIS ROLE PINNING] Failed reading role JSON '{cand}': {exc}\n")
    return None


def _iter_payload_prompt_snippets(payload: Dict[str, Any]) -> List[str]:
    """Extracts non-SDK user/parent prompt snippets with compaction summary blocks stripped."""
    snippets: List[str] = []

    def _append_clean(raw: Any) -> None:
        if not isinstance(raw, str) or not raw.strip() or _is_sdk_injection_text(raw):
            return
        cleaned = strip_compaction_summary_text(raw).strip()
        if cleaned:
            snippets.append(cleaned)

    for k in (
        "lastUserInput", "last_user_input", "prompt", "user_prompt",
        "userPrompt", "message", "query", "input", "initial_prompt", "task", "content",
    ):
        _append_clean(payload.get(k))
    steps = payload.get("steps")
    if isinstance(steps, list):
        for s in steps[:5]:
            if isinstance(s, dict):
                if str(s.get("source") or "").strip().upper() == "SYSTEM_SDK":
                    continue
                for sk in (
                    "lastUserInput", "prompt", "user_input", "userPrompt",
                    "message", "text", "query", "input", "step_data", "content",
                ):
                    _append_clean(s.get(sk))
            elif isinstance(s, str):
                _append_clean(s)
    return snippets


def _collect_tool_pairs(
    payload: Dict[str, Any],
    eff_cid: str,
    db_dir: Optional[Path],
    timeout: Optional[float],
    db_metrics: Optional[TrajectoryMetrics],
) -> List[Tuple[str, str]]:
    """Collects (tool_name, args_str) pairs from DB metrics and payload tool_calls/tools."""
    pairs: List[Tuple[str, str]] = []
    if db_metrics is not None and db_metrics.recent_tools:
        pairs.extend(db_metrics.recent_tools)
    elif eff_cid and eff_cid != "default":
        m = read_db_trajectory_state(eff_cid, db_dir=db_dir, timeout=timeout)
        if m.recent_tools:
            pairs.extend(m.recent_tools)
    for item in (payload.get("tool_calls") or payload.get("tools") or []):
        if isinstance(item, str) and item.strip():
            pairs.append((item, ""))
        elif isinstance(item, dict):
            tn = item.get("tool_name") or item.get("tool") or item.get("name") or ""
            args = item.get("arguments") or item.get("command") or item.get("args") or ""
            if tn:
                pairs.append((str(tn), str(args)))
    return pairs


def has_delegation_tool_calls(pairs: Sequence[Tuple[str, str]]) -> Tuple[bool, bool]:
    """Returns (has_delegation, is_swarm) for collected (tool_name, args) pairs."""
    has_del = False
    is_swarm = False
    for tool_name, args in pairs:
        tn, al = tool_name.lower().strip(), args.lower()
        if tn in _DELEGATION_TOOL_NAMES or "subagent" in tn:
            has_del = True
            if any(k in al or k in tn for k in ("swarm", "mesh", "strand")):
                is_swarm = True
    return has_del, is_swarm


def extract_crosstalk_role_hint(text: Optional[str]) -> Optional[str]:
    """Extracts explicit Turn-0 [AGYIS-ROLE: <role>] or [CROSSTALK-ROLE: <role>] marker from non-SDK text."""
    if not text or not isinstance(text, str) or _is_sdk_injection_text(text):
        return None
    cleaned = strip_compaction_summary_text(text)
    if not cleaned:
        return None
    for pattern in (_AGYIS_ROLE_RE, _CROSSTALK_ROLE_RE):
        m = pattern.search(cleaned)
        if m:
            raw = m.group(1).strip()
            if raw:
                return raw
    return None


def resolve_conv_and_brain(payload: Dict[str, Any], conversation_id: str = "") -> Tuple[str, Optional[Path]]:
    """Extracts normalized conversation_id and artifact brain directory from payload or env."""
    cid = normalize_cid(conversation_id or str(payload.get("conversationId") or payload.get("conversation_id") or ""))
    brain_path: Optional[Path] = None
    for k in ("artifactDirectoryPath", "artifact_directory_path", "artifactDirectory", "artifact_dir", "transcriptPath", "transcript_path"):
        val = payload.get(k)
        if isinstance(val, str) and val.strip():
            expanded = Path(os.path.expanduser(val.strip()))
            if "artifact" in k.lower() and brain_path is None:
                brain_path = expanded
            if not cid or cid == "default":
                if m := _UUID_EXTRACT_RE.search(val):
                    cid = normalize_cid(m.group(1).lower())
    explicit_null_cid = (
        ("conversationId" in payload and payload["conversationId"] is None and not payload.get("conversation_id"))
        or ("conversation_id" in payload and payload["conversation_id"] is None and not payload.get("conversationId"))
    )
    if (not cid or cid == "default") and not explicit_null_cid and (active_cid := get_active_conversation_id()):
        agyis_cid = (os.environ.get("AGYIS_CONVERSATION_ID") or "").strip()
        gemini_cid = (os.environ.get("GEMINI_CONVERSATION_ID") or "").strip()
        ambient_run_cmd = False
        if meta_raw := (os.environ.get("ANTIGRAVITY_SOURCE_METADATA") or "").strip():
            try:
                meta_obj = json.loads(meta_raw)
                tool_dict = meta_obj.get("tool") if isinstance(meta_obj, dict) else None
                tc = tool_dict.get("toolCall") if isinstance(tool_dict, dict) else None
                meta_cid = (
                    str(tool_dict.get("conversationId") or tool_dict.get("conversation_id") or "").strip()
                    if isinstance(tool_dict, dict)
                    else ""
                )
                ambient_run_cmd = (
                    isinstance(tc, dict)
                    and tc.get("name") == "run_command"
                    and (not meta_cid or meta_cid == active_cid)
                )
            except (json.JSONDecodeError, ValueError, TypeError, AttributeError):
                pass
        if not ambient_run_cmd:
            cid = normalize_cid(active_cid)
        elif agyis_cid or gemini_cid:
            cid = normalize_cid(agyis_cid or gemini_cid)
    return cid or "default", brain_path


def score_pillar_2_tools(
    pairs: Sequence[Tuple[str, str]],
    *,
    is_post_compaction: bool,
    is_child: bool,
) -> Optional[str]:
    """Classifies non-delegating tool pairs; never flips root (`not is_child`) into `forensic_auditor`."""
    _ = is_post_compaction
    edit_test = explicit_audit = read_grep = 0
    edit_tools = ("edit_file", "write_file", "create_file", "insert_edit_into_file", "replace_file_content", "multi_replace_file_content", "write_to_file", "apply_diff")
    for tool_name, args in pairs:
        tn, al = tool_name.lower().strip(), args.lower()
        if tn in edit_tools:
            edit_test += 1
        elif tn in ("run_command", "bash", "terminal", "exec_command", "shell"):
            if any(kw in al for kw in TEST_RUNNER_KEYWORDS):
                edit_test += 1
            elif any(kw in al for kw in ("audit", "verify", "doctor", "inspect")):
                explicit_audit += 1
        elif any(kw in tn for kw in ("pytest", "unittest", "test_runner")):
            edit_test += 1
        elif any(k in tn for k in ("audit", "verify", "doctor", "inspect")):
            explicit_audit += 1
        elif tn in ("read_file", "view_file", "read_url_content", "read_browser_page", "grep_search", "find_by_name", "file_search"):
            read_grep += 1

    # Root conversations (not is_child) must NEVER auto-flip into forensic_auditor via Pillar 2
    # (either pre- or post-compaction); child subagents with explicit audit dominance still resolve cleanly.
    forbid_root_auditor = not is_child
    if not forbid_root_auditor and explicit_audit >= 3 and explicit_audit > edit_test:
        return ROLE_FORENSIC_AUDITOR
    if edit_test > 0:
        return ROLE_DEEP_EXECUTION
    if not forbid_root_auditor and (explicit_audit > 0 or read_grep > 0):
        return ROLE_FORENSIC_AUDITOR
    return None


_CHILD_INDICATOR_KEYS: Tuple[str, ...] = (
    "parentConversationId", "parent_conversation_id", "parentId", "parent_id",
    "subagentRole", "subagent_role", "subagentType", "subagent_type",
    "typeName", "agentName", "agent_name", "agentType", "agent_type",
)


def _has_child_indicator_in_payload(eff_payload: Dict[str, Any]) -> bool:
    for k in _CHILD_INDICATOR_KEYS:
        if isinstance(eff_payload.get(k), str) and eff_payload[k].strip():
            return True
    for pk in ("agent", "subagent", "metadata"):
        pd = eff_payload.get(pk)
        if isinstance(pd, dict):
            for k in _CHILD_INDICATOR_KEYS:
                if isinstance(pd.get(k), str) and pd[k].strip():
                    return True
    return False


def _build_fallback_checkpoint_dirs(
    norm_cid: str,
    workspace_dir: Optional[Path],
    payload: Optional[Dict[str, Any]],
    state_root: str,
) -> List[Path]:
    """Collects ordered fallback checkpoint dirs written before `brain/<cid>` existed."""
    fb_dirs: List[Path] = []
    for root in _collect_search_paths(payload or {}, workspace_dir, include_cwd=False):
        cand = root / ".agents" / "artifacts" / "checkpoints" / norm_cid
        if cand not in fb_dirs:
            fb_dirs.append(cand)
    if state_root:
        cand_state = Path(os.path.expanduser(state_root)) / "checkpoints" / norm_cid
        if cand_state not in fb_dirs:
            fb_dirs.append(cand_state)
    return fb_dirs


def _extract_plan_role_from_file(plan_path: Path) -> Optional[str]:
    if not (plan_path and plan_path.is_file() and 0 < plan_path.stat().st_size <= 65_536):
        return None
    if plan_path.suffix == ".json":
        return _read_role_json_file(plan_path)
    txt = plan_path.read_text(encoding="utf-8", errors="ignore")[:8192]
    for pat in (r"(?:^|\n)\s*(?:\*\*)?[Rr]ole(?:\*\*)?:\s*([a-zA-Z0-9_\-]+)", r"<!--\s*role:\s*([a-zA-Z0-9_\-]+)\s*-->"):
        if m := re.search(pat, txt, re.IGNORECASE):
            if matched := normalize_role_str(m.group(1).strip()):
                return matched
    return None


def _score_pillar_1_combined(snippets: Sequence[str]) -> Optional[str]:
    if not snippets:
        return None
    combined = " ".join(snippets).lower()
    if any(kw in combined for kw in ORCHESTRATOR_KEYWORDS):
        return ROLE_FLIGHT_DIRECTOR
    if any(kw in combined for kw in REVIEWER_AUDITOR_KEYWORDS):
        return ROLE_FORENSIC_AUDITOR
    if any(kw in combined for kw in CODING_KEYWORDS):
        return ROLE_DEEP_EXECUTION
    return None


def _find_transcript_crosstalk_role(t_path: Optional[Path]) -> Tuple[Optional[str], Optional[str]]:
    if t_path is None:
        return None, None
    t_steps, _, _ = load_transcript_steps(t_path)
    for ts in t_steps[:5]:
        if not isinstance(ts, dict) or str(ts.get("source") or "").strip().upper() == "SYSTEM_SDK":
            continue
        content = ts.get("content") or ts.get("userInput") or ""
        if isinstance(content, str) and content.strip() and not _is_sdk_injection_text(content):
            if raw_tag := extract_crosstalk_role_hint(content):
                if matched := normalize_role_str(raw_tag):
                    return matched, raw_tag
    return None, None


def _build_role_meta(
    role: str,
    *,
    agent_name: Optional[str],
    parent_cid: Optional[str],
    source: str,
    is_fallback: bool,
    is_child: bool,
    has_delegated: bool,
    sticky: Optional[Dict[str, Any]] = None,
    crosstalk_role: Optional[str] = None,
    sticky_origin: Optional[str] = None,
) -> Dict[str, Any]:
    meta: Dict[str, Any] = {
        "agent_name": agent_name,
        "parent_conversation_id": parent_cid,
        "source": source,
        "is_fallback": is_fallback,
        "is_child": is_child,
        "crosstalk_role": crosstalk_role,
        "has_delegated": has_delegated,
        "pinned_role": role,
        "pinned_prompt_emitted": bool(sticky.get("pinned_prompt_emitted", False)) if sticky else False,
        "last_reanchor_step": sticky.get("last_reanchor_step") if sticky else None,
    }
    if sticky_origin is not None:
        meta["sticky_origin"] = sticky_origin
    return meta


__all__ = [
    "CODING_KEYWORDS",
    "DEFAULT_ROLE_PINNING_CADENCE",
    "NATIVE_SYSTEM_SLASH_COMMANDS",
    "ORCHESTRATOR_KEYWORDS",
    "REVIEWER_AUDITOR_KEYWORDS",
    "TEST_RUNNER_KEYWORDS",
    "_CANONICAL_ROLE_BUCKETS",
    "_CHILD_INDICATOR_KEYS",
    "_EPHEMERAL_CIDS",
    "_WRAPPER_AGENT_NAMES",
    "_build_fallback_checkpoint_dirs",
    "_build_role_meta",
    "_collect_search_paths",
    "_collect_tool_pairs",
    "_extract_plan_role_from_file",
    "_find_transcript_crosstalk_role",
    "_has_child_indicator_in_payload",
    "_iter_payload_prompt_snippets",
    "_read_role_json_file",
    "_score_pillar_1_combined",
    "extract_crosstalk_role_hint",
    "get_role_pinning_cadence",
    "has_delegation_tool_calls",
    "is_native_slash_command",
    "load_sticky_role_state",
    "migrate_sticky_role_state",
    "normalize_sticky_role_state",
    "resolve_conv_and_brain",
    "save_sticky_role_state",
    "score_pillar_2_tools",
    "update_sticky_role_state",
]

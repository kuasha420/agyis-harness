# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Agyis Harness: SessionStart Lifecycle Handler & Inbound Crosstalk Baton Consumer.

Extracted from `pre_invocation_hook.py` for AFF compliance while preserving
re-exports and fail-open protojson contracts.
"""

from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import time
from typing import Any, Dict, List, Optional, Tuple, Union
from urllib.parse import quote

from harness.utils.file_lock import acquire_file_lock, release_file_lock

from harness.hooks.gate_state import read_pause_gate_status
from harness.hooks.pre_invocation_steps import _sanitize_wakeup_envelope_for_workspace
from harness.hooks.role_pinning import (
    has_parent_conversation,
    load_sticky_role_state,
    resolve_cid_state_dir,
    resolve_conv_and_brain,
    save_sticky_role_state,
)
from harness.hooks.wire_compat import (
    MAX_HOOK_PAYLOAD_BYTES,
    build_system_message_step,
    build_user_only_strip_step,
    drain_pending_advisory_steps,
    extract_hook_event_name,
    format_regent_status_strip,
    parse_hook_payload,
    read_mcp_pruner_totals,
)
from harness.trajectory import (
    ROLE_DEEP_EXECUTION,
    ROLE_FLIGHT_DIRECTOR,
    ROLE_FORENSIC_AUDITOR,
    ROLE_SWARM_ORCHESTRATOR,
    normalize_role_str,
    read_conversation_lineage,
)
from harness.utils.state import atomic_write_json, get_state_dir, prune_state_dir, sanitize_conv_id
from harness.ux.pills import conversation_pill

MAX_PAYLOAD_BYTES: int = MAX_HOOK_PAYLOAD_BYTES
_SUBAGENT_WRAPPER_NAMES = frozenset({"self", "research", "browser", "image-generator"})
_STATE_GC_INTERVAL_S: float = 86400.0


def _parse_payload(payload_str: Union[str, bytes, bytearray, Dict[str, Any]]) -> Dict[str, Any]:
    return parse_hook_payload(payload_str, max_bytes=MAX_PAYLOAD_BYTES)


def _resolve_workspace(payload: Dict[str, Any], explicit_ws: Optional[Path]) -> Optional[Path]:
    if explicit_ws is not None:
        return explicit_ws
    for k in ("workspace", "workspacePath", "workspacePaths", "activeWorkspaces", "cwd"):
        wv = payload.get(k)
        s = wv if isinstance(wv, str) else (
            wv[0] if isinstance(wv, (list, tuple)) and wv and isinstance(wv[0], str) else (
                wv[0].get("path") if isinstance(wv, (list, tuple)) and wv and isinstance(wv[0], dict) else None
            )
        )
        if isinstance(s, str) and s.strip():
            return Path(os.path.expanduser(s.strip()))
    return None


def _collect_workspaces(payload: Dict[str, Any], explicit_ws: Optional[Path]) -> List[Path]:
    """Collects ordered unique workspace paths without falling back to CWD."""
    cands: List[Path] = []
    seen: set[str] = set()
    raw_items: List[Any] = [str(explicit_ws)] if explicit_ws is not None else []
    raw_items.extend(payload.get(k) for k in ("workspace", "workspacePath", "cwd"))
    for k in ("workspacePaths", "activeWorkspaces", "workspace_paths", "active_workspaces"):
        if isinstance((lst := payload.get(k)), (list, tuple)):
            raw_items.extend(lst)
    for item in raw_items:
        raw = item if isinstance(item, str) else (item.get("path") if isinstance(item, dict) else None)
        if isinstance(raw, str) and raw.strip():
            p = Path(os.path.expanduser(raw.strip()))
            if str(p) not in seen:
                seen.add(str(p))
                cands.append(p)
    return cands


def is_session_start_event(payload: Dict[str, Any]) -> bool:
    """Returns True when payload represents a SessionStart lifecycle hook invocation."""
    if not isinstance(payload, dict):
        return False
    event = extract_hook_event_name(payload).replace("-", "").replace("_", "")
    return event == "sessionstart"


def _read_baton_json(path: Path) -> Optional[Dict[str, Any]]:
    try:
        if not path.is_file() or not (0 < path.stat().st_size <= 131_072):
            return None
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError, ValueError):
        return None


def _mark_baton_consumed(path: Path, data: Dict[str, Any], conv_id: str) -> None:
    updated = dict(data)
    updated["consumed"] = True
    updated["consumed_at"] = time.time()
    if conv_id and conv_id != "default":
        updated["consumed_by"] = conv_id
    try:
        atomic_write_json(path, updated, indent=2)
    except OSError as exc:
        sys.stderr.write(f"[AGYIS SESSION START] Warning: Failed marking baton consumed '{path}': {exc}\n")


def _is_fresh_latest_baton(data: Dict[str, Any], path: Path, max_age_s: float = 3600.0) -> bool:
    ts: Optional[float] = None
    for tk in ("created_at", "timestamp", "createdAt", "ts"):
        val = data.get(tk)
        if isinstance(val, (int, float)) and not isinstance(val, bool) and val > 0:
            fval = float(val)
            ts = fval / 1e6 if fval > 1e14 else (fval / 1e3 if fval > 1e11 else fval)
            break
        if isinstance(val, str) and val.strip():
            try:
                ts = float(val.strip())
                break
            except ValueError:
                try:
                    ts = datetime.fromisoformat(val.strip().replace("Z", "+00:00")).timestamp()
                    break
                except (ValueError, TypeError):
                    pass
    if ts is None:
        try:
            ts = path.stat().st_mtime
        except OSError:
            return False
    return (time.time() - ts) <= max_age_s


def _latest_baton_matches_workspaces(data: Dict[str, Any], ws: Path, active_ws: List[Path]) -> bool:
    declared: List[str] = [
        v.strip() for k in ("to_workspace", "target_workspace", "workspace_path", "workspace")
        if isinstance((v := data.get(k)), str) and v.strip()
    ]
    for item in (data.get("workspacePaths") or data.get("workspace_paths") or []):
        raw = item if isinstance(item, str) else (item.get("path") if isinstance(item, dict) else None)
        if isinstance(raw, str) and raw.strip():
            declared.append(raw.strip())
    if not declared:
        return True
    active_resolved = {ws.resolve()}
    for aws in active_ws:
        try:
            active_resolved.add(aws.resolve())
        except OSError:
            pass
    for raw_p in declared:
        dp = Path(os.path.expanduser(raw_p))
        try:
            if dp.resolve() in active_resolved:
                return True
        except OSError:
            if str(dp) == str(ws):
                return True
    return False


def _is_child_subagent_session(
    payload: Dict[str, Any],
    conv_id: str,
    brain_path: Optional[Path] = None,
    db_dir: Optional[Path] = None,
) -> bool:
    """Returns True when SessionStart belongs to a spawned child subagent."""
    if payload.get("isSubagent") or payload.get("is_subagent"):
        return True
    eff_brain_parent = (
        brain_path.parent
        if (brain_path is not None and conv_id != "default" and brain_path.name == conv_id)
        else None
    )
    if has_parent_conversation(payload, conv_id, brain_dir=eff_brain_parent, db_dir=db_dir):
        return True
    for holder in (
        payload,
        *(pd for pk in ("agent", "subagent", "metadata") if isinstance((pd := payload.get(pk)), dict)),
    ):
        for ak in (
            "agentName", "agent_name", "typeName", "type_name",
            "subagentType", "subagent_type", "subagentRole", "subagent_role",
        ):
            av = str(holder.get(ak) or "").strip().lower()
            if av in _SUBAGENT_WRAPPER_NAMES or "subagent" in av:
                return True
    if conv_id and conv_id != "default":
        parent_cid, native_agent, depth = read_conversation_lineage(
            conv_id, brain_dir=eff_brain_parent, db_dir=db_dir,
        )
        if parent_cid or depth > 0:
            return True
        if (native_agent or "").strip().lower() in _SUBAGENT_WRAPPER_NAMES:
            return True
    return False


def _other_cid_consumed_baton(xt_dir: Path, data: Dict[str, Any], conv_id: str) -> bool:
    """Returns True if another CID-targeted baton file matching this baton was already consumed."""
    baton_id = data.get("baton_id")
    from_cid = str(data.get("from_cid") or data.get("origin_cid") or data.get("source_cid") or "").strip()
    created_at = data.get("created_at") or data.get("timestamp")
    try:
        candidates = sorted(xt_dir.glob("inbound_*.json"))[:64]
    except OSError:
        return False
    for cand in candidates:
        if cand.name == "inbound_latest.json":
            continue
        other = _read_baton_json(cand)
        if not other:
            continue
        if not (other.get("consumed") or other.get("consumed_at") or other.get("consumed_by")):
            continue
        consumed_by = str(other.get("consumed_by") or "").strip()
        if consumed_by and conv_id != "default" and consumed_by == conv_id:
            return True
        if baton_id and other.get("baton_id") == baton_id:
            return True
        other_from = str(other.get("from_cid") or other.get("origin_cid") or other.get("source_cid") or "").strip()
        other_ts = other.get("created_at") or other.get("timestamp")
        if from_cid and created_at and other_from == from_cid and other_ts == created_at:
            return True
    return False


def _consume_inbound_baton(
    conv_id: str,
    workspaces: List[Path],
    *,
    allow_latest: bool = True,
) -> Optional[Tuple[Dict[str, Any], Path, Path]]:
    """Finds and atomically marks one unconsumed inbound crosstalk baton as consumed."""
    for ws in workspaces:
        xt_dir = ws / ".agents" / "artifacts" / "crosstalk"
        if not xt_dir.is_dir():
            continue
        consumed_sig: Optional[Tuple[Any, Any, Any]] = None
        if conv_id and conv_id != "default":
            cands = list(dict.fromkeys([xt_dir / f"inbound_{sanitize_conv_id(conv_id)}.json", xt_dir / f"inbound_{conv_id}.json"]))
            for cand in cands:
                if (data := _read_baton_json(cand)) is None:
                    continue
                if data.get("consumed") or data.get("consumed_at") or data.get("consumed_by"):
                    consumed_sig = (
                        data.get("baton_id"),
                        str(data.get("from_cid") or data.get("origin_cid") or data.get("source_cid") or "").strip(),
                        data.get("created_at") or data.get("timestamp"),
                    )
                    continue
                _mark_baton_consumed(cand, data, conv_id)
                return data, cand, ws

        if not allow_latest:
            continue
        latest_path = xt_dir / "inbound_latest.json"
        if not latest_path.is_file():
            continue
        lock_path = xt_dir / ".inbound_latest.lock"
        try:
            with lock_path.open("a+", encoding="utf-8") as lf:
                acquire_file_lock(lf.fileno())
                try:
                    if (data := _read_baton_json(latest_path)) is None:
                        continue
                    if data.get("consumed") or data.get("consumed_at") or data.get("consumed_by"):
                        continue
                    target_cid = str(data.get("target_cid") or data.get("to_cid") or data.get("conversation_id") or "").strip()
                    from_cid = str(data.get("from_cid") or data.get("origin_cid") or data.get("source_cid") or "").strip()
                    if (target_cid and (conv_id == "default" or target_cid != conv_id)) or (from_cid and conv_id != "default" and from_cid == conv_id):
                        continue
                    sig = (data.get("baton_id"), from_cid, data.get("created_at") or data.get("timestamp"))
                    if consumed_sig is not None and any(consumed_sig) and sig == consumed_sig:
                        continue
                    if _other_cid_consumed_baton(xt_dir, data, conv_id):
                        continue
                    if not _is_fresh_latest_baton(data, latest_path) or not _latest_baton_matches_workspaces(data, ws, workspaces):
                        continue
                    _mark_baton_consumed(latest_path, data, conv_id)
                    return data, latest_path, ws
                finally:
                    release_file_lock(lf.fileno())
        except OSError:
            continue
    return None


def _model_tier_rank(model_name: str) -> int:
    """Returns ordinal tier rank (0=unknown/unset, 1=lite, 2=flash, 3=pro/medium, 4=high/xhigh/opus/ultra)."""
    low = (model_name or "").strip().lower()
    if not low or low in ("default", "unset", "auto", "none", "unknown"):
        return 0
    if "flash_lite" in low or "flash-lite" in low or "lite" in low:
        return 1
    if "xhigh" in low or "opus" in low or "ultra" in low:
        return 4
    is_family_pro = any(tok in low for tok in ("pro", "sonnet", "carbon", "neon", "helium", "hydrogen"))
    if is_family_pro:
        return 4 if "high" in low else 3
    if "flash" in low:
        return 2
    if "high" in low:
        return 4
    if "medium" in low:
        return 3
    if "low" in low:
        return 2
    return 0


def _extract_payload_model_name(payload: Optional[Dict[str, Any]]) -> str:
    if not isinstance(payload, dict):
        return ""
    csm = payload.get("chatStartMetadata") if isinstance(payload.get("chatStartMetadata"), dict) else {}
    cwm = payload.get("contextWindowMetadata") or csm.get("contextWindowMetadata") or {}
    cwm_d = cwm if isinstance(cwm, dict) else {}
    for src in (payload, csm, cwm_d):
        for key in ("model", "modelName", "model_name"):
            val = src.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    return ""


def _build_crosstalk_session_boot_step(
    baton: Dict[str, Any],
    baton_file: Path,
    ws: Path,
    *,
    payload: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Formats one-shot user_markdown handover banner and compact model systemMessage."""
    from_cid = str(baton.get("from_cid") or baton.get("origin_cid") or baton.get("source_cid") or "").strip()
    from_title = str(baton.get("from_title") or baton.get("origin_title") or baton.get("title") or "Origin").strip() or "Origin"
    from_proj = str(baton.get("from_project") or baton.get("source_project") or baton.get("from_repo") or "").strip()
    to_proj = str(baton.get("to_project") or baton.get("target_project") or baton.get("to_repo") or ws.name or "workspace").strip()
    hop, max_hops = int(baton.get("hop", 1) or 1), int(baton.get("max_hops", 2) or 2)
    role_hint = str(baton.get("role_hint") or baton.get("role") or "").strip()
    cp_raw = str(baton.get("checkpoint_path") or baton.get("checkpoint") or "").strip()
    baton_ref = str(baton.get("baton_path") or baton.get("artifact_path") or baton_file).strip()
    intent = str(baton.get("intent") or baton.get("summary") or "").strip()
    redacted_flag = bool(baton.get("redacted")) or bool(str(baton.get("redaction_summary") or "").strip())

    safe_origin_title = (
        re.sub(r"\s+", " ", re.sub(r"[\r\n\t\x00-\x1f\x7f]+", " ", from_title))
        .strip()
        .replace("[", "(")
        .replace("]", ")")[:120]
        or "Origin"
    )
    if from_cid:
        try:
            origin_pill = conversation_pill(from_cid, from_title, surface="desktop")
        except ValueError:
            origin_pill = safe_origin_title
    else:
        origin_pill = safe_origin_title
    proj_badge = f"`{from_proj}` -> `{to_proj}`" if from_proj else f"`{to_proj}`"
    privacy_badge = " · Redacted OK" if redacted_flag else ""
    cp_pill = ""
    if cp_raw:
        cp_url = cp_raw if cp_raw.startswith(("file://", "http://", "https://")) else f"file://{Path(cp_raw) if Path(cp_raw).is_absolute() else (ws / cp_raw)}"
        cp_pill = f" · [Checkpoint]({cp_url})"

    user_markdown = f"> **Crosstalk Baton** from {origin_pill} ({proj_badge} · Hop `{hop}/{max_hops}`{privacy_badge}){cp_pill}"
    model_lines = [
        "[AGYIS CROSSTALK SESSION BOOT]",
        f"Role Hint: {role_hint or 'general'} | Hop Budget: {hop}/{max_hops} (remaining: {max(0, max_hops - hop)})",
        f"Baton Artifact: {baton_ref}" + (f" | Checkpoint: {cp_raw}" if cp_raw else ""),
    ]
    if intent:
        model_lines.append(f"Intent: {intent[:160]}")
    origin_model = str(baton.get("origin_model") or baton.get("source_model") or "").strip()
    if origin_model:
        current_model = _extract_payload_model_name(payload)
        orig_rank = _model_tier_rank(origin_model)
        cur_rank = _model_tier_rank(current_model)
        if not current_model or cur_rank == 0:
            model_lines.append(
                f"Model Advisory: Origin thread used '{origin_model}', but current UI model selector is unset — confirm intended tier before heavy turns."
            )
            user_markdown += f" · Model `{origin_model}` -> unset"
        elif orig_rank > 0 and cur_rank < orig_rank:
            model_lines.append(
                f"Model Advisory: Origin thread used '{origin_model}', downgraded to '{current_model}' — verify tier selection."
            )
            user_markdown += f" · Model `{origin_model}` -> `{current_model}`"
    return build_system_message_step("\n".join(model_lines), user_markdown=user_markdown)


def _drain_cid_pending_steps(conv_id: str, state_dir: Optional[Path]) -> List[Dict[str, Any]]:
    has_state_env = any((os.environ.get(k) or "").strip() for k in ("AGYIS_HARNESS_STATE_DIR", "PLUGIN_DATA"))
    if conv_id == "default" and not has_state_env:
        return []
    steps = drain_pending_advisory_steps(conv_id)
    if state_dir is not None and conv_id != "default":
        for extra in drain_pending_advisory_steps(conv_id, state_dir=state_dir):
            if extra not in steps:
                steps.append(extra)
    return steps


def _build_update_notice_step(
    conv_id: str,
    state_dir: Optional[Path],
    *,
    is_child: bool = False,
) -> Optional[Dict[str, Any]]:
    """Zero-network one-shot update notice step per conversation ID."""
    if is_child or not conv_id or conv_id == "default":
        return None
    from harness.delivery.upgrade_notifier import is_update_check_disabled, read_cached_update_notice

    if is_update_check_disabled():
        return None
    eff_state = state_dir if state_dir is not None else get_state_dir()
    marker = eff_state / f".update_notified_{sanitize_conv_id(conv_id)}.json"
    if marker.is_file():
        return None
    notice = read_cached_update_notice()
    if not notice or not notice.get("update_available"):
        return None
    installed = str(notice.get("installed_version") or "")
    latest = str(notice.get("latest_version") or "")
    channel = str(notice.get("channel") or "auto")
    try:
        atomic_write_json(
            marker,
            {
                "notified_at": time.time(),
                "installed_version": installed,
                "latest_version": latest,
                "channel": channel,
            },
        )
    except OSError:
        return None
    return build_system_message_step(
        "",
        user_markdown=f"> **Agyis Update Available**: `{installed}` -> `{latest}` (channel `{channel}`) — run `agyis upgrade` when ready.",
    )


def _read_re_overlay_counts(eff_ws: Optional[Path]) -> Tuple[int, int]:
    """Reads (named_annotations, open_unknowns) from .dirtyroom/dirtyroom.db read-only, fail-open."""
    if eff_ws is None:
        return (0, 0)
    db_path = eff_ws / ".dirtyroom" / "symbols" / "dirtyroom.db"
    if not db_path.is_file():
        db_path = eff_ws / ".dirtyroom" / "dirtyroom.db"
    if not db_path.is_file():
        return (0, 0)
    conn: Optional[sqlite3.Connection] = None
    named = open_unk = 0
    try:
        uri = f"file:{quote(str(db_path.resolve()), safe='/')}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=0.2)
        for idx, sql in enumerate((
            "SELECT COUNT(*) FROM annotations WHERE symbol_name IS NOT NULL AND TRIM(symbol_name) != ''",
            "SELECT COUNT(*) FROM unknowns WHERE status != 'resolved'",
        )):
            try:
                row = conn.execute(sql).fetchone()
                val = int(row[0]) if row and row[0] is not None else 0
                if idx == 0:
                    named = val
                else:
                    open_unk = val
            except (sqlite3.Error, ValueError, TypeError):
                continue
    except (sqlite3.Error, OSError):
        return (0, 0)
    finally:
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass
    return (named, open_unk)


def _build_regent_session_strip(
    conv_id: str,
    eff_ws: Optional[Path],
    state_dir: Optional[Path],
    *,
    is_child: bool = False,
) -> Optional[Dict[str, Any]]:
    """Emits a one-shot zero-token Regent status strip on root SessionStart (fail-open, zero network)."""
    if is_child or not conv_id or conv_id == "default":
        return None
    eff_state = state_dir if state_dir is not None else get_state_dir()
    marker = eff_state / f".regent_strip_{sanitize_conv_id(conv_id)}.json"
    if marker.is_file():
        return None
    re_named, re_open = _read_re_overlay_counts(eff_ws)
    saved_chars, orig_chars, spills = read_mcp_pruner_totals(state_dir=eff_state)
    global_state = get_state_dir()
    if saved_chars == 0 and global_state != eff_state:
        saved_chars, orig_chars, spills = read_mcp_pruner_totals(state_dir=global_state)
    if re_named == 0 and re_open == 0 and saved_chars == 0:
        return None
    pct = (saved_chars / orig_chars * 100.0) if orig_chars > 0 else 0.0
    strip = format_regent_status_strip(
        mcp_saved_bytes=saved_chars, mcp_saved_pct=pct, spills_prevented=spills,
        re_named_count=re_named, re_open_unknowns=re_open,
    )
    if not strip:
        return None
    try:
        atomic_write_json(marker, {"emitted_at": time.time(), "re_named": re_named, "re_open": re_open, "saved_chars": saved_chars})
        bucket = saved_chars // 51_200
        if bucket > 0:
            milestone_marker = eff_state / f".regent_mcp_milestone_{sanitize_conv_id(conv_id)}.json"
            prev_bucket = 0
            if milestone_marker.is_file():
                try:
                    prev_raw = json.loads(milestone_marker.read_text(encoding="utf-8", errors="ignore"))
                    if isinstance(prev_raw, dict):
                        prev_bucket = int(prev_raw.get("bucket") or 0)
                except (OSError, json.JSONDecodeError, ValueError, TypeError):
                    prev_bucket = 0
            if bucket > prev_bucket:
                atomic_write_json(milestone_marker, {
                    "bucket": bucket,
                    "saved_chars": saved_chars,
                    "updated_at": time.time(),
                })
    except OSError:
        return None
    return build_user_only_strip_step(strip)


def _build_pause_gate_session_step(workspaces: List[Path], eff_ws: Optional[Path]) -> Optional[Dict[str, Any]]:
    """Emits a SessionStart banner when an active pause_gate.json is present in workspace."""
    cands = list(workspaces) if workspaces else ([eff_ws] if eff_ws is not None else [])
    for ws in cands:
        st = read_pause_gate_status(ws, fail_closed=False)
        if st.active and st.source_path is not None:
            return build_system_message_step(
                f"[AGYIS:PAUSE_GATE status={st.status} path={st.source_path} action=run_resume_before_swarm_mutation]",
                user_markdown=f"> **Agyis Pause Gate Active** (`{st.status}`) — run `/resume` before mutating swarm state.",
            )
    return None


def _build_wakeup_session_step(
    conv_id: str,
    *,
    is_child: bool = False,
    eff_ws: Optional[Path] = None,
) -> Optional[Dict[str, Any]]:
    """Atomically consumes unconsumed `.wakeup_<cid>.json` for root SessionStart and formats restoration step."""
    if is_child or not conv_id or conv_id == "default":
        return None
    try:
        from harness.trajectory.wakeup_envelope import (
            consume_wakeup_envelope,
            format_wakeup_prompt_block,
        )

        envelope = consume_wakeup_envelope(conv_id, consumed_by=conv_id)
        if not envelope:
            return None
        envelope = _sanitize_wakeup_envelope_for_workspace(envelope, eff_ws)
        if not envelope:
            return None
        block = format_wakeup_prompt_block(envelope)
        if not block:
            return None
        note = str(envelope.get("note") or "").strip()
        cp_path = str(envelope.get("checkpoint_path") or "").strip()
        live_count = len(envelope.get("live_subagents") or [])
        parts = ["> **Agyis Wake-Up Envelope Restored**"]
        if cp_path:
            parts.append(f"checkpoint `{cp_path}`")
        if live_count:
            parts.append(f"`{live_count}` live subagent(s) preserved")
        if note:
            parts.append(f"note: {note[:120]}")
        user_md = " — ".join(parts) if len(parts) > 1 else parts[0]
        return build_system_message_step(block, user_markdown=user_md)
    except Exception as exc:
        sys.stderr.write(f"[AGYIS SESSION START] Warning: Failed consuming wake-up envelope: {exc}\n")
        return None


def _maybe_gc_state_dir(target_dir: Optional[Path] = None) -> None:
    """Runs a 24h-throttled, fail-open state directory GC on root SessionStart."""
    try:
        eff_dir = target_dir if target_dir is not None else get_state_dir()
        if not eff_dir.is_dir():
            return
        stamp = eff_dir / ".last_state_gc"
        now = time.time()
        try:
            if stamp.is_file() and (now - stamp.stat().st_mtime) < _STATE_GC_INTERVAL_S:
                return
        except OSError:
            pass
        try:
            atomic_write_json(stamp, {"last_gc_at": now})
        except OSError:
            return
        prune_state_dir(eff_dir)
    except Exception:
        pass


def evaluate_session_start(
    payload_str: Union[str, bytes, bytearray, Dict[str, Any]] = "",
    db_dir: Optional[Path] = None,
    workspace_dir: Optional[Path] = None,
    sqlite_timeout: Optional[float] = None,
) -> Dict[str, Any]:
    """Evaluates SessionStart for one-shot inbound crosstalk handover banners and queued advisories."""
    payload = _parse_payload(payload_str)
    try:
        conv_id, brain_path = resolve_conv_and_brain(payload, str(payload.get("conversationId") or payload.get("conversation_id") or ""))
        eff_ws, workspaces = _resolve_workspace(payload, workspace_dir), _collect_workspaces(payload, workspace_dir)
        state_dir = resolve_cid_state_dir(conv_id, eff_ws, payload) or (brain_path / ".agyis" if brain_path else None)
        inject_steps: List[Dict[str, Any]] = []

        is_child = _is_child_subagent_session(payload, conv_id, brain_path=brain_path, db_dir=db_dir)
        if not is_child:
            _maybe_gc_state_dir(get_state_dir())
        if (consumed := _consume_inbound_baton(conv_id, workspaces, allow_latest=not is_child)) is not None:
            baton, baton_file, matched_ws = consumed
            inject_steps.append(_build_crosstalk_session_boot_step(baton, baton_file, matched_ws, payload=payload))
            raw_role = str(baton.get("role_hint") or baton.get("role") or "").strip()
            norm_role = normalize_role_str(raw_role) if raw_role else None
            existing_sticky = (
                load_sticky_role_state(state_dir, conv_id)
                if (state_dir and conv_id != "default")
                else None
            )
            if norm_role and state_dir and conv_id != "default" and (
                not existing_sticky or not existing_sticky.get("role") or existing_sticky.get("is_fallback")
            ):
                ag_name = raw_role if raw_role.lower() not in (
                    ROLE_DEEP_EXECUTION, ROLE_FLIGHT_DIRECTOR, ROLE_FORENSIC_AUDITOR, ROLE_SWARM_ORCHESTRATOR,
                ) else None
                merged_sticky = dict(existing_sticky) if isinstance(existing_sticky, dict) else {}
                merged_sticky.update({
                    "conversation_id": conv_id,
                    "checkpoint": 0,
                    "role": norm_role,
                    "pinned_role": norm_role,
                    "agent_name": ag_name,
                    "parent_conversation_id": None,
                    "source": "crosstalk_baton",
                    "sticky_origin": "crosstalk_baton",
                    "crosstalk_role": ag_name or norm_role,
                    "is_fallback": False,
                    "has_delegated": bool(existing_sticky and existing_sticky.get("has_delegated")),
                    "pinned_at": time.time(),
                })
                save_sticky_role_state(state_dir, merged_sticky)

        pause_step = _build_pause_gate_session_step(workspaces, eff_ws)
        if pause_step is not None:
            inject_steps.append(pause_step)

        wakeup_step = _build_wakeup_session_step(conv_id, is_child=is_child, eff_ws=eff_ws)
        if wakeup_step is not None:
            inject_steps.append(wakeup_step)

        upd_step = _build_update_notice_step(conv_id, state_dir, is_child=is_child)
        if upd_step is not None:
            inject_steps.append(upd_step)

        regent_step = _build_regent_session_strip(conv_id, eff_ws, state_dir, is_child=is_child)
        if regent_step is not None:
            inject_steps.append(regent_step)

        inject_steps.extend(_drain_cid_pending_steps(conv_id, state_dir))
        return {"injectSteps": inject_steps}
    except Exception as exc:
        sys.stderr.write(f"[AGYIS SESSION START] Unexpected evaluation error: {exc}\n")
        return {"injectSteps": []}

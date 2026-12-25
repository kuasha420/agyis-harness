# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Agyis Crosstalk Baton, Envelope & Guard Helpers.

Extracted from `crosstalk.py` to keep delivery modules focused and cleanly
bounded (<650L) while preserving full backward-compatible re-exports.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any, Dict, Optional, Sequence, Tuple, Union

from harness.delivery.git_hygiene import configure_git_exclude
from harness.utils.state import atomic_write_json, sanitize_conv_id

MAX_CROSSTALK_HOPS: int = 2
HARD_MAX_CROSSTALK_HOPS: int = 3
CROSSTALK_LEDGER_SUBDIR: str = ".agents/artifacts/crosstalk"
CROSSTALK_TAG_PREFIX: str = "crosstalk"

_ENVELOPE_BLOCK_RE = re.compile(
    r"\[CROSSTALK-V1\][^\n]*\n(?P<body>[\s\S]*?)\n\[/CROSSTALK-V1\]",
)
_INLINE_HOP_RE = re.compile(r"\[CROSSTALK-HOP:\s*(\d+)\s*/\s*(\d+)\s*\]", re.IGNORECASE)
_INLINE_ROLE_RE = re.compile(r"\[CROSSTALK-ROLE:\s*([^\]\r\n]+?)\s*\]", re.IGNORECASE)
_AGYIS_ROLE_RE = re.compile(r"\[AGYIS-ROLE:\s*([^\]\r\n]+?)\s*\]", re.IGNORECASE)
_DIRTYROOM_TEXT_RE = re.compile(r"(?:^|[\s\"'`(/\\])\.dirtyroom(?:[/\\]|$|\s|[\"'`),;:\]])", re.IGNORECASE)
_SENSITIVE_ARTIFACT_RE = re.compile(r"(?:^|[/\\])(?:\.env(?:\.[^/\\]+)?|[^/\\]+\.(?:pem|key))$", re.IGNORECASE)

_ROLE_HINT_ALIASES: Dict[str, str] = {
    "coordinator": "coordinator",
    "agyis_coordinator": "coordinator",
    "builder": "builder",
    "agyis_builder": "builder",
    "reviewer": "reviewer",
    "agyis_reviewer": "reviewer",
    "auditor": "auditor",
    "agyis_auditor": "auditor",
    "investigator": "investigator",
    "agyis_investigator": "investigator",
    "custodian": "custodian",
    "agyis_custodian": "custodian",
    "planner": "planner",
    "agyis_planner": "planner",
    "architect": "architect",
    "agyis_architect": "architect",
    "swarm_orchestrator": "swarm_orchestrator",
    "agyis_swarm_orchestrator": "swarm_orchestrator",
    "deep_execution": "deep_execution",
    "flight_director": "flight_director",
    "forensic_auditor": "forensic_auditor",
}


def _normalize_role_hint_token(raw: Optional[str]) -> Optional[str]:
    if not raw or not isinstance(raw, str):
        return None
    stripped = raw.strip()
    if not stripped or stripped.lower() in ("none", "null"):
        return None
    norm = stripped.lower().replace("-", "_")
    return _ROLE_HINT_ALIASES.get(norm, stripped)


def has_explicit_role_marker(text: Optional[str]) -> bool:
    """Returns True when text contains an explicit `[CROSSTALK-ROLE: ...]` or `[AGYIS-ROLE: ...]` tag."""
    if not text or not isinstance(text, str):
        return False
    return bool(_INLINE_ROLE_RE.search(text) or _AGYIS_ROLE_RE.search(text))


def resolve_crosstalk_role_hint(role_hint: Optional[str] = None, text: str = "") -> Optional[str]:
    """Resolves explicit `role_hint` or embedded `[CROSSTALK-ROLE:]` / `[AGYIS-ROLE:]` markers cleanly."""
    explicit = _normalize_role_hint_token(role_hint)
    if explicit:
        return explicit
    if not text or not isinstance(text, str):
        return None
    for pattern in (_INLINE_ROLE_RE, _AGYIS_ROLE_RE):
        match = pattern.search(text)
        if match:
            resolved = _normalize_role_hint_token(match.group(1))
            if resolved:
                return resolved
    parsed = parse_crosstalk_envelope(text)
    if parsed and parsed.get("role_hint"):
        return _normalize_role_hint_token(str(parsed["role_hint"]))
    return None


def serialize_crosstalk_envelope(envelope: Dict[str, Any]) -> str:
    """Serializes a structured `[CROSSTALK-V1]` baton header block for prompt handoffs."""
    hop = int(envelope.get("hop") or 1)
    max_hops = int(envelope.get("max_hops") or MAX_CROSSTALK_HOPS)
    role_hint = resolve_crosstalk_role_hint(envelope.get("role_hint")) or ""
    header_parts = ["[CROSSTALK-V1]", f"[CROSSTALK-HOP: {hop}/{max_hops}]"]
    if role_hint:
        header_parts.append(f"[CROSSTALK-ROLE: {role_hint}]")
    lineage = [str(x).strip() for x in (envelope.get("lineage") or []) if str(x).strip()]
    proj_lineage = [str(x).strip() for x in (envelope.get("project_lineage") or []) if str(x).strip()]
    audit_proj_lineage = [str(x).strip() for x in (envelope.get("audit_project_lineage") or []) if str(x).strip()]
    artifacts = [str(x).strip() for x in (envelope.get("artifacts") or []) if str(x).strip()]
    lines = [
        " ".join(header_parts),
        f"from_cid: {str(envelope.get('from_cid') or 'none').strip() or 'none'}",
        f"from_project: {str(envelope.get('from_project') or 'unknown').strip() or 'unknown'}",
        f"to_project: {str(envelope.get('to_project') or 'unknown').strip() or 'unknown'}",
        f"intent: {str(envelope.get('intent') or 'handoff').strip() or 'handoff'}",
        f"hop: {hop}/{max_hops}",
        f"role_hint: {role_hint or 'none'}",
        f"group_id: {str(envelope.get('group_id') or 'none').strip() or 'none'}",
        f"lineage: {','.join(lineage) if lineage else 'none'}",
        f"project_lineage: {','.join(proj_lineage) if proj_lineage else 'none'}",
    ]
    if audit_proj_lineage:
        lines.append(f"audit_project_lineage: {','.join(audit_proj_lineage)}")
    origin_model = str(envelope.get("origin_model") or "").strip()
    if origin_model:
        lines.append(f"origin_model: {origin_model}")
    target_model = str(envelope.get("target_model") or "").strip()
    if target_model:
        lines.append(f"target_model: {target_model}")
    lines.append(f"artifacts: {','.join(artifacts) if artifacts else 'none'}")
    if envelope.get("custody_reset"):
        lines.append("custody_reset: true")
    lines.append("[/CROSSTALK-V1]")
    return "\n".join(lines)


def parse_crosstalk_envelope(text: str) -> Optional[Dict[str, Any]]:
    """Parses a `[CROSSTALK-V1]` baton header (or inline hop/role markers) from prompt text."""
    if not text or not isinstance(text, str):
        return None
    m = _ENVELOPE_BLOCK_RE.search(text)
    if m:
        parsed: Dict[str, Any] = {
            "from_cid": None, "from_project": None, "to_project": None, "intent": "handoff",
            "hop": 1, "max_hops": MAX_CROSSTALK_HOPS, "role_hint": None, "group_id": None,
            "lineage": [], "project_lineage": [], "artifacts": [],
        }
        for raw_line in m.group("body").splitlines():
            if ":" not in raw_line:
                continue
            key, val = raw_line.split(":", 1)
            k, v = key.strip().lower(), val.strip()
            if k in ("from_cid", "from_project", "to_project", "intent", "role_hint", "group_id", "origin_model", "target_model"):
                parsed[k] = None if (not v or v.lower() == "none") else v
            elif k == "hop":
                if "/" in v:
                    h_part, m_part = v.split("/", 1)
                    if h_part.strip().isdigit():
                        parsed["hop"] = int(h_part.strip())
                    if m_part.strip().isdigit():
                        parsed["max_hops"] = int(m_part.strip())
                elif v.isdigit():
                    parsed["hop"] = int(v)
            elif k == "max_hops" and v.isdigit():
                parsed["max_hops"] = int(v)
            elif k in ("lineage", "project_lineage", "audit_project_lineage", "artifacts") and v and v.lower() != "none":
                parsed[k] = [item.strip() for item in v.split(",") if item.strip()]
            elif k == "custody_reset":
                parsed["custody_reset"] = v.lower() in ("true", "1", "yes")
        return parsed

    hop_m, role_m = _INLINE_HOP_RE.search(text), _INLINE_ROLE_RE.search(text)
    agyis_m = _AGYIS_ROLE_RE.search(text) if not role_m else None
    raw_role = role_m.group(1).strip() if role_m else (agyis_m.group(1).strip() if agyis_m else None)
    if hop_m or raw_role:
        return {
            "from_cid": None, "from_project": None, "to_project": None, "intent": "handoff",
            "hop": int(hop_m.group(1)) if hop_m else 1,
            "max_hops": int(hop_m.group(2)) if hop_m else MAX_CROSSTALK_HOPS,
            "role_hint": raw_role,
            "group_id": None, "lineage": [], "project_lineage": [], "artifacts": [],
        }
    return None


def validate_crosstalk_guards(
    *,
    hop: int,
    max_hops: int = MAX_CROSSTALK_HOPS,
    caller_cid: Optional[str] = None,
    target_cid: Optional[str] = None,
    from_project: Optional[str] = None,
    to_project: Optional[str] = None,
    lineage: Optional[Sequence[str]] = None,
    project_lineage: Optional[Sequence[str]] = None,
    artifacts: Optional[Sequence[str]] = None,
    raw_text: str = "",
    inbound_max_hops: Optional[int] = None,
) -> Tuple[bool, Optional[str], Optional[str]]:
    """Enforces hop bounds, self-target/cycle bans, and `.dirtyroom/` outbound blocks."""
    if hop < 1:
        return False, "invalid_hops", f"--hops must be >= 1 (got {hop}); crosstalk hop indices are 1-based."
    if max_hops < 1:
        return False, "invalid_hops", f"--max-hops must be >= 1 (got {max_hops}; allowed range 1..{HARD_MAX_CROSSTALK_HOPS})."
    if max_hops > HARD_MAX_CROSSTALK_HOPS:
        return False, "hop_limit_exceeded", f"max_hops={max_hops} exceeds HARD_MAX_CROSSTALK_HOPS={HARD_MAX_CROSSTALK_HOPS}."
    if hop > max_hops:
        msg = f"Crosstalk hop {hop}/{max_hops} exceeds hop budget (hard ceiling {HARD_MAX_CROSSTALK_HOPS})."
        if inbound_max_hops is not None:
            msg += f" (inbound baton capped max_hops={inbound_max_hops}; pass --reset-custody to start an operator-authorized fresh custody wave)"
        return False, "hop_limit_exceeded", msg

    c_cid, t_cid = (caller_cid or "").strip(), (target_cid or "").strip()
    if c_cid and t_cid and c_cid == t_cid:
        return False, "self_target", f"Self-target crosstalk blocked: target_cid '{t_cid}' matches caller_cid."

    cid_hist = [str(x).strip() for x in (lineage or []) if str(x).strip()]
    if t_cid and t_cid in cid_hist:
        return False, "cycle_detected", f"Crosstalk CID cycle detected: target '{t_cid}' is already in lineage {cid_hist}."

    from_norm, to_norm = (from_project or "").strip().lower(), (to_project or "").strip().lower()
    proj_hist = [str(x).strip().lower() for x in (project_lineage or []) if str(x).strip()]
    if to_norm and from_norm and from_norm != to_norm and to_norm in proj_hist:
        return False, "cycle_detected", f"Cross-project cycle blocked ({from_project} -> {to_project} revisits {proj_hist})."

    for art in artifacts or ():
        art_s = str(art or "").strip()
        if not art_s:
            continue
        if ".dirtyroom" in art_s.lower():
            return False, "dirtyroom_leakage", f"Outbound `.dirtyroom/` artifact blocked: '{art_s}'."
        if _SENSITIVE_ARTIFACT_RE.search(art_s):
            return False, "sensitive_artifact_blocked", f"Outbound sensitive artifact blocked: '{art_s}'."

    if raw_text and _DIRTYROOM_TEXT_RE.search(raw_text):
        return False, "dirtyroom_leakage", "Outbound payload references `.dirtyroom/` and was blocked cleanly."
    return True, None, None


def read_inbound_baton(workspace_path: Union[str, Path], conversation_id: str) -> Optional[Dict[str, Any]]:
    """Reads `<workspace>/.agents/artifacts/crosstalk/inbound_<cid>.json` if present."""
    cid = sanitize_conv_id(conversation_id, default="")
    if not cid:
        return None
    baton_path = Path(workspace_path) / CROSSTALK_LEDGER_SUBDIR / f"inbound_{cid}.json"
    if not baton_path.is_file():
        return None
    try:
        data = json.loads(baton_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None
        if str(data.get("direction") or "").strip().lower() == "outbound":
            return None
        return data
    except (OSError, json.JSONDecodeError, ValueError):
        return None


def _persist_crosstalk_ledger(
    workspace_path: Union[str, Path],
    direction: str,
    conversation_id: str,
    payload: Dict[str, Any],
) -> Path:
    """Atomically writes inbound/outbound Tier-1 ledger JSON and ensures git exclude hygiene."""
    ws = Path(workspace_path).resolve()
    safe_id = sanitize_conv_id(conversation_id)
    target_path = ws / CROSSTALK_LEDGER_SUBDIR / f"{direction}_{safe_id}.json"
    record = dict(payload)
    dir_norm = str(direction or "").strip().lower()
    if dir_norm == "inbound":
        record.setdefault("direction", "inbound")
        record.setdefault("kind", "inbound_baton")
    elif dir_norm == "outbound":
        record.setdefault("direction", "outbound")
        record.setdefault("kind", "outbound_ledger")
    atomic_write_json(target_path, record, indent=2)
    if (ws / ".git").exists():
        try:
            configure_git_exclude(ws)
        except (OSError, ValueError):
            pass
    return target_path


def reconcile_inbound_baton(
    workspace_path: Union[str, Path],
    conversation_id: str,
    payload: Dict[str, Any],
) -> Path:
    """Writes or reconciles `inbound_<cid>.json` preserving consumed flags across SessionStart races."""
    existing = read_inbound_baton(workspace_path, conversation_id)
    merged = dict(payload)
    merged["direction"] = "inbound"
    merged["kind"] = "inbound_baton"
    merged.setdefault("to_cid", conversation_id)
    if existing:
        if existing.get("consumed") is True:
            merged["consumed"] = True
            for ck in ("consumed_at", "consumed_by", "status"):
                if existing.get(ck) is not None:
                    merged[ck] = existing[ck]
        if not merged.get("role_hint") and existing.get("role_hint"):
            merged["role_hint"] = existing["role_hint"]
    return _persist_crosstalk_ledger(workspace_path, "inbound", conversation_id, merged)


def write_handoff_ledgers(
    tgt_ws_path: Optional[Path],
    src_ws_path: Optional[Path],
    new_cid: str,
    baton_record: Dict[str, Any],
) -> Tuple[Optional[Path], Optional[Path]]:
    """Persists distinct inbound baton (`tgt_ws_path`) and outbound audit ledger (`src_ws_path`)."""
    inbound_path: Optional[Path] = None
    if tgt_ws_path and tgt_ws_path.is_dir():
        inbound_payload = {
            **baton_record,
            "direction": "inbound",
            "kind": "inbound_baton",
            "to_cid": new_cid,
            "target_workspace": str(tgt_ws_path),
        }
        inbound_path = reconcile_inbound_baton(tgt_ws_path, new_cid, inbound_payload)

    outbound_path: Optional[Path] = None
    if src_ws_path and src_ws_path.is_dir():
        outbound_payload = {
            **baton_record,
            "direction": "outbound",
            "kind": "outbound_ledger",
            "to_cid": new_cid,
        }
        outbound_path = _persist_crosstalk_ledger(src_ws_path, "outbound", new_cid, outbound_payload)
    return inbound_path, outbound_path


def load_checkpoint_attachment(
    source_ws: Optional[Path],
    caller_cid: Optional[str],
    checkpoint_path: Optional[Union[str, Path]],
) -> Tuple[Optional[str], str]:
    """Loads bounded checkpoint excerpt and workspace-relative pointer if requested."""
    cand: Optional[Path] = None
    if checkpoint_path is not None and str(checkpoint_path).strip():
        cand = Path(checkpoint_path).expanduser()
        if not cand.is_absolute() and source_ws is not None:
            cand = source_ws / cand
    elif source_ws is not None:
        cp_dir = source_ws / ".agents" / "artifacts" / "checkpoints"
        if caller_cid:
            safe = sanitize_conv_id(caller_cid, default="")
            if safe and (cp_dir / f"{safe}.md").is_file():
                cand = cp_dir / f"{safe}.md"
        if cand is None and (cp_dir / "latest.md").is_file():
            cand = cp_dir / "latest.md"

    if cand is None or not cand.is_file():
        return None, ""
    try:
        text = cand.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None, ""

    rel_or_path = str(cand)
    if source_ws is not None:
        try:
            rel_or_path = cand.resolve().relative_to(source_ws.resolve()).as_posix()
        except (ValueError, OSError):
            rel_or_path = str(cand)

    excerpt = text[:1200] + ("\n...[checkpoint truncated]" if len(text) > 1200 else "")
    return rel_or_path, excerpt


def resolve_origin_model_tier(
    explicit_origin_model: Optional[str],
    eff_caller_cid: Optional[str],
) -> Optional[str]:
    """Resolves the originating thread's model tier from explicit arg, env, or SQLite metadata."""
    import os

    if explicit_origin_model and str(explicit_origin_model).strip():
        return str(explicit_origin_model).strip()
    for env_key in ("AGYIS_MODEL", "ANTIGRAVITY_MODEL", "GEMINI_MODEL"):
        val = (os.environ.get(env_key) or "").strip()
        if val:
            return val
    if eff_caller_cid:
        try:
            from harness.trajectory.sqlite_reader import read_db_trajectory_state

            metrics = read_db_trajectory_state(eff_caller_cid, timeout=0.3)
            model_name = str(getattr(metrics, "model_name", "") or "").strip()
            if model_name:
                return model_name
        except (ImportError, OSError, ValueError, RuntimeError):
            pass
    return None


__all__ = [
    "CROSSTALK_LEDGER_SUBDIR",
    "CROSSTALK_TAG_PREFIX",
    "HARD_MAX_CROSSTALK_HOPS",
    "MAX_CROSSTALK_HOPS",
    "has_explicit_role_marker",
    "load_checkpoint_attachment",
    "parse_crosstalk_envelope",
    "read_inbound_baton",
    "reconcile_inbound_baton",
    "resolve_crosstalk_role_hint",
    "resolve_origin_model_tier",
    "serialize_crosstalk_envelope",
    "validate_crosstalk_guards",
    "write_handoff_ledgers",
]

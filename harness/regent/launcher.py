# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Dual-mode launcher (Hot /btw attach & Cold Sovereign watch) for Regent Governor (ADR-037)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from harness.fleet.model_aliases import canonicalize_model_id, compare_requested_vs_effective
from harness.regent.briefing import build_mission_briefing
from harness.regent.state import load_regent_state, save_regent_state
from harness.trajectory.lineage import read_conversation_lineage
from harness.utils.conversation_api import call_conversation_service
from harness.utils.state import utc_now_iso
from harness.ux.pills import conversation_pill

VALID_AUTONOMY_MODES: frozenset[str] = frozenset({"advisory", "armed", "disarmed"})
DEFAULT_COLD_WATCHMAN_MODEL = "Gemini Helium (Medium)"

RpcCaller = Callable[[str, Dict[str, Any]], Dict[str, Any]]


def _validate_autonomy(autonomy: str) -> str:
    norm = str(autonomy or "").strip().lower()
    if norm not in VALID_AUTONOMY_MODES:
        raise ValueError(f"Invalid autonomy mode: {autonomy!r}. Expected one of {sorted(VALID_AUTONOMY_MODES)}.")
    return norm


def _safe_pill(cid: str, label: str) -> str:
    """Renders a conversation pill safely even if CID has unusual characters."""
    try:
        return conversation_pill(cid, label)
    except ValueError:
        return label


def _build_turn0_prompt(target_cid: str, autonomy: str, briefing_text: str) -> str:
    """Constructs the Turn-0 [AGYIS-ROLE: regent] prompt for Cold Sovereign launch."""
    return "\n".join([
        "[AGYIS-ROLE: regent]",
        f"You are the Cold Sovereign Regent Governor supervising conversation `{target_cid}`.",
        f"Autonomy override: `{autonomy}` (precedence: disarmed > armed > auto(/goal) > advisory).",
        "",
        "Strict operating contract:",
        "- Zero workspace mutation: NEVER edit repo files or kill host processes directly.",
        "- Every tick begins with one `$0` `agyis regent probe --cid " + target_cid + " --json` call.",
        "- Adaptive one-shot `schedule(DurationSeconds=...)` only: CRUISE 420-600s, WATCHFUL 300-360s, HOT 180-240s, CLOSEOUT 120-180s.",
        "- Silent-by-default: stay silent on healthy ticks; keep steer ratio <= 25%.",
        "- Coordinator-first steering (`agyis regent steer --cid " + target_cid + " --message \"[REGENT-V1] ...\"`).",
        "- Tier B escalation (`--tier direct_worker|fleet_board`) ONLY if coordinator ignored >= 2 ticks or >= 95% OOC.",
        "- Call `invoke_subagent(TypeName=\"research\", Model=\"pro\")` ONLY on HOT FIX_LOOP_CHURN or premature scope parking.",
        "- Self-succeed at 70% context with `[REGENT-HANDOFF-V1]`; retire cleanly with `<artifactDir>/regent_summary.md`.",
        "",
        briefing_text,
    ])


def _extract_conv_fields(resp_data: Any) -> tuple[str, str]:
    """Extracts (regent_cid, effective_model) from a CreateConversation response payload."""
    if not isinstance(resp_data, dict):
        return "", ""
    conv = resp_data.get("conversation") if isinstance(resp_data.get("conversation"), dict) else resp_data
    regent_cid = str(
        conv.get("conversationId")
        or conv.get("conversation_id")
        or conv.get("id")
        or resp_data.get("conversationId")
        or resp_data.get("conversation_id")
        or ""
    ).strip()
    effective_model = str(
        conv.get("effectiveModel")
        or conv.get("effective_model")
        or conv.get("model")
        or resp_data.get("effectiveModel")
        or resp_data.get("effective_model")
        or resp_data.get("model")
        or ""
    ).strip()
    return regent_cid, effective_model


def attach_hot_btw(
    *,
    target_cid: Optional[str] = None,
    regent_cid: Optional[str] = None,
    autonomy: str = "advisory",
    workspace_root: Optional[Path] = None,
    brain_dir: Optional[Path] = None,
    state_dir: Optional[Path] = None,
) -> dict[str, Any]:
    """Attaches a Hot /btw Regent side-thread to a target conversation, resolving parent lineage if omitted."""
    norm_autonomy = _validate_autonomy(autonomy)
    eff_regent_cid = (regent_cid or os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip() or None
    eff_target_cid = (target_cid or "").strip()
    lineage_resolved = False

    if not eff_target_cid and eff_regent_cid:
        parent_cid, _, _ = read_conversation_lineage(eff_regent_cid, brain_dir=brain_dir)
        if parent_cid:
            eff_target_cid = parent_cid.strip()
            lineage_resolved = True

    if not eff_target_cid:
        raise ValueError("target_cid is required when parent lineage cannot be resolved from regent_cid.")

    state = load_regent_state(eff_target_cid, state_dir=state_dir)
    state.update({
        "target_cid": eff_target_cid,
        "regent_cid": eff_regent_cid or state.get("regent_cid"),
        "mode": "hot_btw",
        "autonomy_override": norm_autonomy,
        "updated_at": utc_now_iso(),
    })
    if workspace_root is not None:
        state["workspace_root"] = str(workspace_root)
    saved_path = save_regent_state(eff_target_cid, state, state_dir=state_dir)

    result: Dict[str, Any] = {
        "ok": True,
        "mode": "hot_btw",
        "target_cid": eff_target_cid,
        "regent_cid": state.get("regent_cid"),
        "autonomy_override": norm_autonomy,
        "lineage_resolved": lineage_resolved,
        "state_path": str(saved_path),
        "pill": _safe_pill(eff_target_cid, f"Target {eff_target_cid[:8]}"),
    }
    if state.get("regent_cid"):
        result["regent_pill"] = _safe_pill(str(state["regent_cid"]), f"Regent {str(state['regent_cid'])[:8]}")
    return result


def launch_cold_sovereign(
    target_cid: str,
    *,
    workspace_root: Path,
    brain_dir: Optional[Path] = None,
    state_dir: Optional[Path] = None,
    project_id: Optional[str] = None,
    model: str = DEFAULT_COLD_WATCHMAN_MODEL,
    autonomy: str = "advisory",
    dry_run: bool = True,
    rpc_caller: Optional[RpcCaller] = None,
) -> dict[str, Any]:
    """Builds a <4 KiB briefing and previews or creates a Cold Sovereign Regent conversation."""
    clean_target = (target_cid or "").strip()
    if not clean_target:
        raise ValueError("target_cid must be a non-empty conversation ID.")
    norm_autonomy = _validate_autonomy(autonomy)
    ws = Path(workspace_root)
    resolved_project_id = (project_id if project_id is not None else os.environ.get("ANTIGRAVITY_PROJECT_ID") or "").strip()

    briefing = build_mission_briefing(clean_target, workspace_root=ws, brain_dir=brain_dir)
    model_canonical = canonicalize_model_id(model)
    tags = ["agyis-regent", f"target:{clean_target}"]
    prompt = _build_turn0_prompt(clean_target, norm_autonomy, briefing["text"])
    payload: Dict[str, Any] = {
        "title": f"Regent: {clean_target[:8]}",
        "model": model_canonical or model,
        "tags": tags,
        "prompt": [{"text": prompt}],
    }
    if resolved_project_id:
        payload["projectId"] = resolved_project_id

    base: Dict[str, Any] = {
        "mode": "cold_sovereign",
        "dry_run": bool(dry_run),
        "target_cid": clean_target,
        "autonomy_override": norm_autonomy,
        "model_requested": model,
        "model_canonical": model_canonical,
        "tags": tags,
        "briefing_bytes": briefing["bytes"],
        "briefing_sources": briefing["sources"],
        "briefing_truncated": briefing["truncated"],
        "payload": payload,
        "pill": _safe_pill(clean_target, f"Target {clean_target[:8]}"),
    }

    if dry_run:
        return {
            **base,
            "ok": True,
            "regent_cid": None,
            "model_check": compare_requested_vs_effective(model, ""),
        }

    caller = rpc_caller if rpc_caller is not None else call_conversation_service
    rpc_res = caller("CreateConversation", payload)
    if not isinstance(rpc_res, dict) or not rpc_res.get("ok"):
        return {
            **base,
            "ok": False,
            "regent_cid": None,
            "error": (rpc_res or {}).get("error", "CreateConversation failed") if isinstance(rpc_res, dict) else "CreateConversation failed",
            "rpc_result": rpc_res,
            "model_check": compare_requested_vs_effective(model, ""),
        }

    regent_cid, effective_model = _extract_conv_fields(rpc_res.get("data"))
    model_check = compare_requested_vs_effective(model, effective_model)

    state = load_regent_state(clean_target, state_dir=state_dir)
    state.update({
        "target_cid": clean_target,
        "regent_cid": regent_cid or state.get("regent_cid"),
        "mode": "cold_sovereign",
        "autonomy_override": norm_autonomy,
        "workspace_root": str(ws),
        "model_requested": model,
        "model_canonical": model_canonical,
        "model_effective": effective_model,
        "model_mismatch": bool(model_check["mismatch"]),
        "updated_at": utc_now_iso(),
    })
    saved_path = save_regent_state(clean_target, state, state_dir=state_dir)

    out: Dict[str, Any] = {
        **base,
        "ok": True,
        "regent_cid": regent_cid or None,
        "model_effective": effective_model,
        "model_check": model_check,
        "state_path": str(saved_path),
        "rpc_result": rpc_res,
    }
    if regent_cid:
        out["regent_pill"] = _safe_pill(regent_cid, f"Regent {regent_cid[:8]}")
    return out


__all__ = [
    "DEFAULT_COLD_WATCHMAN_MODEL",
    "VALID_AUTONOMY_MODES",
    "attach_hot_btw",
    "launch_cold_sovereign",
]

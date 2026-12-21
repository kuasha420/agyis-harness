# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Zero-Dependency Stdlib MCP App Server for Agyis Regent Cockpit (v2.1).

Implements newline-delimited JSON-RPC 2.0 over stdin/stdout with MCP App
UI resource hosting (`ui://agyis/hud.html`, `ui://agyis/card.html`),
`io.modelcontextprotocol/ui` capability gating, and Watchtower v2 tools.
"""

from __future__ import annotations

import importlib.resources
import json
import os
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional, TextIO, Union

from harness import __version__
from harness.gui.server import _resolve_brain_dir, get_cached_trajectory
from harness.gui.trajectory_catalog import build_hud_runtime_payload
from harness.gui.trajectory_hud import get_recent_conversations
from harness.gui.watchtower_data import (
    load_cockpit_prefs,
    load_fleet_and_dag_snapshot,
    load_mcp_pruning_telemetry,
    load_obligation_coverage,
    load_policy_and_automations,
    load_re_overlay_snapshot,
    mutate_re_overlay,
    parse_re_artifact_file,
    save_cockpit_prefs,
)
from harness.runtime.feature_flags import is_feature_enabled
from harness.trajectory.quota_pricing import CARBON_SURCHARGE_FLAG, resolve_model_pricing
from harness.watchtower.engine import get_default_engine

HUD_RESOURCE_URI = "ui://agyis/hud.html"
CARD_RESOURCE_URI = "ui://agyis/card.html"
HUD_MIME_TYPE = "text/html;profile=mcp-app"
HUD_FEATURE_FLAG = "interactive_cockpit_mcp"
WATCHTOWER_FEATURE_FLAG = "watchtower_v2"
DEFAULT_PROTOCOL_VERSION = "2025-06-18"
MAX_TOOL_RESULT_BYTES = 950 * 1024  # Strictly under 1 MiB MCP Apps ceiling

_RO_ANNOTATIONS: Dict[str, bool] = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": False,
}
_RW_ANNOTATIONS: Dict[str, bool] = {
    "readOnlyHint": False,
    "destructiveHint": False,
    "idempotentHint": True,
}
_OBSERVATORY_TOOLS = frozenset({
    "app_load_re_overlay",
    "app_load_mcp_telemetry",
    "app_load_observatory",
    "app_re_overlay_mutate",
    "get_watchtower_state",
})
_APP_ONLY_TOOLS = frozenset({
    "app_list_conversations",
    "app_load_trajectory",
    "app_load_re_overlay",
    "app_load_mcp_telemetry",
    "app_load_observatory",
    "app_save_cockpit_prefs",
    "app_re_overlay_mutate",
})
_FILE_ENTRYPOINT_TOOLS = frozenset({"view_re_artifact"})
_HUD_TOOL_NAMES = frozenset({
    "open_trajectory_hud",
    "show_mcp_savings_card",
    "show_obligation_card",
    "get_watchtower_state",
    *_FILE_ENTRYPOINT_TOOLS,
    *_APP_ONLY_TOOLS,
})
_VALID_TABS = frozenset({"trajectory", "re", "mcp", "fleet", "obligations", "policy"})

_HUD_DISABLED_MESSAGE = (
    "MCP Agyis HUD sidebar is gated behind feature flag 'interactive_cockpit_mcp'. "
    "Enable it with `agyis flags enable interactive_cockpit_mcp`, "
    "or run `agyis gui` for the full localhost Trajectory Debug View."
)
_WATCHTOWER_DISABLED_MESSAGE = (
    "Watchtower Observatory tools are gated behind feature flag 'watchtower_v2'. "
    "Enable it with `agyis flags enable watchtower_v2`."
)
_UI_REQUIRED_MESSAGE = (
    "Tool requires an MCP Apps UI-capable host (io.modelcontextprotocol/ui)."
)

_SUMMARY_KEYS = (
    "conversation_id", "transcript_path", "summary", "model", "step_count",
    "checkpoints", "checkpoint_index", "checkpoint_steps", "checkpoint_count",
    "parent_id", "subagents", "subagent_infos", "total_tokens", "max_context_tokens",
    "utilization_pct", "cache_tokens", "is_provisional", "burn_rate_tokens_per_min",
    "velocity_tier", "token_breakdown", "system_prompt_slices", "tool_def_slices",
)


class _FeatureFlagConfigError(Exception):
    """Raised when runtime feature-flag evaluation fails due to invalid config or env."""


def _normalize_optional_path(raw: Optional[Union[str, Path]]) -> Optional[Path]:
    """Normalize optional path arg, treating blank/whitespace strings as None."""
    if raw is None:
        return None
    if isinstance(raw, str):
        cleaned = raw.strip()
        return Path(cleaned) if cleaned else None
    return Path(raw)


def _jsonrpc_result(req_id: Any, result: Dict[str, Any]) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _jsonrpc_error(req_id: Any, code: int, message: str) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def _tool_error(message: str) -> Dict[str, Any]:
    return {"content": [{"type": "text", "text": message}], "isError": True}


def _enforce_result_budget(structured: Dict[str, Any]) -> Dict[str, Any]:
    """Deterministically trims large list tails so tool results remain strictly <950 KiB."""
    if len(json.dumps(structured, default=str).encode("utf-8")) < MAX_TOOL_RESULT_BYTES:
        return structured
    trimmed = dict(structured)
    trimmed["truncated"] = True
    for list_key in ("steps", "items", "annotations", "unknowns", "working_set", "symbols", "conversations", "by_tool"):
        val = trimmed.get(list_key)
        if isinstance(val, list) and val:
            while len(val) > 5 and len(json.dumps(trimmed, default=str).encode("utf-8")) >= MAX_TOOL_RESULT_BYTES:
                val = val[: max(5, len(val) // 2)]
                trimmed[list_key] = val
    if isinstance(trimmed.get("trajectory"), dict):
        traj = dict(trimmed["trajectory"])
        traj["system_prompt_slices"] = []
        traj["tool_def_slices"] = []
        if isinstance(traj.get("checkpoints"), list):
            traj["checkpoints"] = traj["checkpoints"][-10:]
        trimmed["trajectory"] = traj
    return trimmed


def _bounded_summary(traj: Dict[str, Any]) -> Dict[str, Any]:
    """Extracts summary metadata without full steps/subagent_trajectories to stay < 1 MiB."""
    summary = {k: traj.get(k) for k in _SUMMARY_KEYS if k in traj}
    if len(json.dumps(summary, default=str).encode("utf-8")) >= MAX_TOOL_RESULT_BYTES:
        summary["system_prompt_slices"] = []
        summary["tool_def_slices"] = []
        summary["checkpoints"] = (summary.get("checkpoints") or [])[-10:]
    return summary


def _mk_tool(
    name: str,
    description: str,
    props: Dict[str, Any],
    meta: Dict[str, Any],
    *,
    required: Optional[List[str]] = None,
    read_only: bool = True,
) -> Dict[str, Any]:
    schema: Dict[str, Any] = {"type": "object", "properties": props, "additionalProperties": False}
    if required:
        schema["required"] = required
    return {
        "name": name,
        "description": description,
        "inputSchema": schema,
        "annotations": dict(_RO_ANNOTATIONS if read_only else _RW_ANNOTATIONS),
        "_meta": meta,
    }


def _tool_definitions(*, watchtower_enabled: bool = True) -> List[Dict[str, Any]]:
    """Returns canonical 12-tool Regent Cockpit catalog (Dossier §1.3E)."""
    app_meta = {"ui": {"visibility": ["app"]}}
    card_meta = {"ui": {"resourceUri": CARD_RESOURCE_URI}}
    tools: List[Dict[str, Any]] = [
        _mk_tool(
            "open_trajectory_hud",
            "Open the Agyis Regent Cockpit HUD for a conversation or recent sessions.",
            {
                "cid": {"type": "string", "description": "Optional conversation ID (defaults to most recent)."},
                "tab": {"type": "string", "enum": sorted(_VALID_TABS), "description": "Optional initial tab."},
            },
            {
                "ui": {"resourceUri": HUD_RESOURCE_URI},
                "com.google.antigravity/ui": {
                    "entrypoints": [
                        {"type": "aux_pane", "title": "Regent Cockpit", "hideFloatingComposer": True},
                        {"type": "global", "title": "Watchtower"},
                    ]
                },
            },
        ),
        _mk_tool("show_mcp_savings_card", "Render an inline Regent card summarizing MCP output pruning savings.", {"cid": {"type": "string"}}, card_meta),
        _mk_tool("show_obligation_card", "Render an inline Regent card summarizing REA 6.9.0 obligation ledger coverage.", {"workspace": {"type": "string"}}, card_meta),
        _mk_tool(
            "view_re_artifact",
            "Open a .rekb or .ghidramap reverse-engineering artifact in the Regent Cockpit viewer.",
            {"path": {"type": "string"}, "uri": {"type": "string"}},
            {
                "ui": {"resourceUri": HUD_RESOURCE_URI},
                "com.google.antigravity/ui": {
                    "entrypoints": [{"type": "file", "title": "Regent RE Map", "extensions": [".rekb", ".ghidramap"]}]
                },
            },
        ),
        _mk_tool("app_list_conversations", "List recent conversations for the Agyis Regent Cockpit.", {"limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 50}}, app_meta),
        _mk_tool(
            "app_load_trajectory",
            "Load paginated trajectory steps and telemetry for a conversation.",
            {
                "cid": {"type": "string"},
                "parent_id": {"type": "string"},
                "step_offset": {"type": "integer", "minimum": 0, "default": 0},
                "step_limit": {"type": "integer", "minimum": 1, "maximum": 500, "default": 200},
                "order": {"type": "string", "enum": ["asc", "desc"], "default": "asc"},
                "checkpoint_index": {"type": "integer", "minimum": 0},
                "latest_checkpoint_only": {"type": "boolean", "default": False},
            },
            app_meta,
            required=["cid"],
        ),
        _mk_tool(
            "app_save_cockpit_prefs",
            "Persist Regent Cockpit UI preferences eagerly across reloads.",
            {
                "active_tab": {"type": "string"},
                "filter_mode": {"type": "string"},
                "selected_cid": {"type": "string"},
                "compact_cards": {"type": "boolean"},
            },
            app_meta,
            read_only=False,
        ),
    ]
    if watchtower_enabled:
        tools.extend([
            _mk_tool(
                "app_load_re_overlay",
                "Load read-only RE overlay v2 annotations, structs, unknowns, and working set.",
                {"limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 100}, "query": {"type": "string"}},
                app_meta,
            ),
            _mk_tool("app_load_mcp_telemetry", "Load live MCP output pruning telemetry and empirical quota pricing refs.", {"cid": {"type": "string"}}, app_meta),
            _mk_tool(
                "app_load_observatory",
                "Load fleet/DAG, obligation coverage, or policy/automations observatory section.",
                {"section": {"type": "string", "enum": ["fleet", "obligations", "policy"]}, "cid": {"type": "string"}},
                app_meta,
                required=["section"],
            ),
            _mk_tool(
                "app_re_overlay_mutate",
                "Persist an RE overlay annotation or unknown update into .dirtyroom/.",
                {
                    "action": {"type": "string", "enum": ["upsert_annotation", "add_unknown", "resolve_unknown"]},
                    "binary_name": {"type": "string"}, "va": {"type": "string"}, "symbol_name": {"type": "string"},
                    "signature": {"type": "string"}, "summary": {"type": "string"}, "confidence": {"type": "string"},
                    "question": {"type": "string"}, "unknown_id": {"type": "string"}, "resolution": {"type": "string"},
                    "status": {"type": "string"}, "evidence_ref": {"type": "string"},
                },
                app_meta,
                required=["action"],
                read_only=False,
            ),
            _mk_tool(
                "get_watchtower_state",
                "Load unified Watchtower v2 fleet state, 24h metrics, vibe/psychosis gauges, and sidecars.",
                {"refresh": {"type": "boolean", "default": False}},
                {"ui": {"visibility": ["model", "app"]}},
            ),
        ])
    return tools


class MCPAppServer:
    """Pure-stdlib JSON-RPC 2.0 MCP App Server for Agyis Regent Cockpit."""

    def __init__(
        self,
        brain_dir: Optional[Path] = None,
        dev_html_path: Optional[Path] = None,
        workspace_root: Optional[Union[str, Path]] = None,
        state_dir: Optional[Union[str, Path]] = None,
        watchtower_engine: Any = None,
    ) -> None:
        self.brain_dir = Path(brain_dir) if brain_dir is not None else None
        self.dev_html_path = Path(dev_html_path) if dev_html_path is not None else None
        self.workspace_root = _normalize_optional_path(workspace_root)
        self.state_dir = _normalize_optional_path(state_dir)
        self._watchtower_engine = watchtower_engine
        self._client_supports_ui: Optional[bool] = None
        self._client_info: Dict[str, Any] = {}

    def _is_flag_enabled(self, flag_name: str) -> bool:
        try:
            return is_feature_enabled(flag_name, workspace_root=self.workspace_root)
        except ValueError as exc:
            raise _FeatureFlagConfigError(str(exc)) from exc

    def _is_hud_enabled(self) -> bool:
        return self._is_flag_enabled(HUD_FEATURE_FLAG)

    def _is_watchtower_enabled(self) -> bool:
        return self._is_flag_enabled(WATCHTOWER_FEATURE_FLAG)

    def _ui_enabled_for_client(self) -> bool:
        """True unless client completed initialize without io.modelcontextprotocol/ui."""
        return self._client_supports_ui is not False

    def _effective_brain_dir(self) -> Path:
        return _resolve_brain_dir(self.brain_dir)

    def _load_ui_asset(self, filename: str, *, allow_dev_override: bool = False) -> str:
        override = self.dev_html_path if allow_dev_override else None
        if allow_dev_override and override is None:
            env_html = (os.environ.get("AGYIS_MCP_HUD_HTML") or "").strip()
            if env_html:
                override = Path(env_html)
        if override is not None:
            return override.read_text(encoding="utf-8")
        return importlib.resources.files("harness.gui.assets").joinpath(filename).read_text(encoding="utf-8")

    def _build_result(self, text: str, structured: Dict[str, Any]) -> Dict[str, Any]:
        return {"content": [{"type": "text", "text": text}], "structuredContent": _enforce_result_budget(structured)}

    @staticmethod
    def _pick_default_cid(conversations: List[Dict[str, Any]], prefs: Optional[Dict[str, Any]] = None) -> Optional[str]:
        if not conversations:
            return None
        if prefs:
            pref_cid = str(prefs.get("selected_cid") or "").strip()
            if pref_cid and any(str(c.get("id") or "").strip() == pref_cid for c in conversations):
                return pref_cid
        for conv in conversations:
            if str(conv.get("kind") or "") == "root":
                cid_val = str(conv.get("id") or "").strip()
                if cid_val:
                    return cid_val
        return str(conversations[0].get("id") or "").strip() or None

    def _call_open_trajectory_hud(self, args: Dict[str, Any]) -> Dict[str, Any]:
        base_brain = self._effective_brain_dir()
        conversations = get_recent_conversations(brain_dir=base_brain, limit=50)
        prefs = load_cockpit_prefs(self.state_dir)
        default_cid = self._pick_default_cid(conversations)
        raw_cid = args.get("cid")
        target_cid: Optional[str] = None
        if raw_cid is not None:
            if not isinstance(raw_cid, str):
                return _tool_error(f"Invalid conversation id: {raw_cid!r}")
            target_cid = raw_cid.strip() or None
        if target_cid is None:
            target_cid = self._pick_default_cid(conversations, prefs)

        summary_data: Optional[Dict[str, Any]] = None
        if target_cid is not None:
            try:
                summary_data = _bounded_summary(get_cached_trajectory(target_cid, brain_dir=base_brain))
            except ValueError as exc:
                return _tool_error(str(exc))

        raw_tab = str(args.get("tab") or prefs.get("active_tab") or "trajectory").strip()
        active_tab = raw_tab if raw_tab in _VALID_TABS else "trajectory"
        wt_enabled = self._is_watchtower_enabled()
        badges = {"re_named": 0, "mcp_saved_pct": 0.0, "open_unknowns": 0, "obligation_pct": 0.0}
        if wt_enabled:
            re_snap = load_re_overlay_snapshot(self.workspace_root, limit=1)
            mcp_snap = load_mcp_pruning_telemetry(self.state_dir, cid=target_cid)
            ob_snap = load_obligation_coverage(self.workspace_root)
            badges = {
                "re_named": re_snap["counts"]["annotations"],
                "mcp_saved_pct": mcp_snap["saved_pct"],
                "open_unknowns": re_snap["counts"]["unknowns_open"],
                "obligation_pct": ob_snap["coverage_pct"],
            }
        structured: Dict[str, Any] = {
            "active_cid": target_cid,
            "default_cid": default_cid,
            "active_tab": active_tab,
            "conversations": conversations,
            "trajectory": summary_data,
            "runtime": build_hud_runtime_payload(),
            "prefs": prefs,
            "watchtower_enabled": wt_enabled,
            "summary_badges": badges,
        }
        if summary_data:
            text = (
                f"Agyis Regent Cockpit ready for {target_cid} "
                f"({summary_data.get('step_count', 0)} steps, {summary_data.get('utilization_pct', 0.0)}% context)."
            )
        else:
            text = f"Agyis Regent Cockpit ready ({len(conversations)} recent conversations)."
        return self._build_result(text, structured)

    def _call_load_trajectory(self, args: Dict[str, Any]) -> Dict[str, Any]:
        raw_cid = args.get("cid")
        if not isinstance(raw_cid, str) or not raw_cid.strip():
            return _tool_error("Missing or invalid required parameter: cid")
        raw_parent = args.get("parent_id")
        parent_id = raw_parent.strip() if isinstance(raw_parent, str) and raw_parent.strip() else None
        try:
            offset = max(0, int(args.get("step_offset", 0)))
            limit = max(1, min(500, int(args.get("step_limit", 200))))
        except (TypeError, ValueError):
            return _tool_error("Invalid step_offset or step_limit")
        order = args.get("order", "asc")
        if not isinstance(order, str) or order not in ("asc", "desc"):
            return _tool_error(f"Invalid order: {order!r}")
        latest_only = args.get("latest_checkpoint_only", False)
        if not isinstance(latest_only, bool):
            return _tool_error(f"Invalid latest_checkpoint_only: {latest_only!r}")
        raw_cp_idx = args.get("checkpoint_index")
        cp_idx: Optional[int] = None
        if raw_cp_idx is not None:
            if isinstance(raw_cp_idx, bool) or not isinstance(raw_cp_idx, int) or raw_cp_idx < 0:
                return _tool_error(f"Invalid checkpoint_index: {raw_cp_idx!r}")
            cp_idx = raw_cp_idx
        try:
            traj = get_cached_trajectory(raw_cid, brain_dir=self._effective_brain_dir(), parent_id=parent_id)
        except ValueError as exc:
            return _tool_error(str(exc))

        all_steps = traj.get("steps") or []
        total_steps = len(all_steps)
        checkpoints = traj.get("checkpoints") or []
        loaded_cp_idx: Optional[int] = None
        if cp_idx is not None:
            if not checkpoints or cp_idx >= len(checkpoints):
                return _tool_error(f"checkpoint_index out of range: {cp_idx} (available: {len(checkpoints)})")
            loaded_cp_idx = cp_idx
        elif latest_only and checkpoints:
            loaded_cp_idx = len(checkpoints) - 1
        has_earlier = loaded_cp_idx is not None and loaded_cp_idx > 0
        prev_cp_idx = (loaded_cp_idx - 1) if has_earlier and loaded_cp_idx is not None else None
        if total_steps == 0:
            win_start = win_end = 0
            window_steps: List[Any] = []
        elif loaded_cp_idx is not None:
            cp = checkpoints[loaded_cp_idx]
            win_start = max(0, min(total_steps - 1, int(cp.get("start_index", 0))))
            win_end = max(win_start, min(total_steps - 1, int(cp.get("end_index", total_steps - 1))))
            window_steps = all_steps[win_start : win_end + 1]
        else:
            win_start, win_end = 0, total_steps - 1
            window_steps = all_steps[win_start : win_end + 1]
        ordered_steps = list(reversed(window_steps)) if order == "desc" else window_steps
        window_total_steps = len(ordered_steps)
        sliced_steps = ordered_steps[offset : offset + limit]
        next_offset = offset + len(sliced_steps)
        has_more = next_offset < window_total_steps
        idle_misses = sum(1 for s in all_steps if isinstance(s, dict) and s.get("idle_ttl_expired"))
        pricing = resolve_model_pricing(str(traj.get("model") or ""))
        inp_tok = sum(max(0, int(s.get("input_tokens") or 0)) for s in all_steps if isinstance(s, dict))
        out_tok = sum(max(0, int(s.get("output_tokens") or 0)) for s in all_steps if isinstance(s, dict))
        total_tok = max(0, int(traj.get("total_tokens") or 0))
        if inp_tok == 0 and out_tok == 0 and total_tok > 0:
            est_usd = (total_tok * pricing.input_per_m) / 1_000_000.0
        else:
            est_usd = (inp_tok * pricing.input_per_m + out_tok * pricing.output_per_m) / 1_000_000.0
        quota_est = {
            "family": pricing.family,
            "pool": pricing.pool,
            "input_per_m": pricing.input_per_m,
            "output_per_m": pricing.output_per_m,
            "carbon_3x_surcharge": pricing.surcharge_flag == CARBON_SURCHARGE_FLAG,
            "est_usd": round(est_usd, 4),
        }
        structured: Dict[str, Any] = {
            "conversation_id": traj.get("conversation_id", raw_cid),
            "transcript_path": traj.get("transcript_path", ""),
            "summary": traj.get("summary", ""),
            "model": traj.get("model", ""),
            "parent_id": traj.get("parent_id"),
            "steps": sliced_steps,
            "step_offset": offset,
            "step_limit": limit,
            "total_steps": total_steps,
            "order": order,
            "window_start_index": win_start,
            "window_end_index": win_end,
            "window_total_steps": window_total_steps,
            "loaded_checkpoint_index": loaded_cp_idx,
            "has_earlier_checkpoint": has_earlier,
            "prev_checkpoint_index": prev_cp_idx,
            "has_more": has_more,
            "next_offset": next_offset,
            "total_tokens": traj.get("total_tokens", 0),
            "max_context_tokens": traj.get("max_context_tokens", 0),
            "utilization_pct": traj.get("utilization_pct", 0.0),
            "cache_tokens": traj.get("cache_tokens", 0),
            "is_provisional": traj.get("is_provisional", False),
            "burn_rate_tokens_per_min": traj.get("burn_rate_tokens_per_min", 0.0),
            "velocity_tier": traj.get("velocity_tier", "SAFE"),
            "token_breakdown": traj.get("token_breakdown", {}),
            "checkpoints": traj.get("checkpoints", []),
            "checkpoint_index": traj.get("checkpoint_index", 0),
            "checkpoint_steps": traj.get("checkpoint_steps", 0),
            "checkpoint_count": traj.get("checkpoint_count", 0),
            "subagents": traj.get("subagents", []),
            "subagent_infos": traj.get("subagent_infos", {}),
            "system_prompt_slices": traj.get("system_prompt_slices", []),
            "tool_def_slices": traj.get("tool_def_slices", []),
            "idle_ttl_misses": idle_misses,
            "quota_estimate": quota_est,
            "runtime": build_hud_runtime_payload(),
        }
        text = f"Loaded {len(sliced_steps)}/{total_steps} steps for {structured['conversation_id']} (offset={offset}, has_more={has_more})."
        return self._build_result(text, structured)

    def _call_watchtower_tool(self, name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        if name == "show_mcp_savings_card":
            cid = str(args.get("cid") or "").strip() or None
            snap = load_mcp_pruning_telemetry(self.state_dir, cid=cid)
            card = {
                "card_type": "mcp_savings",
                "saved_bytes": snap["saved_bytes"],
                "saved_pct": snap["saved_pct"],
                "est_tokens_saved": snap["est_tokens_saved"],
                "spills_prevented": snap["spills_prevented"],
                "top_tools": snap["by_tool"][:6],
                "pricing_ref": snap["pricing_ref"],
            }
            return self._build_result(f"MCP pruning saved {snap['saved_bytes']} bytes ({snap['saved_pct']}%).", card)
        if name == "show_obligation_card":
            ws_arg = str(args.get("workspace") or "").strip() or self.workspace_root
            ob = load_obligation_coverage(ws_arg)
            gaps = [i for i in ob["items"] if i.get("status") != "verified"][:5]
            card = {
                "card_type": "obligation_verdict",
                "verified": ob["verified"],
                "partial": ob["partial"],
                "open": ob["open"],
                "total_obligations": ob["total_obligations"],
                "coverage_pct": ob["coverage_pct"],
                "vectors": ob["vectors"],
                "top_gaps": gaps,
            }
            return self._build_result(f"Obligation coverage: {ob['verified']}/{ob['total_obligations']} ({ob['coverage_pct']}%).", card)
        if name == "view_re_artifact":
            raw_path = args.get("path") or args.get("uri") or ""
            try:
                artifact = parse_re_artifact_file(raw_path, workspace_root=self.workspace_root)
            except (ValueError, FileNotFoundError, OSError, json.JSONDecodeError) as exc:
                return _tool_error(str(exc))
            return self._build_result(
                f"Loaded RE artifact ({artifact['format']}, {artifact['symbol_count']} symbols).",
                {"active_tab": "re_artifact", "artifact": artifact},
            )
        if name == "app_load_re_overlay":
            try:
                limit = int(args.get("limit", 100))
            except (TypeError, ValueError):
                return _tool_error("Invalid limit")
            snap = load_re_overlay_snapshot(self.workspace_root, limit=limit, query=args.get("query"))
            return self._build_result(f"Loaded RE overlay ({snap['counts']['annotations']} annotations).", snap)
        if name == "app_load_mcp_telemetry":
            snap = load_mcp_pruning_telemetry(self.state_dir, cid=args.get("cid"))
            return self._build_result(f"MCP pruning: {snap['saved_pct']}% saved ({snap['total_calls']} calls).", snap)
        if name == "app_load_observatory":
            section = str(args.get("section") or "").strip()
            if section == "fleet":
                data = load_fleet_and_dag_snapshot(self.workspace_root, brain_dir=self._effective_brain_dir(), cid=args.get("cid"))
            elif section == "obligations":
                data = load_obligation_coverage(self.workspace_root)
            elif section == "policy":
                data = load_policy_and_automations(self.workspace_root)
            else:
                return _tool_error(f"Invalid observatory section: {section!r}")
            return self._build_result(f"Loaded observatory section '{section}'.", {"section": section, **data})
        if name == "app_save_cockpit_prefs":
            try:
                saved = save_cockpit_prefs(self.state_dir, args)
            except (ValueError, OSError) as exc:
                return _tool_error(str(exc))
            return self._build_result("Cockpit preferences saved.", {"saved": True, "prefs": saved})
        if name == "app_re_overlay_mutate":
            try:
                res = mutate_re_overlay(self.workspace_root, str(args.get("action") or ""), args)
            except (ValueError, OSError) as exc:
                return _tool_error(str(exc))
            return self._build_result(f"RE overlay updated ({res['action']}).", res)
        if name == "get_watchtower_state":
            engine = self._watchtower_engine or get_default_engine(
                brain_dir=self._effective_brain_dir(), state_dir=self.state_dir,
            )
            state = engine.get_bounded_mcp_state(
                force_slow=bool(args.get("refresh")), max_bytes=MAX_TOOL_RESULT_BYTES - 16384,
            )
            cnt = state.get("counts") or {}
            text = f"Watchtower v2 state ({cnt.get('p0', 0)} P0, {cnt.get('p1', 0)} P1, {len(state.get('items') or ())} items)."
            return self._build_result(text, state)
        return _tool_error(f"Unknown tool: {name!r}")

    def _handle_resources_list(self, req_id: Any) -> Dict[str, Any]:
        if not self._is_hud_enabled() or not self._ui_enabled_for_client():
            return _jsonrpc_result(req_id, {"resources": []})
        return _jsonrpc_result(req_id, {
            "resources": [
                {
                    "uri": HUD_RESOURCE_URI,
                    "name": "Agyis Regent Cockpit",
                    "description": "Dual-Mode Trajectory, RE Overlay & Watchtower Cockpit",
                    "mimeType": HUD_MIME_TYPE,
                    "_meta": {"ui": {"prefersBorder": False}},
                },
                {
                    "uri": CARD_RESOURCE_URI,
                    "name": "Agyis Regent Card",
                    "description": "Compact non-scrolling inline conversation telemetry card",
                    "mimeType": HUD_MIME_TYPE,
                    "_meta": {"ui": {"prefersBorder": False}, "com.google.antigravity/ui": {"scrollable": False}},
                },
            ]
        })

    def _handle_resources_read(self, req_id: Any, params: Dict[str, Any]) -> Dict[str, Any]:
        uri = params.get("uri")
        if uri == HUD_RESOURCE_URI:
            asset_name, allow_dev = "mcp_app_hud.html", True
            meta: Dict[str, Any] = {"ui": {"prefersBorder": False}}
        elif uri == CARD_RESOURCE_URI:
            asset_name, allow_dev = "mcp_app_card.html", False
            meta = {"ui": {"prefersBorder": False}, "com.google.antigravity/ui": {"scrollable": False}}
        else:
            return _jsonrpc_error(req_id, -32602, f"Unknown resource URI: {uri!r}")
        if not self._is_hud_enabled():
            return _jsonrpc_error(req_id, -32002, _HUD_DISABLED_MESSAGE)
        try:
            html_text = self._load_ui_asset(asset_name, allow_dev_override=allow_dev)
        except (FileNotFoundError, OSError, UnicodeDecodeError) as exc:
            return _jsonrpc_error(req_id, -32603, f"Failed to load HUD asset: {exc}")
        return _jsonrpc_result(req_id, {
            "contents": [{"uri": uri, "mimeType": HUD_MIME_TYPE, "text": html_text, "_meta": meta}]
        })

    def _handle_tools_list(self, req_id: Any) -> Dict[str, Any]:
        if not self._is_hud_enabled():
            return _jsonrpc_result(req_id, {"tools": []})
        tools = _tool_definitions(watchtower_enabled=self._is_watchtower_enabled())
        if not self._ui_enabled_for_client():
            filtered: List[Dict[str, Any]] = []
            for tool in tools:
                tname = tool["name"]
                if tname in _APP_ONLY_TOOLS or tname in _FILE_ENTRYPOINT_TOOLS:
                    continue
                cleaned = {k: v for k, v in tool.items() if k != "_meta"}
                filtered.append(cleaned)
            return _jsonrpc_result(req_id, {"tools": filtered})
        return _jsonrpc_result(req_id, {"tools": tools})

    def _handle_tools_call(self, params: Dict[str, Any]) -> Dict[str, Any]:
        name = params.get("name")
        args = params.get("arguments")
        if args is None:
            args = {}
        if not isinstance(args, dict):
            return _tool_error("Tool arguments must be an object")
        if not isinstance(name, str) or not name:
            return _tool_error(f"Unknown tool: {name!r}")
        if name in _HUD_TOOL_NAMES and not self._is_hud_enabled():
            return _tool_error(_HUD_DISABLED_MESSAGE)
        if name in _OBSERVATORY_TOOLS and not self._is_watchtower_enabled():
            return _tool_error(_WATCHTOWER_DISABLED_MESSAGE)
        if (name in _APP_ONLY_TOOLS or name in _FILE_ENTRYPOINT_TOOLS) and not self._ui_enabled_for_client():
            return _tool_error(_UI_REQUIRED_MESSAGE)
        if name == "open_trajectory_hud":
            return self._call_open_trajectory_hud(args)
        if name == "app_list_conversations":
            raw_limit = args.get("limit", 50)
            if isinstance(raw_limit, bool) or not isinstance(raw_limit, int):
                try:
                    raw_limit = int(raw_limit)
                except (TypeError, ValueError):
                    return _tool_error(f"Invalid limit: {raw_limit!r}")
            convos = get_recent_conversations(brain_dir=self._effective_brain_dir(), limit=max(1, min(200, raw_limit)))
            prefs = load_cockpit_prefs(self.state_dir)
            default_cid = self._pick_default_cid(convos)
            return self._build_result(
                f"Found {len(convos)} conversation(s).",
                {"conversations": convos, "count": len(convos), "default_cid": default_cid, "prefs": prefs},
            )
        if name == "app_load_trajectory":
            return self._call_load_trajectory(args)
        return self._call_watchtower_tool(name, args)

    def handle_message(self, msg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Dispatches a single parsed JSON-RPC 2.0 request or notification."""
        if not isinstance(msg, dict):
            return _jsonrpc_error(None, -32600, "Invalid Request")
        has_id = "id" in msg
        req_id = msg.get("id")
        method = msg.get("method")
        if not isinstance(method, str) or not method:
            return _jsonrpc_error(req_id, -32600, "Invalid Request") if has_id else None
        if method in ("notifications/initialized", "notifications/cancelled") or not has_id:
            return None
        params = msg.get("params")
        if params is None:
            params = {}
        if not isinstance(params, dict):
            return _jsonrpc_error(req_id, -32602, "Invalid params")

        if method == "initialize":
            caps = params.get("capabilities")
            extensions = caps.get("extensions") if isinstance(caps, dict) else None
            if isinstance(extensions, dict) and "io.modelcontextprotocol/ui" in extensions:
                ui_ext = extensions.get("io.modelcontextprotocol/ui")
                self._client_supports_ui = ui_ext is not False and ui_ext is not None
            else:
                self._client_supports_ui = False
            if isinstance(params.get("clientInfo"), dict):
                self._client_info = dict(params["clientInfo"])
            client_proto = params.get("protocolVersion")
            proto = client_proto if isinstance(client_proto, str) and client_proto.strip() else DEFAULT_PROTOCOL_VERSION
            return _jsonrpc_result(req_id, {
                "protocolVersion": proto,
                "capabilities": {"tools": {}, "resources": {}},
                "serverInfo": {"name": "agyis-hud", "version": __version__},
            })
        if method == "ping":
            return _jsonrpc_result(req_id, {})
        try:
            if method == "resources/list":
                return self._handle_resources_list(req_id)
            if method == "resources/read":
                return self._handle_resources_read(req_id, params)
            if method == "tools/list":
                return self._handle_tools_list(req_id)
            if method == "tools/call":
                return _jsonrpc_result(req_id, self._handle_tools_call(params))
        except _FeatureFlagConfigError as exc:
            return _jsonrpc_error(req_id, -32603, f"Feature flag configuration error: {exc}")
        return _jsonrpc_error(req_id, -32601, f"Method not found: {method}")

    def serve(self, stdin: Optional[TextIO] = None, stdout: Optional[TextIO] = None) -> int:
        """Runs the newline-delimited JSON-RPC 2.0 stdio loop until EOF."""
        in_stream = stdin if stdin is not None else sys.stdin
        out_stream = stdout if stdout is not None else sys.stdout
        for raw_line in in_stream:
            line = raw_line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                out_stream.write(json.dumps(_jsonrpc_error(None, -32700, "Parse error")) + "\n")
                out_stream.flush()
                continue
            resp = self.handle_message(msg)
            if resp is not None:
                out_stream.write(json.dumps(resp) + "\n")
                out_stream.flush()
        return 0


def run_mcp_app_server(
    brain_dir: Optional[Path] = None,
    dev_html_path: Optional[Path] = None,
    stdin: Optional[TextIO] = None,
    stdout: Optional[TextIO] = None,
    workspace_root: Optional[Union[str, Path]] = None,
) -> int:
    """Entrypoint for `agyis gui --mcp` stdio MCP App server."""
    server = MCPAppServer(
        brain_dir=brain_dir,
        dev_html_path=dev_html_path,
        workspace_root=workspace_root,
    )
    return server.serve(stdin=stdin, stdout=stdout)

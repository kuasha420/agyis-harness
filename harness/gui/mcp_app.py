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
from harness.fleet.mcp_tools import (
    FLEET_BOARD_DISABLED_MESSAGE,
    FLEET_MCP_TOOL_NAMES,
    build_fleet_tool_definitions,
    dispatch_fleet_tool,
    is_fleet_board_enabled,
)
from harness.gui.mcp_app_fleet import (
    FLEET_CARD_APP_ONLY_TOOLS,
    FLEET_CARD_TOOL_NAMES,
    build_fleet_card_tool_definitions,
    dispatch_fleet_card_tool,
)
from harness.gui.mcp_app_watchtower import build_watchtower_tool_definitions, dispatch_watchtower_tool
from harness.gui.server import _resolve_brain_dir, get_cached_trajectory
from harness.gui.trajectory_catalog import build_hud_runtime_payload
from harness.gui.trajectory_hud import get_recent_conversations
from harness.gui.watchtower_data import (
    load_cockpit_prefs,
    load_mcp_pruning_telemetry,
    load_obligation_coverage,
    load_re_overlay_snapshot,
)
from harness.runtime.feature_flags import is_feature_enabled
from harness.trajectory.quota_pricing import CARBON_SURCHARGE_FLAG, resolve_model_pricing
from harness.utils.stdio import ensure_utf8_stdio, ensure_utf8_stream

HUD_RESOURCE_URI = "ui://agyis/hud.html"
CARD_RESOURCE_URI = "ui://agyis/card.html"
HUD_MIME_TYPE = "text/html;profile=mcp-app"
HUD_FEATURE_FLAG = "interactive_cockpit_mcp"
WATCHTOWER_FEATURE_FLAG = "watchtower_v2"
DEFAULT_PROTOCOL_VERSION = "2025-06-18"
MAX_TOOL_RESULT_BYTES = 950 * 1024  # Strictly under 1 MiB MCP Apps ceiling

_RO_ANNOTATIONS: Dict[str, bool] = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}
_RW_ANNOTATIONS: Dict[str, bool] = {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True}
_OBSERVATORY_TOOLS = frozenset({
    "app_load_re_overlay", "app_load_mcp_telemetry", "app_load_observatory",
    "app_re_overlay_mutate", "app_watchtower_autoheal", "app_regent_control",
    "get_watchtower_state", "run_watchtower_brief",
})
_APP_ONLY_TOOLS = frozenset({
    "app_list_conversations", "app_load_trajectory", "app_load_re_overlay", "app_load_mcp_telemetry",
    "app_load_observatory", "app_save_cockpit_prefs", "app_re_overlay_mutate", "app_watchtower_autoheal",
    "app_regent_control",
    *FLEET_CARD_APP_ONLY_TOOLS,
})
_FILE_ENTRYPOINT_TOOLS = frozenset({"view_re_artifact"})
_HUD_TOOL_NAMES = frozenset({
    "open_trajectory_hud", "show_mcp_savings_card", "show_obligation_card",
    "get_watchtower_state", "run_watchtower_brief", *FLEET_CARD_TOOL_NAMES,
    *_FILE_ENTRYPOINT_TOOLS, *_APP_ONLY_TOOLS,
})
_VALID_TABS = frozenset({"trajectory", "re", "mcp", "fleet", "fleet_cloud", "obligations", "policy"})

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
    """Returns canonical 16-tool Regent Cockpit catalog (Dossier §1.3E + Live Fleet Card)."""
    app_meta = {"ui": {"visibility": ["app"]}}
    card_meta = {"ui": {"resourceUri": CARD_RESOURCE_URI}}
    vis_both = {"ui": {"visibility": ["model", "app"]}}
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
                "com.google.antigravity/ui": {"entrypoints": [
                    {"type": "aux_pane", "title": "Regent Cockpit", "hideFloatingComposer": True},
                    {"type": "global", "title": "Watchtower"},
                ]},
            },
        ),
        _mk_tool("show_mcp_savings_card", "Render an inline Regent card summarizing MCP output pruning savings.", {"cid": {"type": "string"}}, card_meta),
        _mk_tool("show_obligation_card", "Render an inline Regent card summarizing REA 6.9.0 obligation ledger coverage.", {"workspace": {"type": "string"}}, card_meta),
        _mk_tool(
            "view_re_artifact",
            "Open a .rekb or .ghidramap reverse-engineering artifact in the Regent Cockpit viewer.",
            {
                "path": {"type": "string"},
                "uri": {"type": "string"},
                "file": {
                    "type": "object",
                    "description": "Antigravity file entrypoint descriptor ({name, resourceUri}).",
                    "properties": {
                        "name": {"type": "string"},
                        "resourceUri": {"type": "string"},
                    },
                    "additionalProperties": True,
                },
            },
            {
                "ui": {"resourceUri": HUD_RESOURCE_URI},
                "com.google.antigravity/ui": {"entrypoints": [{"type": "file", "title": "Regent RE Map", "extensions": [".rekb", ".ghidramap"]}]},
            },
        ),
        _mk_tool("app_list_conversations", "List recent conversations for the Agyis Regent Cockpit.", {"limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 50}}, app_meta),
        _mk_tool(
            "app_load_trajectory",
            "Load paginated trajectory steps and telemetry for a conversation.",
            {
                "cid": {"type": "string"}, "parent_id": {"type": "string"},
                "step_offset": {"type": "integer", "minimum": 0, "default": 0},
                "step_limit": {"type": "integer", "minimum": 1, "maximum": 500, "default": 200},
                "order": {"type": "string", "enum": ["asc", "desc"], "default": "asc"},
                "checkpoint_index": {"type": "integer", "minimum": 0},
                "latest_checkpoint_only": {"type": "boolean", "default": False},
            },
            app_meta, required=["cid"],
        ),
        _mk_tool(
            "app_save_cockpit_prefs",
            "Persist Regent Cockpit UI preferences eagerly across reloads.",
            {"active_tab": {"type": "string"}, "filter_mode": {"type": "string"}, "selected_cid": {"type": "string"}, "compact_cards": {"type": "boolean"}},
            app_meta, read_only=False,
        ),
        *build_fleet_card_tool_definitions(card_meta, app_meta, _mk_tool),
    ]
    if watchtower_enabled:
        tools.extend(build_watchtower_tool_definitions(app_meta, vis_both, _mk_tool))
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
        fleet_context: Any = None,
        fleet_auto_launch: bool = True,
    ) -> None:
        self.brain_dir = Path(brain_dir) if brain_dir is not None else None
        self.dev_html_path = Path(dev_html_path) if dev_html_path is not None else None
        self.workspace_root = _normalize_optional_path(workspace_root)
        self.state_dir = _normalize_optional_path(state_dir)
        self._watchtower_engine = watchtower_engine
        self._fleet_context = fleet_context
        self._fleet_auto_launch = bool(fleet_auto_launch)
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

    def _is_fleet_board_enabled(self) -> bool:
        try:
            return is_fleet_board_enabled(workspace_root=self.workspace_root)
        except ValueError as exc:
            raise _FeatureFlagConfigError(str(exc)) from exc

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
            raw = override.read_text(encoding="utf-8")
        else:
            raw = importlib.resources.files("harness.gui.assets").joinpath(filename).read_text(encoding="utf-8")
        return raw.replace("__AGYIS_VERSION__", __version__) if "__AGYIS_VERSION__" in raw else raw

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
            "version": __version__,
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
            "conversation_id": traj.get("conversation_id", raw_cid), "transcript_path": traj.get("transcript_path", ""),
            "summary": traj.get("summary", ""), "model": traj.get("model", ""), "parent_id": traj.get("parent_id"),
            "steps": sliced_steps, "step_offset": offset, "step_limit": limit, "total_steps": total_steps, "order": order,
            "window_start_index": win_start, "window_end_index": win_end, "window_total_steps": window_total_steps,
            "loaded_checkpoint_index": loaded_cp_idx, "has_earlier_checkpoint": has_earlier, "prev_checkpoint_index": prev_cp_idx,
            "has_more": has_more, "next_offset": next_offset,
            "total_tokens": traj.get("total_tokens", 0), "max_context_tokens": traj.get("max_context_tokens", 0),
            "utilization_pct": traj.get("utilization_pct", 0.0), "cache_tokens": traj.get("cache_tokens", 0),
            "is_provisional": traj.get("is_provisional", False), "burn_rate_tokens_per_min": traj.get("burn_rate_tokens_per_min", 0.0),
            "velocity_tier": traj.get("velocity_tier", "SAFE"), "token_breakdown": traj.get("token_breakdown", {}),
            "checkpoints": traj.get("checkpoints", []), "checkpoint_index": traj.get("checkpoint_index", 0),
            "checkpoint_steps": traj.get("checkpoint_steps", 0), "checkpoint_count": traj.get("checkpoint_count", 0),
            "subagents": traj.get("subagents", []), "subagent_infos": traj.get("subagent_infos", {}),
            "system_prompt_slices": traj.get("system_prompt_slices", []), "tool_def_slices": traj.get("tool_def_slices", []),
            "idle_ttl_misses": idle_misses, "quota_estimate": quota_est, "runtime": build_hud_runtime_payload(),
        }
        text = f"Loaded {len(sliced_steps)}/{total_steps} steps for {structured['conversation_id']} (offset={offset}, has_more={has_more})."
        return self._build_result(text, structured)

    def _call_watchtower_tool(self, name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        return dispatch_watchtower_tool(
            self,
            name,
            args,
            max_tool_result_bytes=MAX_TOOL_RESULT_BYTES,
            tool_error=_tool_error,
        )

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
        ui_client = self._ui_enabled_for_client()
        tools: List[Dict[str, Any]] = []
        if self._is_hud_enabled():
            hud_tools = _tool_definitions(watchtower_enabled=self._is_watchtower_enabled())
            if ui_client:
                tools.extend(hud_tools)
            else:
                for tool in hud_tools:
                    tname = tool["name"]
                    if tname in _APP_ONLY_TOOLS or tname in _FILE_ENTRYPOINT_TOOLS:
                        continue
                    tools.append({k: v for k, v in tool.items() if k != "_meta"})
        if self._is_fleet_board_enabled():
            fleet_tools = build_fleet_tool_definitions(_mk_tool)
            if ui_client:
                tools.extend(fleet_tools)
            else:
                tools.extend({k: v for k, v in tool.items() if k != "_meta"} for tool in fleet_tools)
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
        if name in FLEET_MCP_TOOL_NAMES:
            if not self._is_fleet_board_enabled():
                return _tool_error(FLEET_BOARD_DISABLED_MESSAGE)
            return dispatch_fleet_tool(self, name, args, tool_error=_tool_error)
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
        if name in FLEET_CARD_TOOL_NAMES:
            return dispatch_fleet_card_tool(self, name, args, tool_error=_tool_error)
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
        except Exception as exc:  # noqa: BLE001 — keep stdio MCP server alive on unexpected tool/runtime errors
            tool_name = params.get("name") if method == "tools/call" else method
            sys.stderr.write(f"[agyis-mcp] Unhandled error in {tool_name}: {type(exc).__name__}: {exc}\n")
            sys.stderr.flush()
            if method == "tools/call":
                return _jsonrpc_result(req_id, _tool_error(f"Internal error in {tool_name}: {type(exc).__name__}: {exc}"))
            return _jsonrpc_error(req_id, -32603, f"Internal error: {type(exc).__name__}: {exc}")
        return _jsonrpc_error(req_id, -32601, f"Method not found: {method}")

    def serve(self, stdin: Optional[TextIO] = None, stdout: Optional[TextIO] = None) -> int:
        """Runs the newline-delimited JSON-RPC 2.0 stdio loop until EOF."""
        if stdin is None:
            ensure_utf8_stream(sys.stdin)
        if stdout is None:
            ensure_utf8_stdio()
        in_stream = stdin if stdin is not None else sys.stdin
        out_stream = stdout if stdout is not None else sys.stdout
        try:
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
        finally:
            fleet_ctx = self._fleet_context
            driver = getattr(fleet_ctx, "driver", None) if fleet_ctx is not None else None
            if driver is not None and hasattr(driver, "close"):
                driver.close()


def run_mcp_app_server(
    brain_dir: Optional[Path] = None,
    dev_html_path: Optional[Path] = None,
    stdin: Optional[TextIO] = None,
    stdout: Optional[TextIO] = None,
    workspace_root: Optional[Union[str, Path]] = None,
    fleet_auto_launch: bool = True,
) -> int:
    """Entrypoint for `agyis gui --mcp` stdio MCP App server."""
    if stdin is None:
        ensure_utf8_stream(sys.stdin)
    if stdout is None:
        ensure_utf8_stdio()
    server = MCPAppServer(
        brain_dir=brain_dir,
        dev_html_path=dev_html_path,
        workspace_root=workspace_root,
        fleet_auto_launch=fleet_auto_launch,
    )
    return server.serve(stdin=stdin, stdout=stdout)

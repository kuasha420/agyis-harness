# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Zero-Dependency Stdlib MCP App Server for Agyis Trajectory HUD (Phase 2).

Implements newline-delimited JSON-RPC 2.0 over stdin/stdout with MCP App
UI resource hosting (`ui://agyis/hud.html`) and paginated trajectory tools.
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
from harness.runtime.feature_flags import is_feature_enabled

HUD_RESOURCE_URI = "ui://agyis/hud.html"
HUD_MIME_TYPE = "text/html;profile=mcp-app"
HUD_FEATURE_FLAG = "interactive_cockpit_mcp"
DEFAULT_PROTOCOL_VERSION = "2025-06-18"
MAX_TOOL_RESULT_BYTES = 950 * 1024  # Strictly under 1 MiB MCP Apps ceiling

_HUD_TOOL_NAMES = frozenset({
    "open_trajectory_hud",
    "app_list_conversations",
    "app_load_trajectory",
})

_HUD_DISABLED_MESSAGE = (
    "MCP Agyis HUD sidebar is gated behind feature flag 'interactive_cockpit_mcp' "
    "(disabled by default on the stable release channel). "
    "Enable it with `agyis flags enable interactive_cockpit_mcp`, "
    "or run `agyis gui` for the full localhost Trajectory Debug View."
)

_SUMMARY_KEYS = (
    "conversation_id",
    "transcript_path",
    "summary",
    "model",
    "step_count",
    "checkpoints",
    "checkpoint_index",
    "checkpoint_steps",
    "checkpoint_count",
    "parent_id",
    "subagents",
    "subagent_infos",
    "total_tokens",
    "max_context_tokens",
    "utilization_pct",
    "cache_tokens",
    "is_provisional",
    "burn_rate_tokens_per_min",
    "velocity_tier",
    "token_breakdown",
    "system_prompt_slices",
    "tool_def_slices",
)


class _FeatureFlagConfigError(Exception):
    """Raised when runtime feature-flag evaluation fails due to invalid config or env."""


def _normalize_optional_workspace_root(
    workspace_root: Optional[Union[str, Path]],
) -> Optional[Path]:
    """Normalize optional workspace_root, treating blank/whitespace strings as None."""
    if workspace_root is None:
        return None
    if isinstance(workspace_root, str):
        cleaned = workspace_root.strip()
        return Path(cleaned) if cleaned else None
    return Path(workspace_root)


def _jsonrpc_result(req_id: Any, result: Dict[str, Any]) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _jsonrpc_error(req_id: Any, code: int, message: str) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def _tool_error(message: str) -> Dict[str, Any]:
    return {"content": [{"type": "text", "text": message}], "isError": True}


def _bounded_summary(traj: Dict[str, Any]) -> Dict[str, Any]:
    """Extracts summary metadata without full steps/subagent_trajectories to stay < 1 MiB."""
    summary = {k: traj.get(k) for k in _SUMMARY_KEYS if k in traj}
    encoded = json.dumps(summary, default=str).encode("utf-8")
    if len(encoded) > MAX_TOOL_RESULT_BYTES:
        summary["system_prompt_slices"] = []
        summary["tool_def_slices"] = []
        summary["checkpoints"] = (summary.get("checkpoints") or [])[-10:]
    return summary


def _tool_definitions() -> List[Dict[str, Any]]:
    return [
        {
            "name": "open_trajectory_hud",
            "description": "Open the Agyis Trajectory HUD for a conversation or recent sessions.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "cid": {
                        "type": "string",
                        "description": "Optional conversation ID to inspect (defaults to most recent).",
                    },
                },
                "additionalProperties": False,
            },
            "_meta": {
                "ui": {"resourceUri": HUD_RESOURCE_URI},
                "com.google.antigravity/ui": {
                    "entrypoints": [
                        {"type": "aux_pane", "title": "Agyis HUD", "hideFloatingComposer": True},
                        {"type": "global", "title": "Agyis HUD"},
                    ]
                },
            },
        },
        {
            "name": "app_list_conversations",
            "description": "List recent conversations for the Agyis Trajectory HUD.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 200,
                        "default": 50,
                    },
                },
                "additionalProperties": False,
            },
            "_meta": {"ui": {"visibility": ["app"]}},
        },
        {
            "name": "app_load_trajectory",
            "description": "Load paginated trajectory steps and telemetry for a conversation.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "cid": {"type": "string"},
                    "parent_id": {"type": "string"},
                    "step_offset": {"type": "integer", "minimum": 0, "default": 0},
                    "step_limit": {"type": "integer", "minimum": 1, "maximum": 500, "default": 200},
                },
                "required": ["cid"],
                "additionalProperties": False,
            },
            "_meta": {"ui": {"visibility": ["app"]}},
        },
    ]


class MCPAppServer:
    """Pure-stdlib JSON-RPC 2.0 MCP App Server for Agyis Trajectory HUD."""

    def __init__(
        self,
        brain_dir: Optional[Path] = None,
        dev_html_path: Optional[Path] = None,
        workspace_root: Optional[Union[str, Path]] = None,
    ) -> None:
        self.brain_dir = Path(brain_dir) if brain_dir is not None else None
        self.dev_html_path = Path(dev_html_path) if dev_html_path is not None else None
        self.workspace_root = _normalize_optional_workspace_root(workspace_root)

    def _is_hud_enabled(self) -> bool:
        """Return True when the `interactive_cockpit_mcp` feature flag is enabled."""
        try:
            return is_feature_enabled(HUD_FEATURE_FLAG, workspace_root=self.workspace_root)
        except ValueError as exc:
            raise _FeatureFlagConfigError(str(exc)) from exc

    def _effective_brain_dir(self) -> Path:
        return _resolve_brain_dir(self.brain_dir)

    def _load_hud_html(self) -> str:
        override = self.dev_html_path
        if override is None:
            env_html = (os.environ.get("AGYIS_MCP_HUD_HTML") or "").strip()
            if env_html:
                override = Path(env_html)
        if override is not None:
            return override.read_text(encoding="utf-8")
        return (
            importlib.resources.files("harness.gui.assets")
            .joinpath("mcp_app_hud.html")
            .read_text(encoding="utf-8")
        )

    def _call_open_trajectory_hud(self, args: Dict[str, Any]) -> Dict[str, Any]:
        base_brain = self._effective_brain_dir()
        conversations = get_recent_conversations(brain_dir=base_brain, limit=50)
        raw_cid = args.get("cid")
        target_cid: Optional[str] = None
        if raw_cid is not None:
            if not isinstance(raw_cid, str):
                return _tool_error(f"Invalid conversation id: {raw_cid!r}")
            target_cid = raw_cid.strip() or None
        if target_cid is None and conversations:
            target_cid = str(conversations[0].get("id") or "").strip() or None

        summary_data: Optional[Dict[str, Any]] = None
        if target_cid is not None:
            try:
                traj = get_cached_trajectory(target_cid, brain_dir=base_brain)
                summary_data = _bounded_summary(traj)
            except ValueError as exc:
                return _tool_error(str(exc))

        runtime = build_hud_runtime_payload()
        structured: Dict[str, Any] = {
            "active_cid": target_cid,
            "conversations": conversations,
            "trajectory": summary_data,
            "runtime": runtime,
        }
        if len(json.dumps(structured, default=str).encode("utf-8")) > MAX_TOOL_RESULT_BYTES:
            structured["conversations"] = conversations[:20]

        if summary_data:
            text = (
                f"Agyis HUD ready for {target_cid} "
                f"({summary_data.get('step_count', 0)} steps, "
                f"{summary_data.get('utilization_pct', 0.0)}% context)."
            )
        else:
            text = f"Agyis HUD ready ({len(conversations)} recent conversations)."
        return {"content": [{"type": "text", "text": text}], "structuredContent": structured}

    def _call_list_conversations(self, args: Dict[str, Any]) -> Dict[str, Any]:
        raw_limit = args.get("limit", 50)
        if isinstance(raw_limit, bool) or not isinstance(raw_limit, int):
            try:
                raw_limit = int(raw_limit)
            except (TypeError, ValueError):
                return _tool_error(f"Invalid limit: {raw_limit!r}")
        limit_val = max(1, min(200, raw_limit))
        base_brain = self._effective_brain_dir()
        conversations = get_recent_conversations(brain_dir=base_brain, limit=limit_val)
        return {
            "content": [{"type": "text", "text": f"Found {len(conversations)} conversation(s)."}],
            "structuredContent": {"conversations": conversations, "count": len(conversations)},
        }

    def _call_load_trajectory(self, args: Dict[str, Any]) -> Dict[str, Any]:
        raw_cid = args.get("cid")
        if not isinstance(raw_cid, str) or not raw_cid.strip():
            return _tool_error("Missing or invalid required parameter: cid")
        raw_parent = args.get("parent_id")
        parent_id = raw_parent.strip() if isinstance(raw_parent, str) and raw_parent.strip() else None

        try:
            offset = int(args.get("step_offset", 0))
            limit = int(args.get("step_limit", 200))
        except (TypeError, ValueError):
            return _tool_error("Invalid step_offset or step_limit")
        offset = max(0, offset)
        limit = max(1, min(500, limit))

        base_brain = self._effective_brain_dir()
        try:
            traj = get_cached_trajectory(raw_cid, brain_dir=base_brain, parent_id=parent_id)
        except ValueError as exc:
            return _tool_error(str(exc))

        all_steps = traj.get("steps") or []
        total_steps = len(all_steps)
        sliced_steps = all_steps[offset : offset + limit]
        next_offset = offset + len(sliced_steps)
        has_more = next_offset < total_steps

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
            "runtime": build_hud_runtime_payload(),
        }
        text = (
            f"Loaded {len(sliced_steps)}/{total_steps} steps for {structured['conversation_id']} "
            f"(offset={offset}, has_more={has_more})."
        )
        return {"content": [{"type": "text", "text": text}], "structuredContent": structured}

    def _handle_resources_list(self, req_id: Any) -> Dict[str, Any]:
        if not self._is_hud_enabled():
            return _jsonrpc_result(req_id, {"resources": []})
        return _jsonrpc_result(req_id, {
            "resources": [{
                "uri": HUD_RESOURCE_URI,
                "name": "Agyis Trajectory HUD",
                "description": "Dual-Mode Trajectory & Context HUD for Google Antigravity",
                "mimeType": HUD_MIME_TYPE,
                "_meta": {"ui": {"prefersBorder": False}},
            }]
        })

    def _handle_resources_read(self, req_id: Any, params: Dict[str, Any]) -> Dict[str, Any]:
        uri = params.get("uri")
        if uri != HUD_RESOURCE_URI:
            return _jsonrpc_error(req_id, -32602, f"Unknown resource URI: {uri!r}")
        if not self._is_hud_enabled():
            return _jsonrpc_error(req_id, -32002, _HUD_DISABLED_MESSAGE)
        try:
            html_text = self._load_hud_html()
        except (FileNotFoundError, OSError, UnicodeDecodeError) as exc:
            return _jsonrpc_error(req_id, -32603, f"Failed to load HUD asset: {exc}")
        return _jsonrpc_result(req_id, {
            "contents": [{
                "uri": HUD_RESOURCE_URI,
                "mimeType": HUD_MIME_TYPE,
                "text": html_text,
                "_meta": {"ui": {"prefersBorder": False}},
            }]
        })

    def _handle_tools_list(self, req_id: Any) -> Dict[str, Any]:
        if not self._is_hud_enabled():
            return _jsonrpc_result(req_id, {"tools": []})
        return _jsonrpc_result(req_id, {"tools": _tool_definitions()})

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
        if name == "open_trajectory_hud":
            return self._call_open_trajectory_hud(args)
        if name == "app_list_conversations":
            return self._call_list_conversations(args)
        if name == "app_load_trajectory":
            return self._call_load_trajectory(args)
        return _tool_error(f"Unknown tool: {name!r}")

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

    def serve(
        self,
        stdin: Optional[TextIO] = None,
        stdout: Optional[TextIO] = None,
    ) -> int:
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

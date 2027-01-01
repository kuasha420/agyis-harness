# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
9 Concise Schema-Validated `fleet_*` MCP Tools for Agyis MCP Server (v2.2 F6).

Gated by default-ON `fleet_board_v1` feature flag (`AGYIS_FLEET_BOARD_V1=0` or
`agyis flags disable fleet_board_v1` disables cleanly). Mirrors `agyis fleet`
CLI 1:1 with mobile/CLI plain-text Markdown content and structured results.
"""

from __future__ import annotations

from dataclasses import dataclass
import json, os, re
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from harness.fleet.board_client import (
    discover_active_broker, notify_broker_wake, remote_board_post, remote_board_read,
    resolve_nodes_snapshot_path, resolve_remote_board_env,
)
from harness.fleet.board_db import FleetBoardDB, MAX_LIMIT
from harness.fleet.board_driver import FleetBoardDriver, _REAL_POPEN, dispatch_visible_worker
from harness.fleet.capabilities import check_mcp_add_preflight
from harness.fleet.board_server import _touch_board_wake_sentinel
from harness.fleet.board_wakeups import has_desktop_ls_env, should_wake_coordinator
from harness.fleet.cloud import CliRunner, check_cloud_cleanroom, dispatch_cloud_4b
from harness.fleet.dispatch import LocalExecRunner
from harness.fleet.harvest import GateRunner, land_fleet_worker
from harness.fleet.jobs_db import FleetJobsDB
from harness.fleet.manifest import LOCAL_NODE_ALIASES, FleetManifest
from harness.fleet.mcp_tools_lifecycle import build_fleet_model_tool_definition, handle_fleet_model_tool, has_unlanded_work
from harness.fleet.model_aliases import canonicalize_model_id
from harness.fleet.monitor_watchdog import advance_read_cursor_from_messages
from harness.fleet.quota import UsageRunner, evaluate_quota_gate
from harness.fleet.status import collect_fleet_status
from harness.fleet.sync_git import LocalShellRunner, cleanup_remote_worktree, provision_remote_worktree
from harness.fleet.workflow_router import resolve_mcp_add_target
from harness.policy.loader import load_policy_safe
from harness.policy.models import AgyisPolicy
from harness.remote.runner import RemoteRunner
from harness.runtime.feature_flags import is_feature_enabled
from harness.utils.git import find_git_root
from harness.utils.paths import safe_cwd

FLEET_BOARD_FEATURE_FLAG = "fleet_board_v1"
FLEET_BOARD_KILL_SWITCH_ENV = "AGYIS_FLEET_BOARD_V1"
OPEN_BOARD_PILL = "[Open the Fleet UI](sidecar://agyis-harness/fleet_board/)"
FLEET_BOARD_DISABLED_MESSAGE = (
    "Fleet Board MCP tools are gated behind feature flag 'fleet_board_v1'. "
    "Re-enable with `agyis flags enable fleet_board_v1` or unset AGYIS_FLEET_BOARD_V1."
)
FLEET_MCP_TOOL_NAMES = frozenset({
    "fleet_init_session", "fleet_add", "fleet_post", "fleet_read",
    "fleet_status", "fleet_plan", "fleet_land", "fleet_kill", "fleet_model",
})

_TRUE_TOKENS = frozenset({"1", "true", "yes", "on"})
_FALSE_TOKENS = frozenset({"0", "false", "no", "off"})
_WORKER_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,23}$")
_RESERVED_WORKER_NAMES = frozenset({"all", "coordinator"})
_MAX_SHARDS = 16

MkToolFn = Callable[..., Dict[str, Any]]
ToolErrorFn = Callable[[str], Dict[str, Any]]
UnlandedCheckFn = Callable[[str, Dict[str, Any]], int]


def _parse_bool_env(raw: str, name: str) -> bool:
    low = str(raw).strip().lower()
    if low in _TRUE_TOKENS:
        return True
    if low in _FALSE_TOKENS:
        return False
    raise ValueError(f"Invalid boolean value {raw!r} for {name}; expected 1/true/yes/on or 0/false/no/off.")


def is_fleet_board_enabled(
    *, workspace_root: Optional[Union[str, Path]] = None, env: Optional[Mapping[str, str]] = None
) -> bool:
    """Return True if `fleet_board_v1` is enabled (honoring AGYIS_FLEET_BOARD_V1 kill-switch alias)."""
    env_map = os.environ if env is None else env
    raw_alias = (env_map.get(FLEET_BOARD_KILL_SWITCH_ENV) or "").strip()
    raw_canon = (env_map.get("AGYIS_FEATURE_FLEET_BOARD_V1") or "").strip()
    if raw_alias and not raw_canon:
        return _parse_bool_env(raw_alias, FLEET_BOARD_KILL_SWITCH_ENV)
    return is_feature_enabled(FLEET_BOARD_FEATURE_FLAG, workspace_root=workspace_root, env=env_map)


@dataclass
class FleetToolsContext:
    """Pluggable dependency container for hermetic testing and server runtime injection."""

    board_db: Optional[FleetBoardDB] = None
    jobs_db: Optional[FleetJobsDB] = None
    driver: Optional[FleetBoardDriver] = None
    manifest: Optional[FleetManifest] = None
    manifest_path: Optional[Union[str, Path]] = None
    policy: Optional[AgyisPolicy] = None
    state_dir: Optional[Path] = None
    usage_runner: Optional[UsageRunner] = None
    ssh_runner: Optional[RemoteRunner] = None
    local_runner: Optional[LocalExecRunner] = None
    shell_runner: Optional[LocalShellRunner] = None
    cloud_runner: Optional[CliRunner] = None
    git_runner: Optional[CliRunner] = None
    gate_runner: Optional[GateRunner] = None
    unlanded_checker: Optional[UnlandedCheckFn] = None
    auto_launch: bool = False
    allow_remote_http: bool = True


def build_fleet_tool_definitions(mk_tool: MkToolFn) -> List[Dict[str, Any]]:
    """Return the exact 9 schema-validated `fleet_*` MCP tool definitions."""
    model_meta: Dict[str, Any] = {"ui": {"visibility": ["model", "app"]}}
    kill_tool = mk_tool(
        "fleet_kill",
        "Stop a fleet worker, guard unlanded commits (unless force=true), clean remote share worktree, and mark KILLED.",
        {
            "fleet_id": {"type": "string"}, "name": {"type": "string"},
            "force": {"type": "boolean", "default": False}, "reason": {"type": "string"},
            "cleanup_worktree": {"type": "boolean", "default": True},
        },
        model_meta, required=["name"], read_only=False,
    )
    kill_tool["annotations"] = {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": False}
    return [
        mk_tool(
            "fleet_init_session",
            "Create or resume a multi-device Fleet Board session bound to coordinator_cid and return the Fleet UI pill.",
            {
                "title": {"type": "string"}, "fleet_id": {"type": "string"},
                "coordinator_cid": {"type": "string"}, "workspace_root": {"type": "string"},
                "resume": {"type": "boolean", "default": True},
            },
            model_meta, read_only=False,
        ),
        mk_tool(
            "fleet_add",
            "Add Ring 3 (headless_stream/visible), Ring 4B (cloud), or local worker(s) with quota/cleanroom gates and auto-posted brief. headless_stream syncs bidirectionally; remote visible reports via Desktop/Mobile UI unless a scoped 0600 board descriptor/tunnel is configured.",
            {
                "fleet_id": {"type": "string"}, "name": {"type": "string"}, "brief": {"type": "string"},
                "node": {"type": "string", "default": "local"},
                "task_type": {"type": "string"}, "exclude_nodes": {"type": "array", "items": {"type": "string"}},
                "role": {"type": "string", "default": "worker", "enum": ["worker", "verifier", "monitor", "lead", "coordinator"]},
                "nested_swarm": {"type": "boolean", "default": False},
                "transport": {"type": "string", "default": "headless_stream", "enum": ["headless_stream", "visible", "cloud", "cloud_4b", "local"]},
                "workspace": {"type": "string", "default": "inherit", "enum": ["inherit", "share"]},
                "from_origin": {"type": "boolean", "default": False},
                "n": {"type": "integer", "minimum": 1, "maximum": _MAX_SHARDS},
                "tasks": {"type": "array", "items": {"type": "string"}},
                "channels": {"type": "array", "items": {"type": "string"}},
                "model": {"type": "string"}, "effort": {"type": "string", "enum": ["xhigh", "high", "medium", "low"]},
                "cloud": {"type": "boolean", "default": False}, "max_tokens": {"type": "integer", "minimum": 1000},
                "force": {"type": "boolean", "default": False},
                "provision": {
                    "type": "boolean",
                    "description": "Provision remote git worktree (defaults to true when workspace='share', false otherwise)",
                },
            },
            model_meta, required=["name", "brief"], read_only=False,
        ),
        mk_tool(
            "fleet_post",
            "Append a post to the Fleet Board, resolve @name/@prefix/@#channel/@all mentions, and wake targeted workers or coordinator.",
            {
                "fleet_id": {"type": "string"}, "text": {"type": "string"},
                "agent": {"type": "string", "default": "coordinator"}, "channel": {"type": "string", "default": "main"},
                "kind": {"type": "string", "enum": ["brief", "post", "done", "stall", "control", "screenshot", "error", "system"]},
            },
            model_meta, required=["text"], read_only=False,
        ),
        mk_tool(
            "fleet_read",
            "Read paginated Fleet Board messages (since/seqs/channel) or compact status table (status=true for fleet-monitor).",
            {
                "fleet_id": {"type": "string"}, "agent": {"type": "string"}, "since": {"type": "integer", "minimum": 0}, "seqs": {"type": "array", "items": {"type": "integer", "minimum": 1}}, "channel": {"type": "string"}, "limit": {"type": "integer", "minimum": 1, "maximum": MAX_LIMIT, "default": 50}, "status": {"type": "boolean", "default": False},
            },
            model_meta, read_only=True,
        ),
        mk_tool(
            "fleet_status",
            "Show unified Fleet roster, cached hardware/GPU telemetry, shared quota headroom, and Fleet UI pill.",
            {"fleet_id": {"type": "string"}, "refresh_nodes": {"type": "boolean", "default": False}, "include_cloud": {"type": "boolean", "default": False}},
            model_meta, read_only=True,
        ),
        mk_tool(
            "fleet_plan",
            "Atomically update plan.json (goal, tasks, threads) on the Fleet Board and regenerate FLEET_LEDGER.md.",
            {
                "fleet_id": {"type": "string"}, "plan": {"type": "object"}, "goal": {"type": "object"},
                "tasks": {"type": "object"}, "threads": {"type": "array", "items": {"type": "object"}},
            },
            model_meta, read_only=False,
        ),
        mk_tool(
            "fleet_land",
            "Fetch a worker's LAN share branch (or Ring 4 artifact), run local Gate 2 verification, and emit GPG merge instructions.",
            {
                "fleet_id": {"type": "string"}, "worker": {"type": "string"},
                "run_certify": {"type": "boolean", "default": False}, "repo_root": {"type": "string"},
                "tarball": {"type": "string"}, "pr_or_artifact": {"type": "string"},
                "remote": {"type": "string", "default": "origin"}, "base_branch": {"type": "string"},
                "keep_worktree": {"type": "boolean", "default": False}, "skip_fetch": {"type": "boolean", "default": False},
            },
            model_meta, required=["worker"], read_only=False,
        ),
        kill_tool,
        build_fleet_model_tool_definition(mk_tool, model_meta),
    ]


def _resolve_context(server: Any) -> Tuple[FleetToolsContext, FleetBoardDB, FleetBoardDriver, Path]:
    ctx = getattr(server, "_fleet_context", None)
    if not isinstance(ctx, FleetToolsContext):
        ctx = FleetToolsContext(
            state_dir=getattr(server, "state_dir", None),
            auto_launch=bool(getattr(server, "_fleet_auto_launch", True)),
        )
        setattr(server, "_fleet_context", ctx)
    if ctx.board_db is None:
        ctx.board_db = FleetBoardDB()
    if ctx.driver is None:
        ctx.driver = FleetBoardDriver(
            ctx.board_db, anchor_port=None, auto_start_broker=ctx.auto_launch, ssh_runner=ctx.ssh_runner
        )
    ws = getattr(server, "workspace_root", None)
    if ws is not None:
        eff_ws = Path(ws).resolve()
    else:
        cwd = safe_cwd()
        eff_ws = find_git_root(cwd) or cwd
    return ctx, ctx.board_db, ctx.driver, eff_ws


def _resolve_fleet_or_error(
    board_db: FleetBoardDB, fleet_id: Optional[str], tool_error: ToolErrorFn
) -> Tuple[Optional[str], Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    fid = board_db.resolve_active_fleet_id(fleet_id)
    if not fid:
        return None, None, tool_error("No active fleet session found. Call `fleet_init_session` first.")
    fleet = board_db.get_fleet(fid)
    if fleet is None:
        return None, None, tool_error(f"Unknown fleet_id: {fid!r}")
    return fid, fleet, None


def _refresh_ledger_safe(board_db: FleetBoardDB, fleet_id: str, fleet: Mapping[str, Any], fallback_ws: Path) -> str:
    root_raw = str(fleet.get("repo_root") or "").strip()
    root_path = Path(root_raw) if root_raw else fallback_ws
    if not root_path.is_dir():
        return ""
    try:
        return str(board_db.write_fleet_ledger(fleet_id, root_path))
    except (OSError, ValueError):
        return ""


def _read_cached_fleet_nodes(state_dir: Optional[Path]) -> Optional[Dict[str, Any]]:
    snap_path = resolve_nodes_snapshot_path(fallback_state_dir=state_dir, for_write=False)
    if not snap_path.is_file():
        return None
    try:
        parsed = json.loads(snap_path.read_text(encoding="utf-8"))
        return parsed if isinstance(parsed, dict) else None
    except (OSError, json.JSONDecodeError, ValueError):
        return None


def _handle_init_session(server: Any, args: Dict[str, Any], _tool_error: ToolErrorFn) -> Dict[str, Any]:
    _ctx, board_db, driver, default_ws = _resolve_context(server)
    title = str(args.get("title") or "").strip()
    explicit_fid = str(args.get("fleet_id") or "").strip() or None
    coord_cid = (str(args.get("coordinator_cid") or "") or os.environ.get("AGYIS_CONVERSATION_ID") or os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()
    ws_raw = str(args.get("workspace_root") or args.get("repo_root") or "").strip()
    resume = bool(args.get("resume", True))
    repo_root = Path(ws_raw).expanduser().resolve() if ws_raw else default_ws

    resumed, fleet = False, None
    if explicit_fid and resume:
        fleet = board_db.get_fleet(explicit_fid)
        resumed = fleet is not None
    elif resume and coord_cid:
        fleet = next((c for c in board_db.list_fleets(status="active", limit=25) if str(c.get("coordinator_cid") or "").strip() == coord_cid), None)
        resumed = fleet is not None
    if fleet is None:
        fleet = board_db.create_fleet(title=title or f"Fleet ({repo_root.name})", fleet_id=explicit_fid, coordinator_cid=coord_cid, repo_root=str(repo_root))

    fid = str(fleet["fleet_id"])
    board_db.upsert_member(
        fid, "coordinator", node_alias="anchor", host_label="anchor", role="coordinator", transport="local",
        workspace_mode="inherit", workspace_path=str(fleet.get("repo_root") or repo_root), state="working",
        local=True, conversation_id=coord_cid or str(fleet.get("coordinator_cid") or ""), channels=["*"],
    )
    driver.get_or_create_token(fid)
    ledger_path = _refresh_ledger_safe(board_db, fid, fleet, repo_root)
    text = f"{'Resumed' if resumed else 'Initialized'} Fleet `{fid}` ({fleet.get('title') or 'untitled'}).\n\n{OPEN_BOARD_PILL}"
    return server._build_result(text, {"ok": True, "fleet_id": fid, "resumed": resumed, "fleet": fleet, "open_board": OPEN_BOARD_PILL, "fleet_ledger_path": ledger_path})


def _expand_worker_shards(
    base_name: str, brief: str, n: Optional[int], tasks: Optional[Sequence[str]]
) -> Tuple[Optional[List[Tuple[str, str]]], Optional[str]]:
    clean_base = base_name.strip().lower()
    if not clean_base or clean_base in _RESERVED_WORKER_NAMES or not _WORKER_NAME_RE.match(clean_base):
        return None, f"Invalid worker name {base_name!r}; use lowercase a-z0-9_- (<=24 chars, not 'all'/'coordinator')."
    if tasks is not None:
        if not isinstance(tasks, list) or not tasks or len(tasks) > _MAX_SHARDS:
            return None, f"tasks must be a non-empty list of 1..{_MAX_SHARDS} strings."
        out: List[Tuple[str, str]] = []
        for idx, task_item in enumerate(tasks, start=1):
            shard = f"{clean_base}-{idx}"
            if not _WORKER_NAME_RE.match(shard):
                return None, f"Sharded worker name exceeds 24 chars: {shard!r}"
            out.append((shard, f"{brief.strip()}\n\nShard target: {str(task_item).strip()}"))
        return out, None
    if n is not None:
        if isinstance(n, bool) or not isinstance(n, int) or n < 1 or n > _MAX_SHARDS:
            return None, f"n must be an integer between 1 and {_MAX_SHARDS}, got {n!r}"
        if n > 1:
            shards = [(f"{clean_base}-{idx}", brief.strip()) for idx in range(1, n + 1)]
            bad = next((s for s, _ in shards if not _WORKER_NAME_RE.match(s)), None)
            return (None, f"Sharded worker name exceeds 24 chars: {bad!r}") if bad else (shards, None)
    return [(clean_base, brief.strip())], None


def _launch_worker_transport(
    ctx: FleetToolsContext, board_db: FleetBoardDB, driver: FleetBoardDriver, fid: str, w_name: str,
    node_alias: str, transport: str, post_body: str, *, repo_root: Path, wt_path: str, branch_name: str,
    model: str, eff_effort: str, eff_policy: AgyisPolicy, max_tokens: Optional[int],
    nested_swarm: bool = False, role: str = "worker",
) -> Optional[str]:
    """Launch worker transport when ctx.auto_launch=True; returns error string on failure or None."""
    try:
        if transport == "visible":
            v_res = dispatch_visible_worker(
                board_db, fid, w_name, node_alias, post_body, model=model or None, effort=eff_effort or None,
                workspace_path=wt_path, branch_name=branch_name, force=True, nested_swarm=nested_swarm, role=role,
                manifest=ctx.manifest, manifest_path=ctx.manifest_path, policy=eff_policy, jobs_db=ctx.jobs_db,
                runner=ctx.ssh_runner, local_runner=ctx.local_runner, usage_runner=ctx.usage_runner, registry=driver.registry,
            )
            return None if v_res.get("ok") else str(v_res.get("error") or "Visible dispatch failed")
        if transport == "cloud_4b":
            c_res = dispatch_cloud_4b(
                post_body, repo_root=repo_root, policy=eff_policy, db=ctx.jobs_db, model=model or None,
                max_total_tokens=max_tokens, cli_runner=ctx.cloud_runner, git_runner=ctx.git_runner,
            )
            return None if c_res.get("ok") else str(c_res.get("error") or c_res.get("reason") or "Cloud dispatch failed")
        if transport == "headless_stream":
            driver.spawn_headless_stream_worker(
                fid, w_name, node_alias, brief=post_body, workspace_path=wt_path, branch_name=branch_name,
                model=model, effort=eff_effort, manifest=ctx.manifest, manifest_path=ctx.manifest_path,
                nested_swarm=nested_swarm, role=role, skip_preflight=True,
            )
        return None
    except (OSError, RuntimeError, ValueError) as exc:
        return str(exc)


def _check_add_gates(
    ctx: FleetToolsContext, repo_root: Path, eff_policy: AgyisPolicy, *,
    effort: Optional[str], force: bool, is_cloud: bool, model: Optional[str] = None,
    transport: str = "headless_stream", node_alias: str = "local",
    driver: Any = None, fallback_state_dir: Optional[Path] = None,
) -> Tuple[Any, Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """Enforce D8 quota, D11 cleanroom quarantine, and node transport capability preflight."""
    quota_gate = evaluate_quota_gate(
        policy=eff_policy, workspace_root=repo_root, requested_effort=effort,
        model=model, force=force, runner=ctx.usage_runner,
    )
    if not quota_gate.allowed:
        return quota_gate, None, {
            "content": [{"type": "text", "text": quota_gate.reason}],
            "structuredContent": {"ok": False, "blocked": True, "gate": "quota_d8", "quota": quota_gate.to_dict()},
            "isError": True,
        }
    cleanroom_dict: Optional[Dict[str, Any]] = None
    if is_cloud:
        cleanroom = check_cloud_cleanroom(repo_root, policy=eff_policy, git_runner=ctx.git_runner)
        cleanroom_dict = cleanroom.to_dict()
        if not cleanroom.allowed:
            return quota_gate, cleanroom_dict, {
                "content": [{"type": "text", "text": "Hard Cloud Cleanroom Quarantine Gate (D11) blocked cloud worker dispatch."}],
                "structuredContent": {"ok": False, "blocked": True, "gate": "cleanroom_d11", "cleanroom": cleanroom_dict},
                "isError": True,
            }
    pf_err = check_mcp_add_preflight(ctx, driver, node_alias, transport, real_popen=_REAL_POPEN, fallback_state_dir=fallback_state_dir)
    if pf_err is not None:
        return quota_gate, cleanroom_dict, pf_err
    return quota_gate, cleanroom_dict, None


def _register_shard_worker(
    ctx: FleetToolsContext, board_db: FleetBoardDB, driver: FleetBoardDriver, fid: str, w_name: str, w_brief: str, *,
    node_alias: str, role: str, transport: str, ws_mode: str, from_origin: bool, provision: bool, model: str,
    eff_effort: str, ch_list: List[str], post_channel: str, repo_root: Path, eff_policy: AgyisPolicy,
    max_tokens: Optional[int], nested_swarm: bool = False,
) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]], Optional[str]]:
    """Provision optional share worktree, register worker on board, post brief, and launch if enabled."""
    branch_name = f"fleet/{fid}/{w_name}" if ws_mode == "share" else ""
    wt_path = ""
    if ws_mode == "share" and provision:
        prov = provision_remote_worktree(
            node_alias, repo_root, fid, w_name, from_origin=from_origin, ssh_runner=ctx.ssh_runner,
            local_runner=ctx.shell_runner, manifest=ctx.manifest, manifest_path=ctx.manifest_path,
        )
        if not prov.get("ok"):
            return None, None, f"Failed to provision share worktree for {w_name}: {prov.get('error')}"
        wt_path = str(prov.get("worktree_path") or "")
        branch_name = str(prov.get("branch_name") or branch_name)

    is_nested = bool(nested_swarm) or role == "lead"
    meta: Dict[str, Any] = {"effective_effort": eff_effort, "from_origin": from_origin, "brief": w_brief}
    if is_nested:
        meta["nested_swarm"] = True
    is_local = transport == "local" or str(node_alias or "").strip().lower() in LOCAL_NODE_ALIASES
    member = board_db.upsert_member(
        fid, w_name, node_alias=node_alias, host_label=node_alias, role=role, transport=transport,
        workspace_mode=ws_mode, workspace_path=wt_path, branch_name=branch_name, model=model,
        requested_model=model, effective_model="", state="working" if ctx.auto_launch else "waiting",
        local=is_local, channels=ch_list or None, metadata=meta,
    )
    post_body = w_brief if w_brief.lower().startswith(f"@{w_name}") else f"@{w_name} {w_brief}"
    brief_post = board_db.post_message(fid, "coordinator", post_body, channel=post_channel, kind="brief")
    if ctx.auto_launch:
        launch_err = _launch_worker_transport(
            ctx, board_db, driver, fid, w_name, node_alias, transport, post_body,
            repo_root=repo_root, wt_path=wt_path, branch_name=branch_name, model=model,
            eff_effort=eff_effort, eff_policy=eff_policy, max_tokens=max_tokens,
            nested_swarm=is_nested, role=role,
        )
        if launch_err:
            board_db.update_member_activity(
                fid, w_name, state="failed", activity=f"launch failed: {launch_err[:200]}",
                metadata_patch={"last_error": launch_err[:300]},
            )
            return None, None, launch_err
        member = board_db.get_member(fid, w_name) or member
    return member, brief_post, None


def _handle_add(server: Any, args: Dict[str, Any], tool_error: ToolErrorFn) -> Dict[str, Any]:
    ctx, board_db, driver, default_ws = _resolve_context(server)
    fid, fleet, err = _resolve_fleet_or_error(board_db, args.get("fleet_id"), tool_error)
    if err or not fid or fleet is None:
        return err or tool_error("Fleet not found")

    raw_name, raw_brief = str(args.get("name") or "").strip(), str(args.get("brief") or "").strip()
    if not raw_name or not raw_brief:
        return tool_error("Both 'name' and 'brief' are required for fleet_add.")
    shards, shard_err = _expand_worker_shards(raw_name, raw_brief, args.get("n"), args.get("tasks"))
    if shard_err or not shards:
        return tool_error(shard_err or "Failed to resolve worker name.")

    raw_t = str(args.get("transport") or "headless_stream").strip().lower() or "headless_stream"
    is_cloud = bool(args.get("cloud", False)) or raw_t in {"cloud", "cloud_4b"}
    transport = "cloud_4b" if is_cloud else raw_t
    ws_mode = str(args.get("workspace") or "inherit").strip().lower()
    if transport not in {"headless_stream", "visible", "cloud_4b", "local"}:
        return tool_error(f"Invalid transport {transport!r}")
    if ws_mode not in {"inherit", "share"}:
        return tool_error(f"Invalid workspace mode {ws_mode!r}; expected 'inherit' or 'share'.")

    role, model = str(args.get("role") or "worker").strip().lower() or "worker", str(args.get("model") or "").strip()
    effort = str(args.get("effort") or "").strip() or None
    repo_root = Path(str(fleet.get("repo_root") or default_ws)).resolve()
    eff_policy = ctx.policy if ctx.policy is not None else load_policy_safe(workspace_root=repo_root)
    node_alias, route_info, route_err = resolve_mcp_add_target(
        args, is_cloud=is_cloud, role=role, manifest=ctx.manifest, manifest_path=ctx.manifest_path,
        policy=eff_policy, repo_root=repo_root, state_dir=ctx.state_dir or getattr(server, "state_dir", None),
    )
    if route_err or not node_alias:
        return tool_error(route_err or "Failed to resolve target node.")

    fallback_sd = ctx.state_dir or getattr(server, "state_dir", None)
    quota_gate, cleanroom_dict, gate_err = _check_add_gates(
        ctx, repo_root, eff_policy, effort=effort, force=bool(args.get("force", False)),
        is_cloud=is_cloud, model=model or None, transport=transport, node_alias=node_alias,
        driver=driver, fallback_state_dir=fallback_sd,
    )
    if gate_err is not None:
        return gate_err

    raw_ch = args.get("channels")
    ch_list = [str(c).strip().lower().lstrip("#") for c in raw_ch if str(c).strip()] if isinstance(raw_ch, list) else []
    for ch in ch_list:
        if ch != "main":
            board_db.create_channel(fid, ch, creator="coordinator")

    post_channel, eff_effort = (ch_list[0] if ch_list else "main"), (quota_gate.recommended_effort or effort or "")
    is_nested = bool(args.get("nested_swarm", False)) or role == "lead"
    provision = (ws_mode == "share") if args.get("provision") is None else bool(args.get("provision"))
    added_members: List[Dict[str, Any]] = []
    brief_posts: List[Dict[str, Any]] = []
    for w_name, w_brief in shards:
        member, brief_post, reg_err = _register_shard_worker(
            ctx, board_db, driver, fid, w_name, w_brief,
            node_alias=node_alias, role=role, transport=transport, ws_mode=ws_mode,
            from_origin=bool(args.get("from_origin", False)), provision=provision,
            model=model, eff_effort=eff_effort, ch_list=ch_list, post_channel=post_channel,
            repo_root=repo_root, eff_policy=eff_policy, max_tokens=args.get("max_tokens"),
            nested_swarm=is_nested,
        )
        if reg_err or member is None or brief_post is None:
            return tool_error(reg_err or f"Failed to register worker {w_name}")
        added_members.append(member)
        brief_posts.append(brief_post)

    ledger_path = _refresh_ledger_safe(board_db, fid, fleet, default_ws)
    names_str = ", ".join(f"`{m['name']}`" for m in added_members)
    text = f"Added {len(added_members)} worker(s) to Fleet `{fid}`: {names_str} (node=`{node_alias}`, transport=`{transport}`, workspace=`{ws_mode}`)."
    payload: Dict[str, Any] = {"ok": True, "fleet_id": fid, "members": added_members, "brief_posts": brief_posts, "requested_model": model, "canonical_model": canonicalize_model_id(model), "quota": quota_gate.to_dict(), "cleanroom": cleanroom_dict, "fleet_ledger_path": ledger_path}
    if route_info is not None:
        payload.update({"routed_node": node_alias, "routing_reasons": route_info["reasons"], "same_node_fallback": bool(route_info.get("same_node_fallback"))})
    return server._build_result(text, payload)


def _allow_remote_http(server: Any) -> bool:
    ctx = getattr(server, "_fleet_context", None)
    return bool(ctx.allow_remote_http) if isinstance(ctx, FleetToolsContext) else True


def _format_read_preview(fid: str, messages: Sequence[Mapping[str, Any]]) -> str:
    lines = [f"Fleet `{fid}` — {len(messages)} message(s):"]
    for m in messages:
        body = str(m.get("text") or "").replace("\n", " ").strip()
        preview = f"{body[:2000]}..." if len(body) > 2000 else body
        lines.append(f"- #{m['seq']} {m['agent']} [#{m.get('channel', 'main')}]: {preview}")
    return "\n".join(lines)


def _wake_coordinator(driver: FleetBoardDriver, board_db: FleetBoardDB, fid: str, fleet: Mapping[str, Any], msg: Mapping[str, Any]) -> Dict[str, Any]:
    if driver.wakeup._ls_sender is None and not has_desktop_ls_env():
        if (broker := discover_active_broker(driver._broker_file, verify_health=False)) and broker.get("url"):
            resp = notify_broker_wake(str(broker["url"]), driver.get_or_create_token(fid), fleet_id=fid, message=msg)
            inner = resp.get("wakeup") if isinstance(resp.get("wakeup"), dict) else resp
            if resp.get("ok") and isinstance(inner, dict) and (inner.get("mode") in {"desktop_ls", "background_wait_event", "already_claimed"} or inner.get("queued") or inner.get("suppressed")):
                return {**inner, "delegated_via": "sidecar_broker"}
    return driver.wakeup.enqueue(fid, msg, coordinator_cid=str(fleet.get("coordinator_cid") or ""), board_db=board_db)


def _handle_post(server: Any, args: Dict[str, Any], tool_error: ToolErrorFn) -> Dict[str, Any]:
    text_body = str(args.get("text") or "").strip()
    if not text_body:
        return tool_error("Message 'text' must not be empty.")
    channel = str(args.get("channel") or "main").strip().lower().lstrip("#") or "main"
    kind = str(args.get("kind") or "").strip() or None
    remote_env = resolve_remote_board_env(fleet_id=str(args.get("fleet_id") or "").strip()) if _allow_remote_http(server) else None
    if remote_env is not None:
        fid = str(args.get("fleet_id") or remote_env["fleet_id"]).strip()
        agent = str(args.get("agent") or remote_env["worker"] or "worker").strip() or "worker"
        res = remote_board_post(
            remote_env["board_url"], remote_env["token"], fleet_id=fid, agent=agent, text=text_body, channel=channel, kind=kind
        )
        if not res.get("ok"):
            return tool_error(str(res.get("error") or "Remote Fleet Board post failed."))
        eff_fid, wake_targets = str(res.get("fleet_id") or fid), list(res.get("wake_targets") or [])
        seq = res.get("seq") or (res.get("message") or {}).get("seq", 0)
        return server._build_result(
            f"Posted #{seq} to `{eff_fid}` (#{channel}) as `{agent}` via remote board; woke {len(wake_targets)} target(s).",
            {"ok": True, "remote": True, "fleet_id": eff_fid, "seq": seq, "message": res.get("message") or res, "wake_targets": wake_targets},
        )

    _ctx, board_db, driver, default_ws = _resolve_context(server)
    fid, fleet, err = _resolve_fleet_or_error(board_db, args.get("fleet_id"), tool_error)
    if err or not fid or fleet is None:
        return err or tool_error("Fleet not found")
    agent = str(args.get("agent") or "coordinator").strip() or "coordinator"
    msg = board_db.post_message(fid, agent, text_body, channel=channel, kind=kind)
    _touch_board_wake_sentinel(getattr(board_db, "db_path", None), fid, int(msg.get("seq") or 0))
    wake_targets: List[str] = list(msg.get("wake_targets") or [])
    dispatches: List[Dict[str, Any]] = []
    fleet_after = board_db.get_fleet(fid)
    fleet_closed = (
        fleet_after is not None
        and str(fleet_after.get("status") or "").strip().lower() == "done"
        and (str(fleet.get("status") or "").strip().lower() != "done" or (agent.lower() == "coordinator" and bool(msg.get("is_done"))))
    )
    stop_res = driver.stop_fleet(fid) if fleet_closed else {"stopped_count": 0, "stopped_workers": []}
    if should_wake_coordinator(msg):
        dispatches.append({"target": "coordinator", **_wake_coordinator(driver, board_db, fid, fleet, msg)})
    for target in wake_targets:
        if target.lower() == "coordinator":
            continue
        handle = driver.registry.get(fid, target)
        if handle is not None and handle.transport == "headless_stream" and handle.is_alive():
            t_res = driver.deliver_followup(fid, target, f"[FLEET-BOARD #{msg['seq']} {agent} #{channel}] {text_body}", seq=int(msg["seq"]))
            dispatches.append({"target": target, "transport": "headless_stream", **t_res})

    ledger_path = _refresh_ledger_safe(board_db, fid, fleet, default_ws) if (msg.get("is_done") or msg.get("is_stall")) else ""
    stopped_count = int(stop_res.get("stopped_count") or 0)
    summary = f"Posted #{msg['seq']} to `{fid}` (#{channel}) as `{agent}`; woke {len(wake_targets)} target(s)" + (f"; stopped {stopped_count} worker(s)." if fleet_closed else ".")
    payload = {
        "ok": True, "fleet_id": fid, "seq": msg["seq"], "message": msg, "wake_targets": wake_targets,
        "wakeup_dispatches": dispatches, "fleet_ledger_path": ledger_path, "fleet_closed": fleet_closed,
        "stopped_count": stopped_count, "stopped_workers": list(stop_res.get("stopped_workers") or []),
    }
    return server._build_result(summary, payload)


def _handle_read(server: Any, args: Dict[str, Any], tool_error: ToolErrorFn) -> Dict[str, Any]:
    raw_since, raw_seqs, status_flag = args.get("since"), args.get("seqs"), bool(args.get("status", False))
    if not status_flag:
        if raw_since is not None and (isinstance(raw_since, bool) or not isinstance(raw_since, int) or raw_since < 0):
            return tool_error(f"Invalid since: {raw_since!r}")
        if raw_seqs is not None and (not isinstance(raw_seqs, list) or any(isinstance(s, bool) or not isinstance(s, int) for s in raw_seqs)):
            return tool_error("seqs must be a list of positive integers.")

    remote_env = resolve_remote_board_env(fleet_id=str(args.get("fleet_id") or "").strip()) if _allow_remote_http(server) else None
    eff_agent = str(args.get("agent") or "").strip() or (str(remote_env.get("worker") or "").strip() if remote_env else "") or os.environ.get("AGYIS_FLEET_WORKER", "").strip()
    if remote_env is not None:
        req_fid = str(args.get("fleet_id") or remote_env["fleet_id"]).strip()
        res = remote_board_read(
            remote_env["board_url"], remote_env["token"], fleet_id=req_fid,
            since=raw_since, seqs=list(raw_seqs) if raw_seqs is not None else None,
            channel=str(args.get("channel") or "").strip() or None, limit=int(args.get("limit", 50)), status=status_flag,
            agent=eff_agent,
        )
        if not res.get("ok"):
            return tool_error(str(res.get("error") or "Remote Fleet Board read failed."))
        if status_flag:
            return server._build_result(str(res.get("markdown") or ""), {"ok": True, "remote": True, **res})
        eff_fid, messages = str(res.get("fleet_id") or req_fid), list(res.get("messages") or [])
        return server._build_result(_format_read_preview(eff_fid, messages), {"ok": True, "remote": True, "fleet_id": eff_fid, "count": len(messages), "messages": messages})

    _ctx, board_db, _driver, _default_ws = _resolve_context(server)
    fid, _fleet, err = _resolve_fleet_or_error(board_db, args.get("fleet_id"), tool_error)
    if err or not fid:
        return err or tool_error("Fleet not found")
    if status_flag:
        table = board_db.read_status_table(fid)
        return server._build_result(table["markdown"], {"ok": True, **table})

    messages = board_db.read_messages(
        fid, since=raw_since, seqs=list(raw_seqs) if raw_seqs is not None else None,
        channel=str(args.get("channel") or "").strip() or None, limit=int(args.get("limit", 50)),
    )
    if eff_agent:
        advance_read_cursor_from_messages(board_db, fid, eff_agent, messages, since=raw_since)
    return server._build_result(_format_read_preview(fid, messages), {"ok": True, "fleet_id": fid, "count": len(messages), "messages": messages})


def _handle_status(server: Any, args: Dict[str, Any], _tool_error: ToolErrorFn) -> Dict[str, Any]:
    ctx, board_db, driver, default_ws = _resolve_context(server)
    fid = board_db.resolve_active_fleet_id(args.get("fleet_id"))
    fleet = board_db.get_fleet(fid) if fid else None
    roster = board_db.read_status_table(fid) if (fid and fleet) else None
    eff_ws = Path(str(fleet.get("repo_root"))).resolve() if (fleet and fleet.get("repo_root")) else default_ws
    eff_policy = ctx.policy if ctx.policy is not None else load_policy_safe(workspace_root=eff_ws)
    nodes_snap = (
        collect_fleet_status(
            manifest=ctx.manifest, manifest_path=ctx.manifest_path, policy=eff_policy, workspace_root=eff_ws,
            runner=ctx.ssh_runner, local_runner=ctx.shell_runner, usage_runner=ctx.usage_runner,
            include_cloud=bool(args.get("include_cloud", False)), write_snapshot=False,
        )
        if bool(args.get("refresh_nodes", False))
        else _read_cached_fleet_nodes(ctx.state_dir or getattr(server, "state_dir", None))
    )
    quota_dict = (
        nodes_snap["quota"] if isinstance(nodes_snap, dict) and isinstance(nodes_snap.get("quota"), dict)
        else evaluate_quota_gate(policy=eff_policy, workspace_root=eff_ws, runner=ctx.usage_runner).to_dict()
    )
    nodes = [n for n in (nodes_snap.get("nodes") or ()) if isinstance(n, dict)] if isinstance(nodes_snap, dict) else []
    md_lines = [roster["markdown"]] if roster is not None else ["No active Fleet Board session. Call `fleet_init_session` to start one."]
    if nodes:
        md_lines.extend(["", "**Hardware Nodes**:"])
        for n in nodes[:8]:
            ram = f"{n.get('ram_used_mb')}/{n.get('ram_total_mb')}MB" if n.get("ram_total_mb") else "n/a"
            md_lines.append(f"- `{n.get('alias', '?')}` [{'ONLINE' if n.get('reachable') else 'OFFLINE'}] load={n.get('cpu_load') or '-'} RAM={ram} GPU={n.get('gpu') or 'none'}")
    rem, gem_rem, tp_rem = quota_dict.get("remaining_pct"), quota_dict.get("gemini_remaining_pct"), quota_dict.get("third_party_remaining_pct")
    pool_parts = [p for p in (f"Gemini {gem_rem:.1f}%" if isinstance(gem_rem, (int, float)) else "", f"3P {tp_rem:.1f}%" if isinstance(tp_rem, (int, float)) else "") if p]
    pool_suffix = f" [{' | '.join(pool_parts)}]" if pool_parts else ""
    q_line = f"{rem:.1f}% remaining ({quota_dict.get('decision', 'allow')}){pool_suffix}" if isinstance(rem, (int, float)) else f"{quota_dict.get('decision', 'allow')}{pool_suffix}"
    md_lines.extend(["", f"**Quota**: {q_line}", "", OPEN_BOARD_PILL])
    return server._build_result(
        "\n".join(md_lines),
        {"ok": True, "fleet_id": fid, "roster": roster, "nodes": nodes, "quota": quota_dict, "active_handles": [h.to_summary() for h in driver.registry.list_handles(fid)], "open_board": OPEN_BOARD_PILL},
    )


def _handle_plan(server: Any, args: Dict[str, Any], tool_error: ToolErrorFn) -> Dict[str, Any]:
    _ctx, board_db, _driver, default_ws = _resolve_context(server)
    fid, fleet, err = _resolve_fleet_or_error(board_db, args.get("fleet_id"), tool_error)
    if err or not fid or fleet is None:
        return err or tool_error("Fleet not found")
    if isinstance(args.get("plan"), dict):
        plan_dict = dict(args["plan"])
    else:
        plan_dict = dict(board_db.get_plan(fid) or {})
        for key in ("goal", "tasks", "threads"):
            if key in args and args[key] is not None:
                plan_dict[key] = args[key]
    if not plan_dict:
        return tool_error("Provide 'plan' object or at least one of 'goal', 'tasks', 'threads'.")
    saved = board_db.set_plan(fid, plan_dict)
    ledger_path = _refresh_ledger_safe(board_db, fid, fleet, default_ws)
    g_title = str((plan_dict.get("goal") or {}).get("title") or "") if isinstance(plan_dict.get("goal"), dict) else ""
    return server._build_result(f"Updated plan.json for Fleet `{fid}`" + (f" ({g_title})." if g_title else "."), {"ok": True, **saved, "fleet_ledger_path": ledger_path})


def _handle_land(server: Any, args: Dict[str, Any], tool_error: ToolErrorFn) -> Dict[str, Any]:
    ctx, board_db, _driver, default_ws = _resolve_context(server)
    fid, fleet, err = _resolve_fleet_or_error(board_db, args.get("fleet_id"), tool_error)
    if err or not fid or fleet is None:
        return err or tool_error("Fleet not found")
    worker = str(args.get("worker") or "").strip()
    if not worker:
        return tool_error("Parameter 'worker' is required for fleet_land.")
    report = land_fleet_worker(
        board_db, fid, worker, repo_root=str(args.get("repo_root") or fleet.get("repo_root") or default_ws),
        run_certify=bool(args.get("run_certify", False)), manifest=ctx.manifest, manifest_path=ctx.manifest_path,
        tarball=args.get("tarball"), pr_or_artifact=args.get("pr_or_artifact"), remote=str(args.get("remote") or "origin"),
        base_branch=args.get("base_branch"), keep_worktree=bool(args.get("keep_worktree", False)),
        skip_fetch=bool(args.get("skip_fetch", False)), policy=ctx.policy, jobs_db=ctx.jobs_db,
        gate_runner=ctx.gate_runner, local_runner=ctx.shell_runner,
    )
    if not report.get("ok"):
        return {"content": [{"type": "text", "text": str(report.get("error") or f"Gate 2 landing failed for {worker}.")}], "structuredContent": report, "isError": True}
    merge_cmds = "\n".join(report.get("gpg_merge_instructions") or ())
    text = f"Landed `{worker}` in Fleet `{fid}` — Gate 2: **{'PASS' if report.get('gate2_passed') else 'FAIL'}**.\nLedger: `{report.get('ledger_path', '')}`\n\n```bash\n{merge_cmds}\n```"
    return server._build_result(text, report)


def _handle_kill(server: Any, args: Dict[str, Any], tool_error: ToolErrorFn) -> Dict[str, Any]:
    ctx, board_db, driver, default_ws = _resolve_context(server)
    fid, fleet, err = _resolve_fleet_or_error(board_db, args.get("fleet_id"), tool_error)
    if err or not fid or fleet is None:
        return err or tool_error("Fleet not found")
    name = str(args.get("name") or "").strip()
    if not name:
        return tool_error("Parameter 'name' is required for fleet_kill.")
    member = board_db.get_member(fid, name)
    if member is None:
        return tool_error(f"Unknown fleet worker {name!r} in fleet {fid!r}.")

    if not bool(args.get("force", False)):
        unlanded, warn_msg = has_unlanded_work(board_db, fid, member, ctx.unlanded_checker)
        if unlanded:
            return {
                "content": [{"type": "text", "text": warn_msg}],
                "structuredContent": {"ok": False, "blocked": True, "unlanded_warning": True, "fleet_id": fid, "name": name, "branch_name": member.get("branch_name", "")},
                "isError": True,
            }

    stop_res = driver.stop_worker(fid, name)
    cleanup_res: Optional[Dict[str, Any]] = None
    if bool(args.get("cleanup_worktree", True)) and str(member.get("workspace_mode") or "") == "share":
        repo_root = Path(str(fleet.get("repo_root") or default_ws)).resolve()
        try:
            cleanup_res = cleanup_remote_worktree(
                str(member.get("node_alias") or "local"), repo_root, fid, name,
                ssh_runner=ctx.ssh_runner, local_runner=ctx.shell_runner, manifest=ctx.manifest, manifest_path=ctx.manifest_path,
            )
        except (FileNotFoundError, ValueError, OSError) as exc:
            cleanup_res = {"ok": False, "skipped": True, "error": str(exc)}

    killed = board_db.mark_member_killed(fid, name, reason=str(args.get("reason") or ""))
    ledger_path = _refresh_ledger_safe(board_db, fid, fleet, default_ws)
    return server._build_result(
        f"Killed worker `{name}` in Fleet `{fid}` (driver_stopped={stop_res.get('stopped', False)}).",
        {"ok": True, "fleet_id": fid, "member": killed, "driver_stop": stop_res, "worktree_cleanup": cleanup_res, "fleet_ledger_path": ledger_path},
    )


def _handle_model(server: Any, args: Dict[str, Any], tool_error: ToolErrorFn) -> Dict[str, Any]:
    ctx, board_db, driver, default_ws = _resolve_context(server)
    fid, fleet, err = _resolve_fleet_or_error(board_db, args.get("fleet_id"), tool_error)
    if err is not None:
        return err
    return handle_fleet_model_tool(
        server, args, tool_error, ctx=ctx, board_db=board_db, driver=driver, default_ws=default_ws, fid=str(fid), fleet=fleet
    )


def dispatch_fleet_tool(server: Any, name: str, args: Dict[str, Any], *, tool_error: ToolErrorFn) -> Dict[str, Any]:
    """Dispatch any of the 9 `fleet_*` MCP tools cleanly."""
    handlers: Dict[str, Callable[[Any, Dict[str, Any], ToolErrorFn], Dict[str, Any]]] = {
        "fleet_init_session": _handle_init_session, "fleet_add": _handle_add, "fleet_post": _handle_post,
        "fleet_read": _handle_read, "fleet_status": _handle_status, "fleet_plan": _handle_plan,
        "fleet_land": _handle_land, "fleet_kill": _handle_kill, "fleet_model": _handle_model,
    }
    handler = handlers.get(name)
    if handler is None:
        return tool_error(f"Unknown fleet tool: {name!r}")
    try:
        return handler(server, args, tool_error)
    except (ValueError, KeyError, FileNotFoundError, RuntimeError, OSError) as exc:
        return tool_error(str(exc))


__all__ = [
    "FLEET_BOARD_DISABLED_MESSAGE", "FLEET_BOARD_FEATURE_FLAG", "FLEET_BOARD_KILL_SWITCH_ENV",
    "FLEET_MCP_TOOL_NAMES", "FleetToolsContext", "OPEN_BOARD_PILL",
    "build_fleet_tool_definitions", "dispatch_fleet_tool", "is_fleet_board_enabled",
]

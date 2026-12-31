# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
CLI Command & Subparser Registration for `agyis fleet` (Ring 3 Local Fleet & Ring 4 Cloud Agents).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple

from harness.commands import fleet_board as _fleet_board
from harness.commands import fleet_nodes as _fleet_nodes
from harness.crosstalk.crosstalk_baton import MAX_CROSSTALK_HOPS
from harness.utils import theme

_EXEC_VALUE_FLAGS = frozenset({"--manifest", "--timeout"})
_EXEC_BOOL_FLAGS = frozenset({"--login-shell", "--json"})
_EXEC_KNOWN_FLAGS = _EXEC_VALUE_FLAGS | _EXEC_BOOL_FLAGS | frozenset({"-h", "--help"})

# Backward-compatible re-exports from harness.commands.fleet_board
_BOARD_WRITE_CMDS = _fleet_board.BOARD_WRITE_CMDS
_BOARD_READ_LAND_CMDS = _fleet_board.BOARD_READ_LAND_CMDS
_OPEN_BOARD_PILL = _fleet_board.OPEN_BOARD_PILL
_emit_result = _fleet_board.emit_fleet_result
_register_board_fleet_subparsers = _fleet_board.register_board_fleet_subparsers
_handle_board_write_commands = _fleet_board.handle_board_write_commands
_handle_board_read_land_commands = _fleet_board.handle_board_read_land_commands
_ORIG_SPAWN_SUPERVISOR = _fleet_board._spawn_detached_stream_supervisor
_spawn_detached_stream_supervisor = _fleet_board._spawn_detached_stream_supervisor


def _split_fleet_exec_args(arg_strings: Sequence[str]) -> Tuple[List[str], Optional[List[str]]]:
    """Split `fleet exec` argv on the first `--` option terminator while respecting value flags."""
    tokens = list(arg_strings)
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok == "--":
            return tokens[:i], tokens[i + 1 :]
        if tok in _EXEC_VALUE_FLAGS and i + 1 < len(tokens) and tokens[i + 1] != "--":
            i += 2
            continue
        i += 1
    return tokens, None


def _hoist_fleet_exec_flags(tokens: Sequence[str]) -> List[str]:
    """Hoist recognized `fleet exec` flags placed after `<node>` (before `--`) for Python 3.12+ parity."""
    flags: List[str] = []
    positionals: List[str] = []
    dangling: List[str] = []
    i = 0
    n = len(tokens)
    while i < n:
        tok = tokens[i]
        if tok in ("-h", "--help") or tok in _EXEC_BOOL_FLAGS:
            flags.append(tok)
            i += 1
        elif tok in _EXEC_VALUE_FLAGS:
            if i + 1 < n and tokens[i + 1] not in _EXEC_KNOWN_FLAGS:
                flags.extend((tok, tokens[i + 1]))
                i += 2
            else:
                dangling.append(tok)
                i += 1
        elif tok.startswith("--manifest=") or tok.startswith("--timeout="):
            flags.append(tok)
            i += 1
        else:
            positionals.append(tok)
            i += 1
    return flags + positionals + dangling


def _bind_fleet_exec_parser(parser: argparse.ArgumentParser) -> None:
    """Allow `fleet exec` flags before or after `<node>` while strictly preserving tokens after `--`."""
    orig_parse_known_args = parser.parse_known_args

    def _parse_known_args(
        args: Optional[Sequence[str]] = None,
        namespace: Optional[argparse.Namespace] = None,
    ) -> Tuple[argparse.Namespace, List[str]]:
        raw = list(sys.argv[1:] if args is None else args)
        before, after = _split_fleet_exec_args(raw)
        reordered = _hoist_fleet_exec_flags(before)
        ns, extras = orig_parse_known_args(reordered, namespace)
        if after is not None:
            existing = list(getattr(ns, "cmd", []) or [])
            ns.cmd = existing + after
        return ns, extras

    parser.parse_known_args = _parse_known_args  # type: ignore[method-assign]


def _register_core_fleet_subparsers(fleet_sub: argparse._SubParsersAction) -> None:
    """Register init, status, exec, dispatch, fanout, wait, handoff, send, threads subcommands."""
    p_init = fleet_sub.add_parser("init", help="Scaffold generic 0600 ~/.config/agyis/fleet.json manifest")
    p_init.add_argument("--manifest", type=Path, default=None, help="Manifest output path override")
    p_init.add_argument("--anchor", type=str, default=None, help="Local coordinator host alias (wire key: anchor)")
    p_init.add_argument("--node", action="append", default=[], help="Add node: alias=ssh_host[:role[:tag1,tag2]]")
    p_init.add_argument("--repo", action="append", default=[], help="Local repository root to track")
    p_init.add_argument("--no-virtual", action="store_true", help="Omit declarative virtual cloud/compute/storage targets")
    p_init.add_argument("--overwrite", action="store_true", help="Overwrite existing manifest")

    p_stat = fleet_sub.add_parser("status", help="Parallel ControlMaster SSH snapshot + quota & cloud status")
    p_stat.add_argument("--manifest", type=Path, default=None, help="Manifest path override")
    p_stat.add_argument("--cloud", action="store_true", help="Include Ring 4A/4B cloud status")
    p_stat.add_argument("--timeout", type=float, default=8.0, help="Per-node probe timeout in seconds (default: 8)")
    p_stat.add_argument("--no-snapshot", action="store_true", help="Do not write fleet_nodes.json cache")
    _fleet_board.bind_non_board_fleet_hint(p_stat, suggested_cmd="agyis fleet board-status")

    p_exec = fleet_sub.add_parser("exec", help="Execute bounded command on a Ring 3 node over ControlMaster SSH")
    p_exec.add_argument("node", type=str, help="Target node alias")
    p_exec.add_argument("--manifest", type=Path, default=None, help="Manifest path override")
    p_exec.add_argument("--timeout", type=int, default=30, help="Command timeout in seconds")
    p_exec.add_argument("--login-shell", action="store_true", help="Run inside remote bash -l")
    p_exec.add_argument("cmd", nargs="*", help="Command tokens after --")
    _bind_fleet_exec_parser(p_exec)

    p_disp = fleet_sub.add_parser("dispatch", help="Dispatch task to Ring 3 node (auto visible/headless) or Ring 4B (--cloud)")
    p_disp.add_argument("node", nargs="?", default=None, help="Target physical node alias (omit when using --cloud)")
    p_disp.add_argument("--prompt", "-p", type=str, required=True, help="Task prompt to dispatch")
    p_disp.add_argument("--mode", choices=["auto", "visible", "headless"], default=None, help="Dispatch transport mode")
    p_disp.add_argument("--cloud", action="store_true", help="Dispatch to Surface 4B programmatic cloud agent")
    p_disp.add_argument("--model", type=str, default=None, help="Model override")
    p_disp.add_argument("--effort", type=str, default=None, help="Reasoning effort (xhigh, high, medium, low)")
    p_disp.add_argument("--force", action="store_true", help="Bypass <5%% quota hard floor")
    p_disp.add_argument("--max-tokens", type=int, default=None, help="Surface 4B max_total_tokens fence")
    p_disp.add_argument("--environment-id", type=str, default=None, help="Surface 4B warm environment_id")
    p_disp.add_argument("--network-allowlist", type=str, default=None, help="Comma-separated Surface 4B egress allowlist")
    p_disp.add_argument("--airgap", action="store_true", help="Disable egress network in Surface 4B sandbox")
    p_disp.add_argument("--json-schema", type=str, default=None, help="Structured JSON schema for headless agy -p")
    p_disp.add_argument("--repo", type=str, default=None, help="Target repository root")
    p_disp.add_argument("--manifest", type=Path, default=None, help="Manifest path override")
    p_disp.add_argument("--dry-run", action="store_true", help="Preview dispatch without executing")

    p_fan = fleet_sub.add_parser("fanout", help="Parallel headless fanout across multiple nodes with jobs.db barrier")
    p_fan.add_argument("--nodes", type=str, required=True, help="Comma-separated target node aliases")
    p_fan.add_argument("--tasks", type=str, required=True, help="Prompt string, JSON array/object, or JSON file path")
    p_fan.add_argument("--wait", action="store_true", default=True, help="Wait for all child jobs (default: True)")
    p_fan.add_argument("--json-schema", type=str, default=None, help="Optional JSON schema for headless output")
    p_fan.add_argument("--model", type=str, default=None, help="Model override")
    p_fan.add_argument("--effort", type=str, default=None, help="Reasoning effort")
    p_fan.add_argument("--force", action="store_true", help="Bypass <5%% quota hard floor")
    p_fan.add_argument("--ledger-out", type=Path, default=None, help="Operator Ledger markdown path")
    p_fan.add_argument("--manifest", type=Path, default=None, help="Manifest path override")

    p_wait = fleet_sub.add_parser("wait", help="Deterministic barrier wait over jobs.db for a job_id or group_id")
    p_wait.add_argument("target_id", type=str, help="Fleet job_id or parent_group_id")
    p_wait.add_argument("--timeout", type=float, default=300.0, help="Wait timeout in seconds")
    p_wait.add_argument("--poll-interval", type=float, default=1.0, help="Poll interval in seconds")

    p_ho = fleet_sub.add_parser("handoff", help="Stream D6-sanitized [CROSSTALK-V1] baton over SSH stdin and dispatch or steer")
    p_ho.add_argument("node", type=str, help="Target Ring 3 node alias")
    p_ho.add_argument("--to-cid", type=str, default=None, help="Steer an existing remote conversation ID via sidecar")
    p_ho.add_argument("--cid", type=str, default=None, help="Origin conversation ID")
    p_ho.add_argument("--brief", "-b", type=str, default="", help="Handoff brief text (optional when --cid attaches checkpoint)")
    p_ho.add_argument("--role", type=str, default=None, help="Optional specialist role hint")
    p_ho.add_argument("--artifacts", type=str, default=None, help="Comma-separated artifact pointers")
    p_ho.add_argument("--include-checkpoint", action="store_true", help="Attach latest local checkpoint excerpt")
    p_ho.add_argument("--mode", choices=["auto", "visible", "headless"], default="auto", help="Dispatch mode (default: auto)")
    p_ho.add_argument("--force", action="store_true", help="Bypass <5%% quota hard floor")
    p_ho.add_argument("--manifest", type=Path, default=None, help="Manifest path override")
    p_ho.add_argument("--broker-file", type=Path, default=None, help="Override target sidecar broker.json path")
    p_ho.add_argument("--workspace", "-w", type=Path, default=None, help="Source workspace root override")

    p_send = fleet_sub.add_parser("send", help="Steer an existing Antigravity conversation on a fleet node via sidecar bridge")
    p_send.add_argument("node", type=str, help="Target Ring 3 node alias")
    p_send.add_argument("target_cid", type=str, help="Target conversation ID on the node")
    p_send.add_argument("message", nargs="?", default="", help="Steering message body")
    p_send.add_argument("--title", type=str, default=None, help="Optional conversation title hint")
    p_send.add_argument("--cid", type=str, default=None, help="Caller conversation ID for lineage")
    p_send.add_argument("--from-project", type=str, default=None, help="Origin project label override")
    p_send.add_argument("--to-project", type=str, default=None, help="Target project label override")
    p_send.add_argument("--role", type=str, default=None, help="Optional specialist role hint")
    p_send.add_argument("--intent", type=str, default="fleet_send", help="Crosstalk baton intent (default: fleet_send)")
    p_send.add_argument("--artifacts", type=str, default=None, help="Comma-separated artifact pointers")
    p_send.add_argument("--include-checkpoint", action="store_true", help="Attach latest local checkpoint excerpt")
    p_send.add_argument("--hop", type=int, default=1, help="Crosstalk hop index (default: 1)")
    p_send.add_argument("--max-hops", type=int, default=MAX_CROSSTALK_HOPS, help=f"Crosstalk hop cap (default: {MAX_CROSSTALK_HOPS})")
    p_send.add_argument("--dry-run", action="store_true", help="Validate & scrub locally without sidecar HTTP/SSH delivery")
    p_send.add_argument("--manifest", type=Path, default=None, help="Manifest path override")
    p_send.add_argument("--broker-file", type=Path, default=None, help="Override target sidecar broker.json path")
    p_send.add_argument("--workspace", "-w", type=Path, default=None, help="Source workspace root override")
    p_send.add_argument("--timeout", type=float, default=20.0, help="Request timeout in seconds (default: 20)")

    p_thr = fleet_sub.add_parser("threads", help="List live Desktop/CLI Antigravity conversation threads on a fleet node")
    p_thr.add_argument("node", type=str, help="Target Ring 3 node alias")
    p_thr.add_argument("--query", "-q", type=str, default="", help="Optional case-insensitive title/ID filter")
    p_thr.add_argument("--limit", type=int, default=25, help="Maximum threads to return (1..100, default: 25)")
    p_thr.add_argument("--surface", choices=["all", "desktop", "cli"], default="all", help="Surface filter (default: all)")
    p_thr.add_argument("--include-archived", action="store_true", help="Include archived conversations")
    p_thr.add_argument("--manifest", type=Path, default=None, help="Manifest path override")
    p_thr.add_argument("--broker-file", type=Path, default=None, help="Override target sidecar broker.json path")
    p_thr.add_argument("--timeout", type=float, default=15.0, help="Request timeout in seconds (default: 15)")

    p_sw = fleet_sub.add_parser("swarms", help="List live Desktop/CLI local swarms on a fleet node")
    p_sw.add_argument("node", type=str, help="Target Ring 3 node alias")
    p_sw.add_argument("--cid", type=str, default="", help="Optional parent conversation ID filter")
    p_sw.add_argument("--active-only", action="store_true", help="Only return local swarms with active workers")
    p_sw.add_argument("--limit", type=int, default=16, help="Maximum local swarms to return (1..64, default: 16)")
    p_sw.add_argument("--manifest", type=Path, default=None, help="Manifest path override")
    p_sw.add_argument("--broker-file", type=Path, default=None, help="Override target sidecar broker.json path")
    p_sw.add_argument("--timeout", type=float, default=15.0, help="Request timeout in seconds (default: 15)")

    for p in (p_init, p_stat, p_exec, p_disp, p_fan, p_wait, p_ho, p_send, p_thr, p_sw):
        p.add_argument("--json", action="store_true", help="Output JSON")


def _register_ops_fleet_subparsers(fleet_sub: argparse._SubParsersAction) -> None:
    """Register quota, sync-git, keepawake, recover, route, harvest, sidecar subcommands."""
    p_q = fleet_sub.add_parser("quota", help="Poll $0-token agy usage --json and evaluate tiered quota gate")
    p_q.add_argument("--pool", type=str, default=None, help="Optional pool substring filter (e.g. gemini, 3p)")
    p_q.add_argument("--model", type=str, default=None, help="Optional model name to infer target pool (gemini vs 3p)")
    p_q.add_argument("--effort", type=str, default=None, help="Requested effort to evaluate for soft-warn downgrade")
    p_q.add_argument("--force", action="store_true", help="Simulate --force hard-floor bypass")

    p_sg = fleet_sub.add_parser("sync-git", help="Zero-token ControlMaster git fetch/ff-only parity & worktree sync")
    p_sg.add_argument("node", type=str, help="Target node alias")
    p_sg.add_argument("--worktree", type=str, default=None, help="Provision isolated git worktree name or path")
    p_sg.add_argument("--repo", type=str, default=None, help="Remote repository root path override")
    p_sg.add_argument("--branch", type=str, default=None, help="Target branch name")
    p_sg.add_argument("--manifest", type=Path, default=None, help="Manifest path override")
    p_sg.add_argument("--dry-run", action="store_true", help="Preview git commands without executing")

    p_ka = fleet_sub.add_parser("keepawake", help="Acquire detached systemd-inhibit lock on a physical node")
    p_ka.add_argument("node", type=str, help="Target node alias")
    p_ka.add_argument("--minutes", type=int, default=None, help="Duration in minutes (default: policy 120)")
    p_ka.add_argument("--manifest", type=Path, default=None, help="Manifest path override")
    p_ka.add_argument("--dry-run", action="store_true", help="Preview command without executing")

    p_rec = fleet_sub.add_parser("recover", help="4-stage outage diagnostic, dirty worktree check & daemon status")
    p_rec.add_argument("node", type=str, help="Target node alias")
    p_rec.add_argument("--repo", type=str, default=None, help="Optional repo path override")
    p_rec.add_argument("--manifest", type=Path, default=None, help="Manifest path override")

    p_rt = fleet_sub.add_parser("route", help="Match task type or plan /subagent-router (A-L) workflow across fleet nodes")
    p_rt.add_argument("task_type", metavar="task_or_workflow", type=str, help="Task profile (gpu, build, test, ...) or workflow (A-L, bugfix, feature, ...)")
    p_rt.add_argument("--workflow", action="store_true", help="Plan full /subagent-router (A-L) workflow across online nodes")
    p_rt.add_argument("--offload", action="store_true", help="Prefer remote online compute nodes to keep the local coordinator host snappy")
    p_rt.add_argument("--exclude", action="append", default=[], help="Exclude node alias(es) (repeatable or comma-separated)")
    p_rt.add_argument("--include-offline", action="store_true", help="Include unreachable nodes from fleet_nodes.json snapshot")
    p_rt.add_argument("--no-nested-swarm", action="store_true", help="Disable nested_swarm lead recommendations in workflow plan")
    p_rt.add_argument("--tags", type=str, default=None, help="Comma-separated required capability tags")
    p_rt.add_argument("--prefer-local", action="store_true", help="Prefer local coordinator host when matched")
    p_rt.add_argument("--transport", choices=["headless_stream", "visible", "local"], default=None, help="Filter nodes by supported transport capability (e.g. headless_stream requires agy)")
    p_rt.add_argument("--snapshot", type=Path, default=None, help="Override fleet_nodes.json telemetry snapshot path")
    p_rt.add_argument("--manifest", type=Path, default=None, help="Manifest path override")

    p_off = fleet_sub.add_parser("offload", help="Auto-route a task to the best remote compute node and preview or dispatch")
    p_off.add_argument("task_type", type=str, help="Task profile (build, test, gpu, cuda, fuzz, research, docs, ...)")
    p_off.add_argument("--prompt", "-p", type=str, required=True, help="Task prompt to offload")
    p_off.add_argument("--exclude", action="append", default=[], help="Exclude node alias(es) (repeatable or comma-separated)")
    p_off.add_argument("--tags", type=str, default=None, help="Comma-separated required capability tags")
    p_off.add_argument("--mode", choices=["auto", "visible", "headless"], default="auto", help="Dispatch mode (default: auto)")
    p_off.add_argument("--model", type=str, default=None, help="Model override")
    p_off.add_argument("--effort", type=str, default=None, help="Reasoning effort (xhigh, high, medium, low)")
    p_off.add_argument("--force", action="store_true", help="Bypass <5%% quota hard floor")
    p_off.add_argument("--repo", type=str, default=None, help="Target repository root")
    p_off.add_argument("--snapshot", type=Path, default=None, help="Override fleet_nodes.json telemetry snapshot path")
    p_off.add_argument("--manifest", type=Path, default=None, help="Manifest path override")
    p_off.add_argument("--dry-run", action=argparse.BooleanOptionalAction, default=None, help="Preview without dispatching (default: true unless --execute/--send/--no-dry-run)")
    p_off.add_argument("--execute", "--send", dest="execute", action="store_true", help="Execute dispatch_task on the resolved target node")

    p_hv = fleet_sub.add_parser("harvest", help="Fetch cloud PR/branch/tarball into isolated worktree & run local Gate 2")
    p_hv.add_argument("target", type=str, help="PR number, branch name, job_id, or local diff/tarball path")
    p_hv.add_argument("--workspace", "-w", type=Path, default=None, help="Local coordinator git repository root")
    p_hv.add_argument("--remote", type=str, default="origin", help="Git remote name (default: origin)")
    p_hv.add_argument("--tarball", type=Path, default=None, help="Explicit Surface 4B tarball or patch file")
    p_hv.add_argument("--base-branch", type=str, default=None, help="Base branch for diff & merge instructions")
    p_hv.add_argument("--keep-worktree", action="store_true", help="Keep isolated harvest worktree after verification")
    p_hv.add_argument("--run-certify", action="store_true", help="Execute out-of-band agyis audit certify inside harvest worktree")
    p_hv.add_argument("--ledger-out", type=Path, default=None, help="Operator Ledger markdown path")

    p_sc = fleet_sub.add_parser("sidecar", help="Inspect or install disabled-by-default Desktop fleet schedule sidecar")
    p_sc.add_argument("sidecar_action", choices=["status", "install"], help="Sidecar action")
    p_sc.add_argument("--config-dir", type=Path, default=None, help="Override Antigravity config directory")
    p_sc.add_argument("--workspace", "-w", type=Path, default=None, help="Workspace path for sidecar prompt")
    p_sc.add_argument("--tz", type=str, default=None, help="IANA timezone override")
    p_sc.add_argument("--cron", type=str, default=None, help="5-field cron expression override")
    p_sc.add_argument("--overwrite", action="store_true", help="Overwrite existing sidecar.json")
    p_sc.add_argument("--dry-run", action="store_true", help="Preview without writing")
    p_cs = fleet_sub.add_parser("cloud-status", help="Inspect Ring 4A headless local discovery & Ring 4B jobs.db status")
    p_cs.add_argument("--repo", "--workspace", dest="repo", type=Path, default=None, help="Optional repo root for cleanroom gate check")
    p_cs.add_argument("--timeout", type=float, default=8.0, help="Discovery timeout in seconds (default: 8)")

    for p in (p_q, p_sg, p_ka, p_rec, p_rt, p_off, p_hv, p_sc, p_cs):
        p.add_argument("--json", action="store_true", help="Output JSON")


def register_fleet_parser(subparsers: argparse._SubParsersAction) -> None:
    """Register the top-level `agyis fleet` subparser and all Ring 3 / Ring 4 subcommands."""
    p_fleet = subparsers.add_parser(
        "fleet",
        help="Ring 3 local multi-device fleet & Ring 4 dual-surface cloud remote agents (v2.2)",
        description="Local ControlMaster SSH Fleet Engine & Dual-Surface Cloud Remote Agents",
    )
    fleet_sub = p_fleet.add_subparsers(dest="fleet_cmd", title="fleet commands")
    _register_core_fleet_subparsers(fleet_sub)
    _register_ops_fleet_subparsers(fleet_sub)
    _fleet_board.register_board_fleet_subparsers(fleet_sub)
    _fleet_nodes.register_node_fleet_subparsers(fleet_sub)


def _handle_steer_commands(sub: str, args: argparse.Namespace) -> int:
    as_json = bool(getattr(args, "json", False))
    if sub == "swarms":
        from harness.fleet.remote_steer import list_remote_subswarms

        res = list_remote_subswarms(
            args.node, cid=args.cid, active_only=bool(args.active_only), limit=int(args.limit),
            manifest_path=args.manifest, broker_file=args.broker_file, timeout=float(args.timeout),
        )
        if as_json or not res.get("ok"):
            return _emit_result(res, as_json=as_json, ok=bool(res.get("ok")))
        swarms = res.get("swarms") or []
        print(theme.badge("BRAND", f"Fleet Local Swarms on {res['node']}: {len(swarms)} found (via {res.get('transport', '-')})"))
        if not swarms:
            print("  " + theme.badge("INFO", "No matching local swarms discovered."))
            return 0
        rows: List[List[str]] = []
        for item in swarms:
            sid = str(item.get("swarm_id") or "-")
            title = str(item.get("title") or "-").strip()[:44]
            surf = str(item.get("surface") or "-")
            counts = f"{int(item.get('active_count') or 0)}/{int(item.get('total_count') or 0)}"
            head = f"#{int(item.get('head') or 0)}"
            updated = str(item.get("updated_at") or "-")[:19]
            rows.append([sid, title, surf, counts, head, updated])
        print(theme.format_table(["Swarm ID", "Title", "Surface", "Active", "Head", "Updated"], rows))
        return 0

    if sub == "threads":
        from harness.fleet.remote_steer import list_remote_threads

        res = list_remote_threads(
            args.node, query=args.query, limit=int(args.limit), surface=args.surface,
            include_archived=bool(args.include_archived), manifest_path=args.manifest,
            broker_file=args.broker_file, timeout=float(args.timeout),
        )
        if as_json or not res.get("ok"):
            return _emit_result(res, as_json=as_json, ok=bool(res.get("ok")))
        threads = res.get("threads") or []
        print(theme.badge("BRAND", f"Fleet Threads on {res['node']}: {len(threads)} found (via {res.get('transport', '-')})"))
        if not threads:
            print("  " + theme.badge("INFO", "No matching threads discovered."))
            return 0
        rows: List[List[str]] = []
        for item in threads:
            cid = str(item.get("conversation_id") or item.get("id") or "-")
            title = str(item.get("title") or "-").strip()[:48]
            surf = str(item.get("surface") or ",".join(item.get("surfaces") or []) or "-")
            state = str(item.get("run_state") or item.get("status") or "-").replace("RUN_STATE_", "")
            updated = str(item.get("last_modified_time") or "-")[:19]
            rows.append([cid, title, surf, state, updated])
        print(theme.format_table(["Conversation ID", "Title", "Surface", "State", "Updated"], rows))
        return 0

    from harness.fleet.remote_steer import send_to_remote_conversation

    arts = [a.strip() for a in args.artifacts.split(",") if a.strip()] if args.artifacts else None
    res = send_to_remote_conversation(
        args.node, args.target_cid, args.message, title=args.title, caller_cid=args.cid,
        from_project=args.from_project, to_project=args.to_project, role_hint=args.role,
        intent=args.intent, hop=int(args.hop), max_hops=int(args.max_hops), artifacts=arts,
        include_checkpoint=bool(args.include_checkpoint), dry_run=bool(args.dry_run),
        manifest_path=args.manifest, workspace_root=args.workspace,
        broker_file=args.broker_file, timeout=float(args.timeout),
    )
    if as_json or not res.get("ok"):
        return _emit_result(res, as_json=as_json, ok=bool(res.get("ok")))
    if res.get("dry_run"):
        print(theme.badge("INFO", f"Dry-run steer to {res['node']}:{res['target_cid']} (redactions={res.get('redaction_count', 0)})"))
        print(res.get("baton_prompt", ""))
        return 0
    job_id = str((res.get("job") or {}).get("job_id") or "n/a")
    print(theme.badge("PASS", f"Steered {res['node']}:{res['target_cid']} via {res.get('transport_used', '-')} (job={job_id}, redactions={res.get('redaction_count', 0)})"))
    if res.get("ledger_path"):
        print(f"  Ledger: {res['ledger_path']}")
    return 0


def _render_cloud_status(cloud_res: Dict[str, Any]) -> None:
    """Render concise human-readable Ring 4A/4B cloud status summary."""
    s4a = cloud_res.get("surface_4a") if isinstance(cloud_res.get("surface_4a"), dict) else {}
    s4b = cloud_res.get("surface_4b") if isinstance(cloud_res.get("surface_4b"), dict) else {}
    s4a_sessions = s4a.get("sessions") if isinstance(s4a.get("sessions"), list) else []
    s4a_badge = "PASS" if s4a.get("available") else "WARN"
    print(
        theme.badge(
            "BRAND",
            f"Ring 4 Cloud Status: 4A={len(s4a_sessions)} session(s) ({s4a.get('source', 'unknown')}) | "
            f"4B={int(s4b.get('active_count') or 0)}/{int(s4b.get('total_jobs') or 0)} active "
            f"({int(s4b.get('total_tokens_used') or 0):,} tok)",
        )
    )
    if s4a.get("note"):
        print(f"  {theme.badge(s4a_badge)} Surface 4A: {s4a['note']}")
    if s4a.get("warning"):
        print(f"  {theme.badge('WARN')} Surface 4A warning: {s4a['warning']}")
    for sess in s4a_sessions[:10]:
        print(f"    - [4A] {sess.get('id', '-')} ({sess.get('status', 'unknown')}): {sess.get('title', '-')}")
    for job in (s4b.get("jobs") or [])[:10]:
        print(
            f"    - [4B] {job.get('job_id', '-')} [{job.get('status', 'unknown')}] "
            f"{job.get('target', '-')} tokens={int(job.get('tokens_used') or 0)}"
            + (f" ({job.get('branch_or_pr')})" if job.get("branch_or_pr") else "")
        )
    cleanroom = cloud_res.get("cleanroom")
    if isinstance(cleanroom, dict):
        cr_badge = "PASS" if cleanroom.get("allowed") else "FAIL"
        print(
            f"  {theme.badge(cr_badge)} Cleanroom Gate: "
            f"{'ALLOWED' if cleanroom.get('allowed') else 'BLOCKED'} "
            f"({len(cleanroom.get('violations') or [])} violation(s), {cleanroom.get('checked_files_count', 0)} file(s))"
        )


def _handle_core_commands(sub: str, args: argparse.Namespace) -> int:
    as_json = bool(getattr(args, "json", False))
    if sub == "init":
        from harness.fleet.manifest import init_manifest

        path, manifest = init_manifest(
            manifest_path=args.manifest, anchor_alias=args.anchor, repo_roots=args.repo,
            node_specs=args.node, include_virtual=not args.no_virtual, overwrite=args.overwrite,
        )
        if not as_json:
            print(theme.badge("PASS", f"Initialized fleet manifest at {path} (mode 0600, {len(manifest.nodes)} node(s))."))
            return 0
        return _emit_result({"ok": True, "path": str(path), "mode": "0600", "manifest": manifest.to_dict()}, as_json=True, ok=True)

    if sub == "status":
        from harness.fleet.status import collect_fleet_status

        snap = collect_fleet_status(
            manifest_path=args.manifest, include_cloud=bool(args.cloud),
            timeout=float(args.timeout), write_snapshot=not bool(args.no_snapshot),
        )
        if as_json:
            return _emit_result(snap, as_json=True, ok=True)
        summary = snap["summary"]
        q_info = snap.get("quota") if isinstance(snap.get("quota"), dict) else {}
        q_parts: List[str] = []
        if isinstance(q_info.get("gemini_remaining_pct"), (int, float)):
            q_parts.append(f"gemini={q_info['gemini_remaining_pct']:.1f}%")
        if isinstance(q_info.get("third_party_remaining_pct"), (int, float)):
            q_parts.append(f"3p={q_info['third_party_remaining_pct']:.1f}%")
        q_suffix = f" [{' '.join(q_parts)}]" if q_parts else ""
        print(theme.badge("BRAND", f"Fleet Status: {summary['reachable_nodes']}/{summary['total_nodes']} physical reachable | quota={q_info.get('decision', 'unknown')}{q_suffix}"))
        for n in snap["nodes"]:
            badge = "PASS" if n.get("reachable") else "FAIL"
            detail = (
                f"load={n.get('cpu_load') or '-'} ram={n.get('ram_used_mb')}/{n.get('ram_total_mb')}MB rc={n.get('remote_control_daemon')} ls={n.get('active_ls_count', 0)}"
                if n.get("reachable") else str(n.get("error") or "unreachable")
            )
            print(f"  {theme.badge(badge)} {n['alias']} ({n.get('role', 'worker')}): {detail}")
        if args.cloud and isinstance(snap.get("cloud"), dict):
            _render_cloud_status(snap["cloud"])
        return 0

    if sub == "exec":
        from harness.fleet.dispatch import exec_on_node

        tokens: List[str] = list(getattr(args, "cmd", []) or [])
        if not tokens:
            return _emit_result({"ok": False, "error": "Missing command after --"}, as_json=as_json, ok=False)
        cmd_str = tokens[0] if len(tokens) == 1 else ""
        res = exec_on_node(
            args.node,
            cmd_str,
            command_tokens=tokens,
            manifest_path=args.manifest,
            timeout=int(args.timeout),
            login_shell=bool(args.login_shell),
        )
        if as_json:
            return _emit_result(res, as_json=True, ok=bool(res.get("ok")))
        if res.get("stdout"):
            sys.stdout.write(str(res["stdout"]))
        if res.get("stderr"):
            sys.stderr.write(str(res["stderr"]))
        if res.get("error") and not res.get("stderr"):
            sys.stderr.write(f"{res['error']}\n")
        return int(res.get("returncode", 0 if res.get("ok") else 1))

    if sub == "dispatch":
        from harness.fleet.dispatch import dispatch_task

        allowlist = [h.strip() for h in args.network_allowlist.split(",") if h.strip()] if args.network_allowlist else None
        res = dispatch_task(
            args.node, prompt=args.prompt, mode=args.mode, cloud=bool(args.cloud), model=args.model,
            effort=args.effort, force=bool(args.force), max_total_tokens=args.max_tokens,
            environment_id=args.environment_id, network_allowlist=allowlist, airgap=bool(args.airgap),
            json_schema=args.json_schema, repo_root=args.repo, manifest_path=args.manifest, dry_run=bool(args.dry_run),
        )
        return _emit_result(res, as_json=as_json, ok=bool(res.get("ok")))

    if sub == "fanout":
        from harness.fleet.dispatch import fanout_tasks

        nodes = [n.strip() for n in args.nodes.split(",") if n.strip()]
        res = fanout_tasks(
            nodes, args.tasks, wait=bool(args.wait), json_schema=args.json_schema, model=args.model,
            effort=args.effort, force=bool(args.force), ledger_out=args.ledger_out, manifest_path=args.manifest,
        )
        return _emit_result(res, as_json=as_json, ok=bool(res.get("ok")))

    if sub == "wait":
        from harness.fleet.dispatch import wait_for_jobs

        res = wait_for_jobs(args.target_id, timeout=float(args.timeout), poll_interval=float(args.poll_interval))
        return _emit_result(res, as_json=as_json, ok=bool(res.get("ok")))

    if sub == "handoff":
        from harness.fleet.dispatch import handoff_to_node

        arts = [a.strip() for a in args.artifacts.split(",") if a.strip()] if args.artifacts else None
        res = handoff_to_node(
            args.node, brief=args.brief, caller_cid=args.cid, role_hint=args.role, artifacts=arts,
            include_checkpoint=bool(args.include_checkpoint), mode=args.mode, force=bool(args.force),
            to_cid=args.to_cid, broker_file=args.broker_file, manifest_path=args.manifest,
            workspace_root=args.workspace,
        )
        return _emit_result(res, as_json=as_json, ok=bool(res.get("ok")))

    return 1


def _flatten_excludes(raw: Optional[Sequence[str]]) -> List[str]:
    out: List[str] = []
    for item in raw or ():
        for tok in str(item).split(","):
            clean = tok.strip()
            if clean:
                out.append(clean)
    return out


def _handle_route_command(args: argparse.Namespace, as_json: bool) -> int:
    from harness.fleet.ops import route_task
    from harness.fleet.workflow_router import is_unambiguous_workflow_query, plan_fleet_workflow

    excludes = _flatten_excludes(getattr(args, "exclude", None))
    if bool(getattr(args, "workflow", False)) or is_unambiguous_workflow_query(args.task_type):
        eff_offload = True if bool(getattr(args, "offload", False)) else (not bool(getattr(args, "prefer_local", False)))
        res = plan_fleet_workflow(
            args.task_type,
            offload=eff_offload,
            prefer_nested_swarm=not bool(getattr(args, "no_nested_swarm", False)),
            exclude_nodes=excludes,
            include_offline=bool(getattr(args, "include_offline", False)),
            manifest_path=args.manifest,
            snapshot_path=getattr(args, "snapshot", None),
        )
        if as_json or not res.get("ok"):
            return _emit_result(res, as_json=as_json, ok=bool(res.get("ok")))
        print(theme.badge("BRAND", f"Fleet Workflow {res['workflow']}: {res['title']} (anchor={res['anchor']}, live={res['live_telemetry_used']})"))
        rows = [
            [
                str(s["stage"]),
                str(s["role"]) + ("*" if s.get("nested_swarm") else ""),
                str(s["node"]),
                str(s["workspace"]),
                str(s["transport"]),
                "fallback" if s.get("same_node_fallback") else ("anchor-pin" if s.get("pinned_anchor") else ",".join(s.get("reasons", [])[:2])),
            ]
            for s in (res.get("stages") or [])
        ]
        print(theme.format_table(["Stage", "Role", "Node", "Workspace", "Transport", "Notes"], rows))
        return 0

    req_tags = [t.strip() for t in args.tags.split(",") if t.strip()] if args.tags else ()
    res = route_task(
        args.task_type,
        required_tags=req_tags,
        prefer_local=bool(args.prefer_local),
        offload=bool(getattr(args, "offload", False)),
        exclude_nodes=excludes,
        include_offline=bool(getattr(args, "include_offline", False)),
        transport=getattr(args, "transport", None),
        manifest_path=args.manifest,
        snapshot_path=getattr(args, "snapshot", None),
    )
    return _emit_result(res, as_json=as_json, ok=bool(res.get("ok")))


def _handle_offload_command(args: argparse.Namespace, as_json: bool) -> int:
    from harness.fleet.dispatch import dispatch_task
    from harness.fleet.ops import route_task

    excludes = _flatten_excludes(getattr(args, "exclude", None))
    req_tags = [t.strip() for t in args.tags.split(",") if t.strip()] if args.tags else ()
    raw_dry = getattr(args, "dry_run", None)
    effective_dry_run = True if raw_dry is True else (False if (raw_dry is False or bool(getattr(args, "execute", False))) else True)

    routing = route_task(
        args.task_type,
        required_tags=req_tags,
        exclude_nodes=excludes,
        offload=True,
        manifest_path=args.manifest,
        snapshot_path=getattr(args, "snapshot", None),
    )
    cands = routing.get("candidates") or []
    rec = routing.get("recommended")
    if isinstance(rec, dict) and str(rec.get("kind") or "").startswith("virtual:cloud"):
        chosen = rec
    else:
        chosen = next((c for c in cands if c.get("kind") == "physical"), None) or rec
    if not chosen:
        return _emit_result(
            {
                "ok": False,
                "dry_run": effective_dry_run,
                "task_type": args.task_type,
                "reasons": [],
                "routing": routing,
                "error": f"No online target available to offload task '{args.task_type}'.",
            },
            as_json=as_json, ok=False,
        )

    chosen_reasons = list(chosen.get("reasons") or (rec.get("reasons") if isinstance(rec, dict) else None) or [])

    if effective_dry_run:
        preview = {
            "ok": True,
            "dry_run": True,
            "offload": True,
            "task_type": args.task_type,
            "target": chosen["target"],
            "routed_node": chosen["target"],
            "kind": chosen["kind"],
            "surface": chosen["surface"],
            "mode": args.mode,
            "score": chosen["score"],
            "reasons": chosen_reasons,
            "routing_reasons": chosen_reasons,
            "prompt_preview": args.prompt[:200],
            "routing": routing,
            "hint": "Pass --execute (or --no-dry-run) to dispatch.",
        }
        return _emit_result(preview, as_json=as_json, ok=True)

    is_cloud_target = str(chosen.get("kind") or "").startswith("virtual:cloud") or str(chosen["target"]).startswith("cloud:")
    disp = dispatch_task(
        None if is_cloud_target else str(chosen["target"]),
        prompt=args.prompt,
        mode=None if is_cloud_target else args.mode,
        cloud=is_cloud_target,
        model=args.model,
        effort=args.effort,
        force=bool(args.force),
        repo_root=args.repo,
        manifest_path=args.manifest,
        dry_run=False,
    )
    disp.update({
        "offload": True,
        "task_type": args.task_type,
        "routed_node": chosen["target"],
        "reasons": chosen_reasons,
        "routing_reasons": chosen_reasons,
        "routing": routing,
    })
    return _emit_result(disp, as_json=as_json, ok=bool(disp.get("ok")))


def _handle_ops_commands(sub: str, args: argparse.Namespace) -> int:
    as_json = bool(getattr(args, "json", False))
    if sub == "quota":
        from harness.fleet.quota import evaluate_quota_gate

        gate = evaluate_quota_gate(
            pool_filter=args.pool,
            model=getattr(args, "model", None),
            requested_effort=args.effort,
            force=bool(args.force),
        )
        return _emit_result(gate.to_dict(), as_json=as_json, ok=gate.allowed)
    if sub == "sync-git":
        from harness.fleet.sync_git import sync_node_git

        res = sync_node_git(args.node, manifest_path=args.manifest, repo_root=args.repo, branch=args.branch, worktree=args.worktree, dry_run=bool(args.dry_run))
        return _emit_result(res, as_json=as_json, ok=bool(res.get("ok")))
    if sub == "keepawake":
        from harness.fleet.ops import keepawake_node

        res = keepawake_node(args.node, minutes=args.minutes, manifest_path=args.manifest, dry_run=bool(args.dry_run))
        return _emit_result(res, as_json=as_json, ok=bool(res.get("ok")))
    if sub == "recover":
        from harness.fleet.ops import recover_node

        res = recover_node(args.node, repo_root=args.repo, manifest_path=args.manifest)
        return _emit_result(res, as_json=as_json, ok=bool(res.get("ok")) and bool(res.get("healthy")))
    if sub == "route":
        return _handle_route_command(args, as_json)
    if sub == "offload":
        return _handle_offload_command(args, as_json)
    if sub == "harvest":
        from harness.fleet.harvest import harvest_cloud_artifact

        res = harvest_cloud_artifact(
            args.target, workspace_root=args.workspace, remote=args.remote, tarball=args.tarball,
            base_branch=args.base_branch, keep_worktree=bool(args.keep_worktree),
            run_certify=bool(args.run_certify), ledger_out=args.ledger_out,
        )
        return _emit_result(res, as_json=as_json, ok=bool(res.get("ok")))
    if sub == "cloud-status":
        from harness.fleet.cloud import get_cloud_status

        res = get_cloud_status(repo_root=args.repo, timeout=float(args.timeout))
        if as_json or not res.get("ok"):
            return _emit_result(res, as_json=as_json, ok=bool(res.get("ok")))
        _render_cloud_status(res)
        return 0
    if sub == "sidecar":
        from harness.fleet.ops import sidecar_install, sidecar_status

        if args.sidecar_action == "install":
            res = sidecar_install(
                config_dir=args.config_dir, workspace_root=args.workspace, tz=args.tz,
                cron=args.cron, overwrite=bool(args.overwrite), dry_run=bool(args.dry_run),
            )
            return _emit_result(res, as_json=as_json, ok=bool(res.get("ok")))
        res = sidecar_status(config_dir=args.config_dir)
        return _emit_result(res, as_json=as_json, ok=bool(res.get("ok")))
    return 1


def cmd_fleet(args: argparse.Namespace) -> int:
    """Dispatch `agyis fleet <subcommand>` with clean error reporting."""
    sub = getattr(args, "fleet_cmd", None)
    if not sub:
        sys.stderr.write(
            theme.badge(
                "FAIL",
                "Usage: agyis fleet <init|onboard|node|status|cloud-status|exec|dispatch|fanout|wait|handoff|send|threads|swarms|quota|sync-git|keepawake|recover|route|offload|harvest|sidecar|start|add|post|read|board-status|plan|land|kill|close|model|suspend|revive|wait-event>",
                stream=sys.stderr,
            )
            + "\n"
        )
        return 1
    try:
        if sub in {"onboard", "node"}:
            return _fleet_nodes.handle_fleet_node_command(sub, args)
        if sub in {"send", "threads", "swarms"}:
            return _handle_steer_commands(sub, args)
        if sub in {"init", "status", "exec", "dispatch", "fanout", "wait", "handoff"}:
            return _handle_core_commands(sub, args)
        if sub in _BOARD_WRITE_CMDS:
            sup_fn = _spawn_detached_stream_supervisor if _spawn_detached_stream_supervisor is not _ORIG_SPAWN_SUPERVISOR else None
            return _fleet_board.handle_board_write_commands(sub, args, spawn_supervisor=sup_fn)
        if sub in _BOARD_READ_LAND_CMDS:
            return _fleet_board.handle_board_read_land_commands(sub, args)
        return _handle_ops_commands(sub, args)
    except (FileExistsError, FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        return _emit_result({"ok": False, "error": str(exc)}, as_json=bool(getattr(args, "json", False)), ok=False)


__all__ = ["cmd_fleet", "register_fleet_parser"]

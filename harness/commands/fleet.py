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

from harness.utils import theme

_EXEC_VALUE_FLAGS = frozenset({"--manifest", "--timeout"})
_EXEC_BOOL_FLAGS = frozenset({"--login-shell", "--json"})
_EXEC_KNOWN_FLAGS = _EXEC_VALUE_FLAGS | _EXEC_BOOL_FLAGS | frozenset({"-h", "--help"})
_BOARD_WRITE_CMDS = frozenset({"start", "add", "post", "plan", "kill"})
_BOARD_READ_LAND_CMDS = frozenset({"read", "board-status", "land", "wait-event"})
_OPEN_BOARD_PILL = "[Open the Fleet UI](sidecar://agyis-harness/fleet_board/)"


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
    """Register init, status, exec, dispatch, fanout, wait, handoff subcommands."""
    p_init = fleet_sub.add_parser("init", help="Scaffold generic 0600 ~/.config/agyis/fleet.json manifest")
    p_init.add_argument("--manifest", type=Path, default=None, help="Manifest output path override")
    p_init.add_argument("--anchor", type=str, default=None, help="Local anchor node alias")
    p_init.add_argument("--node", action="append", default=[], help="Add node: alias=ssh_host[:role[:tag1,tag2]]")
    p_init.add_argument("--repo", action="append", default=[], help="Local repository root to track")
    p_init.add_argument("--no-virtual", action="store_true", help="Omit declarative virtual cloud/compute/storage targets")
    p_init.add_argument("--overwrite", action="store_true", help="Overwrite existing manifest")

    p_stat = fleet_sub.add_parser("status", help="Parallel ControlMaster SSH snapshot + quota & cloud status")
    p_stat.add_argument("--manifest", type=Path, default=None, help="Manifest path override")
    p_stat.add_argument("--cloud", action="store_true", help="Include Ring 4A/4B cloud status")
    p_stat.add_argument("--timeout", type=float, default=8.0, help="Per-node probe timeout in seconds (default: 8)")
    p_stat.add_argument("--no-snapshot", action="store_true", help="Do not write fleet_nodes.json cache")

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
    p_fan.add_argument("--ledger-out", type=Path, default=None, help="Write Anchor Operator Ledger markdown path")
    p_fan.add_argument("--manifest", type=Path, default=None, help="Manifest path override")

    p_wait = fleet_sub.add_parser("wait", help="Deterministic barrier wait over jobs.db for a job_id or group_id")
    p_wait.add_argument("target_id", type=str, help="Fleet job_id or parent_group_id")
    p_wait.add_argument("--timeout", type=float, default=300.0, help="Wait timeout in seconds")
    p_wait.add_argument("--poll-interval", type=float, default=1.0, help="Poll interval in seconds")

    p_ho = fleet_sub.add_parser("handoff", help="Stream D6-sanitized [CROSSTALK-V1] baton over SSH stdin and dispatch visible")
    p_ho.add_argument("node", type=str, help="Target Ring 3 node alias")
    p_ho.add_argument("--cid", type=str, default=None, help="Origin conversation ID")
    p_ho.add_argument("--brief", "-b", type=str, default="", help="Handoff brief text (optional when --cid attaches checkpoint)")
    p_ho.add_argument("--role", type=str, default=None, help="Optional specialist role hint")
    p_ho.add_argument("--artifacts", type=str, default=None, help="Comma-separated artifact pointers")
    p_ho.add_argument("--include-checkpoint", action="store_true", help="Attach latest local checkpoint excerpt")
    p_ho.add_argument("--mode", choices=["auto", "visible", "headless"], default="auto", help="Dispatch mode (default: auto)")
    p_ho.add_argument("--force", action="store_true", help="Bypass <5%% quota hard floor")
    p_ho.add_argument("--manifest", type=Path, default=None, help="Manifest path override")
    for p in (p_init, p_stat, p_exec, p_disp, p_fan, p_wait, p_ho):
        p.add_argument("--json", action="store_true", help="Output JSON")


def _register_ops_fleet_subparsers(fleet_sub: argparse._SubParsersAction) -> None:
    """Register quota, sync-git, keepawake, recover, route, harvest, sidecar subcommands."""
    p_q = fleet_sub.add_parser("quota", help="Poll $0-token agy usage --json and evaluate tiered quota gate")
    p_q.add_argument("--pool", type=str, default=None, help="Optional pool substring filter (e.g. gemini, 3p)")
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

    p_rt = fleet_sub.add_parser("route", help="Match task type across physical nodes and virtual cloud/compute/storage targets")
    p_rt.add_argument("task_type", type=str, help="Task profile (gpu, cuda, build, test, cloud, bulk-sync, interactive, ...)")
    p_rt.add_argument("--tags", type=str, default=None, help="Comma-separated required capability tags")
    p_rt.add_argument("--prefer-local", action="store_true", help="Prefer local anchor node when matched")
    p_rt.add_argument("--manifest", type=Path, default=None, help="Manifest path override")

    p_hv = fleet_sub.add_parser("harvest", help="Fetch cloud PR/branch/tarball into isolated worktree & run local Gate 2")
    p_hv.add_argument("target", type=str, help="PR number, branch name, job_id, or local diff/tarball path")
    p_hv.add_argument("--workspace", "-w", type=Path, default=None, help="Local Anchor git repository root")
    p_hv.add_argument("--remote", type=str, default="origin", help="Git remote name (default: origin)")
    p_hv.add_argument("--tarball", type=Path, default=None, help="Explicit Surface 4B tarball or patch file")
    p_hv.add_argument("--base-branch", type=str, default=None, help="Base branch for diff & merge instructions")
    p_hv.add_argument("--keep-worktree", action="store_true", help="Keep isolated harvest worktree after verification")
    p_hv.add_argument("--run-certify", action="store_true", help="Execute out-of-band agyis audit certify inside harvest worktree")
    p_hv.add_argument("--ledger-out", type=Path, default=None, help="Custom Anchor Operator Ledger output path")

    p_sc = fleet_sub.add_parser("sidecar", help="Inspect or install disabled-by-default Desktop fleet schedule sidecar")
    p_sc.add_argument("sidecar_action", choices=["status", "install"], help="Sidecar action")
    p_sc.add_argument("--config-dir", type=Path, default=None, help="Override Antigravity config directory")
    p_sc.add_argument("--workspace", "-w", type=Path, default=None, help="Workspace path for sidecar prompt")
    p_sc.add_argument("--tz", type=str, default=None, help="IANA timezone override")
    p_sc.add_argument("--cron", type=str, default=None, help="5-field cron expression override")
    p_sc.add_argument("--overwrite", action="store_true", help="Overwrite existing sidecar.json")
    p_sc.add_argument("--dry-run", action="store_true", help="Preview without writing")
    for p in (p_q, p_sg, p_ka, p_rec, p_rt, p_hv, p_sc):
        p.add_argument("--json", action="store_true", help="Output JSON")


def _register_board_fleet_subparsers(fleet_sub: argparse._SubParsersAction) -> None:
    """Register Fleet Board subcommands: start, add, post, read, board-status, plan, land, kill, wait-event."""
    p_st = fleet_sub.add_parser("start", help="Initialize a multi-device Fleet Board session")
    p_st.add_argument("--title", type=str, default="", help="Fleet session title")
    p_st.add_argument("--fleet-id", type=str, default=None, help="Explicit fleet_id override")
    p_st.add_argument("--cid", type=str, default="", help="Coordinator conversation ID")
    p_st.add_argument("--repo", type=Path, default=None, help="Anchor repository root")

    p_add = fleet_sub.add_parser("add", help="Register a worker on the Fleet Board and post its brief")
    p_add.add_argument("name", type=str, help="Worker roster name")
    p_add.add_argument("--node", type=str, default="local", help="Target node alias")
    p_add.add_argument("--host-label", type=str, default="", help="Display host label")
    p_add.add_argument("--role", type=str, default="worker", help="Member role (worker, verifier, monitor, coordinator)")
    p_add.add_argument("--transport", choices=["headless_stream", "visible", "cloud_4b", "local"], default="headless_stream")
    p_add.add_argument("--workspace", choices=["inherit", "share", "branch"], default="inherit")
    p_add.add_argument("--workspace-path", type=str, default="", help="Explicit worker worktree path")
    p_add.add_argument("--branch", type=str, default="", help="Explicit worker branch name")
    p_add.add_argument("--model", type=str, default="", help="Model name")
    p_add.add_argument("--effort", type=str, default="", help="Reasoning effort (xhigh, high, medium, low)")
    p_add.add_argument("--channel", action="append", default=[], help="Subscribe member to channel (repeatable)")
    p_add.add_argument("--brief", "-b", type=str, default="", help="Public assignment brief posted on the board")
    p_add.add_argument("--provision", action=argparse.BooleanOptionalAction, default=None, help="Provision LAN SSH remote worktree (default: on for --workspace share)")
    p_add.add_argument("--launch", action=argparse.BooleanOptionalAction, default=True, help="Launch worker transport after registration (default: on)")
    p_add.add_argument("--wait", action="store_true", help="Keep headless_stream worker in foreground until exit instead of detached supervisor")
    p_add.add_argument("--from-origin", action="store_true", help="Provision worktree from remote origin instead of LAN push")
    p_add.add_argument("--repo", type=Path, default=None, help="Anchor repository root")
    p_add.add_argument("--manifest", type=Path, default=None, help="Manifest path override")

    p_post = fleet_sub.add_parser("post", help="Post a message to the Fleet Board with @mention resolution")
    p_post.add_argument("text", type=str, help="Message body")
    p_post.add_argument("--agent", type=str, default=None, help="Posting agent name (defaults to $AGYIS_FLEET_WORKER or coordinator)")
    p_post.add_argument("--channel", type=str, default="main", help="Target channel (default: main)")
    p_post.add_argument("--kind", type=str, default=None, help="Message kind override")

    p_rd = fleet_sub.add_parser("read", help="Read Fleet Board messages or compact status table")
    p_rd.add_argument("--since", type=int, default=None, help="Read oldest messages strictly after seq (0 = start)")
    p_rd.add_argument("--seqs", type=str, default=None, help="Comma-separated exact sequence numbers")
    p_rd.add_argument("--channel", type=str, default=None, help="Filter to a single channel")
    p_rd.add_argument("--limit", type=int, default=50, help="Maximum messages to return (<=200)")
    p_rd.add_argument("--status", action="store_true", help="Return compact member roster table")

    p_bs = fleet_sub.add_parser("board-status", help="Show active Fleet Board roster, head seq, and UI pill")

    p_pl = fleet_sub.add_parser("plan", help="Get or update the Fleet Board plan.json payload")
    p_pl.add_argument("--plan", type=str, default=None, help="Inline JSON plan object")
    p_pl.add_argument("--file", type=Path, default=None, help="Path to JSON plan file")
    p_pl.add_argument("--title", type=str, default=None, help="Shorthand goal title")
    p_pl.add_argument("--line", type=str, default=None, help="Shorthand goal summary line")
    p_pl.add_argument("--json", nargs="?", const=True, default=False, help="Output JSON (optionally pass inline JSON plan object)")

    p_ld = fleet_sub.add_parser("land", help="Fetch remote worker branch over LAN SSH and run local Gate 2")
    p_ld.add_argument("worker", type=str, help="Worker roster name to land")
    p_ld.add_argument("--workspace", "-w", type=Path, default=None, help="Local Anchor git repository root")
    p_ld.add_argument("--remote", type=str, default="origin", help="Git remote for Ring 4 PR/branch sources")
    p_ld.add_argument("--tarball", type=Path, default=None, help="Explicit Surface 4B tarball or patch file")
    p_ld.add_argument("--base-branch", type=str, default=None, help="Base branch for diff & GPG merge commands")
    p_ld.add_argument("--keep-worktree", action="store_true", help="Keep isolated Anchor worktree")
    p_ld.add_argument("--run-certify", action="store_true", help="Run agyis audit certify inside isolated worktree")
    p_ld.add_argument("--skip-fetch", action="store_true", help="Use already-fetched refs/remotes/fleet/<id>/<worker>")
    p_ld.add_argument("--manifest", type=Path, default=None, help="Manifest path override")

    p_kl = fleet_sub.add_parser("kill", help="Permanently mark a fleet worker killed and optionally remove remote worktree")
    p_kl.add_argument("name", type=str, help="Worker roster name")
    p_kl.add_argument("--reason", type=str, default="", help="Kill reason recorded on roster")
    p_kl.add_argument("--cleanup-worktree", action="store_true", help="Remove remote .worktrees/fleet-<id>-<worker>")
    p_kl.add_argument("--repo", type=Path, default=None, help="Anchor repository root")
    p_kl.add_argument("--manifest", type=Path, default=None, help="Manifest path override")

    p_we = fleet_sub.add_parser("wait-event", help="Zero-token WAL SQLite watcher exiting immediately with NDJSON delta")
    p_we.add_argument("--since", type=int, default=0, help="Wake on matching messages strictly after seq")
    p_we.add_argument("--target", type=str, default="coordinator", help="Target member name to wake for")
    p_we.add_argument("--channel", type=str, default=None, help="Optional channel filter")
    p_we.add_argument("--any", dest="any_message", action="store_true", help="Wake on any new message")
    p_we.add_argument("--timeout", type=float, default=300.0, help="Wait timeout in seconds (default: 300)")
    p_we.add_argument("--poll-interval", type=float, default=0.5, help="SQLite WAL poll interval in seconds")

    for p in (p_add, p_post, p_rd, p_bs, p_pl, p_ld, p_kl, p_we):
        p.add_argument("--fleet", type=str, default=None, help="Target fleet_id (defaults to active fleet)")
    for p in (p_st, p_add, p_post, p_rd, p_bs, p_pl, p_ld, p_kl, p_we):
        p.add_argument("--db", type=Path, default=None, help="Override board.db path")
        if p is not p_pl:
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
    _register_board_fleet_subparsers(fleet_sub)


def _emit_result(data: Dict[str, Any], *, as_json: bool, ok: bool) -> int:
    if as_json:
        print(json.dumps(data, indent=2))
        return 0 if ok else 1
    if not ok:
        err = data.get("error") or data.get("reason") or "Fleet command failed."
        sys.stderr.write(theme.badge("FAIL", str(err), stream=sys.stderr) + "\n")
        return 1
    if "ledger_markdown" in data and data["ledger_markdown"]:
        print(data["ledger_markdown"].rstrip())
        return 0
    print(json.dumps(data, indent=2))
    return 0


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
        print(theme.badge("BRAND", f"Fleet Status: {summary['reachable_nodes']}/{summary['total_nodes']} physical reachable | quota={snap['quota']['decision']}"))
        for n in snap["nodes"]:
            badge = "PASS" if n.get("reachable") else "FAIL"
            detail = (
                f"load={n.get('cpu_load') or '-'} ram={n.get('ram_used_mb')}/{n.get('ram_total_mb')}MB rc={n.get('remote_control_daemon')} ls={n.get('active_ls_count', 0)}"
                if n.get("reachable") else str(n.get("error") or "unreachable")
            )
            print(f"  {theme.badge(badge)} {n['alias']} ({n.get('role', 'worker')}): {detail}")
        return 0

    if sub == "exec":
        from harness.fleet.dispatch import exec_on_node

        tokens: List[str] = list(getattr(args, "cmd", []) or [])
        if not tokens:
            return _emit_result({"ok": False, "error": "Missing command after --"}, as_json=as_json, ok=False)
        res = exec_on_node(args.node, " ".join(tokens), manifest_path=args.manifest, timeout=int(args.timeout), login_shell=bool(args.login_shell))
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
            include_checkpoint=bool(args.include_checkpoint), mode=args.mode, force=bool(args.force), manifest_path=args.manifest,
        )
        return _emit_result(res, as_json=as_json, ok=bool(res.get("ok")))

    return 1


def _handle_ops_commands(sub: str, args: argparse.Namespace) -> int:
    as_json = bool(getattr(args, "json", False))
    if sub == "quota":
        from harness.fleet.quota import evaluate_quota_gate

        gate = evaluate_quota_gate(pool_filter=args.pool, requested_effort=args.effort, force=bool(args.force))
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
        from harness.fleet.ops import route_task

        req_tags = [t.strip() for t in args.tags.split(",") if t.strip()] if args.tags else ()
        res = route_task(args.task_type, required_tags=req_tags, prefer_local=bool(args.prefer_local), manifest_path=args.manifest)
        return _emit_result(res, as_json=as_json, ok=bool(res.get("ok")))
    if sub == "harvest":
        from harness.fleet.harvest import harvest_cloud_artifact

        res = harvest_cloud_artifact(
            args.target, workspace_root=args.workspace, remote=args.remote, tarball=args.tarball,
            base_branch=args.base_branch, keep_worktree=bool(args.keep_worktree),
            run_certify=bool(args.run_certify), ledger_out=args.ledger_out,
        )
        return _emit_result(res, as_json=as_json, ok=bool(res.get("ok")))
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


def _spawn_detached_stream_supervisor(spec: Dict[str, Any]) -> Dict[str, Any]:
    """Launch detached supervisor owning worker pipes & ephemeral broker until exit (zero SIGPIPE/leaks)."""
    import select
    import subprocess
    import threading

    sup = subprocess.Popen(
        [sys.executable, "-m", "harness.fleet.board_driver"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        text=True, start_new_session=True, close_fds=True,
    )
    assert sup.stdin is not None and sup.stdout is not None
    try:
        sup.stdin.write(json.dumps(spec, separators=(",", ":")) + "\n")
        sup.stdin.flush()
    finally:
        sup.stdin.close()
    raw = ""
    try:
        ready, _, _ = select.select([sup.stdout.fileno()], [], [], 15.0)
        if ready:
            raw = sup.stdout.readline().strip()
    finally:
        sup.stdout.close()
    if not raw:
        rc = sup.poll()
        if rc is None:
            try:
                sup.terminate()
                sup.wait(timeout=2.0)
            except Exception:  # noqa: BLE001
                pass
        return {"ok": False, "transport": "headless_stream", "error": f"Detached worker supervisor failed before readiness (rc={rc})"}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        return {"ok": False, "transport": "headless_stream", "error": f"Invalid supervisor readiness JSON: {exc}"}
    if not isinstance(parsed, dict):
        return {"ok": False, "transport": "headless_stream", "error": "Unexpected supervisor readiness payload"}
    if not parsed.get("ok"):
        try:
            sup.wait(timeout=2.0)
        except Exception:  # noqa: BLE001
            pass
    else:
        threading.Thread(target=sup.wait, name=f"agyis-sup-reap-{sup.pid}", daemon=True).start()
    return parsed


def _launch_cli_worker(
    db: Any, fid: str, args: argparse.Namespace, *, anchor_repo: Path, wt_path: str, branch: str, brief_text: str
) -> Dict[str, Any]:
    effort = (getattr(args, "effort", "") or "").strip()
    if args.transport == "headless_stream" and not bool(getattr(args, "wait", False)):
        return _spawn_detached_stream_supervisor({
            "db_path": str(db.db_path), "fleet_id": fid, "worker_name": args.name, "node": args.node,
            "brief": brief_text, "workspace_path": wt_path, "branch_name": branch,
            "model": args.model, "effort": effort, "manifest_path": str(args.manifest) if args.manifest else "",
        })
    from harness.fleet.board_driver import FleetBoardDriver, dispatch_visible_worker

    driver = FleetBoardDriver(db, anchor_port=None, auto_start_broker=(args.transport == "headless_stream"))
    try:
        if args.transport == "headless_stream":
            handle = driver.spawn_headless_stream_worker(
                fid, args.name, args.node, brief=brief_text, workspace_path=wt_path,
                branch_name=branch, model=args.model, effort=effort, manifest_path=args.manifest,
            )
            if handle.proc is not None and hasattr(handle.proc, "wait"):
                handle.proc.wait()
            for t in (handle._stdout_thread, handle._stderr_thread):
                if t is not None and t.is_alive():
                    t.join(timeout=2.0)
            return {"ok": True, "transport": "headless_stream", "handle": handle.to_summary()}
        if args.transport == "visible":
            v_res = dispatch_visible_worker(
                db, fid, args.name, args.node, brief_text or f"Work on {args.name}",
                model=args.model or None, effort=effort or None, workspace_path=wt_path,
                branch_name=branch, manifest_path=args.manifest, registry=driver.registry,
            )
            return {
                "ok": bool(v_res.get("ok")), "transport": "visible",
                "remote_conversation_id": v_res.get("remote_conversation_id", ""),
                "job_id": v_res.get("job_id", ""), "error": v_res.get("error"),
            }
        from harness.fleet.cloud import dispatch_cloud_4b

        c_res = dispatch_cloud_4b(brief_text or f"Work on {args.name}", repo_root=anchor_repo, model=args.model or None)
        return {"ok": bool(c_res.get("ok")), "transport": "cloud_4b", "job": c_res.get("job"), "error": c_res.get("error") or c_res.get("reason")}
    except (OSError, RuntimeError, ValueError) as exc:
        return {"ok": False, "transport": args.transport, "error": str(exc)}
    finally:
        driver.close()


def _cmd_board_add_or_kill(db: Any, fid: str, fleet: Dict[str, Any], sub: str, args: argparse.Namespace) -> int:
    as_json = bool(getattr(args, "json", False))
    anchor_repo = args.repo or (Path(fleet["repo_root"]) if fleet.get("repo_root") else Path.cwd())
    if sub == "add":
        branch = args.branch.strip() or (f"fleet/{fid}/{args.name}" if args.workspace == "share" else "")
        wt_path = args.workspace_path.strip()
        prov_res: Optional[Dict[str, Any]] = None
        should_provision = (args.workspace == "share") if args.provision is None else bool(args.provision)
        if should_provision and args.workspace == "share":
            from harness.fleet.sync_git import provision_remote_worktree

            prov_res = provision_remote_worktree(
                args.node, anchor_repo, fid, args.name, from_origin=bool(args.from_origin), manifest_path=args.manifest
            )
            if not prov_res.get("ok"):
                return _emit_result(prov_res, as_json=as_json, ok=False)
            wt_path = str(prov_res.get("worktree_path") or wt_path)
            branch = str(prov_res.get("branch_name") or branch)
        member = db.upsert_member(
            fid, args.name, node_alias=args.node, host_label=args.host_label or args.node, role=args.role,
            transport=args.transport, workspace_mode=args.workspace, workspace_path=wt_path, branch_name=branch,
            model=args.model, state="waiting", local=args.transport == "local" or args.node in {"local", "localhost"},
            channels=args.channel or None,
        )
        brief_post = None
        if args.brief and args.brief.strip():
            body = args.brief.strip()
            if not body.lower().startswith(f"@{args.name.lower()}"):
                body = f"@{args.name} {body}"
            brief_post = db.post_message(fid, "coordinator", body, kind="brief")
        launch_res: Optional[Dict[str, Any]] = None
        if bool(args.launch) and args.transport in {"headless_stream", "visible", "cloud_4b"}:
            launch_text = brief_post["text"] if brief_post else (args.brief.strip() if args.brief else "")
            launch_res = _launch_cli_worker(db, fid, args, anchor_repo=anchor_repo, wt_path=wt_path, branch=branch, brief_text=launch_text)
            if not launch_res.get("ok"):
                err_txt = str(launch_res.get("error") or "Worker launch failed")
                db.update_member_activity(fid, args.name, state="failed", activity=f"launch failed: {err_txt[:200]}", metadata_patch={"last_error": err_txt[:300]})
                member = db.get_member(fid, args.name) or member
                return _emit_result(
                    {"ok": False, "fleet_id": fid, "member": member, "brief_post": brief_post, "provision": prov_res, "launch": launch_res, "error": err_txt},
                    as_json=as_json, ok=False,
                )
            member = db.get_member(fid, args.name) or member
        return _emit_result({"ok": True, "fleet_id": fid, "member": member, "brief_post": brief_post, "provision": prov_res, "launch": launch_res}, as_json=as_json, ok=True)

    member = db.get_member(fid, args.name)
    if member is None:
        return _emit_result({"ok": False, "error": f"Unknown fleet member {args.name!r}"}, as_json=as_json, ok=False)
    cleanup_res = None
    if args.cleanup_worktree and member.get("workspace_mode") == "share":
        from harness.fleet.sync_git import cleanup_remote_worktree

        cleanup_res = cleanup_remote_worktree(str(member.get("node_alias") or "local"), anchor_repo, fid, args.name, manifest_path=args.manifest)
    killed = db.mark_member_killed(fid, args.name, reason=args.reason)
    if fleet.get("repo_root") and Path(str(fleet["repo_root"])).is_dir():
        db.write_fleet_ledger(fid, fleet["repo_root"])
    return _emit_result({"ok": True, "fleet_id": fid, "member": killed, "cleanup": cleanup_res}, as_json=as_json, ok=True)


def _handle_board_write_commands(sub: str, args: argparse.Namespace) -> int:
    as_json = bool(getattr(args, "json", False))
    if sub == "post" and args.db is None:
        from harness.fleet.board_client import remote_board_post, resolve_remote_board_env

        remote_env = resolve_remote_board_env()
        if remote_env is not None:
            eff_agent = (args.agent or remote_env["worker"] or "worker").strip() or "worker"
            res = remote_board_post(
                remote_env["board_url"], remote_env["token"],
                fleet_id=(args.fleet or remote_env["fleet_id"]).strip(),
                agent=eff_agent, text=args.text, channel=args.channel, kind=args.kind,
            )
            return _emit_result(res, as_json=as_json, ok=bool(res.get("ok")))

    from harness.fleet.board_db import FleetBoardDB
    from harness.utils.git import find_git_root

    db = FleetBoardDB(args.db)
    if sub == "start":
        ws = find_git_root(args.repo) if args.repo else find_git_root(Path.cwd())
        repo_str = str(args.repo.resolve()) if args.repo else (str(ws) if ws else "")
        fleet = db.create_fleet(title=args.title, fleet_id=args.fleet_id, coordinator_cid=args.cid, repo_root=repo_str)
        db.upsert_member(
            fleet["fleet_id"], "coordinator", node_alias="anchor", host_label="anchor", role="coordinator",
            transport="local", workspace_mode="inherit", workspace_path=repo_str, state="working",
            local=True, conversation_id=args.cid, channels=["*"],
        )
        ledger = str(db.write_fleet_ledger(fleet["fleet_id"], repo_str)) if repo_str and Path(repo_str).is_dir() else ""
        return _emit_result({"ok": True, "fleet": fleet, "fleet_ledger_path": ledger, "open_board": _OPEN_BOARD_PILL}, as_json=as_json, ok=True)

    fid = db.resolve_active_fleet_id(args.fleet)
    if not fid or db.get_fleet(fid) is None:
        return _emit_result({"ok": False, "error": f"Active fleet not found: {args.fleet or '(none)'}"}, as_json=as_json, ok=False)
    fleet = db.get_fleet(fid) or {}

    if sub in {"add", "kill"}:
        return _cmd_board_add_or_kill(db, fid, fleet, sub, args)
    if sub == "post":
        eff_agent = (args.agent or "coordinator").strip() or "coordinator"
        msg = db.post_message(fid, eff_agent, args.text, channel=args.channel, kind=args.kind)
        if msg.get("is_done") and fleet.get("repo_root") and Path(str(fleet["repo_root"])).is_dir():
            db.write_fleet_ledger(fid, fleet["repo_root"])
        return _emit_result({"ok": True, "fleet_id": fid, "message": msg, "wake_targets": msg.get("wake_targets", [])}, as_json=as_json, ok=True)
    if sub == "plan":
        inline_json_plan = args.json if isinstance(args.json, str) and args.json.strip() else None
        if args.file or args.plan or inline_json_plan or args.title is not None or args.line is not None:
            if args.file:
                plan_dict = json.loads(Path(args.file).read_text(encoding="utf-8"))
            elif args.plan:
                plan_dict = json.loads(args.plan)
            elif inline_json_plan:
                plan_dict = json.loads(inline_json_plan)
            else:
                plan_dict = db.get_plan(fid) or {}
                goal = dict(plan_dict.get("goal")) if isinstance(plan_dict.get("goal"), dict) else {}
                if args.title is not None:
                    goal["title"] = args.title
                if args.line is not None:
                    goal["line"] = args.line
                plan_dict["goal"] = goal
            saved = db.set_plan(fid, plan_dict)
            if fleet.get("repo_root") and Path(str(fleet["repo_root"])).is_dir():
                db.write_fleet_ledger(fid, fleet["repo_root"])
            return _emit_result({"ok": True, **saved}, as_json=as_json, ok=True)
        return _emit_result({"ok": True, "fleet_id": fid, "plan": db.get_plan(fid)}, as_json=as_json, ok=True)
    return 1


def _handle_board_read_land_commands(sub: str, args: argparse.Namespace) -> int:
    as_json = bool(getattr(args, "json", False))
    if sub == "read" and args.db is None:
        from harness.fleet.board_client import remote_board_read, resolve_remote_board_env

        remote_env = resolve_remote_board_env()
        if remote_env is not None:
            seqs = [int(x.strip()) for x in args.seqs.split(",") if x.strip()] if args.seqs else None
            res = remote_board_read(
                remote_env["board_url"], remote_env["token"],
                fleet_id=(args.fleet or remote_env["fleet_id"]).strip(),
                since=args.since, seqs=seqs, channel=args.channel, limit=int(args.limit), status=bool(args.status),
            )
            if args.status and not as_json and res.get("ok") and res.get("markdown"):
                print(res["markdown"])
                return 0
            return _emit_result(res, as_json=as_json, ok=bool(res.get("ok")))

    from harness.fleet.board_db import FleetBoardDB, wait_for_board_event

    db = FleetBoardDB(args.db)
    fid = db.resolve_active_fleet_id(args.fleet)
    if not fid or db.get_fleet(fid) is None:
        return _emit_result({"ok": False, "error": f"Active fleet not found: {args.fleet or '(none)'}"}, as_json=as_json, ok=False)

    if sub == "read":
        if args.status:
            table = db.read_status_table(fid)
            if not as_json:
                print(table["markdown"])
                return 0
            return _emit_result({"ok": True, **table}, as_json=True, ok=True)
        seqs = [int(x.strip()) for x in args.seqs.split(",") if x.strip()] if args.seqs else None
        msgs = db.read_messages(fid, since=args.since, seqs=seqs, channel=args.channel, limit=int(args.limit))
        return _emit_result({"ok": True, "fleet_id": fid, "messages": msgs}, as_json=as_json, ok=True)

    if sub == "board-status":
        table = db.read_status_table(fid)
        if not as_json:
            print(table["markdown"])
            print(_OPEN_BOARD_PILL)
            return 0
        return _emit_result({"ok": True, "open_board": _OPEN_BOARD_PILL, **table}, as_json=True, ok=True)

    if sub == "land":
        from harness.fleet.harvest import land_fleet_worker

        res = land_fleet_worker(
            db, fid, args.worker, repo_root=args.workspace, run_certify=bool(args.run_certify),
            manifest_path=args.manifest, tarball=args.tarball, remote=args.remote,
            base_branch=args.base_branch, keep_worktree=bool(args.keep_worktree), skip_fetch=bool(args.skip_fetch),
        )
        return _emit_result(res, as_json=as_json, ok=bool(res.get("ok")))

    if sub == "wait-event":
        res = wait_for_board_event(
            db, fid, since=int(args.since), target=args.target, channel=args.channel,
            any_message=bool(args.any_message), timeout=float(args.timeout), poll_interval=float(args.poll_interval),
        )
        if res.get("ok"):
            for ev in res.get("events", []):
                line_obj = {
                    "event": "message", "fleet_id": fid, "seq": ev["seq"], "agent": ev["agent"],
                    "channel": ev["channel"], "kind": ev["kind"], "text": ev["text"],
                    "wake_targets": ev.get("wake_targets", []), "created_at": ev["created_at"],
                }
                print(json.dumps(line_obj, separators=(",", ":")))
            return 0
        print(json.dumps({"event": "timeout", "fleet_id": fid, "since": int(args.since), "head_seq": res.get("head_seq", 0)}, separators=(",", ":")))
        return 1

    return 1


def cmd_fleet(args: argparse.Namespace) -> int:
    """Dispatch `agyis fleet <subcommand>` with clean error reporting."""
    sub = getattr(args, "fleet_cmd", None)
    if not sub:
        sys.stderr.write(
            theme.badge(
                "FAIL",
                "Usage: agyis fleet <init|status|exec|dispatch|fanout|wait|handoff|quota|sync-git|keepawake|recover|route|harvest|sidecar|start|add|post|read|board-status|plan|land|kill|wait-event>",
                stream=sys.stderr,
            )
            + "\n"
        )
        return 1
    try:
        if sub in {"init", "status", "exec", "dispatch", "fanout", "wait", "handoff"}:
            return _handle_core_commands(sub, args)
        if sub in _BOARD_WRITE_CMDS:
            return _handle_board_write_commands(sub, args)
        if sub in _BOARD_READ_LAND_CMDS:
            return _handle_board_read_land_commands(sub, args)
        return _handle_ops_commands(sub, args)
    except (FileExistsError, FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        return _emit_result({"ok": False, "error": str(exc)}, as_json=bool(getattr(args, "json", False)), ok=False)


__all__ = ["cmd_fleet", "register_fleet_parser"]

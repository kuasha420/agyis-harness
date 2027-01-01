# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""CLI Subparser Registration & Handlers for `agyis fleet` Board subcommands."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from harness.utils import theme
from harness.utils.paths import safe_cwd

BOARD_WRITE_CMDS = frozenset({"start", "add", "post", "plan", "kill", "close", "model", "suspend", "revive"})
BOARD_READ_LAND_CMDS = frozenset({"read", "board-status", "land", "wait-event"})
OPEN_BOARD_PILL = "[Open the Fleet UI](sidecar://agyis-harness/fleet_board/)"
SupervisorSpawner = Callable[[Dict[str, Any]], Dict[str, Any]]


def emit_fleet_result(data: Dict[str, Any], *, as_json: bool, ok: bool) -> int:
    """Emit structured JSON or concise human-readable fleet command output."""
    if as_json:
        print(json.dumps(data, indent=2))
        return 0 if ok else 1
    if not ok:
        err = data.get("error") or data.get("reason") or "Fleet command failed."
        sys.stderr.write(theme.badge("FAIL", str(err), stream=sys.stderr) + "\n")
        return 1
    if data.get("ledger_markdown"):
        print(str(data["ledger_markdown"]).rstrip())
        return 0
    print(json.dumps(data, indent=2))
    return 0


def _extract_fleet_flag_value(tokens: Sequence[str]) -> Tuple[bool, str]:
    """Return `(found, value)` if `--fleet` or `--fleet-id` appears in `tokens`."""
    for idx, tok in enumerate(tokens):
        if tok in {"--fleet", "--fleet-id"}:
            nxt = tokens[idx + 1] if idx + 1 < len(tokens) and not tokens[idx + 1].startswith("-") else ""
            return True, nxt.strip()
        if tok.startswith("--fleet="):
            return True, tok.split("=", 1)[1].strip()
        if tok.startswith("--fleet-id="):
            return True, tok.split("=", 1)[1].strip()
    return False, ""


def bind_non_board_fleet_hint(
    parser: argparse.ArgumentParser,
    *,
    suggested_cmd: str = "agyis fleet board-status",
) -> None:
    """Emit a crisp recovery hint and exit 2 if `--fleet`/`--fleet-id` is passed to a non-board subcommand."""
    orig_parse_known_args = parser.parse_known_args

    def _parse_known_args(
        args: Optional[Sequence[str]] = None,
        namespace: Optional[argparse.Namespace] = None,
    ) -> Tuple[argparse.Namespace, List[str]]:
        ns, extras = orig_parse_known_args(args, namespace)
        found, fleet_val = _extract_fleet_flag_value(extras)
        if found:
            suggestion = f"{suggested_cmd} --fleet {fleet_val}" if fleet_val else suggested_cmd
            msg = f"unrecognized arguments: {' '.join(extras)}\nHint: '--fleet' targets a Fleet Board session. Did you mean: {suggestion}?"
            parser.error(msg)
        return ns, extras

    parser.parse_known_args = _parse_known_args  # type: ignore[method-assign]


def _add_opts(parser: argparse.ArgumentParser, specs: tuple[tuple[str, Dict[str, Any]], ...]) -> None:
    for flag, kw in specs:
        parser.add_argument(flag, **kw)


def register_board_fleet_subparsers(fleet_sub: argparse._SubParsersAction) -> None:
    """Register Fleet Board subcommands: start, add, post, read, board-status, plan, land, kill, close, model, suspend, revive, wait-event."""
    p_st = fleet_sub.add_parser("start", help="Initialize a multi-device Fleet Board session")
    _add_opts(p_st, (("--title", {"type": str, "default": ""}), ("--cid", {"type": str, "default": ""}), ("--repo", {"type": Path, "default": None})))
    p_st.add_argument("--fleet-id", "--fleet", dest="fleet_id", type=str, default=None, help="Explicit fleet_id to create or update")

    p_add = fleet_sub.add_parser("add", help="Register a worker on the Fleet Board and post its brief")
    p_add.add_argument("name", type=str, help="Worker roster name")
    p_add.add_argument("--brief", "-b", type=str, default="", help="Public assignment brief posted on the board")
    _add_opts(p_add, (
        ("--node", {"type": str, "default": "local"}), ("--task-type", {"type": str, "default": "", "help": "Task capability profile when --node auto is used"}),
        ("--exclude", {"action": "append", "default": [], "help": "Exclude node alias(es) when --node auto is used"}),
        ("--snapshot", {"type": Path, "default": None, "help": "Override fleet_nodes.json snapshot path for --node auto"}),
        ("--host-label", {"type": str, "default": ""}), ("--role", {"type": str, "default": "worker"}),
        ("--nested-swarm", {"action": "store_true", "help": "Prefix Turn-1 prompt with /swarm and watch nested sub-swarm"}),
        ("--transport", {"choices": ["headless_stream", "visible", "cloud_4b", "local"], "default": "headless_stream"}),
        ("--workspace", {"choices": ["inherit", "share", "branch"], "default": "inherit"}),
        ("--workspace-path", {"type": str, "default": ""}), ("--branch", {"type": str, "default": ""}), ("--model", {"type": str, "default": ""}),
        ("--effort", {"type": str, "default": ""}), ("--channel", {"action": "append", "default": []}),
        ("--provision", {"action": argparse.BooleanOptionalAction, "default": None}), ("--launch", {"action": argparse.BooleanOptionalAction, "default": True}),
        ("--wait", {"action": "store_true"}), ("--from-origin", {"action": "store_true"}),
        ("--repo", {"type": Path, "default": None}), ("--manifest", {"type": Path, "default": None}),
    ))

    p_post = fleet_sub.add_parser("post", help="Post a message to the Fleet Board with @mention resolution")
    p_post.add_argument("text", type=str, help="Message body")
    _add_opts(p_post, (("--agent", {"type": str, "default": None}), ("--channel", {"type": str, "default": "main"}), ("--kind", {"type": str, "default": None})))

    p_rd = fleet_sub.add_parser("read", help="Read Fleet Board messages or compact status table")
    _add_opts(p_rd, (
        ("--since", {"type": int, "default": None}), ("--seqs", {"type": str, "default": None}),
        ("--channel", {"type": str, "default": None}), ("--limit", {"type": int, "default": 50}),
        ("--status", {"action": "store_true"}),
        ("--agent", {"type": str, "default": None, "help": "Reader roster name for cursor tracking (defaults to AGYIS_FLEET_WORKER)"}),
    ))

    p_bs = fleet_sub.add_parser("board-status", help="Show active Fleet Board roster, head seq, and UI pill")

    p_pl = fleet_sub.add_parser("plan", help="Get or update the Fleet Board plan.json payload")
    _add_opts(p_pl, (("--plan", {"type": str, "default": None}), ("--file", {"type": Path, "default": None}), ("--title", {"type": str, "default": None}), ("--line", {"type": str, "default": None}), ("--json", {"nargs": "?", "const": True, "default": False})))

    p_ld = fleet_sub.add_parser("land", help="Fetch remote worker branch over LAN SSH and run local Gate 2")
    p_ld.add_argument("worker", type=str, help="Worker roster name to land")
    p_ld.add_argument("--workspace", "-w", type=Path, default=None)
    _add_opts(p_ld, (
        ("--remote", {"type": str, "default": "origin"}), ("--tarball", {"type": Path, "default": None}), ("--base-branch", {"type": str, "default": None}),
        ("--keep-worktree", {"action": "store_true"}), ("--run-certify", {"action": "store_true"}), ("--skip-fetch", {"action": "store_true"}), ("--manifest", {"type": Path, "default": None}),
    ))

    p_kl = fleet_sub.add_parser("kill", help="Permanently mark a fleet worker killed and optionally remove remote worktree")
    p_kl.add_argument("name", type=str, help="Worker roster name")
    _add_opts(p_kl, (("--reason", {"type": str, "default": ""}), ("--cleanup-worktree", {"action": "store_true"}), ("--repo", {"type": Path, "default": None}), ("--manifest", {"type": Path, "default": None})))

    p_cl = fleet_sub.add_parser("close", help="Close an active or abandoned Fleet Board session cleanly")
    p_cl.add_argument("fleet_id", nargs="?", default=None, help="Target fleet_id (defaults to --fleet or active fleet)")
    _add_opts(p_cl, (("--reason", {"type": str, "default": "", "help": "Optional closeout reason"}), ("--no-post", {"action": "store_true", "help": "Skip appending a [done] closeout message"})))

    p_md = fleet_sub.add_parser("model", help="Switch a worker, shard prefix, or 'all' to another model/effort")
    p_md.add_argument("name", type=str, help="Worker name, shard prefix, or 'all'")
    _add_opts(p_md, (
        ("--model", {"type": str, "required": True, "help": "Target model identifier"}),
        ("--effort", {"choices": ["xhigh", "high", "medium", "low"], "default": "", "help": "Optional reasoning effort"}),
        ("--reason", {"type": str, "default": "", "help": "Audit reason for switching model"}),
        ("--force", {"action": "store_true", "help": "Bypass D8 quota hard floor"}),
    ))

    p_su = fleet_sub.add_parser("suspend", help="Suspend a live fleet worker without killing its worktree")
    p_su.add_argument("name", type=str, help="Worker roster name")
    _add_opts(p_su, (("--reason", {"type": str, "default": "idle_suspend", "help": "Audit reason for suspending worker"}),))

    p_rv = fleet_sub.add_parser("revive", help="Revive a stopped or suspended fleet worker")
    p_rv.add_argument("name", type=str, help="Worker roster name")
    _add_opts(p_rv, (
        ("--message", {"type": str, "default": "", "help": "Optional prompt/message delivered on revive"}),
        ("--model", {"type": str, "default": "", "help": "Optional model override on revive"}),
        ("--effort", {"choices": ["xhigh", "high", "medium", "low"], "default": "", "help": "Optional reasoning effort on revive"}),
    ))

    p_we = fleet_sub.add_parser("wait-event", help="Zero-token WAL SQLite watcher exiting immediately with NDJSON delta")
    _add_opts(p_we, (
        ("--since", {"type": int, "default": 0}),
        ("--target", {"type": str, "default": "coordinator"}),
        ("--channel", {"type": str, "default": None}),
        ("--any", {"dest": "any_message", "action": "store_true"}),
        ("--timeout", {"type": float, "default": 300.0}),
        ("--poll-interval", {"type": float, "default": 0.15}),
        ("--register-lease", {"dest": "register_lease", "action": "store_true", "default": None, "help": "Register coordinator_waiters lease (default: enabled for coordinator)"}),
        ("--no-lease", {"dest": "register_lease", "action": "store_false", "help": "Opt out of coordinator_waiters lease registration"}),
        ("--coalesce-urgent", {"type": float, "default": 0.35, "help": "Coalesce window in seconds for [done]/[stall]/[blocker] events (0.0 disables)"}),
        ("--coalesce-normal", {"type": float, "default": 1.5, "help": "Coalesce window in seconds for normal wakeable events (0.0 disables)"}),
    ))

    for p in (p_add, p_post, p_rd, p_bs, p_pl, p_ld, p_kl, p_cl, p_md, p_su, p_rv, p_we):
        p.add_argument("--fleet", "--fleet-id", dest="fleet", type=str, default=None, help="Target fleet_id (defaults to active fleet)")
    for p in (p_st, p_add, p_post, p_rd, p_bs, p_pl, p_ld, p_kl, p_cl, p_md, p_su, p_rv, p_we):
        p.add_argument("--db", type=Path, default=None, help="Override board.db path")
        if p is not p_pl:
            p.add_argument("--json", action="store_true", help="Output JSON")


_SUPERVISOR_READY_TIMEOUT_SEC = 15.0


def _spawn_detached_stream_supervisor(spec: Dict[str, Any]) -> Dict[str, Any]:
    """Launch detached supervisor owning worker pipes & ephemeral broker until exit."""
    import select
    import subprocess
    import threading

    from harness.utils.pythonpath import with_harness_pythonpath

    sup = subprocess.Popen(
        [sys.executable, "-m", "harness.fleet.board_driver"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        text=True, start_new_session=True, close_fds=True,
        env=with_harness_pythonpath(),
    )
    assert sup.stdin is not None and sup.stdout is not None
    try:
        sup.stdin.write(json.dumps(spec, separators=(",", ":")) + "\n")
        sup.stdin.flush()
    finally:
        sup.stdin.close()
    raw = ""
    pre_term_rc: Optional[int] = None
    reader_thread: Optional[threading.Thread] = None
    timeout_sec = _SUPERVISOR_READY_TIMEOUT_SEC
    try:
        if sys.platform == "win32":
            import queue

            q: "queue.Queue[str]" = queue.Queue(maxsize=1)

            def _read_ready() -> None:
                try:
                    q.put(sup.stdout.readline().strip())  # type: ignore[union-attr]
                except (OSError, ValueError):
                    q.put("")

            reader_thread = threading.Thread(
                target=_read_ready,
                name=f"agyis-sup-ready-{sup.pid}",
                daemon=True,
            )
            reader_thread.start()
            try:
                raw = q.get(timeout=timeout_sec)
            except queue.Empty:
                raw = ""
        else:
            ready, _, _ = select.select([sup.stdout.fileno()], [], [], timeout_sec)
            if ready:
                raw = sup.stdout.readline().strip()
    finally:
        if not raw:
            # Stop the silent supervisor BEFORE closing sup.stdout so Windows
            # BufferedReader.close() does not deadlock against _read_ready().
            pre_term_rc = sup.poll()
            if pre_term_rc is None:
                try:
                    sup.terminate()
                    sup.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    try:
                        sup.kill()
                        sup.wait(timeout=1.0)
                    except (OSError, subprocess.SubprocessError):
                        pass
                except (OSError, subprocess.SubprocessError):
                    pass
        if reader_thread is not None:
            reader_thread.join(timeout=1.0)
        if reader_thread is None or not reader_thread.is_alive():
            try:
                sup.stdout.close()
            except OSError:
                pass
    if not raw:
        rc = pre_term_rc if pre_term_rc is not None else sup.poll()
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
    db: Any, fid: str, args: argparse.Namespace, *, anchor_repo: Path, wt_path: str,
    branch: str, brief_text: str, spawn_supervisor: Optional[SupervisorSpawner] = None,
) -> Dict[str, Any]:
    effort = (getattr(args, "effort", "") or "").strip()
    role = str(getattr(args, "role", "worker") or "worker").strip().lower() or "worker"
    is_nested = bool(getattr(args, "nested_swarm", False)) or role == "lead"
    if args.transport == "headless_stream" and not bool(getattr(args, "wait", False)):
        return (spawn_supervisor or _spawn_detached_stream_supervisor)({
            "db_path": str(db.db_path), "fleet_id": fid, "worker_name": args.name, "node": args.node,
            "brief": brief_text, "workspace_path": wt_path, "branch_name": branch,
            "model": args.model, "effort": effort, "role": role, "nested_swarm": is_nested,
            "manifest_path": str(args.manifest) if args.manifest else "",
        })
    from harness.fleet.board_driver import FleetBoardDriver, dispatch_visible_worker

    driver = FleetBoardDriver(db, anchor_port=None, auto_start_broker=(args.transport == "headless_stream"))
    try:
        if args.transport == "headless_stream":
            handle = driver.spawn_headless_stream_worker(
                fid, args.name, args.node, brief=brief_text, workspace_path=wt_path,
                branch_name=branch, model=args.model, effort=effort, manifest_path=args.manifest,
                nested_swarm=is_nested, role=role,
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
                branch_name=branch, nested_swarm=is_nested, role=role,
                manifest_path=args.manifest, registry=driver.registry,
            )
            return {
                "ok": bool(v_res.get("ok")), "transport": "visible", "job_id": v_res.get("job_id", ""),
                "remote_conversation_id": v_res.get("remote_conversation_id", ""), "error": v_res.get("error"),
            }
        from harness.fleet.cloud import dispatch_cloud_4b

        c_res = dispatch_cloud_4b(brief_text or f"Work on {args.name}", repo_root=anchor_repo, model=args.model or None)
        return {"ok": bool(c_res.get("ok")), "transport": "cloud_4b", "job": c_res.get("job"), "error": c_res.get("error") or c_res.get("reason")}
    except (OSError, RuntimeError, ValueError) as exc:
        return {"ok": False, "transport": args.transport, "error": str(exc)}
    finally:
        driver.close()


def _cmd_board_add_or_kill(
    db: Any, fid: str, fleet: Dict[str, Any], sub: str, args: argparse.Namespace,
    *, spawn_supervisor: Optional[SupervisorSpawner] = None,
) -> int:
    as_json = bool(getattr(args, "json", False))
    anchor_repo = args.repo or (Path(fleet["repo_root"]) if fleet.get("repo_root") else safe_cwd())
    if sub == "add":
        role = str(args.role or "worker").strip().lower() or "worker"
        route_info: Optional[Dict[str, Any]] = None
        if str(args.node or "").strip().lower() == "auto":
            from harness.fleet.workflow_router import resolve_auto_node

            task_hint = (getattr(args, "task_type", "") or "").strip() or ("verify" if role == "verifier" else "build")
            route_info = resolve_auto_node(
                "auto",
                task_type=task_hint,
                exclude_nodes=getattr(args, "exclude", ()),
                offload=(role != "coordinator" and task_hint.lower() not in {"merge", "custodian", "gpg"}),
                manifest_path=args.manifest,
                workspace_root=anchor_repo,
                snapshot_path=getattr(args, "snapshot", None),
                transport=args.transport,
            )
            if not route_info.get("ok"):
                return emit_fleet_result(
                    {"ok": False, "error": route_info.get("error") or "Auto-routing failed", "routing": route_info.get("routing")},
                    as_json=as_json, ok=False,
                )
            args.node = str(route_info["node"])
        if bool(args.launch) and args.transport in {"headless_stream", "cloud_4b"}:
            from harness.fleet.capabilities import preflight_node_transport

            pf = preflight_node_transport(
                args.node,
                args.transport,
                manifest_path=args.manifest,
                snapshot_path=getattr(args, "snapshot", None),
                allow_live_probe=(spawn_supervisor is None),
            )
            if not pf.get("ok"):
                return emit_fleet_result(
                    {"ok": False, "fleet_id": fid, "code": pf.get("code"), "error": pf.get("error"), "preflight": pf},
                    as_json=as_json,
                    ok=False,
                )
        branch = args.branch.strip() or (f"fleet/{fid}/{args.name}" if args.workspace == "share" else "")
        wt_path = args.workspace_path.strip()
        prov_res: Optional[Dict[str, Any]] = None
        if ((args.workspace == "share") if args.provision is None else bool(args.provision)) and args.workspace == "share":
            from harness.fleet.sync_git import provision_remote_worktree

            prov_res = provision_remote_worktree(
                args.node, anchor_repo, fid, args.name, from_origin=bool(args.from_origin), manifest_path=args.manifest
            )
            if not prov_res.get("ok"):
                return emit_fleet_result(prov_res, as_json=as_json, ok=False)
            wt_path = str(prov_res.get("worktree_path") or wt_path)
            branch = str(prov_res.get("branch_name") or branch)
        is_nested = bool(getattr(args, "nested_swarm", False)) or role == "lead"
        member = db.upsert_member(
            fid, args.name, node_alias=args.node, host_label=args.host_label or args.node, role=role,
            transport=args.transport, workspace_mode=args.workspace, workspace_path=wt_path, branch_name=branch,
            model=args.model, state="waiting", local=args.transport == "local" or str(args.node or "").strip().lower() in {"local", "localhost", "anchor", "coordinator"},
            channels=args.channel or None, metadata=({"nested_swarm": True} if is_nested else None),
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
            launch_res = _launch_cli_worker(
                db, fid, args, anchor_repo=anchor_repo, wt_path=wt_path, branch=branch,
                brief_text=launch_text, spawn_supervisor=spawn_supervisor,
            )
            if not launch_res.get("ok"):
                err_txt = str(launch_res.get("error") or "Worker launch failed")
                db.update_member_activity(fid, args.name, state="failed", activity=f"launch failed: {err_txt[:200]}", metadata_patch={"last_error": err_txt[:300]})
                member = db.get_member(fid, args.name) or member
                return emit_fleet_result(
                    {"ok": False, "fleet_id": fid, "member": member, "brief_post": brief_post, "provision": prov_res, "launch": launch_res, "error": err_txt},
                    as_json=as_json, ok=False,
                )
            member = db.get_member(fid, args.name) or member
        res_payload: Dict[str, Any] = {"ok": True, "fleet_id": fid, "member": member, "brief_post": brief_post, "provision": prov_res, "launch": launch_res}
        if route_info is not None:
            res_payload.update({"routed_node": args.node, "routing_reasons": route_info["reasons"], "same_node_fallback": bool(route_info.get("same_node_fallback"))})
        return emit_fleet_result(res_payload, as_json=as_json, ok=True)

    member = db.get_member(fid, args.name)
    if member is None:
        return emit_fleet_result({"ok": False, "error": f"Unknown fleet member {args.name!r}"}, as_json=as_json, ok=False)
    cleanup_res = None
    if args.cleanup_worktree and member.get("workspace_mode") == "share":
        from harness.fleet.sync_git import cleanup_remote_worktree

        cleanup_res = cleanup_remote_worktree(str(member.get("node_alias") or "local"), anchor_repo, fid, args.name, manifest_path=args.manifest)
    killed = db.mark_member_killed(fid, args.name, reason=args.reason)
    if fleet.get("repo_root") and Path(str(fleet["repo_root"])).is_dir():
        db.write_fleet_ledger(fid, fleet["repo_root"])
    return emit_fleet_result({"ok": True, "fleet_id": fid, "member": killed, "cleanup": cleanup_res}, as_json=as_json, ok=True)


def _cmd_board_close_or_plan(db: Any, fid: str, fleet: Dict[str, Any], sub: str, args: argparse.Namespace, *, as_json: bool) -> int:
    if sub == "close":
        from harness.fleet.board_driver import FleetBoardDriver

        driver = FleetBoardDriver(db, enable_peer_relay=False)  # agyis: no-mutant peer relay never starts without registered handles
        try:
            res = driver.close_fleet(fid, reason=str(getattr(args, "reason", "") or ""), post_done=not bool(getattr(args, "no_post", False)))
        finally:
            driver.close()
        if fleet.get("repo_root") and Path(str(fleet["repo_root"])).is_dir():
            res["fleet_ledger_path"] = str(db.write_fleet_ledger(fid, fleet["repo_root"]))
        return emit_fleet_result(res, as_json=as_json, ok=True)
    inline_json_plan = args.json if isinstance(args.json, str) and args.json.strip() else None
    if args.file or args.plan or inline_json_plan or args.title is not None or args.line is not None:
        if args.file:
            plan_dict = json.loads(Path(args.file).read_text(encoding="utf-8"))
        elif args.plan or inline_json_plan:
            plan_dict = json.loads(args.plan or inline_json_plan)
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
        return emit_fleet_result({"ok": True, **saved}, as_json=as_json, ok=True)
    return emit_fleet_result({"ok": True, "fleet_id": fid, "plan": db.get_plan(fid)}, as_json=as_json, ok=True)


def _cmd_board_lifecycle(
    db: Any, fid: str, fleet: Dict[str, Any], sub: str, args: argparse.Namespace, *, as_json: bool
) -> int:
    from harness.fleet.mcp_tools_lifecycle import execute_fleet_model, execute_fleet_revive, execute_fleet_suspend

    # One-shot CLI invocation: use DB + [control:*] audit path (driver=None) so
    # ephemeral commands do not spawn a live `agy` process only to tear it down on exit.
    if sub == "model":
        res = execute_fleet_model(
            db, fid, args.name, args.model, driver=None, effort=str(args.effort or ""),
            reason=str(args.reason or ""), force=bool(args.force),
            fleet=fleet, fallback_ws=safe_cwd(),
        )
    elif sub == "suspend":
        res = execute_fleet_suspend(
            db, fid, args.name, driver=None, reason=str(args.reason or "idle_suspend"),
            fleet=fleet, fallback_ws=safe_cwd(),
        )
    else:
        res = execute_fleet_revive(
            db, fid, args.name, driver=None, message=str(args.message or ""),
            model=str(args.model or ""), effort=str(args.effort or ""),
            fleet=fleet, fallback_ws=safe_cwd(),
        )
    return emit_fleet_result(res, as_json=as_json, ok=bool(res.get("ok")))


def handle_board_write_commands(
    sub: str, args: argparse.Namespace, *, spawn_supervisor: Optional[SupervisorSpawner] = None,
) -> int:
    """Handle `agyis fleet {start,add,post,plan,kill,close,model,suspend,revive}`."""
    as_json = bool(getattr(args, "json", False))
    if sub == "post" and args.db is None:
        from harness.fleet.board_client import remote_board_post, resolve_remote_board_env

        remote_env = resolve_remote_board_env(fleet_id=str(args.fleet or "").strip())
        if remote_env is not None:
            eff_agent = (args.agent or remote_env["worker"] or "worker").strip() or "worker"
            res = remote_board_post(
                remote_env["board_url"], remote_env["token"], fleet_id=(args.fleet or remote_env["fleet_id"]).strip(),
                agent=eff_agent, text=args.text, channel=args.channel, kind=args.kind,
            )
            return emit_fleet_result(res, as_json=as_json, ok=bool(res.get("ok")))

    from harness.fleet.board_db import FleetBoardDB
    from harness.utils.git import find_git_root

    db = FleetBoardDB(args.db)
    if sub == "start":
        ws = find_git_root(args.repo) if args.repo else find_git_root(safe_cwd())
        repo_str = str(args.repo.resolve()) if args.repo else (str(ws) if ws else "")
        fleet = db.create_fleet(title=args.title, fleet_id=args.fleet_id, coordinator_cid=args.cid, repo_root=repo_str)
        db.upsert_member(
            fleet["fleet_id"], "coordinator", node_alias="anchor", host_label="anchor", role="coordinator",
            transport="local", workspace_mode="inherit", workspace_path=repo_str, state="working",
            local=True, conversation_id=args.cid, channels=["*"],
        )
        ledger = str(db.write_fleet_ledger(fleet["fleet_id"], repo_str)) if repo_str and Path(repo_str).is_dir() else ""
        return emit_fleet_result({"ok": True, "fleet": fleet, "fleet_ledger_path": ledger, "open_board": OPEN_BOARD_PILL}, as_json=as_json, ok=True)

    target_fid = (getattr(args, "fleet_id", None) or getattr(args, "fleet", None) or "").strip() or None if sub == "close" else args.fleet
    fid = db.resolve_active_fleet_id(target_fid)
    if not fid or db.get_fleet(fid) is None:
        return emit_fleet_result({"ok": False, "error": f"Active fleet not found: {target_fid or '(none)'}"}, as_json=as_json, ok=False)
    fleet = db.get_fleet(fid) or {}
    if sub in {"add", "kill"}:
        return _cmd_board_add_or_kill(db, fid, fleet, sub, args, spawn_supervisor=spawn_supervisor)
    if sub in {"close", "plan"}:
        return _cmd_board_close_or_plan(db, fid, fleet, sub, args, as_json=as_json)
    if sub in {"model", "suspend", "revive"}:
        return _cmd_board_lifecycle(db, fid, fleet, sub, args, as_json=as_json)
    if sub == "post":
        msg = db.post_message(fid, (args.agent or "coordinator").strip() or "coordinator", args.text, channel=args.channel, kind=args.kind)
        if msg.get("is_done") and fleet.get("repo_root") and Path(str(fleet["repo_root"])).is_dir():
            db.write_fleet_ledger(fid, fleet["repo_root"])
        return emit_fleet_result({"ok": True, "fleet_id": fid, "message": msg, "wake_targets": msg.get("wake_targets", [])}, as_json=as_json, ok=True)
    return 1


def handle_board_read_land_commands(sub: str, args: argparse.Namespace) -> int:
    """Handle `agyis fleet {read,board-status,land,wait-event}`."""
    as_json = bool(getattr(args, "json", False))
    if sub == "read" and args.db is None:
        from harness.fleet.board_client import remote_board_read, resolve_remote_board_env

        remote_env = resolve_remote_board_env(fleet_id=str(args.fleet or "").strip())
        if remote_env is not None:
            eff_agent = (getattr(args, "agent", None) or "").strip() or os.environ.get("AGYIS_FLEET_WORKER", "").strip()
            seqs = [int(x.strip()) for x in args.seqs.split(",") if x.strip()] if args.seqs else None
            read_kwargs: Dict[str, Any] = {
                "fleet_id": (args.fleet or remote_env["fleet_id"]).strip(),
                "since": args.since, "seqs": seqs, "channel": args.channel,
                "limit": int(args.limit), "status": bool(args.status),
            }
            if eff_agent:
                import inspect
                if "agent" in inspect.signature(remote_board_read).parameters:
                    read_kwargs["agent"] = eff_agent
            res = remote_board_read(remote_env["board_url"], remote_env["token"], **read_kwargs)
            if args.status and not as_json and res.get("ok") and res.get("markdown"):
                print(res["markdown"])
                return 0
            return emit_fleet_result(res, as_json=as_json, ok=bool(res.get("ok")))

    from harness.fleet.board_db import FleetBoardDB, wait_for_board_event

    db = FleetBoardDB(args.db)
    fid = db.resolve_active_fleet_id(args.fleet)
    if not fid or db.get_fleet(fid) is None:
        return emit_fleet_result({"ok": False, "error": f"Active fleet not found: {args.fleet or '(none)'}"}, as_json=as_json, ok=False)
    if sub == "read":
        if args.status:
            table = db.read_status_table(fid)
            if not as_json:
                print(table["markdown"])
                return 0
            return emit_fleet_result({"ok": True, **table}, as_json=True, ok=True)
        eff_agent = (getattr(args, "agent", None) or "").strip() or os.environ.get("AGYIS_FLEET_WORKER", "").strip()
        seqs = [int(x.strip()) for x in args.seqs.split(",") if x.strip()] if args.seqs else None
        messages = db.read_messages(fid, since=args.since, seqs=seqs, channel=args.channel, limit=int(args.limit))
        if eff_agent:
            from harness.fleet.monitor_watchdog import advance_read_cursor_from_messages

            advance_read_cursor_from_messages(db, fid, eff_agent, messages, since=args.since)
        return emit_fleet_result({"ok": True, "fleet_id": fid, "messages": messages}, as_json=as_json, ok=True)
    if sub == "board-status":
        table = db.read_status_table(fid)
        if not as_json:
            print(table["markdown"])
            print(OPEN_BOARD_PILL)
            return 0
        return emit_fleet_result({"ok": True, "open_board": OPEN_BOARD_PILL, **table}, as_json=True, ok=True)
    if sub == "land":
        from harness.fleet.harvest import land_fleet_worker

        res = land_fleet_worker(
            db, fid, args.worker, repo_root=args.workspace, run_certify=bool(args.run_certify),
            manifest_path=args.manifest, tarball=args.tarball, remote=args.remote,
            base_branch=args.base_branch, keep_worktree=bool(args.keep_worktree), skip_fetch=bool(args.skip_fetch),
        )
        return emit_fleet_result(res, as_json=as_json, ok=bool(res.get("ok")))
    if sub == "wait-event":
        res = wait_for_board_event(
            db, fid, since=int(args.since), target=args.target, channel=args.channel,
            any_message=bool(args.any_message), timeout=float(args.timeout), poll_interval=float(args.poll_interval),
            register_lease=getattr(args, "register_lease", None),
            coalesce_urgent=float(getattr(args, "coalesce_urgent", 0.35)),
            coalesce_normal=float(getattr(args, "coalesce_normal", 1.5)),
        )
        if res.get("ok"):
            events = [
                {
                    "event": "message", "fleet_id": fid, "seq": ev["seq"], "agent": ev["agent"], "channel": ev["channel"],
                    "kind": ev["kind"], "text": ev["text"], "wake_targets": ev.get("wake_targets", []), "created_at": ev["created_at"],
                }
                for ev in res.get("events", [])
            ]
            if as_json:
                print(json.dumps({
                    "ok": True, "event": "fleet_wake", "fleet_id": fid, "since": int(args.since),
                    "head_seq": res.get("head_seq", 0), "coalesced_count": len(events),
                    "cursor_claimed": bool(res.get("cursor_claimed", False)), "events": events,
                }, separators=(",", ":")))
            else:
                for item in events:
                    print(json.dumps(item, separators=(",", ":")))
            return 0
        print(json.dumps({
            "event": "terminated" if res.get("terminated") else "timeout",
            "fleet_id": fid, "since": int(args.since), "head_seq": res.get("head_seq", 0),
        }, separators=(",", ":")))
        return 1
    return 1


__all__ = [
    "BOARD_READ_LAND_CMDS", "BOARD_WRITE_CMDS", "OPEN_BOARD_PILL", "bind_non_board_fleet_hint", "emit_fleet_result",
    "handle_board_read_land_commands", "handle_board_write_commands", "register_board_fleet_subparsers",
]

# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Ring 3 Fleet Execution, Smart Dispatch, Fanout Barriers & Stdin Crosstalk Handoff (D6-D8).

- `exec_on_node`: bounded ControlMaster SSH execution (`$0` tokens).
- `dispatch_task`: tiered quota gate + `--mode auto|visible|headless` smart split
  (single-target Ring 3 defaults to `visible` via remote agentapi/ConversationService
  over SSH stdin so Mobile "All devices" + push alerts fire natively, with automatic
  fallback to `headless` `agy -p --output-format stream-json` if no LS is running).
- `fanout_tasks`: multi-node parallel `headless` fanout with WAL `jobs.db` barrier group
  and consolidated Operator Ledger markdown summary.
- `wait_for_jobs`: deterministic barrier wait over `jobs.db` for job_id or group_id.
- `handoff_to_node`: packages D6-sanitized `[CROSSTALK-V1]` baton reusing
  `harness.crosstalk.crosstalk_baton` (read-only!), streams over SSH stdin (zero remote
  temp-file leakage), and dispatches `visible` on target node.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import importlib.resources
import json
from pathlib import Path
import shlex
import subprocess
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union

from harness.crosstalk.crosstalk_baton import (
    MAX_CROSSTALK_HOPS,
    load_checkpoint_attachment,
    resolve_origin_model_tier,
    serialize_crosstalk_envelope,
    validate_crosstalk_guards,
)
from harness.fleet.cloud import CliRunner, dispatch_cloud_4b, poll_cloud_4b_job
from harness.fleet.jobs_db import FleetJobsDB, generate_job_id, is_terminal_status
from harness.fleet.manifest import FleetManifest, FleetNode, load_manifest
from harness.fleet.quota import UsageRunner, evaluate_quota_gate
from harness.fleet.win_probes import build_win_headless_dispatch_command, build_win_python_stdin_runner_command, is_windows_node, ps_single_quote, run_local_shell
from harness.policy.loader import load_policy_safe
from harness.policy.models import AgyisPolicy
from harness.remote.runner import RemoteRunner
from harness.telemetry.redaction import sanitize_crosstalk_payload
from harness.utils.paths import safe_cwd
from harness.utils.state import atomic_write_text, utc_now_iso

MAX_FANOUT_WORKERS = 8
REMOTE_PATH_EXPORT = 'export PATH="$HOME/.local/bin:$HOME/.gemini/antigravity/bin:$HOME/.gemini/antigravity-cli/bin:$HOME/.cargo/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"'
SleepFn = Callable[[float], None]
LocalExecRunner = Callable[[str, Optional[str], float], subprocess.CompletedProcess[str]]


def _with_remote_path(cmd: str) -> str:
    """Prepend standard user-bin PATH export for remote SSH shells (idempotent)."""
    stripped = cmd.lstrip()
    if not stripped or stripped.startswith(REMOTE_PATH_EXPORT):
        return cmd
    return f"{REMOTE_PATH_EXPORT}; {cmd}"


def _run_node_command(
    node: FleetNode, remote_cmd: str, *, input_text: Optional[str] = None,
    runner: Optional[RemoteRunner] = None, local_runner: Optional[LocalExecRunner] = None,
    timeout: int = 60, login_shell: bool = False,
) -> subprocess.CompletedProcess[str]:
    win_node = is_windows_node(node)
    if node.is_local:
        if local_runner is not None:
            return local_runner(remote_cmd, input_text, float(timeout))
        return run_local_shell(remote_cmd, is_windows=win_node, input_text=input_text, timeout=float(timeout), login_shell=login_shell)
    eff_runner = runner or RemoteRunner(default_timeout=timeout)
    if win_node:
        return eff_runner.run(target=node.ssh_host, remote_cmd=remote_cmd, input=input_text, port=node.ssh_port, timeout=timeout, login_shell=False, windows_target=True, capture_output=True, text=True)
    return eff_runner.run(target=node.ssh_host, remote_cmd=_with_remote_path(remote_cmd), input=input_text, port=node.ssh_port, timeout=timeout, login_shell=login_shell, capture_output=True, text=True)


def format_exec_command(tokens: Sequence[str], *, is_windows: bool = False) -> str:
    """Quote argv tokens for POSIX (`shlex.join`) or Windows (`& '...'`), preserving single-string cmds."""
    items = [str(t) for t in tokens]
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    return ("& " + " ".join(ps_single_quote(tok) for tok in items)) if is_windows else shlex.join(items)


def exec_on_node(
    node_alias: str,
    command: str = "",
    *,
    command_tokens: Optional[Sequence[str]] = None,
    manifest: Optional[FleetManifest] = None,
    manifest_path: Optional[Union[str, Path]] = None,
    runner: Optional[RemoteRunner] = None,
    local_runner: Optional[LocalExecRunner] = None,
    timeout: int = 30,
    login_shell: bool = False,
) -> Dict[str, Any]:
    """Execute a bounded deterministic command on a Ring 3 node over ControlMaster SSH."""
    eff_manifest = manifest or load_manifest(manifest_path)
    node = eff_manifest.get_node(node_alias)
    if node is None:
        return {"ok": False, "node": node_alias, "returncode": 1, "error": f"Unknown fleet node: {node_alias!r}"}
    if not node.enabled:
        return {"ok": False, "node": node_alias, "returncode": 1, "error": f"Fleet node {node_alias!r} is disabled."}

    eff_command = (
        format_exec_command(command_tokens, is_windows=is_windows_node(node))
        if command_tokens
        else command
    )
    t0 = time.perf_counter()
    proc = _run_node_command(
        node,
        eff_command,
        runner=runner,
        local_runner=local_runner,
        timeout=timeout,
        login_shell=login_shell,
    )
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "ok": proc.returncode == 0,
        "node": node.alias,
        "ssh_host": node.ssh_host,
        "returncode": proc.returncode,
        "stdout": proc.stdout or "",
        "stderr": proc.stderr or "",
        "duration_ms": elapsed_ms,
    }


def _load_visible_dispatch_script() -> str:
    """Load the externalized remote visible-dispatch script via importlib.resources."""
    return (
        importlib.resources.files("harness.fleet.assets")
        .joinpath("visible_dispatch.py")
        .read_text(encoding="utf-8")
    )


def _build_visible_dispatch_cmd(node: FleetNode) -> str:
    """Build remote stdin-driven visible dispatch command targeting ConversationService / agentapi."""
    script_src = _load_visible_dispatch_script()
    if is_windows_node(node):
        return build_win_python_stdin_runner_command(script_src, script_name="<visible_dispatch>")
    port_hint = f"127.0.0.1:{node.agentapi_port}" if node.agentapi_port else "env"
    return f"python3 -s -c {shlex.quote(script_src)} # target={shlex.quote(port_hint)}"


def _build_headless_dispatch_cmd(
    *, model: Optional[str] = None, effort: Optional[str] = None,
    json_schema: Optional[str] = None, repo_root: Optional[str] = None, node: Optional[FleetNode] = None,
) -> str:
    """Build remote `agy -p --output-format stream-json` command consuming prompt from stdin."""
    if node is not None and is_windows_node(node):
        return build_win_headless_dispatch_command(model=model, effort=effort, json_schema=json_schema, repo_root=repo_root)
    parts: List[str] = [f"cd {shlex.quote(repo_root.strip())} &&"] if (repo_root and repo_root.strip()) else []
    cmd_tokens = ["agy", "-p", "--output-format", "stream-json"]
    if model and model.strip():
        cmd_tokens.extend(["--model", shlex.quote(model.strip())])
    if effort and effort.strip():
        cmd_tokens.extend(["--effort", shlex.quote(effort.strip())])
    if json_schema and json_schema.strip():
        cmd_tokens.extend(["--json-schema", shlex.quote(json_schema.strip())])
    parts.append(" ".join(cmd_tokens))
    return " ".join(parts)


def _parse_dispatch_stdout(raw_stdout: str) -> Dict[str, Any]:
    lines = [ln.strip() for ln in (raw_stdout or "").splitlines() if ln.strip()]
    if not lines:
        return {}
    # Support single JSON object or stream-json NDJSON
    for candidate in reversed(lines):
        if candidate.startswith("{") and candidate.endswith("}"):
            try:
                parsed = json.loads(candidate)
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                continue
    return {"raw_output": "\n".join(lines)[:800]}


def _is_no_ls_failure(proc: subprocess.CompletedProcess[str]) -> bool:
    err = (proc.stderr or "").lower()
    return (
        proc.returncode == 42
        or "no_active_ls" in err
        or "connection refused" in err
        or "agentapi: command not found" in err
    )


def _execute_ring3_dispatch(
    node: FleetNode,
    *,
    prompt: str,
    requested_mode: str,
    title: Optional[str],
    model: Optional[str],
    eff_effort: Optional[str],
    json_schema: Optional[str],
    eff_repo: Optional[str],
    eff_manifest: FleetManifest,
    workspace_root: Optional[Union[str, Path]],
    runner: Optional[RemoteRunner],
    local_runner: Optional[LocalExecRunner],
    broker_file: Optional[Union[str, Path]],
    timeout: int,
) -> Dict[str, Any]:
    """Run Ring 3 visible (sidecar-first -> visible_dispatch -> auto headless) or headless execution."""
    effective_mode = "visible" if requested_mode in {"auto", "visible"} else "headless"
    fallback_reason: Optional[str] = None
    if effective_mode == "visible":
        from harness.fleet.remote_steer import create_remote_visible_conversation

        sc_res = create_remote_visible_conversation(
            node.alias, prompt, title=title or f"Fleet: {node.alias}", model=model or "",
            manifest=eff_manifest, workspace_root=workspace_root, runner=runner,
            local_runner=local_runner if node.is_local else None, broker_file=broker_file, timeout=float(timeout),
        )
        if sc_res.get("blocked"):
            return {"blocked": True, "status": sc_res.get("status", "blocked"), "code": sc_res.get("code"), "error": sc_res.get("error") or "Visible dispatch blocked by D6 guard."}
        if sc_res.get("ok"):
            return {
                "ok": True, "effective_mode": "visible", "fallback_reason": None,
                "remote_cid": str(sc_res.get("conversation_id") or "").strip() or None,
                "transport_used": str(sc_res.get("transport_used") or sc_res.get("transport") or "sidecar_create"),
                "returncode": 0, "stderr": "", "error": None,
                "output": sc_res.get("result") if isinstance(sc_res.get("result"), dict) else sc_res,
            }
        vis_payload = json.dumps({
            "prompt": prompt, "title": title or f"Fleet: {node.alias}",
            "ls_address": f"127.0.0.1:{node.agentapi_port}" if node.agentapi_port else "",
            "model": model or "", "effort": eff_effort or "",
        })
        proc = _run_node_command(
            node, _build_visible_dispatch_cmd(node), input_text=vis_payload,
            runner=runner, local_runner=local_runner, timeout=timeout, login_shell=True,
        )
        if proc.returncode != 0 and requested_mode == "auto" and _is_no_ls_failure(proc):
            if runner is None and local_runner is None:
                from harness.fleet.capabilities import preflight_node_transport

                pf = preflight_node_transport(node, "headless", manifest=eff_manifest, allow_live_probe=True)
                if not pf.get("ok"):
                    return {"blocked": True, "status": "preflight_failed", "code": pf.get("code"), "error": str(pf.get("error") or "")}
            effective_mode, fallback_reason = "headless", "no_active_ls"
            proc = _run_node_command(
                node, _build_headless_dispatch_cmd(model=model, effort=eff_effort, json_schema=json_schema, repo_root=eff_repo, node=node),
                input_text=prompt, runner=runner, local_runner=local_runner, timeout=timeout, login_shell=True,
            )
    else:
        if runner is None and local_runner is None:
            from harness.fleet.capabilities import preflight_node_transport

            pf = preflight_node_transport(node, "headless", manifest=eff_manifest, allow_live_probe=True)
            if not pf.get("ok"):
                return {"blocked": True, "status": "preflight_failed", "code": pf.get("code"), "error": str(pf.get("error") or "")}
        proc = _run_node_command(
            node, _build_headless_dispatch_cmd(model=model, effort=eff_effort, json_schema=json_schema, repo_root=eff_repo, node=node),
            input_text=prompt, runner=runner, local_runner=local_runner, timeout=timeout, login_shell=True,
        )
    parsed_out = _parse_dispatch_stdout(proc.stdout or "")
    conv_obj = parsed_out.get("conversation") if isinstance(parsed_out.get("conversation"), dict) else parsed_out
    ok = proc.returncode == 0
    return {
        "ok": ok, "effective_mode": effective_mode, "fallback_reason": fallback_reason,
        "remote_cid": str(conv_obj.get("id") or conv_obj.get("conversation_id") or "").strip() or None,
        "transport_used": ("visible_dispatch" if effective_mode == "visible" else "headless") if ok else None,
        "returncode": proc.returncode, "stderr": (proc.stderr or "").strip()[:300], "output": parsed_out,
        "error": None if ok else ((proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()[:300]),
    }


def dispatch_task(
    node_alias: Optional[str],
    *,
    prompt: str,
    mode: Optional[str] = None,
    cloud: bool = False,
    model: Optional[str] = None,
    effort: Optional[str] = None,
    force: bool = False,
    json_schema: Optional[str] = None,
    repo_root: Optional[str] = None,
    title: Optional[str] = None,
    parent_group_id: Optional[str] = None,
    max_total_tokens: Optional[int] = None,
    environment_id: Optional[str] = None,
    network_allowlist: Optional[Sequence[str]] = None,
    airgap: bool = False,
    dry_run: bool = False,
    timeout: int = 120,
    manifest: Optional[FleetManifest] = None,
    manifest_path: Optional[Union[str, Path]] = None,
    policy: Optional[AgyisPolicy] = None,
    workspace_root: Optional[Union[str, Path]] = None,
    db: Optional[FleetJobsDB] = None,
    runner: Optional[RemoteRunner] = None,
    local_runner: Optional[LocalExecRunner] = None,
    broker_file: Optional[Union[str, Path]] = None,
    usage_runner: Optional[UsageRunner] = None,
    cloud_runner: Optional[CliRunner] = None,
    git_runner: Optional[CliRunner] = None,
) -> Dict[str, Any]:
    """Dispatch a single task to Ring 3 (auto visible->headless fallback) or Ring 4B (--cloud)."""
    eff_policy = policy if policy is not None else load_policy_safe(workspace_root=workspace_root)
    if cloud:
        if not dry_run and cloud_runner is None:
            from harness.fleet.capabilities import preflight_node_transport

            pf = preflight_node_transport("cloud:gemini-api", "cloud_4b", allow_live_probe=True)
            if not pf.get("ok"):
                return {"ok": False, "status": "preflight_failed", "ring": "ring4b", "code": pf.get("code"), "error": pf.get("error")}
        ws = Path(repo_root or workspace_root or safe_cwd()).resolve()
        return dispatch_cloud_4b(
            prompt, repo_root=ws, policy=eff_policy, db=db, model=model,
            max_total_tokens=max_total_tokens, environment_id=environment_id,
            network_allowlist=network_allowlist, airgap=airgap,
            parent_group_id=parent_group_id, dry_run=dry_run,
            cli_runner=cloud_runner, git_runner=git_runner,
        )

    if not node_alias or not node_alias.strip():
        return {"ok": False, "error": "Target <node> alias is required unless --cloud is passed."}

    eff_manifest = manifest or load_manifest(manifest_path, policy=eff_policy, workspace_root=workspace_root)
    node = eff_manifest.get_node(node_alias)
    if node is None:
        return {"ok": False, "node": node_alias, "error": f"Unknown fleet node: {node_alias!r}"}
    if not node.enabled:
        return {"ok": False, "node": node_alias, "error": f"Fleet node {node_alias!r} is disabled."}

    # Tiered Shared Quota Pre-Dispatch Gate (D8)
    quota_gate = evaluate_quota_gate(policy=eff_policy, requested_effort=effort, model=model, force=force, runner=usage_runner)
    if not quota_gate.allowed:
        return {"ok": False, "status": "blocked", "blocked": True, "node": node.alias, "quota": quota_gate.to_dict(), "error": quota_gate.reason}

    eff_effort = quota_gate.recommended_effort or effort
    requested_mode = (mode or eff_policy.fleet.default_dispatch_mode or "auto").strip().lower()
    if requested_mode not in {"auto", "visible", "headless"}:
        return {"ok": False, "node": node.alias, "error": f"Invalid dispatch mode: {requested_mode!r}"}

    eff_repo = (repo_root or "").strip() or (node.repo_roots[0] if node.repo_roots else None)
    if dry_run:
        return {
            "ok": True, "dry_run": True, "node": node.alias, "requested_mode": requested_mode,
            "effective_mode": "visible" if requested_mode == "auto" else requested_mode,
            "effective_effort": eff_effort, "quota": quota_gate.to_dict(),
        }

    eff_db = db if db is not None else FleetJobsDB()
    exec_res = _execute_ring3_dispatch(
        node, prompt=prompt, requested_mode=requested_mode, title=title, model=model,
        eff_effort=eff_effort, json_schema=json_schema, eff_repo=eff_repo,
        eff_manifest=eff_manifest, workspace_root=workspace_root, runner=runner,
        local_runner=local_runner, broker_file=broker_file, timeout=timeout,
    )
    if exec_res.get("blocked"):
        return {
            "ok": False, "status": exec_res["status"], "blocked": True,
            "node": node.alias, "code": exec_res.get("code"), "quota": quota_gate.to_dict(), "error": exec_res["error"],
        }

    ok, effective_mode, remote_cid = bool(exec_res["ok"]), str(exec_res["effective_mode"]), exec_res["remote_cid"]
    job = eff_db.create_job(
        ring="ring3", target=node.alias, mode=effective_mode, status="completed" if ok else "failed",
        prompt_summary=prompt[:400], parent_group_id=parent_group_id,
        result={
            "requested_mode": requested_mode, "effective_mode": effective_mode,
            "fallback_reason": exec_res["fallback_reason"], "remote_conversation_id": remote_cid,
            "conversation_id": remote_cid, "transport_used": exec_res["transport_used"],
            "returncode": exec_res["returncode"], "stderr": exec_res["stderr"], "output": exec_res["output"],
        },
    )
    return {
        "ok": ok, "node": node.alias, "requested_mode": requested_mode, "effective_mode": effective_mode,
        "fallback_reason": exec_res["fallback_reason"], "effective_effort": eff_effort,
        "conversation_id": remote_cid, "remote_conversation_id": remote_cid,
        "transport_used": exec_res["transport_used"], "quota": quota_gate.to_dict(), "job": job, "error": exec_res["error"],
    }


def _resolve_fanout_assignments(
    node_aliases: Sequence[str],
    tasks: Union[str, Sequence[str], Dict[str, str]],
) -> List[Tuple[str, str]]:
    """Pair target nodes with task prompts cleanly."""
    clean_nodes = [n.strip() for n in node_aliases if n and n.strip()]
    if isinstance(tasks, dict):
        return [(n, str(tasks[n])) for n in clean_nodes if n in tasks]

    if isinstance(tasks, str):
        raw = tasks.strip()
        cand_path = Path(raw)
        if cand_path.is_file():
            loaded = json.loads(cand_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                return _resolve_fanout_assignments(clean_nodes, loaded)
            if isinstance(loaded, list):
                return _resolve_fanout_assignments(clean_nodes, [str(x) for x in loaded])
        if raw.startswith("{") or raw.startswith("["):
            try:
                loaded = json.loads(raw)
                if isinstance(loaded, dict):
                    return _resolve_fanout_assignments(clean_nodes, loaded)
                if isinstance(loaded, list):
                    return _resolve_fanout_assignments(clean_nodes, [str(x) for x in loaded])
            except json.JSONDecodeError:
                pass
        return [(n, raw) for n in clean_nodes]

    task_list = [str(t) for t in tasks if str(t).strip()]
    if len(task_list) == 1:
        return [(n, task_list[0]) for n in clean_nodes]
    if len(task_list) == len(clean_nodes):
        return list(zip(clean_nodes, task_list))
    raise ValueError(
        f"Task count ({len(task_list)}) must be 1 or match node count ({len(clean_nodes)})."
    )


def format_fanout_operator_ledger(
    group_id: str,
    results: Sequence[Dict[str, Any]],
    quota_dict: Dict[str, Any],
) -> str:
    """Format a compact Operator Ledger markdown summary for Desktop/Mobile review."""
    lines = [
        f"# Operator Ledger — Fleet Fanout `{group_id}`",
        "",
        f"- **Generated**: `{utc_now_iso(strip_microseconds=True)}`",
        f"- **Quota Verdict**: `{quota_dict.get('decision', 'unknown')}`"
        + (
            f" (`{quota_dict['remaining_pct']:.1f}%` remaining)"
            if isinstance(quota_dict.get("remaining_pct"), (int, float))
            else ""
        ),
        "",
        "| Node | Job ID | Mode | Status | Summary |",
        "| :--- | :--- | :--- | :--- | :--- |",
    ]
    for item in results:
        job = item.get("job") if isinstance(item.get("job"), dict) else {}
        node = str(item.get("node") or job.get("target") or "unknown")
        jid = str(job.get("job_id") or "n/a")
        mode = str(item.get("effective_mode") or job.get("mode") or "headless")
        status = str(job.get("status") or ("completed" if item.get("ok") else "failed"))
        summary = str(item.get("error") or job.get("prompt_summary") or "").replace("|", "/")[:80]
        lines.append(f"| `{node}` | `{jid}` | `{mode}` | `{status}` | {summary} |")
    return "\n".join(lines) + "\n"


def fanout_tasks(
    node_aliases: Sequence[str],
    tasks: Union[str, Sequence[str], Dict[str, str]],
    *,
    wait: bool = True,
    json_schema: Optional[str] = None,
    model: Optional[str] = None,
    effort: Optional[str] = None,
    force: bool = False,
    timeout: int = 120,
    ledger_out: Optional[Union[str, Path]] = None,
    manifest: Optional[FleetManifest] = None,
    manifest_path: Optional[Union[str, Path]] = None,
    policy: Optional[AgyisPolicy] = None,
    workspace_root: Optional[Union[str, Path]] = None,
    db: Optional[FleetJobsDB] = None,
    runner: Optional[RemoteRunner] = None,
    local_runner: Optional[LocalExecRunner] = None,
    usage_runner: Optional[UsageRunner] = None,
) -> Dict[str, Any]:
    """Dispatch parallel Ring 3 headless tasks across multiple nodes under one barrier group."""
    eff_policy = policy if policy is not None else load_policy_safe(workspace_root=workspace_root)
    eff_manifest = manifest or load_manifest(manifest_path, policy=eff_policy, workspace_root=workspace_root)
    assignments = _resolve_fanout_assignments(node_aliases, tasks)
    if not assignments:
        return {"ok": False, "error": "No valid node/task assignments resolved for fanout."}

    quota_gate = evaluate_quota_gate(
        policy=eff_policy,
        requested_effort=effort,
        model=model,
        force=force,
        runner=usage_runner,
    )
    if not quota_gate.allowed:
        return {
            "ok": False,
            "status": "blocked",
            "blocked": True,
            "quota": quota_gate.to_dict(),
            "error": quota_gate.reason,
        }

    eff_effort = quota_gate.recommended_effort or effort
    group_id = generate_job_id("grp")
    eff_db = db if db is not None else FleetJobsDB()
    # Reuse the single pre-fanout quota snapshot across child dispatches
    cached_usage = {
        "available": not quota_gate.fail_open,
        "pools": quota_gate.pools,
        "warning": quota_gate.warnings[0] if quota_gate.warnings else None,
    }

    def _run_one(alias: str, task_prompt: str) -> Dict[str, Any]:
        node = eff_manifest.get_node(alias)
        if node is None:
            return {"ok": False, "node": alias, "error": f"Unknown fleet node: {alias!r}"}
        return dispatch_task(
            alias,
            prompt=task_prompt,
            mode="headless",  # D6: multi-node fanouts default strictly to headless
            model=model,
            effort=eff_effort,
            force=True,  # Pre-fanout quota gate already passed above
            json_schema=json_schema,
            parent_group_id=group_id,
            timeout=timeout,
            manifest=eff_manifest,
            policy=eff_policy,
            db=eff_db,
            runner=runner,
            local_runner=local_runner,
            usage_runner=lambda _c, _t: subprocess.CompletedProcess(
                args=[],
                returncode=0 if cached_usage["available"] else 1,
                stdout=json.dumps({"pools": [p.to_dict() for p in quota_gate.pools]})
                if cached_usage["available"]
                else "",
                stderr="",
            ),
        )

    results: List[Dict[str, Any]] = []
    workers = min(MAX_FANOUT_WORKERS, max(1, len(assignments)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = [pool.submit(_run_one, alias, task_prompt) for alias, task_prompt in assignments]
        for fut in as_completed(futs):
            results.append(fut.result())

    # Preserve input node ordering for deterministic ledger output
    order = {alias: idx for idx, (alias, _) in enumerate(assignments)}
    results.sort(key=lambda r: order.get(str(r.get("node")), 999))

    summary = eff_db.get_group_summary(group_id)
    ledger_md = format_fanout_operator_ledger(group_id, results, quota_gate.to_dict())
    written_ledger: Optional[Path] = None
    if ledger_out is not None:
        written_ledger = Path(ledger_out).resolve()
        atomic_write_text(written_ledger, ledger_md)

    all_ok = all(bool(r.get("ok")) for r in results)
    return {
        "ok": all_ok,
        "group_id": group_id,
        "waited": wait,
        "mode": "headless",
        "effective_effort": eff_effort,
        "quota": quota_gate.to_dict(),
        "barrier": summary,
        "results": results,
        "ledger_markdown": ledger_md,
        "ledger_path": str(written_ledger) if written_ledger else None,
    }


def wait_for_jobs(
    target_id: str,
    *,
    db: Optional[FleetJobsDB] = None,
    timeout: float = 300.0,
    poll_interval: float = 1.0,
    poll_cloud: bool = True,
    cloud_runner: Optional[CliRunner] = None,
    sleep_fn: SleepFn = time.sleep,
) -> Dict[str, Any]:
    """Deterministic barrier wait over `jobs.db` for a single job_id or parent_group_id."""
    eff_db = db if db is not None else FleetJobsDB()
    deadline = time.monotonic() + max(0.0, float(timeout))
    polls = 0

    while True:
        polls += 1
        single = eff_db.get_job(target_id)
        if single is not None:
            if is_terminal_status(str(single.get("status") or "")):
                return {
                    "ok": single.get("status") == "completed",
                    "kind": "job",
                    "target_id": target_id,
                    "timed_out": False,
                    "polls": polls,
                    "job": single,
                }
            if single.get("ring") == "ring4b" and poll_cloud:
                polled = poll_cloud_4b_job(target_id, db=eff_db, cli_runner=cloud_runner)
                refreshed = polled.get("job") if isinstance(polled.get("job"), dict) else single
                if is_terminal_status(str(refreshed.get("status") or "")):
                    return {
                        "ok": refreshed.get("status") == "completed",
                        "kind": "job",
                        "target_id": target_id,
                        "timed_out": False,
                        "polls": polls,
                        "job": refreshed,
                    }
        else:
            group = eff_db.get_group_summary(target_id)
            if group["total"] == 0:
                return {
                    "ok": False,
                    "kind": "unknown",
                    "target_id": target_id,
                    "error": f"No fleet job or group found matching {target_id!r}.",
                }
            for child in group["jobs"]:
                if (
                    child.get("ring") == "ring4b"
                    and not is_terminal_status(str(child.get("status") or ""))
                    and poll_cloud
                ):
                    poll_cloud_4b_job(str(child["job_id"]), db=eff_db, cli_runner=cloud_runner)
            group = eff_db.get_group_summary(target_id)
            if group["all_terminal"]:
                failed = group["counts"].get("failed", 0) + group["counts"].get("blocked", 0)
                return {
                    "ok": failed == 0,
                    "kind": "group",
                    "target_id": target_id,
                    "timed_out": False,
                    "polls": polls,
                    "barrier": group,
                }

        if time.monotonic() >= deadline:
            final_single = eff_db.get_job(target_id)
            if final_single is not None:
                return {
                    "ok": False,
                    "kind": "job",
                    "target_id": target_id,
                    "timed_out": True,
                    "polls": polls,
                    "job": final_single,
                }
            return {
                "ok": False,
                "kind": "group",
                "target_id": target_id,
                "timed_out": True,
                "polls": polls,
                "barrier": eff_db.get_group_summary(target_id),
            }
        sleep_fn(min(poll_interval, max(0.0, deadline - time.monotonic())))


def handoff_to_node(
    node_alias: str,
    *,
    brief: str = "",
    caller_cid: Optional[str] = None,
    from_project: Optional[str] = None,
    to_project: Optional[str] = None,
    role_hint: Optional[str] = None,
    artifacts: Optional[Sequence[str]] = None,
    include_checkpoint: bool = False,
    checkpoint_path: Optional[Union[str, Path]] = None,
    hop: int = 1,
    max_hops: int = MAX_CROSSTALK_HOPS,
    mode: str = "auto",
    force: bool = False,
    to_cid: Optional[str] = None,
    broker_file: Optional[Union[str, Path]] = None,
    manifest: Optional[FleetManifest] = None,
    manifest_path: Optional[Union[str, Path]] = None,
    policy: Optional[AgyisPolicy] = None,
    workspace_root: Optional[Union[str, Path]] = None,
    db: Optional[FleetJobsDB] = None,
    runner: Optional[RemoteRunner] = None,
    local_runner: Optional[LocalExecRunner] = None,
    usage_runner: Optional[UsageRunner] = None,
) -> Dict[str, Any]:
    """Package a D6-sanitized `[CROSSTALK-V1]` baton, stream over SSH stdin, and dispatch or steer."""
    src_ws = Path(workspace_root).resolve() if workspace_root is not None else safe_cwd().resolve()
    if to_cid and str(to_cid).strip():
        from harness.fleet.remote_steer import send_to_remote_conversation

        steer_msg = (brief or "").strip() or ("" if caller_cid else f"Continue fleet handoff from workspace {src_ws.name}.")
        res = send_to_remote_conversation(
            node_alias, str(to_cid).strip(), steer_msg,
            title=f"Fleet Handoff: {from_project or src_ws.name} -> {node_alias}", caller_cid=caller_cid,
            from_project=from_project, to_project=to_project, role_hint=role_hint, intent="fleet_handoff",
            hop=hop, max_hops=max_hops, artifacts=artifacts, include_checkpoint=include_checkpoint,
            checkpoint_path=checkpoint_path, manifest=manifest, manifest_path=manifest_path,
            workspace_root=src_ws, db=db, runner=runner, local_runner=local_runner, broker_file=broker_file,
        )
        res.update({"handoff": True, "steered_existing": True})
        return res
    art_list = [str(a).strip() for a in (artifacts or ()) if str(a).strip()]
    body = (brief or "").strip()
    auto_checkpoint = include_checkpoint or (not body and caller_cid is not None)
    if not body:
        body = (
            f"Continue session handoff from caller conversation {caller_cid}."
            if caller_cid
            else f"Continue fleet handoff from workspace {src_ws.name}."
        )
    if auto_checkpoint or checkpoint_path is not None:
        cp_ref, cp_excerpt = load_checkpoint_attachment(src_ws, caller_cid, checkpoint_path)
        if cp_ref and cp_ref not in art_list:
            art_list.append(cp_ref)
        if cp_excerpt:
            body = f"{body}\n\n## Attached Checkpoint\n{cp_excerpt}".strip()

    ok_guards, guard_code, guard_err = validate_crosstalk_guards(
        hop=hop,
        max_hops=max_hops,
        caller_cid=caller_cid,
        from_project=from_project or src_ws.name,
        to_project=to_project or node_alias,
        artifacts=art_list,
        raw_text=body,
    )
    if not ok_guards:
        return {
            "ok": False,
            "blocked": True,
            "status": guard_code or "guard_blocked",
            "node": node_alias,
            "error": guard_err or "Crosstalk baton guard rejected outbound handoff.",
        }

    sanitized_body, redaction_audit = sanitize_crosstalk_payload(body, source_ws=src_ws)
    origin_model = resolve_origin_model_tier(None, caller_cid)
    envelope: Dict[str, Any] = {
        "from_cid": caller_cid or "none",
        "from_project": from_project or src_ws.name,
        "to_project": to_project or node_alias,
        "intent": "fleet_handoff",
        "hop": hop,
        "max_hops": max_hops,
        "role_hint": role_hint,
        "lineage": [caller_cid] if caller_cid else [],
        "project_lineage": [from_project or src_ws.name],
        "artifacts": art_list,
        "origin_model": origin_model,
    }
    baton_prompt = f"{serialize_crosstalk_envelope(envelope)}\n\n{sanitized_body}".strip()

    res = dispatch_task(
        node_alias,
        prompt=baton_prompt,
        mode=mode,
        force=force,
        title=f"Fleet Handoff: {from_project or src_ws.name} -> {node_alias}",
        manifest=manifest,
        manifest_path=manifest_path,
        policy=policy,
        workspace_root=src_ws,
        db=db,
        runner=runner,
        local_runner=local_runner,
        broker_file=broker_file,
        usage_runner=usage_runner,
    )
    res["handoff"] = True
    res["envelope"] = envelope
    res["redaction"] = redaction_audit
    res["baton_prompt"] = baton_prompt
    return res


__all__ = [
    "LocalExecRunner",
    "REMOTE_PATH_EXPORT",
    "SleepFn",
    "dispatch_task",
    "exec_on_node",
    "fanout_tasks",
    "format_exec_command",
    "format_fanout_operator_ledger",
    "handoff_to_node",
    "wait_for_jobs",
]

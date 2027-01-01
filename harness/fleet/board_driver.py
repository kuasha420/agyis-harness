# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Persistent Multi-Turn Stream-JSON SSH Worker Driver & Reactive Wakeups (v2.2 F2 + F4)."""

from __future__ import annotations

from collections import OrderedDict, deque
import contextlib, importlib.resources, json, os, re, secrets, shlex, signal, subprocess, sys, threading, time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, IO, Iterable, List, Mapping, Optional, Tuple, Union

from harness.fleet.auto_resume import (
    AutoResumeTracker, DEFAULT_AUTO_NUDGE_COOLDOWN_S, DEFAULT_MAX_AUTO_NUDGES,
    note_handle_stream_state, prepare_turn_dispatch, read_board_head_seq, resolve_auto_resume_config,
)
from harness.fleet.board_client import discover_active_broker, notify_broker_wake, read_token_map, register_fleet_token, resolve_token_file_path
from harness.fleet.board_db import FleetBoardDB
from harness.fleet.board_revive import (
    SUPERVISOR_FALLBACK_INTERVAL_S, SUPERVISOR_SENTINEL_POLL_S, _FleetBoardReviveMixin,
    deliver_followup_impl, resolve_worker_settings_json, run_supervisor_loop,
)
from harness.fleet.board_server import _touch_board_wake_sentinel, start_ephemeral_broker
from harness.fleet.board_stream import GENERIC_ACTIVITIES, MAX_INT64_SAFE, _ACTIVITY_LOCK, _REMOTE_STDIN_ENV_EXEC, _read_allocated_remote_port, enrich_windows_auth_error, parse_stream_json_event
from harness.fleet.board_wakeups import ClockFn, DEFAULT_WAKEUP_WINDOW_SECONDS, LsSenderFn, MAX_FLEET_TOKENS, MAX_PENDING_WAKE_EVENTS, WakeupCoalescer, has_desktop_ls_env, should_wake_coordinator
from harness.fleet.capabilities import _resolve_fleet_node, preflight_node_transport
from harness.fleet.cloud import CliRunner, poll_cloud_4b_job
from harness.fleet.dispatch import LocalExecRunner, dispatch_task
from harness.fleet.jobs_db import FleetJobsDB
from harness.fleet.manifest import FleetManifest, FleetNode
from harness.fleet.model_aliases import resolve_cli_model_arg
from harness.fleet.monitor_watchdog import STALE_CURSOR_HALT_REASON, is_cursor_halted, run_stream_watchdog_and_halt
from harness.fleet.peer_relay import DEFAULT_RELAY_POLL_INTERVAL_S, PeerWakeupRelay
from harness.fleet.quota import UsageRunner
from harness.fleet.win_probes import build_win_stream_worker_command, is_windows_node
from harness.policy.models import AgyisPolicy
from harness.remote.runner import RemoteRunner
from harness.utils.state import utc_now_iso

MAX_ACTIVE_WORKERS, MAX_STDERR_TAIL, DEFAULT_ANCHOR_BROKER_PORT = 64, 64, 40625
_REAL_POPEN = subprocess.Popen
REMOTE_PATH_EXPORT = 'export PATH="$PATH:$HOME/.local/bin:$HOME/.gemini/antigravity/bin:/opt/homebrew/bin:/usr/local/bin"'
PopenFactory = Callable[..., Any]
_SWARM_PREFIX_RE = re.compile(r"^/swarm(?:\s|$)", re.IGNORECASE)
_MENTION_SWARM_RE = re.compile(r"^(@[a-z0-9][a-z0-9_-]*)\s+/swarm(?:\s+|$)", re.IGNORECASE)

# _REMOTE_STDIN_ENV_EXEC imported from harness.fleet.board_stream.


def load_subswarm_watcher_script() -> str:
    """Load the externalized pure-stdlib subswarm watcher script via importlib.resources."""
    return importlib.resources.files("harness.fleet.assets").joinpath("subswarm_watcher.py").read_text(encoding="utf-8")


def _is_nested_lead(nested_swarm: bool, role: str) -> bool:
    return bool(nested_swarm) or str(role or "").strip().lower() == "lead"


def format_nested_swarm_prompt(brief: str, *, nested_swarm: bool = False, role: str = "worker") -> str:
    """Prefix Turn-1 prompt with `/swarm ` for nested leads without duplicating `/swarm`."""
    text = str(brief or "").strip()
    if not text or not _is_nested_lead(nested_swarm, role) or _SWARM_PREFIX_RE.match(text):
        return text
    if m := _MENTION_SWARM_RE.match(text):
        rest = text[m.end() :].lstrip()
        return f"/swarm {m.group(1)} {rest}".strip()
    return f"/swarm {text}"


def generate_fleet_token() -> str:
    """Return a high-entropy URL-safe per-fleet bearer token (256 bits)."""
    return secrets.token_urlsafe(32)


def build_reverse_tunnel_args(anchor_port: int, *, remote_bind_port: int = 0) -> List[str]:
    """Build strict loopback-only SSH `-R` reverse tunnel args (zero LAN exposure)."""
    a_port, r_port = int(anchor_port), int(remote_bind_port)
    if a_port < 1 or a_port > 65535:
        raise ValueError(f"anchor_port must be in 1..65535, got {anchor_port!r}")
    if r_port < 0 or r_port > 65535:
        raise ValueError(f"remote_bind_port must be in 0..65535, got {remote_bind_port!r}")
    return ["-o", "ExitOnForwardFailure=yes", "-R", f"127.0.0.1:{r_port}:127.0.0.1:{a_port}"]


def build_bootstrap_stdin_payload(
    *, fleet_id: str, worker_name: str, fleet_token: str, board_url: str = "",
    extra_env: Optional[Mapping[str, str]] = None, watcher_src: str = "",
) -> str:
    """Build single-line JSON stdin bootstrap payload carrying AGYIS_FLEET_TOKEN off argv."""
    env_map: Dict[str, str] = {"AGYIS_FLEET_ID": str(fleet_id), "AGYIS_FLEET_WORKER": str(worker_name), "AGYIS_FLEET_TOKEN": str(fleet_token)}
    if board_url and str(board_url).strip():
        env_map["AGYIS_FLEET_BOARD_URL"] = str(board_url).strip()
    if extra_env:
        env_map.update({str(k).strip(): str(v) for k, v in extra_env.items() if str(k).strip()})
    payload: Dict[str, Any] = {"event": "fleet_bootstrap", "env": env_map}
    if watcher_src:
        payload["watcher_src"] = watcher_src
    return json.dumps(payload, separators=(",", ":")) + "\n"


def _shell_path(raw: str) -> str:
    """Quote a remote shell path while allowing leading `~` / `~/` to expand via `$HOME`."""
    if raw in {"~", "~/"}:
        return '"$HOME"'
    return f'"$HOME"/{shlex.quote(raw[2:])}' if raw.startswith("~/") else shlex.quote(raw)


def build_stream_ssh_command(
    node: FleetNode, *, anchor_port: int = DEFAULT_ANCHOR_BROKER_PORT, remote_bind_port: int = 0,
    workspace_path: str = "", model: str = "", effort: str = "", agy_bin: str = "agy",
    runner: Optional[RemoteRunner] = None, use_stdin_bootstrap: bool = True, skip_permissions: bool = True,
    resume_cid: str = "", settings_json: str = "",
) -> List[str]:
    """Build persistent multi-turn `agy` stream-json argv (`AGYIS_FLEET_TOKEN` never on argv)."""
    agy_argv: List[str] = [agy_bin, "--input-format", "stream-json", "--output-format", "stream-json"]
    if skip_permissions:
        agy_argv.extend(["--mode", "auto", "--dangerously-skip-permissions"])
    if model and model.strip() and (cli_model := resolve_cli_model_arg(model, effort=effort)):
        agy_argv.extend(["--model", cli_model])
    if effort and effort.strip():
        agy_argv.extend(["--effort", effort.strip()])
    if cleaned_cid := str(resume_cid or "").strip():
        agy_argv.extend(["--resume", cleaned_cid])
    if eff_settings := resolve_worker_settings_json(settings_json):
        agy_argv.extend(["--settings", eff_settings])
    py_bin = sys.executable if (node.is_local and sys.platform == "win32") else "python3"
    exec_tokens = [py_bin, "-s", "-c", _REMOTE_STDIN_ENV_EXEC, *agy_argv] if use_stdin_bootstrap else agy_argv
    if node.is_local:
        return exec_tokens
    eff_runner, ws, win_node = runner or RemoteRunner(default_timeout=30), workspace_path.strip(), is_windows_node(node)
    if win_node:
        remote_cmd = build_win_stream_worker_command(agy_argv, workspace_path=ws, bootstrap_script=_REMOTE_STDIN_ENV_EXEC if use_stdin_bootstrap else None)
    else:
        remote_exec = shlex.join(exec_tokens)
        remote_cmd = f"{REMOTE_PATH_EXPORT}; " + (f"cd {_shell_path(ws)} && exec {remote_exec}" if ws else f"exec {remote_exec}")
    if anchor_port > 0:
        cmd: List[str] = [
            eff_runner._ssh_bin(), "-o", "ControlMaster=no", "-o", "ControlPath=none", "-o", "ControlPersist=no",
            "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=3",
        ]
        if node.ssh_port is not None:
            cmd.extend(["-p", str(node.ssh_port)])
        cmd.extend(["-T", *build_reverse_tunnel_args(anchor_port, remote_bind_port=remote_bind_port), node.ssh_host])
        cmd.append(remote_cmd if win_node else f"bash -l -c '{remote_cmd.replace(chr(39), chr(39) + chr(92) + chr(39) + chr(39))}'")
        return cmd
    return eff_runner.build_command(target=node.ssh_host, remote_cmd=remote_cmd, port=node.ssh_port, extra_options=["-T"], login_shell=not win_node, windows_target=win_node)


def apply_stream_event(
    board_db: FleetBoardDB, fleet_id: str, worker_name: str, event: Union[str, bytes, Mapping[str, Any]], *,
    handle: Optional[WorkerHandle] = None, clock: Optional[ClockFn] = None,
    on_cursor_halt: Optional[Callable[[str, str, str], Any]] = None,
) -> Optional[Dict[str, Any]]:
    """Ingest a stream-json event (raw line or parsed dict) into `board_db.update_member_activity`."""
    parsed = parse_stream_json_event(event) if isinstance(event, (str, bytes, bytearray)) else dict(event)
    if not parsed:
        return None
    kind, state = str(parsed.get("kind") or ""), str(parsed.get("state") or "working")
    activity, steps, tokens_used = str(parsed.get("activity") or ""), parsed.get("steps"), parsed.get("tokens_used")
    conv_id, model = str(parsed.get("conversation_id") or ""), str(parsed.get("model") or "")
    with _ACTIVITY_LOCK:
        cur = board_db.get_member(fleet_id, worker_name)
        if cur is not None:
            if is_cursor_halted(cur):
                state, activity = "stopped", str(cur.get("activity") or "Halted: stale monitor cursor cap")
            if isinstance(tokens_used, int):
                tokens_used = min(max(int(cur.get("tokens_used") or 0), max(0, tokens_used)), MAX_INT64_SAFE)
            if isinstance(steps, int):
                steps = min(max(int(cur.get("steps") or 0), max(0, steps)), MAX_INT64_SAFE)
            if kind == "step_update" and not parsed.get("activity_explicit", True) and str(cur.get("activity") or "").strip().lower() not in GENERIC_ACTIVITIES:
                activity = ""
        if handle is not None:
            prev_state = handle.state
            handle.state, handle.last_event_at, handle.last_activity_at = state, utc_now_iso(strip_microseconds=True), time.time()
            note_handle_stream_state(handle, state, prev_state=prev_state, clock=clock)
            if conv_id:
                handle.remote_conversation_id = conv_id
            if isinstance(steps, int):
                handle.steps = min(max(handle.steps, steps), MAX_INT64_SAFE)
                steps = handle.steps
            elif kind == "step_update":
                handle.steps = min(max(handle.steps + 1, int(cur.get("steps") or 0) if cur is not None else 0), MAX_INT64_SAFE)
                steps = handle.steps
            elif kind == "result" and handle.steps == 0:
                handle.steps = steps = max(1, int(cur.get("steps") or 0) if cur is not None else 0)
            if isinstance(tokens_used, int):
                handle.tokens_used = min(max(handle.tokens_used, tokens_used), MAX_INT64_SAFE)
                tokens_used = handle.tokens_used
            if parsed.get("error") or parsed.get("is_error"):
                raw_err = str(parsed.get("error") or "")
                eff_err = enrich_windows_auth_error(raw_err, is_windows=bool(getattr(handle, "is_windows", False)), stderr_tail=getattr(handle, "stderr_tail", ()))
                if eff_err and eff_err != raw_err:
                    parsed["error"], activity = eff_err, (f"error: {eff_err}" if activity.startswith("error:") else eff_err)[:240]
                if eff_err:
                    handle.last_error = eff_err
        meta_patch = {"last_event_kind": kind} if kind else None
        if parsed.get("error"):
            meta_patch = {**(meta_patch or {}), "last_error": str(parsed["error"])[:300]}
        updated = board_db.update_member_activity(
            fleet_id, worker_name, state=state, activity=activity or None, steps=steps if isinstance(steps, int) else None,
            tokens_used=tokens_used if isinstance(tokens_used, int) else None, conversation_id=conv_id or None, effective_model=model or None, metadata_patch=meta_patch,
        )
        updated, halt_needed = run_stream_watchdog_and_halt(board_db, fleet_id, worker_name, updated, handle)
    if halt_needed and on_cursor_halt is not None:
        with contextlib.suppress(Exception):
            on_cursor_halt(fleet_id, worker_name, STALE_CURSOR_HALT_REASON)
    return {"event": parsed, "member": updated}


@dataclass
class WorkerHandle:
    """In-memory handle for an active persistent stream, visible, or cloud worker."""

    fleet_id: str
    worker_name: str
    node_alias: str
    transport: str = "headless_stream"
    proc: Any = None
    stdin: Optional[IO[str]] = None
    stdout: Optional[IO[str]] = None
    stderr: Optional[IO[str]] = None
    stderr_tail: deque = field(default_factory=lambda: deque(maxlen=MAX_STDERR_TAIL))
    ssh_argv: List[str] = field(default_factory=list)
    anchor_port: int = DEFAULT_ANCHOR_BROKER_PORT
    remote_bind_port: int = 0
    workspace_path: str = ""
    branch_name: str = ""
    remote_conversation_id: str = ""
    remote_job_id: str = ""
    state: str = "starting"
    role: str = "worker"
    turns_sent: int = 0
    steps: int = 0
    tokens_used: int = 0
    last_dispatch_seq: int = 0
    waiting_since_mono: Optional[float] = None
    auto_nudges_sent: int = 0
    auto_resume_escalated: bool = False
    last_error: str = ""
    is_windows: bool = False
    started_at: str = field(default_factory=lambda: utc_now_iso(strip_microseconds=True))
    last_event_at: str = field(default_factory=lambda: utc_now_iso(strip_microseconds=True))
    last_activity_at: float = field(default_factory=time.time)
    _write_lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)
    _waiting_clock: Optional[ClockFn] = field(default=None, repr=False, compare=False)
    _stdout_thread: Optional[threading.Thread] = field(default=None, repr=False, compare=False)
    _stderr_thread: Optional[threading.Thread] = field(default=None, repr=False, compare=False)

    @property
    def key(self) -> Tuple[str, str]:
        return (self.fleet_id, self.worker_name)

    def is_alive(self) -> bool:
        if self.state in {"stopped", "killed", "failed"}:
            return False
        return self.proc.poll() is None if (self.proc is not None and hasattr(self.proc, "poll")) else (self.stdin is not None or self.transport in {"visible", "cloud_4b"})

    def to_summary(self) -> Dict[str, Any]:
        return {
            "fleet_id": self.fleet_id, "worker_name": self.worker_name, "node_alias": self.node_alias, "role": self.role,
            "transport": self.transport, "state": self.state, "alive": self.is_alive(), "turns_sent": self.turns_sent,
            "auto_nudges_sent": self.auto_nudges_sent, "steps": self.steps, "tokens_used": self.tokens_used,
            "remote_conversation_id": self.remote_conversation_id, "remote_job_id": self.remote_job_id,
            "workspace_path": self.workspace_path, "branch_name": self.branch_name,
            "remote_bind_port": self.remote_bind_port, "started_at": self.started_at, "last_event_at": self.last_event_at,
        }


def send_turn_to_worker(
    worker_handle: WorkerHandle, content: str, *, board_db: Optional[FleetBoardDB] = None,
    dispatch_seq: Optional[int] = None, is_auto_nudge: bool = False,
) -> Dict[str, Any]:
    """Write a multi-turn user message as NDJSON onto a persistent worker's stdin pipe."""
    if worker_handle.state == "killed":
        return {"ok": False, "worker": worker_handle.worker_name, "error": "Worker handle is killed."}
    stream = worker_handle.stdin or (getattr(worker_handle.proc, "stdin", None) if worker_handle.proc is not None else None)
    if stream is None:
        return {"ok": False, "worker": worker_handle.worker_name, "error": "Worker handle has no open stdin pipe."}
    if worker_handle.proc is not None and hasattr(worker_handle.proc, "poll") and worker_handle.proc.poll() is not None:
        worker_handle.state = "stopped"
        return {"ok": False, "worker": worker_handle.worker_name, "error": f"Worker process already exited ({worker_handle.proc.poll()})."}
    payload_obj = {"event": "user", "message": {"content": str(content)}}
    pre_seq = 0 if is_auto_nudge else max(int(dispatch_seq or 0), read_board_head_seq(board_db, worker_handle.fleet_id))
    meta_patch: Optional[Dict[str, Any]] = None
    try:
        with worker_handle._write_lock:
            meta_patch = prepare_turn_dispatch(worker_handle, pre_seq=pre_seq, is_auto_nudge=is_auto_nudge)
            worker_handle.state, worker_handle.last_event_at, worker_handle.last_activity_at = "working", utc_now_iso(strip_microseconds=True), time.time()
            stream.write(json.dumps(payload_obj, separators=(",", ":")) + "\n")
            stream.flush()
            worker_handle.turns_sent += 1
    except (OSError, ValueError) as exc:
        worker_handle.state, worker_handle.last_error = "stopped", str(exc)
        return {"ok": False, "worker": worker_handle.worker_name, "error": f"Failed writing turn to stdin: {exc}"}
    if board_db is not None:
        with _ACTIVITY_LOCK:
            still_working = worker_handle.state == "working"
            if still_working or meta_patch is not None:
                board_db.update_member_activity(
                    worker_handle.fleet_id, worker_handle.worker_name,
                    state="working" if still_working else None,
                    activity=f"turn #{worker_handle.turns_sent}: {str(content).strip()[:100]}" if still_working else None,
                    metadata_patch=meta_patch,
                )
    return {"ok": True, "fleet_id": worker_handle.fleet_id, "worker": worker_handle.worker_name, "turns_sent": worker_handle.turns_sent, "payload": payload_obj}


class WorkerRegistry:
    """Thread-safe bounded in-memory registry of active fleet worker handles (<= MAX_ACTIVE_WORKERS)."""

    def __init__(self, max_workers: int = MAX_ACTIVE_WORKERS, *, before_register: Optional[Callable[[WorkerHandle], None]] = None, on_register: Optional[Callable[[WorkerHandle], None]] = None) -> None:
        self.max_workers = max(1, min(int(max_workers), MAX_ACTIVE_WORKERS))
        self._handles: OrderedDict[Tuple[str, str], WorkerHandle] = OrderedDict()
        self._lock = threading.RLock()
        self._before_register, self._on_register = before_register, on_register

    def __len__(self) -> int:
        with self._lock:
            return len(self._handles)

    def register(self, handle: WorkerHandle) -> WorkerHandle:
        if self._before_register is not None:
            self._before_register(handle)
        with self._lock:
            if handle.key in self._handles:
                self._handles.move_to_end(handle.key)
            else:
                if len(self._handles) >= self.max_workers:
                    for k in [k for k, h in self._handles.items() if not h.is_alive()]:
                        del self._handles[k]
                        if len(self._handles) < self.max_workers:
                            break
                if len(self._handles) >= self.max_workers:
                    raise RuntimeError(f"Active worker handle registry cap reached ({self.max_workers}/{MAX_ACTIVE_WORKERS}).")
            self._handles[handle.key] = handle
        if self._on_register is not None:
            self._on_register(handle)
        return handle

    def get(self, fleet_id: str, worker_name: str) -> Optional[WorkerHandle]:
        with self._lock:
            return self._handles.get((fleet_id, worker_name))

    def remove(self, fleet_id: str, worker_name: str) -> Optional[WorkerHandle]:
        with self._lock:
            return self._handles.pop((fleet_id, worker_name), None)

    def list_handles(self, fleet_id: Optional[str] = None) -> List[WorkerHandle]:
        with self._lock:
            return [h for h in self._handles.values() if fleet_id is None or h.fleet_id == fleet_id]


def dispatch_visible_worker(
    board_db: FleetBoardDB, fleet_id: str, worker_name: str, node_alias: str, brief: str, *,
    model: Optional[str] = None, effort: Optional[str] = None, workspace_path: str = "", branch_name: str = "",
    force: bool = False, nested_swarm: bool = False, role: str = "worker",
    manifest: Optional[FleetManifest] = None, manifest_path: Optional[Union[str, Path]] = None,
    policy: Optional[AgyisPolicy] = None, jobs_db: Optional[FleetJobsDB] = None, runner: Optional[RemoteRunner] = None,
    local_runner: Optional[LocalExecRunner] = None, usage_runner: Optional[UsageRunner] = None, registry: Optional[WorkerRegistry] = None,
) -> Dict[str, Any]:
    """Bridge `--visible` remote workers via `harness.fleet.dispatch.dispatch_task` into `board_db`."""
    is_nested = _is_nested_lead(nested_swarm, role)
    eff_prompt = format_nested_swarm_prompt(brief, nested_swarm=nested_swarm, role=role)
    res = dispatch_task(
        node_alias, prompt=eff_prompt, mode="visible", model=model, effort=effort, force=force, repo_root=workspace_path or None,
        title=f"Fleet {fleet_id}: {worker_name}", manifest=manifest, manifest_path=manifest_path, policy=policy, db=jobs_db,
        runner=runner, local_runner=local_runner, usage_runner=usage_runner,
    )
    ok, remote_cid = bool(res.get("ok")), str(res.get("remote_conversation_id") or "")
    job_id = str((res.get("job") if isinstance(res.get("job"), dict) else {}).get("job_id") or "")
    state = "working" if ok else "stopped"
    activity = f"visible dispatch ({remote_cid[:8]})" if ok and remote_cid else ("visible dispatch active" if ok else f"visible dispatch failed: {str(res.get('error') or '')[:120]}")
    meta_patch: Dict[str, Any] = {"visible_job_id": job_id, "effective_mode": res.get("effective_mode", "visible"), "board_bridge": "desktop_ui_only"}
    if is_nested:
        meta_patch["nested_swarm"] = True
    member = board_db.update_member_activity(fleet_id, worker_name, state=state, activity=activity, conversation_id=remote_cid or None, metadata_patch=meta_patch)
    handle = WorkerHandle(
        fleet_id=fleet_id, worker_name=worker_name, node_alias=node_alias, transport="visible",
        workspace_path=workspace_path, branch_name=branch_name, remote_conversation_id=remote_cid, remote_job_id=job_id, state=state,
    )
    if registry is not None and ok:
        registry.register(handle)
    return {
        "ok": ok, "fleet_id": fleet_id, "worker_name": worker_name, "transport": "visible", "remote_conversation_id": remote_cid,
        "job_id": job_id, "member": member, "handle": handle.to_summary(), "dispatch": res, "error": res.get("error"),
    }


def ingest_cloud_4b_status(
    board_db: FleetBoardDB, fleet_id: str, worker_name: str, job_id: str, *,
    jobs_db: Optional[FleetJobsDB] = None, cli_runner: Optional[CliRunner] = None,
    gemini_bin: Optional[str] = None, post_on_terminal: bool = False,
) -> Dict[str, Any]:
    """Poll a Ring 4B job via `poll_cloud_4b_job` and project its live status/tokens into `board_db`."""
    polled = poll_cloud_4b_job(job_id, db=jobs_db, cli_runner=cli_runner, gemini_bin=gemini_bin)
    if not polled.get("ok"):
        return {"ok": False, "fleet_id": fleet_id, "worker_name": worker_name, "job_id": job_id, "error": str(polled.get("error") or "Failed to poll Ring 4B job")}
    job = polled.get("job") if isinstance(polled.get("job"), dict) else {}
    raw_status = str(job.get("status") or "running").strip().lower()
    state_map = {"queued": "starting", "running": "working", "completed": "done", "failed": "failed", "cancelled": "stopped"}
    branch_or_pr, env_id = str(job.get("branch_or_pr") or ""), str(job.get("environment_id") or "")
    member = board_db.update_member_activity(
        fleet_id, worker_name, state=state_map.get(raw_status, "working"), activity=f"cloud_4b {raw_status}" + (f" ({branch_or_pr})" if branch_or_pr else ""),
        tokens_used=int(job.get("tokens_used") or 0), metadata_patch={"remote_job_id": job_id, "cloud_status": raw_status, "branch_or_pr": branch_or_pr, "environment_id": env_id},
    )
    posted_msg = board_db.post_message(fleet_id, worker_name, f"@coordinator {'[done]' if raw_status == 'completed' else '[stall]'} Ring 4B job {job_id} {raw_status}" + (f" ({branch_or_pr})" if branch_or_pr else "")) if (post_on_terminal and raw_status in {"completed", "failed"}) else None
    return {"ok": True, "fleet_id": fleet_id, "worker_name": worker_name, "job_id": job_id, "cloud_status": raw_status, "member": member, "posted_message": posted_msg, "job": job}


class _DriverPeerRelay(PeerWakeupRelay):
    """PeerWakeupRelay subclass invoking a lightweight post-poll auto-resume check."""

    def __init__(self, *args: Any, on_tick: Optional[Callable[[], Any]] = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._on_tick = on_tick

    def poll_once(self) -> int:
        delivered = super().poll_once()
        if self._on_tick is not None and not self._db_missing():
            with contextlib.suppress(Exception):
                self._on_tick()
        return delivered


class FleetBoardDriver(_FleetBoardReviveMixin):
    """Anchor supervisor coordinating persistent stream workers, brokers, tokens, and reactive wakeups."""

    _send_turn_fn = staticmethod(send_turn_to_worker)

    def __init__(
        self, board_db: FleetBoardDB, *, anchor_port: Optional[int] = None, max_workers: int = MAX_ACTIVE_WORKERS,
        popen_factory: Optional[PopenFactory] = None, ssh_runner: Optional[RemoteRunner] = None,
        wakeup_coalescer: Optional[WakeupCoalescer] = None, broker_file: Optional[Union[str, Path]] = None,
        token_file: Optional[Union[str, Path]] = None, auto_start_broker: bool = False, persist_tokens: bool = True,
        start_reader_threads: Optional[bool] = None, enable_peer_relay: bool = True,
        peer_relay_poll_interval: float = DEFAULT_RELAY_POLL_INTERVAL_S,
        max_auto_nudges: Optional[int] = None, auto_nudge_cooldown_s: Optional[float] = None,
        clock: Optional[ClockFn] = None, usage_runner: Optional[UsageRunner] = None, policy: Optional[AgyisPolicy] = None,
    ) -> None:
        self.board_db = board_db
        self._explicit_anchor_port = anchor_port is not None
        self.anchor_port = int(anchor_port) if anchor_port is not None else DEFAULT_ANCHOR_BROKER_PORT
        self._clock: ClockFn = clock or time.monotonic
        self._usage_runner, self._policy = usage_runner, policy
        self.registry = WorkerRegistry(
            max_workers=max_workers, on_register=self._on_worker_registered,
            before_register=lambda h: self.peer_relay.seed_fleet_cursor(h.fleet_id) if (self.peer_relay is not None and h.transport == "headless_stream") else None,
        )
        self._popen, self._ssh_runner = popen_factory or subprocess.Popen, ssh_runner or RemoteRunner(default_timeout=30)
        self.wakeup = wakeup_coalescer or WakeupCoalescer(board_db=board_db)
        self._broker_file, self._token_file = broker_file, token_file
        self._auto_start_broker, self._persist_tokens = bool(auto_start_broker), bool(persist_tokens)
        self._start_reader_threads, self._ephemeral_broker = start_reader_threads, None
        self._fleet_tokens: OrderedDict[str, str] = OrderedDict()
        self._lock = threading.RLock()
        self.auto_resume = AutoResumeTracker(
            board_db, lambda h, text, **kw: send_turn_to_worker(h, text, **kw),
            max_auto_nudges=max_auto_nudges, cooldown_s=auto_nudge_cooldown_s, clock=self._clock,
            on_escalation=self._on_stall_escalation,
        )
        self.peer_relay: Optional[PeerWakeupRelay] = _DriverPeerRelay(
            board_db, active_targets_fn=self._active_stream_targets, poll_interval_s=peer_relay_poll_interval,
            deliver_fn=lambda fid, target, text, seq=None: self.deliver_followup(fid, target, text, seq=seq, _from_relay=True),
            on_tick=self.check_auto_resume,
        ) if enable_peer_relay else None

    def check_auto_resume(self, fleet_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """Evaluate registered headless_stream handles for zero-post `waiting` stall recovery."""
        return self.auto_resume.check_handles(self.registry.list_handles(fleet_id), fleet_id=fleet_id)

    def _active_stream_targets(self) -> Dict[str, List[str]]:
        targets: Dict[str, List[str]] = {}
        for h in self.registry.list_handles():
            if h.transport == "headless_stream" and h.is_alive():
                targets.setdefault(h.fleet_id, []).append(h.worker_name)
        return targets

    def _on_worker_registered(self, handle: WorkerHandle) -> None:
        self.auto_resume.forget(handle.fleet_id, handle.worker_name)
        if self.peer_relay is not None and handle.transport == "headless_stream":
            self.peer_relay.start()
            self.peer_relay.notify()

    def notify_peer_relay(self) -> None:
        """Immediately wake PeerWakeupRelay (<5ms) after a local/broker post."""
        if self.peer_relay is not None:
            self.peer_relay.notify()

    def deliver_followup(self, fleet_id: str, worker_name: str, text: str, *, seq: Optional[int] = None, _from_relay: bool = False) -> Dict[str, Any]:
        """Deliver a follow-up NDJSON turn to a headless_stream worker (auto-reviving stopped/waiting workers)."""
        return deliver_followup_impl(self, fleet_id, worker_name, text, send_turn_fn=send_turn_to_worker, seq=seq, _from_relay=_from_relay)

    def ensure_broker(self) -> Dict[str, Any]:
        """Resolve explicit port, discover active sidecar broker, or auto-start ephemeral broker."""
        if self._explicit_anchor_port:
            return {"port": self.anchor_port, "mode": "explicit"}
        if (found := discover_active_broker(self._broker_file, verify_health=True)) is not None:
            self.anchor_port = int(found["port"])
            return found
        if self._auto_start_broker:
            with self._lock:
                if self._ephemeral_broker is None or getattr(self._ephemeral_broker, "_stopped", False):
                    self._ephemeral_broker = start_ephemeral_broker(board_db=self.board_db, broker_file=self._broker_file, token_file=self._token_file, driver=self, wakeup_coalescer=self.wakeup, on_post=self._on_ephemeral_broker_post)
                self.anchor_port, url = int(self._ephemeral_broker.port), self._ephemeral_broker.url
            return {"port": self.anchor_port, "mode": "ephemeral", "url": url}
        return {"port": self.anchor_port, "mode": "default"}

    def close(self) -> None:
        """Stop any peer relay, wakeup timer, and ephemeral broker started by this driver."""
        self.wakeup.close()
        if self.peer_relay is not None:
            self.peer_relay.stop()
        with self._lock:
            broker, self._ephemeral_broker = self._ephemeral_broker, None
        if broker is not None:
            broker.stop()

    def get_or_create_token(self, fleet_id: str) -> str:
        """Return existing or freshly generated 256-bit per-fleet bearer token (persisted when enabled)."""
        if not (fid := (fleet_id or "").strip()):
            raise ValueError("fleet_id must not be empty.")
        with self._lock:
            if (tok := self._fleet_tokens.get(fid)) is not None:
                self._fleet_tokens.move_to_end(fid)
                return tok
            persisted = read_token_map(resolve_token_file_path(self._token_file)).get(fid) if self._persist_tokens else None
            tok, loaded = (persisted, True) if persisted else (generate_fleet_token(), False)
            self._fleet_tokens[fid] = tok
            while len(self._fleet_tokens) > MAX_FLEET_TOKENS:
                self._fleet_tokens.popitem(last=False)
        if self._persist_tokens and not loaded:
            register_fleet_token(fid, tok, token_file=self._token_file)
        return tok

    def _publish_broker_tick(self, fleet_id: str, msg: Mapping[str, Any]) -> None:
        if (seq := int(msg.get("seq") or 0)) > 0:
            _touch_board_wake_sentinel(getattr(self.board_db, "db_path", None), fleet_id, seq)
        with self._lock:
            broker = self._ephemeral_broker
        if broker is not None and not getattr(broker, "_stopped", False):
            with contextlib.suppress(Exception):
                broker.publish_tick(fleet_id, head_seq=seq, kind=str(msg.get("kind") or "post"))

    def _on_ephemeral_broker_post(self, fleet_id: str, msg: Mapping[str, Any]) -> None:
        self.notify_peer_relay()
        if should_wake_coordinator(msg):
            self._wake_coordinator_on_post(fleet_id, msg)

    def _on_stall_escalation(self, fleet_id: str, msg: Mapping[str, Any]) -> None:
        self._publish_broker_tick(fleet_id, msg)
        self._wake_coordinator_on_post(fleet_id, msg)

    def _wake_coordinator_on_post(self, fleet_id: str, msg: Mapping[str, Any]) -> None:
        is_urg = bool(msg.get("is_done") or msg.get("is_stall") or msg.get("is_blocker"))
        with contextlib.suppress(Exception):
            own_port = int(self._ephemeral_broker.port) if (self._ephemeral_broker is not None and not getattr(self._ephemeral_broker, "_stopped", False)) else 0
            if self.wakeup._ls_sender is not None or has_desktop_ls_env():
                self.wakeup.enqueue(fleet_id, msg, urgent=is_urg, board_db=self.board_db)
            elif (broker := discover_active_broker(self._broker_file, verify_health=False)) and broker.get("url"):
                if own_port and int(broker.get("port") or 0) == own_port:
                    self.wakeup.enqueue(fleet_id, msg, urgent=is_urg, board_db=self.board_db)
                else:
                    notify_broker_wake(str(broker["url"]), self.get_or_create_token(fleet_id), fleet_id=fleet_id, message=msg)

    def _spawn_cursor_halt(self, fleet_id: str, worker_name: str, reason: str) -> None:
        threading.Thread(target=lambda: self.suspend_worker(fleet_id, worker_name, reason=reason), name=f"agyis-cursor-halt-{worker_name}", daemon=True).start()

    def _drain_lines(self, handle: WorkerHandle) -> None:
        with contextlib.suppress(OSError, ValueError):
            for raw in handle.stdout or ():
                with contextlib.suppress(Exception):
                    apply_stream_event(self.board_db, handle.fleet_id, handle.worker_name, raw, handle=handle, clock=self._clock, on_cursor_halt=self._spawn_cursor_halt)
        pre_state = str(handle.state or "").strip().lower()
        rc = handle.proc.poll() if (handle.proc is not None and hasattr(handle.proc, "poll")) else None
        with contextlib.suppress(Exception):
            esc = self.auto_resume.escalate_stream_eof(handle, prev_state=pre_state, exit_code=rc if isinstance(rc, int) else None)
            if esc.get("action") == "escalate_eof" and isinstance(esc.get("message"), Mapping):
                self._on_stall_escalation(handle.fleet_id, esc["message"])
        if pre_state in {"starting", "working"}:
            handle.state, handle.last_event_at = "stopped", utc_now_iso(strip_microseconds=True)
            with contextlib.suppress(Exception):
                self.board_db.update_member_activity(handle.fleet_id, handle.worker_name, state="stopped", activity="stream closed")

    def _start_handle_reader_threads(self, handle: WorkerHandle) -> None:
        """Start daemon threads draining worker stdout (live DB updates) and stderr (bounded tail)."""
        if handle.stdout is not None:
            handle._stdout_thread = threading.Thread(target=self._drain_lines, args=(handle,), name=f"agyis-worker-out-{handle.worker_name}", daemon=True)
            handle._stdout_thread.start()
        if handle.stderr is not None:
            def _drain_err() -> None:
                with contextlib.suppress(OSError, ValueError):
                    for raw in handle.stderr or ():
                        handle.stderr_tail.append((raw.decode("utf-8", errors="replace") if isinstance(raw, (bytes, bytearray)) else str(raw)).rstrip("\r\n"))
            handle._stderr_thread = threading.Thread(target=_drain_err, name=f"agyis-worker-err-{handle.worker_name}", daemon=True)
            handle._stderr_thread.start()

    @staticmethod
    def _terminate_proc(proc: Any) -> None:
        if proc is None: return
        pgid: Optional[int] = None
        if os.name == "posix" and isinstance(proc, _REAL_POPEN) and hasattr(os, "killpg") and hasattr(os, "getpgid"):
            if isinstance((pid := getattr(proc, "pid", None)), int) and pid > 0:
                with contextlib.suppress(OSError): pgid = cand if ((cand := os.getpgid(pid)) == pid and cand != os.getpgid(0)) else None
        with contextlib.suppress(OSError): os.killpg(pgid, signal.SIGTERM) if pgid is not None else (proc.terminate() if hasattr(proc, "terminate") else None)
        exited = False
        if hasattr(proc, "wait"):
            with contextlib.suppress(Exception): proc.wait(timeout=2); exited = True
        if pgid is None and exited: return
        deadline = time.monotonic() + (0.2 if exited else 0.0)
        while pgid is not None:
            try: os.killpg(pgid, 0)
            except PermissionError: break
            except OSError: return
            if time.monotonic() >= deadline: break
            time.sleep(0.01)
        with contextlib.suppress(OSError): os.killpg(pgid, signal.SIGKILL) if pgid is not None else (proc.kill() if hasattr(proc, "kill") else None)
        if hasattr(proc, "wait"):
            with contextlib.suppress(Exception): proc.wait(timeout=2)

    def spawn_headless_stream_worker(
        self, fleet_id: str, worker_name: str, node: Union[FleetNode, str], *,
        brief: str = "", workspace_path: str = "", branch_name: str = "", model: str = "", effort: str = "",
        board_url: str = "", manifest: Optional[FleetManifest] = None,
        manifest_path: Optional[Union[str, Path]] = None, remote_bind_port: int = 0,
        nested_swarm: bool = False, role: str = "worker", skip_permissions: bool = True,
        resume_cid: str = "", settings_json: str = "", dispatch_seq: Optional[int] = None, skip_preflight: bool = False,
    ) -> WorkerHandle:
        """Spawn a persistent multi-turn stream-json worker and deliver token + optional brief on stdin."""
        self.ensure_broker()
        fleet_node = _resolve_fleet_node(node, manifest=manifest, manifest_path=manifest_path)
        if not skip_preflight and not (pf := preflight_node_transport(fleet_node, "headless_stream", runner=self._ssh_runner, allow_live_probe=(self._popen is _REAL_POPEN))).get("ok"):
            raise RuntimeError(str(pf.get("error") or "Missing antigravity-cli (agy) on target node."))
        is_nested, token, win_node = _is_nested_lead(nested_swarm, role), self.get_or_create_token(fleet_id), is_windows_node(fleet_node)
        argv = build_stream_ssh_command(
            fleet_node, anchor_port=self.anchor_port, remote_bind_port=remote_bind_port, workspace_path=workspace_path,
            model=model, effort=effort, runner=self._ssh_runner, use_stdin_bootstrap=True, skip_permissions=skip_permissions,
            resume_cid=resume_cid, settings_json=settings_json,
        )
        if any(token in arg for arg in argv):
            raise RuntimeError("Security invariant violated: AGYIS_FLEET_TOKEN must never appear on argv.")
        ws_exp = Path(workspace_path).expanduser() if workspace_path.strip() else None
        cwd = str(ws_exp) if (fleet_node.is_local and ws_exp is not None and ws_exp.is_dir()) else None
        popen_kw: Dict[str, Any] = {"stdin": subprocess.PIPE, "stdout": subprocess.PIPE, "stderr": subprocess.PIPE, "text": True, "bufsize": 1, "cwd": cwd}
        if self._popen is _REAL_POPEN and os.name == "posix":
            popen_kw["start_new_session"] = True
        proc = self._popen(argv, **popen_kw)
        proc_stderr = getattr(proc, "stderr", None)
        allocated_port, captured_stderr = _read_allocated_remote_port(proc_stderr) if (not fleet_node.is_local and remote_bind_port == 0 and self.anchor_port > 0 and not board_url) else (None, [])
        if (rc := proc.poll() if hasattr(proc, "poll") else None) is not None:
            detail = enrich_windows_auth_error("; ".join(captured_stderr[-5:]) or "no stderr", is_windows=win_node, stderr_tail=captured_stderr)
            raise RuntimeError(f"Worker {worker_name!r} exited immediately (rc={rc}): {detail}")
        eff_remote_port = allocated_port or (remote_bind_port if remote_bind_port > 0 else 0)
        eff_board_port = allocated_port or (remote_bind_port if remote_bind_port > 0 else self.anchor_port)
        handle = WorkerHandle(
            fleet_id=fleet_id, worker_name=worker_name, node_alias=fleet_node.alias, transport="headless_stream",
            proc=proc, stdin=getattr(proc, "stdin", None), stdout=getattr(proc, "stdout", None), stderr=proc_stderr,
            ssh_argv=list(argv), anchor_port=self.anchor_port, remote_bind_port=eff_remote_port,
            workspace_path=workspace_path, branch_name=branch_name, remote_conversation_id=resume_cid.strip(), state="starting",
            role=str(role or "worker").strip().lower() or "worker", is_windows=win_node, _waiting_clock=self._clock,
        )
        handle.stderr_tail.extend(captured_stderr)
        if is_nested:
            self.board_db.update_member_activity(fleet_id, worker_name, metadata_patch={"nested_swarm": True})
        if handle.stdin is not None:
            watch_env: Dict[str, str] = {"AGYIS_FLEET_WATCH_TOKENS": "1", **({"AGYIS_FLEET_WATCH_SUBSWARM": "1"} if is_nested else {}), **({"AGYIS_FLEET_WORKSPACE": workspace_path.strip()} if workspace_path.strip() else {})}
            bootstrap = build_bootstrap_stdin_payload(
                fleet_id=fleet_id, worker_name=worker_name, fleet_token=token, board_url=board_url or f"http://127.0.0.1:{eff_board_port}/api/board",
                extra_env=watch_env, watcher_src=load_subswarm_watcher_script(),
            )
            try:
                with handle._write_lock:
                    handle.stdin.write(bootstrap)
                    handle.stdin.flush()
            except (OSError, ValueError) as exc:
                handle.state = "failed"
                self._terminate_proc(proc)
                detail = "; ".join(list(handle.stderr_tail)[-5:])
                raise RuntimeError(f"Failed writing bootstrap to worker {worker_name!r}: {exc}" + (f" ({detail})" if detail else "")) from exc
        if eff_brief := format_nested_swarm_prompt(brief, nested_swarm=nested_swarm, role=role):
            turn_res = send_turn_to_worker(handle, eff_brief, board_db=self.board_db, dispatch_seq=dispatch_seq)
            if not turn_res.get("ok"):
                self._terminate_proc(proc)
                detail = "; ".join(list(handle.stderr_tail)[-5:])
                raise RuntimeError(str(turn_res.get("error") or "Failed sending brief") + (f" ({detail})" if detail else ""))
        self.registry.register(handle)
        if self._start_reader_threads if self._start_reader_threads is not None else (self._popen is subprocess.Popen):
            self._start_handle_reader_threads(handle)
        return handle

    def consume_worker_stream(self, handle: WorkerHandle, lines: Optional[Iterable[Union[str, bytes]]] = None) -> List[Dict[str, Any]]:
        """Consume NDJSON lines from a worker stream (or explicit iterable) and update `board_db`."""
        return [res for raw in (lines if lines is not None else (handle.stdout or ())) if (res := apply_stream_event(self.board_db, handle.fleet_id, handle.worker_name, raw, handle=handle, clock=self._clock)) is not None]

    def stop_worker(self, fleet_id: str, worker_name: str) -> Dict[str, Any]:
        """Gracefully close stdin / terminate an active worker handle and remove it from registry."""
        self.auto_resume.forget(fleet_id, worker_name)
        handle = self.registry.remove(fleet_id, worker_name)
        if handle is None:
            return {"ok": True, "stopped": False, "reason": "not_running"}
        handle.state = "stopped"
        if handle.stdin is not None:
            with contextlib.suppress(OSError):
                handle.stdin.close()
        self._terminate_proc(handle.proc)
        for t in (handle._stdout_thread, handle._stderr_thread):
            if t is not None and t.is_alive() and threading.current_thread() is not t:
                t.join(timeout=1.0)
        return {"ok": True, "stopped": True, "worker_name": worker_name, "fleet_id": fleet_id}

    def stop_fleet(self, fleet_id: str) -> Dict[str, Any]:
        """Stop all registered active worker handles for `fleet_id` without removing worktrees/branches."""
        fid = (fleet_id or "").strip()
        if not fid:
            return {"ok": True, "fleet_id": "", "stopped_count": 0, "stopped_workers": [], "results": []}
        stopped_workers, results = [], []
        for h in self.registry.list_handles(fid):
            res = self.stop_worker(fid, h.worker_name)
            results.append(res)
            if res.get("stopped"):
                stopped_workers.append(h.worker_name)
        return {"ok": True, "fleet_id": fid, "stopped_count": len(stopped_workers), "stopped_workers": stopped_workers, "results": results}

    def close_fleet(self, fleet_id: str, reason: str = "", *, post_done: bool = True, agent: str = "coordinator") -> Dict[str, Any]:
        """Close `fleet_id` in board_db and tear down all registered live handles for that fleet."""
        return self.board_db.close_fleet(fleet_id, reason=reason, post_done=post_done, agent=agent, driver=self)


def _redirect_fd_devnull(fd: int, flags: int) -> None:
    with contextlib.suppress(OSError):
        dn = os.open(os.devnull, flags)
        try:
            os.dup2(dn, fd)
        finally:
            os.close(dn)


def supervise_stream_worker(spec: Mapping[str, Any]) -> int:
    """Detached supervisor owning a headless_stream worker, its pipes, and ephemeral broker until exit."""
    fid, w_name = str(spec.get("fleet_id") or "").strip(), str(spec.get("worker_name") or "").strip()
    db = FleetBoardDB(spec.get("db_path") or None)
    max_nudges, cooldown_s = resolve_auto_resume_config(spec=spec)
    driver = FleetBoardDriver(
        db, anchor_port=None, auto_start_broker=True, start_reader_threads=True, enable_peer_relay=False,
        max_auto_nudges=max_nudges, auto_nudge_cooldown_s=cooldown_s,
    )
    stop_ev, emitted = threading.Event(), False
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(ValueError, OSError):
            signal.signal(sig, lambda _s, _f: stop_ev.set())
    try:
        handle = driver.spawn_headless_stream_worker(
            fid, w_name, str(spec.get("node") or "local"), brief=str(spec.get("brief") or ""), workspace_path=str(spec.get("workspace_path") or ""),
            branch_name=str(spec.get("branch_name") or ""), model=str(spec.get("model") or ""), effort=str(spec.get("effort") or ""),
            manifest_path=spec.get("manifest_path") or None, nested_swarm=bool(spec.get("nested_swarm", False)),
            role=str(spec.get("role") or "worker"), skip_permissions=bool(spec.get("skip_permissions", True)),
            resume_cid=str(spec.get("resume_cid") or ""), settings_json=str(spec.get("settings_json") or ""),
        )
        sys.stdout.write(json.dumps({"ok": True, "transport": "headless_stream", "supervisor_pid": os.getpid(), "handle": handle.to_summary()}, separators=(",", ":")) + "\n")
        sys.stdout.flush()
        emitted = True
        _redirect_fd_devnull(1, os.O_WRONLY)
        handle = run_supervisor_loop(
            driver, db, fid, w_name, handle, stop_ev, send_turn_fn=send_turn_to_worker,
            fallback_interval_s=float(spec.get("fallback_interval_s") or SUPERVISOR_FALLBACK_INTERVAL_S),
            sentinel_poll_s=float(spec.get("sentinel_poll_s") or SUPERVISOR_SENTINEL_POLL_S),
        )
        for t in (handle._stdout_thread, handle._stderr_thread):
            if t is not None and t.is_alive():
                t.join(timeout=2.0)
        if stop_ev.is_set():
            driver.stop_worker(fid, w_name)
        return 0
    except Exception as exc:  # noqa: BLE001 — report launch failure to parent CLI cleanly
        if not emitted:
            sys.stdout.write(json.dumps({"ok": False, "transport": "headless_stream", "error": str(exc)}, separators=(",", ":")) + "\n")
            sys.stdout.flush()
        return 1
    finally:
        driver.close()


__all__ = [
    "AutoResumeTracker", "ClockFn", "DEFAULT_ANCHOR_BROKER_PORT", "DEFAULT_AUTO_NUDGE_COOLDOWN_S",
    "DEFAULT_MAX_AUTO_NUDGES", "DEFAULT_WAKEUP_WINDOW_SECONDS", "FleetBoardDriver", "LsSenderFn",
    "MAX_ACTIVE_WORKERS", "MAX_FLEET_TOKENS", "MAX_PENDING_WAKE_EVENTS", "MAX_STDERR_TAIL", "PopenFactory",
    "REMOTE_PATH_EXPORT", "WakeupCoalescer", "WorkerHandle", "WorkerRegistry", "_read_allocated_remote_port",
    "apply_stream_event", "build_bootstrap_stdin_payload", "build_reverse_tunnel_args", "build_stream_ssh_command",
    "dispatch_visible_worker", "format_nested_swarm_prompt", "generate_fleet_token", "ingest_cloud_4b_status",
    "load_subswarm_watcher_script", "parse_stream_json_event", "resolve_auto_resume_config", "send_turn_to_worker",
    "supervise_stream_worker",
]

if __name__ == "__main__":
    raw_spec = sys.stdin.readline().strip()
    _redirect_fd_devnull(0, os.O_RDONLY)
    raise SystemExit(supervise_stream_worker(json.loads(raw_spec) if raw_spec else {}))

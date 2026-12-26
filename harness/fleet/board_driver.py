# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Persistent Multi-Turn Stream-JSON SSH Worker Driver & Reactive Wakeups (v2.2 F2 + F4).

Drives remote Ring 3 workers over a single multiplexed SSH pipe running
`agy --input-format stream-json --output-format stream-json` (keeping remote prompt
cache warm across turns), bridges board ingress over `-R 127.0.0.1:0:127.0.0.1:<port>`
with `AGYIS_FLEET_TOKEN` delivered strictly via stdin JSON (never on process argv),
supports `visible` remote dispatch + Ring 4B status ingestion, and coalesces
zero-token Anchor coordinator wakeups (Desktop LS push + CLI wait-event fallback).
"""

from __future__ import annotations

from collections import OrderedDict, deque
from dataclasses import dataclass, field
import io
import json
import os
from pathlib import Path
import re
import secrets
import select
import shlex
import subprocess
import threading
import time
from typing import Any, Callable, Dict, IO, Iterable, List, Mapping, Optional, Sequence, Tuple, Union

from harness.fleet.board_client import discover_active_broker, read_token_map, register_fleet_token, resolve_token_file_path
from harness.fleet.board_db import FleetBoardDB
from harness.fleet.board_server import FleetBoardServer, start_ephemeral_broker
from harness.fleet.board_wakeups import (
    ClockFn, DEFAULT_WAKEUP_WINDOW_SECONDS, LsSenderFn, MAX_FLEET_TOKENS, MAX_PENDING_WAKE_EVENTS, WakeupCoalescer,
)
from harness.fleet.cloud import CliRunner, poll_cloud_4b_job
from harness.fleet.dispatch import LocalExecRunner, dispatch_task
from harness.fleet.jobs_db import FleetJobsDB
from harness.fleet.manifest import FleetManifest, FleetNode, load_manifest
from harness.fleet.quota import UsageRunner
from harness.policy.models import AgyisPolicy
from harness.remote.runner import RemoteRunner
from harness.utils.state import utc_now_iso

MAX_ACTIVE_WORKERS = 64
MAX_STDERR_TAIL = 64
DEFAULT_ANCHOR_BROKER_PORT = 40625
REMOTE_PATH_EXPORT = 'export PATH="$HOME/.local/bin:$HOME/.gemini/antigravity/bin:$PATH"'

PopenFactory = Callable[..., Any]

_ALLOCATED_PORT_RE = re.compile(r"Allocated port (\d+)\b")

# Zero-buffering fd-0 bootstrapper: reads 1 stdin JSON line, exports AGYIS_FLEET_*
# vars (never on process argv), prepends user bin dirs to PATH, then execvp's target CLI.
_REMOTE_STDIN_ENV_EXEC = (
    "import json,os,sys;b=bytearray()\n"
    "while True:\n c=os.read(0,1)\n if not c or c==b'\\n': break\n b.extend(c)\n"
    "p=json.loads(b.decode('utf-8')) if b else {};"
    "os.environ.update({str(k):str(v) for k,v in (p.get('env') or {}).items()});"
    "h=os.environ.get('HOME') or os.path.expanduser('~');"
    "bins=[os.path.join(h,'.local','bin'),os.path.join(h,'.gemini','antigravity','bin')];"
    "cur=[x for x in os.environ.get('PATH','').split(os.pathsep) if x];"
    "os.environ['PATH']=os.pathsep.join(bins+[x for x in cur if x not in bins]);"
    "os.execvp(sys.argv[1],sys.argv[1:])"
)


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
    *, fleet_id: str, worker_name: str, fleet_token: str, board_url: str = "", extra_env: Optional[Mapping[str, str]] = None,
) -> str:
    """Build single-line JSON stdin bootstrap payload carrying AGYIS_FLEET_TOKEN off argv."""
    env_map: Dict[str, str] = {"AGYIS_FLEET_ID": str(fleet_id), "AGYIS_FLEET_WORKER": str(worker_name), "AGYIS_FLEET_TOKEN": str(fleet_token)}
    if board_url and str(board_url).strip():
        env_map["AGYIS_FLEET_BOARD_URL"] = str(board_url).strip()
    if extra_env:
        env_map.update({str(k).strip(): str(v) for k, v in extra_env.items() if str(k).strip()})
    return json.dumps({"event": "fleet_bootstrap", "env": env_map}, separators=(",", ":")) + "\n"


def build_stream_ssh_command(
    node: FleetNode, *, anchor_port: int = DEFAULT_ANCHOR_BROKER_PORT, remote_bind_port: int = 0,
    workspace_path: str = "", model: str = "", effort: str = "", agy_bin: str = "agy",
    runner: Optional[RemoteRunner] = None, use_stdin_bootstrap: bool = True,
) -> List[str]:
    """Build persistent multi-turn `agy --input-format stream-json --output-format stream-json` argv.

    Security invariant: `AGYIS_FLEET_TOKEN` is NEVER accepted or placed on argv.
    """
    agy_argv: List[str] = [agy_bin, "--input-format", "stream-json", "--output-format", "stream-json"]
    if model and model.strip():
        agy_argv.extend(["--model", model.strip()])
    if effort and effort.strip():
        agy_argv.extend(["--effort", effort.strip()])

    exec_tokens = ["python3", "-s", "-c", _REMOTE_STDIN_ENV_EXEC, *agy_argv] if use_stdin_bootstrap else agy_argv
    if node.is_local:
        return exec_tokens

    remote_exec = shlex.join(exec_tokens)
    body = f"cd {shlex.quote(workspace_path.strip())} && exec {remote_exec}" if workspace_path.strip() else f"exec {remote_exec}"
    remote_cmd = f"{REMOTE_PATH_EXPORT}; {body}"
    eff_runner = runner or RemoteRunner(default_timeout=30)
    extra_opts: List[str] = ["-T"]
    if anchor_port > 0:
        extra_opts.extend(build_reverse_tunnel_args(anchor_port, remote_bind_port=remote_bind_port))
    return eff_runner.build_command(
        target=node.ssh_host, remote_cmd=remote_cmd, port=node.ssh_port, extra_options=extra_opts, login_shell=True
    )


def _match_allocated_port(line: str) -> Optional[int]:
    m = _ALLOCATED_PORT_RE.search(line)
    port = int(m.group(1)) if m else 0
    return port if 1 <= port <= 65535 else None


def _read_allocated_remote_port(stderr: Optional[IO[Any]], *, timeout: float = 5.0) -> Tuple[Optional[int], List[str]]:
    """Parse `Allocated port <N>` from SSH stderr (real OS fd via select, or non-blocking mock stream)."""
    captured: List[str] = []
    if stderr is None:
        return None, captured
    try:
        cand = stderr.fileno()
        fd: Optional[int] = cand if isinstance(cand, int) and cand >= 0 else None
    except (AttributeError, io.UnsupportedOperation, ValueError, OSError):
        fd = None

    if fd is None:
        try:
            for raw in stderr:
                line = (raw.decode("utf-8", errors="replace") if isinstance(raw, (bytes, bytearray)) else str(raw)).rstrip("\r\n")
                captured.append(line)
                port = _match_allocated_port(line)
                if port is not None:
                    return port, captured
        except (OSError, ValueError):
            pass
        return None, captured

    deadline, buf = time.monotonic() + max(0.0, float(timeout)), bytearray()

    def _flush_buf() -> Optional[int]:
        if not buf:
            return None
        line = buf.decode("utf-8", errors="replace").rstrip("\r\n")
        buf.clear()
        captured.append(line)
        return _match_allocated_port(line)

    while True:
        try:
            ready, _, _ = select.select([fd], [], [], max(0.0, deadline - time.monotonic()))
        except InterruptedError:
            continue
        except (OSError, ValueError):
            break
        if not ready:
            break
        try:
            ch = os.read(fd, 1)
        except (OSError, ValueError):
            break
        if not ch:
            port = _flush_buf()
            return (port, captured) if port is not None else (None, captured)
        if ch == b"\n" or len(buf) >= 16384:
            if ch != b"\n":
                buf.extend(ch)
            line = buf.decode("utf-8", errors="replace").rstrip("\r\n")
            buf.clear()
            captured.append(line)
            port = _match_allocated_port(line)
            if port is not None:
                return port, captured
            if time.monotonic() >= deadline:
                break
        else:
            buf.extend(ch)
    port = _flush_buf()
    return (port, captured) if port is not None else (None, captured)


def _first_nonempty_str(*values: Any) -> str:
    return next((v.strip() for v in values if isinstance(v, str) and v.strip()), "")


def _first_nonneg_int(*values: Any) -> Optional[int]:
    return next((max(0, v) for v in values if isinstance(v, int) and not isinstance(v, bool)), None)


def _extract_error_text(raw_err: Any) -> str:
    if isinstance(raw_err, dict):
        return _first_nonempty_str(raw_err.get("message"), raw_err.get("error")) or str(raw_err).strip()
    return str(raw_err).strip() if raw_err else ""


def parse_stream_json_event(raw_line: Union[str, bytes]) -> Optional[Dict[str, Any]]:
    """Parse one NDJSON line from `agy --output-format stream-json` into a normalized event dict."""
    text = (raw_line.decode("utf-8", errors="replace") if isinstance(raw_line, (bytes, bytearray)) else str(raw_line or "")).strip()
    if not text or not text.startswith("{"):
        return None
    try:
        obj = json.loads(text)
    except json.JSONDecodeError:
        return None
    if not isinstance(obj, dict):
        return None

    raw_kind = str(obj.get("event") or obj.get("type") or "").strip().lower()
    nested = obj.get("result") if isinstance(obj.get("result"), dict) else {}
    usage = (
        obj.get("usage")
        if isinstance(obj.get("usage"), dict) and obj.get("usage")
        else (nested.get("usage") if isinstance(nested.get("usage"), dict) else {})
    )
    tokens_used = _first_nonneg_int(
        obj.get("tokens_used"), obj.get("total_tokens"), nested.get("tokens_used"), nested.get("total_tokens"), usage.get("total_tokens")
    )
    if tokens_used is None:
        inp = _first_nonneg_int(usage.get("input_tokens"), obj.get("input_tokens"), nested.get("input_tokens"))
        out = _first_nonneg_int(usage.get("output_tokens"), obj.get("output_tokens"), nested.get("output_tokens"))
        if inp is not None and out is not None:
            tokens_used = inp + out

    steps = _first_nonneg_int(
        obj.get("steps"), obj.get("step"), obj.get("step_index"), nested.get("steps"), nested.get("step"), nested.get("step_index")
    )
    base = {
        "conversation_id": _first_nonempty_str(obj.get("conversation_id"), obj.get("session_id"), nested.get("conversation_id"), nested.get("session_id")),
        "model": _first_nonempty_str(obj.get("model"), nested.get("model")),
        "steps": steps, "tokens_used": tokens_used, "raw": obj,
    }
    if raw_kind in {"init", "session_init", "system"}:
        return {"kind": "init", "state": "working", "activity": (_first_nonempty_str(obj.get("activity")) or "session initialized")[:240], **base}
    if raw_kind in {"step_update", "step", "progress", "tool_use", "assistant"}:
        tool_name = _first_nonempty_str(obj.get("tool"), obj.get("tool_name"))
        summary = _first_nonempty_str(obj.get("activity"), obj.get("summary"), obj.get("status")) or (f"tool: {tool_name}" if tool_name else "working")
        return {"kind": "step_update", "state": "working", "activity": summary[:240], **base}
    if raw_kind in {"result", "turn_complete", "done"}:
        err_val = _extract_error_text(obj.get("error") or nested.get("error"))
        status_val = _first_nonempty_str(nested.get("status"), obj.get("status")).lower()
        is_err = bool(obj.get("is_error") or nested.get("is_error") or err_val or status_val in {"error", "failed", "failure"})
        raw_str_result = obj.get("result") if isinstance(obj.get("result"), str) else ""
        summary = _first_nonempty_str(
            nested.get("response"), nested.get("summary"), nested.get("text"), raw_str_result, obj.get("summary"), obj.get("text"), err_val
        )
        res_ev: Dict[str, Any] = {
            "kind": "result", "state": "stopped" if is_err else "waiting", "is_error": is_err,
            "activity": (summary or ("turn failed" if is_err else "turn complete; waiting"))[:240], **base,
        }
        if is_err and err_val:
            res_ev["error"] = err_val[:400]
        return res_ev
    if raw_kind in {"error", "fatal", "exception"}:
        err_msg = _extract_error_text(obj.get("error") or obj.get("message")) or "stream error"
        return {"kind": "error", "state": "stopped", "is_error": True, "activity": f"error: {err_msg}"[:240], "error": err_msg[:400], **base}
    return None


def apply_stream_event(
    board_db: FleetBoardDB,
    fleet_id: str,
    worker_name: str,
    event: Union[str, bytes, Mapping[str, Any]],
    *,
    handle: Optional[WorkerHandle] = None,
) -> Optional[Dict[str, Any]]:
    """Ingest a stream-json event (raw line or parsed dict) into `board_db.update_member_activity`."""
    parsed = parse_stream_json_event(event) if isinstance(event, (str, bytes, bytearray)) else dict(event)
    if not parsed:
        return None
    kind, state = str(parsed.get("kind") or ""), str(parsed.get("state") or "working")
    activity, steps, tokens_used = str(parsed.get("activity") or ""), parsed.get("steps"), parsed.get("tokens_used")
    conv_id, model = str(parsed.get("conversation_id") or ""), str(parsed.get("model") or "")

    if handle is not None:
        handle.state = state
        handle.last_event_at = utc_now_iso(strip_microseconds=True)
        if conv_id:
            handle.remote_conversation_id = conv_id
        if isinstance(steps, int):
            handle.steps = max(handle.steps, steps)
        elif kind == "step_update":
            handle.steps += 1
            steps = handle.steps
        elif kind == "result" and handle.steps == 0:
            handle.steps = 1
            steps = 1
        if isinstance(tokens_used, int):
            handle.tokens_used = max(handle.tokens_used, tokens_used)
        if parsed.get("error"):
            handle.last_error = str(parsed["error"])

    meta_patch = {"last_event_kind": kind} if kind else None
    if parsed.get("error"):
        meta_patch = {**(meta_patch or {}), "last_error": str(parsed["error"])[:300]}

    updated = board_db.update_member_activity(
        fleet_id, worker_name, state=state, activity=activity or None,
        steps=steps if isinstance(steps, int) else None,
        tokens_used=tokens_used if isinstance(tokens_used, int) else None,
        conversation_id=conv_id or None, model=model or None, metadata_patch=meta_patch,
    )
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
    turns_sent: int = 0
    steps: int = 0
    tokens_used: int = 0
    last_error: str = ""
    started_at: str = field(default_factory=lambda: utc_now_iso(strip_microseconds=True))
    last_event_at: str = field(default_factory=lambda: utc_now_iso(strip_microseconds=True))
    _write_lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)
    _stdout_thread: Optional[threading.Thread] = field(default=None, repr=False, compare=False)
    _stderr_thread: Optional[threading.Thread] = field(default=None, repr=False, compare=False)

    @property
    def key(self) -> Tuple[str, str]:
        return (self.fleet_id, self.worker_name)

    def is_alive(self) -> bool:
        if self.state in {"stopped", "killed", "failed"}:
            return False
        if self.proc is not None and hasattr(self.proc, "poll"):
            return self.proc.poll() is None
        return self.stdin is not None or self.transport in {"visible", "cloud_4b"}

    def to_summary(self) -> Dict[str, Any]:
        return {
            "fleet_id": self.fleet_id, "worker_name": self.worker_name, "node_alias": self.node_alias,
            "transport": self.transport, "state": self.state, "alive": self.is_alive(),
            "turns_sent": self.turns_sent, "steps": self.steps, "tokens_used": self.tokens_used,
            "remote_conversation_id": self.remote_conversation_id, "remote_job_id": self.remote_job_id,
            "workspace_path": self.workspace_path, "branch_name": self.branch_name,
            "remote_bind_port": self.remote_bind_port,
            "started_at": self.started_at, "last_event_at": self.last_event_at,
        }


def send_turn_to_worker(
    worker_handle: WorkerHandle,
    content: str,
    *,
    board_db: Optional[FleetBoardDB] = None,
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
    line = json.dumps(payload_obj, separators=(",", ":")) + "\n"
    try:
        with worker_handle._write_lock:
            stream.write(line)
            stream.flush()
            worker_handle.turns_sent += 1
            worker_handle.state = "working"
            worker_handle.last_event_at = utc_now_iso(strip_microseconds=True)
    except (OSError, ValueError) as exc:
        worker_handle.state = "stopped"
        worker_handle.last_error = str(exc)
        return {"ok": False, "worker": worker_handle.worker_name, "error": f"Failed writing turn to stdin: {exc}"}

    if board_db is not None:
        board_db.update_member_activity(
            worker_handle.fleet_id, worker_handle.worker_name,
            state="working", activity=f"turn #{worker_handle.turns_sent}: {str(content).strip()[:100]}",
        )
    return {"ok": True, "fleet_id": worker_handle.fleet_id, "worker": worker_handle.worker_name, "turns_sent": worker_handle.turns_sent, "payload": payload_obj}


class WorkerRegistry:
    """Thread-safe bounded in-memory registry of active fleet worker handles (<= MAX_ACTIVE_WORKERS)."""

    def __init__(self, max_workers: int = MAX_ACTIVE_WORKERS) -> None:
        self.max_workers = max(1, min(int(max_workers), MAX_ACTIVE_WORKERS))
        self._handles: OrderedDict[Tuple[str, str], WorkerHandle] = OrderedDict()
        self._lock = threading.RLock()

    def __len__(self) -> int:
        with self._lock:
            return len(self._handles)

    def register(self, handle: WorkerHandle) -> WorkerHandle:
        """Register or replace a worker handle, enforcing the strict MAX_ACTIVE_WORKERS bound."""
        with self._lock:
            if handle.key in self._handles:
                self._handles.move_to_end(handle.key)
                self._handles[handle.key] = handle
                return handle
            if len(self._handles) >= self.max_workers:
                for k in [k for k, h in self._handles.items() if not h.is_alive()]:
                    del self._handles[k]
                    if len(self._handles) < self.max_workers:
                        break
            if len(self._handles) >= self.max_workers:
                raise RuntimeError(f"Active worker handle registry cap reached ({self.max_workers}/{MAX_ACTIVE_WORKERS}).")
            self._handles[handle.key] = handle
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
    force: bool = False, manifest: Optional[FleetManifest] = None, manifest_path: Optional[Union[str, Path]] = None,
    policy: Optional[AgyisPolicy] = None, jobs_db: Optional[FleetJobsDB] = None, runner: Optional[RemoteRunner] = None,
    local_runner: Optional[LocalExecRunner] = None, usage_runner: Optional[UsageRunner] = None, registry: Optional[WorkerRegistry] = None,
) -> Dict[str, Any]:
    """Bridge `--visible` remote workers via `harness.fleet.dispatch.dispatch_task` into `board_db`."""
    res = dispatch_task(
        node_alias, prompt=brief, mode="visible", model=model, effort=effort, force=force,
        repo_root=workspace_path or None, title=f"Fleet {fleet_id}: {worker_name}",
        manifest=manifest, manifest_path=manifest_path, policy=policy, db=jobs_db,
        runner=runner, local_runner=local_runner, usage_runner=usage_runner,
    )
    ok = bool(res.get("ok"))
    remote_cid = str(res.get("remote_conversation_id") or "")
    job_obj = res.get("job") if isinstance(res.get("job"), dict) else {}
    job_id = str(job_obj.get("job_id") or "")
    state = "working" if ok else "stopped"
    activity = (
        f"visible dispatch ({remote_cid[:8]})" if ok and remote_cid
        else ("visible dispatch active" if ok else f"visible dispatch failed: {str(res.get('error') or '')[:120]}")
    )
    member = board_db.update_member_activity(
        fleet_id, worker_name, state=state, activity=activity, conversation_id=remote_cid or None,
        metadata_patch={"visible_job_id": job_id, "effective_mode": res.get("effective_mode", "visible")},
    )
    handle = WorkerHandle(
        fleet_id=fleet_id, worker_name=worker_name, node_alias=node_alias, transport="visible",
        workspace_path=workspace_path, branch_name=branch_name, remote_conversation_id=remote_cid,
        remote_job_id=job_id, state=state,
    )
    if registry is not None and ok:
        registry.register(handle)
    return {
        "ok": ok, "fleet_id": fleet_id, "worker_name": worker_name, "transport": "visible",
        "remote_conversation_id": remote_cid, "job_id": job_id, "member": member,
        "handle": handle.to_summary(), "dispatch": res, "error": res.get("error"),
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
    tokens_used = int(job.get("tokens_used") or 0)
    branch_or_pr, env_id = str(job.get("branch_or_pr") or ""), str(job.get("environment_id") or "")
    activity = f"cloud_4b {raw_status}" + (f" ({branch_or_pr})" if branch_or_pr else "")

    member = board_db.update_member_activity(
        fleet_id, worker_name, state=state_map.get(raw_status, "working"), activity=activity, tokens_used=tokens_used,
        metadata_patch={"remote_job_id": job_id, "cloud_status": raw_status, "branch_or_pr": branch_or_pr, "environment_id": env_id},
    )
    posted_msg: Optional[Dict[str, Any]] = None
    if post_on_terminal and raw_status in {"completed", "failed"}:
        tag = "[done]" if raw_status == "completed" else "[stall]"
        detail = f"@coordinator {tag} Ring 4B job {job_id} {raw_status}" + (f" ({branch_or_pr})" if branch_or_pr else "")
        posted_msg = board_db.post_message(fleet_id, worker_name, detail)
    return {
        "ok": True, "fleet_id": fleet_id, "worker_name": worker_name, "job_id": job_id,
        "cloud_status": raw_status, "member": member, "posted_message": posted_msg, "job": job,
    }


class FleetBoardDriver:
    """Anchor supervisor coordinating persistent stream workers, brokers, tokens, and reactive wakeups."""

    def __init__(
        self, board_db: FleetBoardDB, *, anchor_port: Optional[int] = None, max_workers: int = MAX_ACTIVE_WORKERS,
        popen_factory: Optional[PopenFactory] = None, ssh_runner: Optional[RemoteRunner] = None,
        wakeup_coalescer: Optional[WakeupCoalescer] = None, broker_file: Optional[Union[str, Path]] = None,
        token_file: Optional[Union[str, Path]] = None, auto_start_broker: bool = False,
        persist_tokens: bool = True, start_reader_threads: Optional[bool] = None,
    ) -> None:
        self.board_db = board_db
        self._explicit_anchor_port = anchor_port is not None
        self.anchor_port = int(anchor_port) if anchor_port is not None else DEFAULT_ANCHOR_BROKER_PORT
        self.registry = WorkerRegistry(max_workers=max_workers)
        self._popen: PopenFactory = popen_factory or subprocess.Popen
        self._ssh_runner = ssh_runner or RemoteRunner(default_timeout=30)
        self.wakeup = wakeup_coalescer or WakeupCoalescer(board_db=board_db)
        self._broker_file = broker_file
        self._token_file = token_file
        self._auto_start_broker = bool(auto_start_broker)
        self._persist_tokens = bool(persist_tokens)
        self._start_reader_threads = start_reader_threads
        self._ephemeral_broker: Optional[FleetBoardServer] = None
        self._fleet_tokens: OrderedDict[str, str] = OrderedDict()
        self._lock = threading.RLock()

    def ensure_broker(self) -> Dict[str, Any]:
        """Resolve explicit port, discover active sidecar broker, or auto-start ephemeral broker."""
        if self._explicit_anchor_port:
            return {"port": self.anchor_port, "mode": "explicit"}
        found = discover_active_broker(self._broker_file, verify_health=True)
        if found is not None:
            self.anchor_port = int(found["port"])
            return found
        if self._auto_start_broker:
            with self._lock:
                if self._ephemeral_broker is None or getattr(self._ephemeral_broker, "_stopped", False):
                    self._ephemeral_broker = start_ephemeral_broker(
                        board_db=self.board_db, broker_file=self._broker_file, token_file=self._token_file
                    )
                self.anchor_port = int(self._ephemeral_broker.port)
                url = self._ephemeral_broker.url
            return {"port": self.anchor_port, "mode": "ephemeral", "url": url}
        return {"port": self.anchor_port, "mode": "default"}

    def close(self) -> None:
        """Stop any ephemeral broker started by this driver."""
        with self._lock:
            broker = self._ephemeral_broker
            self._ephemeral_broker = None
        if broker is not None:
            broker.stop()

    def get_or_create_token(self, fleet_id: str) -> str:
        """Return existing or freshly generated 256-bit per-fleet bearer token (persisted when enabled)."""
        fid = (fleet_id or "").strip()
        if not fid:
            raise ValueError("fleet_id must not be empty.")
        with self._lock:
            tok = self._fleet_tokens.get(fid)
            if tok is not None:
                self._fleet_tokens.move_to_end(fid)
                return tok
            loaded = False
            if self._persist_tokens:
                persisted = read_token_map(resolve_token_file_path(self._token_file)).get(fid)
                if persisted:
                    tok, loaded = persisted, True
            if tok is None:
                tok = generate_fleet_token()
            self._fleet_tokens[fid] = tok
            while len(self._fleet_tokens) > MAX_FLEET_TOKENS:
                self._fleet_tokens.popitem(last=False)
        if self._persist_tokens and not loaded:
            register_fleet_token(fid, tok, token_file=self._token_file)
        return tok

    def _start_handle_reader_threads(self, handle: WorkerHandle) -> None:
        """Start daemon threads draining worker stdout (live DB updates) and stderr (bounded tail)."""
        if handle.stdout is not None:
            def _drain_stdout() -> None:
                try:
                    for raw in handle.stdout or ():
                        try:
                            apply_stream_event(self.board_db, handle.fleet_id, handle.worker_name, raw, handle=handle)
                        except Exception:  # noqa: BLE001 — keep draining pipe to avoid deadlock
                            pass
                except (OSError, ValueError):
                    pass
                if handle.state in {"starting", "working"}:
                    handle.state = "stopped"
                    handle.last_event_at = utc_now_iso(strip_microseconds=True)
                    try:
                        self.board_db.update_member_activity(
                            handle.fleet_id, handle.worker_name, state="stopped", activity="stream closed"
                        )
                    except Exception:  # noqa: BLE001
                        pass

            t_out = threading.Thread(target=_drain_stdout, name=f"agyis-worker-out-{handle.worker_name}", daemon=True)
            handle._stdout_thread = t_out
            t_out.start()

        if handle.stderr is not None:
            def _drain_stderr() -> None:
                try:
                    for raw in handle.stderr or ():
                        line = (raw.decode("utf-8", errors="replace") if isinstance(raw, (bytes, bytearray)) else str(raw)).rstrip("\r\n")
                        handle.stderr_tail.append(line)
                except (OSError, ValueError):
                    pass

            t_err = threading.Thread(target=_drain_stderr, name=f"agyis-worker-err-{handle.worker_name}", daemon=True)
            handle._stderr_thread = t_err
            t_err.start()

    def spawn_headless_stream_worker(
        self, fleet_id: str, worker_name: str, node: Union[FleetNode, str], *,
        brief: str = "", workspace_path: str = "", branch_name: str = "", model: str = "", effort: str = "",
        board_url: str = "", manifest: Optional[FleetManifest] = None,
        manifest_path: Optional[Union[str, Path]] = None, remote_bind_port: int = 0,
    ) -> WorkerHandle:
        """Spawn a persistent multi-turn stream-json worker and deliver token + optional brief on stdin."""
        self.ensure_broker()
        if isinstance(node, FleetNode):
            fleet_node = node
        else:
            alias = str(node)
            loaded = manifest or load_manifest(manifest_path, missing_ok=True)
            fleet_node = loaded.get_node(alias) or FleetNode(
                alias=alias, ssh_host="localhost" if alias in {"local", "localhost"} else alias, is_local=alias in {"local", "localhost"}
            )
        token = self.get_or_create_token(fleet_id)
        argv = build_stream_ssh_command(
            fleet_node, anchor_port=self.anchor_port, remote_bind_port=remote_bind_port,
            workspace_path=workspace_path, model=model, effort=effort, runner=self._ssh_runner, use_stdin_bootstrap=True,
        )
        if any(token in arg for arg in argv):
            raise RuntimeError("Security invariant violated: AGYIS_FLEET_TOKEN must never appear on argv.")

        cwd = workspace_path if (fleet_node.is_local and workspace_path and Path(workspace_path).is_dir()) else None
        proc = self._popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1, cwd=cwd)
        proc_stderr = getattr(proc, "stderr", None)
        allocated_port: Optional[int] = None
        captured_stderr: List[str] = []
        if not fleet_node.is_local and remote_bind_port == 0 and self.anchor_port > 0 and not board_url:
            allocated_port, captured_stderr = _read_allocated_remote_port(proc_stderr)
        eff_remote_port = allocated_port or (remote_bind_port if remote_bind_port > 0 else 0)
        eff_board_port = allocated_port or (remote_bind_port if remote_bind_port > 0 else self.anchor_port)

        handle = WorkerHandle(
            fleet_id=fleet_id, worker_name=worker_name, node_alias=fleet_node.alias, transport="headless_stream",
            proc=proc, stdin=getattr(proc, "stdin", None), stdout=getattr(proc, "stdout", None),
            stderr=proc_stderr, ssh_argv=list(argv), anchor_port=self.anchor_port,
            remote_bind_port=eff_remote_port, workspace_path=workspace_path,
            branch_name=branch_name, state="starting",
        )
        for ln in captured_stderr:
            handle.stderr_tail.append(ln)
        self.registry.register(handle)

        if handle.stdin is not None:
            bootstrap = build_bootstrap_stdin_payload(
                fleet_id=fleet_id, worker_name=worker_name, fleet_token=token,
                board_url=board_url or f"http://127.0.0.1:{eff_board_port}/api/board",
            )
            with handle._write_lock:
                handle.stdin.write(bootstrap)
                handle.stdin.flush()

        if brief and brief.strip():
            send_turn_to_worker(handle, brief.strip(), board_db=self.board_db)

        should_start_threads = (
            self._start_reader_threads if self._start_reader_threads is not None else (self._popen is subprocess.Popen)
        )
        if should_start_threads:
            self._start_handle_reader_threads(handle)
        return handle

    def consume_worker_stream(self, handle: WorkerHandle, lines: Optional[Iterable[Union[str, bytes]]] = None) -> List[Dict[str, Any]]:
        """Consume NDJSON lines from a worker stream (or explicit iterable) and update `board_db`."""
        ingested: List[Dict[str, Any]] = []
        for raw_line in (lines if lines is not None else (handle.stdout or ())):
            res = apply_stream_event(self.board_db, handle.fleet_id, handle.worker_name, raw_line, handle=handle)
            if res is not None:
                ingested.append(res)
        return ingested

    def stop_worker(self, fleet_id: str, worker_name: str) -> Dict[str, Any]:
        """Gracefully close stdin / terminate an active worker handle and remove it from registry."""
        handle = self.registry.remove(fleet_id, worker_name)
        if handle is None:
            return {"ok": True, "stopped": False, "reason": "not_running"}
        handle.state = "stopped"
        if handle.stdin is not None:
            try:
                handle.stdin.close()
            except OSError:
                pass
        if handle.proc is not None:
            if hasattr(handle.proc, "terminate"):
                try:
                    handle.proc.terminate()
                except OSError:
                    pass
            if hasattr(handle.proc, "wait"):
                try:
                    handle.proc.wait(timeout=2)
                except Exception:  # noqa: BLE001
                    if hasattr(handle.proc, "kill"):
                        try:
                            handle.proc.kill()
                        except OSError:
                            pass
        for t in (handle._stdout_thread, handle._stderr_thread):
            if t is not None and t.is_alive() and threading.current_thread() is not t:
                t.join(timeout=1.0)
        return {"ok": True, "stopped": True, "worker_name": worker_name, "fleet_id": fleet_id}


__all__ = [
    "ClockFn", "DEFAULT_ANCHOR_BROKER_PORT", "DEFAULT_WAKEUP_WINDOW_SECONDS", "FleetBoardDriver",
    "LsSenderFn", "MAX_ACTIVE_WORKERS", "MAX_FLEET_TOKENS", "MAX_PENDING_WAKE_EVENTS",
    "MAX_STDERR_TAIL", "PopenFactory", "REMOTE_PATH_EXPORT", "WakeupCoalescer", "WorkerHandle",
    "WorkerRegistry", "_read_allocated_remote_port", "apply_stream_event",
    "build_bootstrap_stdin_payload", "build_reverse_tunnel_args", "build_stream_ssh_command",
    "dispatch_visible_worker", "generate_fleet_token", "ingest_cloud_4b_status",
    "parse_stream_json_event", "send_turn_to_worker",
]

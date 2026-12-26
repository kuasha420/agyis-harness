# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Persistent Multi-Turn Stream-JSON SSH Worker Driver & Reactive Wakeups (v2.2 F2 + F4)."""

from __future__ import annotations

from collections import OrderedDict, deque
import contextlib
from dataclasses import dataclass, field
import importlib.resources
import io
import json
import os
from pathlib import Path
import re
import secrets
import select
import shlex
import signal
import subprocess
import sys
import threading
import time
from typing import Any, Callable, Dict, IO, Iterable, List, Mapping, Optional, Tuple, Union

from harness.fleet.board_client import discover_active_broker, read_token_map, register_fleet_token, resolve_token_file_path
from harness.fleet.board_db import FleetBoardDB
from harness.fleet.board_mentions import resolve_wake_targets
from harness.fleet.board_server import start_ephemeral_broker
from harness.fleet.board_wakeups import ClockFn, DEFAULT_WAKEUP_WINDOW_SECONDS, LsSenderFn, MAX_FLEET_TOKENS, MAX_PENDING_WAKE_EVENTS, WakeupCoalescer
from harness.fleet.cloud import CliRunner, poll_cloud_4b_job
from harness.fleet.dispatch import LocalExecRunner, dispatch_task
from harness.fleet.jobs_db import FleetJobsDB
from harness.fleet.manifest import FleetManifest, FleetNode, load_manifest
from harness.fleet.peer_relay import DEFAULT_RELAY_POLL_INTERVAL_S, PeerWakeupRelay
from harness.fleet.quota import UsageRunner
from harness.policy.models import AgyisPolicy
from harness.remote.runner import RemoteRunner
from harness.utils.state import utc_now_iso

MAX_ACTIVE_WORKERS, MAX_STDERR_TAIL, DEFAULT_ANCHOR_BROKER_PORT = 64, 64, 40625
REMOTE_PATH_EXPORT = 'export PATH="$PATH:$HOME/.local/bin:$HOME/.gemini/antigravity/bin"'
PopenFactory = Callable[..., Any]
_ALLOCATED_PORT_RE = re.compile(r"Allocated port (\d+)\b")
_SWARM_PREFIX_RE = re.compile(r"^/swarm(?:\s|$)", re.IGNORECASE)
_MENTION_SWARM_RE = re.compile(r"^(@[a-z0-9][a-z0-9_-]*)\s+/swarm(?:\s+|$)", re.IGNORECASE)

# Zero-buffering fd-0 bootstrapper: reads 1 stdin JSON line, exports env vars off argv,
# appends missing user bin dirs to PATH, spawns optional sub-swarm watcher, then execvp's target CLI.
_REMOTE_STDIN_ENV_EXEC = (
    "import json,os,subprocess,sys;b=bytearray()\n"
    "while True:\n c=os.read(0,1)\n if not c or c==b'\\n': break\n b.extend(c)\n"
    "p=json.loads(b.decode('utf-8')) if b else {};"
    "os.environ.update({str(k):str(v) for k,v in (p.get('env') or {}).items()});"
    "h=os.environ.get('HOME') or os.path.expanduser('~');"
    "bins=[os.path.join(h,'.local','bin'),os.path.join(h,'.gemini','antigravity','bin')];"
    "cur=[x for x in os.environ.get('PATH','').split(os.pathsep) if x];"
    "os.environ['PATH']=os.pathsep.join(cur+[x for x in bins if x not in cur]);"
    "w=p.get('watcher_src') or ''\n"
    "if os.environ.get('AGYIS_FLEET_WATCH_SUBSWARM')=='1' and w:\n"
    " os.environ['AGYIS_FLEET_PARENT_PID']=str(os.getpid());subprocess.Popen([sys.executable,'-s','-c',str(w)],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,close_fds=True)\n"
    "os.execvp(sys.argv[1],sys.argv[1:])"
)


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
) -> List[str]:
    """Build persistent multi-turn `agy` stream-json argv (`AGYIS_FLEET_TOKEN` never on argv)."""
    agy_argv: List[str] = [agy_bin, "--input-format", "stream-json", "--output-format", "stream-json"]
    if skip_permissions:
        agy_argv.extend(["--mode", "auto", "--dangerously-skip-permissions"])
    if model and model.strip():
        agy_argv.extend(["--model", model.strip()])
    if effort and effort.strip():
        agy_argv.extend(["--effort", effort.strip()])
    exec_tokens = ["python3", "-s", "-c", _REMOTE_STDIN_ENV_EXEC, *agy_argv] if use_stdin_bootstrap else agy_argv
    if node.is_local:
        return exec_tokens
    remote_exec, ws = shlex.join(exec_tokens), workspace_path.strip()
    remote_cmd = f"{REMOTE_PATH_EXPORT}; " + (f"cd {_shell_path(ws)} && exec {remote_exec}" if ws else f"exec {remote_exec}")
    eff_runner = runner or RemoteRunner(default_timeout=30)
    if anchor_port > 0:
        cmd: List[str] = [
            eff_runner._ssh_bin(), "-o", "ControlMaster=no", "-o", "ControlPath=none", "-o", "ControlPersist=no",
            "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=3",
        ]
        if node.ssh_port is not None:
            cmd.extend(["-p", str(node.ssh_port)])
        cmd.extend(["-T", *build_reverse_tunnel_args(anchor_port, remote_bind_port=remote_bind_port), node.ssh_host])
        cmd.append(f"bash -l -c '{remote_cmd.replace(chr(39), chr(39) + chr(92) + chr(39) + chr(39))}'")
        return cmd
    return eff_runner.build_command(target=node.ssh_host, remote_cmd=remote_cmd, port=node.ssh_port, extra_options=["-T"], login_shell=True)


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
                if (port := _match_allocated_port(line)) is not None:
                    return port, captured
        except (OSError, ValueError):
            pass
        return None, captured
    deadline, buf = time.monotonic() + max(0.0, float(timeout)), bytearray()

    def _flush_buf(*, force: bool = False) -> Optional[int]:
        if not buf and not force:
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
            return _flush_buf(), captured
        if ch == b"\n" or len(buf) >= 16384:
            if ch != b"\n":
                buf.extend(ch)
            if (port := _flush_buf(force=True)) is not None:
                return port, captured
            if time.monotonic() >= deadline:
                break
        else:
            buf.extend(ch)
    return _flush_buf(), captured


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
    usage = obj["usage"] if isinstance(obj.get("usage"), dict) and obj.get("usage") else (nested.get("usage") if isinstance(nested.get("usage"), dict) else {})
    tokens_used = _first_nonneg_int(obj.get("tokens_used"), obj.get("total_tokens"), nested.get("tokens_used"), nested.get("total_tokens"), usage.get("total_tokens"))
    if tokens_used is None:
        inp = _first_nonneg_int(usage.get("input_tokens"), obj.get("input_tokens"), nested.get("input_tokens"))
        out = _first_nonneg_int(usage.get("output_tokens"), obj.get("output_tokens"), nested.get("output_tokens"))
        if inp is not None and out is not None:
            tokens_used = inp + out
    steps = _first_nonneg_int(obj.get("steps"), obj.get("step"), obj.get("step_index"), nested.get("steps"), nested.get("step"), nested.get("step_index"))
    base = {
        "conversation_id": _first_nonempty_str(obj.get("conversation_id"), obj.get("session_id"), nested.get("conversation_id"), nested.get("session_id")),
        "model": _first_nonempty_str(obj.get("model"), nested.get("model")), "steps": steps, "tokens_used": tokens_used, "raw": obj,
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
        summary = _first_nonempty_str(nested.get("response"), nested.get("summary"), nested.get("text"), raw_str_result, obj.get("summary"), obj.get("text"), err_val)
        return {
            "kind": "result", "state": "stopped" if is_err else "waiting", "is_error": is_err,
            "activity": (summary or ("turn failed" if is_err else "turn complete; waiting"))[:240],
            **({"error": err_val[:400]} if is_err and err_val else {}), **base,
        }
    if raw_kind in {"error", "fatal", "exception"}:
        err_msg = _extract_error_text(obj.get("error") or obj.get("message")) or "stream error"
        return {"kind": "error", "state": "stopped", "is_error": True, "activity": f"error: {err_msg}"[:240], "error": err_msg[:400], **base}
    return None


def apply_stream_event(
    board_db: FleetBoardDB, fleet_id: str, worker_name: str, event: Union[str, bytes, Mapping[str, Any]], *,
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
        handle.state, handle.last_event_at = state, utc_now_iso(strip_microseconds=True)
        if conv_id:
            handle.remote_conversation_id = conv_id
        if isinstance(steps, int):
            handle.steps = max(handle.steps, steps)
        elif kind == "step_update":
            handle.steps += 1
            steps = handle.steps
        elif kind == "result" and handle.steps == 0:
            handle.steps = steps = 1
        if isinstance(tokens_used, int):
            handle.tokens_used = max(handle.tokens_used, tokens_used)
        if parsed.get("error"):
            handle.last_error = str(parsed["error"])
    meta_patch = {"last_event_kind": kind} if kind else None
    if parsed.get("error"):
        meta_patch = {**(meta_patch or {}), "last_error": str(parsed["error"])[:300]}
    updated = board_db.update_member_activity(
        fleet_id, worker_name, state=state, activity=activity or None, steps=steps if isinstance(steps, int) else None,
        tokens_used=tokens_used if isinstance(tokens_used, int) else None, conversation_id=conv_id or None, model=model or None, metadata_patch=meta_patch,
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
        return self.proc.poll() is None if (self.proc is not None and hasattr(self.proc, "poll")) else (self.stdin is not None or self.transport in {"visible", "cloud_4b"})

    def to_summary(self) -> Dict[str, Any]:
        return {
            "fleet_id": self.fleet_id, "worker_name": self.worker_name, "node_alias": self.node_alias,
            "transport": self.transport, "state": self.state, "alive": self.is_alive(), "turns_sent": self.turns_sent,
            "steps": self.steps, "tokens_used": self.tokens_used, "remote_conversation_id": self.remote_conversation_id,
            "remote_job_id": self.remote_job_id, "workspace_path": self.workspace_path, "branch_name": self.branch_name,
            "remote_bind_port": self.remote_bind_port, "started_at": self.started_at, "last_event_at": self.last_event_at,
        }


def send_turn_to_worker(
    worker_handle: WorkerHandle, content: str, *, board_db: Optional[FleetBoardDB] = None,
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
    try:
        with worker_handle._write_lock:
            stream.write(json.dumps(payload_obj, separators=(",", ":")) + "\n")
            stream.flush()
            worker_handle.turns_sent += 1
            worker_handle.state, worker_handle.last_event_at = "working", utc_now_iso(strip_microseconds=True)
    except (OSError, ValueError) as exc:
        worker_handle.state, worker_handle.last_error = "stopped", str(exc)
        return {"ok": False, "worker": worker_handle.worker_name, "error": f"Failed writing turn to stdin: {exc}"}
    if board_db is not None:
        board_db.update_member_activity(worker_handle.fleet_id, worker_handle.worker_name, state="working", activity=f"turn #{worker_handle.turns_sent}: {str(content).strip()[:100]}")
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
    meta_patch: Dict[str, Any] = {"visible_job_id": job_id, "effective_mode": res.get("effective_mode", "visible")}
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


class FleetBoardDriver:
    """Anchor supervisor coordinating persistent stream workers, brokers, tokens, and reactive wakeups."""

    def __init__(
        self, board_db: FleetBoardDB, *, anchor_port: Optional[int] = None, max_workers: int = MAX_ACTIVE_WORKERS,
        popen_factory: Optional[PopenFactory] = None, ssh_runner: Optional[RemoteRunner] = None,
        wakeup_coalescer: Optional[WakeupCoalescer] = None, broker_file: Optional[Union[str, Path]] = None,
        token_file: Optional[Union[str, Path]] = None, auto_start_broker: bool = False, persist_tokens: bool = True,
        start_reader_threads: Optional[bool] = None, enable_peer_relay: bool = True,
        peer_relay_poll_interval: float = DEFAULT_RELAY_POLL_INTERVAL_S,
    ) -> None:
        self.board_db = board_db
        self._explicit_anchor_port = anchor_port is not None
        self.anchor_port = int(anchor_port) if anchor_port is not None else DEFAULT_ANCHOR_BROKER_PORT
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
        self.peer_relay: Optional[PeerWakeupRelay] = PeerWakeupRelay(
            board_db, active_targets_fn=self._active_stream_targets, poll_interval_s=peer_relay_poll_interval,
            deliver_fn=lambda fid, target, text, seq=None: self.deliver_followup(fid, target, text, seq=seq, _from_relay=True),
        ) if enable_peer_relay else None

    def _active_stream_targets(self) -> Dict[str, List[str]]:
        targets: Dict[str, List[str]] = {}
        for h in self.registry.list_handles():
            if h.transport == "headless_stream" and h.is_alive():
                targets.setdefault(h.fleet_id, []).append(h.worker_name)
        return targets

    def _on_worker_registered(self, handle: WorkerHandle) -> None:
        if self.peer_relay is not None and handle.transport == "headless_stream":
            self.peer_relay.start()
            self.peer_relay.notify()

    def notify_peer_relay(self) -> None:
        """Immediately wake PeerWakeupRelay (<5ms) after a local/broker post."""
        if self.peer_relay is not None:
            self.peer_relay.notify()

    def deliver_followup(self, fleet_id: str, worker_name: str, text: str, *, seq: Optional[int] = None, _from_relay: bool = False) -> Dict[str, Any]:
        """Deliver a follow-up NDJSON turn to an active headless_stream worker with relay dedup."""
        handle = self.registry.get(fleet_id, worker_name)
        if handle is None or handle.transport != "headless_stream" or not handle.is_alive():
            return {"ok": False, "reason": "not_running"}
        if seq is not None and self.peer_relay is not None and not _from_relay:
            if not self.peer_relay.mark_delivered(fleet_id, worker_name, int(seq)):
                return {"ok": True, "deduplicated": True, "fleet_id": fleet_id, "worker_name": worker_name}
        return send_turn_to_worker(handle, text, board_db=self.board_db)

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
                    self._ephemeral_broker = start_ephemeral_broker(board_db=self.board_db, broker_file=self._broker_file, token_file=self._token_file, on_post=lambda _f, _m: self.notify_peer_relay())
                self.anchor_port, url = int(self._ephemeral_broker.port), self._ephemeral_broker.url
            return {"port": self.anchor_port, "mode": "ephemeral", "url": url}
        return {"port": self.anchor_port, "mode": "default"}

    def close(self) -> None:
        """Stop any peer relay and ephemeral broker started by this driver."""
        if self.peer_relay is not None:
            self.peer_relay.stop()
        with self._lock:
            broker, self._ephemeral_broker = self._ephemeral_broker, None
        if broker is not None:
            broker.stop()

    def get_or_create_token(self, fleet_id: str) -> str:
        """Return existing or freshly generated 256-bit per-fleet bearer token (persisted when enabled)."""
        fid = (fleet_id or "").strip()
        if not fid:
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

    def _drain_lines(self, handle: WorkerHandle) -> None:
        try:
            for raw in handle.stdout or ():
                try:
                    apply_stream_event(self.board_db, handle.fleet_id, handle.worker_name, raw, handle=handle)
                except Exception:  # noqa: BLE001 — keep draining pipe to avoid deadlock
                    pass
        except (OSError, ValueError):
            pass
        if handle.state in {"starting", "working"}:
            handle.state, handle.last_event_at = "stopped", utc_now_iso(strip_microseconds=True)
            try:
                self.board_db.update_member_activity(handle.fleet_id, handle.worker_name, state="stopped", activity="stream closed")
            except Exception:  # noqa: BLE001
                pass

    def _start_handle_reader_threads(self, handle: WorkerHandle) -> None:
        """Start daemon threads draining worker stdout (live DB updates) and stderr (bounded tail)."""
        if handle.stdout is not None:
            handle._stdout_thread = threading.Thread(target=self._drain_lines, args=(handle,), name=f"agyis-worker-out-{handle.worker_name}", daemon=True)
            handle._stdout_thread.start()
        if handle.stderr is not None:
            def _drain_err() -> None:
                try:
                    for raw in handle.stderr or ():
                        handle.stderr_tail.append((raw.decode("utf-8", errors="replace") if isinstance(raw, (bytes, bytearray)) else str(raw)).rstrip("\r\n"))
                except (OSError, ValueError):
                    pass

            handle._stderr_thread = threading.Thread(target=_drain_err, name=f"agyis-worker-err-{handle.worker_name}", daemon=True)
            handle._stderr_thread.start()

    @staticmethod
    def _terminate_proc(proc: Any) -> None:
        if proc is None:
            return
        with contextlib.suppress(OSError):
            if hasattr(proc, "terminate"):
                proc.terminate()
        if hasattr(proc, "wait"):
            try:
                proc.wait(timeout=2)
            except Exception:  # noqa: BLE001
                with contextlib.suppress(OSError):
                    if hasattr(proc, "kill"):
                        proc.kill()

    def spawn_headless_stream_worker(
        self, fleet_id: str, worker_name: str, node: Union[FleetNode, str], *,
        brief: str = "", workspace_path: str = "", branch_name: str = "", model: str = "", effort: str = "",
        board_url: str = "", manifest: Optional[FleetManifest] = None,
        manifest_path: Optional[Union[str, Path]] = None, remote_bind_port: int = 0,
        nested_swarm: bool = False, role: str = "worker", skip_permissions: bool = True,
    ) -> WorkerHandle:
        """Spawn a persistent multi-turn stream-json worker and deliver token + optional brief on stdin."""
        self.ensure_broker()
        fleet_node = node if isinstance(node, FleetNode) else (
            (manifest or load_manifest(manifest_path, missing_ok=True)).get_node(str(node))
            or FleetNode(alias=str(node), ssh_host="localhost" if str(node) in {"local", "localhost"} else str(node), is_local=str(node) in {"local", "localhost"})
        )
        is_nested, token = _is_nested_lead(nested_swarm, role), self.get_or_create_token(fleet_id)
        argv = build_stream_ssh_command(
            fleet_node, anchor_port=self.anchor_port, remote_bind_port=remote_bind_port, workspace_path=workspace_path,
            model=model, effort=effort, runner=self._ssh_runner, use_stdin_bootstrap=True, skip_permissions=skip_permissions,
        )
        if any(token in arg for arg in argv):
            raise RuntimeError("Security invariant violated: AGYIS_FLEET_TOKEN must never appear on argv.")
        ws_exp = Path(workspace_path).expanduser() if workspace_path.strip() else None
        cwd = str(ws_exp) if (fleet_node.is_local and ws_exp is not None and ws_exp.is_dir()) else None
        proc = self._popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1, cwd=cwd)
        proc_stderr = getattr(proc, "stderr", None)
        allocated_port, captured_stderr = _read_allocated_remote_port(proc_stderr) if (not fleet_node.is_local and remote_bind_port == 0 and self.anchor_port > 0 and not board_url) else (None, [])
        if (rc := proc.poll() if hasattr(proc, "poll") else None) is not None:
            raise RuntimeError(f"Worker {worker_name!r} exited immediately (rc={rc}): {'; '.join(captured_stderr[-5:]) or 'no stderr'}")
        eff_remote_port = allocated_port or (remote_bind_port if remote_bind_port > 0 else 0)
        eff_board_port = allocated_port or (remote_bind_port if remote_bind_port > 0 else self.anchor_port)
        handle = WorkerHandle(
            fleet_id=fleet_id, worker_name=worker_name, node_alias=fleet_node.alias, transport="headless_stream",
            proc=proc, stdin=getattr(proc, "stdin", None), stdout=getattr(proc, "stdout", None), stderr=proc_stderr,
            ssh_argv=list(argv), anchor_port=self.anchor_port, remote_bind_port=eff_remote_port,
            workspace_path=workspace_path, branch_name=branch_name, state="starting",
        )
        handle.stderr_tail.extend(captured_stderr)
        if is_nested:
            self.board_db.update_member_activity(fleet_id, worker_name, metadata_patch={"nested_swarm": True})
        if handle.stdin is not None:
            bootstrap = build_bootstrap_stdin_payload(
                fleet_id=fleet_id, worker_name=worker_name, fleet_token=token, board_url=board_url or f"http://127.0.0.1:{eff_board_port}/api/board",
                extra_env={"AGYIS_FLEET_WATCH_SUBSWARM": "1"} if is_nested else None, watcher_src=load_subswarm_watcher_script() if is_nested else "",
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
            turn_res = send_turn_to_worker(handle, eff_brief, board_db=self.board_db)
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
        return [res for raw in (lines if lines is not None else (handle.stdout or ())) if (res := apply_stream_event(self.board_db, handle.fleet_id, handle.worker_name, raw, handle=handle)) is not None]

    def stop_worker(self, fleet_id: str, worker_name: str) -> Dict[str, Any]:
        """Gracefully close stdin / terminate an active worker handle and remove it from registry."""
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
    driver = FleetBoardDriver(db, anchor_port=None, auto_start_broker=True, start_reader_threads=True, enable_peer_relay=False)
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
        )
        sys.stdout.write(json.dumps({"ok": True, "transport": "headless_stream", "supervisor_pid": os.getpid(), "handle": handle.to_summary()}, separators=(",", ":")) + "\n")
        sys.stdout.flush()
        emitted = True
        _redirect_fd_devnull(1, os.O_WRONLY)
        last_seq = max((int(m.get("seq") or 0) for m in db.read_messages(fid, limit=1)), default=0)
        while not stop_ev.is_set() and not (handle.proc is not None and hasattr(handle.proc, "poll") and handle.proc.poll() is not None):
            mem, fl = db.get_member(fid, w_name), db.get_fleet(fid)
            if (mem and mem.get("state") == "killed") or (fl and fl.get("status") == "done"):
                driver.stop_worker(fid, w_name)
                break
            if new_msgs := db.read_messages(fid, since=last_seq, limit=20):
                members, channels = db.list_members(fid), db.list_channels(fid, include_archived=True)
                for msg in new_msgs:
                    last_seq = max(last_seq, int(msg.get("seq") or 0))
                    if w_name in resolve_wake_targets(msg, members, channels) and handle.is_alive():
                        send_turn_to_worker(handle, f"[FLEET-BOARD #{msg['seq']} {msg['agent']} #{msg['channel']}] {msg['text']}", board_db=db)
            stop_ev.wait(0.02)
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
    "ClockFn", "DEFAULT_ANCHOR_BROKER_PORT", "DEFAULT_WAKEUP_WINDOW_SECONDS", "FleetBoardDriver", "LsSenderFn",
    "MAX_ACTIVE_WORKERS", "MAX_FLEET_TOKENS", "MAX_PENDING_WAKE_EVENTS", "MAX_STDERR_TAIL", "PopenFactory",
    "REMOTE_PATH_EXPORT", "WakeupCoalescer", "WorkerHandle", "WorkerRegistry", "_read_allocated_remote_port",
    "apply_stream_event", "build_bootstrap_stdin_payload", "build_reverse_tunnel_args", "build_stream_ssh_command",
    "dispatch_visible_worker", "format_nested_swarm_prompt", "generate_fleet_token", "ingest_cloud_4b_status",
    "load_subswarm_watcher_script", "parse_stream_json_event", "send_turn_to_worker", "supervise_stream_worker",
]

if __name__ == "__main__":
    raw_spec = sys.stdin.readline().strip()
    _redirect_fd_devnull(0, os.O_RDONLY)
    raise SystemExit(supervise_stream_worker(json.loads(raw_spec) if raw_spec else {}))

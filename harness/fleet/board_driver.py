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

from collections import OrderedDict
from dataclasses import dataclass, field
import json
from pathlib import Path
import secrets
import shlex
import subprocess
import threading
import time
from typing import Any, Callable, Dict, IO, Iterable, List, Mapping, Optional, Sequence, Tuple, Union

from harness.crosstalk.crosstalk import steer_conversation
from harness.fleet.board_db import FleetBoardDB
from harness.fleet.cloud import CliRunner, poll_cloud_4b_job
from harness.fleet.dispatch import LocalExecRunner, dispatch_task
from harness.fleet.jobs_db import FleetJobsDB
from harness.fleet.manifest import FleetManifest, FleetNode, load_manifest
from harness.fleet.quota import UsageRunner
from harness.policy.models import AgyisPolicy
from harness.remote.runner import RemoteRunner
from harness.utils.state import utc_now_iso

MAX_ACTIVE_WORKERS = 64
MAX_FLEET_TOKENS = 64
MAX_PENDING_WAKE_EVENTS = 64
DEFAULT_WAKEUP_WINDOW_SECONDS = 1.5
DEFAULT_ANCHOR_BROKER_PORT = 40625

ClockFn = Callable[[], float]
PopenFactory = Callable[..., Any]
LsSenderFn = Callable[[str, str, Dict[str, Any]], Dict[str, Any]]

# Zero-buffering fd-0 bootstrapper: reads 1 stdin JSON line, exports AGYIS_FLEET_*
# vars (never on process argv), then execvp's the target CLI preserving stdin/stdout.
_REMOTE_STDIN_ENV_EXEC = (
    "import json,os,sys;b=bytearray()\n"
    "while True:\n c=os.read(0,1)\n if not c or c==b'\\n': break\n b.extend(c)\n"
    "p=json.loads(b.decode('utf-8')) if b else {};"
    "os.environ.update({str(k):str(v) for k,v in (p.get('env') or {}).items()});"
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
    *,
    fleet_id: str,
    worker_name: str,
    fleet_token: str,
    board_url: str = "",
    extra_env: Optional[Mapping[str, str]] = None,
) -> str:
    """Build single-line JSON stdin bootstrap payload carrying AGYIS_FLEET_TOKEN off argv."""
    env_map: Dict[str, str] = {
        "AGYIS_FLEET_ID": str(fleet_id),
        "AGYIS_FLEET_WORKER": str(worker_name),
        "AGYIS_FLEET_TOKEN": str(fleet_token),
    }
    if board_url and str(board_url).strip():
        env_map["AGYIS_FLEET_BOARD_URL"] = str(board_url).strip()
    if extra_env:
        env_map.update({str(k).strip(): str(v) for k, v in extra_env.items() if str(k).strip()})
    return json.dumps({"event": "fleet_bootstrap", "env": env_map}, separators=(",", ":")) + "\n"


def build_stream_ssh_command(
    node: FleetNode,
    *,
    anchor_port: int = DEFAULT_ANCHOR_BROKER_PORT,
    remote_bind_port: int = 0,
    workspace_path: str = "",
    model: str = "",
    effort: str = "",
    agy_bin: str = "agy",
    runner: Optional[RemoteRunner] = None,
    use_stdin_bootstrap: bool = True,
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
    remote_cmd = f"cd {shlex.quote(workspace_path.strip())} && exec {remote_exec}" if workspace_path.strip() else f"exec {remote_exec}"
    eff_runner = runner or RemoteRunner(default_timeout=30)
    extra_opts: List[str] = ["-T"]
    if anchor_port > 0:
        extra_opts.extend(build_reverse_tunnel_args(anchor_port, remote_bind_port=remote_bind_port))
    return eff_runner.build_command(
        target=node.ssh_host, remote_cmd=remote_cmd, port=node.ssh_port, extra_options=extra_opts, login_shell=True
    )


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
    usage = obj.get("usage") if isinstance(obj.get("usage"), dict) else {}
    tokens_used: Optional[int] = None
    for tok_cand in (obj.get("tokens_used"), obj.get("total_tokens"), usage.get("total_tokens")):
        if isinstance(tok_cand, int) and not isinstance(tok_cand, bool):
            tokens_used = max(0, tok_cand)
            break
    if tokens_used is None:
        inp, out = usage.get("input_tokens", obj.get("input_tokens")), usage.get("output_tokens", obj.get("output_tokens"))
        if isinstance(inp, int) and isinstance(out, int):
            tokens_used = max(0, inp + out)

    steps: Optional[int] = None
    for step_cand in (obj.get("steps"), obj.get("step"), obj.get("step_index")):
        if isinstance(step_cand, int) and not isinstance(step_cand, bool):
            steps = max(0, step_cand)
            break

    base = {
        "conversation_id": str(obj.get("conversation_id") or obj.get("session_id") or "").strip(),
        "model": str(obj.get("model") or "").strip(),
        "steps": steps,
        "tokens_used": tokens_used,
        "raw": obj,
    }
    if raw_kind in {"init", "session_init", "system"}:
        return {"kind": "init", "state": "working", "activity": str(obj.get("activity") or "session initialized").strip()[:240], **base}
    if raw_kind in {"step_update", "step", "progress", "tool_use", "assistant"}:
        tool_name = str(obj.get("tool") or obj.get("tool_name") or "").strip()
        summary = str(obj.get("activity") or obj.get("summary") or obj.get("status") or "").strip() or (f"tool: {tool_name}" if tool_name else "working")
        return {"kind": "step_update", "state": "working", "activity": summary[:240], **base}
    if raw_kind in {"result", "turn_complete", "done"}:
        is_err = bool(obj.get("is_error") or obj.get("error"))
        summary = str(obj.get("result") or obj.get("summary") or obj.get("text") or obj.get("error") or "").strip()
        return {
            "kind": "result", "state": "stopped" if is_err else "waiting", "is_error": is_err,
            "activity": (summary or ("turn failed" if is_err else "turn complete; waiting"))[:240], **base,
        }
    if raw_kind in {"error", "fatal", "exception"}:
        err_msg = str(obj.get("error") or obj.get("message") or "stream error").strip()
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
    ssh_argv: List[str] = field(default_factory=list)
    anchor_port: int = DEFAULT_ANCHOR_BROKER_PORT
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


class WakeupCoalescer:
    """Dual-mode zero-token Anchor coordinator wakeup coalescer (Desktop LS push + CLI fallback)."""

    def __init__(
        self,
        *,
        window_seconds: float = DEFAULT_WAKEUP_WINDOW_SECONDS,
        max_batch: int = MAX_PENDING_WAKE_EVENTS,
        clock: Optional[ClockFn] = None,
        ls_sender: Optional[LsSenderFn] = None,
        agentapi_exe: Optional[str] = None,
        ls_address: Optional[str] = None,
        csrf_token: Optional[str] = None,
        board_db: Optional[FleetBoardDB] = None,
    ) -> None:
        self.window_seconds = max(0.0, float(window_seconds))
        self.max_batch = max(1, min(int(max_batch), MAX_PENDING_WAKE_EVENTS))
        self._clock: ClockFn = clock or time.monotonic
        self._ls_sender = ls_sender
        self._agentapi_exe = agentapi_exe
        self._ls_address = ls_address
        self._csrf_token = csrf_token
        self._board_db = board_db
        self._pending: OrderedDict[str, List[Dict[str, Any]]] = OrderedDict()
        self._window_start: Dict[str, float] = {}
        self._last_nudged_seq: Dict[str, int] = {}
        self._lock = threading.RLock()

    def _evict_oldest_fleet_if_needed(self) -> None:
        while len(self._pending) > MAX_FLEET_TOKENS:
            old_fid, _ = self._pending.popitem(last=False)
            self._window_start.pop(old_fid, None)
            self._last_nudged_seq.pop(old_fid, None)

    def pending_count(self, fleet_id: str) -> int:
        with self._lock:
            return len(self._pending.get(fleet_id, ()))

    def enqueue(
        self,
        fleet_id: str,
        message: Mapping[str, Any],
        *,
        coordinator_cid: str = "",
        force_flush: bool = False,
        board_db: Optional[FleetBoardDB] = None,
    ) -> Dict[str, Any]:
        """Queue a wakeable event and flush when window elapses, batch fills, or force_flush=True."""
        seq, now = int(message.get("seq") or 0), self._clock()
        with self._lock:
            if seq > 0 and seq <= self._last_nudged_seq.get(fleet_id, 0):
                return {"ok": True, "skipped": True, "reason": "already_nudged", "fleet_id": fleet_id, "seq": seq}
            bucket = self._pending.setdefault(fleet_id, [])
            self._pending.move_to_end(fleet_id)
            self._evict_oldest_fleet_if_needed()
            if seq <= 0 or not any(int(ev.get("seq") or 0) == seq for ev in bucket):
                bucket.append({
                    "seq": seq, "agent": str(message.get("agent") or ""),
                    "channel": str(message.get("channel") or "main"), "kind": str(message.get("kind") or "post"),
                    "text": str(message.get("text") or ""),
                    "is_done": bool(message.get("is_done", False)), "is_stall": bool(message.get("is_stall", False)),
                })
                if len(bucket) > self.max_batch:
                    del bucket[: len(bucket) - self.max_batch]
            start_ts = self._window_start.setdefault(fleet_id, now)
            should_flush = force_flush or (now - start_ts) >= self.window_seconds or len(bucket) >= self.max_batch
            pending_len = len(bucket)

        if should_flush:
            return self.flush(fleet_id, coordinator_cid=coordinator_cid, board_db=board_db)
        return {"ok": True, "queued": True, "flushed": False, "fleet_id": fleet_id, "pending_count": pending_len, "window_seconds": self.window_seconds}

    def flush_due(
        self, fleet_id: Optional[str] = None, *, coordinator_cid: str = "", board_db: Optional[FleetBoardDB] = None
    ) -> List[Dict[str, Any]]:
        """Flush any fleet whose coalescing window has elapsed according to the pluggable clock."""
        now = self._clock()
        with self._lock:
            candidates = [fleet_id] if fleet_id is not None else list(self._pending.keys())
            due = [fid for fid in candidates if self._pending.get(fid) and (now - self._window_start.get(fid, now)) >= self.window_seconds]
        return [self.flush(fid, coordinator_cid=coordinator_cid, board_db=board_db) for fid in due]

    @staticmethod
    def _format_wake_text(fleet_id: str, events: Sequence[Dict[str, Any]]) -> Tuple[List[int], str]:
        seqs = [int(ev["seq"]) for ev in events if int(ev.get("seq") or 0) > 0]
        seq_str = ",".join(str(s) for s in seqs) if seqs else "0"
        lines = [f"[FLEET-WAKE fleet={fleet_id} seqs={seq_str}]"]
        for ev in events[:12]:
            snippet = str(ev.get("text") or "").replace("\n", " ").strip()[:140]
            tag = " [done]" if ev.get("is_done") else (" [stall]" if ev.get("is_stall") else "")
            lines.append(f"- #{ev.get('seq', 0)} {ev.get('agent', '?')}{tag}: {snippet}")
        if len(events) > 12:
            lines.append(f"- (+{len(events) - 12} more coalesced events)")
        return seqs, "\n".join(lines)

    def _deliver_desktop_ls(self, coordinator_cid: str, wake_text: str, fleet_id: str) -> Dict[str, Any]:
        if self._ls_sender is not None:
            return self._ls_sender(
                coordinator_cid, wake_text,
                {"fleet_id": fleet_id, "ls_address": self._ls_address, "csrf_token": self._csrf_token, "agentapi_exe": self._agentapi_exe},
            )
        return steer_conversation(
            coordinator_cid, wake_text, caller_cid=f"fleet:{fleet_id}", intent="fleet_wake", transport="auto",
            agentapi_exe=self._agentapi_exe, ls_address=self._ls_address, csrf_token=self._csrf_token,
        )

    def flush(self, fleet_id: str, *, coordinator_cid: str = "", board_db: Optional[FleetBoardDB] = None) -> Dict[str, Any]:
        """Flush buffered events for `fleet_id` via Desktop LS push or CLI wait-event fallback."""
        with self._lock:
            events = list(self._pending.pop(fleet_id, ()))
            self._window_start.pop(fleet_id, None)
        if not events:
            return {"ok": True, "flushed": False, "fleet_id": fleet_id, "coalesced_count": 0, "seqs": []}

        eff_db = board_db or self._board_db
        eff_cid = coordinator_cid.strip()
        if not eff_cid and eff_db is not None:
            fleet_row = eff_db.get_fleet(fleet_id)
            eff_cid = str(fleet_row.get("coordinator_cid") or "").strip() if fleet_row else ""

        seqs, wake_text = self._format_wake_text(fleet_id, events)
        max_seq = max(seqs) if seqs else 0
        fallback_reason = "missing_coordinator_cid"

        if eff_cid:
            try:
                ls_res = self._deliver_desktop_ls(eff_cid, wake_text, fleet_id)
            except Exception as exc:  # noqa: BLE001 — fail open to CLI wait-event fallback
                ls_res = {"success": False, "error": str(exc)}
            if ls_res.get("success") or ls_res.get("ok"):
                with self._lock:
                    self._last_nudged_seq[fleet_id] = max(self._last_nudged_seq.get(fleet_id, 0), max_seq)
                if eff_db is not None:
                    eff_db.update_member_activity(
                        fleet_id, "coordinator",
                        metadata_patch={"last_nudged_seq": max_seq, "last_wake_mode": "desktop_ls", "last_wake_seqs": seqs},
                    )
                return {
                    "ok": True, "flushed": True, "mode": "desktop_ls", "fallback": False,
                    "transport_used": str(ls_res.get("transport_used") or "agentapi"),
                    "fleet_id": fleet_id, "coordinator_cid": eff_cid, "seqs": seqs,
                    "coalesced_count": len(events), "message": wake_text,
                }
            fallback_reason = str(ls_res.get("error") or ls_res.get("status") or "ls_unavailable")

        with self._lock:
            self._last_nudged_seq[fleet_id] = max(self._last_nudged_seq.get(fleet_id, 0), max_seq)
        ndjson_event = {
            "event": "fleet_wake", "fleet_id": fleet_id, "seqs": seqs, "head_seq": max_seq,
            "coalesced_count": len(events), "message": wake_text, "created_at": utc_now_iso(strip_microseconds=True),
        }
        if eff_db is not None:
            eff_db.update_member_activity(
                fleet_id, "coordinator",
                metadata_patch={
                    "last_nudged_seq": max_seq, "last_wake_mode": "cli_wait_event",
                    "last_wake_seqs": seqs, "last_wake_fallback_reason": fallback_reason,
                },
            )
        return {
            "ok": True, "flushed": True, "mode": "cli_wait_event", "fallback": True, "fallback_reason": fallback_reason,
            "fleet_id": fleet_id, "coordinator_cid": eff_cid, "seqs": seqs,
            "coalesced_count": len(events), "message": wake_text, "ndjson_event": ndjson_event,
        }


def dispatch_visible_worker(
    board_db: FleetBoardDB,
    fleet_id: str,
    worker_name: str,
    node_alias: str,
    brief: str,
    *,
    model: Optional[str] = None,
    effort: Optional[str] = None,
    workspace_path: str = "",
    branch_name: str = "",
    force: bool = False,
    manifest: Optional[FleetManifest] = None,
    manifest_path: Optional[Union[str, Path]] = None,
    policy: Optional[AgyisPolicy] = None,
    jobs_db: Optional[FleetJobsDB] = None,
    runner: Optional[RemoteRunner] = None,
    local_runner: Optional[LocalExecRunner] = None,
    usage_runner: Optional[UsageRunner] = None,
    registry: Optional[WorkerRegistry] = None,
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
    board_db: FleetBoardDB,
    fleet_id: str,
    worker_name: str,
    job_id: str,
    *,
    jobs_db: Optional[FleetJobsDB] = None,
    cli_runner: Optional[CliRunner] = None,
    gemini_bin: Optional[str] = None,
    post_on_terminal: bool = False,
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
    """Anchor supervisor coordinating persistent stream workers, tokens, and reactive wakeups."""

    def __init__(
        self,
        board_db: FleetBoardDB,
        *,
        anchor_port: int = DEFAULT_ANCHOR_BROKER_PORT,
        max_workers: int = MAX_ACTIVE_WORKERS,
        popen_factory: Optional[PopenFactory] = None,
        ssh_runner: Optional[RemoteRunner] = None,
        wakeup_coalescer: Optional[WakeupCoalescer] = None,
    ) -> None:
        self.board_db = board_db
        self.anchor_port = int(anchor_port)
        self.registry = WorkerRegistry(max_workers=max_workers)
        self._popen: PopenFactory = popen_factory or subprocess.Popen
        self._ssh_runner = ssh_runner or RemoteRunner(default_timeout=30)
        self.wakeup = wakeup_coalescer or WakeupCoalescer(board_db=board_db)
        self._fleet_tokens: OrderedDict[str, str] = OrderedDict()
        self._lock = threading.RLock()

    def get_or_create_token(self, fleet_id: str) -> str:
        """Return existing or freshly generated 256-bit per-fleet bearer token (bounded cache)."""
        with self._lock:
            tok = self._fleet_tokens.get(fleet_id)
            if tok is not None:
                self._fleet_tokens.move_to_end(fleet_id)
                return tok
            tok = generate_fleet_token()
            self._fleet_tokens[fleet_id] = tok
            while len(self._fleet_tokens) > MAX_FLEET_TOKENS:
                self._fleet_tokens.popitem(last=False)
            return tok

    def spawn_headless_stream_worker(
        self,
        fleet_id: str,
        worker_name: str,
        node: Union[FleetNode, str],
        *,
        brief: str = "",
        workspace_path: str = "",
        branch_name: str = "",
        model: str = "",
        effort: str = "",
        board_url: str = "",
        manifest: Optional[FleetManifest] = None,
        manifest_path: Optional[Union[str, Path]] = None,
        remote_bind_port: int = 0,
    ) -> WorkerHandle:
        """Spawn a persistent multi-turn stream-json worker and deliver token + optional brief on stdin."""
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
        handle = WorkerHandle(
            fleet_id=fleet_id, worker_name=worker_name, node_alias=fleet_node.alias, transport="headless_stream",
            proc=proc, stdin=getattr(proc, "stdin", None), stdout=getattr(proc, "stdout", None),
            ssh_argv=list(argv), anchor_port=self.anchor_port, workspace_path=workspace_path,
            branch_name=branch_name, state="starting",
        )
        self.registry.register(handle)

        if handle.stdin is not None:
            eff_board_port = remote_bind_port if (not fleet_node.is_local and remote_bind_port > 0) else self.anchor_port
            bootstrap = build_bootstrap_stdin_payload(
                fleet_id=fleet_id, worker_name=worker_name, fleet_token=token,
                board_url=board_url or f"http://127.0.0.1:{eff_board_port}/api/board",
            )
            with handle._write_lock:
                handle.stdin.write(bootstrap)
                handle.stdin.flush()

        if brief and brief.strip():
            send_turn_to_worker(handle, brief.strip(), board_db=self.board_db)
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
            for meth in ("terminate",):
                if hasattr(handle.proc, meth):
                    try:
                        getattr(handle.proc, meth)()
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
        return {"ok": True, "stopped": True, "worker_name": worker_name, "fleet_id": fleet_id}


__all__ = [
    "ClockFn", "DEFAULT_ANCHOR_BROKER_PORT", "DEFAULT_WAKEUP_WINDOW_SECONDS", "FleetBoardDriver",
    "LsSenderFn", "MAX_ACTIVE_WORKERS", "MAX_FLEET_TOKENS", "MAX_PENDING_WAKE_EVENTS",
    "PopenFactory", "WakeupCoalescer", "WorkerHandle", "WorkerRegistry",
    "apply_stream_event", "build_bootstrap_stdin_payload", "build_reverse_tunnel_args",
    "build_stream_ssh_command", "dispatch_visible_worker", "generate_fleet_token",
    "ingest_cloud_4b_status", "parse_stream_json_event", "send_turn_to_worker",
]

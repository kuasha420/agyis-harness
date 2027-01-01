# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Deterministic <1.5s $0-token read-only telemetry probe for Agyis Regent (ADR-037)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
from typing import Any, Callable, Mapping

from harness.fleet.model_aliases import canonicalize_model_id
from harness.fleet.monitor_watchdog import evaluate_monitor_cursor
from harness.regent.custom_probes import evaluate_custom_probes
from harness.regent.signals import evaluate_regent_signals
from harness.regent.state import (
    DEFAULT_QUOTA_CACHE_TTL_S as DEFAULT_QUOTA_TTL_S,
    load_quota_cache,
    load_regent_ledger,
    load_regent_state,
    save_quota_cache,
    save_regent_state,
)
from harness.subagents.swarm_members import load_swarm_members_state
from harness.trajectory.health import (
    get_scaled_step_horizon,
    get_scaled_thresholds,
    infer_model_context_window,
)
from harness.trajectory.lineage import read_conversation_lineage
from harness.utils.context import get_brain_dir_candidates
from harness.utils.state import get_state_dir

MAX_COMPACT_CHARS = 3500
MAX_BOARD_DELTA_MSGS = 12
MAX_BOARD_MSG_CHARS = 240
_MAX_TRANSCRIPT_TAIL_BYTES = 512 * 1024
_MAX_BOARD_TAIL_BYTES = 256 * 1024
_GOAL_SLASH_RE = re.compile(r"(?:^|\s)/goal(?:\s|$)", re.IGNORECASE)
_GOAL_COMPLETE_MARK = "<!-- GOAL_COMPLETE -->"
_GOAL_CANCELLED_MARK = "<!-- GOAL_CANCELLED -->"
_DONE_TAG_RE = re.compile(r"^\[done\]\b", re.IGNORECASE)
_STALL_TAG_RE = re.compile(r"\[stall\]", re.IGNORECASE)
_INLINE_CODE_RE = re.compile(r"`[^`\n]*`")
_QUOTA_FIVE_HOUR_RE = re.compile(r"Five\s+Hour\s+Limit\s+Remaining\s+(\d+(?:\.\d+)?)%", re.IGNORECASE)
_QUOTA_WEEKLY_RE = re.compile(r"Weekly\s+Limit\s+Remaining\s+(\d+(?:\.\d+)?)%", re.IGNORECASE)


def _policy_val(policy: Any, name: str, default: Any) -> Any:
    if policy is None:
        return default
    if isinstance(policy, Mapping):
        return policy.get(name, default)
    return getattr(policy, name, default)


def _parse_iso_ts(raw: Any) -> float:
    text = str(raw or "").strip()
    if not text:
        return 0.0
    try:
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        return datetime.fromisoformat(text).timestamp()
    except (ValueError, TypeError):
        return 0.0


def _read_tail_jsonl(path: Path, max_bytes: int = _MAX_TRANSCRIPT_TAIL_BYTES) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    try:
        size = path.stat().st_size
        with path.open("rb") as fh:
            if size > max_bytes:
                fh.seek(size - max_bytes)
                raw = fh.read()
                nl = raw.find(b"\n")
                if nl >= 0:
                    raw = raw[nl + 1:]
            else:
                raw = fh.read()
    except OSError:
        return []
    rows: list[dict[str, Any]] = []
    for line in raw.decode("utf-8", errors="replace").splitlines():
        s = line.strip()
        if not s.startswith("{"):
            continue
        try:
            obj = json.loads(s)
            if isinstance(obj, dict):
                rows.append(obj)
        except json.JSONDecodeError:
            continue
    return rows


def _find_transcript(cid: str, brain_dir: Path | None) -> Path | None:
    if not cid:
        return None
    candidates = [brain_dir] if brain_dir is not None else list(get_brain_dir_candidates(None))
    for b_dir in candidates:
        if b_dir is None:
            continue
        convo = b_dir / cid
        for rel in (
            convo / ".system_generated" / "logs" / "transcript.jsonl",
            convo / ".system_generated" / "logs" / "transcript_full.jsonl",
            convo / "transcript.jsonl",
        ):
            if rel.is_file():
                return rel
    return None


def _resolve_target_cid(
    target_cid: str | None,
    regent_cid: str | None,
    brain_dir: Path | None,
) -> tuple[str, str]:
    eff_regent = str(regent_cid or os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()
    if target_cid and str(target_cid).strip():
        return str(target_cid).strip(), eff_regent
    if eff_regent:
        parent, _, _ = read_conversation_lineage(eff_regent, brain_dir=brain_dir)
        if parent:
            return parent, eff_regent
    return eff_regent, eff_regent


def _extract_step_tokens(step: Mapping[str, Any]) -> int:
    def _num(container: Mapping[str, Any], *keys: str) -> int:
        for key in keys:
            val = container.get(key)
            if isinstance(val, (int, float)) and not isinstance(val, bool) and val > 0:
                return int(val)
        return 0

    inp = _num(step, "input_tokens", "inputTokens", "prompt_tokens")
    cache_read = _num(step, "cache_read_tokens", "cacheReadTokens", "cache_read_input_tokens", "cacheRead")
    if inp > 0 or cache_read > 0:
        return inp + cache_read
    usage = step.get("usage")
    if isinstance(usage, Mapping):
        u_inp = _num(usage, "input_tokens", "inputTokens", "prompt_tokens")
        u_cache = _num(usage, "cache_read_tokens", "cacheReadTokens", "cache_read_input_tokens", "cacheRead")
        if u_inp > 0 or u_cache > 0:
            return u_inp + u_cache
        u_total = _num(usage, "total_tokens", "totalTokens")
        if u_total > 0:
            return u_total
    return _num(step, "context_tokens", "total_tokens", "tokens")


def _inspect_transcript(cid: str, brain_dir: Path | None, now_ts: float) -> dict[str, Any]:
    path = _find_transcript(cid, brain_dir)
    base: dict[str, Any] = {
        "conversation_id": cid, "exists": False, "step_count": 0, "tokens": 0,
        "max_context_tokens": infer_model_context_window(None), "pct": 0.0,
        "model_name": "", "model_canonical": "", "last_ts": 0.0, "silent_seconds": 0.0,
        "goal_mode_active": False, "goal_complete": False, "amber_threshold": 0,
        "red_threshold": 0, "step_horizon": 80, "zone": "UNKNOWN",
    }
    if path is None:
        return base
    rows = _read_tail_jsonl(path)
    base["exists"] = True
    base["step_count"] = len(rows)
    goal_seen = False
    goal_terminated = False
    goal_complete = False
    tokens = 0
    model_name = ""
    explicit_max = 0
    last_ts = 0.0
    for step in rows:
        source = str(step.get("source") or "").strip().upper()
        stype = str(step.get("type") or step.get("stepType") or "").strip().upper()
        content = str(step.get("content") or step.get("text") or "")
        if "USER_INPUT" in stype or source in ("USER", "USER_EXPLICIT"):
            if _GOAL_SLASH_RE.search(content) or "<GOAL>" in content or "GOAL_COMPLETE" in content:
                goal_seen = True
                goal_terminated = False
        if (
            source == "MODEL"
            and stype in ("PLANNER_RESPONSE", "CORTEX_STEP_TYPE_PLANNER_RESPONSE")
            and not step.get("tool_calls")
            and not step.get("toolCalls")
        ):
            unquoted = _INLINE_CODE_RE.sub("", content)
            if _GOAL_COMPLETE_MARK in unquoted:
                goal_complete = True
                goal_terminated = True
            elif _GOAL_CANCELLED_MARK in unquoted:
                goal_terminated = True
        tok = _extract_step_tokens(step)
        if tok > 0:
            tokens = tok
        m_val = str(step.get("model") or step.get("modelName") or step.get("model_name") or "").strip()
        if m_val:
            model_name = m_val
        mx = step.get("maxContextTokens") or step.get("max_context_tokens")
        if isinstance(mx, (int, float)) and not isinstance(mx, bool) and mx > 0:
            explicit_max = int(mx)
        ts = _parse_iso_ts(step.get("timestamp") or step.get("created_at") or step.get("time"))
        if ts > last_ts:
            last_ts = ts
    window = explicit_max if explicit_max > 0 else infer_model_context_window(model_name or None)
    amber_t, red_t = get_scaled_thresholds(window)
    pct = round(min(100.0, (tokens / float(window)) * 100.0), 1) if window > 0 and tokens > 0 else 0.0
    zone = "RED" if tokens >= red_t else ("AMBER" if tokens >= amber_t else "HEALTHY")
    silent_s = max(0.0, now_ts - last_ts) if last_ts > 0 else 0.0
    base.update({
        "tokens": tokens, "max_context_tokens": window, "pct": pct,
        "model_name": model_name, "model_canonical": canonicalize_model_id(model_name),
        "last_ts": last_ts, "silent_seconds": round(silent_s, 1),
        "goal_mode_active": goal_seen and not goal_terminated, "goal_complete": goal_complete,
        "amber_threshold": amber_t, "red_threshold": red_t,
        "step_horizon": get_scaled_step_horizon(window), "zone": zone,
    })
    return base


def _collect_board_delta(
    target_cid: str,
    brain_dir: Path | None,
    last_board_seq: int,
) -> tuple[list[dict[str, Any]], int, bool, list[dict[str, Any]], int]:
    candidates = [brain_dir] if brain_dir is not None else list(get_brain_dir_candidates(None))
    board_path: Path | None = None
    for b_dir in candidates:
        if b_dir is None:
            continue
        p = b_dir / target_cid / ".system_generated" / "swarm" / "board.jsonl"
        if p.is_file():
            board_path = p
            break
    if board_path is None:
        return [], last_board_seq, False, [], 0
    rows = _read_tail_jsonl(board_path, max_bytes=_MAX_BOARD_TAIL_BYTES)
    delta: list[dict[str, Any]] = []
    stall_posts: list[dict[str, Any]] = []
    head_seq = last_board_seq
    coord_done = False
    last_coord_seq = 0
    for idx, msg in enumerate(rows, start=1):
        try:
            seq = int(msg.get("seq", idx) or idx)
        except (TypeError, ValueError):
            seq = idx
        agent = str(msg.get("agent") or "").strip()
        text = str(msg.get("text") or "").strip()
        if seq > head_seq:
            head_seq = seq
        if agent.lower() == "coordinator":
            last_coord_seq = max(last_coord_seq, seq)
            if _DONE_TAG_RE.search(text):
                coord_done = True
        if seq > last_board_seq:
            short = {"seq": seq, "agent": agent, "text": text[:MAX_BOARD_MSG_CHARS]}
            delta.append(short)
            if _STALL_TAG_RE.search(text) or str(msg.get("kind") or "").lower() == "stall":
                stall_posts.append(short)
    return delta[-MAX_BOARD_DELTA_MSGS:], head_seq, coord_done, stall_posts, last_coord_seq


def _collect_hot_workers(target_cid: str, brain_dir: Path | None, now_ts: float) -> list[dict[str, Any]]:
    if not target_cid:
        return []
    candidates = [brain_dir] if brain_dir is not None else list(get_brain_dir_candidates(None))
    live_members: dict[str, Any] = {}
    chosen_bdir: Path | None = None
    for b_dir in candidates:
        if b_dir is None or not b_dir.is_dir():
            continue
        members, _, _ = load_swarm_members_state(b_dir, target_cid)
        if members:
            live_members = members
            chosen_bdir = b_dir
            break
    workers: list[dict[str, Any]] = []
    for cid, rec in live_members.items():
        info = _inspect_transcript(cid, chosen_bdir, now_ts)
        workers.append({
            "name": rec.name or cid[:8], "conversation_id": cid, "role": rec.role,
            "phase": rec.phase, "wake_mode": rec.wake_mode,
            "model_canonical": info["model_canonical"], "tokens": info["tokens"],
            "max_context_tokens": info["max_context_tokens"], "pct": info["pct"],
            "step_count": info["step_count"], "last_ts": info["last_ts"], "zone": info["zone"],
        })
    workers.sort(key=lambda w: (-float(w.get("pct", 0.0)), str(w.get("name", ""))))
    return workers


def _check_crosstalk_successor(target_cid: str, workspace_root: Path) -> str:
    if not target_cid:
        return ""
    p = workspace_root / ".agents" / "artifacts" / "crosstalk" / f"outbound_{target_cid}.json"
    if not p.is_file():
        return ""
    try:
        data = json.loads(p.read_text(encoding="utf-8", errors="replace"))
        if isinstance(data, Mapping):
            for key in ("conversation_id", "successor_cid", "next_cid", "to_conversation_id", "target_cid"):
                val = str(data.get(key) or "").strip()
                if val and val != target_cid:
                    return val
    except (OSError, json.JSONDecodeError, ValueError):
        pass
    return ""


def _collect_fleet_snapshot(state_dir: Path | None) -> dict[str, Any]:
    base = Path(state_dir) if state_dir is not None else get_state_dir()
    fleet: dict[str, Any] = {
        "fleet_id": "",
        "nodes_offline": [],
        "third_party_ttl": [],
        "monitor_cursor_verdicts": [],
        "recent_messages": [],
    }
    mon_path = base / "fleet" / "monitors.json"
    if mon_path.is_file():
        try:
            data = json.loads(mon_path.read_text(encoding="utf-8", errors="replace"))
            if isinstance(data, Mapping):
                fleet["fleet_id"] = str(data.get("fleet_id") or "").strip()
                head_seq = int(data.get("head_seq", 0) or 0)
                for member in data.get("members") or []:
                    if not isinstance(member, Mapping):
                        continue
                    verdict = evaluate_monitor_cursor(member, head_seq=head_seq)
                    if verdict.get("severity") in ("warn", "halt"):
                        fleet["monitor_cursor_verdicts"].append({"name": str(member.get("name") or "monitor"), **verdict})
                msgs = data.get("recent_messages")
                if isinstance(msgs, list):
                    fleet["recent_messages"] = msgs[-5:]
        except (OSError, json.JSONDecodeError, ValueError, TypeError):
            pass

    for nodes_cand in (base / "fleet_nodes.json", base / "watchtower" / "fleet_nodes.json"):
        if not nodes_cand.is_file():
            continue
        try:
            raw = json.loads(nodes_cand.read_text(encoding="utf-8", errors="replace"))
            if not isinstance(raw, Mapping):
                continue
            for node in raw.get("nodes") or []:
                if isinstance(node, Mapping) and node.get("reachable") is False:
                    fleet["nodes_offline"].append({
                        "alias": str(node.get("alias") or node.get("host") or "node"),
                        "host": str(node.get("host") or ""),
                        "status": str(node.get("status") or "unreachable"),
                    })
            tp_items = raw.get("third_party_sessions")
            if isinstance(tp_items, list):
                for item in tp_items:
                    if isinstance(item, Mapping):
                        rem = item.get("remaining_s")
                        if isinstance(rem, (int, float)) and not isinstance(rem, bool) and rem <= 60:
                            fleet["third_party_ttl"].append({
                                "session_id": str(item.get("session_id") or item.get("conversation_id") or "3p"),
                                "remaining_s": float(rem),
                            })
            tp_primary = raw.get("third_party_ttl")
            if isinstance(tp_primary, Mapping):
                rem = tp_primary.get("remaining_s")
                if isinstance(rem, (int, float)) and not isinstance(rem, bool) and rem <= 60:
                    fleet["third_party_ttl"].append({
                        "session_id": str(tp_primary.get("session_id") or "primary"),
                        "remaining_s": float(rem),
                    })
            break
        except (OSError, json.JSONDecodeError, ValueError, TypeError):
            continue
    return fleet


def _collect_git_ops(
    workspace_root: Path,
    git_runner: Callable[..., Any] | None,
) -> dict[str, Any]:
    info: dict[str, Any] = {"head": "", "branch": "", "dirty_count": 0, "worktrees": 0}
    if git_runner is not None:
        try:
            res = git_runner(workspace_root)
            if isinstance(res, Mapping):
                info.update(res)
                return info
        except Exception:  # noqa: BLE001 — fail-open probe
            return info
    try:
        head = subprocess.run(
            ["git", "--no-optional-locks", "-C", str(workspace_root), "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=2.0, check=False,
        )
        st = subprocess.run(
            ["git", "--no-optional-locks", "-C", str(workspace_root), "status", "--porcelain"],
            capture_output=True, text=True, timeout=2.0, check=False,
        )
        wt = subprocess.run(
            ["git", "--no-optional-locks", "-C", str(workspace_root), "worktree", "list", "--porcelain"],
            capture_output=True, text=True, timeout=2.0, check=False,
        )
        if head.returncode == 0:
            info["head"] = head.stdout.strip()
        if st.returncode == 0:
            info["dirty_count"] = len([ln for ln in st.stdout.splitlines() if ln.strip()])
        if wt.returncode == 0:
            info["worktrees"] = len([ln for ln in wt.stdout.splitlines() if ln.startswith("worktree ")])
    except (OSError, subprocess.SubprocessError):
        pass
    return info


def _collect_proc_rows(proc_runner: Callable[..., Any] | None) -> list[dict[str, Any]]:
    if proc_runner is not None:
        try:
            rows = proc_runner()
            return list(rows) if isinstance(rows, (list, tuple)) else []
        except Exception:  # noqa: BLE001 — fail-open probe
            return []
    try:
        res = subprocess.run(
            ["ps", "-eo", "pid,ppid,pcpu,pmem,etime,args"],
            capture_output=True, text=True, timeout=2.0, check=False,
        )
        if res.returncode != 0:
            return []
    except (OSError, subprocess.SubprocessError):
        return []
    out: list[dict[str, Any]] = []
    for line in res.stdout.splitlines()[1:]:
        parts = line.strip().split(None, 5)
        if len(parts) < 6:
            continue
        try:
            out.append({
                "pid": int(parts[0]), "ppid": int(parts[1]),
                "pcpu": float(parts[2]), "pmem": float(parts[3]),
                "etime": parts[4], "args": parts[5],
            })
        except ValueError:
            continue
    return out


def _collect_host_metrics(workspace_root: Path) -> dict[str, Any]:
    ram_pct: float | None = None
    meminfo = Path("/proc/meminfo")
    if meminfo.is_file():
        try:
            vals: dict[str, int] = {}
            for line in meminfo.read_text(encoding="utf-8", errors="replace").splitlines():
                if line.startswith(("MemTotal:", "MemAvailable:")):
                    k, v = line.split(":", 1)
                    vals[k] = int(v.strip().split()[0])
            if vals.get("MemTotal", 0) > 0:
                ram_pct = round((1.0 - (vals.get("MemAvailable", 0) / float(vals["MemTotal"]))) * 100.0, 1)
        except (OSError, ValueError):
            pass
    disk_pct: float | None = None
    try:
        du = shutil.disk_usage(workspace_root)
        if du.total > 0:
            disk_pct = round((du.used / float(du.total)) * 100.0, 1)
    except OSError:
        pass
    vram_pct: float | None = None
    drm = Path("/sys/class/drm")
    if drm.is_dir():
        try:
            for used_f in sorted(drm.glob("card*/device/mem_info_vram_used")):
                total_f = used_f.with_name("mem_info_vram_total")
                if total_f.is_file():
                    used = int(used_f.read_text(encoding="utf-8").strip())
                    total = int(total_f.read_text(encoding="utf-8").strip())
                    if total > 0:
                        vram_pct = round((used / float(total)) * 100.0, 1)
                        break
        except (OSError, ValueError):
            pass
    return {"ram_pct": ram_pct, "disk_pct": disk_pct, "vram_pct": vram_pct}


def _collect_quota(
    state_dir: Path | None,
    quota_runner: Callable[..., Any] | None,
    now_ts: float,
) -> dict[str, Any]:
    cached = load_quota_cache(state_dir=state_dir, ttl_s=DEFAULT_QUOTA_TTL_S, now_ts=now_ts)
    if isinstance(cached, Mapping):
        out = dict(cached)
        out["cached"] = True
        return out

    data: dict[str, Any] = {"remaining_pct": None, "cached": False, "error": ""}
    try:
        parsed: Any = None
        if quota_runner is not None:
            parsed = quota_runner()
        else:
            res = subprocess.run(
                ["agy", "usage", "--json"],
                capture_output=True, text=True, timeout=3.0, check=False,
            )
            if res.returncode == 0 and res.stdout.strip():
                parsed = json.loads(res.stdout)
            else:
                data["error"] = "unavailable"
        if isinstance(parsed, Mapping):
            data.update(parsed)
            resp_text = str(parsed.get("response") or "")
            if resp_text and data.get("remaining_pct") is None:
                m_5h = _QUOTA_FIVE_HOUR_RE.search(resp_text)
                m_wk = _QUOTA_WEEKLY_RE.search(resp_text)
                vals: list[float] = []
                if m_5h:
                    v5 = float(m_5h.group(1))
                    data["five_hour_pct"] = v5
                    vals.append(v5)
                if m_wk:
                    vw = float(m_wk.group(1))
                    data["weekly_pct"] = vw
                    vals.append(vw)
                if vals:
                    data["remaining_pct"] = min(vals)
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError, ValueError) as exc:
        data["error"] = type(exc).__name__

    if not data.get("error"):
        try:
            save_quota_cache(data, state_dir=state_dir, now_ts=now_ts)
        except OSError:
            pass
    return data


def _load_state_bundle(target_cid: str, state_dir: Path | None) -> tuple[dict[str, Any], dict[str, Any]]:
    if not target_cid:
        return {}, {}
    return (
        dict(load_regent_state(target_cid, state_dir=state_dir) or {}),
        dict(load_regent_ledger(target_cid, state_dir=state_dir) or {}),
    )


def _run_custom_probes(policy: Any, workspace_root: Path, proc_rows: list[dict[str, Any]]) -> dict[str, Any]:
    probes_policy = _policy_val(policy, "probes", None)
    if probes_policy is None:
        return {"json_metrics": [], "mount_paths": [], "process_watchlist": [], "netns": None}
    return dict(evaluate_custom_probes(probes_policy, workspace_root=workspace_root, proc_rows=proc_rows) or {})


def run_regent_probe(
    target_cid: str | None = None,
    *,
    workspace_root: Path | str | None = None,
    brain_dir: Path | str | None = None,
    state_dir: Path | str | None = None,
    regent_cid: str | None = None,
    policy: Any = None,
    advance_cursor: bool = True,
    quota_runner: Callable[..., Any] | None = None,
    proc_runner: Callable[..., Any] | None = None,
    git_runner: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Run a deterministic, read-only, <1.5s $0-token Regent telemetry probe."""
    t0 = time.monotonic()
    now_ts = time.time()
    ws_root = Path(workspace_root).resolve() if workspace_root else Path.cwd().resolve()
    b_dir = Path(brain_dir) if brain_dir is not None else None
    s_dir = Path(state_dir) if state_dir is not None else None

    eff_target, eff_regent = _resolve_target_cid(target_cid, regent_cid, b_dir)
    state, ledger = _load_state_bundle(eff_target, s_dir)
    last_board_seq = int(state.get("last_board_seq", 0) or 0)

    coord = _inspect_transcript(eff_target, b_dir, now_ts)
    regent_ctx = _inspect_transcript(eff_regent, b_dir, now_ts) if (eff_regent and eff_regent != eff_target) else {}
    delta, head_seq, coord_done, stall_posts, last_coord_seq = _collect_board_delta(eff_target, b_dir, last_board_seq)
    hot_workers = _collect_hot_workers(eff_target, b_dir, now_ts)
    successor_cid = _check_crosstalk_successor(eff_target, ws_root)
    fleet_snap = _collect_fleet_snapshot(s_dir)
    stale_monitors = list(fleet_snap["monitor_cursor_verdicts"])

    with ThreadPoolExecutor(max_workers=4) as pool:
        f_git = pool.submit(_collect_git_ops, ws_root, git_runner)
        f_host = pool.submit(_collect_host_metrics, ws_root)
        f_proc = pool.submit(_collect_proc_rows, proc_runner)
        f_quota = pool.submit(_collect_quota, s_dir, quota_runner, now_ts)
        git_info = f_git.result(timeout=4.0)
        host_info = f_host.result(timeout=4.0)
        proc_rows = f_proc.result(timeout=4.0)
        quota_info = f_quota.result(timeout=5.0)

    custom_probes = _run_custom_probes(policy, ws_root, proc_rows)
    goal_complete = bool(coord.get("goal_complete") or coord_done)

    snapshot: dict[str, Any] = {
        "schema": "regent.probe.v1",
        "timestamp": datetime.fromtimestamp(now_ts, tz=timezone.utc).isoformat().replace("+00:00", "Z"),
        "duration_ms": round((time.monotonic() - t0) * 1000.0, 1),
        "workspace_root": str(ws_root),
        "target_cid": eff_target,
        "regent_cid": eff_regent,
        "goal_mode_active": bool(coord.get("goal_mode_active")),
        "goal_complete": goal_complete,
        "coord": coord,
        "regent_ctx": regent_ctx,
        "hot_workers": hot_workers,
        "board_delta": delta,
        "stall_posts": stall_posts,
        "board_head_seq": head_seq,
        "last_coord_seq": last_coord_seq,
        "successor_cid": successor_cid,
        "stale_monitors": stale_monitors,
        "fleet": fleet_snap,
        "ops": {"git": git_info, "host": host_info, "proc_rows": proc_rows},
        "quota": quota_info,
        "custom_probes": custom_probes,
    }
    eval_out = evaluate_regent_signals(snapshot, state, ledger, policy)
    snapshot.update(eval_out)

    if advance_cursor and eff_target and head_seq > last_board_seq:
        state["last_board_seq"] = head_seq
        save_regent_state(eff_target, state, state_dir=s_dir)
    return snapshot


def format_compact_probe(snapshot: Mapping[str, Any]) -> str:
    """Format a Regent probe snapshot into <= 3,500 chars with all canonical sections."""
    coord = snapshot.get("coord") if isinstance(snapshot.get("coord"), Mapping) else {}
    reg = snapshot.get("regent_ctx") if isinstance(snapshot.get("regent_ctx"), Mapping) else {}
    auto = snapshot.get("autonomy") if isinstance(snapshot.get("autonomy"), Mapping) else {}
    ops = snapshot.get("ops") if isinstance(snapshot.get("ops"), Mapping) else {}
    git = ops.get("git") if isinstance(ops.get("git"), Mapping) else {}
    host = ops.get("host") if isinstance(ops.get("host"), Mapping) else {}
    quota = snapshot.get("quota") if isinstance(snapshot.get("quota"), Mapping) else {}
    custom = snapshot.get("custom_probes") if isinstance(snapshot.get("custom_probes"), Mapping) else {}

    lines = [
        f"TARGET: {snapshot.get('target_cid') or 'none'} (regent={snapshot.get('regent_cid') or 'none'})",
        f"GOAL_MODE: active={bool(snapshot.get('goal_mode_active'))} complete={bool(snapshot.get('goal_complete'))}",
        f"AUTONOMY: {auto.get('effective', 'advisory')} ({auto.get('source', 'default')})",
        f"CADENCE: {snapshot.get('cadence_state', 'CRUISE')} interval={snapshot.get('suggested_interval_s', 600)}s esc={bool(snapshot.get('escalation_eligible'))}",
        f"COORD: {coord.get('pct', 0.0)}% ({coord.get('tokens', 0)}/{coord.get('max_context_tokens', 0)}) steps={coord.get('step_count', 0)} zone={coord.get('zone', 'UNKNOWN')} model={coord.get('model_canonical') or 'unknown'}",
        f"REGENT_SELF: {reg.get('pct', 0.0)}% ({reg.get('tokens', 0)}/{reg.get('max_context_tokens', 0)})" if reg else "REGENT_SELF: n/a",
    ]
    workers = [w for w in (snapshot.get("hot_workers") or []) if isinstance(w, Mapping)]
    hot = [w for w in workers if str(w.get("zone") or "").upper() in ("AMBER", "RED", "RED_ALERT")]
    if hot:
        w_items = [f"{w.get('name')}:{w.get('pct', 0.0)}%({w.get('zone', '?')})" for w in hot[:6]]
        lines.append(f"HOT_WORKERS: {', '.join(w_items)}")
    elif workers:
        top = max(workers, key=lambda w: float(w.get("pct", 0.0) or 0.0))
        lines.append(f"HOT_WORKERS: none ({len(workers)} healthy, top={top.get('name')}:{top.get('pct', 0.0)}%)")
    else:
        lines.append("HOT_WORKERS: none")

    sigs = snapshot.get("signals") or []
    s_items = [f"{s.get('code')}[{s.get('severity')}]" for s in sigs[:8] if isinstance(s, Mapping)]
    lines.append(f"SIGNALS: {', '.join(s_items) if s_items else 'none'}")

    lines.append(
        f"OPS: head={git.get('head') or '?'} dirty={git.get('dirty_count', 0)} wt={git.get('worktrees', 0)} "
        f"ram={host.get('ram_pct')}% disk={host.get('disk_pct')}% vram={host.get('vram_pct')}%"
    )
    rem_pct = quota.get("remaining_pct")
    if rem_pct is None:
        lines.append("QUOTA: unavailable")
    else:
        lines.append(f"QUOTA: remaining={rem_pct}% cached={bool(quota.get('cached'))}")

    jm = [f"{m.get('name')}:{m.get('pct', 0)}%" for m in (custom.get("json_metrics") or [])[:4] if isinstance(m, Mapping)]
    pw = [f"{p.get('name')}:n={p.get('count', 0)}" for p in (custom.get("process_watchlist") or [])[:4] if isinstance(p, Mapping)]
    cp_str = ", ".join(jm + pw)
    lines.append(f"CUSTOM_PROBES: {cp_str if cp_str else 'none'}")

    header = "\n".join(lines) + "\nBOARD_DELTA:"
    remaining = max(0, MAX_COMPACT_CHARS - len(header) - 1)
    delta_lines: list[str] = []
    for msg in (snapshot.get("board_delta") or [])[-MAX_BOARD_DELTA_MSGS:]:
        if not isinstance(msg, Mapping):
            continue
        entry = f"  #{msg.get('seq')} {msg.get('agent')}: {str(msg.get('text') or '')[:160]}"
        if len("\n".join(delta_lines + [entry])) <= remaining:
            delta_lines.append(entry)
    if not delta_lines:
        return f"{header} none"[:MAX_COMPACT_CHARS]
    return f"{header}\n" + "\n".join(delta_lines)


__all__ = [
    "DEFAULT_QUOTA_TTL_S",
    "MAX_COMPACT_CHARS",
    "format_compact_probe",
    "run_regent_probe",
]

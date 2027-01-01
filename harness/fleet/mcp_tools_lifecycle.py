# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Leaf lifecycle orchestration for `fleet_model` MCP tool and `agyis fleet {model,suspend,revive}` CLI twins.

Delegates to `FleetBoardDriver.{switch_worker_model,suspend_worker,revive_worker}` when present
(post-merge), and provides a clean, D8-quota-enforced `board_db` fallback when absent.
Strictly acyclic leaf module: never imports `harness.fleet.mcp_tools` or `harness.commands`.
"""

from __future__ import annotations

import inspect
from pathlib import Path
import re
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from harness.fleet.board_db import FleetBoardDB
from harness.fleet.quota import UsageRunner, evaluate_quota_gate
from harness.policy.loader import load_policy_safe
from harness.policy.models import AgyisPolicy

VALID_EFFORTS = frozenset({"xhigh", "high", "medium", "low"})
_NUMBERED_SHARD_RE = re.compile(r"^(.+)-(\d+)$")

MkToolFn = Callable[..., Dict[str, Any]]
ToolErrorFn = Callable[[str], Dict[str, Any]]
UnlandedCheckFn = Callable[[str, Dict[str, Any]], int]


def has_unlanded_work(
    board_db: FleetBoardDB, fleet_id: str, member: Dict[str, Any], checker: Optional[UnlandedCheckFn]
) -> Tuple[bool, str]:
    """Return (blocked, warning_message) if a share worker has unlanded commits."""
    if str(member.get("workspace_mode") or "") != "share":
        return False, ""
    if checker is not None:
        ahead = int(checker(fleet_id, member) or 0)
        return (True, f"Worker '{member['name']}' has {ahead} unlanded commit(s) on branch '{member.get('branch_name', '')}'.") if ahead > 0 else (False, "")
    landed = any(
        str(h.get("worker_name") or "") == str(member["name"])
        and (str(h.get("status") or "").lower() == "landed" or str(h.get("gate2_verdict") or "").upper() == "PASS")
        for h in board_db.list_harvests(fleet_id, limit=50)
    )
    if not landed:
        return True, f"Refusing to kill share worker '{member['name']}' before `fleet_land` verifies branch '{member.get('branch_name', '')}'. Land first or pass force=true."
    return False, ""


def build_fleet_model_tool_definition(mk_tool: MkToolFn, model_meta: Dict[str, Any]) -> Dict[str, Any]:
    """Return the schema-validated `fleet_model` MCP tool definition."""
    return mk_tool(
        "fleet_model",
        "Switch a live or stopped fleet worker (exact name, shard prefix, or 'all') to another model/effort with D8 quota checks.",
        {
            "fleet_id": {"type": "string"},
            "name": {"type": "string", "description": "Worker name, shard prefix (e.g. 'author'), or 'all'."},
            "model": {"type": "string", "description": "Target model identifier."},
            "effort": {"type": "string", "enum": ["xhigh", "high", "medium", "low"]},
            "reason": {"type": "string"},
            "force": {"type": "boolean", "default": False},
        },
        model_meta,
        required=["name", "model"],
        read_only=False,
    )


def _refresh_ledger_if_dir(
    board_db: FleetBoardDB,
    fleet_id: str,
    fleet: Optional[Mapping[str, Any]],
    fallback_ws: Optional[Path],
) -> str:
    root_raw = str((fleet or {}).get("repo_root") or "").strip()
    root_path = Path(root_raw) if root_raw else fallback_ws
    if root_path is None or not root_path.is_dir():
        return ""
    try:
        return str(board_db.write_fleet_ledger(fleet_id, root_path))
    except (OSError, ValueError):
        return ""


def _resolve_repo_root(fleet: Optional[Mapping[str, Any]], fallback_ws: Optional[Path]) -> Optional[Path]:
    root_raw = str((fleet or {}).get("repo_root") or "").strip()
    if root_raw:
        candidate = Path(root_raw)
        if candidate.is_dir():
            return candidate
    if fallback_ws is not None and fallback_ws.is_dir():
        return fallback_ws
    return None


def _is_coordinator(member: Mapping[str, Any]) -> bool:
    return (
        str(member.get("role") or "").strip().lower() == "coordinator"
        or str(member.get("name") or "").strip().lower() == "coordinator"
    )


def _is_killed(member: Mapping[str, Any]) -> bool:
    return str(member.get("state") or "").strip().lower() == "killed"


def resolve_model_targets(
    board_db: FleetBoardDB, fleet_id: str, name: str
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """Resolve worker name, shard prefix, or 'all' into (live_targets, skipped_killed, error_payload)."""
    raw = (name or "").strip()
    if not raw:
        return [], [], {"ok": False, "fleet_id": fleet_id, "error": "Parameter 'name' is required."}
    low = raw.lower()
    if low == "all":
        workers = [m for m in board_db.list_members(fleet_id, include_killed=True) if not _is_coordinator(m)]
        live = [m for m in workers if not _is_killed(m)]
        killed = [m for m in workers if _is_killed(m)]
        if not live:
            return [], killed, {
                "ok": False,
                "fleet_id": fleet_id,
                "name": raw,
                "blocked": bool(killed),
                "killed_rejected": bool(killed),
                "skipped_killed": [m["name"] for m in killed],
                "error": f"No live (non-killed) workers found in fleet {fleet_id!r}.",
            }
        return live, killed, None

    exact = board_db.get_member(fleet_id, raw)
    if exact is not None:
        if _is_coordinator(exact):
            return [], [], {
                "ok": False,
                "fleet_id": fleet_id,
                "name": raw,
                "error": "Refusing to switch model for coordinator; target a worker, shard prefix, or 'all'.",
            }
        if _is_killed(exact):
            return [], [exact], {
                "ok": False,
                "fleet_id": fleet_id,
                "name": raw,
                "blocked": True,
                "killed_rejected": True,
                "error": f"Refusing to switch model for killed worker {raw!r}; spawn a new worker with fleet_add instead.",
            }
        return [exact], [], None

    matched: List[Dict[str, Any]] = []
    for member in board_db.list_members(fleet_id, include_killed=True):
        if _is_coordinator(member):
            continue
        m_name = str(member.get("name") or "").strip().lower()
        shard_match = _NUMBERED_SHARD_RE.match(m_name)
        if shard_match and shard_match.group(1) == low:
            matched.append(member)
    if not matched:
        return [], [], {
            "ok": False,
            "fleet_id": fleet_id,
            "name": raw,
            "error": f"Unknown fleet worker or shard prefix {raw!r} in fleet {fleet_id!r}.",
        }
    live = [m for m in matched if not _is_killed(m)]
    killed = [m for m in matched if _is_killed(m)]
    if not live:
        return [], killed, {
            "ok": False,
            "fleet_id": fleet_id,
            "name": raw,
            "blocked": True,
            "killed_rejected": True,
            "skipped_killed": [m["name"] for m in killed],
            "error": f"Refusing to switch model: all shard workers matching '{raw}-*' are killed.",
        }
    return live, killed, None


def _validate_effort(effort: str) -> Tuple[str, Optional[str]]:
    clean = (effort or "").strip().lower()
    if clean and clean not in VALID_EFFORTS:
        return "", f"Invalid effort {effort!r}; expected one of {sorted(VALID_EFFORTS)}."
    return clean, None


def _optional_switch_kwargs(
    driver_fn: Callable[..., Any],
    policy: Optional[AgyisPolicy],
    usage_runner: Optional[UsageRunner],
) -> Dict[str, Any]:
    """Build optional `policy`/`usage_runner` kwargs accepted by `driver_fn`."""
    extra_kwargs: Dict[str, Any] = {}
    try:
        sig = inspect.signature(driver_fn)
    except (TypeError, ValueError):
        return extra_kwargs
    has_var_kw = any(p.kind is inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
    if policy is not None and (has_var_kw or "policy" in sig.parameters):
        extra_kwargs["policy"] = policy
    if usage_runner is not None and (has_var_kw or "usage_runner" in sig.parameters):
        extra_kwargs["usage_runner"] = usage_runner
    return extra_kwargs


def _post_model_audit(
    board_db: FleetBoardDB,
    fleet_id: str,
    worker_name: str,
    model: str,
    effort: str,
    reason: str,
) -> Dict[str, Any]:
    """Emit the `[control:model]` audit post on the fleet board."""
    parts = [f"[control:model] {worker_name} -> {model}"]
    if effort:
        parts.append(f"effort={effort}")
    if reason:
        parts.append(f"reason={reason}")
    return board_db.post_message(fleet_id, "coordinator", " ".join(parts), kind="control")


def _execute_delegated_model(
    board_db: FleetBoardDB,
    fleet_id: str,
    name_clean: str,
    model_clean: str,
    effort_clean: str,
    reason_clean: str,
    force: bool,
    driver_fn: Callable[..., Any],
    targets: List[Dict[str, Any]],
    target_names: List[str],
    skipped_names: List[str],
    policy: Optional[AgyisPolicy],
    usage_runner: Optional[UsageRunner],
    eff_fleet: Optional[Mapping[str, Any]],
    fallback_ws: Optional[Path],
) -> Dict[str, Any]:
    """Delegate model switching to `driver.switch_worker_model` with audit post parity."""
    extra_kwargs = _optional_switch_kwargs(driver_fn, policy, usage_runner)
    results: List[Dict[str, Any]] = []
    audit_posts: List[Dict[str, Any]] = []
    first_fail: Optional[Dict[str, Any]] = None
    for member in targets:
        w_name = str(member["name"])
        raw_res = driver_fn(
            fleet_id, w_name, model_clean, effort=effort_clean, reason=reason_clean, force=bool(force), **extra_kwargs
        )
        item = dict(raw_res) if isinstance(raw_res, Mapping) else {"ok": bool(raw_res)}
        item.setdefault("worker", w_name)
        if item.get("ok", True):
            audit_msg = item.get("audit_post") or _post_model_audit(
                board_db, fleet_id, w_name, model_clean,
                str(item.get("effective_effort") or item.get("effort") or effort_clean or "").strip(),
                reason_clean,
            )
            item["audit_post"] = audit_msg
            audit_posts.append(audit_msg)
        results.append(item)
        if not item.get("ok", True) and first_fail is None:
            first_fail = item
    ok = first_fail is None
    refreshed = [board_db.get_member(fleet_id, w) or m for w, m in zip(target_names, targets)]
    ledger_path = _refresh_ledger_if_dir(board_db, fleet_id, eff_fleet, fallback_ws) if ok else ""
    payload: Dict[str, Any] = {
        "ok": ok, "fleet_id": fleet_id, "name": name_clean, "model": model_clean, "effort": effort_clean,
        "reason": reason_clean, "force": bool(force), "delegated": True, "targets": target_names,
        "skipped_killed": skipped_names, "results": results, "members": refreshed,
        "audit_posts": audit_posts, "fleet_ledger_path": ledger_path,
    }
    if len(refreshed) == 1:
        payload["member"] = refreshed[0]
    if len(audit_posts) == 1:
        payload["audit_post"] = audit_posts[0]
    if first_fail is not None:
        payload["error"] = str(first_fail.get("error") or first_fail.get("reason") or f"Failed switching model for {first_fail.get('worker')}.")
        for k in ("blocked", "gate", "quota", "killed_rejected"):
            if k in first_fail:
                payload[k] = first_fail[k]
    return payload


def execute_fleet_model(
    board_db: FleetBoardDB,
    fleet_id: str,
    name: str,
    model: str,
    *,
    driver: Optional[Any] = None,
    effort: str = "",
    reason: str = "",
    force: bool = False,
    policy: Optional[AgyisPolicy] = None,
    usage_runner: Optional[UsageRunner] = None,
    fleet: Optional[Mapping[str, Any]] = None,
    fallback_ws: Optional[Path] = None,
) -> Dict[str, Any]:
    """Switch model/effort for a worker, shard prefix, or 'all' (driver-delegated or DB fallback)."""
    name_clean = (name or "").strip()
    model_clean = (model or "").strip()
    reason_clean = (reason or "").strip()
    if not name_clean:
        return {"ok": False, "fleet_id": fleet_id, "error": "Parameter 'name' is required for fleet_model."}
    if not model_clean:
        return {"ok": False, "fleet_id": fleet_id, "error": "Parameter 'model' is required for fleet_model."}
    effort_clean, eff_err = _validate_effort(effort)
    if eff_err:
        return {"ok": False, "fleet_id": fleet_id, "error": eff_err}

    targets, skipped_killed, resolve_err = resolve_model_targets(board_db, fleet_id, name_clean)
    if resolve_err is not None:
        return resolve_err

    eff_fleet = fleet if fleet is not None else board_db.get_fleet(fleet_id)
    target_names = [str(m["name"]) for m in targets]
    skipped_names = [str(m["name"]) for m in skipped_killed]

    driver_fn = getattr(driver, "switch_worker_model", None)
    if callable(driver_fn):
        return _execute_delegated_model(
            board_db, fleet_id, name_clean, model_clean, effort_clean, reason_clean, bool(force),
            driver_fn, targets, target_names, skipped_names, policy, usage_runner, eff_fleet, fallback_ws,
        )

    repo_root = _resolve_repo_root(eff_fleet, fallback_ws)
    eff_policy = policy if policy is not None else load_policy_safe(workspace_root=repo_root)
    quota_gate = evaluate_quota_gate(
        policy=eff_policy,
        workspace_root=repo_root,
        requested_effort=effort_clean or None,
        model=model_clean,
        force=bool(force),
        runner=usage_runner,
    )
    if not quota_gate.allowed:
        return {
            "ok": False,
            "blocked": True,
            "gate": "quota_d8",
            "fleet_id": fleet_id,
            "name": name_clean,
            "model": model_clean,
            "effort": effort_clean,
            "quota": quota_gate.to_dict(),
            "error": quota_gate.reason,
        }

    eff_effort = str(quota_gate.recommended_effort or effort_clean or "").strip()
    results = []
    audit_posts: List[Dict[str, Any]] = []
    updated_members: List[Dict[str, Any]] = []
    for member in targets:
        w_name = str(member["name"])
        prev_model = str(member.get("model") or "")
        meta_patch: Dict[str, Any] = {
            "previous_model": prev_model,
            "model_switched_reason": reason_clean,
        }
        if eff_effort:
            meta_patch["effective_effort"] = eff_effort
        act = f"model -> {model_clean}" + (f" ({eff_effort})" if eff_effort else "")
        updated = board_db.update_member_activity(
            fleet_id, w_name, requested_model=model_clean, activity=act, metadata_patch=meta_patch
        ) or member
        audit_parts = [f"[control:model] {w_name} -> {model_clean}"]
        if eff_effort:
            audit_parts.append(f"effort={eff_effort}")
        if reason_clean:
            audit_parts.append(f"reason={reason_clean}")
        audit_msg = board_db.post_message(fleet_id, "coordinator", " ".join(audit_parts), kind="control")
        audit_posts.append(audit_msg)
        updated_members.append(updated)
        results.append({
            "ok": True,
            "worker": w_name,
            "previous_model": prev_model,
            "model": model_clean,
            "effort": eff_effort,
            "reason": reason_clean,
            "member": updated,
            "audit_post": audit_msg,
        })

    ledger_path = _refresh_ledger_if_dir(board_db, fleet_id, eff_fleet, fallback_ws)
    payload = {
        "ok": True,
        "fleet_id": fleet_id,
        "name": name_clean,
        "model": model_clean,
        "effort": eff_effort,
        "reason": reason_clean,
        "force": bool(force),
        "delegated": False,
        "quota": quota_gate.to_dict(),
        "targets": target_names,
        "skipped_killed": skipped_names,
        "results": results,
        "members": updated_members,
        "audit_posts": audit_posts,
        "fleet_ledger_path": ledger_path,
    }
    if len(updated_members) == 1:
        payload["member"] = updated_members[0]
        payload["audit_post"] = audit_posts[0]
    return payload


def execute_fleet_suspend(
    board_db: FleetBoardDB,
    fleet_id: str,
    worker_name: str,
    *,
    driver: Optional[Any] = None,
    reason: str = "idle_suspend",
    fleet: Optional[Mapping[str, Any]] = None,
    fallback_ws: Optional[Path] = None,
) -> Dict[str, Any]:
    """Suspend a fleet worker (driver-delegated when available, else clean board_db fallback)."""
    name_clean = (worker_name or "").strip()
    if not name_clean:
        return {"ok": False, "fleet_id": fleet_id, "error": "Worker 'name' is required for fleet suspend."}
    member = board_db.get_member(fleet_id, name_clean)
    if member is None:
        return {"ok": False, "fleet_id": fleet_id, "error": f"Unknown fleet member {name_clean!r} in fleet {fleet_id!r}."}
    if _is_coordinator(member):
        return {"ok": False, "fleet_id": fleet_id, "worker": name_clean, "error": "Refusing to suspend coordinator."}
    if _is_killed(member):
        return {
            "ok": False,
            "fleet_id": fleet_id,
            "worker": name_clean,
            "blocked": True,
            "killed_rejected": True,
            "error": f"Refusing to suspend killed worker {name_clean!r}.",
        }

    eff_reason = (reason or "").strip() or "idle_suspend"
    eff_fleet = fleet if fleet is not None else board_db.get_fleet(fleet_id)
    driver_fn = getattr(driver, "suspend_worker", None)
    if callable(driver_fn):
        raw_res = driver_fn(fleet_id, name_clean, reason=eff_reason)
        res_dict = dict(raw_res) if isinstance(raw_res, Mapping) else {"ok": bool(raw_res)}
        ok = bool(res_dict.get("ok", True))
        audit_msg = res_dict.get("audit_post")
        if ok and not audit_msg:
            audit_msg = board_db.post_message(
                fleet_id, "coordinator", f"[control:suspend] {name_clean} reason={eff_reason}", kind="control"
            )
        ledger_path = _refresh_ledger_if_dir(board_db, fleet_id, eff_fleet, fallback_ws) if ok else ""
        out: Dict[str, Any] = {
            "fleet_id": fleet_id,
            "worker": name_clean,
            "reason": eff_reason,
            **res_dict,
            "ok": ok,
            "delegated": True,
            "member": board_db.get_member(fleet_id, name_clean) or res_dict.get("member") or member,
            "fleet_ledger_path": ledger_path,
        }
        if audit_msg:
            out["audit_post"] = audit_msg
        return out

    stop_res: Optional[Dict[str, Any]] = None
    stop_fn = getattr(driver, "stop_worker", None)
    if callable(stop_fn):
        stop_res = stop_fn(fleet_id, name_clean)
    updated = board_db.update_member_activity(
        fleet_id,
        name_clean,
        state="stopped",
        activity=f"suspended: {eff_reason}",
        metadata_patch={"suspended": True, "suspend_reason": eff_reason},
    ) or member
    audit_msg = board_db.post_message(
        fleet_id, "coordinator", f"[control:suspend] {name_clean} reason={eff_reason}", kind="control"
    )
    ledger_path = _refresh_ledger_if_dir(board_db, fleet_id, eff_fleet, fallback_ws)
    return {
        "ok": True,
        "fleet_id": fleet_id,
        "worker": name_clean,
        "reason": eff_reason,
        "delegated": False,
        "driver_stop": stop_res,
        "member": updated,
        "audit_post": audit_msg,
        "fleet_ledger_path": ledger_path,
    }


def execute_fleet_revive(
    board_db: FleetBoardDB,
    fleet_id: str,
    worker_name: str,
    *,
    driver: Optional[Any] = None,
    message: str = "",
    model: str = "",
    effort: str = "",
    seq: int = 0,
    fleet: Optional[Mapping[str, Any]] = None,
    fallback_ws: Optional[Path] = None,
) -> Dict[str, Any]:
    """Revive a stopped/suspended fleet worker (driver-delegated when available, else clean board_db fallback)."""
    name_clean = (worker_name or "").strip()
    if not name_clean:
        return {"ok": False, "fleet_id": fleet_id, "error": "Worker 'name' is required for fleet revive."}
    effort_clean, eff_err = _validate_effort(effort)
    if eff_err:
        return {"ok": False, "fleet_id": fleet_id, "error": eff_err}

    member = board_db.get_member(fleet_id, name_clean)
    if member is None:
        return {"ok": False, "fleet_id": fleet_id, "error": f"Unknown fleet member {name_clean!r} in fleet {fleet_id!r}."}
    if _is_coordinator(member):
        return {"ok": False, "fleet_id": fleet_id, "worker": name_clean, "error": "Refusing to revive coordinator."}
    if _is_killed(member):
        return {
            "ok": False,
            "fleet_id": fleet_id,
            "worker": name_clean,
            "blocked": True,
            "killed_rejected": True,
            "error": f"Refusing to revive killed worker {name_clean!r}; spawn a new worker with fleet_add instead.",
        }

    msg_clean = (message or "").strip()
    model_clean = (model or "").strip()
    eff_fleet = fleet if fleet is not None else board_db.get_fleet(fleet_id)
    driver_fn = getattr(driver, "revive_worker", None)
    if callable(driver_fn):
        raw_res = driver_fn(
            fleet_id,
            name_clean,
            message=msg_clean,
            model=model_clean,
            effort=effort_clean,
            seq=int(seq or 0),
        )
        res_dict = dict(raw_res) if isinstance(raw_res, Mapping) else {"ok": bool(raw_res)}
        ok = bool(res_dict.get("ok", True))
        audit_msg = res_dict.get("audit_post")
        if ok and not audit_msg:
            audit_parts = [f"[control:revive] {name_clean}"]
            if model_clean:
                audit_parts.append(f"model={model_clean}")
            if effort_clean:
                audit_parts.append(f"effort={effort_clean}")
            if msg_clean:
                audit_parts.append(f"message={msg_clean[:120]}")
            audit_msg = board_db.post_message(fleet_id, "coordinator", " ".join(audit_parts), kind="control")
        ledger_path = _refresh_ledger_if_dir(board_db, fleet_id, eff_fleet, fallback_ws) if ok else ""
        out = {
            "fleet_id": fleet_id,
            "worker": name_clean,
            **res_dict,
            "ok": ok,
            "delegated": True,
            "member": board_db.get_member(fleet_id, name_clean) or res_dict.get("member") or member,
            "fleet_ledger_path": ledger_path,
        }
        if audit_msg:
            out["audit_post"] = audit_msg
        return out

    meta_patch: Dict[str, Any] = {
        "suspended": False,
        "revived": True,
        "cursor_halted_at": "",
        "cursor_halted_read_seq": -1,
        "steps_at_last_read": int(member.get("steps") or 0),
        "tokens_at_last_read": int(member.get("tokens_used") or 0),
    }
    if effort_clean:
        meta_patch["effective_effort"] = effort_clean
    if msg_clean:
        meta_patch["revive_message"] = msg_clean[:300]
    act = "revived" + (f" ({model_clean})" if model_clean else "")
    updated = board_db.update_member_activity(
        fleet_id,
        name_clean,
        state="waiting",
        requested_model=model_clean or None,
        activity=act,
        metadata_patch=meta_patch,
    ) or member
    audit_parts = [f"[control:revive] {name_clean}"]
    if model_clean:
        audit_parts.append(f"model={model_clean}")
    if effort_clean:
        audit_parts.append(f"effort={effort_clean}")
    if msg_clean:
        audit_parts.append(f"message={msg_clean[:120]}")
    audit_msg = board_db.post_message(fleet_id, "coordinator", " ".join(audit_parts), kind="control")
    ledger_path = _refresh_ledger_if_dir(board_db, fleet_id, eff_fleet, fallback_ws)
    return {
        "ok": True,
        "fleet_id": fleet_id,
        "worker": name_clean,
        "model": model_clean or str(updated.get("model") or ""),
        "effort": effort_clean,
        "message": msg_clean,
        "delegated": False,
        "driver_attached": False,
        "db_only": True,
        "note": (
            "Updated board.db metadata only (no live FleetBoardDriver attached). "
            "Run revive via the active MCP server/broker session to spawn a worker subprocess."
        ),
        "member": updated,
        "audit_post": audit_msg,
        "fleet_ledger_path": ledger_path,
    }


def handle_fleet_model_tool(
    server: Any,
    args: Dict[str, Any],
    _tool_error: ToolErrorFn,
    *,
    ctx: Any,
    board_db: FleetBoardDB,
    driver: Any,
    default_ws: Path,
    fid: str,
    fleet: Optional[Mapping[str, Any]],
) -> Dict[str, Any]:
    """MCP tool handler for `fleet_model`."""
    res = execute_fleet_model(
        board_db,
        fid,
        str(args.get("name") or ""),
        str(args.get("model") or ""),
        driver=driver,
        effort=str(args.get("effort") or ""),
        reason=str(args.get("reason") or ""),
        force=bool(args.get("force", False)),
        policy=getattr(ctx, "policy", None),
        usage_runner=getattr(ctx, "usage_runner", None),
        fleet=fleet,
        fallback_ws=default_ws,
    )
    if not res.get("ok"):
        return {
            "content": [{"type": "text", "text": str(res.get("error") or "fleet_model failed.")}],
            "structuredContent": res,
            "isError": True,
        }
    targets_csv = ", ".join(f"`{w}`" for w in res.get("targets", ()))
    eff_suffix = f" (effort `{res['effort']}`)" if res.get("effort") else ""
    mode_tag = "driver" if res.get("delegated") else "board_db"
    text = f"Switched {targets_csv} in Fleet `{fid}` to model `{res['model']}`{eff_suffix} [{mode_tag}]."
    return server._build_result(text, res)


__all__ = [
    "VALID_EFFORTS",
    "build_fleet_model_tool_definition",
    "execute_fleet_model",
    "execute_fleet_revive",
    "execute_fleet_suspend",
    "handle_fleet_model_tool",
    "has_unlanded_work",
    "resolve_model_targets",
]

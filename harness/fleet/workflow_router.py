# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Unified `/subagent-router` (A-L) -> `/fleet` Workflow Planner & Auto-Node Resolver.

Maps all 12 canonical SWE workflows (`A`..`L` and mnemonic aliases) onto live online
Ring 3 nodes with `Author != Verifier` cross-node isolation, Anchor-pinned GPG custody,
nested-swarm lead hints, and ready-to-use `fleet_plan_payload` + `fleet_add_templates`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from harness.fleet.board_client import resolve_nodes_snapshot_path
from harness.fleet.manifest import FleetManifest, load_manifest
from harness.fleet.ops import _TASK_ROUTING_PROFILES, route_task
from harness.policy.models import AgyisPolicy
from harness.subagents.routing import CANONICAL_ROUTES, WorkflowRoute, get_route

_WORKFLOW_ALIASES: Dict[str, str] = {
    "bugfix": "A", "feature": "B", "single": "C", "arch": "D", "overhaul": "D",
    "heisenbug": "E", "macro": "F", "macro-reg": "F", "research": "G",
    "cleanroom": "H", "merge": "I", "victory": "J", "issues": "K", "fuzz": "L",
}
_WORKFLOW_STAGES: Dict[str, Tuple[str, ...]] = {
    "A": ("investigator", "planner", "builder", "reviewer", "custodian", "auditor"),
    "B": ("planner", "coordinator", "builder", "reviewer", "custodian", "auditor"),
    "C": ("builder", "reviewer", "custodian", "auditor"),
    "D": ("architect", "reviewer", "custodian", "auditor"),
    "E": ("investigator", "builder", "reviewer", "custodian", "auditor"),
    "F": ("architect", "investigator", "reviewer", "custodian", "auditor"),
    "G": ("coordinator", "planner", "investigator"),
    "H": ("investigator", "coordinator", "builder", "reviewer", "custodian", "auditor"),
    "I": ("architect", "reviewer", "custodian", "auditor"),
    "J": ("auditor", "reviewer"),
    "K": ("coordinator", "custodian"),
    "L": ("investigator", "builder", "reviewer", "custodian", "auditor"),
}
_FANOUT_LEADS: Dict[str, frozenset[str]] = {
    "B": frozenset({"builder"}), "D": frozenset({"architect"}),
    "G": frozenset({"investigator"}), "L": frozenset({"builder"}),
}
_AUTHOR_STAGES = frozenset({"builder", "architect"})
_VERIFIER_STAGES = frozenset({"reviewer", "auditor"})
_ANCHOR_STAGES = frozenset({"custodian", "coordinator"})
_STAGE_SUMMARIES: Dict[str, str] = {
    "investigator": "Read-only RCA and deterministic reproduction",
    "planner": "Contract/import design and implementation plan synthesis",
    "builder": "Isolated worktree implementation and component tests",
    "architect": "Cross-module synthesis and sub-task delegation",
    "reviewer": "Independent diff audit against universal invariants (Hammer)",
    "custodian": "Anchor-pinned 4-pillar AFF gate, ledger, and GPG commit/merge",
    "auditor": "Independent hermetic QA test suite and <1.0s benchmark certification",
    "coordinator": "Plan lock-in, synthesis, and stage promotion",
}
_STAGE_TASKS: Dict[str, str] = {
    "investigator": "research", "planner": "research", "builder": "build",
    "architect": "build", "reviewer": "review", "auditor": "audit",
}


def resolve_workflow_route(query: str) -> Optional[WorkflowRoute]:
    """Resolve workflow letter `A`..`L`, `workflow-X`, or mnemonic alias to canonical `WorkflowRoute`."""
    raw = (query or "").strip().lower()
    if not raw:
        return None
    if raw.startswith("workflow-") and len(raw) == 10:
        raw = raw[-1]
    letter = _WORKFLOW_ALIASES.get(raw)
    if letter:
        return next((r for r in CANONICAL_ROUTES if r.letter == letter), None)
    return get_route(raw)


def is_unambiguous_workflow_query(query: str) -> bool:
    """Return True when `query` names a workflow (`A`..`L` or non-colliding alias) not in task profiles."""
    raw = (query or "").strip().lower()
    return bool(raw) and raw not in _TASK_ROUTING_PROFILES and resolve_workflow_route(raw) is not None


def _normalize_excludes(exclude_nodes: Union[str, Sequence[str], None]) -> List[str]:
    if not exclude_nodes:
        return []
    items = [exclude_nodes] if isinstance(exclude_nodes, str) else list(exclude_nodes)
    out: List[str] = []
    seen: set[str] = set()
    for item in items:
        for tok in str(item).split(","):
            clean = tok.strip()
            if clean and clean.lower() not in seen:
                seen.add(clean.lower())
                out.append(clean)
    return out


def _pick_candidate(routing: Mapping[str, Any], *, allow_virtual: bool = False) -> Optional[Dict[str, Any]]:
    cands = [c for c in (routing.get("candidates") or ()) if isinstance(c, dict)]
    if not cands:
        return None
    return cands[0] if allow_virtual else next((c for c in cands if c.get("kind") == "physical"), None)


def resolve_auto_node(
    node: Optional[str], *, task_type: str = "", exclude_nodes: Union[str, Sequence[str]] = (),
    fallback_excludes: Union[str, Sequence[str], None] = (), offload: bool = False,
    required_tags: Sequence[str] = (), prefer_local: bool = False, allow_virtual: bool = False,
    include_offline: bool = False, manifest: Optional[FleetManifest] = None,
    manifest_path: Optional[Union[str, Path]] = None, policy: Optional[AgyisPolicy] = None,
    workspace_root: Optional[Union[str, Path]] = None, nodes_snapshot: Optional[Dict[str, Any]] = None,
    snapshot_path: Optional[Union[str, Path]] = None, transport: Optional[str] = None,
) -> Dict[str, Any]:
    """Resolve `node='auto'` via live-telemetry `route_task()`, or pass explicit aliases through."""
    raw_node = (node or "").strip()
    if raw_node.lower() != "auto":
        return {"ok": True, "auto": False, "node": raw_node or "local", "reasons": [], "same_node_fallback": False, "routing": None}

    eff_task = (task_type or "").strip().lower() or ("offload" if offload else "build")
    excludes = _normalize_excludes(exclude_nodes)
    fb_excludes = _normalize_excludes(fallback_excludes) if fallback_excludes is not None else []
    common_kw: Dict[str, Any] = {
        "required_tags": required_tags, "prefer_local": prefer_local, "manifest": manifest,
        "manifest_path": manifest_path, "policy": policy, "workspace_root": workspace_root,
        "nodes_snapshot": nodes_snapshot, "snapshot_path": snapshot_path,
        "include_offline": include_offline, "offload": offload, "transport": transport,
    }
    routing = route_task(eff_task, exclude_nodes=excludes, **common_kw)
    chosen = _pick_candidate(routing, allow_virtual=allow_virtual)
    same_node_fallback = False
    if chosen is None and excludes and {e.lower() for e in fb_excludes} != {e.lower() for e in excludes}:
        fb_routing = route_task(eff_task, exclude_nodes=fb_excludes, **common_kw)
        chosen = _pick_candidate(fb_routing, allow_virtual=allow_virtual)
        if chosen is not None:
            routing, same_node_fallback = fb_routing, True

    if chosen is None:
        return {"ok": False, "auto": True, "node": "", "reasons": [], "same_node_fallback": False, "error": f"No online target matched auto-routing for task_type={eff_task!r}.", "routing": routing}

    reasons = list(chosen.get("reasons") or []) + (["same_node_fallback"] if same_node_fallback else [])
    return {
        "ok": True, "auto": True, "node": str(chosen["target"]), "is_local": chosen.get("surface") == "ring3_local",
        "kind": str(chosen.get("kind") or "physical"), "score": chosen.get("score", 0.0),
        "reasons": reasons, "same_node_fallback": same_node_fallback, "routing": routing,
    }


def resolve_mcp_add_target(
    args: Mapping[str, Any], *, is_cloud: bool, role: str, manifest: Optional[FleetManifest] = None,
    manifest_path: Optional[Union[str, Path]] = None, policy: Optional[AgyisPolicy] = None,
    repo_root: Optional[Path] = None, state_dir: Optional[Path] = None,
) -> Tuple[Optional[str], Optional[Dict[str, Any]], Optional[str]]:
    """Compact helper for `fleet_add` handling `node='auto'` with `task_type` and `exclude_nodes`."""
    if is_cloud:
        return "cloud:gemini-api", None, None
    raw_node = str(args.get("node") or "local").strip() or "local"
    if raw_node.lower() != "auto":
        return raw_node, None, None
    raw_task = str(args.get("task_type") or "").strip().lower() or (
        "verify" if role == "verifier" else ("custodian" if role == "coordinator" else "build")
    )
    snap = resolve_nodes_snapshot_path(fallback_state_dir=state_dir, for_write=False)
    req_transport = str(args.get("transport") or "headless_stream").strip().lower() or "headless_stream"
    res = resolve_auto_node(
        "auto", task_type=raw_task, exclude_nodes=args.get("exclude_nodes") or (),
        offload=(role != "coordinator" and raw_task not in {"merge", "custodian", "gpg"}),
        manifest=manifest, manifest_path=manifest_path, policy=policy,
        workspace_root=repo_root, snapshot_path=snap if snap.is_file() else None,
        transport=req_transport,
    )
    if not res.get("ok"):
        return None, res, str(res.get("error") or "Auto-routing failed for fleet_add.")
    return str(res["node"]), res, None


def _place_stage(
    idx: int, spec: str, *, letter: str, anchor_alias: str, base_excludes: List[str],
    author_nodes: List[str], fanout_set: frozenset[str], offload: bool, prefer_nested_swarm: bool,
    include_offline: bool, manifest: FleetManifest, nodes_snapshot: Optional[Dict[str, Any]],
    snapshot_path: Optional[Union[str, Path]],
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Place one workflow stage on the optimal online node, enforcing anchor pins & Author != Verifier."""
    task_type = ("merge" if letter == "I" else "custodian") if spec == "custodian" else (
        "interactive" if spec == "coordinator" else ("fuzz" if letter == "L" and spec in {"investigator", "builder"} else _STAGE_TASKS.get(spec, "offload"))
    )
    pinned = spec in _ANCHOR_STAGES
    excludes = list(base_excludes)
    if spec in _VERIFIER_STAGES:
        for an in author_nodes:
            if an.lower() not in {e.lower() for e in excludes}:
                excludes.append(an)

    same_fb = False
    if pinned:
        routing = route_task(
            "custodian" if spec == "custodian" else "interactive", prefer_local=True,
            manifest=manifest, nodes_snapshot=nodes_snapshot, snapshot_path=snapshot_path,
            include_offline=True, offload=False,
        )
        cand = next((c for c in routing.get("candidates") or () if str(c.get("target") or "").lower() == anchor_alias.lower()), None)
        node, score = anchor_alias, float(cand["score"]) if cand else 50.0
        reasons = list(cand.get("reasons") or []) if cand else []
        pin_tag = "anchor_pinned_gpg" if spec == "custodian" else "anchor_pinned_coordinator"
        if pin_tag not in reasons:
            reasons.insert(0, pin_tag)
        telemetry = cand.get("telemetry") if cand else None
    else:
        auto = resolve_auto_node(
            "auto", task_type=task_type, exclude_nodes=excludes, fallback_excludes=base_excludes,
            offload=offload, include_offline=include_offline, manifest=manifest,
            nodes_snapshot=nodes_snapshot, snapshot_path=snapshot_path,
            transport="headless_stream" if offload else None,
        )
        routing, same_fb = auto.get("routing") or {}, bool(auto.get("same_node_fallback"))
        if auto.get("ok"):
            node, score, reasons = str(auto["node"]), float(auto.get("score") or 0.0), list(auto.get("reasons") or [])
            cand = next((c for c in routing.get("candidates") or () if c.get("target") == node), None)
            telemetry = cand.get("telemetry") if cand else None
        else:
            node, score, reasons, telemetry = anchor_alias, 0.0, ["fallback_anchor_no_online_match"], None
            same_fb = spec in _VERIFIER_STAGES and anchor_alias.lower() in {a.lower() for a in author_nodes}

    is_anchor = node.lower() == anchor_alias.lower()
    nested = bool(prefer_nested_swarm and spec in fanout_set)
    role = "coordinator" if spec == "coordinator" else ("verifier" if spec in _VERIFIER_STAGES else ("lead" if nested else "worker"))
    stage = {
        "order": idx, "stage": spec, "specialist": spec, "worker_name": spec, "task_type": task_type,
        "node": node, "is_anchor": is_anchor, "role": role, "nested_swarm": nested,
        "workspace": "share" if spec in _AUTHOR_STAGES else "inherit",
        "transport": "local" if is_anchor else "headless_stream",
        "pinned_anchor": pinned, "same_node_fallback": same_fb, "excluded_nodes": excludes,
        "score": score, "reasons": reasons, "telemetry": telemetry,
    }
    return stage, routing


def _build_plan_and_templates(route: WorkflowRoute, stages: Sequence[Dict[str, Any]]) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    plan_tasks: Dict[str, str] = {}
    exec_names: List[str] = []
    verify_names: List[str] = []
    templates: List[Dict[str, Any]] = []
    for st in stages:
        spec, desc = st["specialist"], _STAGE_SUMMARIES.get(st["specialist"], st["specialist"])
        plan_tasks[st["worker_name"]] = f"[AGYIS-ROLE: {spec}] {desc} on {st['node']}"
        (verify_names if spec in (_VERIFIER_STAGES | {"custodian"}) else exec_names).append(st["worker_name"])
        if spec != "coordinator":
            templates.append({
                "name": st["worker_name"], "node": st["node"], "role": st["role"],
                "nested_swarm": st["nested_swarm"], "workspace": st["workspace"], "transport": st["transport"],
                "task_type": st["task_type"], "exclude_nodes": st["excluded_nodes"],
                "brief": f"[AGYIS-ROLE: {spec}] Route {route.letter} ({route.title}): {desc}. Report to @coordinator with [done].",
            })
    threads: List[Dict[str, Any]] = []
    if exec_names:
        threads.append({"id": "t-execute", "title": "Discovery & Execution", "goal": route.primary_deliverable, "tasks": exec_names})
    if verify_names:
        threads.append({"id": "t-verify", "title": "Verification & Anchor Custody", "goal": "Independent Hammer, AFF/GPG custody, and QA audit", "tasks": verify_names})
    return {"goal": {"title": f"Route {route.letter}: {route.title}", "line": route.pipeline_route}, "tasks": plan_tasks, "threads": threads}, templates


def plan_fleet_workflow(
    workflow: str, *, offload: bool = True, prefer_nested_swarm: bool = True,
    exclude_nodes: Union[str, Sequence[str]] = (), include_offline: bool = False,
    manifest: Optional[FleetManifest] = None, manifest_path: Optional[Union[str, Path]] = None,
    policy: Optional[AgyisPolicy] = None, nodes_snapshot: Optional[Dict[str, Any]] = None,
    snapshot_path: Optional[Union[str, Path]] = None, workspace_root: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Plan a full `/subagent-router` (A-L) workflow across online Ring 3 fleet nodes."""
    route = resolve_workflow_route(workflow)
    if route is None:
        return {"ok": False, "workflow": workflow, "error": f"Unknown workflow {workflow!r}; expected A-L or canonical alias."}

    eff_manifest = manifest or load_manifest(manifest_path, policy=policy, workspace_root=workspace_root, missing_ok=True)
    anchor_node = eff_manifest.get_node(eff_manifest.anchor) or next((n for n in eff_manifest.nodes if n.is_local or n.role == "anchor"), None)
    anchor_alias = anchor_node.alias if anchor_node is not None else (eff_manifest.anchor or "anchor")
    base_excludes, fanout_set = _normalize_excludes(exclude_nodes), _FANOUT_LEADS.get(route.letter, frozenset())

    stages: List[Dict[str, Any]] = []
    author_nodes: List[str] = []
    excluded_offline: set[str] = set()
    live_used, snap_age = False, None

    for idx, spec in enumerate(_WORKFLOW_STAGES[route.letter], start=1):
        st, routing = _place_stage(
            idx, spec, letter=route.letter, anchor_alias=anchor_alias, base_excludes=base_excludes,
            author_nodes=author_nodes, fanout_set=fanout_set, offload=offload,
            prefer_nested_swarm=prefer_nested_swarm, include_offline=include_offline,
            manifest=eff_manifest, nodes_snapshot=nodes_snapshot, snapshot_path=snapshot_path,
        )
        stages.append(st)
        if spec in _AUTHOR_STAGES and st["node"].lower() not in {a.lower() for a in author_nodes}:
            author_nodes.append(st["node"])
        if routing.get("live_telemetry_used"):
            live_used = True
            snap_age = routing.get("snapshot_age_s") if snap_age is None else snap_age
        excluded_offline.update(str(x) for x in (routing.get("excluded_offline") or ()))

    plan_payload, add_templates = _build_plan_and_templates(route, stages)
    verifiers = [s for s in stages if s["specialist"] in _VERIFIER_STAGES]
    any_fb = any(s["same_node_fallback"] for s in stages)
    return {
        "ok": True, "workflow": route.letter, "alias": route.alias, "title": route.title, "mode": route.mode.value,
        "pipeline_route": route.pipeline_route, "offload": bool(offload), "prefer_nested_swarm": bool(prefer_nested_swarm),
        "anchor": anchor_alias, "live_telemetry_used": live_used, "snapshot_age_s": snap_age,
        "excluded_offline": sorted(excluded_offline), "author_nodes": author_nodes,
        "cross_node_verified": bool(verifiers and not any_fb), "same_node_fallback": any_fb,
        "stages": stages, "fleet_plan_payload": plan_payload, "fleet_add_templates": add_templates,
    }


__all__ = [
    "is_unambiguous_workflow_query", "plan_fleet_workflow", "resolve_auto_node",
    "resolve_mcp_add_target", "resolve_workflow_route",
]

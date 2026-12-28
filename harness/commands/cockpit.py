# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Agyis Cockpit Flight Director CLI Suite (PSL-SPEC-2026-COCKPIT-DIRECTOR-001 / Issue #92 / v2.2 D5).

Provides root flight deck status inspection, 4-Ring concentric routing briefings
(Inward, Workstation crosstalk, Local Fleet, Cloud Burst + Zero-Token plane),
12-workflow dispatch templates, and flight director invariant verification.
Zero external dependencies (100% Python Standard Library).
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

_logger = logging.getLogger(__name__)

from harness.trajectory.compaction_checkpoint import (
    collect_active_subagents,
    inspect_git_state,
)
from harness.utils.context import (
    get_active_brain_dir,
    is_in_live_home_gemini,
    is_in_temp_dir,
)
from harness.cockpit.rings import (
    OPERATIONAL_RING_ROUTES,
    build_ring_route_payload,
    format_ring_route_briefing,
    get_ring_route,
    get_rings_summary,
)
from harness.subagents.routing import (
    CANONICAL_ROUTES,
    build_stage_transition_payload,
    format_route_briefing,
    get_route,
)
from harness.subagents.stage_role import read_stage_role
from harness.utils import theme
from harness.utils.plan_parser import resolve_active_plan


def _classify_token_horizon(tokens: int, max_context_tokens: Optional[int] = None) -> Tuple[str, str]:
    """Classifies token count into Healthy, Amber, or Red Alert proximity zones."""
    from harness.hooks.token_proximity_guard import CONTEXT_WINDOW_TOKENS, get_scaled_thresholds

    eff_max = max_context_tokens if (max_context_tokens and max_context_tokens > 0) else CONTEXT_WINDOW_TOKENS
    amber_t, red_t = get_scaled_thresholds(eff_max)
    amber_k = int(round(amber_t / 1000))
    red_k = int(round(red_t / 1000))
    if tokens < amber_t:
        return "HEALTHY", f"{theme.badge('HEALTHY')} Healthy Zone (<{amber_k}k tokens)"
    elif tokens < red_t:
        return "AMBER", f"{theme.badge('AMBER')} Amber Warning Zone ({amber_k}k–{red_k - 1}k tokens)"
    else:
        return "RED_ALERT", f"{theme.badge('RED_ALERT')} Compaction Imminent (>={red_k}k tokens)"


def _get_active_checkpoint_info(
    workspace: Path, conv_id: Optional[str] = None
) -> Dict[str, Any]:
    """Inspects CID-scoped checkpoint under .agents/artifacts/checkpoints/ with explicit freshness & session scope."""
    if conv_id is None:
        from harness.subagents.liveness import resolve_active_root_conversation_id
        conv_id = resolve_active_root_conversation_id()

    cp_dir = workspace / ".agents" / "artifacts" / "checkpoints"
    scoped_candidates: List[Path] = []
    if conv_id:
        scoped_candidates.append(cp_dir / f"{conv_id}.md")
    scoped_candidates.append(cp_dir / "session.md")

    legacy_candidates: List[Path] = [
        workspace / ".agents" / "artifacts" / "cockpit_checkpoint.md",
        workspace / ".agents" / "artifacts" / "compaction_checkpoint_latest.md",
    ]

    target_cp = next((c for c in scoped_candidates if c.is_file()), None)
    scoped_to_session = target_cp is not None

    if target_cp is None:
        other_cps: List[Path] = []
        if cp_dir.is_dir():
            try:
                other_cps = sorted(
                    (p for p in cp_dir.glob("*.md") if p.is_file()),
                    key=lambda p: p.stat().st_mtime,
                    reverse=True,
                )
            except OSError:
                other_cps = []

        existing_legacy = [c for c in legacy_candidates if c.is_file()]
        legacy_cp: Optional[Path] = None
        if existing_legacy:
            try:
                legacy_cp = max(existing_legacy, key=lambda p: p.stat().st_mtime)
            except OSError:
                legacy_cp = existing_legacy[0]

        if other_cps:
            newest_cp = other_cps[0]
            if legacy_cp is None:
                target_cp = newest_cp
                scoped_to_session = conv_id is None
            else:
                try:
                    newest_mtime = newest_cp.stat().st_mtime
                    legacy_mtime = legacy_cp.stat().st_mtime
                except OSError:
                    newest_mtime, legacy_mtime = 0.0, 0.0
                if newest_mtime >= legacy_mtime:
                    target_cp = newest_cp
                    scoped_to_session = conv_id is None
                else:
                    target_cp = legacy_cp
                    scoped_to_session = True
        elif legacy_cp is not None:
            target_cp = legacy_cp
            scoped_to_session = True

    if target_cp is None:
        target_cp = scoped_candidates[0]
        return {
            "exists": False,
            "path": str(target_cp),
            "age_seconds": None,
            "is_fresh": False,
            "scoped_to_session": False,
        }

    try:
        mtime = target_cp.stat().st_mtime
        age_s = max(0.0, time.time() - mtime)
        return {
            "exists": True,
            "path": str(target_cp),
            "age_seconds": round(age_s, 1),
            "is_fresh": age_s <= 3600.0,  # fresh within 60 mins
            "scoped_to_session": scoped_to_session,
        }
    except Exception:
        return {
            "exists": False,
            "path": str(target_cp),
            "age_seconds": None,
            "is_fresh": False,
            "scoped_to_session": False,
        }


def _audit_inv1_product_drift(
    workspace: Path, allow_dirty: bool
) -> Tuple[bool, Dict[str, Any]]:
    """Invariant 1: Zero direct product code drift in root."""
    git_state = inspect_git_state(workspace)
    product_prefixes = ("harness/", "src/", "lib/", "tests/", "pipeline/")
    dirty_product_files = [
        f for f in (git_state.modified_files + git_state.untracked_files)
        if any(f.startswith(p) for p in product_prefixes)
    ]
    passed = len(dirty_product_files) == 0 or allow_dirty
    return passed, {
        "invariant": "Zero Product Code Drift",
        "description": "Root flight deck must not accumulate uncommitted product code edits.",
        "passed": passed,
        "details": f"{len(dirty_product_files)} uncommitted product files" if dirty_product_files else "Clean",
        "violations": dirty_product_files,
    }


def _audit_inv2_root_scratchpads(workspace: Path) -> Tuple[bool, Dict[str, Any]]:
    """Invariant 2: Clean scratchpads in repo root."""
    stray_root_files: List[str] = []
    try:
        for item in workspace.iterdir():
            if item.is_file() and not item.name.startswith("."):
                if item.suffix in (".py", ".sh", ".tmp", ".db", ".bak"):
                    if item.name not in ("agyis", "setup.py", "conftest.py"):
                        stray_root_files.append(item.name)
    except OSError as exc:
        _logger.debug("Failed to inspect root directory %s: %s", workspace, exc)
    passed = len(stray_root_files) == 0
    return passed, {
        "invariant": "Clean Root Scratchpads (AC5)",
        "description": "Repo root must remain clean of ephemeral scratch scripts and databases.",
        "passed": passed,
        "details": f"{len(stray_root_files)} stray root files" if stray_root_files else "Clean",
        "violations": stray_root_files,
    }


def _audit_inv3_orphaned_worktrees(workspace: Path) -> Tuple[bool, Dict[str, Any]]:
    """Invariant 3: No orphaned git worktrees."""
    orphaned_worktrees: List[str] = []
    try:
        res = subprocess.run(
            ["git", "worktree", "list", "--porcelain"],
            cwd=str(workspace),
            capture_output=True,
            text=True,
            timeout=1.5,
            check=False,
        )
        if res.returncode == 0:
            lines = res.stdout.splitlines()
            current_wt: Optional[str] = None
            for line in lines:
                stripped = line.strip()
                if not stripped:
                    current_wt = None
                elif line.startswith("worktree "):
                    current_wt = line[len("worktree "):].strip()
                    if not Path(current_wt).exists() and current_wt not in orphaned_worktrees:
                        orphaned_worktrees.append(current_wt)
                elif stripped == "prunable" or stripped.startswith("prunable "):
                    if current_wt and current_wt not in orphaned_worktrees:
                        orphaned_worktrees.append(current_wt)
    except (subprocess.SubprocessError, OSError) as exc:
        _logger.debug("git worktree inspection skipped: %s", exc)
    passed = len(orphaned_worktrees) == 0
    return passed, {
        "invariant": "No Orphaned Worktrees",
        "description": "All git worktrees must point to valid, reachable working directories.",
        "passed": passed,
        "details": f"{len(orphaned_worktrees)} missing worktrees" if orphaned_worktrees else "Clean",
        "violations": orphaned_worktrees,
    }


def _audit_inv4_checkpoint_availability(
    workspace: Path, active_conv: Optional[str]
) -> Dict[str, Any]:
    """Invariant 4: Checkpoint availability & freshness."""
    cp_info = _get_active_checkpoint_info(workspace, conv_id=active_conv)
    inv4_passed = bool(
        cp_info.get("exists")
        and cp_info.get("is_fresh")
        and cp_info.get("scoped_to_session", True)
    )
    cp_details = (
        f"Age: {cp_info.get('age_seconds')}s"
        if inv4_passed
        else (
            f"Stale/Unscoped ({cp_info.get('age_seconds')}s)"
            if cp_info.get("exists")
            else "Missing checkpoint"
        )
    )
    return {
        "invariant": "Active Checkpoint Availability",
        "description": "Fresh, session-scoped compaction checkpoint must be present in .agents/artifacts/checkpoints/.",
        "passed": inv4_passed,
        "details": cp_details,
        "violations": [] if inv4_passed else [cp_info["path"]],
    }


def _has_teamwork_artifacts(workspace: Path, app_teamwork_dir: Path, ignored_dirs: Any) -> bool:
    """Checks whether teamwork directories or transition payload files exist."""
    teamwork_dir = workspace / ".agents" / "teamwork"
    for tw_root in (teamwork_dir, app_teamwork_dir):
        if tw_root.is_dir():
            try:
                for child in tw_root.iterdir():
                    if child.is_dir() and not child.name.startswith(".") and child.name not in ignored_dirs:
                        if any(p.is_file() for p in child.rglob("*")):
                            return True
            except OSError as exc:
                _logger.debug("Skipping unreadable teamwork directory %s: %s", tw_root, exc)

    transition_candidates = [
        workspace / "agyis_stage_transition_payload.json",
        workspace / ".agents" / "artifacts" / "agyis_stage_transition_payload.json",
        teamwork_dir / "agyis_stage_transition_payload.json",
    ]
    if any(c.is_file() for c in transition_candidates):
        return True
    for search_dir in (workspace, workspace / ".agents" / "artifacts", teamwork_dir):
        if search_dir.is_dir():
            try:
                if any(search_dir.glob("agyis_stage_transition_*.json")):
                    return True
            except OSError as exc:
                _logger.debug("Skipping unreadable transition dir %s: %s", search_dir, exc)
    return False


def _audit_inv5_subagent_health(
    workspace: Path, active_conv: Optional[str], allow_dirty: bool
) -> Tuple[bool, Dict[str, Any]]:
    """Invariant 5: Subagent health and continuity liveness & transition truth."""
    from harness.subagents.liveness import (
        TEAMWORK_IGNORED_DIRS,
        get_app_data_dir,
        is_conversation_completed,
        probe_subagent_liveness,
    )

    brain_dir = get_active_brain_dir()
    if active_conv and not (brain_dir / active_conv).is_dir():
        active_conv = None
    raw_subagents = collect_active_subagents(workspace)
    subagents = []
    for s in raw_subagents:
        cid = getattr(s, "conversation_id", "")
        if active_conv and cid == active_conv:
            continue
        if is_conversation_completed(cid, brain_dir=brain_dir):
            continue
        subagents.append(s)

    red_subagents = [s for s in subagents if getattr(s, "health_zone", "") == "RED_ALERT"]

    dead_subagents = []
    try:
        liveness_statuses = probe_subagent_liveness(workspace_dir=workspace, conv_id=active_conv)
        dead_subagents = [
            s for s in liveness_statuses
            if s.liveness_state == "DEAD" and (not active_conv or s.conversation_id != active_conv)
        ]
    except Exception:
        dead_subagents = []

    truth_violations: list[str] = []
    app_teamwork_dir = get_app_data_dir() / "teamwork"
    if _has_teamwork_artifacts(workspace, app_teamwork_dir, TEAMWORK_IGNORED_DIRS):
        try:
            from harness.subagents.truth import validate_transition_payload_truth
            allow_synth = bool(os.environ.get("AGYIS_SYNTHETIC_TEST") == "1")
            is_truth_valid, truth_errors = validate_transition_payload_truth(
                workspace,
                allow_synthetic=allow_synth,
            )
            if not is_truth_valid:
                truth_violations.extend(truth_errors)
        except Exception as exc:
            truth_violations.append(f"Transition truth check error: {exc}")

    inv5_passed = len(red_subagents) == 0 and len(dead_subagents) == 0 and len(truth_violations) == 0
    inv5_ok = inv5_passed or allow_dirty

    violations = [
        f"{getattr(s, 'role', 'subagent')} ({getattr(s, 'conversation_id', '')[:8]}: {getattr(s, 'step_count', 0)} steps, ~{getattr(s, 'token_count', 0)} tokens)"
        for s in red_subagents
    ]
    violations.extend([
        f"DEAD: {s.role} ({s.conversation_id[:8]}: age {int(s.heartbeat_age_seconds)}s)"
        for s in dead_subagents
    ])
    violations.extend([f"TRUTH: {v}" for v in truth_violations])

    details_parts = [f"{len(subagents)} active subagents"]
    if red_subagents:
        details_parts.append(f"{len(red_subagents)} red alert")
    if dead_subagents:
        details_parts.append(f"{len(dead_subagents)} dead")
    if truth_violations:
        details_parts.append(f"{len(truth_violations)} truth violations")
    if not red_subagents and not dead_subagents and not truth_violations:
        details_parts.append("all healthy")

    return inv5_ok, {
        "invariant": "Subagent Cognitive Health",
        "description": "Active subagents must stay below RED_ALERT context thresholds (>=80% scaled context window), avoid DEAD liveness stalls, and carry verified transition payloads.",
        "passed": inv5_ok,
        "details": f"{details_parts[0]} ({', '.join(details_parts[1:])})",
        "violations": violations,
    }


def _audit_flight_director_invariants(
    workspace: Path, allow_dirty: bool = False
) -> Tuple[bool, List[Dict[str, Any]]]:
    """
    Audits the active workspace against the 5 Flight Director Invariants:
    1. Zero direct product code drift in root
    2. Clean scratchpads in root
    3. No orphaned worktrees
    4. Checkpoint availability / freshness
    5. Subagent health (no zombie/dead subagents)
    """
    from harness.subagents.liveness import resolve_active_root_conversation_id

    inv1_ok, inv1_res = _audit_inv1_product_drift(workspace, allow_dirty)
    inv2_ok, inv2_res = _audit_inv2_root_scratchpads(workspace)
    inv3_ok, inv3_res = _audit_inv3_orphaned_worktrees(workspace)

    active_conv = resolve_active_root_conversation_id()
    inv4_res = _audit_inv4_checkpoint_availability(workspace, active_conv)
    inv5_ok, inv5_res = _audit_inv5_subagent_health(workspace, active_conv, allow_dirty)

    results = [inv1_res, inv2_res, inv3_res, inv4_res, inv5_res]
    overall_pass = all(bool(r.get("passed")) for r in results)
    return overall_pass, results


def _cockpit_status(workspace: Path, is_json: bool) -> int:
    """Handles `agyis cockpit status`."""
    raw_tokens_env = os.environ.get("AGYIS_TOKEN_COUNT") or os.environ.get("AGYIS_CURRENT_TOKENS")
    tokens = 0
    if raw_tokens_env:
        try:
            tokens = int(raw_tokens_env)
        except ValueError:
            tokens = 0

    from harness.trajectory.health import CONTEXT_WINDOW_TOKENS, get_scaled_thresholds

    max_ctx = CONTEXT_WINDOW_TOKENS
    has_explicit_max = False
    scaled_fn = get_scaled_thresholds
    conv_id: Optional[str] = None
    try:
        from harness.hooks.token_proximity_guard import (
            get_active_conversation_context_window,
            get_active_conversation_tokens,
            get_conversations_dir,
            get_scaled_thresholds as guard_scaled_thresholds,
        )
        from harness.subagents.liveness import resolve_active_root_conversation_id
        scaled_fn = guard_scaled_thresholds
        conv_id = resolve_active_root_conversation_id()
        if not conv_id:
            conv_dir = get_conversations_dir()
            if conv_dir.is_dir():
                dbs = sorted([f for f in conv_dir.glob("*.db") if not f.name.endswith(".tmp")], key=lambda f: f.stat().st_mtime, reverse=True)
                if dbs:
                    conv_id = dbs[0].stem
        if conv_id:
            ctx_win = get_active_conversation_context_window(conv_id)
            has_explicit_max = bool(ctx_win.get("has_explicit_max_context", False))
            max_ctx = int(ctx_win.get("max_context_tokens") or CONTEXT_WINDOW_TOKENS)
            if tokens <= 0:
                tokens = int(ctx_win.get("tokens") or 0)
            if tokens <= 0:
                tokens = get_active_conversation_tokens(conv_id)
    except Exception as exc:
        _logger.debug("Token proximity lookup unavailable: %s", exc)

    if not has_explicit_max:
        env_max = os.environ.get("AGYIS_MAX_CONTEXT_TOKENS")
        if env_max:
            try:
                parsed_max = int(env_max.strip())
                if parsed_max > 0:
                    max_ctx = parsed_max
            except ValueError:
                pass

    amber_t, red_t = scaled_fn(max_ctx)
    zone_code, zone_label = _classify_token_horizon(tokens, max_context_tokens=max_ctx)
    git_state = inspect_git_state(workspace)
    subagents = collect_active_subagents(workspace)
    stage_role = read_stage_role(workspace)
    plan_path: Optional[Path] = None
    plan_source_type: str = "none"
    brain_base = get_active_brain_dir()
    allow_cid_brain = (not is_in_temp_dir(workspace)) or (not is_in_live_home_gemini(brain_base))
    if conv_id and allow_cid_brain:
        cid_plan = brain_base / conv_id / "implementation_plan.md"
        if cid_plan.is_file():
            plan_path = cid_plan
            plan_source_type = "session_brain"
    if plan_path is None:
        plan_path, plan_source_type = resolve_active_plan(
            conv_id=conv_id if allow_cid_brain else None,
            workspace_root=workspace,
            brain_dir=(brain_base / conv_id) if (conv_id and allow_cid_brain) else None,
            allow_unmarked_root_plans=False,
        )
    cp_info = _get_active_checkpoint_info(workspace, conv_id=conv_id)

    data: Dict[str, Any] = {
        "status": "ok",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "workspace": str(workspace),
        "flight_director": {
            "role": "ROLE_FLIGHT_DIRECTOR",
            "tokens_estimated": tokens,
            "max_context_tokens": max_ctx,
            "amber_threshold": amber_t,
            "red_threshold": red_t,
            "proximity_zone": zone_code,
            "proximity_label": zone_label,
        },
        "active_plan": str(plan_path) if plan_path else None,
        "source_type": plan_source_type,
        "active_plan_source_type": plan_source_type,
        "active_stage_role": stage_role,
        "git": {
            "branch": git_state.branch,
            "commit_short": git_state.commit_short,
            "is_dirty": git_state.is_dirty,
            "modified_files": git_state.modified_files,
            "untracked_files": git_state.untracked_files,
        },
        "subagents_active_count": len(subagents),
        "subagents": [
            {
                "conversation_id": getattr(s, "conversation_id", ""),
                "role": getattr(s, "role", "worker"),
                "steps": getattr(s, "step_count", 0),
                "tokens": getattr(s, "token_count", 0),
                "health": getattr(s, "health_zone", "HEALTHY"),
                "recommendation": getattr(s, "recommendation", "REUSE"),
            }
            for s in subagents
        ],
        "checkpoint": cp_info,
        "rings": get_rings_summary(),
    }

    if is_json:
        print(json.dumps(data, indent=2))
        return 0

    print(theme.banner("AGYIS COCKPIT FLIGHT DECK STATUS"))
    print(f"• Proximity Zone     : {zone_label} (~{tokens:,} / {max_ctx:,} tokens)")
    print(f"• Active Stage Role  : {stage_role.get('stage_name', 'None') if stage_role else 'ROOT_ATC'} ({stage_role.get('specialist_agent', 'cockpit_director') if stage_role else 'cockpit_director'})")
    if plan_path:
        print(f"• Active Plan        : {plan_path.name} (source_type: {plan_source_type})")
    else:
        print(f"• Active Plan        : None declared (source_type: {plan_source_type})")
    print(f"• Git State          : Branch '{git_state.branch}' @ {git_state.commit_short} ({'DIRTY' if git_state.is_dirty else 'CLEAN'})")
    if git_state.is_dirty:
        print(f"  └─ Modified: {len(git_state.modified_files)} | Untracked: {len(git_state.untracked_files)}")
    print(f"• Active Subagents   : {len(subagents)} registered in background")
    for s in subagents:
        cid_short = getattr(s, "conversation_id", "")[:8]
        steps = getattr(s, "step_count", 0)
        tokens_val = getattr(s, "token_count", 0)
        print(f"  └─ [{cid_short}] {getattr(s, 'role', 'worker')}: {steps} steps, ~{tokens_val:,} tokens [{getattr(s, 'health_zone', 'HEALTHY')}]")
    print(f"• Checkpoint Freshness: {'Fresh (' + str(cp_info.get('age_seconds')) + 's old)' if cp_info['is_fresh'] else ('Present' if cp_info['exists'] else 'Missing')}")
    print("• 4-Ring Routing     :")
    print("  ├─ Ring 1 (Inward)      : /swarm + invoke_subagent (Reasoning-Sandwich) · workflow · run_workflow | routes: A-L, code, prefix")
    print("  ├─ Ring 2 (Workstation) : crosstalk (100% single-host, strictly zero-SSH, D6 guards) | route: crosstalk")
    print("  ├─ Ring 3 (Local Fleet) : /fleet + fleet-ops · fleet MCP (fleet_init_session/add/post/read/plan/land/kill) + CLI (offload/send, nested /swarm, PeerWakeupRelay) | route: fleet")
    print("  └─ Ring 4 (Cloud Burst) : 4A cloud-status + 24 KiB onboard --remote-agent · 4B gemini-api agent run --body · hardened harvest | routes: cloud, remote-agent, harvest")
    print(theme.rule("━"))
    return 0


def _cockpit_route(
    args: argparse.Namespace,
    is_json: bool,
    workspace: Optional[Path] = None,
) -> int:
    """Handles `agyis cockpit route <letter|alias>` across 12 workflows and 4-Ring aliases."""
    query = getattr(args, "workflow", "") or ""
    task_id = getattr(args, "task_id", "TASK-001")
    route = get_route(query)
    if not route:
        ring_route = get_ring_route(query)
        if ring_route:
            if is_json:
                print(json.dumps(build_ring_route_payload(ring_route, task_id=task_id), indent=2))
            else:
                print(format_ring_route_briefing(ring_route, task_id=task_id))
            return 0

        valid_letters = ", ".join(r.letter for r in CANONICAL_ROUTES)
        valid_aliases = ", ".join(r.alias for r in CANONICAL_ROUTES)
        valid_ring_aliases = ", ".join(r.alias for r in OPERATIONAL_RING_ROUTES)
        if is_json:
            print(json.dumps({
                "status": "error",
                "error": f"Unknown workflow route: '{query}'",
                "valid_letters": [r.letter for r in CANONICAL_ROUTES],
                "valid_aliases": [r.alias for r in CANONICAL_ROUTES],
                "valid_ring_aliases": [r.alias for r in OPERATIONAL_RING_ROUTES],
            }, indent=2))
        else:
            print(theme.badge("FAIL", f"Error: Unknown workflow route '{query}'.", stream=sys.stderr), file=sys.stderr)
            print(f"Valid route letters: {valid_letters}", file=sys.stderr)
            print(f"Valid route aliases: {valid_aliases}", file=sys.stderr)
            print(f"Valid 4-ring aliases: {valid_ring_aliases}", file=sys.stderr)
        return 1

    if is_json:
        template_payload = build_stage_transition_payload(
            task_id=task_id,
            phase=f"Phase: {route.title}",
            stage=route.stage_sequence[0],
            sender_role="cockpit_director",
            next_recommended_stage=route.stage_sequence[1] if len(route.stage_sequence) > 1 else route.stage_sequence[0],
            plan_path=route.default_artifacts.get("plan_path"),
            reproduction_script=route.default_artifacts.get("reproduction_script"),
            report_path=route.default_artifacts.get("report_path"),
            workspace=workspace,
        )
        data = {
            "status": "ok",
            "ring": 1,
            "ring_name": "Inward",
            "letter": route.letter,
            "alias": route.alias,
            "mnemonic_aliases": list(route.mnemonic_aliases),
            "title": route.title,
            "starting_specialist": route.starting_specialist,
            "pipeline_route": route.pipeline_route,
            "mode": route.mode.value,
            "critical_invariants": route.critical_invariants,
            "primary_deliverable": route.primary_deliverable,
            "empirical_precedent": route.empirical_precedent,
            "stage_sequence": list(route.stage_sequence),
            "transition_payload_template": template_payload,
        }
        print(json.dumps(data, indent=2))
        return 0

    briefing = format_route_briefing(route, task_id=task_id, workspace=workspace)
    print(briefing)
    return 0


def _cockpit_verify(args: argparse.Namespace, workspace: Path, is_json: bool) -> int:
    """Handles `agyis cockpit verify`."""
    allow_dirty = bool(getattr(args, "allow_dirty", False))
    overall_pass, results = _audit_flight_director_invariants(workspace, allow_dirty=allow_dirty)

    if is_json:
        print(json.dumps({
            "status": "pass" if overall_pass else "fail",
            "workspace": str(workspace),
            "allow_dirty": allow_dirty,
            "invariants": results,
        }, indent=2))
        return 0 if overall_pass else 1

    print(theme.banner("AGYIS COCKPIT FLIGHT DECK INVARIANTS AUDIT"))
    for res in results:
        mark = theme.badge("PASS", "PASS") if res["passed"] else theme.badge("FAIL", "FAIL")
        print(f"{mark} | {res['invariant']}: {res['details']}")
        if not res["passed"] and res.get("violations"):
            for v in res["violations"][:5]:
                print(f"       └─ Violation: {v}")
            if len(res["violations"]) > 5:
                print(f"       └─ ... and {len(res['violations']) - 5} more")

    print(theme.rule("━"))
    if overall_pass:
        print(theme.badge("PASS", "Overall Result: PASSED (All Flight Director Invariants Verified)"))
        return 0
    print(theme.badge("FAIL", "Overall Result: FAILED (Flight Director Invariant Violations Detected)"))
    if not allow_dirty:
        print("Tip: Use --allow-dirty to permit in-flight uncommitted code modifications.")
    return 1


def cmd_cockpit(args: argparse.Namespace) -> int:
    """
    Subcommand dispatcher for `agyis cockpit`:
    - status: Flight deck metrics (tokens, active ladder stage, git, subagents).
    - route <letter|alias>: Workflow dispatch briefing & transition payload template.
    - verify: Invariant audit against the 5 Flight Director principles.
    """
    action = getattr(args, "cockpit_action", None) or "status"

    ws_val = getattr(args, "workspace", None)
    workspace = Path(ws_val).resolve() if ws_val else Path.cwd().resolve()
    is_json = bool(getattr(args, "json", False))

    if action == "status":
        return _cockpit_status(workspace, is_json)
    if action == "route":
        return _cockpit_route(args, is_json, workspace=workspace)
    if action == "verify":
        return _cockpit_verify(args, workspace, is_json)

    print(f"Unknown cockpit action: {action}", file=sys.stderr)
    return 1

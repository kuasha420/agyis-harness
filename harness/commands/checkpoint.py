# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Compaction Checkpoint Engine & CLI Command Suite (ADR-031 / Issue #77).
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import time
from typing import Any, Dict, Optional

from harness.trajectory.compaction_checkpoint import (
    collect_active_subagents,
    generate_compaction_checkpoint,
    inspect_git_state,
    prune_stale_checkpoints,
    resolve_checkpoint_retention,
)
from harness.trajectory.wakeup_envelope import (
    get_wakeup_envelope_path,
    write_wakeup_envelope,
)
from harness.utils.context import (
    get_active_brain_dir,
    get_active_conversation_id,
)


def _resolve_latest_checkpoint(workspace: Path, session_id: Optional[str] = None) -> tuple[Optional[Path], Path]:
    """Resolves active CID-scoped checkpoint first, then newest checkpoint, then legacy fallback."""
    conv_id = get_active_conversation_id(session_id)
    cp_dir = workspace / ".agents" / "artifacts" / "checkpoints"
    if conv_id:
        expected = cp_dir / f"{conv_id}.md"
        if expected.is_file():
            return expected, expected
    session_cp = cp_dir / "session.md"
    if session_cp.is_file() and not conv_id:
        return session_cp, session_cp
    if cp_dir.is_dir():
        cands = sorted(
            (p for p in cp_dir.glob("*.md") if p.is_file()),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if cands:
            return cands[0], cands[0]
    legacy = workspace / ".agents" / "artifacts" / "compaction_checkpoint_latest.md"
    default_expected = cp_dir / f"{conv_id}.md" if conv_id else session_cp
    if legacy.is_file():
        return legacy, default_expected
    return None, default_expected


def _resolve_checkpoint_inputs(
    args: argparse.Namespace,
) -> tuple[Optional[Any], Optional[Any], str, Optional[str], Optional[Path], int]:
    """Resolves shared checkpoint CLI parameters and auto-scaled trigger threshold."""
    plan_path = getattr(args, "plan", None)
    out_path = getattr(args, "out", None)
    role = getattr(args, "role", None) or os.environ.get("AGYIS_ROLE", "coordinator")

    from harness.trajectory.health import COMPACTION_THRESHOLD

    conv_id = get_active_conversation_id(getattr(args, "session_id", None), check_presence=True)
    brain_dir = Path(args.brain_dir) if getattr(args, "brain_dir", None) else None

    raw_trigger = getattr(args, "trigger_tokens", None)
    if raw_trigger is not None:
        trigger_tokens = int(raw_trigger)
    else:
        trigger_tokens = COMPACTION_THRESHOLD
        if conv_id:
            try:
                from harness.hooks.token_proximity_guard import get_active_conversation_context_window

                ctx_win = get_active_conversation_context_window(conv_id)
                trigger_tokens = int(ctx_win.get("compaction_threshold") or COMPACTION_THRESHOLD)
            except Exception:
                trigger_tokens = COMPACTION_THRESHOLD
    return plan_path, out_path, role, conv_id, brain_dir, trigger_tokens


def _emit_checkpoint_error(msg: str, workspace: Path, is_json: bool) -> int:
    """Emits structured JSON or themed stderr error for checkpoint failures and returns 1."""
    if is_json:
        print(json.dumps({"status": "error", "error": msg, "workspace": str(workspace)}))
    else:
        from harness.utils import theme

        sys.stderr.write(theme.badge("FAIL", msg, stream=sys.stderr) + "\n")
    return 1


def _checkpoint_generate(args: argparse.Namespace, workspace: Path, is_json: bool) -> int:
    """Handles `agyis checkpoint generate|create`."""
    if not workspace.is_dir():
        return _emit_checkpoint_error(
            f"Workspace path does not exist or is not a directory: {workspace}",
            workspace,
            is_json,
        )
    plan_path, out_path, role, conv_id, brain_dir, trigger_tokens = _resolve_checkpoint_inputs(args)

    try:
        res = generate_compaction_checkpoint(
            workspace_dir=workspace,
            session_id=getattr(args, "session_id", None) if brain_dir is not None else conv_id,
            orchestrator_role=role,
            trigger_tokens=trigger_tokens,
            plan_path=plan_path,
            output_path=out_path,
            brain_dir=brain_dir,
        )
    except OSError as exc:
        return _emit_checkpoint_error(
            f"Failed writing checkpoint state in {workspace}: {exc}",
            workspace,
            is_json,
        )

    if is_json:
        print(
            json.dumps(
                {
                    "status": "ok",
                    "output_path": str(res.output_path),
                    "latest_path": str(res.latest_path),
                    "elapsed_ms": round(res.elapsed_ms, 2),
                    "content_bytes": len(res.content),
                }
            )
        )
    else:
        from harness.utils import theme

        print(theme.badge("PASS", "Compaction Checkpoint Generated"))
        print(f"  Artifact:   {res.output_path} ({len(res.content):,} bytes)")
        print(f"  Latest:     {res.latest_path}")
        print(f"  Latency:    {res.elapsed_ms:.2f} ms")
    return 0


def _checkpoint_prep(args: argparse.Namespace, workspace: Path, is_json: bool) -> int:
    """Handles `agyis checkpoint prep` (checkpoint artifact + atomic `.wakeup_<cid>.json`)."""
    if not workspace.is_dir():
        return _emit_checkpoint_error(
            f"Workspace path does not exist or is not a directory: {workspace}",
            workspace,
            is_json,
        )
    plan_path, out_path, role, conv_id, brain_dir, trigger_tokens = _resolve_checkpoint_inputs(args)
    raw_note = getattr(args, "note", None)
    note = raw_note.strip() if isinstance(raw_note, str) and raw_note.strip() else None

    try:
        envelope = write_wakeup_envelope(
            workspace_dir=workspace,
            conv_id=conv_id,
            note=note,
            preserve_existing_note=False,
            plan_path=plan_path,
            output_path=out_path,
            brain_dir=brain_dir,
            orchestrator_role=role,
            trigger_tokens=trigger_tokens,
        )
    except OSError as exc:
        return _emit_checkpoint_error(
            f"Failed writing wake-up envelope in {workspace}: {exc}",
            workspace,
            is_json,
        )
    eff_cid = str(envelope.get("conversation_id") or "session")
    env_path = get_wakeup_envelope_path(eff_cid)
    cp_path = envelope.get("checkpoint_path")
    live_subagents = envelope.get("live_subagents") or []
    re_ws = envelope.get("re_working_set")

    if is_json:
        payload: Dict[str, Any] = {
            "status": "ok",
            "conversation_id": eff_cid,
            "envelope_path": str(env_path),
            "checkpoint_path": cp_path,
            "output_path": cp_path,
            "note": envelope.get("note"),
            "preserve_active_subagents": bool(envelope.get("preserve_active_subagents", True)),
            "live_subagents_count": len(live_subagents),
            "live_subagents": live_subagents,
            "envelope": envelope,
        }
        if isinstance(re_ws, dict):
            payload["re_working_set"] = re_ws
        print(json.dumps(payload))
    else:
        from harness.utils import theme

        print(theme.badge("PASS", "Pre-Compaction Wake-Up Envelope Prepared"))
        print(f"  Session:    {eff_cid}")
        print(f"  Checkpoint: {cp_path}")
        print(f"  Envelope:   {env_path}")
        print(f"  Subagents:  {len(live_subagents)} live preserved (zero /pause)")
        if isinstance(re_ws, dict):
            n_vas = int(re_ws.get("analyzed_total") or 0)
            n_structs = int(re_ws.get("structs_count") or 0)
            print(f"  RE Overlay: {n_vas} analyzed VA(s), {n_structs} struct(s)")
        if envelope.get("note"):
            print(f"  Note:       {envelope['note']}")
    return 0


def _checkpoint_verify(args: argparse.Namespace, workspace: Path, is_json: bool) -> int:
    """Handles `agyis checkpoint verify`."""
    max_age_mins = getattr(args, "max_age_mins", 60)
    try:
        max_age_mins_val = float(max_age_mins)
    except (ValueError, TypeError):
        max_age_mins_val = 60.0

    max_age_seconds = max_age_mins_val * 60.0
    latest_file, expected_file = _resolve_latest_checkpoint(workspace, getattr(args, "session_id", None))

    if latest_file is None or not latest_file.is_file():
        if is_json:
            print(
                json.dumps(
                    {
                        "status": "missing",
                        "checkpoint_path": None,
                        "age_seconds": None,
                        "max_age_seconds": max_age_seconds,
                        "valid": False,
                    }
                )
            )
        else:
            from harness.utils import theme

            print(theme.badge("FAIL", f"No latest checkpoint found at: {expected_file}"))
        return 1

    try:
        mtime = latest_file.stat().st_mtime
        age_seconds = time.time() - mtime
    except OSError:
        age_seconds = 0.0

    valid = age_seconds <= max_age_seconds
    status_str = "ok" if valid else "stale"

    if is_json:
        print(
            json.dumps(
                {
                    "status": status_str,
                    "checkpoint_path": str(latest_file),
                    "age_seconds": round(age_seconds, 2),
                    "max_age_seconds": max_age_seconds,
                    "valid": valid,
                }
            )
        )
    else:
        from harness.utils import theme

        if valid:
            print(
                theme.badge(
                    "PASS",
                    f"Checkpoint verified: {latest_file} (age: {age_seconds / 60.0:.1f}m, max: {max_age_mins_val:.1f}m)",
                )
            )
        else:
            print(
                theme.badge(
                    "WARN",
                    f"Checkpoint is stale: {latest_file} (age: {age_seconds / 60.0:.1f}m > max: {max_age_mins_val:.1f}m)",
                )
            )
    return 0 if valid else 1


def _checkpoint_status(args: argparse.Namespace, workspace: Path, is_json: bool) -> int:
    """Handles `agyis checkpoint status`."""
    resolved_cp, _ = _resolve_latest_checkpoint(workspace, getattr(args, "session_id", None))
    checkpoint_present = resolved_cp is not None and resolved_cp.is_file()
    checkpoint_age_seconds: Optional[float] = None
    checkpoint_path: Optional[str] = None
    if checkpoint_present and resolved_cp is not None:
        checkpoint_path = str(resolved_cp)
        try:
            checkpoint_age_seconds = round(time.time() - resolved_cp.stat().st_mtime, 2)
        except OSError:
            checkpoint_age_seconds = 0.0

    from harness.trajectory.health import COMPACTION_THRESHOLD, DEFAULT_CONTEXT_WINDOW_TOKENS

    explicit_brain_dir = getattr(args, "brain_dir", None)
    brain_dir = Path(explicit_brain_dir) if explicit_brain_dir else None
    git_state = inspect_git_state(workspace)
    session_id = (
        getattr(args, "session_id", None)
        if brain_dir is not None
        else get_active_conversation_id(getattr(args, "session_id", None), check_presence=True)
    ) or ""
    subagents = collect_active_subagents(
        workspace,
        brain_dir=brain_dir,
        session_id=session_id or None,
    )

    ctx_win: Dict[str, Any] = {
        "tokens": 0,
        "max_context_tokens": DEFAULT_CONTEXT_WINDOW_TOKENS,
        "compaction_threshold": COMPACTION_THRESHOLD,
    }
    if session_id:
        try:
            from harness.hooks.token_proximity_guard import get_active_conversation_context_window

            ctx_win = get_active_conversation_context_window(session_id)
        except (ImportError, OSError, ValueError, KeyError, TypeError):
            pass

    tokens = 0
    if os.environ.get("AGYIS_CURRENT_TOKENS"):
        try:
            tokens = int(os.environ["AGYIS_CURRENT_TOKENS"])
        except ValueError:
            tokens = 0
    elif session_id:
        tokens = int(ctx_win.get("tokens") or 0)
        if tokens <= 0:
            try:
                from harness.hooks.token_proximity_guard import get_active_conversation_tokens

                tokens = get_active_conversation_tokens(session_id)
            except Exception:
                tokens = 0

    max_ctx = int(ctx_win.get("max_context_tokens") or DEFAULT_CONTEXT_WINDOW_TOKENS)
    raw_trigger = getattr(args, "trigger_tokens", None)
    trigger_threshold = (
        int(raw_trigger)
        if raw_trigger is not None
        else int(ctx_win.get("compaction_threshold") or COMPACTION_THRESHOLD)
    )
    proximity_pct = (
        round((tokens / trigger_threshold * 100.0), 2) if trigger_threshold > 0 else 0.0
    )

    if is_json:
        data: Dict[str, Any] = {
            "tokens": {
                "current": tokens,
                "max_context_tokens": max_ctx,
                "trigger_threshold": trigger_threshold,
                "proximity_pct": proximity_pct,
            },
            "subagents": {
                "active_count": len(subagents),
                "entries": [
                    {
                        "conversation_id": s.conversation_id,
                        "role": s.role,
                        "step_count": s.step_count,
                        "token_count": s.token_count,
                        "health_zone": s.health_zone,
                        "recommendation": s.recommendation,
                    }
                    for s in subagents
                ],
            },
            "git": {
                "branch": git_state.branch,
                "commit": git_state.commit_short,
                "is_dirty": git_state.is_dirty,
                "modified_files_count": len(git_state.modified_files),
                "untracked_files_count": len(git_state.untracked_files),
            },
            "checkpoint": {
                "present": checkpoint_present,
                "path": checkpoint_path,
                "age_seconds": checkpoint_age_seconds,
            },
        }
        print(json.dumps(data, indent=2))
    else:
        from harness.utils import theme

        print(theme.banner("Agyis Compaction & Checkpoint Status"))
        print(f" Token Level:       {tokens:,} / {trigger_threshold:,} ({proximity_pct}%)")
        git_badge = theme.badge("DIRTY", "DIRTY") if git_state.is_dirty else theme.badge("CLEAN", "CLEAN")
        print(f" Git Working Tree:  {git_state.branch} @ {git_state.commit_short} ({git_badge})")
        print(f" Active Subagents:  {len(subagents)}")
        if checkpoint_present and checkpoint_age_seconds is not None:
            age_min = checkpoint_age_seconds / 60.0
            print(f" Latest Checkpoint: {checkpoint_path} (age: {age_min:.1f}m)")
        else:
            print(
                " Latest Checkpoint: None found (.agents/artifacts/compaction_checkpoint_latest.md)"
            )
        print(theme.rule("━"))
    return 0


def _checkpoint_prune(args: argparse.Namespace, workspace: Path, is_json: bool) -> int:
    """Handles `agyis checkpoint prune`."""
    art_dir = workspace / ".agents" / "artifacts"
    raw_retention = getattr(args, "retention", None)
    resolved_retention = resolve_checkpoint_retention(raw_retention)

    dry_run = bool(getattr(args, "dry_run", False))
    pruned = prune_stale_checkpoints(
        art_dir,
        retention_limit=resolved_retention,
        dry_run=dry_run,
    )

    if is_json:
        print(
            json.dumps(
                {
                    "status": "ok",
                    "dry_run": dry_run,
                    "artifacts_dir": str(art_dir),
                    "retention_limit": resolved_retention,
                    "pruned": [str(p) for p in pruned],
                    "pruned_count": len(pruned),
                }
            )
        )
    else:
        from harness.utils import theme

        mode_prefix = "[DRY-RUN] " if dry_run else ""
        action_word = "Would prune" if dry_run else "Pruned"
        print(
            theme.badge(
                "PASS",
                f"{mode_prefix}Checkpoint Prune: {action_word} {len(pruned)} stale checkpoint(s) "
                f"(retained top {resolved_retention})",
            )
        )
        print(f"  Artifacts:  {art_dir}")
        for p in pruned:
            print(f"  - {p.name}")
    return 0


def cmd_checkpoint(args: argparse.Namespace) -> int:
    """
    Handles `agyis checkpoint` subcommands:
    - generate / create (default): Assembles and writes pre-compaction checkpoint artifact.
    - prep: Refreshes checkpoint and writes atomic `.wakeup_<cid>.json` with live subagents.
    - verify: Asserts latest checkpoint presence and freshness within --max-age-mins.
    - status: Reports token proximity, active subagents, git dirty status, and latest checkpoint.
    - prune: Prunes stale historical compaction checkpoints while preserving latest.
    """
    action = getattr(args, "checkpoint_action", None) or "generate"
    ws_val = getattr(args, "workspace", None)
    workspace = Path(ws_val).resolve() if ws_val else Path.cwd().resolve()
    is_json = bool(getattr(args, "json", False))

    if action in ("generate", "create"):
        return _checkpoint_generate(args, workspace, is_json)
    if action == "prep":
        return _checkpoint_prep(args, workspace, is_json)
    if action == "verify":
        return _checkpoint_verify(args, workspace, is_json)
    if action == "status":
        return _checkpoint_status(args, workspace, is_json)
    if action == "prune":
        return _checkpoint_prune(args, workspace, is_json)
    return 0

# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Persona Truth Validation Engine (ADR-031 / Issue #72).

Enforces the Anti-Code-Monkey Invariant: root orchestrators cannot report victory
or delegate completion without verified on-disk transition payloads and healthy
subagent liveness states.
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import List, Optional, Tuple

from harness.subagents.liveness import probe_subagent_liveness
from harness.subagents.routing import validate_stage_transition_payload
from harness.utils.context import get_active_brain_dir, is_in_live_home_gemini, is_in_temp_dir


CANONICAL_TRANSITION_PAYLOAD_FILENAME = "agyis_stage_transition_payload.json"
LEGACY_TRANSITION_PAYLOAD_FILENAME = "psl_stage_transition_payload.json"


def _emit_legacy_payload_deprecation(found_path: Path) -> None:
    sys.stderr.write(
        f"[AGYIS DEPRECATION] Read legacy stage transition payload '{found_path.name}'; "
        f"rename to '{CANONICAL_TRANSITION_PAYLOAD_FILENAME}' "
        "(legacy fallback will be removed in v2.2.0).\n"
    )


def _resolve_transition_payload_path(
    workspace: Path,
    payload_path: Optional[Path],
) -> Tuple[Optional[Path], Optional[str]]:
    if payload_path is not None:
        p = Path(payload_path)
        if not p.is_absolute():
            p = workspace / p
        if p.is_file():
            if p.name.startswith("psl_stage_transition_"):
                _emit_legacy_payload_deprecation(p)
            return p, None
        return None, f"Specified payload file does not exist: {p}"

    canonical_candidates = (
        workspace / CANONICAL_TRANSITION_PAYLOAD_FILENAME,
        workspace / ".agents" / "artifacts" / CANONICAL_TRANSITION_PAYLOAD_FILENAME,
        workspace / ".agents" / "teamwork" / CANONICAL_TRANSITION_PAYLOAD_FILENAME,
    )
    for c in canonical_candidates:
        if c.is_file():
            return c, None

    for sdir in (workspace / ".agents" / "artifacts", workspace / ".agents" / "teamwork"):
        if sdir.is_dir():
            matches = sorted(sdir.glob("agyis_stage_transition_*.json"))
            if matches:
                return matches[-1], None

    # 1-release read-only legacy fallback (removed in v2.2.0)
    legacy_candidates = (
        workspace / LEGACY_TRANSITION_PAYLOAD_FILENAME,
        workspace / ".agents" / "artifacts" / LEGACY_TRANSITION_PAYLOAD_FILENAME,
        workspace / ".agents" / "teamwork" / LEGACY_TRANSITION_PAYLOAD_FILENAME,
    )
    for c in legacy_candidates:
        if c.is_file():
            _emit_legacy_payload_deprecation(c)
            return c, None

    for sdir in (workspace / ".agents" / "artifacts", workspace / ".agents" / "teamwork"):
        if sdir.is_dir():
            matches = sorted(sdir.glob("psl_stage_transition_*.json"))
            if matches:
                _emit_legacy_payload_deprecation(matches[-1])
                return matches[-1], None

    return None, f"Missing stage transition payload file: {CANONICAL_TRANSITION_PAYLOAD_FILENAME}"


def _validate_payload_verif_and_artifacts(
    workspace: Path,
    payload: Dict[str, Any],
    errors: List[str],
) -> None:
    status = payload.get("status")
    if status != "PASS":
        errors.append(f"Stage transition status must be 'PASS', got '{status}'")

    verif = payload.get("verification")
    if isinstance(verif, dict):
        exit_code = verif.get("exit_code")
        if exit_code != 0:
            errors.append(f"Verification exit_code must be 0, got {exit_code}")
        total = verif.get("total_tests")
        passed = verif.get("passed_tests")
        failed = verif.get("failed_tests")
        if failed is not None and failed > 0:
            errors.append(f"Verification has {failed} failed tests")
        if total is not None and passed is not None and total != passed:
            errors.append(f"Total tests ({total}) does not match passed tests ({passed})")

    artifacts = payload.get("artifacts")
    if isinstance(artifacts, dict):
        for art_key, art_val in artifacts.items():
            if art_val and isinstance(art_val, str) and art_val.strip():
                art_path = Path(art_val.strip())
                if not art_path.is_absolute():
                    art_path = workspace / art_path
                if not art_path.exists():
                    errors.append(f"Referenced artifact '{art_key}' does not exist on disk: {art_path}")


def _check_delegate_liveness(
    workspace: Path,
    brain_dir: Optional[Path],
    conv_id: Optional[str],
    errors: List[str],
) -> None:
    try:
        teamwork_dir = workspace / ".agents" / "teamwork"
        eff_cid = conv_id.strip() if isinstance(conv_id, str) and conv_id.strip() not in ("", "default") else None
        eff_brain_root: Optional[Path] = None
        if brain_dir is not None and str(brain_dir).strip():
            b_p = Path(brain_dir)
            eff_brain_root = b_p.parent if (eff_cid and b_p.name == eff_cid) else b_p

        should_probe_native = (eff_brain_root is not None) or (eff_cid is not None)
        if should_probe_native and eff_brain_root is None and is_in_temp_dir(workspace):
            if is_in_live_home_gemini(get_active_brain_dir()):
                should_probe_native = False

        seen_keys: set[tuple[str, str]] = set()
        if should_probe_native:
            native_statuses = probe_subagent_liveness(
                workspace_dir=workspace,
                brain_dir=eff_brain_root,
                conv_id=eff_cid,
            )
            for st in native_statuses:
                if eff_cid and st.conversation_id == eff_cid and st.progress_file is None:
                    continue
                is_ws_teamwork = bool(st.progress_file and str(workspace) in st.progress_file)
                is_native_child = st.progress_file is None
                if is_ws_teamwork or is_native_child:
                    key = (st.conversation_id, st.role)
                    if key not in seen_keys and st.liveness_state in ("DEAD", "STALE"):
                        seen_keys.add(key)
                        errors.append(
                            f"Delegate subagent '{st.role}' ({st.conversation_id[:8]}) is in {st.liveness_state} state "
                            f"(age {int(st.heartbeat_age_seconds)}s)"
                        )

        if teamwork_dir.is_dir():
            tw_statuses = probe_subagent_liveness(
                workspace_dir=workspace,
                brain_dir=workspace / ".agents" / ".empty_brain_noop",
                conv_id=None,
            )
            for st in tw_statuses:
                if st.progress_file and str(workspace) in st.progress_file:
                    key = (st.conversation_id, st.role)
                    if key not in seen_keys and st.liveness_state in ("DEAD", "STALE"):
                        seen_keys.add(key)
                        errors.append(
                            f"Delegate subagent '{st.role}' ({st.conversation_id[:8]}) is in {st.liveness_state} state "
                            f"(age {int(st.heartbeat_age_seconds)}s)"
                        )
    except Exception as exc:
        errors.append(f"Failed to probe delegate liveness: {exc}")


def validate_transition_payload_truth(
    workspace: Path,
    payload_path: Optional[Path] = None,
    allow_synthetic: bool = False,
    *,
    brain_dir: Optional[Path] = None,
    conv_id: Optional[str] = None,
) -> Tuple[bool, List[str]]:
    """
    Validates on-disk transition payload truth and subagent liveness against schema
    and empirical truth invariants.
    """
    workspace = Path(workspace)
    target_payload, resolve_err = _resolve_transition_payload_path(workspace, payload_path)
    if target_payload is None:
        return False, [resolve_err or f"Missing stage transition payload file: {CANONICAL_TRANSITION_PAYLOAD_FILENAME}"]

    errors: List[str] = []
    try:
        content = target_payload.read_text(encoding="utf-8")
        payload = json.loads(content)
    except Exception as exc:
        return False, [f"Failed to parse payload JSON from {target_payload}: {exc}"]

    valid_schema, schema_errors = validate_stage_transition_payload(payload)
    if not valid_schema:
        errors.extend(schema_errors)

    _validate_payload_verif_and_artifacts(workspace, payload, errors)

    if not allow_synthetic:
        _check_delegate_liveness(workspace, brain_dir, conv_id, errors)

    return len(errors) == 0, errors


def is_pause_gate_active(workspace: Path) -> bool:
    """Returns True when .agents/artifacts/pause_gate.json exists with valid JSON and active pause status."""
    gate_path = Path(workspace) / ".agents" / "artifacts" / "pause_gate.json"
    if not gate_path.is_file():
        return False
    try:
        data = json.loads(gate_path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, json.JSONDecodeError, ValueError):
        return False
    if not isinstance(data, dict):
        return False
    status = str(data.get("status") or "").strip().lower()
    return status in ("pausing", "paused")


def has_active_native_subagents(
    workspace: Path,
    *,
    brain_dir: Optional[Path] = None,
    conv_id: Optional[str] = None,
) -> bool:
    """Returns True when at least one native child subagent for conv_id is currently ACTIVE."""
    workspace = Path(workspace)
    eff_cid = conv_id.strip() if isinstance(conv_id, str) and conv_id.strip() not in ("", "default") else None
    eff_brain_root: Optional[Path] = None
    if brain_dir is not None and str(brain_dir).strip():
        b_p = Path(brain_dir)
        eff_brain_root = b_p.parent if (eff_cid and b_p.name == eff_cid) else b_p

    if eff_brain_root is None and eff_cid is None:
        return False
    if eff_brain_root is None and is_in_temp_dir(workspace) and is_in_live_home_gemini(get_active_brain_dir()):
        return False

    try:
        statuses = probe_subagent_liveness(
            workspace_dir=workspace,
            brain_dir=eff_brain_root,
            conv_id=eff_cid,
        )
    except (OSError, ValueError, TypeError) as exc:
        sys.stderr.write(f"[AGYIS TRUTH] Warning: Failed probing native subagent liveness: {exc}\n")
        return False

    for st in statuses:
        if eff_cid and st.conversation_id == eff_cid and st.progress_file is None:
            continue
        if st.progress_file is None and st.liveness_state == "ACTIVE":
            return True
    return False

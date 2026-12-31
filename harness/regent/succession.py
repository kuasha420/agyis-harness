# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""70% Regent self-succession & Ring 2 target lineage follower (ADR-037)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from harness.regent.briefing import build_mission_briefing
from harness.regent.state import (
    load_regent_ledger,
    load_regent_state,
    save_regent_ledger,
    save_regent_state,
    update_ledger_metrics,
)
from harness.telemetry.redaction import anonymize_paths, strip_secrets
from harness.utils.state import sanitize_conv_id, utc_now_iso

REGENT_HANDOFF_PREFIX = "[REGENT-HANDOFF-V1]"
DEFAULT_MAX_HANDOFF_BYTES = 3072
_LEDGER_TAIL_COUNT = 5
_CROSSTALK_REL_DIR = Path(".agents") / "artifacts" / "crosstalk"
_SUCCESSOR_KEYS = ("conversation_id", "successor_cid", "target_conversation_id", "new_conversation_id")


def _scrub(text: str, workspace_root: Path) -> str:
    """Scrub secrets and anonymize paths for handoff batons."""
    return anonymize_paths(strip_secrets(text), workspace_root=workspace_root)


def _read_outbound_successor(workspace_root: Path, cid: str) -> Optional[str]:
    """Read successor CID from outbound_<cid>.json crosstalk baton if present."""
    safe = sanitize_conv_id(cid)
    baton_path = Path(workspace_root) / _CROSSTALK_REL_DIR / f"outbound_{safe}.json"
    if not baton_path.is_file():
        return None
    try:
        data = json.loads(baton_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    for key in _SUCCESSOR_KEYS:
        val = str(data.get(key) or "").strip()
        if val:
            return val
    return None


def _truncate_utf8(text: str, max_bytes: int) -> str:
    """Truncate text cleanly to fit within max_bytes UTF-8 bytes."""
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    if max_bytes <= 3:
        return encoded[:max_bytes].decode("utf-8", errors="ignore")
    return encoded[: max_bytes - 3].decode("utf-8", errors="ignore") + "..."


def follow_target_lineage(
    target_cid: str,
    *,
    workspace_root: Path,
    state_dir: Optional[Path] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """Follow Ring 2 crosstalk outbound ledgers to detect/transfer Regent watch to successor CID."""
    ws_root = Path(workspace_root).resolve()
    chain: List[str] = [target_cid]
    seen: set[str] = {target_cid}
    current = target_cid
    cycle_detected = False

    while True:
        nxt = _read_outbound_successor(ws_root, current)
        if not nxt:
            break
        if nxt in seen:
            cycle_detected = True
            break
        seen.add(nxt)
        chain.append(nxt)
        current = nxt

    followed = current != target_cid
    result: Dict[str, Any] = {
        "original_target_cid": target_cid,
        "effective_target_cid": current,
        "followed": followed,
        "cycle_detected": cycle_detected,
        "chain": chain,
        "applied": False,
    }
    if not followed or not apply:
        return result

    now_iso = utc_now_iso()
    old_state = load_regent_state(target_cid, state_dir=state_dir)
    old_ledger = load_regent_ledger(target_cid, state_dir=state_dir)

    history = list(old_state.get("lineage_history") or [])
    for hop_cid in chain[:-1]:
        if hop_cid not in history:
            history.append(hop_cid)

    new_state = {
        **old_state,
        "target_cid": current,
        "prior_target_cid": chain[-2],
        "lineage_history": history,
        "last_board_seq": 0,
        "retired": False,
    }
    new_state.pop("superseded_by", None)
    new_state.pop("retired_at", None)
    if str(new_state.get("status") or "").lower() in ("retired", "superseded"):
        new_state["status"] = "watching"
    save_regent_state(current, new_state, state_dir=state_dir)

    new_metrics = dict(old_ledger.get("metrics") or {})
    new_metrics["retired_at"] = None
    new_ledger = {
        **old_ledger,
        "target_cid": current,
        "metrics": new_metrics,
    }
    save_regent_ledger(current, new_ledger, state_dir=state_dir)

    retired_old_state = {
        **old_state,
        "target_cid": target_cid,
        "superseded_by": current,
        "retired": True,
        "retired_at": now_iso,
        "status": "superseded",
    }
    save_regent_state(target_cid, retired_old_state, state_dir=state_dir)
    update_ledger_metrics(target_cid, retired=True, state_dir=state_dir)
    result["applied"] = True
    return result


def prepare_regent_succession(
    target_cid: str,
    *,
    workspace_root: Path,
    brain_dir: Optional[Path] = None,
    state_dir: Optional[Path] = None,
    regent_cid: Optional[str] = None,
    max_bytes: int = DEFAULT_MAX_HANDOFF_BYTES,
) -> Dict[str, Any]:
    """Build a compact <3 KiB secret-scrubbed [REGENT-HANDOFF-V1] baton for self-succession."""
    ws_root = Path(workspace_root).resolve()
    state = load_regent_state(target_cid, state_dir=state_dir)
    ledger = load_regent_ledger(target_cid, state_dir=state_dir)

    current_gen = int(state.get("generation") or 1)
    next_gen = current_gen + 1
    mode = str(state.get("mode") or (ledger.get("metrics") or {}).get("mode") or "cold_sovereign")
    autonomy = str(state.get("autonomy_override") or state.get("autonomy") or "advisory")
    entries = list(ledger.get("entries") or [])
    tail = entries[-_LEDGER_TAIL_COUNT:]
    open_signals = list(state.get("last_signals") or state.get("open_signals") or [])

    briefing_text = ""
    if brain_dir is not None or ws_root.is_dir():
        try:
            raw_brief = build_mission_briefing(
                target_cid,
                workspace_root=ws_root,
                brain_dir=brain_dir,
                max_bytes=900,
            )
            briefing_text = raw_brief if isinstance(raw_brief, str) else str(raw_brief.get("text") or raw_brief.get("markdown") or "")
        except Exception:
            briefing_text = ""

    lines = [
        f"{REGENT_HANDOFF_PREFIX} target={target_cid} gen={next_gen} mode={mode} autonomy={autonomy}",
        f"prior_regent={regent_cid or 'unknown'} prior_gen={current_gen}",
        "SINGLE-FLIGHT: Retire all prior Regent timers/schedules before activating new cadence.",
    ]
    if open_signals:
        sig_codes = [
            str(s.get("code") or s.get("signal") or s) if isinstance(s, dict) else str(s)
            for s in open_signals[:6]
        ]
        lines.append("open_signals: " + ", ".join(sig_codes))
    if tail:
        lines.append("recent_ledger:")
        for entry in tail:
            kind = entry.get("kind") or "EVENT"
            status = entry.get("status") or "ok"
            summary = _scrub(str(entry.get("message_preview") or entry.get("message") or entry.get("summary") or "")[:140], ws_root)
            lines.append(f"- [{kind}/{status}] {summary}")
    if briefing_text.strip():
        lines.append("briefing:")
        lines.append(_scrub(briefing_text.strip()[:900], ws_root))

    baton = _truncate_utf8(_scrub("\n".join(lines), ws_root), max(64, int(max_bytes)))
    return {
        "prefix": REGENT_HANDOFF_PREFIX,
        "target_cid": target_cid,
        "regent_cid": regent_cid,
        "generation": current_gen,
        "next_generation": next_gen,
        "mode": mode,
        "autonomy": autonomy,
        "baton": baton,
        "byte_length": len(baton.encode("utf-8")),
        "ledger_tail_count": len(tail),
        "open_signal_count": len(open_signals),
    }


def execute_regent_succession(
    target_cid: str,
    *,
    workspace_root: Path,
    brain_dir: Optional[Path] = None,
    state_dir: Optional[Path] = None,
    regent_cid: Optional[str] = None,
    dry_run: bool = True,
    handoff_runner: Optional[Callable[..., Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Preview or execute 70% Regent self-succession with single-flight generation handoff."""
    ws_root = Path(workspace_root).resolve()
    prep = prepare_regent_succession(
        target_cid,
        workspace_root=ws_root,
        brain_dir=brain_dir,
        state_dir=state_dir,
        regent_cid=regent_cid,
    )
    if dry_run:
        return {
            "success": True,
            "dry_run": True,
            "dispatched": False,
            "successor_regent_cid": None,
            **prep,
        }

    title = f"Regent Watch {target_cid[:8]} Gen {prep['next_generation']}"
    if handoff_runner is not None:
        handoff_res = handoff_runner(
            ws_root,
            prep["baton"],
            caller_cid=regent_cid,
            title=title,
        )
    else:
        from harness.crosstalk.crosstalk import handoff_conversation

        handoff_res = handoff_conversation(
            ws_root,
            prep["baton"],
            intent="handoff",
            title=title,
            role_hint="regent",
            caller_cid=regent_cid,
            source_ws=ws_root,
            dry_run=False,
        )

    ok = bool(handoff_res.get("success") or handoff_res.get("ok"))
    if not ok:
        return {
            "success": False,
            "dry_run": False,
            "dispatched": False,
            "error": str(handoff_res.get("error") or "handoff_failed"),
            "successor_regent_cid": None,
            **prep,
        }

    successor_cid = str(handoff_res.get("conversation_id") or "").strip() or None
    state = load_regent_state(target_cid, state_dir=state_dir)
    state.update(
        {
            "target_cid": target_cid,
            "generation": prep["next_generation"],
            "successor_regent_cid": successor_cid,
            "succession_completed": True,
            "succeeded_at": utc_now_iso(),
        }
    )
    save_regent_state(target_cid, state, state_dir=state_dir)
    update_ledger_metrics(target_cid, self_succession_delta=1, state_dir=state_dir)

    return {
        "success": True,
        "dry_run": False,
        "dispatched": True,
        "successor_regent_cid": successor_cid,
        **prep,
    }


__all__ = [
    "DEFAULT_MAX_HANDOFF_BYTES",
    "REGENT_HANDOFF_PREFIX",
    "execute_regent_succession",
    "follow_target_lineage",
    "prepare_regent_succession",
]

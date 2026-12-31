# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hybrid Helium Watchman -> Neon Strategist escalation helpers for Agyis Regent (ADR-037)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping, Sequence

from harness.fleet.model_aliases import canonicalize_model_id
from harness.telemetry.redaction import anonymize_paths, strip_secrets

STRATEGIC_TRIGGER_CODES: frozenset[str] = frozenset({"FIX_LOOP_CHURN", "SCOPE_PARK_DETECTED"})
DEFAULT_STRATEGIST_MODEL = "Gemini Neon (High)"
DEFAULT_MAX_PROMPT_BYTES = 4096


def _policy_val(policy: Any, name: str, default: Any) -> Any:
    if policy is None:
        return default
    if isinstance(policy, Mapping):
        return policy.get(name, default)
    return getattr(policy, name, default)


def _has_macro_blocker(signals: Sequence[Mapping[str, Any]]) -> bool:
    for sig in signals:
        if not isinstance(sig, Mapping):
            continue
        code = str(sig.get("code") or "").upper()
        kind = str(sig.get("kind") or "").upper()
        summary = str(sig.get("summary") or "").lower()
        if kind == "MACRO" or code in STRATEGIC_TRIGGER_CODES:
            return True
        if code == "TRUE_STALL" and ("blocker" in summary or "blocked" in summary):
            return True
        ev = sig.get("evidence")
        if isinstance(ev, Mapping) and (ev.get("blocker") or "blocker" in str(ev.get("text") or "").lower()):
            return True
    return False


def should_escalate_to_strategist(
    signals: Sequence[Mapping[str, Any]],
    state: Mapping[str, Any] | None = None,
    policy: Any = None,
) -> dict[str, Any]:
    """Determine whether current HOT signals warrant a 1-shot Neon Strategist call.

    Triggers ONLY on strategic/epistemic anomalies (`FIX_LOOP_CHURN`,
    `SCOPE_PARK_DETECTED`, or `TRUE_STALL` with an unresolved macro blocker)
    while honoring at least a 1-tick cooldown between strategist invocations.
    """
    raw_model = str(_policy_val(policy, "strategist_model", DEFAULT_STRATEGIST_MODEL) or DEFAULT_STRATEGIST_MODEL)
    model_canon = canonicalize_model_id(raw_model) or canonicalize_model_id(DEFAULT_STRATEGIST_MODEL)

    st = state if isinstance(state, Mapping) else {}
    last_tick = st.get("last_strategist_tick")
    cur_tick = int(st.get("ticks_total", 0) or 0)
    if last_tick is not None:
        try:
            if (cur_tick - int(last_tick)) < 2:
                return {
                    "escalate": False,
                    "reason": "COOLDOWN_TICK_GAP",
                    "trigger_signals": [],
                    "model": model_canon,
                }
        except (TypeError, ValueError):
            pass

    triggers: list[str] = []
    macro_blocker = _has_macro_blocker(signals)
    for sig in signals:
        if not isinstance(sig, Mapping):
            continue
        code = str(sig.get("code") or "").upper()
        if code in STRATEGIC_TRIGGER_CODES and code not in triggers:
            triggers.append(code)
        elif code == "TRUE_STALL" and macro_blocker and code not in triggers:
            triggers.append(code)

    if not triggers:
        return {
            "escalate": False,
            "reason": "NO_STRATEGIC_TRIGGER",
            "trigger_signals": [],
            "model": model_canon,
        }
    return {
        "escalate": True,
        "reason": f"strategic_trigger:{','.join(triggers)}",
        "trigger_signals": triggers,
        "model": model_canon,
    }


def _truncate_utf8(text: str, max_bytes: int) -> tuple[str, bool]:
    encoded = text.encode("utf-8", errors="replace")
    if len(encoded) <= max_bytes:
        return text, False
    suffix = "\n[truncated]"
    budget = max(0, max_bytes - len(suffix.encode("utf-8")))
    clipped = encoded[:budget].decode("utf-8", errors="ignore").rstrip()
    return f"{clipped}{suffix}", True


def build_strategist_prompt(
    target_cid: str,
    snapshot: Mapping[str, Any],
    signals: Sequence[Mapping[str, Any]],
    *,
    workspace_root: Path,
    brain_dir: Path | None = None,
    policy: Any = None,
    max_bytes: int = DEFAULT_MAX_PROMPT_BYTES,
) -> dict[str, Any]:
    """Build a concise, read-only, secret-scrubbed 1-shot Neon Strategist prompt and payload."""
    _ = brain_dir
    raw_model = str(_policy_val(policy, "strategist_model", DEFAULT_STRATEGIST_MODEL) or DEFAULT_STRATEGIST_MODEL)
    coord = snapshot.get("coord") if isinstance(snapshot.get("coord"), Mapping) else {}
    cadence = str(snapshot.get("cadence_state") or "HOT")

    sig_lines = [
        f"- {s.get('code')}[{s.get('severity')}]: {s.get('summary')}"
        for s in list(signals)[:8]
        if isinstance(s, Mapping)
    ]
    board_lines = [
        f"- #{m.get('seq')} {m.get('agent')}: {str(m.get('text') or '')[:160]}"
        for m in (snapshot.get("board_delta") or [])[-6:]
        if isinstance(m, Mapping)
    ]

    raw_prompt = "\n".join([
        "[AGYIS-ROLE: research] Regent Macro Strategist (READ-ONLY — zero file mutations)",
        f"Target conversation: {target_cid}",
        f"Cadence: {cadence} | Coordinator fill: {coord.get('pct', 0.0)}% ({coord.get('zone', 'UNKNOWN')})",
        "Triggering signals:",
        *(sig_lines or ["- none"]),
        "Recent board delta:",
        *(board_lines or ["- none"]),
        "",
        "Task: Identify the root cause of the loop/park/stall and propose 1-3 concrete,",
        "paradigm-shifting unblocking steps for the coordinator. Do NOT edit files, run",
        "mutating commands, or post directly to the swarm board. Return concise markdown.",
    ])
    scrubbed = anonymize_paths(strip_secrets(raw_prompt), home_replacement="~")
    ws_str = str(workspace_root)
    if ws_str and len(ws_str) > 3:
        scrubbed = scrubbed.replace(ws_str, "<workspace>")

    prompt, truncated = _truncate_utf8(scrubbed, max(256, int(max_bytes)))
    byte_len = len(prompt.encode("utf-8"))
    return {
        "prompt": prompt,
        "bytes": byte_len,
        "truncated": truncated,
        "invoke_subagent": {
            "TypeName": "research",
            "Role": "Regent Macro Strategist",
            "Model": raw_model,
            "Prompt": prompt,
        },
    }


__all__ = [
    "DEFAULT_MAX_PROMPT_BYTES",
    "DEFAULT_STRATEGIST_MODEL",
    "STRATEGIC_TRIGGER_CODES",
    "build_strategist_prompt",
    "should_escalate_to_strategist",
]

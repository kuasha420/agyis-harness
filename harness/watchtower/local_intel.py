# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Watchtower v2.1.2 $0-Cost Local Gemma LiteRT Personalized Fleet Intelligence.

Synthesizes crisp, secret-free, home-anonymized fleet verdicts, operator
coaching, priority recommendations, and per-item triage hints via:
  1. On-device LiteRT-LM (`gemma4-26b` / `.litertlm`)
  2. Loopback OpenAI-compatible `LocalLlmClient`
  3. Always-available deterministic `$0` personalized heuristic synthesizer.
"""

from __future__ import annotations

import datetime
import json
from pathlib import Path
import time
from typing import Any, Callable

from harness.llm.litert import (
    DEFAULT_LITERT_MODEL_PATHS,
    GEMINI_API_PRIVACY_NOTICE,
    LITERT_SETUP_HINT,
    detect_local_gemma_runtime,
    run_local_gemma_json,
)
from harness.telemetry.redaction import anonymize_paths, strip_secrets
from harness.utils.state import atomic_write_json
from harness.watchtower.metrics import local_tz
from harness.watchtower.scanners import resolve_watchtower_state_dir

MAX_BRIEF_DIGEST_BYTES = 3584  # 3.5 KiB strict digest cap
_MAX_RECOMMENDATIONS = 3
_MAX_ITEM_HINTS = 12
_ALLOWED_AUTOHEAL_KINDS = frozenset({"health", "env"})

_BRIEF_SYSTEM_PROMPT = (
    "You are Watchtower v2, a concise $0-cost on-device engineering fleet advisor. "
    "P0 items are critical blockers (host/env faults, repo merge conflicts, blocked ASK/ERR/STALL threads); "
    "P1 items are active threads and repo WIP; P2 items are cooling or untracked-only hygiene. "
    "Given the anonymized JSON fleet digest, respond strictly with a JSON object: "
    '{"verdict": "<=180 chars 1-line summary referencing top P0s or clean fleet", '
    '"focus": "<=80 chars #1 priority action", '
    '"operator_coaching": "<=220 chars coaching blending vibe, sleep, psychosis, cache hit, and P0 pressure", '
    '"recommendations": [{"priority": "p0"|"p1", "item_id": str, "action": str, "auto_heal_eligible": bool}], '
    '"item_hints": {"<item_id>": "concise next-step triage hint"}}. '
    "Keep recommendations <=3 and item_hints <=12."
)


def _scrub_text(raw: Any, *, home_dir: Path | None = None, max_len: int | None = None) -> str:
    """Strip secrets and anonymize home paths to ~/ in any outbound or persisted string."""
    text = str(raw or "").strip()
    if not text:
        return ""
    cleaned = strip_secrets(text)
    cleaned = anonymize_paths(cleaned, home_dir=home_dir, home_replacement="~")
    return cleaned[:max_len].rstrip() if max_len is not None else cleaned


def _is_autoheal_eligible(item: dict[str, Any]) -> bool:
    if not isinstance(item, dict) or item.get("tier") != "p0" or item.get("kind") not in _ALLOWED_AUTOHEAL_KINDS:
        return False
    rem = item.get("remediation")
    return isinstance(rem, dict) and rem.get("eligible") is True


def _load_existing_macro(state_dir: str | Path | None) -> dict[str, Any]:
    path = resolve_watchtower_state_dir(state_dir) / "macro_verdict.json"
    if not path.is_file():
        return {}
    try:
        parsed = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        return parsed if isinstance(parsed, dict) else {}
    except (OSError, ValueError):
        return {}


def _compact_fleet_cloud_digest(state: dict[str, Any]) -> dict[str, Any] | None:
    """Extract a bounded Fleet & Cloud summary for the Watchtower brief digest."""
    raw_fc = state.get("fleet_cloud") if isinstance(state, dict) else None
    if not isinstance(raw_fc, dict) or not raw_fc:
        return None
    fc_sum = raw_fc.get("summary") if isinstance(raw_fc.get("summary"), dict) else {}
    fc_quota = raw_fc.get("quota") if isinstance(raw_fc.get("quota"), dict) else {}
    fc_ttl = raw_fc.get("cache_ttl") if isinstance(raw_fc.get("cache_ttl"), dict) else {}
    tp_ttl = fc_ttl.get("third_party_ttl") if isinstance(fc_ttl.get("third_party_ttl"), dict) else {}
    return {
        "configured": bool(raw_fc.get("configured")),
        "reachable_nodes": int(fc_sum.get("reachable_nodes") or 0),
        "total_nodes": int(fc_sum.get("total_nodes") or 0),
        "active_jobs": int(fc_sum.get("active_jobs") or 0),
        "total_jobs": int(fc_sum.get("total_jobs") or 0),
        "quota_remaining_pct": fc_quota.get("remaining_pct"),
        "quota_decision": str(fc_quota.get("decision") or "unknown"),
        "third_party_ttl": str(tp_ttl.get("label") or "")[:48] if tp_ttl else "",
    }


def build_fleet_brief_digest(
    state: dict[str, Any],
    *,
    home_dir: Path | None = None,
) -> dict[str, Any]:
    """Build a compact, secret-free, home-anonymized (<=3.5 KiB) Watchtower fleet digest."""
    raw_items = state.get("items") if isinstance(state, dict) and isinstance(state.get("items"), list) else []
    priority_items = [
        it for it in raw_items
        if isinstance(it, dict) and str(it.get("tier") or "") in ("p0", "p1")
    ][:8]

    compact_items: list[dict[str, Any]] = []
    for it in priority_items:
        dispatch = it.get("dispatch") if isinstance(it.get("dispatch"), dict) else {}
        compact_items.append({
            "id": _scrub_text(it.get("id"), home_dir=home_dir, max_len=96),
            "kind": str(it.get("kind") or ""),
            "tier": str(it.get("tier") or ""),
            "badge": _scrub_text(it.get("badge"), home_dir=home_dir, max_len=40),
            "title": _scrub_text(it.get("title"), home_dir=home_dir, max_len=80),
            "sub": _scrub_text(it.get("sub"), home_dir=home_dir, max_len=110),
            "age": str(it.get("age") or ""),
            "auto_heal_eligible": _is_autoheal_eligible(it),
            "dispatch_status": str(dispatch.get("status") or ""),
        })

    raw_metrics = state.get("metrics_24h") if isinstance(state, dict) and isinstance(state.get("metrics_24h"), dict) else {}
    metrics_24h = {k: v for k, v in raw_metrics.items() if k != "hourly_24h"}

    raw_vibe = state.get("vibe") if isinstance(state, dict) and isinstance(state.get("vibe"), dict) else {}
    raw_psy = state.get("psychosis") if isinstance(state, dict) and isinstance(state.get("psychosis"), dict) else {}
    raw_health = state.get("health") if isinstance(state, dict) and isinstance(state.get("health"), dict) else {}
    raw_disp = state.get("dispatches") if isinstance(state, dict) and isinstance(state.get("dispatches"), dict) else {}
    raw_counts = state.get("counts") if isinstance(state, dict) and isinstance(state.get("counts"), dict) else {}

    digest: dict[str, Any] = {
        "counts": {
            "p0": int(raw_counts.get("p0") or 0),
            "p1": int(raw_counts.get("p1") or 0),
            "p2": int(raw_counts.get("p2") or 0),
            "retired": int(raw_counts.get("retired") or 0),
            "priority": int(raw_counts.get("priority") or 0),
        },
        "items": compact_items,
        "metrics_24h": metrics_24h,
        "vibe": {
            "score": int(raw_vibe.get("score") or 0),
            "sleep_hours": int(raw_vibe.get("sleep_hours") or 0),
            "label": str(raw_vibe.get("label") or ""),
        },
        "psychosis": {
            "score": int(raw_psy.get("score") or 0),
            "tier": str(raw_psy.get("tier") or ""),
            "short_tier": str(raw_psy.get("short_tier") or ""),
        },
        "health": {
            "telemetry_db_ok": bool(raw_health.get("telemetry_db_ok", True)),
            "telemetry_db_lag_s": raw_health.get("telemetry_db_lag_s"),
            "failed_critical_units": [
                _scrub_text(u, home_dir=home_dir, max_len=64)
                for u in (raw_health.get("failed_critical_units") or ())[:5]
            ],
            "disk_free_gb": raw_health.get("disk_free_gb"),
            "disk_free_pct": raw_health.get("disk_free_pct"),
            "watched_repos": int(raw_health.get("watched_repos") or 0),
        },
        "dispatches": {"mode": str(raw_disp.get("mode") or "dry_run")},
    }
    fc_digest = _compact_fleet_cloud_digest(state)
    if fc_digest is not None:
        digest["fleet_cloud"] = fc_digest

    if len(json.dumps(digest, ensure_ascii=True).encode("utf-8")) > MAX_BRIEF_DIGEST_BYTES:
        for item in digest["items"]:
            item["title"] = item["title"][:48]
            item["sub"] = item["sub"][:56]
    while digest["items"] and len(json.dumps(digest, ensure_ascii=True).encode("utf-8")) > MAX_BRIEF_DIGEST_BYTES:
        digest["items"].pop()
    return digest


def _classify_item_triage(item: dict[str, Any], *, home_dir: Path | None = None) -> tuple[str, str, str, bool]:
    """Return (short_label, action, detailed_hint, auto_heal_eligible) for a Watchtower item."""
    iid = _scrub_text(item.get("id"), home_dir=home_dir)
    kind = str(item.get("kind") or "")
    tier = str(item.get("tier") or "")
    badge = str(item.get("badge") or "")
    title = _scrub_text(item.get("title") or iid, home_dir=home_dir, max_len=64)
    sub = _scrub_text(item.get("sub"), home_dir=home_dir, max_len=96)
    dispatch = item.get("dispatch") if isinstance(item.get("dispatch"), dict) else {}
    eligible = _is_autoheal_eligible(item)

    if dispatch.get("status") == "DISPATCHED":
        cid = str(dispatch.get("conversation_id") or "")[:8]
        return (
            f"healing {title[:32]}",
            f"Monitor active auto-heal for {title[:44]}",
            f"D6 auto-heal already dispatched ({cid or 'active'}); verify unit/service recovers cleanly.",
            eligible,
        )
    if iid.startswith("env:systemd_failed:"):
        unit = iid.split("env:systemd_failed:", 1)[1] or title
        return (
            f"failed unit {unit}",
            f"Run non-destructive D6 auto-heal for {unit}",
            f"Failed critical unit {unit}: trigger non-destructive D6 auto-heal or inspect journal logs.",
            eligible,
        )
    if iid == "health:telemetry_db_stall" or "telemetry_db" in iid:
        return (
            "telemetry.db stall",
            "Inspect agyis-sync.service and restore telemetry ingestion",
            "Telemetry ingestion stalled: inspect agyis-sync.service and run D6 auto-heal to restore sync.",
            eligible,
        )
    if iid == "env:disk_pressure" or "disk_pressure" in iid:
        return (
            "disk pressure",
            "Run bounded storage-ops cache triage on home filesystem",
            "Low disk space: run non-destructive storage-ops cleanup (D6 auto-heal eligible).",
            eligible,
        )
    if kind == "repo" and ("CONFLICT" in badge or "conflict" in sub.lower()):
        return (
            f"merge conflict ({title[:28]})",
            f"Resolve Git merge conflicts in {title[:40]}",
            "Unmerged Git conflict markers detected: inspect conflicted files, resolve cleanly, and verify tests.",
            False,
        )
    if kind == "repo" and ("WT" in badge or "unmerged wt" in sub.lower()):
        return (
            f"unmerged worktrees ({title[:28]})",
            f"Prune or merge unmerged worktrees in {title[:40]}",
            "Unmerged secondary worktrees detected: inspect ahead/dirty state and prune or merge via git-worktree-ops.",
            False,
        )
    if kind == "repo" and (tier == "p0" or "STALE WIP" in badge):
        return (
            f"stale WIP ({title[:28]})",
            f"Review, commit, or stash stale WIP in {title[:40]}",
            "Stale uncommitted/unpushed WIP (>45m idle): review diff, commit verified changes, or stash cleanly.",
            False,
        )
    if kind == "repo" and ("UNTRACKED" in badge):
        return (
            f"untracked files ({title[:28]})",
            f"Review or .gitignore untracked files in {title[:36]}",
            "Untracked-only workspace files: review whether to commit, archive, or add to .gitignore.",
            False,
        )
    if kind == "repo":
        return (
            f"active WIP ({title[:28]})",
            f"Checkpoint active WIP in {title[:44]}",
            "Active repository changes: keep diffs minimal and commit once verification passes.",
            False,
        )
    if kind == "thread" and tier == "p0":
        if "ASK" in badge:
            return (
                f"ASK thread ({title[:28]})",
                f"Answer pending prompt in '{title[:40]}'",
                "Thread awaiting operator input (ASK): answer the pending question to unblock execution.",
                False,
            )
        if "ERR" in badge:
            return (
                f"ERR thread ({title[:28]})",
                f"Recover errored thread '{title[:40]}'",
                "Recent thread error (ERR): inspect the failing step and recover or hand off cleanly.",
                False,
            )
        return (
            f"stalled thread ({title[:28]})",
            f"Check liveness of stalled thread '{title[:40]}'",
            "Running thread appears stalled: inspect agent liveness and resume or hand off.",
            False,
        )
    if kind == "thread":
        return (
            f"active thread ({title[:28]})",
            f"Track active thread '{title[:44]}'",
            "Thread running normally; avoid premature interruption and await completion.",
            False,
        )
    if kind == "opencode":
        return (
            f"OpenCode ({title[:28]})",
            f"Review OpenCode session '{title[:40]}'",
            "Active OpenCode session: check workspace diff before switching tasks.",
            False,
        )
    return (
        title[:32] or "fleet item",
        f"Triage {title[:52]}",
        f"Inspect {kind or 'fleet'} item status and clear next blocker.",
        eligible,
    )


def synthesize_heuristic_brief(
    state: dict[str, Any],
    runtime_status: dict[str, Any],
    *,
    home_dir: Path | None = None,
) -> dict[str, Any]:
    """Always-available $0 deterministic personalized fleet brief tailored to live Watchtower state."""
    items = [it for it in (state.get("items") or ()) if isinstance(it, dict)] if isinstance(state, dict) else []
    counts = state.get("counts") if isinstance(state, dict) and isinstance(state.get("counts"), dict) else {}
    metrics = state.get("metrics_24h") if isinstance(state, dict) and isinstance(state.get("metrics_24h"), dict) else {}
    vibe = state.get("vibe") if isinstance(state, dict) and isinstance(state.get("vibe"), dict) else {}
    psychosis = state.get("psychosis") if isinstance(state, dict) and isinstance(state.get("psychosis"), dict) else {}
    health = state.get("health") if isinstance(state, dict) and isinstance(state.get("health"), dict) else {}

    p0_items = [it for it in items if it.get("tier") == "p0"]
    p1_items = [it for it in items if it.get("tier") == "p1"]
    p0_count = int(counts.get("p0") if counts.get("p0") is not None else len(p0_items))
    p1_count = int(counts.get("p1") if counts.get("p1") is not None else len(p1_items))

    cache_hit = float(metrics.get("cache_hit_pct") or 0.0)
    steps_24h = int(metrics.get("steps_24h") or 0)
    commits_24h = int(metrics.get("commits_24h") or 0)
    vibe_score = int(vibe.get("score") or 0)
    vibe_label = str(vibe.get("label") or "Steady")
    sleep_h = int(vibe.get("sleep_hours") if vibe.get("sleep_hours") is not None else metrics.get("sleep_hours") or 0)
    psy_score = int(psychosis.get("score") or 0)
    psy_tier = str(psychosis.get("short_tier") or psychosis.get("tier") or "Grounded")
    watched_repos = int(health.get("watched_repos") or 0)

    p0_labels: list[str] = []
    recommendations: list[dict[str, Any]] = []
    item_hints: dict[str, str] = {}

    for idx, it in enumerate(items[:_MAX_ITEM_HINTS]):
        iid = _scrub_text(it.get("id"), home_dir=home_dir)
        if not iid:
            continue
        short_lbl, action, hint, eligible = _classify_item_triage(it, home_dir=home_dir)
        item_hints[iid] = hint[:160]
        tier = str(it.get("tier") or "")
        if tier == "p0" and len(p0_labels) < 3:
            p0_labels.append(short_lbl)
        if tier in ("p0", "p1") and len(recommendations) < _MAX_RECOMMENDATIONS:
            recommendations.append({
                "priority": tier,
                "item_id": iid,
                "action": action[:120],
                "auto_heal_eligible": eligible,
            })
        del idx

    if p0_count > 0:
        detail = ", ".join(p0_labels) if p0_labels else "active P0 alerts"
        verdict = f"{p0_count} P0 blocker(s): {detail} ({p1_count} P1 active, {cache_hit:.0f}% cache hit)."
        focus = recommendations[0]["action"] if recommendations else f"Resolve top P0 blocker ({detail})"
    elif p1_count > 0:
        verdict = (
            f"Fleet clear of P0s with {p1_count} active P1 stream(s) "
            f"({cache_hit:.0f}% cache hit, {commits_24h} commits/24h)."
        )
        focus = recommendations[0]["action"] if recommendations else "Converge active P1 workstreams"
    else:
        verdict = (
            f"Clean fleet: 0 P0 / 0 P1 across {watched_repos} repo(s) "
            f"(Vibe {vibe_score}/100, {cache_hit:.0f}% cache hit)."
        )
        focus = "Fleet clean — protect deep work block"

    prefix = f"Vibe {vibe_score} ({vibe_label}, {sleep_h}h rest) · {psy_tier} ({psy_score}) · Cache {cache_hit:.0f}%."
    if sleep_h < 4 or psy_score >= 75:
        advice = " High load on low rest — clear P0s first, avoid spawning new threads, and protect sleep."
    elif p0_count >= 2:
        advice = f" {p0_count} P0s active — triage blockers before opening parallel work."
    elif p0_count == 1:
        advice = " Clear the lone P0 first, then stay focused on current P1 delivery."
    elif cache_hit < 70.0 and steps_24h >= 50:
        advice = " Cache hit is soft — compact active threads instead of churning fresh sessions."
    else:
        advice = " Balanced cadence — keep batches tight and commit verified milestones."
    coaching = (prefix + advice)[:220].rstrip()

    return {
        "verdict": verdict[:180].rstrip(),
        "focus": focus[:80].rstrip(),
        "operator_coaching": coaching,
        "recommendations": recommendations[:_MAX_RECOMMENDATIONS],
        "item_hints": item_hints,
        "backend": "heuristic",
        "model": "heuristic-v2",
        "cost_usd": 0.0,
        "runtime_status": dict(runtime_status),
    }


def _is_valid_brief_payload(parsed: dict[str, Any]) -> bool:
    """Confirm model JSON contains at least one valid non-empty brief headline field."""
    if not isinstance(parsed, dict):
        return False
    return any(isinstance(parsed.get(k), str) and parsed[k].strip() for k in ("verdict", "focus", "operator_coaching"))


def _merge_brief_payload(
    parsed: dict[str, Any],
    fallback: dict[str, Any],
    *,
    eligible_ids: set[str],
    home_dir: Path | None = None,
) -> dict[str, Any]:
    """Validate and merge model JSON with heuristic defaults so no field is empty or malformed."""
    verdict = _scrub_text(parsed.get("verdict"), home_dir=home_dir, max_len=180) or fallback["verdict"]
    focus = _scrub_text(parsed.get("focus"), home_dir=home_dir, max_len=80) or fallback["focus"]
    coaching = _scrub_text(parsed.get("operator_coaching"), home_dir=home_dir, max_len=220) or fallback["operator_coaching"]

    recs: list[dict[str, Any]] = []
    raw_recs = parsed.get("recommendations")
    if isinstance(raw_recs, list):
        for entry in raw_recs:
            if not isinstance(entry, dict):
                continue
            action = _scrub_text(entry.get("action"), home_dir=home_dir, max_len=120)
            if not action:
                continue
            prio = str(entry.get("priority") or "p1").strip().lower()
            if prio not in ("p0", "p1"):
                prio = "p1"
            iid = _scrub_text(entry.get("item_id"), home_dir=home_dir, max_len=96)
            eligible = iid in eligible_ids
            recs.append({"priority": prio, "item_id": iid, "action": action, "auto_heal_eligible": eligible})
            if len(recs) >= _MAX_RECOMMENDATIONS:
                break
    if not recs:
        recs = list(fallback["recommendations"])

    hints: dict[str, str] = {}
    raw_hints = parsed.get("item_hints")
    if isinstance(raw_hints, dict):
        for raw_k, raw_v in raw_hints.items():
            k = _scrub_text(raw_k, home_dir=home_dir, max_len=96)
            v = _scrub_text(raw_v, home_dir=home_dir, max_len=160)
            if k and v:
                hints[k] = v
                if len(hints) >= _MAX_ITEM_HINTS:
                    break
    if not hints:
        hints = dict(fallback["item_hints"])

    return {
        "verdict": verdict,
        "focus": focus,
        "operator_coaching": coaching,
        "recommendations": recs,
        "item_hints": hints,
    }


def generate_personalized_fleet_brief(
    state: dict[str, Any],
    *,
    state_dir: str | Path | None = None,
    workspace_root: str | Path | None = None,
    prefer_backend: str = "auto",
    model: str | None = None,
    llm_client: Any = None,
    litert_runner: Callable[[dict[str, Any], str], dict[str, Any] | None] | None = None,
    persist: bool = True,
    now_ts: float | None = None,
    home_dir: Path | None = None,
) -> dict[str, Any]:
    """Generate and optionally persist a $0-cost personalized Watchtower fleet brief."""
    t0 = time.monotonic()
    eff_now = float(now_ts) if now_ts is not None else time.time()
    eff_home = Path(home_dir).expanduser() if home_dir is not None else None
    ws_path = Path(workspace_root).expanduser() if workspace_root is not None else None

    digest = build_fleet_brief_digest(state, home_dir=eff_home)
    messages = [
        {"role": "system", "content": _BRIEF_SYSTEM_PROMPT},
        {"role": "user", "content": json.dumps(digest, ensure_ascii=True)},
    ]

    llm_res = run_local_gemma_json(
        messages,
        digest=digest,
        workspace_root=ws_path,
        prefer_backend=prefer_backend,
        model=model,
        llm_client=llm_client,
        litert_runner=litert_runner,
        validator=_is_valid_brief_payload,
        max_tokens=512,
        temperature=0.1,
        home_dir=eff_home,
        probe_http=(prefer_backend in ("auto", "local_openai") and llm_client is None),
    )

    heuristic = synthesize_heuristic_brief(state, llm_res.runtime_status, home_dir=eff_home)
    eligible_ids = {
        _scrub_text(it.get("id"), home_dir=eff_home, max_len=96)
        for it in (state.get("items") or ())
        if isinstance(it, dict) and _is_autoheal_eligible(it)
    }

    if llm_res.ok and isinstance(llm_res.parsed, dict):
        merged = _merge_brief_payload(llm_res.parsed, heuristic, eligible_ids=eligible_ids, home_dir=eff_home)
        used_backend = llm_res.backend
        used_model = llm_res.model or ("gemma4-26b" if used_backend == "litert" else used_backend)
    else:
        merged = heuristic
        used_backend = "heuristic"
        used_model = "heuristic-v2"

    existing = _load_existing_macro(state_dir)
    prev_tick = int(existing.get("tick") or 0) if isinstance(existing.get("tick"), (int, float)) else 0
    raw_muted = existing.get("muted_ids")
    muted_ids = [str(m) for m in raw_muted if isinstance(m, str) and m.strip()] if isinstance(raw_muted, list) else []

    updated_local = datetime.datetime.fromtimestamp(eff_now, tz=local_tz()).strftime("%Y-%m-%d %H:%M:%S %z")
    latency_ms = round((time.monotonic() - t0) * 1000.0, 1)

    brief: dict[str, Any] = {
        "tick": prev_tick + 1,
        "verdict": merged["verdict"],
        "focus": merged["focus"],
        "operator_coaching": merged["operator_coaching"],
        "recommendations": merged["recommendations"],
        "item_hints": merged["item_hints"],
        "updated_local": updated_local,
        "updated_ts": int(eff_now),
        "backend": used_backend,
        "model": used_model,
        "cost_usd": 0.0,
        "latency_ms": latency_ms,
        "runtime_status": dict(llm_res.runtime_status),
        "muted_ids": muted_ids,
    }
    if used_backend == "gemini_api":
        brief["privacy_notice"] = GEMINI_API_PRIVACY_NOTICE
    elif prefer_backend == "gemini_api" and llm_res.error:
        brief["llm_error"] = llm_res.error

    if persist:
        macro_path = resolve_watchtower_state_dir(state_dir) / "macro_verdict.json"
        atomic_write_json(macro_path, brief, indent=2, ensure_ascii=False, trailing_newline=True)
    return brief


__all__ = [
    "DEFAULT_LITERT_MODEL_PATHS",
    "LITERT_SETUP_HINT",
    "MAX_BRIEF_DIGEST_BYTES",
    "build_fleet_brief_digest",
    "detect_local_gemma_runtime",
    "generate_personalized_fleet_brief",
    "synthesize_heuristic_brief",
]

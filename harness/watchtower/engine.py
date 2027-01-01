# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Watchtower v2 thread-safe incremental state engine and bounded MCP serializer."""

from __future__ import annotations

from collections import OrderedDict
import copy
import datetime
import json
import os
from pathlib import Path
import threading
import time
from typing import Any, Iterable

from harness.utils.context import get_active_brain_dir
from harness.runtime.feature_flags import is_feature_enabled
from harness.telemetry.redaction import anonymize_paths, strip_secrets
from harness.watchtower.fleet_cloud import (
    Ring4ARunner,
    collect_watchtower_fleet_cloud,
    probe_ring4a_sessions,
)
from harness.watchtower.local_intel import detect_local_gemma_runtime
from harness.watchtower.metrics import (
    TranscriptMetricsCache,
    compute_ai_psychosis,
    compute_vibe_score,
    local_tz,
    safe_mtime,
)
from harness.watchtower.scanners import (
    discover_repo_roots,
    resolve_watchtower_state_dir,
    scan_health,
    scan_opencode,
    scan_repos,
    scan_transcripts_and_lineage,
)

SCHEMA_VERSION = "watchtower.v2"
SLOW_SCAN_INTERVAL_S = 60.0
MAX_MCP_STATE_BYTES = 920 * 1024
MAX_ENGINE_CACHE = 8
MAX_RETAINED_ITEMS = 200
MAX_VISIBLE_ITEMS = 40

_TIER_RANK = {"p0": 0, "p1": 1, "p2": 2, "retired": 3}
_ENGINE_CACHE: OrderedDict[tuple[Any, ...], WatchtowerEngine] = OrderedDict()
_ENGINE_CACHE_LOCK = threading.Lock()


def _item_sort_key(item: dict[str, Any]) -> tuple[int, int, int]:
    """Canonical triage sort key: tier -> intra-tier severity -> recency (age_s)."""
    tier = str(item.get("tier") or "")
    kind = str(item.get("kind") or "")
    badge = str(item.get("badge") or "")
    if kind in ("health", "env"):
        kind_rank = 0
    elif kind == "repo" and "CONFLICT" in badge:
        kind_rank = 1
    elif kind == "thread":
        kind_rank = 2
    elif kind == "repo":
        kind_rank = 3
    else:
        kind_rank = 4
    return (_TIER_RANK.get(tier, 9), kind_rank, int(item.get("age_s") or 0))


def _select_visible_items(items: list[dict[str, Any]], limit: int = MAX_VISIBLE_ITEMS) -> list[dict[str, Any]]:
    """Select up to `limit` items while guaranteeing non-empty P0/P2/Retired tiers are never starved."""
    if len(items) <= limit:
        return list(items)
    by_tier: dict[str, list[dict[str, Any]]] = {"p0": [], "p1": [], "p2": [], "retired": []}
    for it in items:
        t = str(it.get("tier") or "retired")
        by_tier.setdefault(t, []).append(it)
    p0_take = by_tier["p0"][: min(len(by_tier["p0"]), 16)]
    p2_take = by_tier["p2"][: min(len(by_tier["p2"]), 6)]
    ret_take = by_tier["retired"][: min(len(by_tier["retired"]), 6)]
    rem = max(0, limit - len(p0_take) - len(p2_take) - len(ret_take))
    p1_take = by_tier["p1"][:rem]
    selected = p0_take + p1_take + p2_take + ret_take
    if len(selected) < limit:
        seen_ids = {id(it) for it in selected}
        for it in items:
            if id(it) not in seen_ids:
                selected.append(it)
                seen_ids.add(id(it))
                if len(selected) >= limit:
                    break
    selected.sort(key=_item_sort_key)
    return selected[:limit]


def _load_json_dict(path: Path) -> dict[str, Any]:
    """Read a JSON object from disk, returning {} if missing or invalid."""
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _count_tiers(items: list[dict[str, Any]]) -> dict[str, int]:
    """Count p0/p1/p2/retired/priority items in a triage feed."""
    counts = {tier: sum(1 for i in items if i.get("tier") == tier) for tier in ("p0", "p1", "p2", "retired")}
    counts["priority"] = counts["p0"] + counts["p1"]
    return counts


def _encoded_size(payload: dict[str, Any]) -> int:
    """Measure UTF-8 JSON byte length using default serialization."""
    return len(json.dumps(payload).encode("utf-8"))


def _resolve_opt_path(explicit: str | Path | None, env_var: str, fallback: Path) -> Path:
    if explicit is not None and str(explicit).strip():
        return Path(str(explicit).strip()).expanduser()
    env_val = os.environ.get(env_var, "").strip()
    return Path(env_val).expanduser() if env_val else fallback


def _collect_regent_watches(state_dir: Path) -> list[dict[str, Any]]:
    """Read-only, fail-open ingestion of active & recent Regent watches with path/secret scrubbing."""
    if not is_feature_enabled("regent_governor") and not (state_dir / "regent").is_dir():
        return []
    try:
        from harness.regent.state import list_regent_watches

        raw_watches = list_regent_watches(state_dir=state_dir, include_retired=True, limit=16)
    except Exception:
        return []
    if not raw_watches:
        return []

    items: list[dict[str, Any]] = []
    for entry in raw_watches[:16]:
        if not isinstance(entry, dict):
            continue
        st = entry.get("state") if isinstance(entry.get("state"), dict) else entry
        mt = entry.get("metrics") if isinstance(entry.get("metrics"), dict) else {}
        raw_cid = str(entry.get("target_cid") or st.get("target_cid") or "").strip()
        raw_summary = str(st.get("last_steer_summary") or mt.get("last_steer_summary") or "").strip()
        scrubbed_summary = strip_secrets(anonymize_paths(raw_summary))[:240] if raw_summary else ""
        items.append({
            "target_cid": strip_secrets(anonymize_paths(raw_cid))[:128],
            "mode": str(st.get("mode") or mt.get("mode") or "cold_sovereign"),
            "cadence_state": str(st.get("cadence_state") or "CRUISE"),
            "autonomy": str(st.get("autonomy_override") or st.get("autonomy") or st.get("effective_autonomy") or "advisory"),
            "paused": bool(st.get("paused", False)),
            "retired": bool(entry.get("retired", st.get("retired", False))),
            "ticks_total": int(st.get("ticks_total", mt.get("ticks_total", 0)) or 0),
            "ticks_silent": int(st.get("ticks_silent", mt.get("ticks_silent", 0)) or 0),
            "steers_sent": int(st.get("steers_sent", mt.get("steers_sent", 0)) or 0),
            "steers_resolved": int(st.get("steers_resolved", mt.get("steers_resolved", 0)) or 0),
            "false_stalls_disproved": int(st.get("false_stalls_disproved", mt.get("false_stalls_disproved", 0)) or 0),
            "last_probe_ts": float(st.get("last_probe_ts", 0.0) or 0.0),
            "last_steer_summary": scrubbed_summary,
        })
    return items


def _trim_state_for_cap(state: dict[str, Any], max_bytes: int) -> dict[str, Any]:
    """Progressively trim non-critical fields of a state copy until <= max_bytes."""
    trimmed = copy.deepcopy(state)
    if _encoded_size(trimmed) <= max_bytes:
        return trimmed

    for item in trimmed.get("items") or ():
        rem = item.get("remediation")
        if isinstance(rem, dict):
            rem.pop("task", None)
            rem.pop("summary", None)
    if _encoded_size(trimmed) <= max_bytes:
        return trimmed

    if isinstance(trimmed.get("macro"), dict):
        trimmed["macro"]["item_hints"] = {}
        trimmed["macro"]["recommendations"] = []
    if _encoded_size(trimmed) <= max_bytes:
        return trimmed

    fc = trimmed.get("fleet_cloud")
    if isinstance(fc, dict):
        if isinstance(fc.get("jobs"), list):
            while fc["jobs"] and _encoded_size(trimmed) > max_bytes:
                fc["jobs"].pop()
        if isinstance(fc.get("nodes"), list) and _encoded_size(trimmed) > max_bytes:
            for node in fc["nodes"]:
                if isinstance(node, dict):
                    node["git_repos"] = []
        if isinstance(fc.get("ring4a"), dict) and isinstance(fc["ring4a"].get("sessions"), list):
            while fc["ring4a"]["sessions"] and _encoded_size(trimmed) > max_bytes:
                fc["ring4a"]["sessions"].pop()
        if isinstance(fc.get("anchor_ledger"), dict) and isinstance(fc["anchor_ledger"].get("ledgers"), list):
            fc["anchor_ledger"]["ledgers"] = fc["anchor_ledger"]["ledgers"][:2]
    if _encoded_size(trimmed) <= max_bytes:
        return trimmed

    dispatches = trimmed.get("dispatches")
    if isinstance(dispatches, dict) and isinstance(dispatches.get("records"), list):
        while dispatches["records"] and _encoded_size(trimmed) > max_bytes:
            dispatches["records"].pop()
    if _encoded_size(trimmed) <= max_bytes:
        return trimmed

    regent_watches = trimmed.get("regent_watches")
    if isinstance(regent_watches, list):
        while regent_watches and _encoded_size(trimmed) > max_bytes:
            regent_watches.pop()
    if _encoded_size(trimmed) <= max_bytes:
        return trimmed

    items = trimmed.get("items")
    if isinstance(items, list):
        while items and _encoded_size(trimmed) > max_bytes:
            items.pop()
    if _encoded_size(trimmed) <= max_bytes:
        return trimmed

    if isinstance(trimmed.get("metrics_24h"), dict):
        trimmed["metrics_24h"]["hourly_24h"] = []
    if isinstance(trimmed.get("psychosis"), dict):
        trimmed["psychosis"]["tooltip"] = ""
    if isinstance(trimmed.get("macro"), dict):
        trimmed["macro"]["verdict"] = str(trimmed["macro"].get("verdict") or "")[:64]
        trimmed["macro"]["focus"] = ""
        trimmed["macro"]["operator_coaching"] = ""
        trimmed["macro"]["recommendations"] = []
        trimmed["macro"]["item_hints"] = {}
        trimmed["macro"].pop("runtime_status", None)
    if isinstance(trimmed.get("health"), dict):
        trimmed["health"]["errors"] = []
    if _encoded_size(trimmed) <= max_bytes:
        return trimmed

    minimal = {
        "schema_version": trimmed.get("schema_version", SCHEMA_VERSION),
        "generated_ts": trimmed.get("generated_ts", 0),
        "counts": trimmed.get("counts", {}),
        "items": [],
        "truncated": True,
    }
    return minimal if _encoded_size(minimal) <= max_bytes else {"schema_version": SCHEMA_VERSION, "truncated": True}


class WatchtowerEngine:
    """Thread-safe Watchtower v2 state engine with bounded caches and atomic sidecar hot-reload."""

    def __init__(
        self,
        *,
        brain_dir: str | Path | None = None,
        state_dir: str | Path | None = None,
        telemetry_db: str | Path | None = None,
        opencode_db: str | Path | None = None,
        repo_roots: Iterable[str | Path] | None = None,
        config_dir: str | Path | None = None,
        slow_scan_interval_s: float = SLOW_SCAN_INTERVAL_S,
        enable_systemd_probe: bool = True,
        enable_disk_probe: bool = True,
        exclude_cids: Iterable[str] | None = None,
        home_dir: str | Path | None = None,
        jobs_db: str | Path | None = None,
        fleet_nodes_path: str | Path | None = None,
        workspace_root: str | Path | None = None,
        enable_ring4a_probe: bool = False,
        ring4a_runner: Ring4ARunner | None = None,
    ) -> None:
        self._home_dir_explicit = home_dir is not None
        self._state_dir_explicit = state_dir is not None
        self._home_dir = Path(home_dir).expanduser() if home_dir is not None else Path.home()
        self._brain_dir = _resolve_opt_path(brain_dir, "WATCHTOWER_BRAIN_DIR", get_active_brain_dir())
        self._state_dir = resolve_watchtower_state_dir(state_dir)
        self._telemetry_db = _resolve_opt_path(telemetry_db, "WATCHTOWER_TELEMETRY_DB", self._home_dir / ".local/share/agyis/telemetry.db")
        self._opencode_db = _resolve_opt_path(opencode_db, "WATCHTOWER_OPENCODE_DB", self._home_dir / ".local/share/opencode/opencode.db")
        self._opencode_wal = Path(f"{self._opencode_db}-wal")
        self._jobs_db = Path(str(jobs_db)).expanduser() if jobs_db is not None and str(jobs_db).strip() else None
        self._fleet_nodes_path = Path(str(fleet_nodes_path)).expanduser() if fleet_nodes_path is not None and str(fleet_nodes_path).strip() else None
        self._workspace_root = Path(str(workspace_root)).expanduser() if workspace_root is not None and str(workspace_root).strip() else None
        self._enable_ring4a_probe = bool(enable_ring4a_probe) or (ring4a_runner is not None)
        self._ring4a_runner = ring4a_runner
        self._ring4a_cache: dict[str, Any] | None = None
        self._ring4a_cache_ts: float = 0.0
        self._explicit_repo_roots = [Path(str(r)).expanduser() for r in repo_roots if r is not None and str(r).strip()] if repo_roots is not None else None
        self._config_dir = Path(config_dir).expanduser() if config_dir is not None else None
        self._slow_scan_interval_s = max(0.0, float(slow_scan_interval_s))
        self._enable_systemd_probe, self._enable_disk_probe = bool(enable_systemd_probe), bool(enable_disk_probe)
        self._exclude_cids = frozenset(str(c).strip() for c in (exclude_cids or ()) if str(c).strip())
        self._lock = threading.Lock()
        self._tx_cache = TranscriptMetricsCache()
        self._repo_heads: list[tuple[str, Path]] = []
        self._boot_ts, self._last_slow_ts, self._last_scan_ms = time.time(), 0.0, 0.0
        self._scan_errors: list[str] = []
        self._cached_state: dict[str, Any] = {}
        self._all_items: list[dict[str, Any]] = []
        self._runtime_status_cache: dict[str, Any] = {}
        self._runtime_status_ts: float = 0.0

    def _get_cached_runtime_status(self, now_ts: float) -> dict[str, Any]:
        """Return 60s-TTL cached offline local Gemma LiteRT detection status."""
        if not self._runtime_status_cache or (now_ts - self._runtime_status_ts) >= SLOW_SCAN_INTERVAL_S:
            self._runtime_status_cache = detect_local_gemma_runtime(home_dir=self._home_dir, probe_http=False)
            self._runtime_status_ts = now_ts
        return dict(self._runtime_status_cache)

    def _get_cached_ring4a(self, now_ts: float, *, force: bool = False) -> dict[str, Any] | None:
        """Return 60s-TTL cached Ring 4A probe result when live Ring 4A probing is enabled."""
        if not self._enable_ring4a_probe:
            return None
        if force or self._ring4a_cache is None or (now_ts - self._ring4a_cache_ts) >= SLOW_SCAN_INTERVAL_S:
            self._ring4a_cache = probe_ring4a_sessions(runner=self._ring4a_runner, timeout=2.0)
            self._ring4a_cache_ts = now_ts
        return dict(self._ring4a_cache)

    def _build_live_strip(self, now_ts: float) -> dict[str, Any]:
        latest_git_ts, latest_git_name = 0.0, ""
        for name, hpath in self._repo_heads:
            mt = safe_mtime(hpath)
            if mt > latest_git_ts:
                latest_git_ts, latest_git_name = mt, name
        oc_mt = max(safe_mtime(self._opencode_wal), safe_mtime(self._opencode_db))
        try:
            load1 = round(os.getloadavg()[0], 2)
        except (OSError, AttributeError):
            load1 = 0.0
        return {
            "ts": datetime.datetime.fromtimestamp(now_ts, tz=local_tz()).strftime("%H:%M:%S"),
            "latest_git_repo": latest_git_name,
            "git_age_s": int(max(0.0, now_ts - latest_git_ts)) if latest_git_ts else -1,
            "oc_age_s": int(max(0.0, now_ts - oc_mt)) if oc_mt else -1,
            "load1": load1,
        }

    def _run_slow_scan(self, now_ts: float) -> dict[str, Any]:
        t0 = time.monotonic()
        self._scan_errors = []
        ls_catalog = _load_json_dict(self._state_dir / "ls_catalog.json")

        thread_items, metrics_24h, newest_tx_ts = scan_transcripts_and_lineage(
            self._brain_dir, self._tx_cache, now_ts, ls_catalog,
            exclude_cids=self._exclude_cids, errors=self._scan_errors,
        )
        roots = discover_repo_roots(self._explicit_repo_roots, config_dir=self._config_dir)
        repo_items, repo_heads, commits_24h = scan_repos(roots, now_ts, home_dir=self._home_dir)
        self._repo_heads = repo_heads
        oc_items = scan_opencode(self._opencode_db, now_ts, self._scan_errors, home_dir=self._home_dir)
        active_project = roots[0].name if roots else (Path.cwd().name or "workspace")
        health_items, health_info = scan_health(
            now_ts, newest_tx_ts, self._telemetry_db, self._scan_errors,
            enable_systemd_probe=self._enable_systemd_probe,
            enable_disk_probe=self._enable_disk_probe,
            home_dir=self._home_dir,
            default_target_project=active_project,
        )

        all_items = health_items + thread_items + repo_items + oc_items
        all_items.sort(key=_item_sort_key)
        self._all_items = all_items[:MAX_RETAINED_ITEMS]
        counts = _count_tiers(all_items)
        metrics_24h["commits_24h"] = commits_24h

        vibe = compute_vibe_score(metrics_24h["cache_hit_pct"], metrics_24h["sleep_hours"], counts["p0"], metrics_24h["steps_24h"])
        psychosis = compute_ai_psychosis(
            metrics_24h["steps_24h"], metrics_24h["total_tokens_m"], metrics_24h["active_transcripts_24h"],
            metrics_24h["sleep_hours"], metrics_24h["max_gen"], commits_24h,
        )

        self._last_scan_ms = round((time.monotonic() - t0) * 1000.0, 1)
        self._last_slow_ts = now_ts
        return {
            "schema_version": SCHEMA_VERSION,
            "generated_local": datetime.datetime.fromtimestamp(now_ts, tz=local_tz()).strftime("%Y-%m-%d %H:%M:%S %z"),
            "generated_ts": int(now_ts), "counts": counts, "items": _select_visible_items(all_items),
            "metrics_24h": metrics_24h, "vibe": vibe, "psychosis": psychosis,
            "health": {
                **health_info, "daemon_uptime_s": int(max(0.0, now_ts - self._boot_ts)),
                "last_scan_ms": self._last_scan_ms, "tx_cache_size": len(self._tx_cache),
                "watched_repos": len(self._repo_heads), "errors": self._scan_errors[:5],
            },
        }

    def _attach_sidecars(self, base_state: dict[str, Any], now_ts: float) -> dict[str, Any]:
        macro = _load_json_dict(self._state_dir / "macro_verdict.json")
        ledger = _load_json_dict(self._state_dir / "dispatch_ledger.json")
        policy = _load_json_dict(self._state_dir / "dispatch_policy.json")

        state = dict(base_state)
        state["live"] = self._build_live_strip(now_ts)

        records = ledger.get("records", {}) if isinstance(ledger.get("records"), dict) else {}
        source_items = self._all_items if self._all_items else list(base_state["items"])
        muted = set(macro.get("muted_ids") or ())
        if muted:
            unmuted_items = [it for it in source_items if it["id"] not in muted]
            state["counts"] = _count_tiers(unmuted_items)
            visible_items = _select_visible_items(unmuted_items)
        else:
            visible_items = _select_visible_items(source_items)

        decorated_items: list[dict[str, Any]] = []
        for item in visible_items:
            it = dict(item)
            rec = records.get(it["id"])
            if isinstance(rec, dict) and rec.get("status") in ("DISPATCHED", "DRY_RUN"):
                cid = str(rec.get("conversation_id") or "")
                it["dispatch"] = {
                    "status": rec.get("status"), "conversation_id": cid,
                    "dispatched_local": rec.get("dispatched_local", ""), "href": f"conversation://{cid}" if cid else "",
                }
                if rec.get("status") == "DISPATCHED":
                    it["badge"] = "P0 · HEALING"
            decorated_items.append(it)

        live_eligible_ids = {
            str(it.get("id") or "")
            for it in decorated_items
            if it.get("tier") == "p0"
            and it.get("kind") in ("health", "env")
            and isinstance(it.get("remediation"), dict)
            and it["remediation"].get("eligible") is True
        }

        live_rt = self._get_cached_runtime_status(now_ts)
        saved_rt = macro.get("runtime_status") if isinstance(macro.get("runtime_status"), dict) else {}
        merged_rt = {**live_rt, **saved_rt}
        for key in (
            "litert_ready",
            "litert_model_path",
            "litert_cli",
            "litert_sdk",
            "gemini_api_cli",
            "gemini_api_model",
            "gemini_api_privacy_notice",
            "setup_hint",
            "cost_usd",
        ):
            if key in live_rt:
                merged_rt[key] = live_rt[key]
        if merged_rt.get("local_openai_ready"):
            merged_rt["active_backend"] = "local_openai"
            merged_rt["model"] = str(merged_rt.get("local_openai_model") or live_rt["model"])
        elif live_rt.get("litert_ready"):
            merged_rt["active_backend"] = "litert"
            merged_rt["model"] = live_rt["model"]
        else:
            merged_rt["active_backend"] = live_rt["active_backend"]
            merged_rt["model"] = live_rt["model"]

        raw_recs = macro.get("recommendations")
        recs: list[dict[str, Any]] = []
        if isinstance(raw_recs, list):
            for entry in raw_recs:
                if not isinstance(entry, dict):
                    continue
                rec_copy = dict(entry)
                rec_copy["auto_heal_eligible"] = str(rec_copy.get("item_id") or "") in live_eligible_ids
                recs.append(rec_copy)
                if len(recs) >= 5:
                    break
        raw_hints = macro.get("item_hints")
        hints = (
            {str(k): str(v) for k, v in list(raw_hints.items())[:16]}
            if isinstance(raw_hints, dict)
            else {}
        )
        macro_updated_ts = int(macro.get("updated_ts", 0) or 0)
        macro_age_s = int(max(0.0, now_ts - macro_updated_ts)) if macro_updated_ts > 0 else 0
        state["macro"] = {
            "tick": macro.get("tick", 0),
            "verdict": macro.get("verdict", "Awaiting first 10m macro verdict…"),
            "focus": macro.get("focus", ""),
            "updated_local": macro.get("updated_local", ""),
            "updated_ts": macro_updated_ts,
            "stale": bool(macro_updated_ts > 0 and macro_age_s >= 900),
            "backend": str(macro.get("backend") or ""),
            "model": str(macro.get("model") or ""),
            "cost_usd": float(macro.get("cost_usd") or 0.0),
            "latency_ms": float(macro.get("latency_ms") or 0.0),
            "operator_coaching": str(macro.get("operator_coaching") or ""),
            "recommendations": recs,
            "item_hints": hints,
            "runtime_status": merged_rt,
        }
        if macro.get("privacy_notice"):
            state["macro"]["privacy_notice"] = str(macro["privacy_notice"])

        state["items"] = decorated_items
        state["dispatches"] = {
            "mode": "paused" if policy.get("paused") else ("armed" if policy.get("armed") else "dry_run"),
            "cooldown_s": int(policy.get("cooldown_s", 7200)),
            "max_daily_per_id": int(policy.get("max_daily_per_id", 3)),
            "updated_ts": int(ledger.get("updated_ts", 0)),
            "records": list(records.values())[:10],
        }
        state["regent_watches"] = _collect_regent_watches(self._state_dir)
        state["fleet_cloud"] = collect_watchtower_fleet_cloud(
            watchtower_state_dir=self._state_dir,
            now_ts=now_ts,
            parsed_by_cid=self._tx_cache.snapshot_entries(),
            explicit_fleet_nodes_path=self._fleet_nodes_path,
            explicit_jobs_db_path=self._jobs_db,
            workspace_root=self._workspace_root,
            home_dir=self._home_dir,
            state_dir_is_explicit=self._state_dir_explicit,
            home_dir_is_explicit=self._home_dir_explicit,
            ring4a_probe_result=self._get_cached_ring4a(now_ts),
        )
        return state

    def get_state(self, force_slow: bool = False) -> dict[str, Any]:
        """Return full watchtower.v2 state snapshot, refreshing slow scans on cadence."""
        with self._lock:
            now_ts = time.time()
            need_slow = force_slow or not self._cached_state or (now_ts - self._last_slow_ts) >= self._slow_scan_interval_s
            if need_slow:
                self._cached_state = self._run_slow_scan(now_ts)
                if force_slow and self._enable_ring4a_probe:
                    self._get_cached_ring4a(now_ts, force=True)
            return self._attach_sidecars(self._cached_state, now_ts)

    def get_pulse(self) -> dict[str, Any]:
        """Return compact zero-token live pulse summary."""
        st = self.get_state(force_slow=False)
        live, counts = st["live"], st["counts"]
        return {
            "schema_version": SCHEMA_VERSION, "ts": live["ts"], "tick": st["macro"]["tick"],
            "p0": counts["p0"], "p1": counts["p1"], "p2": counts["p2"], "retired": counts["retired"],
            "git_hot": live["latest_git_repo"], "git_age_s": live["git_age_s"],
            "oc_age_s": live["oc_age_s"], "load1": live["load1"],
        }

    def get_bounded_mcp_state(self, force_slow: bool = False, max_bytes: int = MAX_MCP_STATE_BYTES) -> dict[str, Any]:
        """Return watchtower.v2 state guaranteed to serialize within max_bytes UTF-8."""
        return _trim_state_for_cap(self.get_state(force_slow=force_slow), max(128, int(max_bytes)))


def get_default_engine(
    *,
    brain_dir: str | Path | None = None,
    state_dir: str | Path | None = None,
    telemetry_db: str | Path | None = None,
    opencode_db: str | Path | None = None,
    repo_roots: Iterable[str | Path] | None = None,
    config_dir: str | Path | None = None,
    slow_scan_interval_s: float = SLOW_SCAN_INTERVAL_S,
    enable_systemd_probe: bool = True,
    enable_disk_probe: bool = True,
    exclude_cids: Iterable[str] | None = None,
    home_dir: str | Path | None = None,
    jobs_db: str | Path | None = None,
    fleet_nodes_path: str | Path | None = None,
    workspace_root: str | Path | None = None,
    enable_ring4a_probe: bool = False,
) -> WatchtowerEngine:
    """Return a cached WatchtowerEngine keyed by configuration with bounded LRU eviction."""
    cache_key = (
        str(brain_dir) if brain_dir is not None else None,
        str(state_dir) if state_dir is not None else None,
        str(telemetry_db) if telemetry_db is not None else None,
        str(opencode_db) if opencode_db is not None else None,
        tuple(str(r) for r in repo_roots) if repo_roots is not None else None,
        str(config_dir) if config_dir is not None else None,
        float(slow_scan_interval_s), bool(enable_systemd_probe), bool(enable_disk_probe),
        tuple(sorted(str(c) for c in exclude_cids)) if exclude_cids is not None else None,
        str(home_dir) if home_dir is not None else None,
        str(jobs_db) if jobs_db is not None else None,
        str(fleet_nodes_path) if fleet_nodes_path is not None else None,
        str(workspace_root) if workspace_root is not None else None,
        bool(enable_ring4a_probe),
    )
    with _ENGINE_CACHE_LOCK:
        cached = _ENGINE_CACHE.get(cache_key)
        if cached is not None:
            _ENGINE_CACHE.move_to_end(cache_key)
            return cached
        engine = WatchtowerEngine(
            brain_dir=brain_dir, state_dir=state_dir, telemetry_db=telemetry_db, opencode_db=opencode_db,
            repo_roots=repo_roots, config_dir=config_dir, slow_scan_interval_s=slow_scan_interval_s,
            enable_systemd_probe=enable_systemd_probe, enable_disk_probe=enable_disk_probe,
            exclude_cids=exclude_cids, home_dir=home_dir, jobs_db=jobs_db,
            fleet_nodes_path=fleet_nodes_path, workspace_root=workspace_root,
            enable_ring4a_probe=enable_ring4a_probe,
        )
        _ENGINE_CACHE[cache_key] = engine
        _ENGINE_CACHE.move_to_end(cache_key)
        while len(_ENGINE_CACHE) > MAX_ENGINE_CACHE:
            _ENGINE_CACHE.popitem(last=False)
        return engine

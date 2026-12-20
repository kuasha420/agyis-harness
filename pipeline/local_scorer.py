# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Project-Layer Batch Telemetry Scorer with LiteRT & Local-LLM Adapters (ADR-014).

Strictly lives in `pipeline/` and imports downward into `harness.llm.*`.
`harness/` MUST NEVER import this module.
"""

from __future__ import annotations

import importlib
import importlib.util
import json
from pathlib import Path
import sqlite3
from typing import Any, Callable, Dict, List, Optional, Tuple

from harness.llm.client import LocalLlmClient, resolve_llm_config
from harness.llm.scorer import RUBRIC_DIMENSIONS, compute_heuristic_rubric, score_to_grade

_LITERT_SYSTEM_PROMPT = (
    "Score this session digest on verification_rigor, context_hygiene, "
    "scope_discipline, epistemic_honesty, failure_recovery (each 0..20). "
    'Return JSON: {"dimensions": {...}, "rationale": str}.'
)


class LiteRTScorerAdapter:
    """Lazy adapter around optional `google.antigravity.LiteRTAgentConfig` runtime."""

    def __init__(
        self,
        model_path: str = "",
        config_factory: Optional[Callable[..., Any]] = None,
    ) -> None:
        self.model_path = str(model_path or "")
        self._config_factory = config_factory

    def is_available(self) -> Tuple[bool, str]:
        """Probe LiteRT availability without failing when optional SDK is absent."""
        if self._config_factory is not None:
            return True, "injected config_factory"
        try:
            spec = importlib.util.find_spec("google.antigravity")
        except (ModuleNotFoundError, ValueError):
            spec = None
        if spec is None:
            return False, "google-antigravity LiteRT runtime not installed"
        return True, "google.antigravity detected"

    def build_config(self) -> Dict[str, Any]:
        """Build LiteRTAgentConfig when available, else return unavailable descriptor."""
        available, reason = self.is_available()
        if not available:
            return {"available": False, "reason": reason}
        if self._config_factory is not None:
            cfg = self._config_factory(model_path=self.model_path)
            return {"available": True, "config": cfg, "model_path": self.model_path}
        mod = importlib.import_module("google.antigravity")
        cfg_cls = getattr(mod, "LiteRTAgentConfig", None)
        if cfg_cls is None:
            return {"available": False, "reason": "LiteRTAgentConfig not exposed by google.antigravity"}
        cfg = cfg_cls(model_path=self.model_path) if self.model_path else cfg_cls()
        return {"available": True, "config": cfg, "model_path": self.model_path}

    def score_digest(self, digest: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Score a digest using the built LiteRT config if it exposes a `score` callable."""
        built = self.build_config()
        if not built.get("available"):
            return None
        cfg = built.get("config")
        scorer_fn = getattr(cfg, "score", None)
        if not callable(scorer_fn):
            return None
        raw = scorer_fn(digest)
        if isinstance(raw, dict):
            return _normalize_rubric(raw, source="litert")
        return None


def _normalize_rubric(parsed: Dict[str, Any], *, source: str) -> Optional[Dict[str, Any]]:
    container = parsed.get("dimensions") if isinstance(parsed.get("dimensions"), dict) else parsed
    if not all(k in container for k in RUBRIC_DIMENSIONS):
        return None
    dims: Dict[str, int] = {}
    for key in RUBRIC_DIMENSIONS:
        try:
            dims[key] = max(0, min(20, int(round(float(container[key])))))
        except (TypeError, ValueError):
            dims[key] = 10
    total = sum(dims.values())
    return {
        "dimensions": dims,
        "total_score": total,
        "grade": score_to_grade(total),
        "rationale": str(parsed.get("rationale") or "").strip()[:240],
        "source": source,
        "offline_fallback": False,
    }


def _load_session_digests(db_path: Path, limit: int) -> List[Dict[str, Any]]:
    resolved = Path(db_path).resolve()
    conn = sqlite3.connect(f"{resolved.as_uri()}?mode=ro", uri=True, timeout=5.0)
    try:
        sess_cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(sessions)").fetchall()}
        tc_cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(tool_calls)").fetchall()}
        if not sess_cols:
            return []
        steps_expr = "COALESCE(total_steps, 0)" if "total_steps" in sess_cols else "0"
        model_expr = "COALESCE(model, '')" if "model" in sess_cols else "''"
        int_expr = "COALESCE(intervention_count, 0)" if "intervention_count" in sess_cols else "0"
        rows = conn.execute(
            f"SELECT session_id, {steps_expr}, {model_expr}, {int_expr} FROM sessions LIMIT ?",
            (max(1, int(limit)),),
        ).fetchall()

        digests: List[Dict[str, Any]] = []
        for sid, total_steps, model_name, interventions in rows:
            tc_total = 0
            tc_errors = 0
            test_cmds = 0
            if tc_cols:
                err_expr = (
                    "SUM(CASE WHEN status != 'SUCCESS' OR (exit_code IS NOT NULL AND exit_code != 0) THEN 1 ELSE 0 END)"
                    if "exit_code" in tc_cols
                    else "SUM(CASE WHEN status != 'SUCCESS' THEN 1 ELSE 0 END)"
                )
                cmd_expr = (
                    "SUM(CASE WHEN LOWER(COALESCE(command_line, '')) LIKE '%test%' "
                    "OR LOWER(COALESCE(command_line, '')) LIKE '%pytest%' THEN 1 ELSE 0 END)"
                    if "command_line" in tc_cols
                    else "0"
                )
                agg = conn.execute(
                    f"SELECT COUNT(*), COALESCE({err_expr}, 0), COALESCE({cmd_expr}, 0) "
                    "FROM tool_calls WHERE session_id = ?",
                    (sid,),
                ).fetchone()
                if agg:
                    tc_total, tc_errors, test_cmds = int(agg[0] or 0), int(agg[1] or 0), int(agg[2] or 0)
            digests.append(
                {
                    "session_id": str(sid),
                    "model": str(model_name or ""),
                    "total_steps": int(total_steps or 0),
                    "tool_calls": tc_total,
                    "tool_errors": tc_errors,
                    "test_commands": test_cmds,
                    "edited_files_count": 0,
                    "compaction_events": 0,
                    "user_interventions": int(interventions or 0),
                    "error_classification": {},
                }
            )
        return digests
    finally:
        conn.close()


def _score_via_openai(client: LocalLlmClient, digest: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    resp = client.chat_completion(
        [
            {"role": "system", "content": _LITERT_SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps(digest, ensure_ascii=True)},
        ],
        json_mode=True,
    )
    if not resp.ok:
        return None
    parsed = resp.parse_json()
    return _normalize_rubric(parsed, source="local_llm") if parsed else None


def score_telemetry_batch(
    db_path: Path,
    *,
    limit: int = 20,
    backend: str = "openai",
    base_url: Optional[str] = None,
    model: Optional[str] = None,
    litert_adapter: Optional[LiteRTScorerAdapter] = None,
) -> Dict[str, Any]:
    """Score a batch of telemetry.db sessions via OpenAI-compatible LLM, LiteRT, or heuristic fallback."""
    p = Path(db_path)
    if not p.is_file():
        return {"ok": False, "error": f"telemetry.db not found: {p}", "count": 0, "results": []}

    digests = _load_session_digests(p, limit=limit)
    eff_backend = str(backend or "openai").strip().lower()
    llm_client: Optional[LocalLlmClient] = None
    if eff_backend == "openai":
        llm_client = LocalLlmClient(resolve_llm_config(base_url=base_url, model=model))
    adapter = litert_adapter if litert_adapter is not None else LiteRTScorerAdapter()

    results: List[Dict[str, Any]] = []
    llm_scored = 0
    fallback_count = 0

    for digest in digests:
        scored: Optional[Dict[str, Any]] = None
        if eff_backend == "openai" and llm_client is not None:
            scored = _score_via_openai(llm_client, digest)
        elif eff_backend == "litert":
            scored = adapter.score_digest(digest)
        if scored is None:
            scored = compute_heuristic_rubric(digest)
            fallback_count += 1
        else:
            llm_scored += 1
        results.append({"session_id": digest["session_id"], **scored})

    avg_score = round(sum(r["total_score"] for r in results) / len(results), 2) if results else 0.0
    out: Dict[str, Any] = {
        "ok": True,
        "backend": eff_backend,
        "db_path": str(p),
        "count": len(results),
        "llm_scored": llm_scored,
        "heuristic_fallback": fallback_count,
        "avg_score": avg_score,
        "results": results,
    }
    if eff_backend == "litert":
        avail, reason = adapter.is_available()
        out["litert_available"] = avail
        out["litert_reason"] = reason
    return out


__all__ = [
    "LiteRTScorerAdapter",
    "score_telemetry_batch",
]

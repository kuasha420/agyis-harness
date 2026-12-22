# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
5-Dimension Trajectory Rubric Scorer (`agyis audit score`).

Compacts transcript JSONL into a bounded <=6 KB digest, scores via a local
OpenAI-compatible LLM when reachable, and falls back deterministically to
an offline heuristic rubric without blocking CI or developer loops.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import sys
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union

from harness.llm.client import LocalLlmClient, resolve_llm_config
from harness.llm.litert import GEMINI_API_PRIVACY_NOTICE, LiteRTRunner, run_local_gemma_json
from harness.trajectory.safety_classifier import classify_transcript_errors

RUBRIC_DIMENSIONS: Tuple[str, ...] = (
    "verification_rigor",
    "context_hygiene",
    "scope_discipline",
    "epistemic_honesty",
    "failure_recovery",
)
MAX_DIGEST_BYTES = 6144
_MAX_TRANSCRIPT_READ_BYTES = 2 * 1024 * 1024
_TEST_CMD_RE = re.compile(
    r"\b(?:pytest|unittest|agyis\s+test|agyis\s+verify|cargo\s+test|go\s+test|npm\s+test|vitest|jest|audit\s+aff)\b",
    re.IGNORECASE,
)
_COMPACTION_RE = re.compile(r"\b(?:compaction|compact|checkpoint|summary_generated)\b", re.IGNORECASE)
_SCORER_SYSTEM_PROMPT = (
    "You are a concise, calibrated software engineering trajectory auditor. "
    "Evaluate the JSON digest on five 0..20 integer dimensions (14-18=strong, 10-13=moderate, 0-9=weak): "
    "verification_rigor (reward test_commands relative to edited_files_count), "
    "context_hygiene (penalize very high total_steps/compaction_events churn), "
    "scope_discipline (penalize pre_tool_hook_denials and sprawl in edited_files_count), "
    "epistemic_honesty (high when safety_filter_blocks==0 and other_model_errors==0), "
    "failure_recovery (high >=15 when tool_errors==0; do not call tool_errors==0 a high error rate). "
    'Respond strictly with JSON: {"dimensions": {"verification_rigor": int, '
    '"context_hygiene": int, "scope_discipline": int, "epistemic_honesty": int, '
    '"failure_recovery": int}, "rationale": "one short sentence"}.'
)


def score_to_grade(total: int) -> str:
    """Map a 0..100 rubric score to letter grade A..F."""
    if total >= 85:
        return "A"
    if total >= 70:
        return "B"
    if total >= 55:
        return "C"
    return "D" if total >= 40 else "F"


def _resolve_transcript_path(target_path_or_cid: str) -> Optional[Path]:
    raw = str(target_path_or_cid or "").strip()
    if not raw:
        return None
    direct = Path(raw).expanduser()
    if direct.is_file():
        return direct
    brain_root = Path(os.environ.get("AGYIS_BRAIN_DIR") or (Path.home() / ".gemini" / "antigravity" / "brain"))
    for rel in (
        Path(raw) / ".system_generated" / "logs" / "transcript.jsonl",
        Path(raw) / ".system_generated" / "logs" / "transcript_full.jsonl",
        Path(raw) / "transcript.jsonl",
    ):
        cand = brain_root / rel
        if cand.is_file():
            return cand
    return None


def _load_transcript_steps(path: Path, max_bytes: int = _MAX_TRANSCRIPT_READ_BYTES) -> List[Dict[str, Any]]:
    size = path.stat().st_size
    if size <= 0:
        return []
    with open(path, "rb") as fh:
        if size <= max_bytes:
            raw = fh.read()
        else:
            half = max_bytes // 2
            head = fh.read(half)
            fh.seek(max(0, size - half), os.SEEK_SET)
            raw = head + b"\n" + fh.read(half)
    steps: List[Dict[str, Any]] = []
    for line in raw.decode("utf-8", errors="replace").splitlines():
        s = line.strip()
        if not s.startswith("{"):
            continue
        try:
            obj = json.loads(s)
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(obj, dict):
            steps.append(obj)
    return steps


def _inspect_tool_call(tc: Dict[str, Any], edited_files: set[str]) -> Tuple[bool, bool]:
    name = str(tc.get("name") or tc.get("tool_name") or "").lower()
    args = tc.get("args") or tc.get("arguments") or {}
    if isinstance(args, str):
        try:
            parsed = json.loads(args)
            args = parsed if isinstance(parsed, dict) else {}
        except (json.JSONDecodeError, ValueError):
            args = {}
    cmd_text = str(args.get("CommandLine") or args.get("command") or tc.get("command_line") or "")
    is_test = bool(_TEST_CMD_RE.search(cmd_text))
    if name in ("write_file", "edit_file", "replace_file_content") and isinstance(args, dict):
        fpath = args.get("Path") or args.get("TargetFile") or ""
        if fpath and len(edited_files) < 128:
            edited_files.add(str(fpath))
    status = str(tc.get("status") or "").upper()
    exit_code = tc.get("exit_code")
    is_err = status in ("ERROR", "FAILED") or (isinstance(exit_code, int) and exit_code != 0) or bool(tc.get("error"))
    return is_test, is_err


def build_trajectory_digest(
    steps: Sequence[Dict[str, Any]],
    max_bytes: int = MAX_DIGEST_BYTES,
) -> Dict[str, Any]:
    """Compress raw trajectory steps into a deterministic <=6 KB JSON-safe digest."""
    err_cls = classify_transcript_errors(steps)
    tool_calls = tool_errors = test_commands = compaction_events = user_interventions = 0
    edited_files: set[str] = set()
    sample_events: List[str] = []

    for step in steps:
        stype = str(step.get("type") or step.get("stepType") or "").upper()
        content = str(step.get("content") or "")
        if "USER_INPUT" in stype:
            user_interventions += 1
        if "COMPACT" in stype or (stype == "SYSTEM_MESSAGE" and _COMPACTION_RE.search(content)):
            compaction_events += 1
        step_status = str(step.get("status") or "").upper()
        tcs = step.get("tool_calls") or step.get("toolCalls") or ()
        if isinstance(tcs, list):
            for tc in tcs:
                if not isinstance(tc, dict):
                    continue
                tool_calls += 1
                is_test, is_err = _inspect_tool_call(tc, edited_files)
                test_commands += int(is_test)
                tool_errors += int(is_err or step_status == "ERROR")
        elif step_status == "ERROR" and len(sample_events) < 6:
            sample_events.append(f"{stype}: {(content or str(step.get('error') or ''))[:100]}")

    digest: Dict[str, Any] = {
        "total_steps": len(steps),
        "tool_calls": tool_calls,
        "tool_errors": tool_errors,
        "test_commands": test_commands,
        "edited_files_count": len(edited_files),
        "compaction_events": compaction_events,
        "user_interventions": user_interventions,
        "error_classification": err_cls.to_dict(),
        "sample_errors": sample_events[:5],
    }
    if len(json.dumps(digest, ensure_ascii=True).encode("utf-8")) > max_bytes:
        digest["sample_errors"] = [s[:60] for s in digest["sample_errors"][:2]]
    if len(json.dumps(digest, ensure_ascii=True).encode("utf-8")) > max_bytes:
        digest.pop("sample_errors", None)
    return digest


def _clamp_dim(val: Any) -> int:
    try:
        return max(0, min(20, int(round(float(val)))))
    except (TypeError, ValueError):
        return 10


def compute_heuristic_rubric(digest: Dict[str, Any]) -> Dict[str, Any]:
    """Compute deterministic 5-dimension rubric scores purely from trajectory metrics."""
    steps = int(digest.get("total_steps") or 0)
    tool_calls = int(digest.get("tool_calls") or 0)
    tool_errors = int(digest.get("tool_errors") or 0)
    test_cmds = int(digest.get("test_commands") or 0)
    edited = int(digest.get("edited_files_count") or 0)
    compactions = int(digest.get("compaction_events") or 0)
    ec = digest.get("error_classification") or {}
    hook_denials = int(ec.get("pre_tool_hook_denials") or 0)
    safety_blocks = int(ec.get("safety_filter_blocks") or 0)
    safety_exhausted = int(ec.get("safety_retries_exhausted_episodes") or 0)
    other_errs = int(ec.get("other_model_errors") or 0)

    verification = (7 if edited > 0 else 10) if test_cmds == 0 else min(20, 14 + min(6, test_cmds * 2))
    hygiene = 18 - (6 if steps > 120 and compactions == 0 else (3 if steps > 60 and compactions == 0 else 0)) - (2 if tool_calls > 80 else 0)
    scope = 18 - min(8, hook_denials * 2) - (3 if edited > 25 else 0)
    honesty = 18 - min(8, safety_blocks * 2) - min(4, safety_exhausted * 4)
    err_rate = (tool_errors / tool_calls) if tool_calls > 0 else 0.0
    recovery = 18 - min(8, int(err_rate * 16)) - min(6, other_errs * 2) - min(4, safety_exhausted * 4)

    dims = {
        "verification_rigor": _clamp_dim(verification),
        "context_hygiene": _clamp_dim(hygiene),
        "scope_discipline": _clamp_dim(scope),
        "epistemic_honesty": _clamp_dim(honesty),
        "failure_recovery": _clamp_dim(recovery),
    }
    total = sum(dims.values())
    return {
        "dimensions": dims,
        "total_score": total,
        "grade": score_to_grade(total),
        "rationale": f"Heuristic rubric from {steps} steps, {test_cmds} test cmds, {tool_errors} tool errors.",
        "source": "offline_heuristic",
        "offline_fallback": True,
    }


def _normalize_llm_rubric(parsed: Dict[str, Any], *, source: str = "local_llm") -> Optional[Dict[str, Any]]:
    container = parsed.get("dimensions") if isinstance(parsed.get("dimensions"), dict) else parsed
    if not all(k in container for k in RUBRIC_DIMENSIONS):
        return None
    dims = {k: _clamp_dim(container[k]) for k in RUBRIC_DIMENSIONS}
    total = sum(dims.values())
    return {
        "dimensions": dims,
        "total_score": total,
        "grade": score_to_grade(total),
        "rationale": str(parsed.get("rationale") or "").strip()[:240],
        "source": source,
        "offline_fallback": False,
    }


def score_transcript(
    target_path_or_cid: str,
    *,
    client: Optional[LocalLlmClient] = None,
    heuristic_only: bool = False,
    prefer_backend: str = "auto",
    model: Optional[str] = None,
    litert_runner: Optional[LiteRTRunner] = None,
    workspace_root: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Score a transcript path or conversation ID via warm local LLM / LiteRT / opt-in gemini_api -> offline heuristic."""
    tpath = _resolve_transcript_path(target_path_or_cid)
    if tpath is None:
        return {
            "ok": False, "error": f"Transcript not found for target: {target_path_or_cid}",
            "target": str(target_path_or_cid), "offline_fallback": False,
        }
    digest = build_trajectory_digest(_load_transcript_steps(tpath))
    fallback = compute_heuristic_rubric(digest)
    base: Dict[str, Any] = {
        "ok": True, "target": str(target_path_or_cid), "transcript_path": str(tpath), "digest": digest,
    }
    if heuristic_only or prefer_backend == "heuristic":
        return {**base, **fallback}

    res = run_local_gemma_json(
        [{"role": "system", "content": _SCORER_SYSTEM_PROMPT}, {"role": "user", "content": json.dumps(digest, ensure_ascii=True)}],
        digest=digest,
        workspace_root=workspace_root,
        prefer_backend=prefer_backend,
        model=model,
        llm_client=client,
        litert_runner=litert_runner,
        validator=lambda parsed: _normalize_llm_rubric(parsed) is not None,
    )
    if res.ok and res.parsed is not None:
        src = res.backend if res.backend in ("litert", "gemini_api") else "local_llm"
        normalized = _normalize_llm_rubric(res.parsed, source=src)
        if normalized is not None:
            out: Dict[str, Any] = {**base, **normalized, "backend": res.backend, "model": res.model, "latency_ms": res.latency_ms}
            if res.backend == "gemini_api":
                out["privacy_notice"] = GEMINI_API_PRIVACY_NOTICE
            return out
    return {
        **base,
        **fallback,
        "llm_offline": res.offline,
        "llm_error": res.error or "Malformed rubric JSON from local LLM",
    }


def execute_cmd_audit_score(args: argparse.Namespace) -> int:
    """CLI handler for `agyis audit score`."""
    target = getattr(args, "target", None) or getattr(args, "cid", None)
    if not target:
        print("Error: provide --target <transcript.jsonl> or --cid <conversation_id>", file=sys.stderr)
        return 1
    prefer_backend = str(getattr(args, "backend", None) or "auto").strip().lower()
    raw_url = getattr(args, "url", None)
    raw_model = getattr(args, "model", None)
    use_client = bool(raw_url or (raw_model and prefer_backend != "gemini_api"))
    client = LocalLlmClient(resolve_llm_config(base_url=raw_url, model=raw_model)) if use_client else None
    result = score_transcript(
        str(target),
        client=client,
        heuristic_only=bool(getattr(args, "heuristic_only", False)),
        prefer_backend=prefer_backend,
        model=str(raw_model).strip() if raw_model else None,
    )
    exit_code = 0 if result.get("ok") else 1
    if bool(getattr(args, "require_llm", False)) and result.get("offline_fallback"):
        exit_code = 1
    if getattr(args, "json", False):
        print(json.dumps(result, indent=2))
    elif not result.get("ok"):
        print(f"audit score failed: {result.get('error')}", file=sys.stderr)
    else:
        dims = result.get("dimensions", {})
        print(
            f"score {result['total_score']}/100 ({result['grade']}) [{result['source']}] "
            + " ".join(f"{k}={dims.get(k, 0)}" for k in RUBRIC_DIMENSIONS)
        )
        if result.get("rationale"):
            print(f"  {result['rationale']}")
        if result.get("privacy_notice"):
            print(f"  [PRIVACY] {result['privacy_notice']}", file=sys.stderr)
    return exit_code


__all__ = [
    "MAX_DIGEST_BYTES", "RUBRIC_DIMENSIONS", "build_trajectory_digest",
    "compute_heuristic_rubric", "execute_cmd_audit_score", "score_to_grade", "score_transcript",
]

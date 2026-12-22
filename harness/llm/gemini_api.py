# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Opt-In Gemini Developer API (`gemini-api` CLI) Backend for Larger Gemma 4 Models.

Supports hosted `gemma-4-26b-a4b-it` (26B MoE) and `gemma-4-31b-it` (31B dense)
via the installed `gemini-api` CLI with `--stream=false --store=false -o json`.

PRIVACY NOTICE:
  Hosted Gemma 4 on the Gemini Developer API runs on the Free Tier ($0; Paid
  Tier unavailable), where Google may use prompts and outputs to improve
  products. This backend is STRICTLY OPT-IN (never chosen automatically by
  `auto`) and enforces `store=false` on every call.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

DEFAULT_GEMINI_API_MODEL = "gemma-4-26b-a4b-it"
SUPPORTED_GEMINI_API_GEMMA_MODELS: Tuple[str, ...] = (
    "gemma-4-26b-a4b-it",
    "gemma-4-31b-it",
)
DEFAULT_GEMINI_API_TIMEOUT_S = 90.0
MIN_GEMINI_API_THINKING_HEADROOM_TOKENS = 4096
DEFAULT_GEMINI_API_MAX_RETRIES = 2
DEFAULT_GEMINI_API_RETRY_BACKOFF_S = 1.5
_TRANSIENT_HTTP_CODES = frozenset({429, 503})
MAX_GEMINI_API_OUTPUT_BYTES = 512 * 1024
GEMINI_API_PRIVACY_NOTICE = (
    "Hosted Gemma 4 on the Gemini Developer API runs on the Free Tier ($0; Paid Tier "
    "unavailable), where Google may use prompts/outputs to improve products (store=false "
    "enforced). Opt-in only; review sensitivity before sending private repo or .dirtyroom data."
)


def _load_policy_gemini_api_model(workspace_root: Optional[Path]) -> str:
    """Safely read local_llm.gemini_api_model from policy.toml without import cycles."""
    try:
        from harness.policy.loader import load_policy_safe  # type: ignore[import-not-found]

        pol = load_policy_safe(workspace_root=workspace_root)
        local_llm = getattr(pol, "local_llm", None)
        return str(getattr(local_llm, "gemini_api_model", "") or "").strip()
    except (ImportError, OSError, ValueError, TypeError, AttributeError, RuntimeError):
        return ""


def resolve_gemini_api_model(
    *,
    model: Optional[str] = None,
    workspace_root: Optional[Path] = None,
) -> str:
    """Resolve hosted Gemma 4 model ID: explicit > AGYIS_GEMINI_API_MODEL > policy.toml > default."""
    for candidate in (
        model,
        os.environ.get("AGYIS_GEMINI_API_MODEL", ""),
        _load_policy_gemini_api_model(workspace_root),
    ):
        cleaned = str(candidate or "").strip()
        if cleaned:
            return cleaned
    return DEFAULT_GEMINI_API_MODEL


def detect_gemini_api_cli(*, workspace_root: Optional[Path] = None) -> Dict[str, Any]:
    """Offline probe for installed `gemini-api` CLI and resolved hosted Gemma 4 model."""
    return {
        "gemini_api_cli": bool(shutil.which("gemini-api")),
        "gemini_api_model": resolve_gemini_api_model(workspace_root=workspace_root),
        "gemini_api_privacy_notice": GEMINI_API_PRIVACY_NOTICE,
    }


def _parse_json_obj(raw_text: str) -> Optional[Dict[str, Any]]:
    text = str(raw_text or "").strip()
    if not text:
        return None
    if text.startswith("```"):
        lines = text.splitlines()
        if len(lines) >= 2 and lines[-1].strip() == "```":
            text = "\n".join(lines[1:-1]).strip()
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else None
    except (json.JSONDecodeError, ValueError):
        start, end = text.find("{"), text.rfind("}")
        if start >= 0 and end > start:
            try:
                parsed = json.loads(text[start : end + 1])
                return parsed if isinstance(parsed, dict) else None
            except (json.JSONDecodeError, ValueError):
                return None
        return None


def _extract_interaction_text(envelope: Dict[str, Any]) -> str:
    """Extract assistant text from a `gemini-api generate --stream=false -o json` envelope."""
    for key in ("steps", "outputs"):
        entries = envelope.get(key)
        if not isinstance(entries, list):
            continue
        parts: List[str] = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            etype = str(entry.get("type") or "").lower()
            if etype == "thought":
                continue
            if key == "steps" and etype and etype != "model_output":
                continue
            if etype == "text" and isinstance(entry.get("text"), str):
                parts.append(entry["text"])
                continue
            content = entry.get("content")
            if isinstance(content, str):
                parts.append(content)
            elif isinstance(content, list):
                for item in content:
                    if isinstance(item, dict) and str(item.get("type") or "text").lower() == "text":
                        txt = item.get("text")
                        if isinstance(txt, str):
                            parts.append(txt)
        if parts:
            return "".join(parts).strip()
    if isinstance(envelope.get("text"), str):
        return envelope["text"].strip()
    return ""


def _extract_error_detail(raw_out: str, raw_err: str, returncode: int) -> Tuple[str, bool]:
    """Return (human_error, is_offline) from a failed `gemini-api` subprocess."""
    for blob in (raw_out, raw_err):
        env = _parse_json_obj(blob)
        if isinstance(env, dict) and (env.get("error") or env.get("error_type")):
            raw_err_field = env.get("error")
            err_obj = raw_err_field if isinstance(raw_err_field, dict) else {}
            code = str(err_obj.get("code") or env.get("error_type") or "").strip()
            msg = str(
                err_obj.get("message")
                or env.get("message")
                or (raw_err_field if isinstance(raw_err_field, str) else "")
            ).strip()
            status = env.get("status_code")
            head = " ".join(p for p in ("gemini-api", f"HTTP {status}" if status else "", code) if p)
            detail = f"{head}: {msg}" if msg else head
            is_offline = code.lower() in ("network_error", "timeout", "connection_error")
            return detail[:280], is_offline
    fallback = (raw_err or raw_out or f"exit {returncode}").strip()[:240]
    low = fallback.lower()
    is_offline = any(tok in low for tok in ("timed out", "connection refused", "no such host", "network"))
    return f"gemini-api failed: {fallback}", is_offline


def _split_system_and_user(messages: Sequence[Dict[str, str]]) -> Tuple[str, str]:
    sys_parts: List[str] = []
    user_parts: List[str] = []
    for msg in messages:
        role = str(msg.get("role") or "user").strip().lower()
        content = str(msg.get("content") or "")
        if not content:
            continue
        if role == "system":
            sys_parts.append(content)
        elif role == "user":
            user_parts.append(content)
        else:
            user_parts.append(f"{role.upper()}: {content}")
    return "\n\n".join(sys_parts).strip(), "\n\n".join(user_parts).strip()


def _is_transient_api_error(raw_out: str, raw_err: str, err_msg: str) -> bool:
    """Return True only for bounded transient overload/rate-limit errors (HTTP 429/503)."""
    for blob in (raw_out, raw_err):
        env = _parse_json_obj(blob)
        if isinstance(env, dict):
            status = env.get("status_code")
            if isinstance(status, int) and status in _TRANSIENT_HTTP_CODES:
                return True
            err_obj = env.get("error") if isinstance(env.get("error"), dict) else {}
            code = str(err_obj.get("code") or "").strip().lower()
            if code in ("service_unavailable", "resource_exhausted", "unavailable"):
                return True
    low = err_msg.lower()
    return any(tok in low for tok in ("http 503", "http 429", "service_unavailable", "resource_exhausted", "unavailable"))


def run_gemini_api_cli_json(
    messages: Sequence[Dict[str, str]],
    *,
    model: Optional[str] = None,
    workspace_root: Optional[Path] = None,
    max_tokens: int = 512,
    temperature: float = 0.1,
    timeout_s: float = DEFAULT_GEMINI_API_TIMEOUT_S,
    max_retries: int = DEFAULT_GEMINI_API_MAX_RETRIES,
    retry_backoff_s: float = DEFAULT_GEMINI_API_RETRY_BACKOFF_S,
) -> Tuple[Optional[Dict[str, Any]], str, str, float, bool, str]:
    """Run `gemini-api generate` with `--stream=false --store=false -o json` and parse JSON."""
    resolved_model = resolve_gemini_api_model(model=model, workspace_root=workspace_root)
    cli_bin = shutil.which("gemini-api")
    if not cli_bin:
        return None, "", resolved_model, 0.0, True, "gemini-api CLI not found on PATH"

    sys_text, user_text = _split_system_and_user(messages)
    # Hosted Gemma 4 26B/31B emit thought tokens counted toward max_output_tokens;
    # keep >=4096 headroom so thinking never truncates the structured JSON reply.
    eff_max = min(max(int(max_tokens), MIN_GEMINI_API_THINKING_HEADROOM_TOKENS), 16384)
    eff_temp = min(max(float(temperature), 0.0), 2.0)
    body = json.dumps(
        {"generation_config": {"temperature": eff_temp, "max_output_tokens": eff_max}},
        separators=(",", ":"),
    )
    cmd: List[str] = [
        cli_bin,
        "generate",
        "-m",
        resolved_model,
        "--stream=false",
        "--store=false",
        "-o",
        "json",
        "--stdin",
        "--body",
        body,
    ]
    if sys_text:
        cmd.extend(["--system", sys_text])

    attempts_cap = 1 + max(0, min(int(max_retries), 3))
    t0 = time.monotonic()
    last_out = ""
    last_err = ""
    last_offline = False

    for attempt in range(attempts_cap):
        try:
            proc = subprocess.run(
                cmd,
                input=user_text,
                capture_output=True,
                text=True,
                timeout=max(1.0, float(timeout_s)),
                check=False,
            )
        except (subprocess.SubprocessError, OSError) as exc:
            return None, "", resolved_model, round((time.monotonic() - t0) * 1000.0, 2), True, str(exc)

        raw_out = (proc.stdout or "")[:MAX_GEMINI_API_OUTPUT_BYTES]
        raw_err = (proc.stderr or "")[:4096]
        envelope = _parse_json_obj(raw_out)
        if proc.returncode != 0 or (isinstance(envelope, dict) and (envelope.get("error") or envelope.get("error_type"))):
            err_msg, is_offline = _extract_error_detail(raw_out, raw_err, proc.returncode)
            last_out, last_err, last_offline = raw_out, err_msg, is_offline
            if attempt + 1 < attempts_cap and _is_transient_api_error(raw_out, raw_err, err_msg):
                delay = max(0.0, float(retry_backoff_s)) * (attempt + 1)
                if delay > 0.0:
                    time.sleep(delay)
                continue
            return None, raw_out, resolved_model, round((time.monotonic() - t0) * 1000.0, 2), is_offline, err_msg

        latency_ms = round((time.monotonic() - t0) * 1000.0, 2)
        if isinstance(envelope, dict):
            status = str(envelope.get("status") or "").strip().lower()
            if status and status not in ("completed", "succeeded", "success"):
                return None, raw_out, resolved_model, latency_ms, False, f"gemini-api interaction status: {status}"
            reply_text = _extract_interaction_text(envelope)
            if not reply_text:
                return None, raw_out, resolved_model, latency_ms, False, "Empty model_output from gemini-api"
            parsed = _parse_json_obj(reply_text)
            if parsed is None:
                return None, reply_text, resolved_model, latency_ms, False, "Malformed JSON from gemini-api"
            return parsed, reply_text, resolved_model, latency_ms, False, ""

        parsed = _parse_json_obj(raw_out)
        if parsed is None:
            return None, raw_out, resolved_model, latency_ms, False, "Malformed JSON response from gemini-api"
        return parsed, raw_out, resolved_model, latency_ms, False, ""

    return None, last_out, resolved_model, round((time.monotonic() - t0) * 1000.0, 2), last_offline, last_err


__all__ = [
    "DEFAULT_GEMINI_API_MODEL",
    "DEFAULT_GEMINI_API_TIMEOUT_S",
    "GEMINI_API_PRIVACY_NOTICE",
    "MAX_GEMINI_API_OUTPUT_BYTES",
    "SUPPORTED_GEMINI_API_GEMMA_MODELS",
    "detect_gemini_api_cli",
    "resolve_gemini_api_model",
    "run_gemini_api_cli_json",
]

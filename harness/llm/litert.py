# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Shared Pure-Stdlib Local Gemma LiteRT-LM & OpenAI-Compatible Runtime Router.

Provides zero-cost ($0.00) on-device inference routing shared across:
- Watchtower v2 personalized fleet intelligence (`harness.watchtower.local_intel`)
- Audit 5-dimension rubric scorer (`harness.llm.scorer`)
- Reverse-engineering function summarizer (`harness.re.summarize`)

Routing precedence:
  1. On-device LiteRT-LM (`gemma4-26b` / `.litertlm` via injected runner or `litert-lm` CLI)
  2. Loopback OpenAI-compatible `LocalLlmClient` (Ollama / llama.cpp / vLLM)
  3. Structured offline/fallback result so callers invoke domain-specific heuristics.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from harness.llm.client import DEFAULT_LLM_MODEL, LocalLlmClient, resolve_llm_config
from harness.llm.gemini_api import (
    DEFAULT_GEMINI_API_MODEL,
    DEFAULT_GEMINI_API_TIMEOUT_S,
    GEMINI_API_PRIVACY_NOTICE,
    detect_gemini_api_cli,
    run_gemini_api_cli_json,
)

from harness.llm.litert_opt_in import (
    DEFAULT_OPT_IN_SUMMARY_TIMEOUT_S,
    MAX_OPT_IN_INPUT_CHARS,
    anonymize_home_path as _anonymize_home_path,
    build_checkpoint_synthesis_request,
    build_diff_summary_request,
    build_spill_summary_request,
    is_local_llm_opt_in_enabled as _is_local_llm_opt_in_enabled,
    run_opt_in_summary,
)

LITERT_SETUP_HINT = (
    "pip install google-antigravity litert-lm && "
    "litert-lm import --from-huggingface-repo=litert-community/gemma-4-26B-A4B-it-litert-lm "
    "gemma-4-26B-A4B-it-web.litertlm gemma4-26b"
)
DEFAULT_LITERT_MODEL_PATHS: Tuple[str, ...] = ("~/.litert-lm/models/gemma4-26b/model.litertlm",)
DEFAULT_LITERT_TIMEOUT_S = 25.0
MAX_LITERT_OUTPUT_BYTES = 256 * 1024
MAX_LITERT_PROMPT_BYTES = 64 * 1024
VALID_LOCAL_BACKENDS = frozenset({"auto", "litert", "local_openai", "gemini_api", "heuristic"})
VALID_MEDIA_BACKENDS = frozenset({"cpu", "gpu", "npu"})

LiteRTRunner = Callable[[Any, str], Optional[Dict[str, Any]]]
JsonValidator = Callable[[Dict[str, Any]], bool]


@dataclass(frozen=True)
class LocalGemmaResult:
    """Normalized structured JSON inference outcome across LiteRT and OpenAI-compat backends."""

    ok: bool
    parsed: Optional[Dict[str, Any]] = None
    content: str = ""
    backend: str = "heuristic"
    model: str = "heuristic-v2"
    latency_ms: float = 0.0
    offline: bool = False
    error: str = ""
    runtime_status: Dict[str, Any] = field(default_factory=dict)


def _truncate_utf8_bytes(text: str, max_bytes: int) -> str:
    """Truncate text cleanly without splitting multi-byte UTF-8 sequences."""
    raw = str(text or "").encode("utf-8")
    if len(raw) <= max_bytes:
        return str(text or "")
    return raw[: max(0, max_bytes)].decode("utf-8", errors="ignore")


def _expand_with_home(raw: str, home_dir: Optional[Path] = None) -> Path:
    """Expand leading ~ relative to an optional hermetic home_dir."""
    cleaned = str(raw or "").strip()
    eff_home = Path(home_dir).expanduser() if home_dir is not None else Path.home()
    if cleaned == "~":
        return eff_home
    if cleaned.startswith("~/"):
        return eff_home / cleaned[2:]
    return Path(cleaned).expanduser()


def _load_policy_litert_model_path(workspace_root: Optional[Path]) -> str:
    """Safely read local_llm.litert_model_path from .agyis/policy.toml."""
    try:
        from harness.policy.loader import load_policy_safe  # type: ignore[import-not-found]

        pol = load_policy_safe(workspace_root=workspace_root)
        local_llm = getattr(pol, "local_llm", None)
        return str(getattr(local_llm, "litert_model_path", "") or "").strip()
    except (ImportError, OSError, ValueError, TypeError, AttributeError, RuntimeError):
        return ""


def _find_litert_model_path(
    *,
    workspace_root: Optional[Path] = None,
    home_dir: Optional[Path] = None,
) -> Optional[Path]:
    """Locate an on-device LiteRT-LM `.litertlm` checkpoint without network I/O."""
    eff_home = Path(home_dir).expanduser() if home_dir is not None else Path.home()
    candidates: List[Path] = []

    env_path = os.environ.get("AGYIS_LITERT_MODEL_PATH", "").strip()
    if env_path:
        candidates.append(_expand_with_home(env_path, eff_home))

    pol_path = _load_policy_litert_model_path(workspace_root)
    if pol_path:
        candidates.append(_expand_with_home(pol_path, eff_home))

    for default_raw in DEFAULT_LITERT_MODEL_PATHS:
        candidates.append(_expand_with_home(default_raw, eff_home))

    for cand in candidates:
        try:
            if cand.is_file():
                return cand
        except OSError:
            continue

    models_dir = eff_home / ".litert-lm" / "models"
    if models_dir.is_dir():
        try:
            for match in sorted(models_dir.glob("*gemma*/*.litertlm")):
                if match.is_file():
                    return match
        except OSError:
            return None
    return None


def _infer_litert_model_name(model_path: Optional[Path]) -> str:
    """Derive a clean model identifier from a `.litertlm` path."""
    if model_path is None:
        return ""
    parent_name = model_path.parent.name.strip()
    if parent_name and parent_name not in ("models", "."):
        return parent_name
    return model_path.stem.strip() or "gemma4-26b"


def parse_json_object(raw_text: str) -> Optional[Dict[str, Any]]:
    """Parse a JSON object from raw model output, stripping optional code fences or CLI banners."""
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
        pass
    # Handle fenced block preceded by CLI banner lines (e.g. `litert-lm` config echo).
    fence_start = text.find("```")
    if fence_start >= 0:
        fence_lines = text[fence_start:].splitlines()
        if len(fence_lines) >= 3:
            for end_idx in range(len(fence_lines) - 1, 0, -1):
                if fence_lines[end_idx].strip() == "```":
                    inner = "\n".join(fence_lines[1:end_idx]).strip()
                    try:
                        parsed = json.loads(inner)
                        if isinstance(parsed, dict):
                            return parsed
                    except (json.JSONDecodeError, ValueError):
                        pass
                    break
    start, end = text.find("{"), text.rfind("}")
    if start >= 0 and end > start:
        try:
            parsed = json.loads(text[start : end + 1])
            return parsed if isinstance(parsed, dict) else None
        except (json.JSONDecodeError, ValueError):
            decoder = json.JSONDecoder()
            last_dict: Optional[Dict[str, Any]] = None
            pos = 0
            while pos < len(text):
                brace = text.find("{", pos)
                if brace < 0:
                    break
                try:
                    parsed, end_pos = decoder.raw_decode(text, brace)
                except (json.JSONDecodeError, ValueError):
                    pos = brace + 1
                    continue
                if isinstance(parsed, dict):
                    last_dict = parsed
                pos = max(end_pos, brace + 1)
            return last_dict
    return None


def detect_local_gemma_runtime(
    *,
    workspace_root: Optional[Path] = None,
    probe_http: bool = False,
    home_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Detect available $0-cost local Gemma LiteRT and loopback OpenAI-compat runtimes."""
    eff_home = Path(home_dir).expanduser() if home_dir is not None else Path.home()
    ws_path = Path(workspace_root).expanduser() if workspace_root is not None else None
    model_path = _find_litert_model_path(workspace_root=ws_path, home_dir=eff_home)

    litert_cli = bool(shutil.which("litert-lm"))
    try:
        litert_sdk = importlib.util.find_spec("google.antigravity") is not None
    except (ImportError, ValueError, ModuleNotFoundError):
        litert_sdk = False

    litert_ready = bool(model_path is not None and litert_cli)
    litert_model_path = _anonymize_home_path(str(model_path), home_dir=eff_home) if model_path is not None else ""
    litert_model_name = _infer_litert_model_name(model_path)

    local_openai_ready = False
    local_openai_model = ""
    if probe_http:
        try:
            cfg = resolve_llm_config(timeout=1.5, workspace_root=ws_path)
            resp = LocalLlmClient(cfg).health_check()
            if resp.ok:
                local_openai_ready = True
                local_openai_model = str(resp.model or cfg.model).strip() or DEFAULT_LLM_MODEL
        except (OSError, ValueError):
            local_openai_ready = False
            local_openai_model = ""

    if local_openai_ready:
        active_backend = "local_openai"
        model = local_openai_model or DEFAULT_LLM_MODEL
    elif litert_ready:
        active_backend = "litert"
        model = litert_model_name or "gemma4-26b"
    else:
        active_backend = "heuristic"
        model = "heuristic-v2"

    gapi = detect_gemini_api_cli(workspace_root=ws_path)
    return {
        "litert_ready": litert_ready,
        "litert_model_path": litert_model_path,
        "litert_cli": litert_cli,
        "litert_sdk": litert_sdk,
        "local_openai_ready": local_openai_ready,
        "local_openai_model": local_openai_model,
        "gemini_api_cli": gapi["gemini_api_cli"],
        "gemini_api_model": gapi["gemini_api_model"],
        "gemini_api_privacy_notice": gapi["gemini_api_privacy_notice"],
        "active_backend": active_backend,
        "model": model,
        "cost_usd": 0.0,
        "setup_hint": LITERT_SETUP_HINT,
    }


def _validate_litert_media_args(
    attachments: Optional[Sequence[Union[str, Path]]] = None,
    vision_backend: Optional[str] = None,
    audio_backend: Optional[str] = None,
) -> Tuple[List[str], Optional[str], Optional[str], str]:
    """Validates optional LiteRT-LM multimodal CLI flags (`--attachment`, `--vision-backend`, `--audio-backend`)."""
    norm_vision: Optional[str] = None
    if vision_backend is not None and str(vision_backend).strip():
        norm_vision = str(vision_backend).strip().lower()
        if norm_vision not in VALID_MEDIA_BACKENDS:
            raise ValueError(
                f"Invalid vision_backend: {vision_backend!r} (expected one of {sorted(VALID_MEDIA_BACKENDS)})"
            )
    norm_audio: Optional[str] = None
    if audio_backend is not None and str(audio_backend).strip():
        norm_audio = str(audio_backend).strip().lower()
        if norm_audio not in VALID_MEDIA_BACKENDS:
            raise ValueError(
                f"Invalid audio_backend: {audio_backend!r} (expected one of {sorted(VALID_MEDIA_BACKENDS)})"
            )
    resolved_attachments: List[str] = []
    if attachments:
        for raw_att in attachments:
            att_str = str(raw_att or "").strip()
            if not att_str:
                continue
            att_path = Path(att_str).expanduser()
            if not att_path.is_file():
                return [], norm_vision, norm_audio, f"LiteRT attachment file not found: {att_path}"
            resolved_attachments.append(str(att_path))
    return resolved_attachments, norm_vision, norm_audio, ""


def _run_litert_cli_subprocess(
    prompt_text: str,
    model_ref: str,
    *,
    timeout_s: float = DEFAULT_LITERT_TIMEOUT_S,
    attachments: Optional[Sequence[Union[str, Path]]] = None,
    vision_backend: Optional[str] = None,
    audio_backend: Optional[str] = None,
    backend: Optional[str] = None,
) -> Tuple[Optional[Dict[str, Any]], str, float, str]:
    """Execute bounded `litert-lm run <model> --thinking=false --prompt=...` and parse JSON."""
    att_paths, norm_vision, norm_audio, media_err = _validate_litert_media_args(
        attachments=attachments,
        vision_backend=vision_backend,
        audio_backend=audio_backend,
    )
    if media_err:
        return None, "", 0.0, media_err
    norm_backend: Optional[str] = None
    if backend is not None and str(backend).strip():
        norm_backend = str(backend).strip().lower()
        if norm_backend not in VALID_MEDIA_BACKENDS:
            raise ValueError(
                f"Invalid backend: {backend!r} (expected one of {sorted(VALID_MEDIA_BACKENDS)})"
            )
    cli_bin = shutil.which("litert-lm")
    if not cli_bin:
        return None, "", 0.0, "litert-lm CLI not found"
    clean_prompt = str(prompt_text or "").replace("\x00", "")
    safe_prompt = _truncate_utf8_bytes(clean_prompt, MAX_LITERT_PROMPT_BYTES)
    cmd = [cli_bin, "run", model_ref, "--thinking=false"]
    if norm_backend is not None:
        cmd.extend(["--backend", norm_backend])
    if norm_vision is not None:
        cmd.extend(["--vision-backend", norm_vision])
    if norm_audio is not None:
        cmd.extend(["--audio-backend", norm_audio])
    for att_path in att_paths:
        cmd.extend(["--attachment", att_path])
    # Use `--prompt=<text>` so prompts beginning with `-` are never parsed as Click options,
    # and attach DEVNULL stdin so `litert-lm run` cannot block in interactive REPL mode.
    cmd.append(f"--prompt={safe_prompt}")
    t0 = time.monotonic()
    try:
        proc = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=max(0.2, float(timeout_s)),
            check=False,
        )
    except (subprocess.SubprocessError, OSError, ValueError) as exc:
        return None, "", round((time.monotonic() - t0) * 1000.0, 2), str(exc)

    latency_ms = round((time.monotonic() - t0) * 1000.0, 2)
    raw_out = _truncate_utf8_bytes(proc.stdout or "", MAX_LITERT_OUTPUT_BYTES)
    if proc.returncode != 0:
        err_detail = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()[:240]
        return None, raw_out, latency_ms, f"litert-lm failed: {err_detail}"
    parsed = parse_json_object(raw_out)
    if parsed is None:
        return None, raw_out, latency_ms, "Malformed JSON from litert-lm"
    return parsed, raw_out, latency_ms, ""


def _normalize_messages_and_prompt(
    messages_or_prompt: Union[str, Sequence[Dict[str, str]]],
) -> Tuple[List[Dict[str, str]], str]:
    if isinstance(messages_or_prompt, str):
        return [{"role": "user", "content": messages_or_prompt}], messages_or_prompt
    messages = [dict(m) for m in messages_or_prompt]
    prompt = "\n\n".join(f"{str(m.get('role') or 'user').upper()}: {str(m.get('content') or '')}" for m in messages)
    return messages, prompt


def _try_litert_backend(
    *,
    prompt_text: str,
    digest: Optional[Dict[str, Any]],
    runtime_status: Dict[str, Any],
    model_path: Optional[Path],
    litert_runner: Optional[LiteRTRunner],
    validator: Optional[JsonValidator],
    timeout_s: float,
    attachments: Optional[Sequence[Union[str, Path]]] = None,
    vision_backend: Optional[str] = None,
    audio_backend: Optional[str] = None,
) -> Optional[LocalGemmaResult]:
    model_label = _infer_litert_model_name(model_path) or "gemma4-26b"
    if litert_runner is not None:
        t0 = time.monotonic()
        try:
            payload_arg: Any = digest if digest is not None else prompt_text
            raw = litert_runner(payload_arg, model_label)
        except (OSError, ValueError, TypeError, RuntimeError, TimeoutError) as exc:
            return LocalGemmaResult(
                ok=False, backend="litert", model=model_label,
                latency_ms=round((time.monotonic() - t0) * 1000.0, 2),
                offline=False, error=str(exc), runtime_status=runtime_status,
            )
        latency_ms = round((time.monotonic() - t0) * 1000.0, 2)
        if isinstance(raw, dict) and (validator is None or validator(raw)):
            return LocalGemmaResult(
                ok=True, parsed=raw, content=json.dumps(raw, ensure_ascii=False),
                backend="litert", model=model_label, latency_ms=latency_ms,
                offline=False, runtime_status=runtime_status,
            )
        return LocalGemmaResult(
            ok=False, backend="litert", model=model_label, latency_ms=latency_ms,
            offline=False, error="Malformed JSON from LiteRT runner", runtime_status=runtime_status,
        )

    if runtime_status.get("litert_ready") and runtime_status.get("litert_cli") and model_path is not None:
        parsed, raw_out, latency_ms, err = _run_litert_cli_subprocess(
            prompt_text,
            str(model_path),
            timeout_s=timeout_s,
            attachments=attachments,
            vision_backend=vision_backend,
            audio_backend=audio_backend,
        )
        if parsed is not None and (validator is None or validator(parsed)):
            return LocalGemmaResult(
                ok=True, parsed=parsed, content=raw_out, backend="litert",
                model=model_label, latency_ms=latency_ms, offline=False, runtime_status=runtime_status,
            )
        return LocalGemmaResult(
            ok=False, content=raw_out, backend="litert", model=model_label,
            latency_ms=latency_ms, offline=False, error=err or "Malformed JSON from litert-lm",
            runtime_status=runtime_status,
        )
    return None


def _try_openai_backend(
    *,
    messages: List[Dict[str, str]],
    runtime_status: Dict[str, Any],
    llm_client: Optional[LocalLlmClient],
    workspace_root: Optional[Path],
    model: Optional[str],
    max_tokens: int,
    temperature: float,
    validator: Optional[JsonValidator],
    timeout_s: Optional[float] = None,
) -> Optional[LocalGemmaResult]:
    client = llm_client
    if client is None:
        if not runtime_status.get("local_openai_ready"):
            return None
        client = LocalLlmClient(
            resolve_llm_config(
                workspace_root=workspace_root, model=model, timeout=timeout_s,
                max_tokens=max_tokens, temperature=temperature,
            )
        )

    resp = client.chat_completion(messages, json_mode=True, max_tokens=max_tokens, temperature=temperature)
    fallback_model = str(getattr(getattr(client, "config", None), "model", "") or runtime_status.get("local_openai_model") or DEFAULT_LLM_MODEL)
    model_used = str(resp.model or fallback_model)
    if not resp.ok:
        return LocalGemmaResult(
            ok=False, content=resp.content, backend="local_openai", model=model_used,
            latency_ms=resp.latency_ms, offline=bool(resp.offline),
            error=str(resp.error or "Local OpenAI-compatible request failed"),
            runtime_status=runtime_status,
        )

    parsed = resp.parse_json()
    if parsed is not None and (validator is None or validator(parsed)):
        return LocalGemmaResult(
            ok=True, parsed=parsed, content=resp.content, backend="local_openai",
            model=model_used, latency_ms=resp.latency_ms, offline=False,
            runtime_status=runtime_status,
        )
    return LocalGemmaResult(
        ok=False, content=resp.content, backend="local_openai", model=model_used,
        latency_ms=resp.latency_ms, offline=False, error="Malformed JSON from local LLM",
        runtime_status=runtime_status,
    )


def _try_gemini_api_backend(
    *,
    messages: List[Dict[str, str]],
    runtime_status: Dict[str, Any],
    model: Optional[str],
    workspace_root: Optional[Path],
    max_tokens: int,
    temperature: float,
    timeout_s: Optional[float],
    validator: Optional[JsonValidator],
) -> LocalGemmaResult:
    eff_timeout = float(timeout_s) if timeout_s is not None else DEFAULT_GEMINI_API_TIMEOUT_S
    parsed, raw_out, model_used, latency_ms, offline, err = run_gemini_api_cli_json(
        messages,
        model=model,
        workspace_root=workspace_root,
        max_tokens=max_tokens,
        temperature=temperature,
        timeout_s=eff_timeout,
    )
    if parsed is not None and not err and (validator is None or validator(parsed)):
        return LocalGemmaResult(
            ok=True,
            parsed=parsed,
            content=raw_out,
            backend="gemini_api",
            model=model_used or DEFAULT_GEMINI_API_MODEL,
            latency_ms=latency_ms,
            offline=False,
            runtime_status=runtime_status,
        )
    return LocalGemmaResult(
        ok=False,
        content=raw_out,
        backend="gemini_api",
        model=model_used or DEFAULT_GEMINI_API_MODEL,
        latency_ms=latency_ms,
        offline=offline,
        error=err or "Malformed JSON from gemini-api",
        runtime_status=runtime_status,
    )


def run_local_gemma_json(
    messages_or_prompt: Union[str, Sequence[Dict[str, str]]],
    *,
    digest: Optional[Dict[str, Any]] = None,
    workspace_root: Optional[Union[str, Path]] = None,
    prefer_backend: str = "auto",
    model: Optional[str] = None,
    llm_client: Optional[LocalLlmClient] = None,
    litert_runner: Optional[LiteRTRunner] = None,
    validator: Optional[JsonValidator] = None,
    max_tokens: int = 512,
    temperature: float = 0.1,
    timeout_s: Optional[float] = None,
    home_dir: Optional[Union[str, Path]] = None,
    probe_http: Optional[bool] = None,
    attachments: Optional[Sequence[Union[str, Path]]] = None,
    vision_backend: Optional[str] = None,
    audio_backend: Optional[str] = None,
) -> LocalGemmaResult:
    """Route a JSON inference task across local LiteRT / warm OpenAI-compat -> offline fallback.

    `gemini_api` (hosted Gemma 4 26B/31B on Google AI Studio Free Tier) is strictly
    opt-in (`prefer_backend="gemini_api"`) and is never auto-selected.
    """
    prefer = str(prefer_backend or "auto").strip().lower()
    if prefer not in VALID_LOCAL_BACKENDS:
        raise ValueError(f"Invalid prefer_backend: {prefer_backend!r} (expected one of {sorted(VALID_LOCAL_BACKENDS)})")
    # Validate multimodal backend flags eagerly even when falling back offline.
    _validate_litert_media_args(attachments=None, vision_backend=vision_backend, audio_backend=audio_backend)
    has_attachments = bool(attachments and any(str(a or "").strip() for a in attachments))

    ws_path = Path(workspace_root).expanduser() if workspace_root is not None else None
    eff_home = Path(home_dir).expanduser() if home_dir is not None else None
    do_probe = bool(probe_http) if probe_http is not None else (
        prefer in ("auto", "local_openai") and llm_client is None and not has_attachments
    )
    runtime_status = detect_local_gemma_runtime(workspace_root=ws_path, probe_http=do_probe, home_dir=eff_home)

    if has_attachments and prefer in ("local_openai", "gemini_api"):
        return LocalGemmaResult(
            ok=False,
            backend=prefer,
            model=str(model or "unsupported"),
            offline=False,
            error=f"Backend '{prefer}' does not support CLI --attachment files; use prefer_backend='litert' or 'auto'.",
            runtime_status=runtime_status,
        )

    if prefer == "heuristic":
        return LocalGemmaResult(ok=False, backend="heuristic", model="heuristic-v2", offline=False, runtime_status=runtime_status)

    messages, prompt_text = _normalize_messages_and_prompt(messages_or_prompt)
    if prefer == "gemini_api":
        return _try_gemini_api_backend(
            messages=messages,
            runtime_status=runtime_status,
            model=model,
            workspace_root=ws_path,
            max_tokens=max_tokens,
            temperature=temperature,
            timeout_s=timeout_s,
            validator=validator,
        )

    eff_litert_timeout = float(timeout_s) if timeout_s is not None else DEFAULT_LITERT_TIMEOUT_S
    last_attempt: Optional[LocalGemmaResult] = None

    # In auto mode, prefer an already-warm loopback server (e.g. `litert-lm serve`)
    # over spawning a cold `litert-lm run` subprocess (avoids VRAM contention on 8 GiB GPUs),
    # unless multimodal CLI attachments require direct `litert-lm run --attachment`.
    warm_openai_first = (
        prefer == "auto"
        and litert_runner is None
        and llm_client is None
        and not has_attachments
        and bool(runtime_status.get("local_openai_ready"))
    )
    if warm_openai_first:
        openai_res = _try_openai_backend(
            messages=messages, runtime_status=runtime_status, llm_client=None, workspace_root=ws_path,
            model=model, max_tokens=max_tokens, temperature=temperature, validator=validator, timeout_s=timeout_s,
        )
        if openai_res is not None:
            if openai_res.ok:
                return openai_res
            last_attempt = openai_res

    # Honor explicit llm_client directly unless LiteRT was explicitly requested, injected, or needed for attachments.
    try_litert = prefer == "litert" or (
        prefer == "auto" and (litert_runner is not None or llm_client is None or has_attachments)
    )
    if try_litert:
        model_path = _find_litert_model_path(workspace_root=ws_path, home_dir=eff_home)
        litert_res = _try_litert_backend(
            prompt_text=prompt_text,
            digest=digest,
            runtime_status=runtime_status,
            model_path=model_path,
            litert_runner=litert_runner,
            validator=validator,
            timeout_s=eff_litert_timeout,
            attachments=attachments,
            vision_backend=vision_backend,
            audio_backend=audio_backend,
        )
        if litert_res is not None:
            if litert_res.ok or has_attachments:
                return litert_res
            last_attempt = litert_res
        elif prefer == "litert" or has_attachments:
            return LocalGemmaResult(
                ok=False, backend="heuristic", model="heuristic-v2", offline=True,
                error="Local Gemma LiteRT runtime is not installed or model checkpoint is missing.",
                runtime_status=runtime_status,
            )

    if prefer in ("auto", "local_openai") and not warm_openai_first and not has_attachments:
        openai_res = _try_openai_backend(
            messages=messages, runtime_status=runtime_status, llm_client=llm_client, workspace_root=ws_path,
            model=model, max_tokens=max_tokens, temperature=temperature, validator=validator, timeout_s=timeout_s,
        )
        if openai_res is not None:
            if openai_res.ok:
                return openai_res
            last_attempt = openai_res

    if last_attempt is not None:
        return last_attempt
    return LocalGemmaResult(
        ok=False, backend="heuristic", model="heuristic-v2", offline=True,
        error="No local Gemma LiteRT or OpenAI-compatible runtime available.", runtime_status=runtime_status,
    )


def _run_opt_in_summary(
    task_kind: str,
    messages: Sequence[Dict[str, str]],
    heuristic_summary: str,
    heuristic_bullets: List[str],
    *,
    max_chars: int = 1200,
    extra: Optional[Dict[str, Any]] = None,
    workspace_root: Optional[Union[str, Path]] = None,
    policy_enabled: Optional[bool] = None,
    timeout_s: Optional[float] = None,
    max_tokens: int = 384,
    llm_client: Optional[LocalLlmClient] = None,
    litert_runner: Optional[LiteRTRunner] = None,
    prefer_backend: str = "auto",
    home_dir: Optional[Union[str, Path]] = None,
    probe_http: Optional[bool] = None,
) -> Dict[str, Any]:
    """Gate local Gemma LiteRT summaries on `[local_llm].enabled == True` with fail-open fallback."""
    return run_opt_in_summary(
        task_kind,
        messages,
        heuristic_summary,
        heuristic_bullets,
        runner_fn=run_local_gemma_json,
        max_chars=max_chars,
        extra=extra,
        workspace_root=workspace_root,
        policy_enabled=policy_enabled,
        timeout_s=timeout_s,
        max_tokens=max_tokens,
        llm_client=llm_client,
        litert_runner=litert_runner,
        prefer_backend=prefer_backend,
        home_dir=home_dir,
        probe_http=probe_http,
    )


def summarize_spill_opt_in(
    spill_text: str, *, source: str = "", max_chars: int = 1200, **opt_kwargs: Any,
) -> Dict[str, Any]:
    """Summarize a large tool-output spill via opt-in $0 Gemma LiteRT or immediate deterministic heuristic."""
    msgs, heur, bullets, extra = build_spill_summary_request(
        spill_text, source=source, max_chars=max_chars, home_dir=opt_kwargs.get("home_dir"),
    )
    return _run_opt_in_summary("spill_digest", msgs, heur, bullets, max_chars=max_chars, extra=extra, **opt_kwargs)


def summarize_diff_opt_in(diff_text: str, *, max_chars: int = 1200, **opt_kwargs: Any) -> Dict[str, Any]:
    """Summarize a unified diff via opt-in $0 Gemma LiteRT or immediate deterministic heuristic."""
    msgs, heur, bullets, extra = build_diff_summary_request(
        diff_text, max_chars=max_chars, home_dir=opt_kwargs.get("home_dir"),
    )
    return _run_opt_in_summary("diff_summary", msgs, heur, bullets, max_chars=max_chars, extra=extra, **opt_kwargs)


def synthesize_checkpoint_opt_in(
    steps: Union[Sequence[Mapping[str, Any]], str], *, objective: str = "", max_chars: int = 1600, **opt_kwargs: Any,
) -> Dict[str, Any]:
    """Synthesize a `/compact` checkpoint digest via opt-in $0 Gemma LiteRT or immediate deterministic heuristic."""
    msgs, heur, bullets, extra = build_checkpoint_synthesis_request(
        steps, objective=objective, max_chars=max_chars, home_dir=opt_kwargs.get("home_dir"),
    )
    return _run_opt_in_summary("checkpoint_synthesis", msgs, heur, bullets, max_chars=max_chars, extra=extra, **opt_kwargs)


__all__ = [
    "DEFAULT_GEMINI_API_MODEL", "DEFAULT_LITERT_MODEL_PATHS", "DEFAULT_LITERT_TIMEOUT_S",
    "DEFAULT_OPT_IN_SUMMARY_TIMEOUT_S", "GEMINI_API_PRIVACY_NOTICE", "LITERT_SETUP_HINT",
    "LiteRTRunner", "LocalGemmaResult", "MAX_LITERT_OUTPUT_BYTES", "MAX_LITERT_PROMPT_BYTES",
    "MAX_OPT_IN_INPUT_CHARS", "VALID_LOCAL_BACKENDS", "VALID_MEDIA_BACKENDS",
    "detect_local_gemma_runtime", "parse_json_object", "run_local_gemma_json",
    "summarize_diff_opt_in", "summarize_spill_opt_in", "synthesize_checkpoint_opt_in",
]

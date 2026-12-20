# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Pure-stdlib OpenAI-compatible Local-LLM client (Ollama / llama.cpp / vLLM).

Uses only urllib.request with loopback proxy bypass, strict 2 MiB response
bounds, and structured offline fallback responses.
"""

from __future__ import annotations

from dataclasses import dataclass
import http.client
import json
import os
from pathlib import Path
import time
from typing import Any, Dict, List, Optional, Sequence
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_LLM_BASE_URL = "http://127.0.0.1:11434/v1"
DEFAULT_LLM_MODEL = "gemma4:26b"
DEFAULT_LLM_TIMEOUT = 30.0
DEFAULT_LLM_MAX_TOKENS = 1024
DEFAULT_LLM_TEMPERATURE = 0.1
MAX_LLM_RESPONSE_BYTES = 2 * 1024 * 1024
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


@dataclass(frozen=True)
class LocalLlmConfig:
    """Resolved connection and generation configuration for a local LLM endpoint."""

    base_url: str = DEFAULT_LLM_BASE_URL
    model: str = DEFAULT_LLM_MODEL
    api_key: str = ""
    timeout_seconds: float = DEFAULT_LLM_TIMEOUT
    max_tokens: int = DEFAULT_LLM_MAX_TOKENS
    temperature: float = DEFAULT_LLM_TEMPERATURE


@dataclass(frozen=True)
class LocalLlmResponse:
    """Structured result from a local LLM HTTP request with offline distinction."""

    ok: bool
    content: str = ""
    raw_json: Optional[Dict[str, Any]] = None
    model: str = ""
    status_code: int = 0
    offline: bool = False
    latency_ms: float = 0.0
    error: str = ""

    def parse_json(self) -> Optional[Dict[str, Any]]:
        """Parse response content as a JSON object, stripping optional code fences."""
        text = (self.content or "").strip()
        if not text:
            return None
        if text.startswith("```"):
            lines = text.splitlines()
            if len(lines) >= 2 and lines[-1].strip() == "```":
                text = "\n".join(lines[1:-1]).strip()
        try:
            obj = json.loads(text)
            return obj if isinstance(obj, dict) else None
        except (json.JSONDecodeError, ValueError):
            start, end = text.find("{"), text.rfind("}")
            if start >= 0 and end > start:
                try:
                    obj = json.loads(text[start : end + 1])
                    return obj if isinstance(obj, dict) else None
                except (json.JSONDecodeError, ValueError):
                    return None
            return None


def _normalize_base_url(url: str) -> str:
    cleaned = str(url or "").strip().rstrip("/")
    parsed = urllib.parse.urlparse(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"Invalid local LLM base_url (expected http/https): {url!r}")
    return cleaned


def _build_opener(url: str) -> urllib.request.OpenerDirector:
    host = (urllib.parse.urlparse(url).hostname or "").strip("[]").lower()
    if host in _LOOPBACK_HOSTS:
        return urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener()


def _read_bounded(stream: Any, limit: int = MAX_LLM_RESPONSE_BYTES) -> bytes:
    data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"Local LLM response exceeded {limit} byte limit")
    return data


def _load_policy_local_llm(workspace_root: Optional[Path]) -> Any:
    try:
        from harness.policy.loader import load_policy_safe  # type: ignore[import-not-found]

        return getattr(load_policy_safe(workspace_root=workspace_root), "local_llm", None)
    except Exception:
        return None


def resolve_llm_config(
    *,
    base_url: Optional[str] = None,
    model: Optional[str] = None,
    timeout: Optional[float] = None,
    api_key: Optional[str] = None,
    max_tokens: Optional[int] = None,
    temperature: Optional[float] = None,
    workspace_root: Optional[Path] = None,
) -> LocalLlmConfig:
    """Resolve LLM config: explicit CLI args > env > .agyis/policy.toml > defaults."""
    pol = _load_policy_local_llm(workspace_root)
    pget = (lambda k, d=None: getattr(pol, k, d)) if pol is not None else (lambda k, d=None: d)

    raw_url = base_url or os.environ.get("AGYIS_LOCAL_LLM_URL") or pget("base_url") or DEFAULT_LLM_BASE_URL
    resolved_url = _normalize_base_url(str(raw_url))
    resolved_model = str(model or os.environ.get("AGYIS_LOCAL_LLM_MODEL") or pget("model") or DEFAULT_LLM_MODEL).strip()

    raw_timeout = timeout if timeout is not None else os.environ.get("AGYIS_LOCAL_LLM_TIMEOUT") or pget("timeout_seconds")
    try:
        eff_timeout = float(raw_timeout) if raw_timeout is not None else DEFAULT_LLM_TIMEOUT
    except (TypeError, ValueError):
        eff_timeout = DEFAULT_LLM_TIMEOUT
    eff_timeout = min(max(eff_timeout, 0.2), 300.0)

    key_env = str(pget("api_key_env", "AGYIS_LOCAL_LLM_API_KEY") or "")
    resolved_key = api_key if api_key is not None else (os.environ.get("AGYIS_LOCAL_LLM_API_KEY") or os.environ.get(key_env, ""))

    eff_max_tokens = min(max(int(max_tokens if max_tokens is not None else (pget("max_tokens") or DEFAULT_LLM_MAX_TOKENS)), 1), 16384)
    p_temp = pget("temperature")
    eff_temp = min(max(float(temperature if temperature is not None else (p_temp if p_temp is not None else DEFAULT_LLM_TEMPERATURE)), 0.0), 2.0)

    return LocalLlmConfig(
        base_url=resolved_url,
        model=resolved_model,
        api_key=str(resolved_key),
        timeout_seconds=eff_timeout,
        max_tokens=eff_max_tokens,
        temperature=eff_temp,
    )


class LocalLlmClient:
    """Minimal pure-stdlib HTTP client for OpenAI-compatible local LLM servers."""

    def __init__(self, config: Optional[LocalLlmConfig] = None) -> None:
        self.config = config if config is not None else resolve_llm_config()

    def _request_json(
        self,
        method: str,
        endpoint: str,
        payload: Optional[Dict[str, Any]] = None,
    ) -> LocalLlmResponse:
        url = f"{self.config.base_url.rstrip('/')}/{endpoint.lstrip('/')}"
        headers = {"Accept": "application/json"}
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        if body is not None:
            headers["Content-Type"] = "application/json"

        req = urllib.request.Request(url, data=body, headers=headers, method=method.upper())
        opener = _build_opener(url)
        t0 = time.monotonic()
        try:
            with opener.open(req, timeout=self.config.timeout_seconds) as resp:
                status = int(getattr(resp, "status", 200))
                raw_bytes = _read_bounded(resp, MAX_LLM_RESPONSE_BYTES)
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = _read_bounded(exc, 4096).decode("utf-8", errors="replace").strip()
            except Exception:
                detail = str(exc.reason)
            return LocalLlmResponse(
                ok=False, status_code=int(exc.code), latency_ms=round((time.monotonic() - t0) * 1000.0, 2),
                error=f"HTTP {exc.code}: {detail or exc.reason}",
            )
        except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as exc:
            return LocalLlmResponse(
                ok=False, offline=True, latency_ms=round((time.monotonic() - t0) * 1000.0, 2), error=str(exc),
            )
        except ValueError as exc:
            return LocalLlmResponse(
                ok=False, offline=False, latency_ms=round((time.monotonic() - t0) * 1000.0, 2), error=str(exc),
            )

        latency = round((time.monotonic() - t0) * 1000.0, 2)
        try:
            parsed = json.loads(raw_bytes.decode("utf-8", errors="replace"))
        except (json.JSONDecodeError, ValueError) as exc:
            return LocalLlmResponse(ok=False, status_code=status, latency_ms=latency, error=f"Invalid JSON from local LLM: {exc}")
        if not isinstance(parsed, dict):
            return LocalLlmResponse(ok=False, status_code=status, latency_ms=latency, error="Expected JSON object from local LLM")
        return LocalLlmResponse(
            ok=200 <= status < 300, raw_json=parsed, model=str(parsed.get("model") or self.config.model),
            status_code=status, latency_ms=latency,
        )

    def health_check(self) -> LocalLlmResponse:
        """Probe GET /models to check local endpoint reachability and loaded models."""
        resp = self._request_json("GET", "/models")
        if not resp.ok or not resp.raw_json:
            return resp
        models_raw = resp.raw_json.get("data")
        model_ids = [str(e["id"]) for e in models_raw if isinstance(e, dict) and e.get("id")] if isinstance(models_raw, list) else []
        return LocalLlmResponse(
            ok=True, content=",".join(model_ids), raw_json=resp.raw_json,
            model=model_ids[0] if model_ids else self.config.model,
            status_code=resp.status_code, latency_ms=resp.latency_ms,
        )

    def chat_completion(
        self,
        messages: Sequence[Dict[str, str]],
        *,
        json_mode: bool = False,
        max_tokens: Optional[int] = None,
        temperature: Optional[float] = None,
        model: Optional[str] = None,
    ) -> LocalLlmResponse:
        """Send POST /chat/completions and return normalized assistant message content."""
        payload: Dict[str, Any] = {
            "model": model or self.config.model,
            "messages": list(messages),
            "max_tokens": int(max_tokens if max_tokens is not None else self.config.max_tokens),
            "temperature": float(temperature if temperature is not None else self.config.temperature),
            "stream": False,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        resp = self._request_json("POST", "/chat/completions", payload=payload)
        if not resp.ok or not resp.raw_json:
            return resp
        choices = resp.raw_json.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            return LocalLlmResponse(
                ok=False, raw_json=resp.raw_json, model=resp.model,
                status_code=resp.status_code, latency_ms=resp.latency_ms,
                error="Local LLM response missing choices[0]",
            )
        msg = choices[0].get("message")
        content = msg.get("content", "") if isinstance(msg, dict) else choices[0].get("text", "")
        return LocalLlmResponse(
            ok=True, content=str(content or ""), raw_json=resp.raw_json,
            model=str(resp.raw_json.get("model") or payload["model"]),
            status_code=resp.status_code, latency_ms=resp.latency_ms,
        )


__all__ = [
    "DEFAULT_LLM_BASE_URL", "DEFAULT_LLM_MAX_TOKENS", "DEFAULT_LLM_MODEL",
    "DEFAULT_LLM_TEMPERATURE", "DEFAULT_LLM_TIMEOUT", "LocalLlmClient",
    "LocalLlmConfig", "LocalLlmResponse", "MAX_LLM_RESPONSE_BYTES", "resolve_llm_config",
]

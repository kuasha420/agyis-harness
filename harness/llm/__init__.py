# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Pure-stdlib OpenAI-compatible Local-LLM client and trajectory rubric scorer.

Supports local inference servers (Ollama, llama.cpp, vLLM, LM Studio) with
loopback proxy bypass, bounded response reads, and graceful offline fallbacks.
"""

from __future__ import annotations

from harness.llm.client import (
    DEFAULT_LLM_BASE_URL,
    DEFAULT_LLM_MAX_TOKENS,
    DEFAULT_LLM_MODEL,
    DEFAULT_LLM_TEMPERATURE,
    DEFAULT_LLM_TIMEOUT,
    MAX_LLM_RESPONSE_BYTES,
    LocalLlmClient,
    LocalLlmConfig,
    LocalLlmResponse,
    resolve_llm_config,
)
from harness.llm.scorer import (
    MAX_DIGEST_BYTES,
    RUBRIC_DIMENSIONS,
    build_trajectory_digest,
    execute_cmd_audit_score,
    score_transcript,
)

__all__ = [
    "DEFAULT_LLM_BASE_URL",
    "DEFAULT_LLM_MAX_TOKENS",
    "DEFAULT_LLM_MODEL",
    "DEFAULT_LLM_TEMPERATURE",
    "DEFAULT_LLM_TIMEOUT",
    "LocalLlmClient",
    "LocalLlmConfig",
    "LocalLlmResponse",
    "MAX_DIGEST_BYTES",
    "MAX_LLM_RESPONSE_BYTES",
    "RUBRIC_DIMENSIONS",
    "build_trajectory_digest",
    "execute_cmd_audit_score",
    "resolve_llm_config",
    "score_transcript",
]

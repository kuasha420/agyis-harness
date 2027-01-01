# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Pure-stdlib canonical model alias normalization and requested-vs-effective comparison (#199)."""

from __future__ import annotations

import re
from typing import Any, Dict

_SEPARATOR_RE = re.compile(r"[\s_()]+")
_MULTI_HYPHEN_RE = re.compile(r"-+")
_GEMINI_FAMILY_RE = re.compile(
    r"^gemini-(?:4-)?(neon|helium|hydrogen|carbon)(?:-(low|medium|high|xhigh))?$"
)
_ORCHESTRATOR_RE = re.compile(r"^orchestrator-(neon|carbon)(?:-(?:low|medium|high|xhigh))?$")
_WILDCARD_MODELS = frozenset({"inherit", "auto", "default"})
_VALID_EFFORTS = frozenset({"low", "medium", "high", "xhigh"})


def resolve_cli_model_arg(model: str, effort: str = "") -> str:
    """Map canonical/display model names to `agy --model` CLI-accepted IDs (#201).

    In particular, `agy` stream-json reports `gemini-4-helium` as effective model
    while `agy models` only accepts `gemini-helium-{low,medium,high,xhigh}` (no `-4-`).
    """
    raw = str(model or "").strip()
    if not raw:
        return ""
    stripped = raw[len("models/"):].strip() if raw.lower().startswith("models/") else raw
    if not stripped:
        return ""
    slug = _MULTI_HYPHEN_RE.sub("-", _SEPARATOR_RE.sub("-", stripped.lower())).strip("-")
    if not slug or slug in _WILDCARD_MODELS:
        return stripped
    eff = str(effort or "").strip().lower()
    if eff not in _VALID_EFFORTS:
        eff = ""
    if m := _GEMINI_FAMILY_RE.match(slug):
        family, suffix = m.group(1), m.group(2)
        if family == "helium":
            chosen_eff = suffix or eff or "medium"
            return f"gemini-helium-{chosen_eff}"
        if suffix:
            chosen_eff = "high" if (family == "carbon" and suffix == "xhigh") else suffix
            return f"gemini-4-{family}-{chosen_eff}"
        if eff:
            chosen_eff = "high" if (family == "carbon" and eff == "xhigh") else eff
            return f"gemini-4-{family}-{chosen_eff}"
        return f"gemini-4-{family}"
    if m := _ORCHESTRATOR_RE.match(slug):
        return "gemini-pro-orchestrator-neon" if m.group(1) == "neon" else "gemini-pro-orchestrator"
    return stripped


def canonicalize_model_id(raw: str) -> str:
    """Normalize display labels and hyphenated variants to canonical model family IDs.

    Examples:
        "Gemini Neon (High)" -> "gemini-4-neon"
        "models/gemini-4-neon" -> "gemini-4-neon"
        "gemini-neon-high"   -> "gemini-4-neon"
        "gemini-neon"        -> "gemini-4-neon"
        "gemini-4-neon"      -> "gemini-4-neon"
        "Orchestrator (Neon)" -> "orchestrator-neon"
        "gemini-2.5-pro"     -> "gemini-2.5-pro"
    """
    text = str(raw or "").strip().lower()
    if text.startswith("models/"):
        text = text[len("models/"):].strip()
    if not text:
        return ""
    slug = _MULTI_HYPHEN_RE.sub("-", _SEPARATOR_RE.sub("-", text)).strip("-")
    if not slug:
        return ""
    if m := _GEMINI_FAMILY_RE.match(slug):
        return f"gemini-4-{m.group(1)}"
    if m := _ORCHESTRATOR_RE.match(slug):
        return f"orchestrator-{m.group(1)}"
    return slug


def compare_requested_vs_effective(requested: str, effective: str) -> Dict[str, Any]:
    """Compare requested vs. runtime-effective model IDs using canonical family normalization.

    Returns `{mismatch, requested_canonical, effective_canonical, reason}`.
    Empty requested or effective strings do not trigger a mismatch.
    """
    req_c = canonicalize_model_id(requested)
    eff_c = canonicalize_model_id(effective)
    if not req_c or not eff_c or req_c in _WILDCARD_MODELS or req_c == eff_c:
        return {
            "mismatch": False,
            "requested_canonical": req_c,
            "effective_canonical": eff_c,
            "reason": "",
        }
    return {
        "mismatch": True,
        "requested_canonical": req_c,
        "effective_canonical": eff_c,
        "reason": f"requested {req_c} but runtime reported {eff_c}",
    }

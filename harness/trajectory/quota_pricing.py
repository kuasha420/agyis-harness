# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Empirical Antigravity Quota Pricing & Estimator Calibration (pure stdlib).

Encodes verified billing weights per 1M tokens and tier dollar buckets from
empirical live quota probes (`agy usage --json` vs raw `gen_metadata`).
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from typing import Any, Dict, Iterable, List, Optional, Tuple


@dataclass(frozen=True)
class ModelPricing:
    """Per-1M-token effective Antigravity billing weights."""

    family: str
    pool: str  # "gemini" or "3p"
    input_per_m: float
    cache_read_per_m: float
    output_per_m: float
    thinking_per_m: float
    cache_write_per_m: float = 0.0
    cache_write_fraction: float = 0.0
    surcharge_flag: Optional[str] = None
    expected_est_ratio_range: Tuple[float, float] = (1.33, 1.41)


@dataclass(frozen=True)
class QuotaTierSpec:
    """Full-spectrum Antigravity account quota tier specification."""

    key: str
    label: str
    basis: str  # "measured", "inferred", or "unbenchmarked"
    monthly_price_label: str
    refresh_cadence: str
    gemini_5h_usd: float
    gemini_weekly_usd: float
    third_party_5h_usd: float
    third_party_weekly_usd: float
    third_party_5h_range_usd: Optional[Tuple[float, float]] = None
    notes: str = ""


GEMINI_HYDROGEN_PRICING = ModelPricing(
    family="gemini-4-hydrogen",
    pool="gemini",
    input_per_m=1.50,
    cache_read_per_m=0.075,
    output_per_m=7.50,
    thinking_per_m=7.50,
)
GEMINI_HELIUM_PRICING = ModelPricing(
    family="gemini-helium",
    pool="gemini",
    input_per_m=1.50,
    cache_read_per_m=0.075,
    output_per_m=7.50,
    thinking_per_m=7.50,
)
GEMINI_NEON_PRICING = ModelPricing(
    family="gemini-4-neon",
    pool="gemini",
    input_per_m=3.00,
    cache_read_per_m=0.15,
    output_per_m=15.00,
    thinking_per_m=15.00,
)
GEMINI_CARBON_PRICING = ModelPricing(
    family="gemini-4-carbon",
    pool="gemini",
    input_per_m=12.00,
    cache_read_per_m=0.60,
    output_per_m=60.00,
    thinking_per_m=60.00,
    surcharge_flag="CARBON_3X_SURCHARGE",
)
CLAUDE_SONNET_PRICING = ModelPricing(
    family="claude-sonnet-5-5",
    pool="3p",
    input_per_m=2.00,
    cache_read_per_m=0.10,
    output_per_m=10.00,
    thinking_per_m=10.00,
    cache_write_per_m=2.50,
    cache_write_fraction=0.91,
    expected_est_ratio_range=(0.82, 0.88),
)
CLAUDE_OPUS_PRICING = ModelPricing(
    family="claude-opus-5-5",
    pool="3p",
    input_per_m=4.00,
    cache_read_per_m=0.20,
    output_per_m=20.00,
    thinking_per_m=20.00,
    cache_write_per_m=5.00,
    cache_write_fraction=0.91,
    expected_est_ratio_range=(0.82, 0.88),
)

MODEL_PRICING_TABLE: Dict[str, ModelPricing] = {
    "gemini-4-hydrogen": GEMINI_HYDROGEN_PRICING,
    "gemini-helium": GEMINI_HELIUM_PRICING,
    "gemini-4-neon": GEMINI_NEON_PRICING,
    "orchestrator-neon": GEMINI_NEON_PRICING,
    "gemini-4-carbon": GEMINI_CARBON_PRICING,
    "claude-sonnet-5-5": CLAUDE_SONNET_PRICING,
    "claude-sonnet": CLAUDE_SONNET_PRICING,
    "claude-opus-5-5": CLAUDE_OPUS_PRICING,
    "claude-opus": CLAUDE_OPUS_PRICING,
}

TIER_DOLLAR_BUCKETS: Dict[str, Dict[str, float]] = {
    "starter_free_plus": {"gemini_5h": 0.0, "gemini_weekly": 0.0, "3p_5h": 0.0, "3p_weekly": 0.0},
    "pro_trial": {"gemini_5h": 15.00, "gemini_weekly": 60.00, "3p_5h": 0.0, "3p_weekly": 0.0},
    "paid_pro_gemini": {"5h": 30.00, "weekly": 120.00},
    "paid_pro_3p": {"5h": 2.50, "weekly": 5.00},
    "ultra_5x_gemini": {"5h": 150.00, "weekly": 600.00},
    "ultra_5x_3p": {"5h": 12.50, "weekly": 25.00},
    "ultra_20x_gemini": {"5h": 600.00, "weekly": 2400.00},
    "ultra_20x_3p": {"5h": 25.00, "weekly": 50.00},
}

QUOTA_TIER_CATALOG: Dict[str, QuotaTierSpec] = {
    "starter_free_plus": QuotaTierSpec(
        key="starter_free_plus",
        label="Antigravity Starter (Free / Plus)",
        basis="unbenchmarked",
        monthly_price_label="$0 / $4.99",
        refresh_cadence="Weekly only",
        gemini_5h_usd=0.0,
        gemini_weekly_usd=0.0,
        third_party_5h_usd=0.0,
        third_party_weekly_usd=0.0,
        notes="Weekly refresh, no 5h rolling window, Helium/Hydrogen only; not live-probed.",
    ),
    "pro_trial": QuotaTierSpec(
        key="pro_trial",
        label="Google AI Pro Trial",
        basis="measured",
        monthly_price_label="$0 promo",
        refresh_cadence="5h + Weekly",
        gemini_5h_usd=15.00,
        gemini_weekly_usd=60.00,
        third_party_5h_usd=0.0,
        third_party_weekly_usd=0.0,
        notes="Measured 2026-12-17 across 7 Hydrogen arms; no 3P partner models.",
    ),
    "paid_pro": QuotaTierSpec(
        key="paid_pro",
        label="Paid Google AI Pro (1x)",
        basis="measured",
        monthly_price_label="$19.99",
        refresh_cadence="5h + Weekly",
        gemini_5h_usd=30.00,
        gemini_weekly_usd=120.00,
        third_party_5h_usd=2.50,
        third_party_weekly_usd=5.00,
        notes="Measured 2026-12-20 across 10 multi-model arms; 12x (5h) / 24x (wk) Gemini:3P ratio.",
    ),
    "ultra_5x": QuotaTierSpec(
        key="ultra_5x",
        label="Google AI Ultra 5x",
        basis="inferred",
        monthly_price_label="$99.99",
        refresh_cadence="5h + Weekly",
        gemini_5h_usd=150.00,
        gemini_weekly_usd=600.00,
        third_party_5h_usd=12.50,
        third_party_weekly_usd=25.00,
        third_party_5h_range_usd=(6.25, 12.50),
        notes="Inferred 5x Paid Pro Gemini ($150/$600); 3P inferred $6.25-$12.50 5h ($12.50-$25.00 wk).",
    ),
    "ultra_20x": QuotaTierSpec(
        key="ultra_20x",
        label="Google AI Ultra 20x",
        basis="measured",
        monthly_price_label="$199.99",
        refresh_cadence="5h + Weekly",
        gemini_5h_usd=600.00,
        gemini_weekly_usd=2400.00,
        third_party_5h_usd=25.00,
        third_party_weekly_usd=50.00,
        notes="Measured 2026-12-24 across 13 arms; asymmetric 20x Gemini / 10x 3P scaling (24x 5h / 48x wk ratio).",
    ),
}

_TIER_ALIASES: Dict[str, str] = {
    "starter": "starter_free_plus",
    "free": "starter_free_plus",
    "plus": "starter_free_plus",
    "starter-free-plus": "starter_free_plus",
    "trial": "pro_trial",
    "pro-trial": "pro_trial",
    "pro": "paid_pro",
    "paid-pro": "paid_pro",
    "1x": "paid_pro",
    "ultra-5x": "ultra_5x",
    "5x": "ultra_5x",
    "ultra": "ultra_20x",
    "ultra-20x": "ultra_20x",
    "20x": "ultra_20x",
}

DEFAULT_QUOTA_TIER_ENV: str = "AGYIS_QUOTA_TIER"
PAID_PRO_GEMINI_5H_USD: float = TIER_DOLLAR_BUCKETS["paid_pro_gemini"]["5h"]
PAID_PRO_3P_5H_USD: float = TIER_DOLLAR_BUCKETS["paid_pro_3p"]["5h"]
ULTRA_5X_GEMINI_5H_USD: float = TIER_DOLLAR_BUCKETS["ultra_5x_gemini"]["5h"]
ULTRA_5X_3P_5H_USD: float = TIER_DOLLAR_BUCKETS["ultra_5x_3p"]["5h"]
ULTRA_20X_GEMINI_5H_USD: float = TIER_DOLLAR_BUCKETS["ultra_20x_gemini"]["5h"]
ULTRA_20X_3P_5H_USD: float = TIER_DOLLAR_BUCKETS["ultra_20x_3p"]["5h"]
CARBON_SURCHARGE_FLAG: str = "CARBON_3X_SURCHARGE"


def resolve_quota_tier(tier: Optional[str] = None) -> QuotaTierSpec:
    """Resolves a quota tier key (or `AGYIS_QUOTA_TIER` env var), defaulting to Paid Pro."""
    raw = tier if tier is not None else os.environ.get(DEFAULT_QUOTA_TIER_ENV, "paid_pro")
    norm = str(raw or "").strip().lower().replace("_", "-").replace(" ", "-")
    key = _TIER_ALIASES.get(norm, norm.replace("-", "_"))
    return QUOTA_TIER_CATALOG.get(key, QUOTA_TIER_CATALOG["paid_pro"])


def resolve_model_pricing(model_name: str) -> ModelPricing:
    """Maps a model slug or display name to its empirical Antigravity pricing entry.

    Note: Antigravity records the actual invoked model per call in `gen_metadata`
    (e.g., `Orchestrator (Carbon)` emits `gemini-4-neon` on direct read-only turns
    and `gemini-4-carbon` only when Carbon executes), so per-call billing stays exact.
    """
    norm = str(model_name or "").strip().lower().replace("_", "-").replace(" ", "-")
    if not norm:
        return GEMINI_HYDROGEN_PRICING
    if norm in MODEL_PRICING_TABLE:
        return MODEL_PRICING_TABLE[norm]
    if "carbon" in norm:
        return GEMINI_CARBON_PRICING
    if "opus" in norm:
        return CLAUDE_OPUS_PRICING
    if "sonnet" in norm:
        return CLAUDE_SONNET_PRICING
    if "neon" in norm:
        return GEMINI_NEON_PRICING
    if "helium" in norm:
        return GEMINI_HELIUM_PRICING
    if "hydrogen" in norm:
        return GEMINI_HYDROGEN_PRICING
    return GEMINI_HYDROGEN_PRICING


def estimate_call_cost_usd(
    model_name: str,
    input_uncached: int,
    cache_read: int,
    output: int,
    thinking: int = 0,
) -> float:
    """Estimates effective Antigravity dollar quota burn for one model call."""
    pricing = resolve_model_pricing(model_name)
    inp = max(0, int(input_uncached or 0))
    cache = max(0, int(cache_read or 0))
    out = max(0, int(output or 0))
    think = max(0, int(thinking or 0))

    if pricing.cache_write_fraction > 0.0 and pricing.cache_write_per_m > 0.0:
        cw_tokens = inp * pricing.cache_write_fraction
        tail_tokens = inp - cw_tokens
        in_cost = (cw_tokens * pricing.cache_write_per_m + tail_tokens * pricing.input_per_m) / 1_000_000.0
    else:
        in_cost = (inp * pricing.input_per_m) / 1_000_000.0

    cache_cost = (cache * pricing.cache_read_per_m) / 1_000_000.0
    out_cost = (out * pricing.output_per_m) / 1_000_000.0
    think_cost = (think * pricing.thinking_per_m) / 1_000_000.0
    return in_cost + cache_cost + out_cost + think_cost


def compute_est_to_actual_ratio(estimated_tokens: int, actual_prompt_tokens: int) -> Optional[float]:
    """Returns `estimated_tokens / actual_prompt_tokens` rounded to 3 decimals when both > 0."""
    est = int(estimated_tokens or 0)
    act = int(actual_prompt_tokens or 0)
    if est <= 0 or act <= 0:
        return None
    return round(est / act, 3)


def compute_paid_pro_5h_pct(gemini_cost_usd: float, third_party_cost_usd: float) -> Dict[str, float]:
    """Computes Paid Google AI Pro 5-hour quota bucket utilization percentages."""
    gem_pct = (max(0.0, float(gemini_cost_usd)) / PAID_PRO_GEMINI_5H_USD) * 100.0
    tp_pct = (max(0.0, float(third_party_cost_usd)) / PAID_PRO_3P_5H_USD) * 100.0
    return {
        "gemini": round(gem_pct, 3),
        "3p": round(tp_pct, 3),
        "max_pool_pct": round(max(gem_pct, tp_pct), 3),
    }


def compute_tier_5h_pct(
    gemini_cost_usd: float,
    third_party_cost_usd: float,
    tier: Optional[str] = None,
) -> Dict[str, Any]:
    """Computes 5-hour quota bucket utilization percentages for any Antigravity account tier."""
    spec = resolve_quota_tier(tier)
    gem_usd = max(0.0, float(gemini_cost_usd))
    tp_usd = max(0.0, float(third_party_cost_usd))
    gem_pct = (gem_usd / spec.gemini_5h_usd) * 100.0 if spec.gemini_5h_usd > 0.0 else 0.0
    tp_pct = (tp_usd / spec.third_party_5h_usd) * 100.0 if spec.third_party_5h_usd > 0.0 else 0.0
    return {
        "tier": spec.key,
        "label": spec.label,
        "basis": spec.basis,
        "gemini": round(gem_pct, 3),
        "3p": round(tp_pct, 3),
        "max_pool_pct": round(max(gem_pct, tp_pct), 3),
        "gemini_5h_usd": spec.gemini_5h_usd,
        "3p_5h_usd": spec.third_party_5h_usd,
    }


def build_pricing_reference(tier: Optional[str] = None) -> Dict[str, Any]:
    """Builds the structured empirical pricing & full 5-tier quota reference payload for Cockpit/HUD."""
    active = resolve_quota_tier(tier)
    models = [
        resolve_model_pricing(m)
        for m in (
            "gemini-helium",
            "gemini-4-hydrogen",
            "gemini-4-neon",
            "gemini-4-carbon",
            "claude-sonnet-5-5",
            "claude-opus-5-5",
        )
    ]
    return {
        "active_tier": active.key,
        "paid_pro_gemini_5h_usd": PAID_PRO_GEMINI_5H_USD,
        "paid_pro_3p_5h_usd": PAID_PRO_3P_5H_USD,
        "ultra_5x_gemini_5h_usd": ULTRA_5X_GEMINI_5H_USD,
        "ultra_5x_3p_5h_usd": ULTRA_5X_3P_5H_USD,
        "ultra_20x_gemini_5h_usd": ULTRA_20X_GEMINI_5H_USD,
        "ultra_20x_3p_5h_usd": ULTRA_20X_3P_5H_USD,
        "carbon_surcharge_flag": CARBON_SURCHARGE_FLAG,
        "tiers": [
            {
                "key": t.key,
                "label": t.label,
                "basis": t.basis,
                "monthly_price_label": t.monthly_price_label,
                "refresh_cadence": t.refresh_cadence,
                "gemini_5h_usd": t.gemini_5h_usd,
                "gemini_weekly_usd": t.gemini_weekly_usd,
                "third_party_5h_usd": t.third_party_5h_usd,
                "third_party_weekly_usd": t.third_party_weekly_usd,
            }
            for t in QUOTA_TIER_CATALOG.values()
        ],
        "models": [
            {
                "family": m.family,
                "pool": m.pool,
                "input_per_m": m.input_per_m,
                "cache_read_per_m": m.cache_read_per_m,
                "output_per_m": m.output_per_m,
                "surcharge_flag": m.surcharge_flag,
            }
            for m in models
        ],
    }


def summarize_fleet_quota_burn(
    agents: Iterable[Dict[str, Any]],
    *,
    tier: Optional[str] = None,
) -> Dict[str, Any]:
    """Aggregates cost-weighted dollar burn, pool split, and calibration flags across agents."""
    gemini_usd = 0.0
    tp_usd = 0.0
    est_sum = 0
    act_sum = 0
    carbon_detected = False
    flags: List[str] = []

    for agent in agents:
        gemini_usd += float(agent.get("gemini_cost_usd") or 0.0)
        tp_usd += float(agent.get("third_party_cost_usd") or 0.0)
        est_sum += int(agent.get("estimated_tokens_sum") or 0)
        act_sum += int(agent.get("estimated_actual_prompt_sum") or 0)
        if CARBON_SURCHARGE_FLAG in (agent.get("flags") or ()):
            carbon_detected = True

    if carbon_detected:
        flags.append(CARBON_SURCHARGE_FLAG)

    total_usd = gemini_usd + tp_usd
    return {
        "estimated_cost_usd": round(total_usd, 6),
        "gemini_cost_usd": round(gemini_usd, 6),
        "third_party_cost_usd": round(tp_usd, 6),
        "est_paid_pro_5h_pct": compute_paid_pro_5h_pct(gemini_usd, tp_usd),
        "est_tier_5h_pct": compute_tier_5h_pct(gemini_usd, tp_usd, tier=tier),
        "est_ultra_20x_5h_pct": compute_tier_5h_pct(gemini_usd, tp_usd, tier="ultra_20x"),
        "est_to_actual_ratio": compute_est_to_actual_ratio(est_sum, act_sum),
        "estimated_tokens_sum": est_sum,
        "estimated_actual_prompt_sum": act_sum,
        "carbon_3x_surcharge_detected": carbon_detected,
        "flags": flags,
    }


__all__ = [
    "CARBON_SURCHARGE_FLAG",
    "DEFAULT_QUOTA_TIER_ENV",
    "MODEL_PRICING_TABLE",
    "ModelPricing",
    "PAID_PRO_3P_5H_USD",
    "PAID_PRO_GEMINI_5H_USD",
    "QUOTA_TIER_CATALOG",
    "QuotaTierSpec",
    "TIER_DOLLAR_BUCKETS",
    "ULTRA_20X_3P_5H_USD",
    "ULTRA_20X_GEMINI_5H_USD",
    "ULTRA_5X_3P_5H_USD",
    "ULTRA_5X_GEMINI_5H_USD",
    "build_pricing_reference",
    "compute_est_to_actual_ratio",
    "compute_paid_pro_5h_pct",
    "compute_tier_5h_pct",
    "estimate_call_cost_usd",
    "resolve_model_pricing",
    "resolve_quota_tier",
    "summarize_fleet_quota_burn",
]

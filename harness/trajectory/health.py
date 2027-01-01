# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Canonical context window calibration, health grading, and breakdown models (ADR-035).
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any, Dict, Optional, Tuple

CONTEXT_WINDOW_TOKENS: int = 256_000
DEFAULT_CONTEXT_WINDOW_TOKENS: int = CONTEXT_WINDOW_TOKENS
PLANNER_RESPONSE_STEP_TYPE: int = 15
CHECKPOINT_STEP_TYPE: int = 23
CHECKPOINT_STEP_TYPES: frozenset[int] = frozenset({23})

AMBER_THRESHOLD: int = 180_000
RED_THRESHOLD: int = 230_000
COMPACTION_THRESHOLD: int = RED_THRESHOLD

SUBAGENT_ELEVATED_PCT: float = 0.65
SUBAGENT_HIGH_PCT: float = 0.80
SOFT_CHECKPOINT_STEP_ADVISORY: int = 80

MAX_SAFE_BURN_RATE_PER_MIN: float = 2000.0
CRITICAL_BURN_RATE_PER_MIN: float = 4000.0

ROLE_FLIGHT_DIRECTOR: str = "flight_director"
ROLE_SWARM_ORCHESTRATOR: str = "swarm_orchestrator"
ROLE_DEEP_EXECUTION: str = "deep_execution"
ROLE_FORENSIC_AUDITOR: str = "forensic_auditor"

_EXACT_ROLE_ALIASES: Dict[str, Tuple[str, ...]] = {
    ROLE_DEEP_EXECUTION: (
        ROLE_DEEP_EXECUTION, "agyis_builder", "agyis_custodian", "agyis_architect",
        "architect", "implementer", "master_implementer", "executioner", "builder",
        "custodian", "harness_custodian", "git_custodian", "harness_builder",
        "deep_coding", "deep_coder", "deepcoder", "coder", "execution", "fixer", "worker",
        "monolithic_swe_pairing", "monolithic", "monolith", "swe_pairing", "pairing", "swe",
    ),
    ROLE_FORENSIC_AUDITOR: (
        ROLE_FORENSIC_AUDITOR, "agyis_reviewer", "agyis_auditor", "agyis_investigator",
        "reviewer", "harness_reviewer", "harness_auditor", "investigator", "detective",
        "forensic", "verifier", "auditor", "hammer", "forensics", "inspector",
        "challenger", "explorer", "research", "researcher",
        "regent", "regent_governor", "agyis_regent",
    ),
    ROLE_SWARM_ORCHESTRATOR: (
        ROLE_SWARM_ORCHESTRATOR, "orchestrator", "swarm", "mesh_coordinator", "mesh",
    ),
    ROLE_FLIGHT_DIRECTOR: (
        ROLE_FLIGHT_DIRECTOR, "agyis_coordinator", "agyis_planner", "planner",
        "coordinator", "cockpit_director", "flight", "flight_lead", "director", "cockpit", "root",
    ),
}

_SUBSTRING_ROLE_TOKENS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    (
        ROLE_DEEP_EXECUTION,
        (
            "executioner", "builder", "custodian", "deep_execution", "deep_coding",
            "deepcoder", "monolith", "swe_pairing", "architect",
            "_fixer", "fixer_", "fixer-", "fix_", "_worker",
        ),
    ),
    (
        ROLE_FORENSIC_AUDITOR,
        (
            "hammer", "auditor", "audit-", "audit_", "forensic", "reviewer",
            "investigator", "detective", "verifier",
            "challenger", "explorer", "research", "researcher",
            "regent_governor", "agyis_regent",
        ),
    ),
    (ROLE_SWARM_ORCHESTRATOR, ("orchestrator", "swarm")),
    (ROLE_FLIGHT_DIRECTOR, ("flight_director", "flight_lead", "cockpit", "planner")),
)


def normalize_role_str(val: Optional[str]) -> Optional[str]:
    """Normalizes a free-form role, agent name, or path into one of the four canonical roles."""
    if not val or not isinstance(val, str):
        return None
    norm = val.strip().lower().replace("-", "_")
    for role, aliases in _EXACT_ROLE_ALIASES.items():
        if norm in aliases:
            return role
    for role, needles in _SUBSTRING_ROLE_TOKENS:
        if any(needle in norm for needle in needles):
            return role
    return None


@dataclass(frozen=True)
class SubagentContextStatus:
    """Typed context pressure evaluation for an active subagent conversation."""

    conversation_id: str
    role: str
    step_count: int
    token_count: int
    health_zone: str  # "HEALTHY" | "AMBER" | "RED_ALERT"
    recommendation: str  # "REUSE" | "COMPACT_SOON" | "HANDOFF_OR_COMPACT"
    latency_ms: float
    parent_conversation_id: Optional[str] = None
    max_context_tokens: int = DEFAULT_CONTEXT_WINDOW_TOKENS
    checkpoint_step_count: int = 0
    is_provisional: bool = False
    transcript_path: str = ""
    last_updated: Optional[str] = None
    safety_retry_streak: int = 0
    safety_warning: bool = False


@dataclass(frozen=True)
class TokenBreakdown:
    """Honest per-checkpoint context breakdown: measured buckets + explicit unattributed gap."""

    user: int = 0
    model: int = 0
    thought: int = 0
    tool: int = 0
    tool_defs: int = 0
    checkpoint: int = 0
    system: int = 0
    unattributed: int = 0

    def to_dict(self) -> Dict[str, int]:
        """Serializes breakdown to canonical dict keeping legacy sum invariant."""
        return {
            "user": self.user,
            "model": self.model,
            "thought": self.thought,
            "tool": self.tool,
            "tool_defs": self.tool_defs,
            "checkpoint": self.checkpoint,
            "system": self.system,
            "system_prompt": self.system,
            "unattributed": self.unattributed,
        }


_NON_CHECKPOINT_STEP_TYPES = frozenset({
    "GENERIC", "TOOL_CALL", "RUN_COMMAND", "VIEW_FILE", "CODE_ACTION",
    "GREP_SEARCH", "FIND_FILES", "PLANNER_RESPONSE", "MODEL_OUTPUT",
    "REPLACE_FILE_CONTENT", "WRITE_FILE", "SEND_MESSAGE", "INVOKE_SUBAGENT",
})


def is_checkpoint_step(step_type: object) -> bool:
    """Returns True if step_type denotes a compaction checkpoint (23 live)."""
    try:
        return int(step_type) in CHECKPOINT_STEP_TYPES  # type: ignore[arg-type]
    except (ValueError, TypeError):
        return False


def is_transcript_checkpoint_step(step: Any) -> bool:
    """Returns True only for genuine compaction CHECKPOINT transcript entries."""
    if not isinstance(step, dict):
        return False
    raw_type = str(step.get("type") or step.get("stepType") or "").strip().upper()
    if raw_type.startswith("CORTEX_STEP_TYPE_"):
        raw_type = raw_type[len("CORTEX_STEP_TYPE_"):]
    inner = step.get("step") if isinstance(step.get("step"), dict) else {}
    step_case = str(step.get("case") or inner.get("case") or "").strip().lower()
    if (
        raw_type == "CHECKPOINT"
        or step_case == "checkpoint"
        or step.get("checkpoint") is not None
        or step.get("sessionSummary") is not None
        or step.get("userIntent") is not None
    ):
        return True
    if (
        raw_type in _NON_CHECKPOINT_STEP_TYPES
        or step.get("tool_calls")
        or step.get("toolCalls")
        or step.get("runCommand") is not None
        or step.get("viewFile") is not None
        or step.get("codeAction") is not None
        or step.get("invokeSubagent") is not None
        or step.get("thinking")
    ):
        return False
    source = str(step.get("source") or "").strip().lower()
    role = str(step.get("role") or "").strip().lower()
    if source in ("model", "assistant") or role in ("model", "assistant"):
        return False
    content = str(step.get("content") or "")
    if "<CONTEXT_SUMMARY>" not in content:
        return False
    return (
        source in ("system", "system_sdk")
        or content.lstrip().startswith("<CONTEXT_SUMMARY>")
        or "RESUMING MY OWN TASK" in content
    )


MODEL_ID_PATTERN: re.Pattern[str] = re.compile(
    r"\b(gemini-(?:4-)?(?:neon|hydrogen|helium|argon|carbon|1m)(?:-[a-z0-9._-]+)?|"
    r"gemini-pro-(?:orchestrator|coordinator)(?:-[a-z0-9._-]+)?|"
    r"gemini-3\.8-flash(?:-[a-z0-9._-]+)?|"
    r"gemini-[234](?:\.\d+)?-(?:pro|flash|ultra)(?:-[a-z0-9._-]+)?|"
    r"claude-(?:sonnet|opus|haiku)-[0-9a-z._-]+|"
    r"claude-[0-9._-]+-(?:sonnet|opus|haiku)(?:-[a-z0-9._-]+)?|"
    r"gpt-oss-120b(?:-[a-z0-9._-]+)?|"
    r"gpt-[45](?:\.\d+)?(?:-[a-z0-9._-]+)?)\b",
    re.IGNORECASE,
)

MODEL_CONTEXT_WINDOW_RULES: Tuple[Tuple[int, Tuple[str, ...]], ...] = (
    (1_000_000, ("1m", "1000k", "1048576")),
    (80_000, ("gpt-oss-120b", "gpt oss 120b")),
    (
        160_000,
        (
            "claude-sonnet-4-6",
            "claude-sonnet-4.6",
            "claude sonnet 4.6",
            "claude-4-6-sonnet",
            "claude-4.6-sonnet",
        ),
    ),
    (
        840_000,
        (
            "claude-sonnet-5-5",
            "claude-sonnet-5.5",
            "claude sonnet 5.5",
            "claude-5-5-sonnet",
            "claude-5.5-sonnet",
            "claude-opus-5-5",
            "claude-opus-5.5",
            "claude opus 5.5",
            "claude-5-5-opus",
            "claude-5.5-opus",
        ),
    ),
    (
        512_000,
        (
            "512k",
            "gemini-4-hydrogen",
            "gemini-hydrogen",
            "gemini-4-helium",
            "gemini-helium",
            "gemini-4-neon",
            "gemini-neon",
            "gemini-4-argon",
            "gemini-argon",
            "gemini-4-carbon",
            "gemini-carbon",
            "gemini-4-pro",
            "gemini-4-flash",
            "gemini-4-ultra",
            "gemini 4 hydrogen",
            "gemini hydrogen",
            "gemini 4 helium",
            "gemini helium",
            "gemini 4 neon",
            "gemini neon",
            "gemini 4 argon",
            "gemini argon",
            "gemini 4 carbon",
            "gemini carbon",
            "gemini-pro-orchestrator",
            "gemini pro orchestrator",
            "gemini-pro-coordinator",
            "gemini pro coordinator",
            "orchestrator (",
            "gemini-3.8-flash-s",
            "gemini-3.8-flash-h",
            "gemini-3.8-flash-tiered",
            "gemini-3.8-flash-high",
            "gemini-3.8-flash-n",
            "gemini-3.8-flash-k",
            "gemini-3.8-flash-medium",
            "gemini-3.8-flash-low",
            "gemini 3.8 flash",
        ),
    ),
    (200_000, ("200k",)),
    (128_000, ("128k",)),
)


def infer_model_context_window(model_name: Optional[str]) -> int:
    """Infers model context capacity from model name when explicit metadata is absent."""
    if not model_name:
        return DEFAULT_CONTEXT_WINDOW_TOKENS
    lower = model_name.lower()
    for window_tokens, tags in MODEL_CONTEXT_WINDOW_RULES:
        if any(tag in lower for tag in tags):
            return window_tokens
    return DEFAULT_CONTEXT_WINDOW_TOKENS


def get_scaled_thresholds(max_context_tokens: Optional[int] = None) -> Tuple[int, int]:
    """Returns proportionally scaled (amber_threshold, red_threshold) for the active window."""
    if max_context_tokens is None or max_context_tokens <= 0 or max_context_tokens == CONTEXT_WINDOW_TOKENS:
        return AMBER_THRESHOLD, RED_THRESHOLD
    amber = int(round(max_context_tokens * AMBER_THRESHOLD / CONTEXT_WINDOW_TOKENS))
    red = int(round(max_context_tokens * RED_THRESHOLD / CONTEXT_WINDOW_TOKENS))
    return amber, red


def get_scaled_step_horizon(max_context_tokens: Optional[int] = None) -> int:
    """
    Returns model-window-scaled soft checkpoint step horizon:
      - None, <= 0, or 256k -> 80 (SOFT_CHECKPOINT_STEP_ADVISORY)
      - 512k -> 160
      - >= 1M (1,000,000 or 1,048,576+) -> 320
      - Other windows -> proportionally scaled and clamped to [40, 320].
    """
    if max_context_tokens is None or max_context_tokens <= 0 or max_context_tokens == CONTEXT_WINDOW_TOKENS:
        return SOFT_CHECKPOINT_STEP_ADVISORY
    if max_context_tokens >= 1_000_000:
        return 320
    if max_context_tokens == 512_000:
        return 160
    scaled = int(round(SOFT_CHECKPOINT_STEP_ADVISORY * (max_context_tokens / float(CONTEXT_WINDOW_TOKENS))))
    return max(40, min(320, scaled))


def extract_payload_context_window(payload: Optional[Dict[str, Any]]) -> Optional[int]:
    """Extracts explicit or model-inferred max_context_tokens from a hook payload, or None if absent."""
    if not isinstance(payload, dict):
        return None
    csm = payload.get("chatStartMetadata") if isinstance(payload.get("chatStartMetadata"), dict) else {}
    cwm = payload.get("contextWindowMetadata") or csm.get("contextWindowMetadata") or {}
    for container in (payload, cwm if isinstance(cwm, dict) else {}):
        for key in ("maxContextTokens", "max_context_tokens"):
            val = container.get(key)
            if isinstance(val, (int, float)) and not isinstance(val, bool) and int(val) > 0:
                return int(val)
            if isinstance(val, str) and val.strip().isdigit() and int(val.strip()) > 0:
                return int(val.strip())
    model_name = str(
        payload.get("model")
        or payload.get("modelName")
        or payload.get("model_name")
        or csm.get("model")
        or csm.get("modelName")
        or ""
    ).strip()
    if model_name:
        return infer_model_context_window(model_name)
    return None


def get_urgency_tier(
    tokens: int,
    threshold: Optional[int] = None,
    max_context_tokens: Optional[int] = None,
) -> str:
    """Classifies active conversation token count into SAFE, ELEVATED, or CRITICAL."""
    effective_max = max_context_tokens if (max_context_tokens and max_context_tokens > 0) else CONTEXT_WINDOW_TOKENS
    amber_t, red_t = get_scaled_thresholds(effective_max)
    if threshold is not None and threshold > 0:
        if max_context_tokens is not None and max_context_tokens > 0:
            red_t = min(red_t, threshold)
        else:
            red_t = threshold
    if tokens >= red_t:
        return "CRITICAL"
    if tokens >= amber_t:
        return "ELEVATED"
    return "SAFE"


def resolve_display_velocity_tier(
    tokens: int,
    max_context_tokens: int,
    raw_tier: str,
    mins_to_compaction: Optional[float] = None,
) -> str:
    """Clamps premature CRITICAL burn-rate display tier to ELEVATED below 25% fill unless compaction <= 5m."""
    tier = str(raw_tier or "SAFE").strip().upper()
    if (
        tier == "CRITICAL"
        and max_context_tokens > 0
        and (max(0, int(tokens)) / float(max_context_tokens)) < 0.25
        and (mins_to_compaction is None or mins_to_compaction > 5.0)
    ):
        return "ELEVATED"
    return tier


def classify_context_health(
    estimated_tokens: int,
    step_count: int,
    max_context_tokens: int = DEFAULT_CONTEXT_WINDOW_TOKENS,
) -> Tuple[str, str]:
    """
    Grades conversation health from active-checkpoint window percentage and scaled checkpoint step depth.
    Replaces fixed 40k/80k premature retirement cutoffs with model-scaled ratios and step horizons:
      - HEALTHY / REUSE: < 65% fill AND < scaled step horizon (256k->80, 512k->160, 1M->320)
      - AMBER / COMPACT_SOON: 65%..80% fill OR >= scaled step horizon
      - RED_ALERT / HANDOFF_OR_COMPACT: >= 80% fill
    """
    window = max(1, int(max_context_tokens or DEFAULT_CONTEXT_WINDOW_TOKENS))
    ratio = max(0, int(estimated_tokens)) / float(window)
    horizon = get_scaled_step_horizon(window)
    if ratio >= SUBAGENT_HIGH_PCT:
        return "RED_ALERT", "HANDOFF_OR_COMPACT"
    if ratio >= SUBAGENT_ELEVATED_PCT or step_count >= horizon:
        return "AMBER", "COMPACT_SOON"
    return "HEALTHY", "REUSE"


@dataclass
class TrajectoryMetrics:
    """Unified SSOT state snapshot returned by DB + transcript readers."""

    conversation_id: str
    tokens: int = 0
    raw_estimated_tokens: int = 0
    is_provisional: bool = False
    cache_read_tokens: int = 0
    max_context_tokens: int = DEFAULT_CONTEXT_WINDOW_TOKENS
    has_explicit_max_context: bool = False
    total_steps: int = 0
    checkpoint_steps: int = 0
    checkpoint_invocations: int = 0
    checkpoint_index: int = 0
    checkpoint_start_idx: int = 0
    checkpoint_count: int = 0
    compaction_summary: str = ""
    turn0_prompt: str = ""
    latest_user_prompt: str = ""
    model_name: str = ""
    burn_rate_tokens_per_min: float = 0.0
    mins_to_compaction: Optional[float] = None
    velocity_tier: str = "SAFE"
    sample_count: int = 0
    amber_threshold: int = AMBER_THRESHOLD
    red_threshold: int = RED_THRESHOLD
    compaction_threshold: int = COMPACTION_THRESHOLD
    recent_tools: Tuple[Tuple[str, str], ...] = ()
    extras: Dict[str, int] = field(default_factory=dict)

# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Frozen dataclass models for .agyis/policy.toml (v2.3.0 / schema v3, backward-compatible with v1 and v2)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, Tuple

POLICY_SCHEMA_VERSION = 3
SUPPORTED_POLICY_SCHEMA_VERSIONS = frozenset({1, 2, 3})
VALID_MCP_PRUNER_PROFILES = frozenset({"lossless", "compact", "off"})
VALID_FLEET_DISPATCH_MODES = frozenset({"auto", "visible", "headless"})
VALID_REGENT_AUTONOMY_MODES = frozenset({"advisory", "armed", "disarmed"})
VALID_VERIFICATION_PROFILES = frozenset({"external", "dev", "strict"})


class PolicyValidationError(ValueError):
    """Raised when a policy TOML file fails schema, type, or range validation."""


@dataclass(frozen=True)
class McpPrunerPolicy:
    """Configuration for MCP response pruning and spill recovery."""

    enabled: bool = True
    profile: str = "lossless"
    spill_recovery: bool = True
    max_inline_refs: int = 50
    max_schema_tokens: int = 32000
    allow_servers: Tuple[str, ...] = ()
    deny_servers: Tuple[str, ...] = ()
    allow_tools: Tuple[str, ...] = ()
    deny_tools: Tuple[str, ...] = ()


@dataclass(frozen=True)
class RePolicy:
    """Configuration for reverse-engineering limits, vaulting, and cadence."""

    large_binary_mb: int = 10
    default_scan_limit: int = 50
    max_scan_limit: int = 500
    max_read_bytes: int = 4096
    auto_approve_readonly: bool = True
    vault_immutable: bool = True
    hydrate_top_n: int = 30
    materialize_every_steps: int = 50
    materialize_ctx_pct: int = 60
    auto_load_dirtyroom_env: bool = True


@dataclass(frozen=True)
class PostInvocationPolicy:
    """Configuration for bounded active PostInvocation guardrails (Q8 default)."""

    enabled: bool = True
    max_force_continue_per_turn: int = 2
    block_dirtyroom_leak_in_specs: bool = True
    safety_one_strike_recovery: bool = True
    max_send_message_bytes: int = 4096
    re_materialize_cadence: bool = True


@dataclass(frozen=True)
class ReadCompactorPolicy:
    """Configuration for PostToolUse read-dedup, diff-stubbing, and AST folding (v2.2 D2)."""

    enabled: bool = True
    dedup_enabled: bool = True
    diff_stub_max_ratio: float = 0.40
    ast_fold_threshold_chars: int = 16384
    max_snapshot_files: int = 32
    max_snapshot_bytes: int = 2097152


@dataclass(frozen=True)
class EditGuardPolicy:
    """Configuration for zero-token-on-pass syntax guard and fuzzy edit recovery (v2.2)."""

    enabled: bool = True
    syntax_check_on_pass: bool = True
    fuzzy_recovery_on_mismatch: bool = True


@dataclass(frozen=True)
class SubagentsPolicy:
    """Configuration for subagent concurrency, liveness, coalescing, and model routing."""

    max_parallel_workers: int = 4
    stale_threshold_seconds: int = 300
    dead_threshold_seconds: int = 1800
    auto_route_models: bool = True
    default_worker_model: str = "Gemini Helium (Medium)"
    verifier_model: str = "Gemini Neon (High)"
    coalesce_burst_seconds: int = 30
    require_disjoint_ownership: bool = True


@dataclass(frozen=True)
class FleetPolicy:
    """Configuration for Ring 3 local 3-device fleet dispatch and quota gating (v2.2 D6-D8)."""

    manifest_path: str = "~/.config/agyis/fleet.json"
    default_dispatch_mode: str = "auto"
    quota_soft_warn_pct: float = 20.0
    quota_hard_floor_pct: float = 5.0
    third_party_soft_warn_pct: float = 35.0
    third_party_hard_floor_pct: float = 15.0
    keepawake_default_minutes: int = 120


@dataclass(frozen=True)
class CloudPolicy:
    """Configuration for Ring 4 dual-surface cloud remote agents and cleanroom gating (v2.2 D10-D12)."""

    hard_block_dirtyroom: bool = True
    bootstrap_agyis_cli: bool = True
    programmatic_agent: str = "antigravity-preview-09-2026"
    default_max_total_tokens: int = 150000
    require_local_gate2_merge: bool = True


@dataclass(frozen=True)
class LocalLlmPolicy:
    """Configuration for optional local OpenAI-compatible, LiteRT, or opt-in Gemini API Gemma scorer."""

    enabled: bool = False
    base_url: str = "http://127.0.0.1:11434/v1"
    model: str = "gemma4:26b"
    api_key_env: str = "AGYIS_LOCAL_LLM_API_KEY"
    timeout_seconds: float = 30.0
    max_tokens: int = 1024
    temperature: float = 0.1
    litert_model_path: str = ""
    gemini_api_model: str = "gemma-4-26b-a4b-it"


@dataclass(frozen=True)
class RegentJsonMetricProbe:
    """Declarative JSON metric probe confined within the workspace root (ADR-037)."""

    name: str
    path: str
    key_path: str
    cap: float = 0.0
    warn_pct: float = 80.0


@dataclass(frozen=True)
class RegentProcessWatchProbe:
    """Declarative process watchlist probe evaluated against structured proc rows (ADR-037)."""

    name: str
    pattern: str
    max_instances: int = 1
    require_children: bool = False
    protect_pids: Tuple[int, ...] = ()


@dataclass(frozen=True)
class RegentProbesPolicy:
    """Declarative probe suite configuration under [regent.probes] (ADR-037)."""

    mount_paths: Tuple[str, ...] = ()
    check_netns: bool = False
    allow_custom_command: bool = False
    json_metrics: Tuple[RegentJsonMetricProbe, ...] = ()
    process_watchlist: Tuple[RegentProcessWatchProbe, ...] = ()


@dataclass(frozen=True)
class RegentPolicy:
    """Configuration for the Conversation-Level Regent Governor (ADR-037)."""

    enabled: bool = True
    default_autonomy: str = "advisory"
    infer_goal_autonomy: bool = True
    min_interval_seconds: int = 180
    max_interval_seconds: int = 600
    max_steers_per_hour: int = 4
    max_steers_per_session: int = 12
    steer_cooldown_seconds: int = 900
    ignored_backoff_limit: int = 2
    worker_amber_pct: float = 65.0
    worker_red_pct: float = 85.0
    self_succession_ctx_pct: float = 70.0
    allow_tier_b_escalation: bool = True
    cold_watchman_model: str = "Gemini Helium (Medium)"
    strategist_model: str = "Gemini Neon (High)"
    probes: RegentProbesPolicy = field(default_factory=RegentProbesPolicy)


@dataclass(frozen=True)
class VerificationPolicy:
    """Declarative verification profile and mutation risk configuration (schema v3)."""

    profile: str = "dev"
    mutation_risk_paths: Tuple[str, ...] = (
        "auth",
        "crypto",
        "hooks",
        "state",
        "parsers",
        "release",
    )
    mutation_enabled_profiles: Tuple[str, ...] = ("strict",)
    require_node: bool = True


@dataclass(frozen=True)
class AgyisPolicy:
    """Root declarative policy container loaded from .agyis/policy.toml."""

    schema_version: int = POLICY_SCHEMA_VERSION
    mcp_pruner: McpPrunerPolicy = field(default_factory=McpPrunerPolicy)
    re: RePolicy = field(default_factory=RePolicy)
    post_invocation: PostInvocationPolicy = field(default_factory=PostInvocationPolicy)
    read_compactor: ReadCompactorPolicy = field(default_factory=ReadCompactorPolicy)
    edit_guard: EditGuardPolicy = field(default_factory=EditGuardPolicy)
    subagents: SubagentsPolicy = field(default_factory=SubagentsPolicy)
    fleet: FleetPolicy = field(default_factory=FleetPolicy)
    cloud: CloudPolicy = field(default_factory=CloudPolicy)
    local_llm: LocalLlmPolicy = field(default_factory=LocalLlmPolicy)
    regent: RegentPolicy = field(default_factory=RegentPolicy)
    verification: VerificationPolicy = field(default_factory=VerificationPolicy)

    def to_dict(self) -> Dict[str, Any]:
        """Serialize policy to a plain nested dictionary (tuples as lists)."""
        raw = asdict(self)
        pruner = raw["mcp_pruner"]
        for key in ("allow_servers", "deny_servers", "allow_tools", "deny_tools"):
            pruner[key] = list(pruner[key])
        probes = raw["regent"]["probes"]
        probes["mount_paths"] = list(probes["mount_paths"])
        probes["json_metrics"] = list(probes["json_metrics"])
        probes["process_watchlist"] = [
            {**item, "protect_pids": list(item["protect_pids"])}
            for item in probes["process_watchlist"]
        ]
        verification = raw["verification"]
        verification["mutation_risk_paths"] = list(verification["mutation_risk_paths"])
        verification["mutation_enabled_profiles"] = list(
            verification["mutation_enabled_profiles"]
        )
        return raw

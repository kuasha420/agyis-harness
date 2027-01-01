# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Stdlib tomllib loader and strict validator for .agyis/policy.toml."""

from __future__ import annotations

import math
import os
from pathlib import Path
import re
import sys
import threading
import tomllib
from typing import Any, Dict, Mapping, Optional, Set, Tuple, Union
import warnings

from harness.policy.models import (
    POLICY_SCHEMA_VERSION,
    SUPPORTED_POLICY_SCHEMA_VERSIONS,
    VALID_FLEET_DISPATCH_MODES,
    VALID_MCP_PRUNER_PROFILES,
    VALID_REGENT_AUTONOMY_MODES,
    VALID_VERIFICATION_PROFILES,
    AgyisPolicy,
    CloudPolicy,
    EditGuardPolicy,
    FleetPolicy,
    LocalLlmPolicy,
    McpPrunerPolicy,
    PolicyValidationError,
    PostInvocationPolicy,
    ReadCompactorPolicy,
    RegentJsonMetricProbe,
    RegentPolicy,
    RegentProbesPolicy,
    RegentProcessWatchProbe,
    RePolicy,
    SubagentsPolicy,
    VerificationPolicy,
)
from harness.telemetry.config import find_workspace_root, get_config_dir

# Field spec: (expected_type, min_val, max_val, allowed_choices)
_FieldSpec = Tuple[str, Optional[float], Optional[float], Optional[frozenset[str]]]

_SECTION_SPECS: Dict[str, Dict[str, _FieldSpec]] = {
    "mcp_pruner": {
        "enabled": ("bool", None, None, None),
        "profile": ("str", None, None, VALID_MCP_PRUNER_PROFILES),
        "spill_recovery": ("bool", None, None, None),
        "max_inline_refs": ("int", 1, 10000, None),
        "max_schema_tokens": ("int", 100, 1000000, None),
        "allow_servers": ("str_tuple", None, None, None),
        "deny_servers": ("str_tuple", None, None, None),
        "allow_tools": ("str_tuple", None, None, None),
        "deny_tools": ("str_tuple", None, None, None),
    },
    "re": {
        "large_binary_mb": ("int", 1, 10240, None),
        "default_scan_limit": ("int", 1, 5000, None),
        "max_scan_limit": ("int", 1, 5000, None),
        "max_read_bytes": ("int", 64, 65536, None),
        "auto_approve_readonly": ("bool", None, None, None),
        "vault_immutable": ("bool", None, None, None),
        "hydrate_top_n": ("int", 1, 500, None),
        "materialize_every_steps": ("int", 1, 1000, None),
        "materialize_ctx_pct": ("int", 10, 95, None),
        "auto_load_dirtyroom_env": ("bool", None, None, None),
    },
    "post_invocation": {
        "enabled": ("bool", None, None, None),
        "max_force_continue_per_turn": ("int", 0, 2, None),
        "block_dirtyroom_leak_in_specs": ("bool", None, None, None),
        "safety_one_strike_recovery": ("bool", None, None, None),
        "max_send_message_bytes": ("int", 512, 1048576, None),
        "re_materialize_cadence": ("bool", None, None, None),
    },
    "read_compactor": {
        "enabled": ("bool", None, None, None),
        "dedup_enabled": ("bool", None, None, None),
        "diff_stub_max_ratio": ("float_gt_zero", 0.0, 1.0, None),
        "ast_fold_threshold_chars": ("int", 1, 10485760, None),
        "max_snapshot_files": ("int", 1, 10000, None),
        "max_snapshot_bytes": ("int", 65536, 1073741824, None),
    },
    "edit_guard": {
        "enabled": ("bool", None, None, None),
        "syntax_check_on_pass": ("bool", None, None, None),
        "fuzzy_recovery_on_mismatch": ("bool", None, None, None),
    },
    "subagents": {
        "max_parallel_workers": ("int", 1, 32, None),
        "stale_threshold_seconds": ("int", 10, 86400, None),
        "dead_threshold_seconds": ("int", 30, 604800, None),
        "auto_route_models": ("bool", None, None, None),
        "default_worker_model": ("str", None, None, None),
        "verifier_model": ("str", None, None, None),
        "coalesce_burst_seconds": ("int", 0, 3600, None),
        "require_disjoint_ownership": ("bool", None, None, None),
    },
    "fleet": {
        "manifest_path": ("nonempty_str", None, None, None),
        "default_dispatch_mode": ("str", None, None, VALID_FLEET_DISPATCH_MODES),
        "quota_soft_warn_pct": ("float", 0.0, 100.0, None),
        "quota_hard_floor_pct": ("float", 0.0, 100.0, None),
        "third_party_soft_warn_pct": ("float", 0.0, 100.0, None),
        "third_party_hard_floor_pct": ("float", 0.0, 100.0, None),
        "keepawake_default_minutes": ("int", 1, 10080, None),
    },
    "cloud": {
        "hard_block_dirtyroom": ("bool", None, None, None),
        "bootstrap_agyis_cli": ("bool", None, None, None),
        "programmatic_agent": ("nonempty_str", None, None, None),
        "default_max_total_tokens": ("int", 1000, 100000000, None),
        "require_local_gate2_merge": ("bool", None, None, None),
    },
    "local_llm": {
        "enabled": ("bool", None, None, None),
        "base_url": ("http_url", None, None, None),
        "model": ("str", None, None, None),
        "api_key_env": ("str", None, None, None),
        "timeout_seconds": ("float", 1.0, 300.0, None),
        "max_tokens": ("int", 1, 65536, None),
        "temperature": ("float", 0.0, 2.0, None),
        "litert_model_path": ("str", None, None, None),
        "gemini_api_model": ("str", None, None, None),
    },
    "regent": {
        "enabled": ("bool", None, None, None),
        "default_autonomy": ("str", None, None, VALID_REGENT_AUTONOMY_MODES),
        "infer_goal_autonomy": ("bool", None, None, None),
        "min_interval_seconds": ("int", 30, 3600, None),
        "max_interval_seconds": ("int", 30, 7200, None),
        "max_steers_per_hour": ("int", 0, 60, None),
        "max_steers_per_session": ("int", 0, 500, None),
        "steer_cooldown_seconds": ("int", 0, 86400, None),
        "ignored_backoff_limit": ("int", 1, 10, None),
        "worker_amber_pct": ("float", 1.0, 99.0, None),
        "worker_red_pct": ("float", 1.0, 100.0, None),
        "self_succession_ctx_pct": ("float", 10.0, 99.0, None),
        "allow_tier_b_escalation": ("bool", None, None, None),
        "cold_watchman_model": ("nonempty_str", None, None, None),
        "strategist_model": ("nonempty_str", None, None, None),
    },
    "verification": {
        "profile": ("str", None, None, VALID_VERIFICATION_PROFILES),
        "mutation_risk_paths": ("str_tuple", None, None, None),
        "mutation_enabled_profiles": ("str_tuple", None, None, None),
        "require_node": ("bool", None, None, None),
    },
}

_REGENT_PROBES_KEYS = frozenset({
    "mount_paths",
    "check_netns",
    "allow_custom_command",
    "json_metrics",
    "process_watchlist",
})

_SECTION_CLASSES = {
    "mcp_pruner": McpPrunerPolicy,
    "re": RePolicy,
    "post_invocation": PostInvocationPolicy,
    "read_compactor": ReadCompactorPolicy,
    "edit_guard": EditGuardPolicy,
    "subagents": SubagentsPolicy,
    "fleet": FleetPolicy,
    "cloud": CloudPolicy,
    "local_llm": LocalLlmPolicy,
    "regent": RegentPolicy,
    "verification": VerificationPolicy,
}

_VALID_TOP_LEVEL = frozenset({"schema_version", *_SECTION_SPECS.keys()})
_WARNED_V1_SOURCES_LOCK = threading.Lock()
_WARNED_V1_SOURCES: Set[str] = set()
_MAX_WARNED_V1_SOURCES = 64


def _warn_v1_schema_deprecated(source: str) -> None:
    """Emit a DeprecationWarning for schema_version = 1 at most once per resolved source path."""
    with _WARNED_V1_SOURCES_LOCK:
        if source in _WARNED_V1_SOURCES:
            return
        if len(_WARNED_V1_SOURCES) >= _MAX_WARNED_V1_SOURCES:
            _WARNED_V1_SOURCES.clear()
        _WARNED_V1_SOURCES.add(source)
    warnings.warn(
        f"{source}: .agyis/policy.toml schema_version = 1 is deprecated and will be removed in v3.0; "
        f"migrate to schema_version = {POLICY_SCHEMA_VERSION}.",
        DeprecationWarning,
        stacklevel=4,
    )


def _validate_value(
    section: str, key: str, value: Any, spec: _FieldSpec, source: str
) -> Any:
    """Validate and coerce a single policy field value against its spec."""
    kind, lo, hi, choices = spec
    loc = f"{source}: [{section}].{key}"

    if kind == "bool":
        if not isinstance(value, bool):
            raise PolicyValidationError(f"{loc} must be a bool, got {type(value).__name__}")
        return value

    if kind == "int":
        if isinstance(value, bool) or not isinstance(value, int):
            raise PolicyValidationError(f"{loc} must be an int, got {type(value).__name__}")
        _check_bounds(loc, value, lo, hi)
        return value

    if kind in ("float", "float_gt_zero"):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise PolicyValidationError(f"{loc} must be a float, got {type(value).__name__}")
        coerced = float(value)
        if not math.isfinite(coerced):
            raise PolicyValidationError(f"{loc} must be a finite float, got {value!r}")
        if kind == "float_gt_zero":
            if lo is not None and coerced <= lo:
                raise PolicyValidationError(f"{loc} must be > {lo}, got {coerced}")
            if hi is not None and coerced > hi:
                raise PolicyValidationError(f"{loc} must be <= {hi}, got {coerced}")
        else:
            _check_bounds(loc, coerced, lo, hi)
        return coerced

    if kind == "nonempty_str":
        if not isinstance(value, str) or not value.strip():
            raise PolicyValidationError(f"{loc} must be a non-empty string")
        return value

    if kind == "http_url":
        if not isinstance(value, str) or not (
            value.startswith("http://") or value.startswith("https://")
        ):
            raise PolicyValidationError(
                f"{loc} must be a string starting with http:// or https://"
            )
        return value

    if kind == "str":
        if not isinstance(value, str):
            raise PolicyValidationError(f"{loc} must be a str, got {type(value).__name__}")
        if choices is not None and value not in choices:
            allowed = ", ".join(sorted(choices))
            raise PolicyValidationError(
                f"{loc} must be one of ({allowed}), got {value!r}"
            )
        return value

    if kind == "str_tuple":
        if not isinstance(value, (list, tuple)) or not all(
            isinstance(item, str) for item in value
        ):
            raise PolicyValidationError(f"{loc} must be a list of strings")
        return tuple(value)

    raise PolicyValidationError(f"{loc} has unsupported spec type {kind!r}")


def _check_bounds(loc: str, value: float, lo: Optional[float], hi: Optional[float]) -> None:
    if lo is not None and value < lo:
        raise PolicyValidationError(f"{loc} must be >= {lo}, got {value}")
    if hi is not None and value > hi:
        raise PolicyValidationError(f"{loc} must be <= {hi}, got {value}")


def _validate_regent_json_metrics(raw: Any, source: str) -> Tuple[Dict[str, Any], ...]:
    """Validate [[regent.probes.json_metrics]] entries."""
    loc = f"{source}: [regent.probes].json_metrics"
    if not isinstance(raw, (list, tuple)):
        raise PolicyValidationError(f"{loc} must be a list of tables")
    allowed = {"name", "path", "key_path", "cap", "warn_pct"}
    items = []
    for idx, entry in enumerate(raw):
        eloc = f"{loc}[{idx}]"
        if not isinstance(entry, Mapping):
            raise PolicyValidationError(f"{eloc} must be a table")
        unknown = sorted(set(entry.keys()) - allowed)
        if unknown:
            raise PolicyValidationError(f"{eloc}: unknown key(s): {', '.join(unknown)}")
        for req in ("name", "path", "key_path"):
            val = entry.get(req)
            if not isinstance(val, str) or not val.strip():
                raise PolicyValidationError(f"{eloc}.{req} must be a non-empty string")
        cap = _validate_value("regent.probes.json_metrics", "cap", entry.get("cap", 0.0), ("float", 0.0, None, None), source)
        warn_pct = _validate_value("regent.probes.json_metrics", "warn_pct", entry.get("warn_pct", 80.0), ("float", 0.0, 100.0, None), source)
        items.append({"name": entry["name"], "path": entry["path"], "key_path": entry["key_path"], "cap": cap, "warn_pct": warn_pct})
    return tuple(items)


def _validate_regent_process_watchlist(raw: Any, source: str) -> Tuple[Dict[str, Any], ...]:
    """Validate [[regent.probes.process_watchlist]] entries."""
    loc = f"{source}: [regent.probes].process_watchlist"
    if not isinstance(raw, (list, tuple)):
        raise PolicyValidationError(f"{loc} must be a list of tables")
    allowed = {"name", "pattern", "max_instances", "require_children", "protect_pids"}
    items = []
    for idx, entry in enumerate(raw):
        eloc = f"{loc}[{idx}]"
        if not isinstance(entry, Mapping):
            raise PolicyValidationError(f"{eloc} must be a table")
        unknown = sorted(set(entry.keys()) - allowed)
        if unknown:
            raise PolicyValidationError(f"{eloc}: unknown key(s): {', '.join(unknown)}")
        for req in ("name", "pattern"):
            val = entry.get(req)
            if not isinstance(val, str) or not val.strip():
                raise PolicyValidationError(f"{eloc}.{req} must be a non-empty string")
        try:
            re.compile(entry["pattern"])
        except re.error as exc:
            raise PolicyValidationError(f"{eloc}.pattern is not a valid regex: {exc}") from exc
        max_inst = _validate_value("regent.probes.process_watchlist", "max_instances", entry.get("max_instances", 1), ("int", 1, None, None), source)
        req_children = _validate_value("regent.probes.process_watchlist", "require_children", entry.get("require_children", False), ("bool", None, None, None), source)
        raw_pids = entry.get("protect_pids", ())
        if not isinstance(raw_pids, (list, tuple)) or any(isinstance(p, bool) or not isinstance(p, int) or p < 1 for p in raw_pids):
            raise PolicyValidationError(f"{eloc}.protect_pids must be a list of positive integers")
        items.append({"name": entry["name"], "pattern": entry["pattern"], "max_instances": max_inst, "require_children": req_children, "protect_pids": tuple(raw_pids)})
    return tuple(items)


def _validate_regent_probes(raw: Any, source: str) -> Dict[str, Any]:
    """Validate nested [regent.probes] policy table."""
    loc = f"{source}: [regent.probes]"
    if not isinstance(raw, Mapping):
        raise PolicyValidationError(f"{loc} must be a TOML table")
    unknown = sorted(set(raw.keys()) - _REGENT_PROBES_KEYS)
    if unknown:
        raise PolicyValidationError(f"{loc}: unknown key(s): {', '.join(unknown)}")
    out: Dict[str, Any] = {}
    if "mount_paths" in raw:
        out["mount_paths"] = _validate_value("regent.probes", "mount_paths", raw["mount_paths"], ("str_tuple", None, None, None), source)
    if "check_netns" in raw:
        out["check_netns"] = _validate_value("regent.probes", "check_netns", raw["check_netns"], ("bool", None, None, None), source)
    if "allow_custom_command" in raw:
        out["allow_custom_command"] = _validate_value("regent.probes", "allow_custom_command", raw["allow_custom_command"], ("bool", None, None, None), source)
    if "json_metrics" in raw:
        out["json_metrics"] = _validate_regent_json_metrics(raw["json_metrics"], source)
    if "process_watchlist" in raw:
        out["process_watchlist"] = _validate_regent_process_watchlist(raw["process_watchlist"], source)
    return out


def _validate_policy_dict(raw: Mapping[str, Any], source: str) -> Dict[str, Any]:
    """Validate a raw parsed TOML mapping and return normalized section dicts."""
    unknown_top = sorted(set(raw.keys()) - _VALID_TOP_LEVEL)
    if unknown_top:
        raise PolicyValidationError(
            f"{source}: unknown top-level key(s)/section(s): {', '.join(unknown_top)}"
        )

    normalized: Dict[str, Any] = {}
    if "schema_version" in raw:
        ver = raw["schema_version"]
        if (
            isinstance(ver, bool)
            or not isinstance(ver, int)
            or ver not in SUPPORTED_POLICY_SCHEMA_VERSIONS
        ):
            supported = ", ".join(str(v) for v in sorted(SUPPORTED_POLICY_SCHEMA_VERSIONS))
            raise PolicyValidationError(
                f"{source}: schema_version must be one of ({supported}), got {ver!r}"
            )
        if ver == 1:
            _warn_v1_schema_deprecated(source)
        normalized["schema_version"] = ver

    for section, table in raw.items():
        if section == "schema_version":
            continue
        if not isinstance(table, Mapping):
            raise PolicyValidationError(
                f"{source}: section [{section}] must be a TOML table"
            )
        specs = _SECTION_SPECS[section]
        allowed_keys = set(specs.keys()) | ({"probes"} if section == "regent" else set())
        unknown_keys = sorted(set(table.keys()) - allowed_keys)
        if unknown_keys:
            raise PolicyValidationError(
                f"{source}: unknown key(s) in [{section}]: {', '.join(unknown_keys)}"
            )
        sec_out: Dict[str, Any] = {}
        for k, v in table.items():
            if section == "regent" and k == "probes":
                sec_out[k] = _validate_regent_probes(v, source)
            else:
                sec_out[k] = _validate_value(section, k, v, specs[k], source)
        normalized[section] = sec_out

    _validate_cross_field_invariants(normalized, source=source)
    return normalized


def _validate_cross_field_invariants(
    sections: Mapping[str, Any], *, source: str
) -> None:
    """Enforce cross-field relational invariants on partial or merged policy sections."""
    fleet = sections.get("fleet")
    if isinstance(fleet, Mapping):
        hard = fleet.get("quota_hard_floor_pct")
        soft = fleet.get("quota_soft_warn_pct")
        if hard is not None and soft is not None and hard >= soft:
            raise PolicyValidationError(
                f"{source}: [fleet].quota_hard_floor_pct ({hard}) must be < "
                f"[fleet].quota_soft_warn_pct ({soft})"
            )
        tp_hard = fleet.get("third_party_hard_floor_pct")
        tp_soft = fleet.get("third_party_soft_warn_pct")
        if tp_hard is not None and tp_soft is not None and tp_hard >= tp_soft:
            raise PolicyValidationError(
                f"{source}: [fleet].third_party_hard_floor_pct ({tp_hard}) must be < "
                f"[fleet].third_party_soft_warn_pct ({tp_soft})"
            )
    regent = sections.get("regent")
    if isinstance(regent, Mapping):
        min_iv = regent.get("min_interval_seconds")
        max_iv = regent.get("max_interval_seconds")
        if min_iv is not None and max_iv is not None and max_iv < min_iv:
            raise PolicyValidationError(
                f"{source}: [regent].max_interval_seconds ({max_iv}) must be >= "
                f"[regent].min_interval_seconds ({min_iv})"
            )
        amber = regent.get("worker_amber_pct")
        red = regent.get("worker_red_pct")
        if amber is not None and red is not None and amber >= red:
            raise PolicyValidationError(
                f"{source}: [regent].worker_amber_pct ({amber}) must be < "
                f"[regent].worker_red_pct ({red})"
            )
    verification = sections.get("verification")
    if isinstance(verification, Mapping):
        enabled_profiles = verification.get("mutation_enabled_profiles")
        if enabled_profiles is not None:
            invalid = [p for p in enabled_profiles if p not in VALID_VERIFICATION_PROFILES]
            if invalid:
                allowed = ", ".join(sorted(VALID_VERIFICATION_PROFILES))
                raise PolicyValidationError(
                    f"{source}: [verification].mutation_enabled_profiles entries must be in "
                    f"({allowed}), got invalid {invalid!r}"
                )


def _parse_policy_file(path: Path) -> Dict[str, Any]:
    """Read, parse via tomllib, and validate a policy TOML file."""
    try:
        raw_bytes = path.read_bytes()
        data = tomllib.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise PolicyValidationError(f"{path}: invalid TOML syntax: {exc}") from exc
    return _validate_policy_dict(data, source=str(path))


def _merge_sections(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    """Deep-merge validated policy section overrides into base."""
    merged: Dict[str, Any] = {
        k: _merge_sections(v, {}) if isinstance(v, dict) else v for k, v in base.items()
    }
    for key, val in override.items():
        if isinstance(val, dict) and isinstance(merged.get(key), dict):
            merged[key] = _merge_sections(merged[key], val)
        else:
            merged[key] = val
    return merged


def _build_regent_policy(sec_data: Mapping[str, Any]) -> RegentPolicy:
    """Construct RegentPolicy and nested RegentProbesPolicy dataclasses."""
    data = dict(sec_data)
    raw_probes = data.pop("probes", {})
    if isinstance(raw_probes, Mapping):
        pdata = dict(raw_probes)
        metrics = tuple(
            m if isinstance(m, RegentJsonMetricProbe) else RegentJsonMetricProbe(**m)
            for m in pdata.get("json_metrics", ())
        )
        watchlist = tuple(
            p if isinstance(p, RegentProcessWatchProbe) else RegentProcessWatchProbe(**p)
            for p in pdata.get("process_watchlist", ())
        )
        data["probes"] = RegentProbesPolicy(
            mount_paths=tuple(pdata.get("mount_paths", ())),
            check_netns=bool(pdata.get("check_netns", False)),
            allow_custom_command=bool(pdata.get("allow_custom_command", False)),
            json_metrics=metrics,
            process_watchlist=watchlist,
        )
    elif isinstance(raw_probes, RegentProbesPolicy):
        data["probes"] = raw_probes
    return RegentPolicy(**data)


def _build_policy(merged: Dict[str, Any], *, source: str = "merged policy") -> AgyisPolicy:
    """Construct immutable AgyisPolicy dataclasses from merged validated dicts."""
    _validate_cross_field_invariants(merged, source=source)
    kwargs: Dict[str, Any] = {
        "schema_version": merged.get("schema_version", POLICY_SCHEMA_VERSION)
    }
    for section, cls in _SECTION_CLASSES.items():
        sec_data = merged.get(section, {})
        kwargs[section] = _build_regent_policy(sec_data) if section == "regent" else cls(**sec_data)
    return AgyisPolicy(**kwargs)


def load_policy(
    workspace_root: Optional[Union[str, Path]] = None,
    *,
    policy_path: Optional[Union[str, Path]] = None,
) -> AgyisPolicy:
    """Load and strictly validate declarative policy (fail-closed).

    Precedence (lowest to highest, deep-merged per section):
      defaults < <global_config_dir>/policy.toml < <workspace>/.agyis/policy.toml
      < $AGYIS_POLICY_PATH < explicit policy_path.
    """
    defaults = AgyisPolicy().to_dict()
    for list_key in ("allow_servers", "deny_servers", "allow_tools", "deny_tools"):
        defaults["mcp_pruner"][list_key] = tuple(defaults["mcp_pruner"][list_key])
    for probe_key in ("mount_paths", "json_metrics", "process_watchlist"):
        defaults["regent"]["probes"][probe_key] = tuple(defaults["regent"]["probes"][probe_key])
    for ver_key in ("mutation_risk_paths", "mutation_enabled_profiles"):
        defaults["verification"][ver_key] = tuple(defaults["verification"][ver_key])

    merged = defaults
    global_path = get_config_dir() / "policy.toml"
    if global_path.is_file():
        merged = _merge_sections(merged, _parse_policy_file(global_path))

    ws = Path(workspace_root).resolve() if workspace_root else find_workspace_root()
    if ws is not None:
        ws_path = ws / ".agyis" / "policy.toml"
        if ws_path.is_file():
            merged = _merge_sections(merged, _parse_policy_file(ws_path))

    env_path_str = os.environ.get("AGYIS_POLICY_PATH", "").strip()
    if env_path_str:
        env_path = Path(env_path_str).expanduser().resolve()
        if not env_path.is_file():
            raise FileNotFoundError(f"AGYIS_POLICY_PATH not found: {env_path}")
        merged = _merge_sections(merged, _parse_policy_file(env_path))

    if policy_path is not None:
        explicit = Path(policy_path).expanduser().resolve()
        if not explicit.is_file():
            raise FileNotFoundError(f"Policy file not found: {explicit}")
        merged = _merge_sections(merged, _parse_policy_file(explicit))

    return _build_policy(merged)


def load_policy_safe(
    workspace_root: Optional[Union[str, Path]] = None,
    *,
    policy_path: Optional[Union[str, Path]] = None,
) -> AgyisPolicy:
    """Fail-open policy loader for hooks: warns to stderr and returns defaults."""
    try:
        return load_policy(workspace_root=workspace_root, policy_path=policy_path)
    except (PolicyValidationError, OSError) as exc:
        print(f"[AGYIS POLICY] Warning: {exc}; using defaults.", file=sys.stderr)
        return AgyisPolicy()


def _format_toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    if isinstance(value, (list, tuple)):
        items = ", ".join(_format_toml_value(item) for item in value)
        return f"[{items}]"
    raise TypeError(f"Unsupported TOML value type: {type(value).__name__}")


def resolve_effective_profile(
    cwd: Optional[Union[str, Path]] = None,
    policy: Optional[AgyisPolicy] = None,
) -> str:
    """Resolve effective verification profile ('external', 'dev', or 'strict').

    Returns 'external' automatically when the target directory has no '.agyis/'
    directory (un-onboarded / external OSS repository). Otherwise returns the
    configured verification.profile ('dev' default, or 'strict'/'external').
    """
    target_dir = Path(cwd).resolve() if cwd is not None else Path.cwd().resolve()
    if not (target_dir / ".agyis").is_dir():
        return "external"
    active_policy = policy if policy is not None else load_policy_safe(workspace_root=target_dir)
    return active_policy.verification.profile


def render_default_policy_toml() -> str:
    """Render the default AgyisPolicy as round-trip parseable TOML."""
    data = AgyisPolicy().to_dict()
    lines = [
        "# Agyis Harness Declarative Workspace Policy (v2.3.0 / schema v3, stdlib tomllib)",
        f"schema_version = {data['schema_version']}",
    ]
    for section in _SECTION_SPECS:
        lines.append("")
        lines.append(f"[{section}]")
        subtables: list[tuple[str, Mapping[str, Any]]] = []
        for key, value in data[section].items():
            if isinstance(value, Mapping):
                subtables.append((key, value))
            else:
                lines.append(f"{key} = {_format_toml_value(value)}")
        for sub_name, sub_val in subtables:
            lines.append("")
            lines.append(f"[{section}.{sub_name}]")
            for skey, svalue in sub_val.items():
                lines.append(f"{skey} = {_format_toml_value(svalue)}")
    return "\n".join(lines) + "\n"

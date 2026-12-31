# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Stdlib tomllib loader and strict validator for .agyis/policy.toml."""

from __future__ import annotations

import math
import os
from pathlib import Path
import sys
import tomllib
from typing import Any, Dict, Mapping, Optional, Tuple, Union

from harness.policy.models import (
    POLICY_SCHEMA_VERSION,
    SUPPORTED_POLICY_SCHEMA_VERSIONS,
    VALID_FLEET_DISPATCH_MODES,
    VALID_MCP_PRUNER_PROFILES,
    AgyisPolicy,
    CloudPolicy,
    EditGuardPolicy,
    FleetPolicy,
    LocalLlmPolicy,
    McpPrunerPolicy,
    PolicyValidationError,
    PostInvocationPolicy,
    ReadCompactorPolicy,
    RePolicy,
    SubagentsPolicy,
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
}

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
}

_VALID_TOP_LEVEL = frozenset({"schema_version", *_SECTION_SPECS.keys()})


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
        normalized["schema_version"] = ver

    for section, table in raw.items():
        if section == "schema_version":
            continue
        if not isinstance(table, Mapping):
            raise PolicyValidationError(
                f"{source}: section [{section}] must be a TOML table"
            )
        specs = _SECTION_SPECS[section]
        unknown_keys = sorted(set(table.keys()) - set(specs.keys()))
        if unknown_keys:
            raise PolicyValidationError(
                f"{source}: unknown key(s) in [{section}]: {', '.join(unknown_keys)}"
            )
        normalized[section] = {
            k: _validate_value(section, k, v, specs[k], source)
            for k, v in table.items()
        }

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
        k: dict(v) if isinstance(v, dict) else v for k, v in base.items()
    }
    for key, val in override.items():
        if isinstance(val, dict) and isinstance(merged.get(key), dict):
            merged[key].update(val)
        else:
            merged[key] = val
    return merged


def _build_policy(merged: Dict[str, Any], *, source: str = "merged policy") -> AgyisPolicy:
    """Construct immutable AgyisPolicy dataclasses from merged validated dicts."""
    _validate_cross_field_invariants(merged, source=source)
    kwargs: Dict[str, Any] = {
        "schema_version": merged.get("schema_version", POLICY_SCHEMA_VERSION)
    }
    for section, cls in _SECTION_CLASSES.items():
        sec_data = merged.get(section, {})
        kwargs[section] = cls(**sec_data)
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
    for section in ("mcp_pruner",):
        for list_key in ("allow_servers", "deny_servers", "allow_tools", "deny_tools"):
            defaults[section][list_key] = tuple(defaults[section][list_key])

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


def render_default_policy_toml() -> str:
    """Render the default AgyisPolicy as round-trip parseable TOML."""
    data = AgyisPolicy().to_dict()
    lines = [
        "# Agyis Harness Declarative Workspace Policy (v2.2.0, stdlib tomllib)",
        f"schema_version = {data['schema_version']}",
    ]
    for section in _SECTION_SPECS:
        lines.append("")
        lines.append(f"[{section}]")
        for key, value in data[section].items():
            lines.append(f"{key} = {_format_toml_value(value)}")
    return "\n".join(lines) + "\n"

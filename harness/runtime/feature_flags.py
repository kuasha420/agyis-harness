# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Runtime Feature Flag Bootstrap & Scope-Isolated Override Registry.

Provides deterministic channel-aware feature gating for post-2.0 tracks
with strict precedence:
    AGYIS_FEATURE_<UPPER_NAME> > AGYIS_FEATURES > workspace .agyis/config.json
    > global ~/.config/agyis/config.json > channel default (stable/rc/dev)
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import sys
from typing import Any, Dict, List, Mapping, Optional, Tuple, Union

from harness.telemetry.config import get_config_path, get_workspace_config_path
from harness.utils.state import atomic_write_json

VALID_STAGES: Tuple[str, ...] = ("ga", "rc", "dev", "experimental")
VALID_CHANNELS: Tuple[str, ...] = ("stable", "rc", "dev")
VALID_SCOPES: Tuple[str, ...] = ("global", "workspace")
REGENT_GRADUATION_GATES: Tuple[str, ...] = (
    "4os_ci_green",
    "overnight_ab_soak_token_win",
    "7d_fleet_dogfood_zero_false_kills",
)

_TRUE_STRINGS = frozenset({"1", "true", "yes", "on"})
_FALSE_STRINGS = frozenset({"0", "false", "no", "off"})


@dataclass(frozen=True)
class FeatureFlagSpec:
    """Declarative specification for a registered runtime feature flag."""

    name: str
    stage: str
    description: str
    owner_issue: str
    default_ga: bool
    default_rc: bool
    default_dev: bool

    def default_for_channel(self, channel: str) -> bool:
        """Return the default boolean state for a validated release channel."""
        if channel == "stable":
            return self.default_ga
        if channel == "rc":
            return self.default_rc
        if channel == "dev":
            return self.default_dev
        raise ValueError(
            f"Unsupported release channel '{channel}'. Expected one of: {', '.join(VALID_CHANNELS)}."
        )


FEATURE_REGISTRY: Dict[str, FeatureFlagSpec] = {
    spec.name: spec
    for spec in (
        FeatureFlagSpec(
            name="watchtower_v2",
            stage="ga",
            description="Watchtower v2 read-only telemetry observatory on MCP App and localhost :40624",
            owner_issue="#132",
            default_ga=True,
            default_rc=True,
            default_dev=True,
        ),
        FeatureFlagSpec(
            name="interactive_cockpit_mcp",
            stage="ga",
            description="Crimson Regent Cockpit & Watchtower Observatory MCP App surface (ui://agyis/hud.html)",
            owner_issue="#132",
            default_ga=True,
            default_rc=True,
            default_dev=True,
        ),
        FeatureFlagSpec(
            name="swarm_task_graphs",
            stage="ga",
            description="DAG-backed swarm task graph orchestration and barrier scheduling",
            owner_issue="#91",
            default_ga=True,
            default_rc=True,
            default_dev=True,
        ),
        FeatureFlagSpec(
            name="cron_policy_automation",
            stage="ga",
            description="Declarative cron policy automation and lease-bounded scheduled tasks",
            owner_issue="#134",
            default_ga=True,
            default_rc=True,
            default_dev=True,
        ),
        FeatureFlagSpec(
            name="fleet_board_v1",
            stage="ga",
            description="Multi-device Fleet Board MCP tools (9 fleet_* tools) and reactive driver wakeups",
            owner_issue="#193",
            default_ga=True,
            default_rc=True,
            default_dev=True,
        ),
        FeatureFlagSpec(
            name="regent_governor",
            stage="dev",
            description="Conversation-Level Regent Governor CLI, probe engine, [REGENT-V1] steering ledger, and Watchtower UI",
            owner_issue="ADR-037",
            default_ga=False,
            default_rc=False,
            default_dev=True,
        ),
    )
}


def resolve_feature_channel(
    channel: Optional[str] = None,
    installed_version: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> str:
    """Resolve effective release channel ('stable', 'rc', or 'dev').

    Precedence:
    1. Explicit `channel` argument (when not None and not 'auto').
    2. `AGYIS_RELEASE_CHANNEL` environment variable (when non-empty and not 'auto').
    3. `resolve_effective_channel('auto', installed_version or __version__)`.
    """
    env_map = os.environ if env is None else env

    if channel is not None:
        cleaned = str(channel).strip().lower()
        if cleaned != "auto":
            if cleaned not in VALID_CHANNELS:
                raise ValueError(
                    f"Unsupported release channel '{channel}'. Expected one of: {', '.join(VALID_CHANNELS)}."
                )
            return cleaned

    env_chan = str(env_map.get("AGYIS_RELEASE_CHANNEL") or "").strip().lower()
    if env_chan and env_chan != "auto":
        if env_chan not in VALID_CHANNELS:
            raise ValueError(
                f"Unsupported AGYIS_RELEASE_CHANNEL '{env_chan}'. Expected one of: {', '.join(VALID_CHANNELS)}."
            )
        return env_chan

    from harness import __version__
    from harness.delivery.upgrade_release import resolve_effective_channel

    eff = resolve_effective_channel("auto", installed_version or __version__)
    if eff not in VALID_CHANNELS:
        raise ValueError(
            f"Resolved unsupported release channel '{eff}'. Expected one of: {', '.join(VALID_CHANNELS)}."
        )
    return eff


def _parse_bool_token(raw: str, *, context: str) -> bool:
    """Parse a strict boolean string token (1/true/yes/on vs 0/false/no/off)."""
    low = str(raw).strip().lower()
    if low in _TRUE_STRINGS:
        return True
    if low in _FALSE_STRINGS:
        return False
    raise ValueError(
        f"Invalid boolean value '{raw}' for {context}; expected 1/true/yes/on or 0/false/no/off."
    )


def _parse_features_list_env(raw: str) -> Dict[str, bool]:
    """Parse comma-separated AGYIS_FEATURES tokens into {flag_name: bool}."""
    overrides: Dict[str, bool] = {}
    for entry in raw.split(","):
        tok = entry.strip()
        if not tok:
            continue
        if "=" in tok:
            key_raw, val_raw = tok.split("=", 1)
            key = key_raw.strip().lower()
            if not key:
                raise ValueError(f"Malformed AGYIS_FEATURES entry '{tok}': missing feature flag name.")
            if key[0] in ("+", "-", "!"):
                raise ValueError(
                    f"Malformed AGYIS_FEATURES entry '{tok}': cannot combine prefix '{key[0]}' with '=' assignment."
                )
            overrides[key] = _parse_bool_token(val_raw, context=f"AGYIS_FEATURES entry '{tok}'")
        elif tok[0] in ("-", "!"):
            key = tok[1:].strip().lower()
            if not key:
                raise ValueError(f"Malformed AGYIS_FEATURES entry '{tok}': missing feature flag name.")
            overrides[key] = False
        elif tok[0] == "+":
            key = tok[1:].strip().lower()
            if not key:
                raise ValueError(f"Malformed AGYIS_FEATURES entry '{tok}': missing feature flag name.")
            overrides[key] = True
        else:
            overrides[tok.lower()] = True
    return overrides


def _normalize_workspace_root(workspace_root: Optional[Union[str, Path]]) -> Optional[Path]:
    """Normalize optional workspace_root; treat blank strings as None."""
    if workspace_root is None:
        return None
    if isinstance(workspace_root, str):
        cleaned = workspace_root.strip()
        if not cleaned:
            return None
        return Path(cleaned).expanduser().resolve()
    return workspace_root.expanduser().resolve()


def _read_raw_config_dict(path: Optional[Path]) -> Dict[str, Any]:
    """Read a single JSON config file without merging scopes; fail closed on malformed JSON."""
    if path is None or not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Malformed or unreadable config at {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"Invalid config at {path}: expected a JSON object.")
    return data


def _extract_bool_override(data: Dict[str, Any], name: str) -> Optional[bool]:
    """Extract a strict boolean override from config['features'][name], warning and failing closed on non-bools."""
    features = data.get("features")
    if not isinstance(features, dict) or name not in features:
        return None
    val = features[name]
    if not isinstance(val, bool):
        sys.stderr.write(
            f"[AGYIS FEATURE FLAGS] Warning: Ignoring non-boolean override for '{name}' "
            f"(expected bool, got {type(val).__name__}).\n"
        )
        return None
    return val


def get_feature_spec(name: str) -> FeatureFlagSpec:
    """Look up a registered FeatureFlagSpec by name, raising KeyError if unknown."""
    key = str(name or "").strip()
    if key not in FEATURE_REGISTRY:
        known = ", ".join(sorted(FEATURE_REGISTRY))
        raise KeyError(f"Unknown feature flag '{name}'. Known flags: {known}")
    return FEATURE_REGISTRY[key]


def _evaluate_spec(
    spec: FeatureFlagSpec,
    *,
    eff_channel: str,
    env_map: Mapping[str, str],
    list_overrides: Dict[str, bool],
    ws_data: Dict[str, Any],
    global_data: Dict[str, Any],
) -> Dict[str, Any]:
    """Evaluate a single FeatureFlagSpec against pre-loaded env and config layers."""
    default_val = spec.default_for_channel(eff_channel)
    env_key = f"AGYIS_FEATURE_{spec.name.upper()}"
    raw_single = env_map.get(env_key)

    if raw_single is not None and raw_single.strip():
        enabled = _parse_bool_token(raw_single, context=env_key)
        source = f"env:{env_key}"
    elif spec.name in list_overrides:
        enabled = list_overrides[spec.name]
        source = "env:AGYIS_FEATURES"
    else:
        ws_val = _extract_bool_override(ws_data, spec.name)
        if ws_val is not None:
            enabled = ws_val
            source = "workspace"
        else:
            global_val = _extract_bool_override(global_data, spec.name)
            if global_val is not None:
                enabled = global_val
                source = "global"
            else:
                enabled = default_val
                source = f"default:{eff_channel}"

    return {
        "name": spec.name,
        "enabled": enabled,
        "source": source,
        "channel": eff_channel,
        "default": default_val,
        "stage": spec.stage,
        "owner_issue": spec.owner_issue,
        "description": spec.description,
    }


def evaluate_feature_flag(
    name: str,
    *,
    workspace_root: Optional[Union[str, Path]] = None,
    channel: Optional[str] = None,
    installed_version: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Dict[str, Any]:
    """Evaluate a single registered feature flag across all precedence layers."""
    spec = get_feature_spec(name)
    env_map = os.environ if env is None else env
    eff_channel = resolve_feature_channel(
        channel=channel,
        installed_version=installed_version,
        env=env_map,
    )
    list_overrides = _parse_features_list_env(str(env_map.get("AGYIS_FEATURES") or ""))
    ws_root = _normalize_workspace_root(workspace_root)
    ws_path = get_workspace_config_path(ws_root)
    global_path = get_config_path()
    ws_data = _read_raw_config_dict(ws_path)
    global_data = _read_raw_config_dict(global_path)
    return _evaluate_spec(
        spec,
        eff_channel=eff_channel,
        env_map=env_map,
        list_overrides=list_overrides,
        ws_data=ws_data,
        global_data=global_data,
    )


def is_feature_enabled(
    name: str,
    *,
    workspace_root: Optional[Union[str, Path]] = None,
    channel: Optional[str] = None,
    installed_version: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> bool:
    """Return True if the registered feature flag evaluates to enabled."""
    return bool(
        evaluate_feature_flag(
            name,
            workspace_root=workspace_root,
            channel=channel,
            installed_version=installed_version,
            env=env,
        )["enabled"]
    )


def list_feature_flags(
    *,
    workspace_root: Optional[Union[str, Path]] = None,
    channel: Optional[str] = None,
    installed_version: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> List[Dict[str, Any]]:
    """Evaluate and return all registered feature flags in registry order."""
    env_map = os.environ if env is None else env
    eff_channel = resolve_feature_channel(
        channel=channel,
        installed_version=installed_version,
        env=env_map,
    )
    list_overrides = _parse_features_list_env(str(env_map.get("AGYIS_FEATURES") or ""))
    ws_root = _normalize_workspace_root(workspace_root)
    ws_path = get_workspace_config_path(ws_root)
    global_path = get_config_path()
    ws_data = _read_raw_config_dict(ws_path)
    global_data = _read_raw_config_dict(global_path)
    return [
        _evaluate_spec(
            spec,
            eff_channel=eff_channel,
            env_map=env_map,
            list_overrides=list_overrides,
            ws_data=ws_data,
            global_data=global_data,
        )
        for spec in FEATURE_REGISTRY.values()
    ]


def set_feature_flag(
    name: str,
    enabled: Optional[bool],
    *,
    scope: str = "global",
    workspace_root: Optional[Union[str, Path]] = None,
) -> Path:
    """Atomically set or reset a feature flag in a single config scope without merging scopes."""
    spec = get_feature_spec(name)
    if enabled is not None and not isinstance(enabled, bool):
        raise ValueError(f"Feature flag value must be bool or None, got {type(enabled).__name__}.")

    ws_root = _normalize_workspace_root(workspace_root)
    if scope == "global":
        target_path = get_config_path()
    elif scope == "workspace":
        if ws_root is not None:
            if not ws_root.is_dir():
                raise ValueError(f"Workspace directory does not exist: {ws_root}")
            target_path = get_workspace_config_path(ws_root)
        else:
            target_path = get_workspace_config_path(None)
        if target_path is None:
            raise ValueError(
                "Cannot resolve workspace config path: no workspace root found (pass --workspace <PATH>)."
            )
    else:
        raise ValueError(f"Invalid scope '{scope}'. Must be one of: {', '.join(VALID_SCOPES)}.")

    data = dict(_read_raw_config_dict(target_path))
    raw_features = data.get("features")
    if raw_features is None:
        features: Dict[str, Any] = {}
    elif isinstance(raw_features, dict):
        features = dict(raw_features)
    else:
        raise ValueError(f"Invalid 'features' section in {target_path}: expected a JSON object.")

    if enabled is None:
        features.pop(spec.name, None)
    else:
        features[spec.name] = enabled

    if features:
        data["features"] = features
    else:
        data.pop("features", None)

    atomic_write_json(target_path, data, indent=2, trailing_newline=True)
    return target_path


def audit_feature_flags(
    workspace_root: Optional[Union[str, Path]] = None,
    *,
    channel: Optional[str] = None,
    installed_version: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Dict[str, Any]:
    """Audit global and workspace config.json 'features' blocks for unknown keys or invalid values."""
    env_map = os.environ if env is None else env
    unknown_flags: List[Dict[str, Any]] = []
    invalid_values: List[Dict[str, Any]] = []

    try:
        eff_channel = resolve_feature_channel(
            channel=channel,
            installed_version=installed_version,
            env=env_map,
        )
    except ValueError as exc:
        eff_channel = "stable"
        invalid_values.append({"scope": "env", "path": None, "flag": None, "reason": str(exc)})

    global_path = get_config_path()
    ws_root = _normalize_workspace_root(workspace_root)
    ws_path = get_workspace_config_path(ws_root)
    scope_paths: List[Tuple[str, Optional[Path]]] = [("global", global_path), ("workspace", ws_path)]
    loaded: Dict[str, Dict[str, Any]] = {"global": {}, "workspace": {}}
    seen_paths: set[Path] = set()

    for scope, cfg_path in scope_paths:
        if cfg_path is None or not cfg_path.is_file():
            continue
        resolved = cfg_path.resolve()
        if resolved in seen_paths:
            continue
        seen_paths.add(resolved)
        try:
            data = _read_raw_config_dict(cfg_path)
        except ValueError as exc:
            invalid_values.append({"scope": scope, "path": str(cfg_path), "flag": None, "reason": str(exc)})
            continue
        loaded[scope] = data
        if "features" not in data or data["features"] is None:
            continue
        raw_features = data["features"]
        if not isinstance(raw_features, dict):
            invalid_values.append(
                {
                    "scope": scope,
                    "path": str(cfg_path),
                    "flag": None,
                    "reason": f"expected JSON object for 'features', got {type(raw_features).__name__}",
                }
            )
            continue
        for flag_name, flag_val in sorted(raw_features.items()):
            if flag_name not in FEATURE_REGISTRY:
                unknown_flags.append({"scope": scope, "path": str(cfg_path), "flag": flag_name})
            elif not isinstance(flag_val, bool):
                invalid_values.append(
                    {
                        "scope": scope,
                        "path": str(cfg_path),
                        "flag": flag_name,
                        "value": flag_val,
                        "reason": f"expected bool, got {type(flag_val).__name__}",
                    }
                )

    try:
        list_overrides = _parse_features_list_env(str(env_map.get("AGYIS_FEATURES") or ""))
    except ValueError as exc:
        list_overrides = {}
        invalid_values.append({"scope": "env", "path": None, "flag": None, "reason": str(exc)})

    enabled_count = 0
    for spec in FEATURE_REGISTRY.values():
        try:
            res = _evaluate_spec(
                spec,
                eff_channel=eff_channel,
                env_map=env_map,
                list_overrides=list_overrides,
                ws_data=loaded["workspace"],
                global_data=loaded["global"],
            )
            if res["enabled"]:
                enabled_count += 1
        except ValueError as exc:
            invalid_values.append({"scope": "env", "path": None, "flag": spec.name, "reason": str(exc)})

    total_flags = len(FEATURE_REGISTRY)
    has_warnings = bool(unknown_flags or invalid_values)
    status = "WARNING" if has_warnings else "OK"
    if has_warnings:
        details = (
            f"channel={eff_channel} | {enabled_count}/{total_flags} enabled | "
            f"{len(unknown_flags)} unknown, {len(invalid_values)} invalid"
        )
        remediation: Optional[str] = (
            "Inspect overrides with 'agyis flags status' and remove unknown/invalid keys under 'features'."
        )
    else:
        details = f"channel={eff_channel} | {enabled_count}/{total_flags} enabled"
        remediation = None

    return {
        "status": status,
        "channel": eff_channel,
        "enabled_count": enabled_count,
        "total_flags": total_flags,
        "unknown_flags": unknown_flags,
        "invalid_values": invalid_values,
        "details": details,
        "remediation": remediation,
    }


__all__ = [
    "FEATURE_REGISTRY",
    "FeatureFlagSpec",
    "REGENT_GRADUATION_GATES",
    "VALID_CHANNELS",
    "VALID_SCOPES",
    "VALID_STAGES",
    "audit_feature_flags",
    "evaluate_feature_flag",
    "get_feature_spec",
    "is_feature_enabled",
    "list_feature_flags",
    "resolve_feature_channel",
    "set_feature_flag",
]

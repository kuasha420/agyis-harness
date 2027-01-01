# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Canonical disabled-by-default Antigravity `sidecar.json` cron templates."""

from __future__ import annotations

import os
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Tuple

from harness.utils.state import atomic_write_json

AUTOMATION_TEMPLATES: Dict[str, Dict[str, Any]] = {
    "telemetry-sync": {
        "sidecar_id": "agyis-nightly-telemetry-sync",
        "display_name": "Agyis Nightly Telemetry Sync & Dedup",
        "cron": "0 3 * * *",
        "description": (
            "Every day at 3:00 AM ({tz}), repairs telemetry DB duplicates and "
            "syncs workstation telemetry once enabled."
        ),
        "grants": [
            "command(agyis audit db-integrity)",
            "command(agyis sync)",
        ],
        "prompt": (
            "Run nightly Agyis telemetry maintenance in {workspace}: execute "
            "'agyis audit db-integrity --repair --json', then 'agyis sync --json'. "
            "Report duplicate rows repaired, sessions synced, and any errors concisely."
        ),
    },
    "dirtyroom-hygiene": {
        "sidecar_id": "agyis-weekly-dirtyroom-hygiene",
        "display_name": "Agyis Weekly Dirtyroom Hygiene",
        "cron": "0 4 * * 0",
        "description": (
            "Every Sunday at 4:00 AM ({tz}), cleans stale dirtyroom locks/logs, "
            "vacuums databases, and verifies capture vault integrity once enabled."
        ),
        "grants": [
            "command(agyis re clean)",
            "command(agyis re capture verify)",
            "command(agyis re status)",
        ],
        "prompt": (
            "Run weekly Agyis dirtyroom hygiene in {workspace}: execute "
            "'agyis re clean --locks --logs --vacuum --json', then "
            "'agyis re capture verify --json', then 'agyis re status --json'. "
            "Report reclaimed items, vault integrity, and any errors concisely."
        ),
    },
    "cleanroom-verify": {
        "sidecar_id": "agyis-nightly-cleanroom-verify",
        "display_name": "Agyis Nightly Cleanroom Verification",
        "cron": "30 3 * * *",
        "description": (
            "Every day at 3:30 AM ({tz}), runs spec verification, architectural "
            "fitness checks, and rule linting once enabled."
        ),
        "grants": [
            "command(agyis verify --spec)",
            "command(agyis audit aff)",
            "command(agyis rules --lint)",
        ],
        "prompt": (
            "Run nightly Agyis cleanroom verification in {workspace}: execute "
            "'agyis verify --spec --json', then 'agyis audit aff --json', then "
            "'agyis rules --lint --json'. Report any spec drift, fitness "
            "regressions, or rule lint findings concisely."
        ),
    },
    "regent-watch": {
        "sidecar_id": "agyis-regent-watch",
        "display_name": "Agyis Regent Overnight Watch",
        "cron": "*/5 * * * *",
        "description": (
            "Every 5 minutes ({tz}), runs read-only Regent Governor probes, "
            "checks active watch status, and issues D6-guarded steers when armed."
        ),
        "grants": [
            "command(agyis regent probe)",
            "command(agyis regent status)",
            "command(agyis regent steer)",
        ],
        "prompt": (
            "Run Agyis Regent watch tick in {workspace}: execute "
            "'agyis regent status --json', then 'agyis regent probe --compact --json'. "
            "Stay silent on nominal health; only invoke 'agyis regent steer' when "
            "an actionable stall or runway breach is detected and autonomy allows."
        ),
    },
}

_FORBIDDEN_WILDCARDS = frozenset({
    "command(*)",
    "read_file(*)",
    "read_file(/)",
    "write_file(*)",
    "mcp(*)",
    "read_url(*)",
    "allow(*)",
})
_REQUIRED_TOP_KEYS = frozenset({
    "builtin",
    "args",
    "restart_policy",
    "display_name",
    "description",
})
_ALLOWED_TOP_KEYS = _REQUIRED_TOP_KEYS | frozenset({"agent_permissions"})
_ALLOWED_PERM_KEYS = frozenset({"workspace_uris", "access_grants"})
_CAMEL_CASE_RE = re.compile(r"[a-z][A-Z]")
_IANA_TZ_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_+\-]*(?:/[A-Za-z0-9_+\-]+)+$")
_CRON_FIELD_RE = re.compile(r"^[0-9A-Za-z*/,?LWH#\-]+$")
_REJECTED_TZ_ABBREVS = frozenset({
    "PST", "PDT", "EST", "EDT", "CST", "CDT", "MST", "MDT",
    "GMT", "BST", "CET", "CEST", "IST", "JST", "AEST", "AEDT",
    "AKST", "AKDT", "HST", "AST", "ADT", "EET", "EEST", "WET",
})


def _is_valid_iana_tz(candidate: str) -> bool:
    """Return True if candidate is 'UTC' or an Area/Location IANA timezone."""
    tz = (candidate or "").strip()
    if not tz or tz.upper() in _REJECTED_TZ_ABBREVS:
        return False
    if tz == "UTC":
        return True
    if tz[0] in "+-" or tz.startswith("UTC"):
        return False
    return bool(_IANA_TZ_RE.match(tz))


def _validate_cron_expr(cron: str) -> Optional[str]:
    """Validate a 5-field cron expression; return an error string or None."""
    fields = (cron or "").strip().split()
    if len(fields) != 5:
        return f"Cron expression must have exactly 5 fields, got {len(fields)}: {cron!r}"
    for idx, field in enumerate(fields):
        if not _CRON_FIELD_RE.match(field):
            return f"Invalid cron field #{idx + 1}: {field!r}"
    return None


def default_config_dir() -> Path:
    """Return the default Antigravity user config directory (`~/.gemini/config`)."""
    return Path.home() / ".gemini" / "config"


def detect_local_iana_timezone() -> str:
    """Detect the local IANA timezone without returning abbreviations or offsets."""
    etc_tz = Path("/etc/timezone")
    try:
        if etc_tz.is_file():
            raw = etc_tz.read_text(encoding="utf-8").strip()
            if _is_valid_iana_tz(raw):
                return raw
    except OSError:
        pass

    localtime = Path("/etc/localtime")
    for candidate_path in (localtime,):
        try:
            if candidate_path.exists() or candidate_path.is_symlink():
                resolved = os.path.realpath(str(candidate_path))
                if "zoneinfo/" in resolved:
                    zone = resolved.split("zoneinfo/", 1)[1].strip("/")
                    if _is_valid_iana_tz(zone):
                        return zone
        except OSError:
            pass

    env_tz = (os.environ.get("TZ") or "").strip().lstrip(":")
    if _is_valid_iana_tz(env_tz):
        return env_tz

    return "UTC"


def build_sidecar_config(
    template_name: str,
    *,
    workspace_root: Optional[Path | str] = None,
    tz: Optional[str] = None,
    cron: Optional[str] = None,
) -> Tuple[str, Dict[str, Any]]:
    """Build `(sidecar_id, sidecar_dict)` for a canonical automation template."""
    if template_name not in AUTOMATION_TEMPLATES:
        valid = ", ".join(sorted(AUTOMATION_TEMPLATES))
        raise ValueError(f"Unknown automation template {template_name!r}. Valid: {valid}")

    tpl = AUTOMATION_TEMPLATES[template_name]
    eff_tz = tz.strip() if tz and tz.strip() else detect_local_iana_timezone()
    if not _is_valid_iana_tz(eff_tz):
        raise ValueError(
            f"Invalid IANA timezone {eff_tz!r}; use 'UTC' or an Area/Location name (e.g. America/New_York)."
        )

    eff_cron = cron.strip() if cron and cron.strip() else str(tpl["cron"])
    cron_err = _validate_cron_expr(eff_cron)
    if cron_err:
        raise ValueError(cron_err)

    ws_path = Path(workspace_root).resolve() if workspace_root is not None else Path.cwd().resolve()
    sidecar_id = str(tpl["sidecar_id"])
    config: Dict[str, Any] = {
        "builtin": "schedule",
        "args": [
            f"CRON_TZ={eff_tz} {eff_cron}",
            "agentapi",
            "new-conversation",
            "--",
            str(tpl["prompt"]).format(workspace=str(ws_path)),
        ],
        "restart_policy": "always",
        "display_name": str(tpl["display_name"]),
        "description": str(tpl["description"]).format(tz=eff_tz),
        "agent_permissions": {
            "workspace_uris": [ws_path.as_uri()],
            "access_grants": list(tpl["grants"]),
        },
    }
    return sidecar_id, config


def validate_sidecar_config(data: Dict[str, Any]) -> Tuple[bool, List[str]]:
    """Validate a `sidecar.json` schedule configuration dict strictly."""
    errors: List[str] = []
    if not isinstance(data, dict):
        return False, ["Configuration root must be a JSON object."]

    for key in data:
        if _CAMEL_CASE_RE.search(str(key)):
            errors.append(f"Non-snake_case key forbidden: {key!r}")
        elif key not in _ALLOWED_TOP_KEYS:
            errors.append(f"Unknown top-level key: {key!r}")

    for req in sorted(_REQUIRED_TOP_KEYS):
        if req not in data:
            errors.append(f"Missing required key: {req!r}")

    if data.get("builtin") != "schedule":
        errors.append(f"builtin must be 'schedule', got {data.get('builtin')!r}")
    if data.get("restart_policy") != "always":
        errors.append(f"restart_policy must be 'always', got {data.get('restart_policy')!r}")

    for text_key in ("display_name", "description"):
        if text_key in data and (not isinstance(data[text_key], str) or not data[text_key].strip()):
            errors.append(f"{text_key} must be a non-empty string.")

    args = data.get("args")
    if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
        errors.append("args must be a list of strings.")
    else:
        if len(args) < 5:
            errors.append("args must contain at least [CRON_TZ=..., agentapi, new-conversation, --, prompt].")
        if args:
            schedule = args[0]
            if not schedule.startswith("CRON_TZ="):
                errors.append("args[0] must start with 'CRON_TZ=<IANA_TZ> <5-field-cron>'.")
            else:
                parts = schedule[len("CRON_TZ="):].split(" ", 1)
                if len(parts) != 2 or not _is_valid_iana_tz(parts[0]):
                    errors.append(f"args[0] has invalid CRON_TZ timezone: {schedule!r}")
                else:
                    cron_err = _validate_cron_expr(parts[1])
                    if cron_err:
                        errors.append(cron_err)

        if "--" not in args:
            errors.append("args must include '--' separator before the prompt string.")
        else:
            sep_idx = args.index("--")
            pre = args[1:sep_idx]
            if "agentapi" not in pre or "new-conversation" not in pre:
                errors.append("args before '--' must include 'agentapi' and 'new-conversation'.")
            if sep_idx >= len(args) - 1 or not args[sep_idx + 1].strip():
                errors.append("args must include a non-empty prompt string after '--'.")

    perms = data.get("agent_permissions")
    if perms is not None:
        if not isinstance(perms, dict):
            errors.append("agent_permissions must be an object.")
        else:
            for pkey in perms:
                if _CAMEL_CASE_RE.search(str(pkey)):
                    errors.append(f"Non-snake_case key forbidden in agent_permissions: {pkey!r}")
                elif pkey not in _ALLOWED_PERM_KEYS:
                    errors.append(f"Unknown key in agent_permissions: {pkey!r}")
            grants = perms.get("access_grants")
            if grants is not None:
                if not isinstance(grants, list) or not all(isinstance(g, str) for g in grants):
                    errors.append("agent_permissions.access_grants must be a list of strings.")
                else:
                    for grant in grants:
                        if grant.strip() in _FORBIDDEN_WILDCARDS:
                            errors.append(f"Forbidden wildcard access grant: {grant!r}")
            uris = perms.get("workspace_uris")
            if uris is not None and (not isinstance(uris, list) or not all(isinstance(u, str) for u in uris)):
                errors.append("agent_permissions.workspace_uris must be a list of strings.")

    return len(errors) == 0, errors


def scaffold_automation(
    template_name: str,
    *,
    config_dir: Optional[Path | str] = None,
    workspace_root: Optional[Path | str] = None,
    tz: Optional[str] = None,
    cron: Optional[str] = None,
    overwrite: bool = False,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Atomically write a DISABLED-by-default `sidecar.json` (never modifies `config.json`)."""
    sidecar_id, config = build_sidecar_config(
        template_name,
        workspace_root=workspace_root,
        tz=tz,
        cron=cron,
    )
    ok, errors = validate_sidecar_config(config)
    if not ok:
        raise ValueError(f"Generated invalid sidecar config for {template_name!r}: {'; '.join(errors)}")

    eff_config_dir = Path(config_dir).expanduser() if config_dir is not None else default_config_dir()
    target_path = eff_config_dir / "sidecars" / sidecar_id / "sidecar.json"

    if target_path.exists() and not overwrite and not dry_run:
        raise FileExistsError(
            f"Automation '{sidecar_id}' already exists at {target_path} (pass --overwrite to replace)."
        )

    if not dry_run:
        atomic_write_json(target_path, config, indent=2, trailing_newline=True)

    return {
        "template": template_name,
        "sidecar_id": sidecar_id,
        "display_name": config["display_name"],
        "path": str(target_path),
        "enabled": False,
        "dry_run": dry_run,
        "written": not dry_run,
        "schedule": config["args"][0],
        "access_grants": list(config["agent_permissions"]["access_grants"]),
        "automation_card": f'<automation-card sidecar-id="{sidecar_id}"></automation-card>',
        "config": config,
    }


__all__ = [
    "AUTOMATION_TEMPLATES",
    "default_config_dir",
    "detect_local_iana_timezone",
    "build_sidecar_config",
    "validate_sidecar_config",
    "scaffold_automation",
]

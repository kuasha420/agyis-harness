# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Plugin installation, uninstallation, and workspace initialization CLI commands (ADR-014, ADR-030).
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional

from harness.delivery import DeliveryMode, PluginInstaller
from harness.delivery.constants import (
    DEFAULT_PLUGIN_DIR,
    detect_cwd_source_checkout,
    get_default_plugin_dir,
    is_agyis_source_checkout,
    is_packaged_wheel_install,
)


from harness.commands.init import cmd_init
from harness.utils import theme


def cmd_install(args: argparse.Namespace) -> int:
    """Installs the Agyis harness globally as a Google Antigravity plugin or initializes workspace."""
    if getattr(args, "workspace", None) is not None and args.workspace is not False:
        setattr(args, "path", args.workspace if args.workspace is not True else None)
        return cmd_init(args)

    bin_dir = Path(args.bin_dir) if getattr(args, "bin_dir", None) else None
    explicit_src = getattr(args, "source_dir", None)
    resolved_source_dir: Optional[Path] = None
    if explicit_src is not None:
        cand_src = Path(explicit_src).expanduser().resolve()
        if not is_agyis_source_checkout(cand_src):
            err_msg = f"Invalid --source-dir '{explicit_src}': not an agyis-harness source checkout."
            if getattr(args, "json", False):
                print(json.dumps({"success": False, "error": err_msg, "source_dir": str(cand_src)}, indent=2))
            else:
                sys.stderr.write(theme.badge("FAIL", err_msg, stream=sys.stderr) + "\n")
            return 1
        resolved_source_dir = cand_src
    elif getattr(args, "symlink", False) and is_packaged_wheel_install():
        resolved_source_dir = detect_cwd_source_checkout()

    installer = PluginInstaller(source_dir=resolved_source_dir, bin_dir=bin_dir)
    is_wheel_pkg = is_packaged_wheel_install(installer.source_dir)

    wheel_fallback_notice: Optional[str] = None
    if getattr(args, "wheel", False):
        if is_wheel_pkg:
            mode = DeliveryMode.COPY
            wheel_fallback_notice = (
                "Already running from a packaged wheel install; "
                "falling back from --wheel to --copy mode."
            )
        else:
            mode = DeliveryMode.WHEEL
    elif getattr(args, "copy", False):
        mode = DeliveryMode.COPY
    elif getattr(args, "symlink", False):
        mode = DeliveryMode.SYMLINK
    elif getattr(args, "global_install", False):
        mode = DeliveryMode.COPY if is_wheel_pkg else DeliveryMode.WHEEL
    else:
        mode = DeliveryMode.COPY if is_wheel_pkg else DeliveryMode.SYMLINK
    target_dir = Path(args.target) if getattr(args, "target", None) else None
    all_surfaces = getattr(args, "all_surfaces", False)
    result = installer.install(
        mode=mode,
        dry_run=getattr(args, "dry_run", False),
        target_dir=target_dir,
        all_surfaces=all_surfaces,
    )

    rea_enabled = bool(getattr(args, "rea", False))  # agyis: no-mutant (covered by test_rea_doctor.py)
    rea_mcp_configured = False
    rea_mcp_errors: List[str] = []
    rea_skill_provisioned = False
    if rea_enabled and result.success and not getattr(args, "dry_run", False):
        from harness.runtime.healing import provision_rea_skill
        from harness.runtime.tool_checks import configure_rea_mcp_server

        configured_paths, rea_mcp_errors = configure_rea_mcp_server()
        rea_mcp_configured = bool(configured_paths)

        from harness.utils.context import get_config_dir

        global_skills = get_config_dir() / "skills"
        prov = provision_rea_skill(global_skills, link=True, allow_download=False)
        rea_skill_provisioned = bool(prov)

    env_plugin_override = (os.environ.get("AGYIS_PLUGINS_DIR") or "").strip()
    live_targets = {get_default_plugin_dir().resolve(), DEFAULT_PLUGIN_DIR.resolve()}
    is_live_plugin_target = (
        (target_dir is None and not env_plugin_override)
        or (target_dir is not None and target_dir.expanduser().resolve() in live_targets)
    )
    daemon_restart: Optional[Dict[str, Any]] = None
    if (
        result.success
        and not getattr(args, "dry_run", False)
        and (sys.platform.startswith("linux") or sys.platform == "darwin")
        and not getattr(args, "no_restart", False)
        and is_live_plugin_target
    ):
        from harness.telemetry.sync.systemd import try_restart_service

        daemon_restart = try_restart_service()

    if getattr(args, "json", False):
        payload: Dict[str, Any] = {
            "success": result.success,
            "mode": result.mode,
            "target_dir": str(result.target_dir),
            "source_dir": str(result.source_dir),
            "items_installed": result.items_installed,
            "message": result.message,
            "rea": rea_enabled,
            "rea_mcp_configured": rea_mcp_configured,
        }
        if rea_enabled:
            payload["rea_skill_provisioned"] = rea_skill_provisioned
        if rea_mcp_errors:
            payload["rea_mcp_errors"] = rea_mcp_errors
        if wheel_fallback_notice:
            payload["notice"] = wheel_fallback_notice
        if daemon_restart is not None:
            payload["daemon_restart"] = daemon_restart
        print(json.dumps(payload, indent=2))
        return 0 if result.success else 1

    if result.success:
        if wheel_fallback_notice:
            print(theme.badge("INFO", wheel_fallback_notice))
        print(theme.badge("PASS", result.message))
        if daemon_restart and daemon_restart.get("restarted"):
            print("  • Sync Daemon: Restarted agyis-sync.service")
        if rea_enabled:
            if getattr(args, "dry_run", False):
                print("  • REA: Would configure global Reverse Engineer Anything MCP server (~/.gemini/config/mcp_config.json)")
            elif rea_mcp_configured:
                print("  • REA: Configured global Reverse Engineer Anything MCP server (~/.gemini/config/mcp_config.json)")
            else:
                err_detail = f" ({'; '.join(rea_mcp_errors)})" if rea_mcp_errors else ""
                print(f"  • REA: Failed to configure MCP server{err_detail}")
        if not getattr(args, "dry_run", False):
            print(
                "  • Next Step: Reload Antigravity Desktop "
                "(Cmd/Ctrl+Shift+P -> Reload Window, or restart Desktop) "
                "so newly installed hooks, skills, themes, sidecar, and MCP tools activate."
            )
        return 0
    else:
        sys.stderr.write(theme.badge("FAIL", f"Error: {result.message}", stream=sys.stderr) + "\n")
        return 1


def cmd_uninstall(args: argparse.Namespace) -> int:
    """Uninstalls the Agyis harness global plugin."""
    bin_dir = Path(args.bin_dir) if getattr(args, "bin_dir", None) else None
    installer = PluginInstaller(bin_dir=bin_dir)
    target_dir = Path(args.target) if getattr(args, "target", None) else None
    result = installer.uninstall(
        dry_run=getattr(args, "dry_run", False), target_dir=target_dir
    )

    if getattr(args, "json", False):
        print(
            json.dumps(
                {
                    "success": result.success,
                    "mode": result.mode,
                    "target_dir": str(result.target_dir),
                    "source_dir": str(result.source_dir),
                    "items_installed": result.items_installed,
                    "message": result.message,
                },
                indent=2,
            )
        )
        return 0 if result.success else 1

    if result.success:
        print(theme.badge("PASS", result.message))
        return 0
    else:
        sys.stderr.write(theme.badge("FAIL", f"Error: {result.message}", stream=sys.stderr) + "\n")
        return 1

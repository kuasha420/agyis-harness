#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Agyis Harness for Google Antigravity™ (Unified Developer CLI).
Agyis Harness runtime for Google Antigravity™.

Primary console entrypoint for the Agyis Harness runtime:
- agyis doctor: Workstation runtime diagnostic & auto-healing
- agyis hook <name>: Deterministic lifecycle hook execution
- agyis test: Test suite discovery & verification
- agyis audit [stage]: Empirical telemetry lab runner
- agyis status: System & customization health overview
- agyis remote: Remote execution, streaming & triage
- agyis subagents: Active subagents & context health gauge
"""

from __future__ import annotations

import sys

if __name__ == "__main__" and sys.version_info < (3, 12):  # agyis: no-mutant py39 bootstrap guard unreachable on CPython >=3.12
    from harness.py_bootstrap import maybe_reexec_python312

    maybe_reexec_python312(module_name="harness.cli")  # agyis: no-mutant py39 bootstrap guard unreachable on CPython >=3.12

import argparse
import importlib
import io
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import harness
from harness.cli_deprecations import maybe_emit_cli_deprecation
from harness.cli_parsers_core import register_core_parsers
from harness.cli_parsers_ops import register_ops_parsers
from harness.commands.code import register_code_parser
from harness.utils.stdio import ensure_utf8_stdio

_LAZY_EXPORTS: Dict[str, Tuple[str, str]] = {
    "cmd_doctor": ("harness.commands.doctor", "cmd_doctor"),
    "cmd_hook": ("harness.commands.hook", "cmd_hook"),
    "cmd_test": ("harness.commands.test", "cmd_test"),
    "cmd_audit": ("harness.commands.audit", "cmd_audit"),
    "cmd_auth": ("harness.commands.auth", "cmd_auth"),
    "cmd_sync": ("harness.commands.sync", "cmd_sync"),
    "cmd_rules": ("harness.commands.rules", "cmd_rules"),
    "cmd_skills": ("harness.commands.skills", "cmd_skills"),
    "cmd_agents": ("harness.commands.agents", "cmd_agents"),
    "cmd_subagents": ("harness.commands.subagents", "cmd_subagents"),
    "cmd_remote": ("harness.commands.remote", "cmd_remote"),
    "cmd_status": ("harness.commands.status", "cmd_status"),
    "cmd_init": ("harness.commands.init", "cmd_init"),
    "cmd_harmonize": ("harness.commands.harmonize", "cmd_harmonize"),
    "cmd_onboard": ("harness.commands.onboard", "cmd_onboard"),
    "cmd_install": ("harness.commands.install", "cmd_install"),
    "cmd_uninstall": ("harness.commands.install", "cmd_uninstall"),
    "cmd_upgrade": ("harness.commands.upgrade", "cmd_upgrade"),
    "cmd_verify": ("harness.commands.verify", "cmd_verify"),
    "cmd_gui": ("harness.commands.gui", "cmd_gui"),
    "cmd_release": ("harness.commands.release", "cmd_release"),
    "cmd_checkpoint": ("harness.commands.checkpoint", "cmd_checkpoint"),
    "cmd_cockpit": ("harness.commands.cockpit", "cmd_cockpit"),
    "cmd_clean": ("harness.commands.clean", "cmd_clean"),
    "cmd_crosstalk": ("harness.commands.crosstalk", "cmd_crosstalk"),
    "cmd_summarize": ("harness.commands.summarize", "cmd_summarize"),
    "cmd_project": ("harness.commands.project", "cmd_project"),
    "cmd_flags": ("harness.commands.flags", "cmd_flags"),
    "cmd_fleet": ("harness.commands.fleet", "cmd_fleet"),
    "cmd_automation": ("harness.commands.automation", "cmd_automation"),
    "cmd_workflow": ("harness.commands.workflow", "cmd_workflow"),
    "cmd_regent": ("harness.commands.regent", "cmd_regent"),
    "cmd_code": ("harness.commands.code", "cmd_code"),
    "cmd_re": ("harness.commands.re", "main"),
    "cmd_ext": ("harness.commands.ext", "main"),
    "discover_workspace_commands": ("harness.runtime.extensions", "discover_workspace_commands"),
    "execute_extension_command": ("harness.runtime.extensions", "execute_extension_command"),
}

_SUBCOMMAND_ATTRS: Dict[str, str] = {
    "doctor": "cmd_doctor",
    "hook": "cmd_hook",
    "test": "cmd_test",
    "audit": "cmd_audit",
    "auth": "cmd_auth",
    "sync": "cmd_sync",
    "rules": "cmd_rules",
    "skills": "cmd_skills",
    "agents": "cmd_agents",
    "subagents": "cmd_subagents",
    "remote": "cmd_remote",
    "status": "cmd_status",
    "init": "cmd_init",
    "harmonize": "cmd_harmonize",
    "onboard": "cmd_onboard",
    "install": "cmd_install",
    "uninstall": "cmd_uninstall",
    "upgrade": "cmd_upgrade",
    "verify": "cmd_verify",
    "gui": "cmd_gui",
    "release": "cmd_release",
    "checkpoint": "cmd_checkpoint",
    "cockpit": "cmd_cockpit",
    "clean": "cmd_clean",
    "crosstalk": "cmd_crosstalk",
    "summarize": "cmd_summarize",
    "project": "cmd_project",
    "flags": "cmd_flags",
    "fleet": "cmd_fleet",
    "automation": "cmd_automation",
    "workflow": "cmd_workflow",
    "regent": "cmd_regent",
    "code": "cmd_code",
}


def __getattr__(name: str) -> Any:
    spec = _LAZY_EXPORTS.get(name)
    if spec is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    mod_name, attr_name = spec
    value = getattr(importlib.import_module(mod_name), attr_name)
    globals()[name] = value
    return value


def __dir__() -> List[str]:
    return sorted(set(globals()) | set(_LAZY_EXPORTS))


def _resolve_export(name: str) -> Any:
    val = globals().get(name)
    if val is not None:
        return val
    return __getattr__(name)

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MATRIX = Path(__file__).resolve().parent / "runtime" / "matrix.json"
DEFAULT_DB: Optional[Path] = None
_TEST_WORKSPACE_ROOT: Optional[Path] = None


def build_parser(prog: str = "agyis") -> argparse.ArgumentParser:
    """Build the top-level argument parser for the Agyis harness CLI."""
    parser = argparse.ArgumentParser(
        prog=prog,
        description="Agyis Harness for Google Antigravity™ — Unified Developer CLI (Antigravity Immune System)",
    )
    parser.add_argument(
        "-v", "--version", action="version", version=f"agyis-harness {harness.__version__}"
    )

    subparsers = parser.add_subparsers(dest="subcommand", help="Available subcommands")
    register_core_parsers(subparsers)
    register_ops_parsers(subparsers)
    register_code_parser(subparsers)
    from harness.commands.fleet import register_fleet_parser
    from harness.commands.onboard_remote import register_onboard_remote_flags

    register_fleet_parser(subparsers)
    if "onboard" in subparsers.choices:
        register_onboard_remote_flags(subparsers.choices["onboard"])
    return parser


def _silence_broken_pipe() -> None:
    """Safely redirect stdout after downstream pipe closure to prevent teardown tracebacks."""
    try:
        if sys.stdout is sys.__stdout__:
            fd = sys.stdout.fileno()
            devnull_fd = os.open(os.devnull, os.O_WRONLY)
            try:
                os.dup2(devnull_fd, fd)
            finally:
                os.close(devnull_fd)
        else:
            sys.stdout = io.StringIO()
    except (OSError, ValueError, AttributeError):
        pass


def main(
    argv: Optional[List[str]] = None,
    prog: Optional[str] = None,
) -> int:
    """Main CLI dispatch entrypoint for Agyis harness."""
    ensure_utf8_stdio()
    if prog is None:
        prog = "agyis"

    reserved_subcommands = set(_SUBCOMMAND_ATTRS.keys()) | {"re", "ext"}

    try:
        raw_argv = sys.argv[1:] if argv is None else list(argv)
        if raw_argv and not raw_argv[0].startswith("-"):
            first_tok = raw_argv[0]
            if first_tok == "re":
                rc = _resolve_export("cmd_re")(raw_argv[1:])
                if hasattr(sys.stdout, "flush"):
                    sys.stdout.flush()
                return rc
            if first_tok == "ext":
                maybe_emit_cli_deprecation("ext", raw_argv)
                rc = _resolve_export("cmd_ext")(raw_argv[1:])
                if hasattr(sys.stdout, "flush"):
                    sys.stdout.flush()
                return rc
            # Check if first token matches a workspace extension command (never shadow built-ins)
            if first_tok not in reserved_subcommands:
                exts = _resolve_export("discover_workspace_commands")()
                if first_tok in exts:
                    rc = _resolve_export("execute_extension_command")(exts[first_tok], raw_argv[1:])
                    if hasattr(sys.stdout, "flush"):
                        sys.stdout.flush()
                    return rc

        parser = build_parser(prog=prog)
        args = parser.parse_args(argv)

        if not args.subcommand:
            parser.print_help()
            rc = 0
        elif args.subcommand == "re":
            rc = _resolve_export("cmd_re")(getattr(args, "re_args", []))
        elif args.subcommand == "ext":
            maybe_emit_cli_deprecation("ext", raw_argv)
            rc = _resolve_export("cmd_ext")(getattr(args, "ext_args", []))
        else:
            maybe_emit_cli_deprecation(args.subcommand, raw_argv)
            handler_attr = _SUBCOMMAND_ATTRS.get(args.subcommand)
            rc = _resolve_export(handler_attr)(args) if handler_attr else 0

        if hasattr(sys.stdout, "flush"):
            sys.stdout.flush()
        return rc
    except BrokenPipeError:
        _silence_broken_pipe()
        return 0


__all__ = [
    "DEFAULT_DB",
    "DEFAULT_MATRIX",
    "REPO_ROOT",
    "build_parser",
    "main",
]


if __name__ == "__main__":
    sys.exit(main())

# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
v2.3.x Non-Breaking CLI Verb Deprecation Registry (Decision A6: 35 -> 18 in v3.0).

Maps the 17 top-level subcommands slated for nesting in v3.0 to their canonical
replacements without removing or altering any registered parser in v2.3.x.
"""

from __future__ import annotations

import os
import sys
from typing import Dict, Optional, Sequence, TextIO

CORE_CLI_VERBS: frozenset[str] = frozenset({
    "agents",
    "audit",
    "checkpoint",
    "clean",
    "code",
    "crosstalk",
    "doctor",
    "fleet",
    "harmonize",
    "hook",
    "onboard",
    "re",
    "regent",
    "release",
    "status",
    "sync",
    "test",
    "verify",
})

DEPRECATED_TOP_LEVEL_VERBS: Dict[str, str] = {
    # Under onboard (5)
    "init": "onboard init",
    "install": "onboard install",
    "uninstall": "onboard uninstall",
    "upgrade": "onboard upgrade",
    "project": "onboard project",
    # Under audit / status (5)
    "flags": "status flags",
    "rules": "audit rules",
    "skills": "audit skills",
    "subagents": "status subagents",
    "summarize": "status summarize",
    # Under fleet (7)
    "remote": "fleet remote",
    "auth": "fleet auth",
    "automation": "fleet automation",
    "cockpit": "fleet cockpit",
    "workflow": "fleet workflow",
    "gui": "fleet gui",
    "ext": "fleet ext",
}


def get_cli_deprecation_message(verb: str) -> Optional[str]:
    """Return the v3.0 deprecation notice for a deprecated top-level CLI verb, or None."""
    replacement = DEPRECATED_TOP_LEVEL_VERBS.get(str(verb or "").strip())
    if not replacement:
        return None
    return (
        f"[agyis deprecation] 'agyis {verb}' is deprecated and will nest under "
        f"'agyis {replacement}' in v3.0 (set AGYIS_QUIET_DEPRECATIONS=1 to silence)."
    )


def maybe_emit_cli_deprecation(
    verb: str,
    argv: Sequence[str],
    *,
    stream: Optional[TextIO] = None,
) -> Optional[str]:
    """Emit a single stderr notice for deprecated top-level verbs when safe and enabled.

    Emits strictly when:
    - ``verb`` is in ``DEPRECATED_TOP_LEVEL_VERBS``
    - ``--json``, ``-h``, and ``--help`` are absent from ``argv``
    - ``AGYIS_QUIET_DEPRECATIONS != "1"``
    - ``stream.isatty()`` is True OR ``AGYIS_DEPRECATION_WARNINGS == "1"``
    """
    msg = get_cli_deprecation_message(verb)
    if msg is None:
        return None
    if "--json" in argv or "-h" in argv or "--help" in argv:
        return None
    if os.environ.get("AGYIS_QUIET_DEPRECATIONS") == "1":
        return None

    target = stream if stream is not None else sys.stderr
    try:
        is_tty = bool(target.isatty()) if hasattr(target, "isatty") else False
    except (OSError, ValueError):
        is_tty = False
    if not (is_tty or os.environ.get("AGYIS_DEPRECATION_WARNINGS") == "1"):
        return None

    try:
        target.write(msg + "\n")
        if hasattr(target, "flush"):
            target.flush()
    except (OSError, ValueError):
        return None
    return msg


__all__ = [
    "CORE_CLI_VERBS",
    "DEPRECATED_TOP_LEVEL_VERBS",
    "get_cli_deprecation_message",
    "maybe_emit_cli_deprecation",
]

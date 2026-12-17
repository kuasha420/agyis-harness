# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Workspace toolchain, test-runner, command-dictionary, and license probing."""

from __future__ import annotations

from pathlib import Path
import re
from typing import Dict, Optional

from harness.delivery.workspace_commands import (  # noqa: F401
    _extract_markdown_command_description,
    _has_python_files,
    _parse_makefile_comment_descriptions,
    detect_test_command,
    extract_command_descriptions,
    extract_command_dictionary,
)

_PARSE_IO_ERRORS = (OSError, ValueError, KeyError, TypeError)

STANDARD_VERB_DESCRIPTIONS: Dict[str, str] = {
    "test": "Run complete project test suite",
    "test:rust": "Run Rust / Cargo test suite",
    "test:node": "Run Node / TypeScript test suite",
    "test:diff": "Run fast tests for uncommitted changes",
    "test:watch": "Run tests in interactive watch mode",
    "test:affected": "Run tests affected by recent changes",
    "test:full": "Run complete test verification suite",
    "test:pkg": "Run targeted package test suite",
    "build": "Build project artifacts",
    "build:rust": "Build Rust native binaries",
    "clippy": "Run Cargo Clippy linter",
    "lint:rust": "Run Cargo Clippy linter",
    "lint": "Code quality & linting checks",
    "dev": "Start local development server",
    "start": "Launch production runtime",
    "check": "Verification & type check",
    "typecheck": "Static type checking",
    "format": "Code style & formatting",
    "clean": "Clean build artifacts & caches",
    "install": "Install project dependencies",
    "all": "Build all targets",
    "vet": "Go static analysis",
    "run": "Run project executable",
    "verify": "Execute project verification gates",
    "tauri:build": "Build Tauri desktop package & binaries",
    "tauri:dev": "Launch Tauri desktop application in dev mode",
}


def detect_repository_license(workspace_dir: Path) -> Optional[str]:
    """
    Detects repository license identifier (e.g. 'MIT', 'Apache-2.0', 'BSD-3-Clause').
    Inspects in order:
    1. package.json ("license" field)
    2. pyproject.toml (project.license or tool.poetry.license)
    3. Cargo.toml (package.license)
    4. LICENSE / LICENSE.md / LICENSE.txt / COPYING (SPDX tag or standard header match)
    """
    ws = Path(workspace_dir).resolve()
    if not ws.exists():
        return None

    # 1. package.json
    pkg_json = ws / "package.json"
    if pkg_json.is_file():
        try:
            import json

            data = json.loads(pkg_json.read_text(encoding="utf-8"))
            lic = data.get("license")
            if isinstance(lic, str) and lic.strip():
                return lic.strip()
            if isinstance(lic, dict) and lic.get("type"):
                return str(lic["type"]).strip()
        except _PARSE_IO_ERRORS:
            pass

    # 2. pyproject.toml
    pyproj = ws / "pyproject.toml"
    if pyproj.is_file():
        try:
            import tomllib

            data = tomllib.loads(pyproj.read_text(encoding="utf-8"))
            proj = data.get("project", {})
            lic = proj.get("license")
            if isinstance(lic, str) and lic.strip():
                return lic.strip()
            if isinstance(lic, dict) and lic.get("text"):
                return str(lic["text"]).strip()
            poetry = data.get("tool", {}).get("poetry", {})
            if poetry.get("license"):
                return str(poetry["license"]).strip()
        except _PARSE_IO_ERRORS:
            pass

    # 3. Cargo.toml
    cargo = ws / "Cargo.toml"
    if cargo.is_file():
        try:
            content = cargo.read_text(encoding="utf-8")
            m = re.search(r'license\s*=\s*"([^"]+)"', content)
            if m:
                return m.group(1).strip()
        except _PARSE_IO_ERRORS:
            pass

    # 4. LICENSE / LICENSE.md / LICENSE.txt / COPYING
    for cand in [ws / "LICENSE", ws / "LICENSE.md", ws / "LICENSE.txt", ws / "COPYING"]:
        if cand.is_file():
            try:
                text = cand.read_text(encoding="utf-8", errors="replace")
                spdx_match = re.search(
                    r"SPDX-License-Identifier:\s*([^\r\n]+?)(?=\s*(?:-->|\*/|$))",
                    text,
                    re.IGNORECASE | re.MULTILINE,
                )
                if spdx_match:
                    return spdx_match.group(1).strip()
                if "MIT License" in text or "Permission is hereby granted, free of charge" in text:
                    return "MIT"
                if "Apache License" in text and ("Version 2.0" in text or "2.0" in text):
                    return "Apache-2.0"
                if "BSD 3-Clause" in text:
                    return "BSD-3-Clause"
                if "BSD 2-Clause" in text:
                    return "BSD-2-Clause"
                if "Mozilla Public License" in text:
                    return "MPL-2.0"
                if "GNU GENERAL PUBLIC LICENSE" in text:
                    if "Version 3" in text or "v3" in text:
                        return "GPL-3.0"
                    return "GPL-2.0"
                if "ISC License" in text or "permission to use, copy, modify, and/or distribute this software" in text.lower():
                    return "ISC"
            except (OSError, ValueError, KeyError, TypeError):
                pass

    return None


def adapt_spdx_license(text: str, target_license: str) -> str:
    """
    Replaces the SPDX-License-Identifier in text with target_license.
    Handles single, compound (e.g. 'MIT OR Apache-2.0'), parenthesized, and exception SPDX expressions.
    Example: '<!-- SPDX-License-Identifier: Apache-2.0 -->' -> '<!-- SPDX-License-Identifier: MIT -->'
    """
    if not target_license:
        return text
    return re.sub(
        r"(SPDX-License-Identifier:\s*)[^\r\n]+?(?=\s*(?:-->|\*/|$))",
        rf"\g<1>{target_license}",
        text,
        flags=re.MULTILINE,
    )


def format_command_dictionary(
    cmd_dict: Dict[str, str],
    descriptions: Optional[Dict[str, str]] = None,
    workspace_dir: Optional[Path] = None,
) -> str:
    """Formats the command dictionary into Prettier-clean shell code block annotations."""
    if not cmd_dict:
        return ""
    inferred_desc: Dict[str, str] = {}
    if workspace_dir:
        inferred_desc = extract_command_descriptions(workspace_dir)
    if descriptions:
        inferred_desc.update(descriptions)

    lines = ["# ◆ Project Verification & Native Toolchain"]
    for verb, cmd in cmd_dict.items():
        cmd_clean = " ".join(str(cmd).split())
        if not cmd_clean:
            continue
        desc = inferred_desc.get(verb) or STANDARD_VERB_DESCRIPTIONS.get(verb, f"Execute {verb}")
        desc_clean = " ".join(str(desc).split())
        lines.append(f"{cmd_clean:<46} # {desc_clean}".rstrip())
    return "\n".join(lines)


def normalize_tagged_rules(text: str) -> str:
    """Normalizes Markdown whitespace, blank lines, and emphasis for idempotent tagged block diffing."""
    norm_lines: list[str] = []
    in_fence = False
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        cleaned = line.rstrip(" \t")
        stripped = cleaned.strip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            norm_lines.append(cleaned)
            continue
        if not in_fence:
            parts = re.split(r"(`+[^`]*`+)", cleaned)
            for idx in range(0, len(parts), 2):
                parts[idx] = re.sub(
                    r"(?<![*\\])\*([^\s*][^*\n]*?[^\s*]|[^\s*])\*(?!\*)",
                    r"_\1_",
                    parts[idx],
                )
            cleaned = "".join(parts)
        norm_lines.append(cleaned)
    norm = "\n".join(norm_lines).strip()
    return re.sub(r"\n{3,}", "\n\n", norm)

# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Workspace test-runner, command-dictionary, and command-description extraction."""

from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any, Dict, Optional

_PARSE_IO_ERRORS = (OSError, ValueError, KeyError, TypeError)

_NODE_PRIORITY_VERBS = (
    "test", "build", "lint", "dev", "start", "check", "format", "typecheck", "clean", "verify",
    "test:diff", "test:watch", "test:affected", "test:full", "test:pkg", "test:rust", "test:node",
    "clippy", "tauri:build", "tauri:dev",
)

_COMMON_MAKE_TARGETS = (
    "test", "build", "lint", "check", "clean", "all", "install", "dev", "run", "format",
)

_RESERVED_CLI_NAMES = frozenset({
    "doctor", "hook", "test", "audit", "rules", "skills", "agents", "subagents",
    "status", "remote", "auth", "sync", "init", "harmonize", "onboard", "install",
    "uninstall", "verify", "gui", "cockpit", "checkpoint", "router", "ladder",
    "crosstalk", "clean", "project", "release", "re", "ext",
})


def _has_python_files(dir_path: Path) -> bool:
    """Returns True if directory contains at least one Python (.py) file."""
    if not dir_path.is_dir():
        return False
    try:
        for p in dir_path.glob("*.py"):
            if p.is_file():
                return True
        for p in dir_path.rglob("*.py"):
            if p.is_file():
                return True
        return False
    except OSError:
        return False


def _detect_python_runner_prefix(ws: Path) -> str:
    """Detects the Python package manager runner prefix (poetry/uv/pipenv) if present."""
    if (ws / "poetry.lock").is_file():
        return "poetry run "
    if (ws / "uv.lock").is_file():
        return "uv run "
    if (ws / "Pipfile.lock").is_file() or (ws / "Pipfile").is_file():
        return "pipenv run "
    return ""


def _has_pytest_configured(ws: Path) -> bool:
    """Checks pyproject.toml, pytest.ini, setup.cfg, setup.py, and requirements*.txt for pytest."""
    pyproj = ws / "pyproject.toml"
    if pyproj.is_file():
        try:
            import tomllib

            toml_data = tomllib.loads(pyproj.read_text(encoding="utf-8", errors="replace"))
            if isinstance(toml_data, dict):
                tools = toml_data.get("tool", {})
                if isinstance(tools, dict) and "pytest" in tools:
                    return True
        except _PARSE_IO_ERRORS:
            pass
        try:
            pyproj_text = pyproj.read_text(encoding="utf-8", errors="replace")
            if re.search(r"['\"]pytest(?:[<>=!~].*)?['\"]", pyproj_text) or re.search(
                r"(?im)^\s*pytest\s*=", pyproj_text
            ):
                return True
        except OSError:
            pass

    if (ws / "pytest.ini").is_file():
        return True

    setup_cfg = ws / "setup.cfg"
    if setup_cfg.is_file():
        try:
            cfg_text = setup_cfg.read_text(encoding="utf-8", errors="replace")
            if re.search(r"(?im)^\s*\[(?:tool:)?pytest\]", cfg_text) or re.search(
                r"(?im)^\s*pytest\b", cfg_text
            ):
                return True
        except OSError:
            pass

    setup_py = ws / "setup.py"
    if setup_py.is_file():
        try:
            setup_text = setup_py.read_text(encoding="utf-8", errors="replace")
            if re.search(r"\bpytest\b", setup_text, re.IGNORECASE):
                return True
        except OSError:
            pass

    req_candidates = (
        ws / "requirements.txt",
        ws / "requirements-dev.txt",
        ws / "test-requirements.txt",
        ws / "requirements_dev.txt",
        ws / "requirements_test.txt",
        ws / "requirements" / "test.txt",
        ws / "requirements" / "dev.txt",
    )
    for req_f in req_candidates:
        if req_f.is_file():
            try:
                req_text = req_f.read_text(encoding="utf-8", errors="replace")
                if re.search(r"(?im)^\s*pytest\b", req_text):
                    return True
            except OSError:
                pass

    return False


def detect_test_command(workspace_path: Path | str) -> Optional[str]:
    """
    Detects the native test command for a Python workspace (GAP-06, GAP-07).

    Inspects in order:
    1. pyproject.toml: [tool.pytest] or pytest in dependencies
    2. pytest.ini
    3. setup.cfg: content check for [tool:pytest], [pytest], or pytest
    4. setup.py: content check for pytest
    5. requirements*.txt: content check for pytest
    6. tests/ or test/ directory: fallback to standard unittest discovery if .py files present

    Returns the executable test command (with package manager prefix if detected) or None.
    """
    ws = Path(workspace_path).resolve()
    if not ws.exists() or not ws.is_dir():
        return None

    prefix = _detect_python_runner_prefix(ws)
    if _has_pytest_configured(ws):
        return f"{prefix}pytest"

    if _has_python_files(ws / "tests"):
        return f"{prefix}python3 -m unittest discover -s tests -v"
    if _has_python_files(ws / "test"):
        return f"{prefix}python3 -m unittest discover -s test -v"

    return None


def _detect_node_package_manager(ws: Path) -> str:
    """Detects the Node.js package manager from lockfiles/workspace manifests."""
    if (ws / "pnpm-lock.yaml").is_file() or (ws / "pnpm-workspace.yaml").is_file():
        return "pnpm"
    if (ws / "yarn.lock").is_file():
        return "yarn"
    if (ws / "bun.lockb").is_file() or (ws / "bun.lock").is_file():
        return "bun"
    return "npm"


def _format_node_script_cmd(pm: str, script_name: str) -> str:
    """Formats a package.json script invocation for the detected package manager."""
    if pm == "pnpm":
        return f"pnpm {script_name}"
    if pm == "yarn":
        return f"yarn {script_name}"
    if pm == "bun":
        return "bun test" if script_name == "test" else f"bun run {script_name}"
    if script_name in ("test", "start"):
        return f"npm {script_name}"
    return f"npm run {script_name}"


def _extract_node_commands(ws: Path, commands: Dict[str, str]) -> None:
    """Extracts commands from package.json scripts."""
    pkg_json = ws / "package.json"
    if not pkg_json.is_file():
        return
    try:
        data = json.loads(pkg_json.read_text(encoding="utf-8"))
        raw_scripts = data.get("scripts", {})
        if not isinstance(raw_scripts, dict):
            return
        pm = _detect_node_package_manager(ws)
        for v in _NODE_PRIORITY_VERBS:
            if v in raw_scripts and v not in commands:
                commands[v] = _format_node_script_cmd(pm, v)
        for k in raw_scripts:
            if k not in commands and len(commands) < 24:
                commands[k] = _format_node_script_cmd(pm, k)
    except _PARSE_IO_ERRORS:
        pass


def _extract_python_commands(ws: Path, commands: Dict[str, str]) -> None:
    """Extracts Python test, lint, format, and typecheck commands."""
    pyproj = ws / "pyproject.toml"
    setup_cfg = ws / "setup.cfg"
    has_py_manifest = any(
        (ws / fname).is_file()
        for fname in (
            "pyproject.toml",
            "setup.py",
            "setup.cfg",
            "requirements.txt",
            "requirements-dev.txt",
            "test-requirements.txt",
            "pytest.ini",
            "Pipfile",
            "Pipfile.lock",
            "poetry.lock",
            "uv.lock",
        )
    )
    has_py_tests = _has_python_files(ws / "tests") or _has_python_files(ws / "test")
    if not (has_py_manifest or has_py_tests):
        return

    prefix = _detect_python_runner_prefix(ws)
    tools: Dict[str, Any] = {}
    if pyproj.is_file():
        try:
            import tomllib

            toml_data = tomllib.loads(pyproj.read_text(encoding="utf-8"))
            tools = toml_data.get("tool", {}) if isinstance(toml_data, dict) else {}
        except _PARSE_IO_ERRORS:
            pass

    if "test" not in commands:
        test_cmd = detect_test_command(ws)
        if test_cmd:
            commands["test"] = test_cmd

    cfg_text = ""
    if setup_cfg.is_file():
        try:
            cfg_text = setup_cfg.read_text(encoding="utf-8", errors="replace")
        except OSError:
            pass

    has_ruff = "ruff" in tools or (ws / "ruff.toml").is_file() or (ws / ".ruff.toml").is_file()
    if "lint" not in commands:
        if has_ruff:
            commands["lint"] = f"{prefix}ruff check ."
        elif "flake8" in tools or (ws / ".flake8").is_file() or "[flake8]" in cfg_text:
            commands["lint"] = f"{prefix}flake8"

    if "format" not in commands:
        if has_ruff:
            commands["format"] = f"{prefix}ruff format ."
        elif "black" in tools or (ws / ".black").is_file():
            commands["format"] = f"{prefix}black ."

    if "check" not in commands and "typecheck" not in commands:
        if "mypy" in tools or (ws / "mypy.ini").is_file() or (ws / ".mypy.ini").is_file() or "[mypy" in cfg_text:
            commands["check"] = f"{prefix}mypy ."
        elif "pyright" in tools or (ws / "pyrightconfig.json").is_file():
            commands["check"] = f"{prefix}pyright"


def _extract_rust_commands(ws: Path, commands: Dict[str, str]) -> None:
    """Extracts Cargo commands for root, src-tauri, or native Rust manifests."""
    if (ws / "Cargo.toml").is_file():
        if "test" not in commands:
            commands["test"] = "cargo test"
        elif "test:rust" not in commands:
            commands["test:rust"] = "cargo test"

        if "build" not in commands:
            commands["build"] = "cargo build"
        elif "build:rust" not in commands:
            commands["build:rust"] = "cargo build"

        if "lint" not in commands:
            commands["lint"] = "cargo clippy"
        elif "lint:rust" not in commands and "clippy" not in commands:
            commands["lint:rust"] = "cargo clippy"
        return

    for rel_dir in ("src-tauri", "native"):
        if (ws / rel_dir / "Cargo.toml").is_file():
            manifest_arg = f"--manifest-path {rel_dir}/Cargo.toml"
            if "test" not in commands:
                commands["test"] = f"cargo test {manifest_arg}"
            if "test:rust" not in commands:
                commands["test:rust"] = f"cargo test {manifest_arg}"

            if "build" not in commands:
                commands["build"] = f"cargo build {manifest_arg}"
            if "build:rust" not in commands:
                commands["build:rust"] = f"cargo build {manifest_arg}"

            if "clippy" not in commands and "lint:rust" not in commands:
                commands["lint:rust"] = f"cargo clippy {manifest_arg}"
            if "lint" not in commands:
                commands["lint"] = f"cargo clippy {manifest_arg}"
            return


def _extract_go_commands(ws: Path, commands: Dict[str, str]) -> None:
    """Extracts Go toolchain commands when go.mod is present."""
    if not (ws / "go.mod").is_file():
        return
    if "test" not in commands:
        commands["test"] = "go test ./..."
    if "build" not in commands:
        commands["build"] = "go build ./..."
    if "vet" not in commands:
        commands["vet"] = "go vet ./..."


def _extract_makefile_commands(ws: Path, commands: Dict[str, str]) -> None:
    """Extracts Make targets from Makefile or makefile."""
    makefile = next((p for p in (ws / "Makefile", ws / "makefile") if p.is_file()), None)
    if makefile is None:
        return
    try:
        content = makefile.read_text(encoding="utf-8", errors="replace")
        targets = re.findall(r"^([a-zA-Z0-9_\.-]+)\s*:(?!=)", content, re.MULTILINE)
        valid_targets = [
            t
            for t in targets
            if not t.startswith(".") and not t.startswith("_") and "%" not in t
        ]
        for ct in _COMMON_MAKE_TARGETS:
            if ct in valid_targets and ct not in commands:
                commands[ct] = f"make {ct}"
        for t in valid_targets:
            if t not in commands and len(commands) < 24:
                commands[t] = f"make {t}"
    except _PARSE_IO_ERRORS:
        pass


def _extract_extension_and_slash_commands(ws: Path, commands: Dict[str, str]) -> None:
    """Extracts workspace extension commands (ADR-034) and .agents/commands/*.md slash commands."""
    try:
        from harness.runtime.extensions import discover_workspace_commands

        ext_cmds = discover_workspace_commands(ws)
        for name in sorted(ext_cmds):
            verb = name if name not in commands else f"ext:{name}"
            if verb not in commands and len(commands) < 32:
                commands[verb] = (
                    f"agyis ext run {name}" if name in _RESERVED_CLI_NAMES else f"agyis {name}"
                )
    except (ImportError, OSError):
        pass

    cmd_md_dir = ws / ".agents" / "commands"
    if cmd_md_dir.is_dir():
        try:
            for md_file in sorted(cmd_md_dir.glob("*.md")):
                stem = md_file.stem
                if not stem or stem.startswith(".") or stem == "manifest":
                    continue
                verb = f"/{stem}"
                if verb not in commands and len(commands) < 32:
                    commands[verb] = f"/{stem}"
        except OSError:
            pass


def extract_command_dictionary(workspace_dir: Path) -> Dict[str, str]:
    """
    Extracts an explicit project command dictionary from workspace configuration.

    Inspects in order:
    1. package.json scripts (Node / TypeScript)
    2. Python test runner configs (pyproject.toml, setup.py, setup.cfg, requirements.txt, tests/)
    3. Cargo.toml (Rust)
    4. go.mod (Go)
    5. Makefile targets (Systems / C / Shell)

    Returns a mapping of semantic actions/verbs (e.g. 'test', 'build', 'lint', 'dev')
    to their executable command strings (e.g. 'pnpm test', 'make build', 'pytest').
    """
    ws = Path(workspace_dir).resolve()
    if not ws.exists() or not ws.is_dir():
        return {}

    commands: Dict[str, str] = {}
    _extract_node_commands(ws, commands)
    _extract_python_commands(ws, commands)
    _extract_rust_commands(ws, commands)
    _extract_go_commands(ws, commands)
    _extract_makefile_commands(ws, commands)
    _extract_extension_and_slash_commands(ws, commands)
    return commands


def _extract_markdown_command_description(md_file: Path, stem: str) -> str:
    """Extract a concise description from a `.agents/commands/*.md` file."""
    try:
        text = md_file.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return f"Workspace command /{stem}"
    lines = text.splitlines()
    if lines and lines[0].strip() == "---":
        for line in lines[1:20]:
            s = line.strip()
            if s == "---":
                break
            m = re.match(r"^description\s*:\s*(.+)$", s, re.IGNORECASE)
            if m:
                val = m.group(1).strip().strip("'\"")
                if val and val not in (">-", "|"):
                    return val
    for line in lines[:20]:
        s = line.strip()
        if not s or s == "---" or s.startswith("<!--"):
            continue
        if s.startswith("#"):
            heading = s.lstrip("#").strip()
            if heading:
                return heading
        if not re.match(r"^[A-Za-z0-9_.-]+\s*:", s):
            return s[:100]
    return f"Workspace command /{stem}"


def _parse_makefile_comment_descriptions(content: str) -> Dict[str, str]:
    """Parse `target: ... ## <desc>` inline comments and preceding `#` comments from Makefile content."""
    descs: Dict[str, str] = {}
    pending_comments: list[str] = []
    for raw_line in content.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            pending_comments.clear()
            continue
        if stripped.startswith("#"):
            c = stripped.lstrip("#").strip()
            if (
                c
                and not c.startswith(("SPDX-", "Copyright"))
                and not set(c) <= {"=", "-", "*", "#"}
            ):
                pending_comments.append(c)
            continue
        if stripped.startswith(".PHONY:"):
            continue
        m = re.match(r"^([a-zA-Z0-9_\.-]+)\s*:(?!=)(.*)$", raw_line)
        if m:
            target = m.group(1)
            rest = m.group(2)
            if not target.startswith(".") and not target.startswith("_") and "%" not in target:
                inline_m = re.search(r"##\s*(.+)$", rest)
                if inline_m:
                    descs[target] = inline_m.group(1).strip()
                elif pending_comments:
                    descs[target] = pending_comments[-1]
            pending_comments.clear()
            continue
        pending_comments.clear()
    return descs


def _describe_node_scripts(ws: Path, descriptions: Dict[str, str]) -> None:
    """Infers semantic descriptions from package.json script bodies."""
    pkg_json = ws / "package.json"
    if not pkg_json.is_file():
        return
    try:
        data = json.loads(pkg_json.read_text(encoding="utf-8"))
        raw_scripts = data.get("scripts", {})
        if not isinstance(raw_scripts, dict):
            return
        for verb, script_cmd in raw_scripts.items():
            if not isinstance(script_cmd, str):
                continue
            cmd_lower = script_cmd.lower()
            if verb == "clean":
                if any(kw in cmd_lower for kw in ("pkill", "killall", "kill", "fuser", "taskkill", "zombie")):
                    descriptions["clean"] = "Terminate zombie sidecar/app processes"
                elif any(kw in cmd_lower for kw in ("rimraf", "rm -rf", "clean", "cache", "dist", "build")):
                    descriptions["clean"] = "Clean build artifacts & caches"
            elif verb == "dev":
                if any(kw in cmd_lower for kw in ("tauri dev", "electron", "flutter", "react-native")):
                    descriptions["dev"] = "Start local desktop/mobile development application"
            elif verb == "build" and "tauri build" in cmd_lower:
                descriptions["build"] = "Build application package & native binaries"
            elif verb == "install" and any(kw in cmd_lower for kw in ("/bin", "/usr", "~/.local", "cp ")):
                descriptions["install"] = "Install binary into system / user path"
    except _PARSE_IO_ERRORS:
        pass


def _describe_makefile_targets(ws: Path, descriptions: Dict[str, str]) -> None:
    """Infers semantic descriptions from Makefile comments and recipe heuristics."""
    makefile = next((p for p in (ws / "Makefile", ws / "makefile") if p.is_file()), None)
    if makefile is None:
        return
    try:
        content = makefile.read_text(encoding="utf-8", errors="replace")
        for target, comment_desc in _parse_makefile_comment_descriptions(content).items():
            if target not in descriptions and comment_desc:
                descriptions[target] = comment_desc
        target_matches = re.finditer(
            r"^([a-zA-Z0-9_\.-]+)\s*:(?!=)[^\n]*\n((?:[ \t]+[^\n]*\n?)*)",
            content,
            re.MULTILINE,
        )
        for m in target_matches:
            t = m.group(1)
            recipe = m.group(2).lower()
            if t == "clean" and "clean" not in descriptions:
                if any(kw in recipe for kw in ("pkill", "killall", "kill", "fuser", "zombie")):
                    descriptions["clean"] = "Terminate zombie processes & clean artifacts"
            elif t == "install" and "install" not in descriptions:
                if any(kw in recipe for kw in ("/bin", "/usr", "~/.local", "install -m", "cp ")):
                    descriptions["install"] = "Install binary into system path"
            elif t == "dev" and "dev" not in descriptions:
                if any(kw in recipe for kw in ("cargo run", "go run", "python", "watch")):
                    descriptions["dev"] = "Run local development instance"
    except _PARSE_IO_ERRORS:
        pass


def _describe_extension_and_slash_commands(ws: Path, descriptions: Dict[str, str]) -> None:
    """Populates descriptions for workspace extension commands and .agents/commands/*.md."""
    try:
        from harness.runtime.extensions import discover_workspace_commands

        for name, ext_cmd in discover_workspace_commands(ws).items():
            if ext_cmd.description:
                descriptions.setdefault(name, ext_cmd.description)
                descriptions.setdefault(f"ext:{name}", ext_cmd.description)
    except (ImportError, OSError):
        pass

    cmd_md_dir = ws / ".agents" / "commands"
    if cmd_md_dir.is_dir():
        try:
            for md_file in sorted(cmd_md_dir.glob("*.md")):
                stem = md_file.stem
                if not stem or stem.startswith(".") or stem == "manifest":
                    continue
                verb = f"/{stem}"
                if verb not in descriptions:
                    descriptions[verb] = _extract_markdown_command_description(md_file, stem)
        except OSError:
            pass


def extract_command_descriptions(workspace_dir: Path) -> Dict[str, str]:
    """
    Infers context-aware, semantic descriptions for commands based on actual script content.
    Prevents inaccurate static mappings (e.g. mapping 'clean' to cache cleaning when it terminates processes).
    """
    ws = Path(workspace_dir).resolve()
    if not ws.exists() or not ws.is_dir():
        return {}

    descriptions: Dict[str, str] = {}
    _describe_node_scripts(ws, descriptions)
    _describe_makefile_targets(ws, descriptions)
    _describe_extension_and_slash_commands(ws, descriptions)
    return descriptions

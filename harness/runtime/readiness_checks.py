# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Workspace environment readiness and database port collision checks (ADR-014 / ADR-016).
"""

from __future__ import annotations

import importlib.metadata
import importlib.util
import json
from pathlib import Path
import re
import sys
import tomllib
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent.parent

_PORT_DETECTOR_MOD = None


def _load_port_detector_module():
    global _PORT_DETECTOR_MOD
    if "detect_port_collision" in sys.modules and sys.modules["detect_port_collision"] is not None:
        return sys.modules["detect_port_collision"]
    if _PORT_DETECTOR_MOD is not None:
        return _PORT_DETECTOR_MOD

    candidates = [
        Path(__file__).resolve().parent.parent / "skills" / "db-ops" / "scripts" / "detect_port_collision.py",
        REPO_ROOT / "harness" / "skills" / "db-ops" / "scripts" / "detect_port_collision.py",
        REPO_ROOT / ".agents" / "skills" / "db-ops" / "scripts" / "detect_port_collision.py",
        Path.cwd() / "harness" / "skills" / "db-ops" / "scripts" / "detect_port_collision.py",
        Path.cwd() / ".agents" / "skills" / "db-ops" / "scripts" / "detect_port_collision.py",
    ]
    for cand in candidates:
        if cand.is_file():
            try:
                spec = importlib.util.spec_from_file_location("detect_port_collision", cand)
                if spec and spec.loader:
                    mod = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(mod)
                    _PORT_DETECTOR_MOD = mod
                    return mod
            except (ImportError, OSError, SyntaxError):
                continue
    return None


def _fallback_check_database_port(
    workspace_root: Optional[Path | str] = None,
    port: int = 5432,
) -> Dict[str, Any]:
    import socket

    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(0.5)
    in_use = False
    try:
        if s.connect_ex(("127.0.0.1", port)) == 0:
            in_use = True
    except OSError:
        in_use = False
    finally:
        s.close()

    if not in_use:
        return {
            "status": "PASS",
            "collision": False,
            "port": port,
            "owner": None,
            "free_port": port,
            "details": f"Port {port} is unbound and free for database binding.",
            "remediation": None,
        }

    return {
        "status": "WARNING",
        "collision": True,
        "port": port,
        "owner": None,
        "free_port": None,
        "details": f"Port {port} is active and occupied.",
        "remediation": f"Inspect active port {port} or rebind database configuration.",
    }


def check_database_port_conflicts(
    workspace_root: Optional[Path | str] = None,
    port: int = 5432,
) -> Dict[str, Any]:
    """
    Audits active database port (default 5432) for socket occupancy and foreign container collision (Issue #62).
    Returns dict with status ("PASS", "OK", "WARNING"), port, collision, owner, free_port, details, remediation.
    """
    mod = _load_port_detector_module()
    if mod is not None:
        try:
            res = mod.check_port_collision(port=port, workspace_root=workspace_root)
            script_status = res.get("status", "UNKNOWN")
            if script_status == "UNBOUND":
                status = "PASS"
            elif script_status == "SELF_OWNED":
                status = "OK"
            else:
                status = "WARNING"

            return {
                "status": status,
                "collision": bool(res.get("collision", script_status == "FOREIGN_COLLISION")),
                "port": port,
                "owner": res.get("owner"),
                "free_port": res.get("free_port"),
                "details": res.get("details", ""),
                "remediation": res.get("remediation"),
            }
        except Exception as exc:
            return {
                "status": "WARNING",
                "collision": False,
                "port": port,
                "owner": None,
                "free_port": None,
                "details": f"Error executing port collision check: {exc}",
                "remediation": None,
            }

    return _fallback_check_database_port(workspace_root=workspace_root, port=port)


def _detect_node_pm(ws: Path, pkg_data: Optional[Dict[str, Any]]) -> str:
    """Detect Node package manager from lockfiles or package.json packageManager."""
    for lf, pm in (("pnpm-lock.yaml", "pnpm"), ("yarn.lock", "yarn"), ("bun.lock", "bun"), ("bun.lockb", "bun"), ("package-lock.json", "npm")):
        if (ws / lf).is_file():
            return pm
    raw_pm = pkg_data.get("packageManager") if isinstance(pkg_data, dict) else None
    if isinstance(raw_pm, str) and raw_pm.strip():
        return raw_pm.strip().split("@", 1)[0].lower() or "npm"
    return "npm"


def _python_pkg_importable(ws: Path, pyproject_path: Path) -> bool:
    """Return True if pyproject.toml needs no env or its declared package is already installed."""
    try:
        data = tomllib.loads(pyproject_path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, tomllib.TOMLDecodeError, ValueError):
        return True
    if not isinstance(data, dict):
        return True
    proj_name = (data.get("project") or {}).get("name") or ((data.get("tool") or {}).get("poetry") or {}).get("name")
    if not isinstance(proj_name, str) or not proj_name.strip():
        return True
    raw_name = proj_name.strip()
    pkg_norm = re.sub(r"[-_.]+", "_", raw_name).lower()
    has_src = (ws / "src" / pkg_norm).is_dir()
    has_root = (ws / pkg_norm / "__init__.py").is_file() or (ws / pkg_norm).is_dir()
    if not has_src and not has_root:
        return True
    for dist_name in (raw_name, pkg_norm):
        try:
            importlib.metadata.distribution(dist_name)
            return True
        except importlib.metadata.PackageNotFoundError:
            continue
    return bool(has_src and importlib.util.find_spec(pkg_norm) is not None)


def check_workspace_readiness(
    workspace_root: Optional[Path | str] = None,
    git_root: Optional[Path | str] = None,
) -> Dict[str, Any]:
    """Read-only preflight audit for missing Node/Python environments and stale Husky v4 hooks."""
    ws = Path(workspace_root).resolve() if workspace_root is not None else Path.cwd().resolve()
    gr = Path(git_root).resolve() if git_root is not None else ws
    warnings: List[Dict[str, str]] = []
    pkg_data: Optional[Dict[str, Any]] = None
    if (ws / "package.json").is_file():
        try:
            parsed = json.loads((ws / "package.json").read_text(encoding="utf-8", errors="replace"))
            pkg_data = parsed if isinstance(parsed, dict) else None
        except (OSError, json.JSONDecodeError):
            pkg_data = None
    pm = _detect_node_pm(ws, pkg_data)
    has_deps = isinstance(pkg_data, dict) and any(isinstance(pkg_data.get(k), dict) and pkg_data[k] for k in ("dependencies", "devDependencies"))
    has_node_lock = any((ws / lf).is_file() for lf in ("pnpm-lock.yaml", "yarn.lock", "package-lock.json", "bun.lock", "bun.lockb"))
    has_node_modules = (ws / "node_modules").is_dir() or (
        gr != ws and (gr / "node_modules").is_dir()
    )
    if (has_deps or has_node_lock) and not has_node_modules:
        warnings.append({"code": "MISSING_NODE_MODULES", "message": f"Node dependencies declared or locked in {ws.name}, but 'node_modules/' is absent.", "remediation": f"Run '{pm} install' before running tests or builds."})
    pyproject = ws / "pyproject.toml"
    has_python_venv = (
        (ws / ".venv").is_dir()
        or (ws / "venv").is_dir()
        or (gr != ws and ((gr / ".venv").is_dir() or (gr / "venv").is_dir()))
    )
    if pyproject.is_file() and not has_python_venv:
        if (ws / "uv.lock").is_file() or (ws / "poetry.lock").is_file() or not _python_pkg_importable(ws, pyproject):
            warnings.append({"code": "MISSING_PYTHON_ENV", "message": f"Python project in {ws.name} has no '.venv/' or 'venv/' (or active editable install).", "remediation": "Run 'uv sync' or 'pip install -e .' to provision the Python environment."})
    hooks_dir = gr / ".git" / "hooks"
    if not hooks_dir.is_dir() and gr != ws and (ws / ".git" / "hooks").is_dir():
        hooks_dir = ws / ".git" / "hooks"
    if hooks_dir.is_dir() and not (hooks_dir / "husky.sh").is_file() and not (ws / "node_modules" / "husky").exists() and not (gr / "node_modules" / "husky").exists():
        stale_hooks = []
        try:
            hook_entries = sorted(hooks_dir.iterdir())
        except OSError:
            hook_entries = []
        for item in hook_entries:
            try:
                if item.is_file() and not item.name.endswith(".sample") and item.name != "husky.sh":
                    if "husky.sh" in item.read_text(encoding="utf-8", errors="replace")[:8192]:
                        stale_hooks.append(item.name)
            except OSError:
                continue
        if stale_hooks:
            warnings.append({"code": "STALE_HUSKY_V4_HOOK", "message": f"Stale Husky hook(s) ({', '.join(stale_hooks)}) reference 'husky.sh' without '.git/hooks/husky.sh' or 'node_modules/husky'; 'git commit' may fail.", "remediation": f"Run '{pm} install' before 'git commit', or pass '--no-verify' if husky is unused."})
    return {
        "status": "WARNING" if warnings else "OK",
        "workspace": str(ws),
        "git_root": str(gr),
        "warnings": warnings,
        "details": f"{len(warnings)} workspace readiness warning(s)." if warnings else "Workspace dependencies and hooks ready.",
    }

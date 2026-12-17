# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Workspace Stack, Role, and Monorepo Detection Helpers.

Detects coexisting language stacks, architectural roles, and monorepo
workspace members from project manifests in bounded, sub-second time.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any, Callable, Dict, List, Optional, Set, Tuple, Union


def _has_source_ext(root: Path, exts: Tuple[str, ...]) -> bool:
    """Check root and root/src (non-recursively) for files with given suffixes."""
    try:
        if any(p.is_file() and p.suffix in exts for p in root.iterdir()):
            return True
        src_dir = root / "src"
        if src_dir.is_dir():
            return any(p.is_file() and p.suffix in exts for p in src_dir.iterdir())
    except OSError:
        return False
    return False


def _detect_node_stack(root: Path) -> Optional[str]:
    """Detect TypeScript or JavaScript stack from root manifests and files."""
    if (root / "tsconfig.json").is_file():
        return "typescript"
    if (root / "jsconfig.json").is_file():
        return "javascript"
    if not (root / "package.json").is_file():
        return None

    is_ts = False
    try:
        pkg_data = json.loads((root / "package.json").read_text(encoding="utf-8"))
        deps = {
            **pkg_data.get("dependencies", {}),
            **pkg_data.get("devDependencies", {}),
        }
        if "typescript" in deps:
            is_ts = True
    except (OSError, ValueError, TypeError):
        pass

    if not is_ts and _has_source_ext(root, (".ts", ".tsx")):
        is_ts = True

    if is_ts:
        return "typescript"
    if _has_source_ext(root, (".js", ".jsx", ".mjs", ".cjs")):
        return "javascript"
    return "typescript"


def _detect_embedded_subproject_stacks(root: Path, add_fn: Callable[[str], None]) -> None:
    """Detect embedded polyglot subprojects (Tauri, native crates, backend/frontend, shell)."""
    if (root / "src-tauri" / "Cargo.toml").is_file():
        add_fn("rust")

    for native_cand in ("native", "src-native", "rust"):
        if (root / native_cand / "Cargo.toml").is_file():
            add_fn("rust")
            break

    backend_dir = root / "backend"
    if backend_dir.is_dir():
        if (backend_dir / "Cargo.toml").is_file():
            add_fn("rust")
        if (backend_dir / "pyproject.toml").is_file() or (backend_dir / "requirements.txt").is_file():
            add_fn("python")
        if (backend_dir / "go.mod").is_file():
            add_fn("go")
        if (backend_dir / "tsconfig.json").is_file() or (backend_dir / "package.json").is_file():
            add_fn("typescript")

    frontend_dir = root / "frontend"
    if frontend_dir.is_dir():
        if (frontend_dir / "tsconfig.json").is_file() or (frontend_dir / "package.json").is_file():
            add_fn("typescript")

    try:
        has_sh = any(p.is_file() and p.name.endswith(".sh") for p in root.iterdir())
        if not has_sh:
            for sub in ("bin", "scripts"):
                sub_p = root / sub
                if sub_p.is_dir() and any(
                    p.is_file() and p.name.endswith(".sh") for p in sub_p.iterdir()
                ):
                    has_sh = True
                    break
        if has_sh:
            add_fn("shell")
    except OSError:
        pass


def detect_workspace_stacks(
    workspace_root: Optional[Path] = None,
    subproject: Optional[Union[Path, str]] = None,
) -> List[str]:
    """
    Detects all coexisting workspace language stacks from project manifests across
    root and bounded embedded subprojects (e.g. Tauri src-tauri/Cargo.toml, native addons).

    Returns a list of detected language identifiers in priority order, e.g. ['typescript', 'rust'].
    Preserves sub-second execution benchmark by strictly avoiding recursive walks.
    """
    from harness.delivery.surfaces import find_workspace_root

    root = Path(workspace_root) if workspace_root else find_workspace_root()
    if subproject:
        root = (root / subproject).resolve()

    if not root.is_dir():
        return []

    detected: List[str] = []

    def _add(stack: str) -> None:
        if stack not in detected:
            detected.append(stack)

    node_stack = _detect_node_stack(root)
    if node_stack:
        _add(node_stack)

    if (
        (root / "pyproject.toml").is_file()
        or (root / "requirements.txt").is_file()
        or (root / "setup.py").is_file()
    ):
        _add("python")

    if (root / "Cargo.toml").is_file():
        _add("rust")

    if (root / "go.mod").is_file():
        _add("go")

    if (
        (root / "Makefile").is_file()
        or (root / "CMakeLists.txt").is_file()
        or (root / "meson.build").is_file()
        or (root / "flake.nix").is_file()
        or (root / "PKGBUILD").is_file()
    ):
        _add("systems")

    _detect_embedded_subproject_stacks(root, _add)
    return detected


def detect_workspace_stack(
    workspace_root: Optional[Path] = None,
    subproject: Optional[Union[Path, str]] = None,
) -> Optional[str]:
    """Detect workspace primary language stack from project files, with subproject and shell support."""
    stacks = detect_workspace_stacks(workspace_root=workspace_root, subproject=subproject)
    return stacks[0] if stacks else None


def _detect_role_from_package_json(root: Path) -> Tuple[Optional[str], bool, bool]:
    """Inspect package.json for mobile/desktop_gui roles or frontend/backend signals."""
    pkg_json = root / "package.json"
    if not pkg_json.is_file():
        return None, False, False
    has_frontend = False
    has_backend = False
    try:
        data = json.loads(pkg_json.read_text(encoding="utf-8"))
        deps = {
            **data.get("dependencies", {}),
            **data.get("devDependencies", {}),
        }
        deps_lower = {k.lower(): v for k, v in deps.items()}

        if (
            "react-native" in deps_lower
            or "expo" in deps_lower
            or (root / "android").is_dir()
            or (root / "ios").is_dir()
        ):
            return "mobile", False, False

        if "electron" in deps_lower or "@tauri-apps/api" in deps_lower:
            return "desktop_gui", False, False

        if any(f in deps_lower for f in ("next", "remix", "@remix-run/node", "nuxt", "@sveltejs/kit", "astro")):
            has_frontend = True
            has_backend = True

        if any(f in deps_lower for f in ("react", "react-dom", "vue", "svelte", "@angular/core", "solid-js", "preact")):
            has_frontend = True

        if any(
            b in deps_lower
            for b in (
                "express", "fastify", "@nestjs/core", "koa", "@prisma/client",
                "prisma", "typeorm", "sequelize", "mongoose", "pg", "mysql2", "knex", "sqlite3",
            )
        ):
            has_backend = True
    except (OSError, ValueError, TypeError):
        pass
    return None, has_frontend, has_backend


def _detect_role_from_python(root: Path) -> Tuple[Optional[str], bool]:
    """Inspect Python manifests for desktop_gui or backend signals."""
    py_text = ""
    for pf in (root / "pyproject.toml", root / "requirements.txt", root / "setup.py"):
        if pf.is_file():
            try:
                py_text += pf.read_text(encoding="utf-8", errors="replace").lower() + "\n"
            except (OSError, ValueError, TypeError):
                pass
    if not py_text:
        return None, False
    if any(gui in py_text for gui in ("pyqt5", "pyqt6", "pyside2", "pyside6", "kivy", "wxpython")):
        return "desktop_gui", False
    has_backend = any(
        be in py_text
        for be in ("fastapi", "django", "flask", "sqlalchemy", "alembic", "tortoise-orm", "psycopg", "databases", "sqlmodel", "peewee")
    )
    return None, has_backend


def _detect_role_from_go(root: Path) -> bool:
    """Inspect go.mod for backend framework/database signals."""
    go_mod = root / "go.mod"
    if not go_mod.is_file():
        return False
    try:
        go_text = go_mod.read_text(encoding="utf-8", errors="replace").lower()
        return any(
            be in go_text
            for be in (
                "gorm.io", "github.com/gin-gonic/gin", "github.com/jackc/pgx",
                "github.com/jmoiron/sqlx", "github.com/labstack/echo", "github.com/go-chi/chi", "github.com/lib/pq",
            )
        )
    except (OSError, ValueError, TypeError):
        return False


def _detect_role_from_rust(root: Path) -> Tuple[Optional[str], bool]:
    """Inspect Cargo.toml for desktop_gui or backend signals."""
    cargo = root / "Cargo.toml"
    if not cargo.is_file():
        return None, False
    try:
        cargo_text = cargo.read_text(encoding="utf-8", errors="replace").lower()
        if any(gui in cargo_text for gui in ("tauri", "egui", "iced", "slint")):
            return "desktop_gui", False
        has_backend = any(
            be in cargo_text for be in ("actix-web", "axum", "rocket", "diesel", "sqlx", "sea-orm")
        )
        return None, has_backend
    except (OSError, ValueError, TypeError):
        return None, False


def _detect_role_from_compose(root: Path) -> bool:
    """Inspect Docker Compose manifests for backend database/cache services."""
    for compose_name in ("docker-compose.yml", "compose.yaml", "docker-compose.yaml"):
        dc_file = root / compose_name
        if dc_file.is_file():
            try:
                dc_text = dc_file.read_text(encoding="utf-8", errors="replace").lower()
                if any(db in dc_text for db in ("postgres", "mysql", "mariadb", "mongo", "redis")):
                    return True
            except (OSError, ValueError, TypeError):
                pass
            break
    return False


def detect_workspace_role(
    workspace_root: Optional[Path] = None,
    subproject: Optional[Union[Path, str]] = None,
) -> Optional[str]:
    """
    Detects architectural role from manifests and dependencies.
    Returns: 'backend', 'frontend', 'fullstack', 'mobile', 'desktop_gui', or None.
    """
    from harness.delivery.surfaces import find_workspace_root

    root = Path(workspace_root) if workspace_root else find_workspace_root()
    if subproject:
        root = (root / subproject).resolve()

    if not root.is_dir():
        return None

    exact_role, has_frontend, has_backend = _detect_role_from_package_json(root)
    if exact_role:
        return exact_role

    py_role, py_backend = _detect_role_from_python(root)
    if py_role:
        return py_role
    has_backend = has_backend or py_backend

    if _detect_role_from_go(root):
        has_backend = True

    rust_role, rust_backend = _detect_role_from_rust(root)
    if rust_role:
        return rust_role
    has_backend = has_backend or rust_backend

    if _detect_role_from_compose(root):
        has_backend = True

    if has_frontend and has_backend:
        return "fullstack"
    if has_backend:
        return "backend"
    if has_frontend:
        return "frontend"
    return None


def _strip_yaml_comment(raw: str) -> str:
    """Strip unquoted YAML comments from a line."""
    in_sq = in_dq = False
    for idx, ch in enumerate(raw):
        if ch == "'" and not in_dq:
            in_sq = not in_sq
        elif ch == '"' and not in_sq:
            in_dq = not in_dq
        elif ch == "#" and not in_sq and not in_dq:
            return raw[:idx]
    return raw


def _parse_pnpm_workspace_packages(yaml_path: Path) -> List[str]:
    """Extract non-empty package globs from pnpm-workspace.yaml `packages:`."""
    try:
        lines = yaml_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    packages: List[str] = []
    in_packages = False
    for raw_line in lines:
        cleaned = _strip_yaml_comment(raw_line).rstrip()
        stripped = cleaned.strip()
        if not stripped:
            continue
        if not raw_line[0].isspace():
            if re.match(r"^packages\s*:", stripped):
                in_packages = True
                rest = stripped.split(":", 1)[1].strip()
                if rest.startswith("[") and rest.endswith("]"):
                    packages.extend(
                        v for v in (item.strip().strip("'\"").strip() for item in rest[1:-1].split(",")) if v
                    )
                    in_packages = False
                continue
            in_packages = False
            continue
        if in_packages and stripped.startswith("-"):
            val = stripped[1:].strip().strip("'\"").strip()
            if val:
                packages.append(val)
    return packages


def _read_toml_section(toml_path: Path, *keys: str) -> Optional[Dict[str, Any]]:
    """Read a nested TOML table if present and valid."""
    if not toml_path.is_file():
        return None
    try:
        import tomllib
        node: Any = tomllib.loads(toml_path.read_text(encoding="utf-8", errors="replace"))
        for key in keys:
            node = node.get(key) if isinstance(node, dict) else None
        return node if isinstance(node, dict) else None
    except (OSError, ValueError, TypeError):
        return None


def is_monorepo(workspace_root: Path) -> bool:
    """Evaluates whether workspace root exhibits monorepo orchestrator characteristics."""
    root = Path(workspace_root)
    pnpm_ws = root / "pnpm-workspace.yaml"
    if pnpm_ws.is_file() and any(not p.startswith("!") for p in _parse_pnpm_workspace_packages(pnpm_ws)):
        return True
    if (root / "turbo.json").is_file() or (root / "lerna.json").is_file() or (root / "nx.json").is_file():
        return True

    pkg_json = root / "package.json"
    if pkg_json.is_file():
        try:
            data = json.loads(pkg_json.read_text(encoding="utf-8"))
            if bool(data.get("workspaces")):
                return True
        except (OSError, ValueError, TypeError):
            pass

    for parent in ("apps", "services", "packages", "modules"):
        p = root / parent
        if p.is_dir():
            try:
                if any(c.is_dir() and not c.name.startswith(".") for c in p.iterdir()):
                    return True
            except OSError:
                pass
    for rel, keys in (
        ("Cargo.toml", ("workspace",)),
        ("src-tauri/Cargo.toml", ("workspace",)),
        ("native/Cargo.toml", ("workspace",)),
        ("pyproject.toml", ("tool", "uv", "workspace")),
    ):
        if _read_toml_section(root / rel, *keys) is not None:
            return True
    return False


def _collect_glob_dirs(
    base: Path,
    patterns: Any,
    seen_dirs: Set[Path],
    member_dirs: List[Path],
) -> None:
    """Resolve non-negated workspace member globs into member_dirs without duplicates."""
    if not isinstance(patterns, list):
        return
    for pat in patterns:
        if not isinstance(pat, str):
            continue
        pat_clean = pat.strip().rstrip("/")
        if not pat_clean or pat_clean.startswith("!"):
            continue
        try:
            for cand in sorted(base.glob(pat_clean)):
                if cand.is_dir() and not cand.name.startswith(".") and cand.name not in ("node_modules", "target", ".venv"):
                    res = cand.resolve()
                    if res not in seen_dirs:
                        seen_dirs.add(res)
                        member_dirs.append(cand)
        except OSError:
            continue


def detect_monorepo_stack(workspace_root: Path) -> Tuple[Set[str], Set[str]]:
    """
    Sweeps child directories across standard monorepo dirs and workspace member globs.
    Returns (detected_languages, detected_roles).
    Preserves sub-second execution benchmark by strictly avoiding recursive walks.
    """
    root = Path(workspace_root)
    detected_languages: Set[str] = set()
    detected_roles: Set[str] = set()

    def _record(target: Path) -> None:
        lang = detect_workspace_stack(target)
        if lang:
            detected_languages.add(lang)
        role = detect_workspace_role(target)
        if role:
            detected_roles.add(role)

    _record(root)
    member_dirs: List[Path] = []
    seen_dirs: Set[Path] = {root.resolve()}

    for parent_name in ("apps", "services", "packages", "modules"):
        parent_dir = root / parent_name
        if parent_dir.is_dir():
            try:
                for child in parent_dir.iterdir():
                    if child.is_dir() and not child.name.startswith("."):
                        res = child.resolve()
                        if res not in seen_dirs:
                            seen_dirs.add(res)
                            member_dirs.append(child)
            except OSError:
                continue

    pnpm_ws = root / "pnpm-workspace.yaml"
    if pnpm_ws.is_file():
        _collect_glob_dirs(root, _parse_pnpm_workspace_packages(pnpm_ws), seen_dirs, member_dirs)
    for rel in ("Cargo.toml", "src-tauri/Cargo.toml", "native/Cargo.toml"):
        ws_tbl = _read_toml_section(root / rel, "workspace")
        if ws_tbl:
            _collect_glob_dirs((root / rel).parent, ws_tbl.get("members"), seen_dirs, member_dirs)
    uv_tbl = _read_toml_section(root / "pyproject.toml", "tool", "uv", "workspace")
    if uv_tbl:
        _collect_glob_dirs(root, uv_tbl.get("members"), seen_dirs, member_dirs)

    for child in member_dirs:
        _record(child)
    return detected_languages, detected_roles

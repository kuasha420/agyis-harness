# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Launcher script generation and binary installation for Agyis CLI (ADR-030).
"""

from __future__ import annotations

import os
from pathlib import Path
import sys
from typing import List, Optional

from harness.delivery.constants import is_packaged_wheel_install
from harness.runtime.tool_checks_common import find_hermetic_uv_python


def _resolve_launcher_python(source_dir: Optional[Path] = None) -> Optional[str]:
    """Resolve active venv/uv python interpreter for packaged wheel or non-repo venv installs."""
    src = Path(source_dir).resolve() if source_dir is not None else None
    in_packaged = is_packaged_wheel_install(src)
    repo_venv = (src / ".venv").resolve() if src is not None else None
    in_non_repo_venv = (
        sys.prefix != sys.base_prefix
        and (repo_venv is None or Path(sys.prefix).resolve() != repo_venv)
    )
    if not (in_packaged or in_non_repo_venv):
        return None

    exe = os.path.abspath(sys.executable) if sys.executable else None
    if in_non_repo_venv and exe:
        return exe
    uv_py = find_hermetic_uv_python()
    if uv_py is not None:
        return str(uv_py)
    return exe


def _build_launcher_content(
    target_resolved: str,
    source_resolved: str,
    entrypoint_func: str = "main",
    python_executable: Optional[str] = None,
) -> str:
    """Builds executable python launcher script content."""
    import_line = "from harness.cli import main\n"
    call_line = f"    sys.exit({entrypoint_func}())\n"

    use_direct_shebang = bool(
        python_executable
        and len(python_executable) <= 120
        and not any(ch.isspace() for ch in python_executable)
    )
    shebang = f"#!{python_executable}\n" if use_direct_shebang else "#!/usr/bin/env python3\n"

    if python_executable:
        reexec_target_block = f"target_py_abs = os.path.abspath({python_executable!r})\n"
    else:
        reexec_target_block = (
            "_venv_rel = ('.venv', 'Scripts', 'python.exe') if sys.platform == 'win32' else ('.venv', 'bin', 'python')\n"
            "_cwd_venv_py = _cwd_repo.joinpath(*_venv_rel) if _cwd_repo is not None else None\n"
            "target_py_abs = (\n"
            "    os.path.abspath(str(_cwd_venv_py))\n"
            "    if _cwd_venv_py is not None and _cwd_venv_py.is_file() and os.access(str(_cwd_venv_py), os.X_OK)\n"
            "    else os.path.abspath(str(source_dir.joinpath(*_venv_rel)))\n"
            ")\n"
        )
    reexec_block = (
        f"{reexec_target_block}"
        "if os.path.exists(target_py_abs) and os.path.normcase(os.path.abspath(sys.executable)) != os.path.normcase(target_py_abs):\n"
        "    if not os.environ.get('_AGYIS_LAUNCHER_REEXEC'):\n"
        "        os.environ['_AGYIS_LAUNCHER_REEXEC'] = '1'\n"
        "        if sys.platform == 'win32':\n"
        "            import subprocess\n"
        "            sys.exit(subprocess.call([target_py_abs] + sys.argv))\n"
        "        os.execv(target_py_abs, [target_py_abs] + sys.argv)\n"
        "os.environ.pop('_AGYIS_LAUNCHER_REEXEC', None)\n\n"
    )

    return (
        f"{shebang}"
        "import os\n"
        "import sys\n"
        "from pathlib import Path\n\n"
        "def _detect_cwd_checkout():\n"
        "    try:\n"
        "        cwd = Path.cwd().resolve()\n"
        "    except OSError:\n"
        "        return None\n"
        "    for candidate in (cwd, *cwd.parents):\n"
        "        if (\n"
        "            (candidate / 'pyproject.toml').is_file()\n"
        "            and (candidate / 'harness' / 'cli.py').is_file()\n"
        "            and (candidate / 'tests').is_dir()\n"
        "        ):\n"
        "            return candidate\n"
        "    return None\n\n"
        f"target_dir = Path({target_resolved!r})\n"
        "if target_dir.exists() and str(target_dir) not in sys.path:\n"
        "    sys.path.insert(0, str(target_dir))\n\n"
        "for plugin_dir in [\n"
        "    Path.home() / '.gemini' / 'config' / 'plugins' / 'agyis-harness',\n"
        "]:\n"
        "    if plugin_dir.exists() and str(plugin_dir) not in sys.path:\n"
        "        sys.path.insert(0, str(plugin_dir))\n\n"
        f"source_dir = Path({source_resolved!r})\n"
        "if source_dir.exists() and source_dir != target_dir:\n"
        "    _source_dir_str = str(source_dir)\n"
        "    if _source_dir_str in sys.path:\n"
        "        sys.path.remove(_source_dir_str)\n"
        "    sys.path.insert(0, _source_dir_str)\n\n"
        "_cwd_repo = _detect_cwd_checkout()\n"
        "if _cwd_repo is not None:\n"
        "    _cwd_repo_str = str(_cwd_repo)\n"
        "    if _cwd_repo_str in sys.path:\n"
        "        sys.path.remove(_cwd_repo_str)\n"
        "    sys.path.insert(0, _cwd_repo_str)\n\n"
        f"{reexec_block}"
        "_active_root = str(_cwd_repo) if _cwd_repo is not None else (\n"
        "    str(source_dir) if source_dir.exists() else str(target_dir)\n"
        ")\n"
        "if _active_root:\n"
        "    _pp_parts = [p for p in os.environ.get('PYTHONPATH', '').split(os.pathsep) if p]\n"
        "    if _active_root not in _pp_parts:\n"
        "        os.environ['PYTHONPATH'] = os.pathsep.join([_active_root, *_pp_parts])\n\n"
        "if sys.version_info < (3, 12):\n"
        "    from harness.py_bootstrap import maybe_reexec_python312\n"
        "    maybe_reexec_python312()\n\n"
        f"{import_line}\n"
        "if __name__ == '__main__':\n"
        f"{call_line}"
    )


def _build_windows_cmd_shim(python_executable: Optional[str]) -> str:
    """Build a Windows .cmd wrapper invoking the sibling agyis Python launcher."""
    py = python_executable
    if not py:
        uv_py = find_hermetic_uv_python()
        if uv_py is not None and uv_py.is_file():
            py = str(uv_py.resolve())
        elif sys.executable and Path(sys.executable).is_file():
            py = str(Path(sys.executable).resolve())
        else:
            py = "python"
    if any(ch in py for ch in ('"', "\r", "\n")):
        raise ValueError(f"Unsafe character in Python executable path for cmd shim: {py!r}")
    py_escaped = py.replace("%", "%%")
    return (
        "@echo off\r\n"
        "REM Agyis Harness CLI Windows launcher (harness.cli)\r\n"
        f'"{py_escaped}" "%~dp0agyis" %*\r\n'
        "exit /b %ERRORLEVEL%\r\n"
    )


def install_launchers(
    bin_dir: Path,
    aux_bin_dirs: List[Path],
    source_dir: Path,
    target: Path,
) -> Path:
    """
    Installs the primary 'agyis' launcher into bin_dir and all writable
    auxiliary bin directories with mode 0o755 (plus agyis.cmd on Windows).
    Returns agyis_bin_path.
    """
    bin_dir.mkdir(parents=True, exist_ok=True)
    target_resolved = str(target.resolve()) if target.exists() else str(target)
    source_resolved = str(source_dir.resolve())
    python_executable = _resolve_launcher_python(source_dir)

    agyis_content = _build_launcher_content(
        target_resolved,
        source_resolved,
        entrypoint_func="main",
        python_executable=python_executable,
    )
    cmd_content = _build_windows_cmd_shim(python_executable) if sys.platform == "win32" else None

    def _deploy_file(dest: Path, content: str) -> None:
        if dest.is_symlink() or dest.exists():
            try:
                dest.unlink()
            except OSError:
                pass
        dest.write_text(content, encoding="utf-8", newline="")
        try:
            dest.chmod(0o755)
        except OSError:
            pass

    # 1. Primary directory deployment
    agyis_bin = bin_dir / "agyis"
    _deploy_file(agyis_bin, agyis_content)
    if cmd_content is not None:
        _deploy_file(bin_dir / "agyis.cmd", cmd_content)

    # 2. Deploy to auxiliary bin directories
    for aux_dir in aux_bin_dirs:
        if aux_dir == bin_dir:
            continue
        # Skip unwritable system/homebrew bin dirs unless elevated/writable
        if (
            str(aux_dir).startswith("/usr/local/bin")
            or str(aux_dir).startswith("/opt/homebrew/bin")
        ):
            try:
                if not aux_dir.exists() or not os.access(aux_dir, os.W_OK):
                    continue
                cand = aux_dir / "agyis"
                if cand.exists() and not os.access(cand, os.W_OK):  # agyis: no-mutant (root-owned /usr/local/bin guard)
                    continue
            except OSError:
                continue

        try:
            aux_dir.mkdir(parents=True, exist_ok=True)
            _deploy_file(aux_dir / "agyis", agyis_content)
            if cmd_content is not None:
                _deploy_file(aux_dir / "agyis.cmd", cmd_content)
        except (PermissionError, OSError):
            pass

    return agyis_bin


def resolve_bin_config(
    bin_dir: Optional[Path],
    aux_bin_dirs: Optional[List[Path]],
) -> tuple[Path, bool, List[Path], bool]:
    """Resolve (bin_dir, bin_dir_explicit, aux_bin_dirs, aux_bin_dirs_explicit)."""
    if bin_dir is not None:
        resolved_bin = Path(bin_dir).resolve()
        bin_explicit = True
    elif os.environ.get("AGYIS_BIN_DIR", "").strip():
        resolved_bin = Path(os.environ["AGYIS_BIN_DIR"]).expanduser().resolve()
        bin_explicit = True
    else:
        resolved_bin = (Path.home() / ".local" / "bin").resolve()
        bin_explicit = False

    if aux_bin_dirs is not None:
        resolved_aux = [Path(d).resolve() for d in aux_bin_dirs]
        aux_explicit = True
    elif os.environ.get("AGYIS_AUX_BIN_DIRS", "").strip():
        resolved_aux = [
            Path(p).expanduser().resolve()
            for p in os.environ["AGYIS_AUX_BIN_DIRS"].split(os.pathsep)
            if p.strip()
        ]
        aux_explicit = True
    else:
        home = Path.home()
        resolved_aux = [
            (home / ".gemini" / "antigravity" / "bin").resolve(),
            (home / ".gemini" / "antigravity-cli" / "bin").resolve(),
            (home / ".gemini" / "antigravity-ide" / "bin").resolve(),
        ]
        if sys.platform != "win32":
            resolved_aux.append(Path("/usr/local/bin").resolve())
        if sys.platform == "darwin":
            hb_bin = Path("/opt/homebrew/bin")
            if hb_bin.is_dir():
                resolved_aux.append(hb_bin.resolve())
        aux_explicit = False

    return resolved_bin, bin_explicit, resolved_aux, aux_explicit


def resolve_effective_aux_bin_dirs(
    aux_bin_dirs: List[Path],
    target: Path,
    *,
    aux_bin_dirs_explicit: bool,
    bin_dir_explicit: bool,
    default_plugin_dir: Path,
) -> List[Path]:
    """Return aux_bin_dirs only for explicit overrides or live global plugin targets."""
    if aux_bin_dirs_explicit:
        return list(aux_bin_dirs)
    if bin_dir_explicit:
        return []
    resolved_target = target.resolve()
    live_plugins_dir = (Path.home() / ".gemini" / "config" / "plugins").resolve()
    if resolved_target == default_plugin_dir.resolve() or resolved_target.is_relative_to(live_plugins_dir):
        return list(aux_bin_dirs)
    return []


def is_agyis_launcher_file(path: Path) -> bool:
    """Return True only when ``path`` appears to be an Agyis-installed launcher script or symlink."""
    if path.is_symlink():
        try:
            raw_target = os.readlink(path)
        except OSError:
            return False
        low_target = raw_target.lower()
        return "agyis" in low_target or "harness" in low_target
    if not path.is_file():
        return False
    try:
        content = path.read_text(encoding="utf-8", errors="replace")[:4096]
    except OSError:
        return False
    low = content.lower()
    return "harness" in low and (
        "agyis" in low or "from harness.cli import main" in low or "harness.cli" in low
    )

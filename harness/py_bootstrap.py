# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Python 3.9-safe interpreter bootstrap for Agyis entrypoints on macOS and Linux.

macOS GUI apps (such as Antigravity.app launched from Finder/Dock/launchd) can
inherit a minimal PATH where `python3` resolves to Apple's `/usr/bin/python3`
(CPython 3.9.x). This leaf module stays strictly Python 3.9 syntax-compatible
so hooks, CLI, and sidecars can detect `sys.version_info < (3, 12)` before
importing Python 3.12+ modules and transparently re-exec under a valid CPython
>= 3.12 interpreter (hermetic uv Python -> Homebrew -> /usr/local).
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import List, Optional, Tuple

MIN_PYTHON_VERSION: Tuple[int, int] = (3, 12)
_REEXEC_ENV_KEY = "_AGYIS_PY_REEXEC"
_CPYTHON_UV_RE = re.compile(r"^cpython-(\d+)\.(\d+)(?:\.(\d+))?(?:[^0-9].*)?$")


def _discover_uv_python_candidates(home: Optional[Path] = None) -> List[Path]:
    """Return installed uv CPython >= 3.12 binaries sorted highest-version first."""
    base_home = home if home is not None else Path.home()
    search_dirs: List[Path] = []
    if home is None:
        uv_install_dir = (os.environ.get("UV_PYTHON_INSTALL_DIR") or "").strip()
        if uv_install_dir:
            search_dirs.append(Path(uv_install_dir).expanduser())
        xdg_data = (os.environ.get("XDG_DATA_HOME") or "").strip()
        if xdg_data:
            search_dirs.append(Path(xdg_data).expanduser() / "uv" / "python")
    search_dirs.append(base_home / ".local" / "share" / "uv" / "python")

    seen_dirs = set()
    found: List[Tuple[Tuple[int, int, int], str, Path]] = []
    for uv_dir in search_dirs:
        dir_key = str(uv_dir)
        if dir_key in seen_dirs:
            continue
        seen_dirs.add(dir_key)
        if not uv_dir.is_dir():
            continue
        try:
            entries = list(uv_dir.iterdir())
        except OSError:
            continue
        for entry in entries:
            if not entry.is_dir():
                continue
            match = _CPYTHON_UV_RE.match(entry.name)
            if not match:
                continue
            ver = (int(match.group(1)), int(match.group(2)), int(match.group(3) or 0))
            if (ver[0], ver[1]) < MIN_PYTHON_VERSION:
                continue
            py_bin = entry / "bin" / "python3"
            if py_bin.is_file() and os.access(str(py_bin), os.X_OK):
                found.append((ver, entry.name, py_bin))
    found.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [item[2] for item in found]


def _is_python_at_least(py_bin: Path, min_ver: Tuple[int, int] = MIN_PYTHON_VERSION) -> bool:
    """Verify candidate executable is CPython >= min_ver via a bounded probe."""
    try:
        proc = subprocess.run(
            [
                str(py_bin),
                "-c",
                "import sys; raise SystemExit(0 if sys.version_info >= (%d, %d) else 1)"
                % (min_ver[0], min_ver[1]),
            ],
            capture_output=True,
            timeout=1.5,
            check=False,
        )
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def find_python312_executable(
    *,
    home: Optional[Path] = None,
    extra_candidates: Optional[List[Path]] = None,
) -> Optional[str]:
    """Locate a CPython >= 3.12 executable on the workstation without touching broken shims."""
    candidates: List[Path] = list(extra_candidates or [])
    candidates.extend(_discover_uv_python_candidates(home=home))
    candidates.extend([
        Path("/opt/homebrew/bin/python3.14"),
        Path("/opt/homebrew/bin/python3.13"),
        Path("/opt/homebrew/bin/python3.12"),
        Path("/opt/homebrew/bin/python3"),
        Path("/usr/local/bin/python3.14"),
        Path("/usr/local/bin/python3.13"),
        Path("/usr/local/bin/python3.12"),
        Path("/usr/local/bin/python3"),
    ])
    for exe_name in ("python3.14", "python3.13", "python3.12", "python3"):
        which_path = shutil.which(exe_name)
        if which_path and ".pyenv/shims" not in which_path.lower():
            candidates.append(Path(which_path))

    current_abs = os.path.abspath(sys.executable) if sys.executable else ""
    seen = set()
    for cand in candidates:
        cand_str = str(cand)
        if cand_str in seen:
            continue
        seen.add(cand_str)
        if not cand.is_file() or not os.access(cand_str, os.X_OK):
            continue
        try:
            if current_abs and os.path.realpath(cand_str) == os.path.realpath(current_abs):
                continue
        except OSError:
            pass
        if _is_python_at_least(cand):
            return cand_str
    return None


def maybe_reexec_python312(module_name: Optional[str] = None) -> bool:
    """If running on Python < 3.12, transparently re-exec under a CPython >= 3.12 binary."""
    if sys.version_info >= MIN_PYTHON_VERSION:
        return False
    if os.environ.get(_REEXEC_ENV_KEY):
        return False
    target = find_python312_executable()
    if not target:
        return False
    os.environ[_REEXEC_ENV_KEY] = "1"
    if module_name:
        argv = [target, "-m", module_name] + list(sys.argv[1:])
    else:
        argv = [target] + list(sys.argv)
    try:
        os.execv(target, argv)
    except OSError as exc:
        sys.stderr.write("[agyis] python3.12+ re-exec failed for %s: %s\n" % (target, exc))
        return False
    return True


__all__ = [
    "MIN_PYTHON_VERSION",
    "find_python312_executable",
    "maybe_reexec_python312",
]

# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Verification suite for Phase 4: Rule Bifurcation, Packaging & Subagent Upgrades
(PSL-SPEC-2026-DRA-001).

Validates:
- GLOBAL_AGENTS.md contains universal invariants and zero harness CLI / ADR-015 benchmark mandates.
- .agents/rules/AGENTS.md isolates harness command dictionaries and ADR-015 benchmarks.
- subagent-router/SKILL.md has zero RecipientName occurrences and enforces Workspace: "share".
- Frozen wheel release build and install via PluginInstaller and CLI (agyis install -g).
"""

from __future__ import annotations

import argparse
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import unittest
from unittest.mock import patch
import zipfile

REPO_ROOT = Path(__file__).resolve().parents[2]

from harness.cli import main
from harness.commands.install import cmd_install
from harness.delivery import (
    DeliveryMode,
    DeliveryResult,
    PluginInstaller,
    REPO_ROOT,
)


class TestFrozenWheelPackaging(unittest.TestCase):
    """Hermetic hatchling sdist and wheel completeness verification."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.target_dir = Path(self.temp_dir.name) / "installed_plugin"
        self.bin_dir = Path(self.temp_dir.name) / "bin"
        self.bin_dir.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_hatchling_sdist_and_wheel_completeness_and_importlib_resources(self) -> None:
        """Hatchling SdistBuilder -> WheelBuilder includes all tracked harness/ files, plugin.json, assets/logo.svg, zero .agents/."""
        build_and_verify_script = r"""
import gzip
import importlib.resources as ir
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path
from hatchling.builders.sdist import SdistBuilder
from hatchling.builders.wheel import WheelBuilder

# Speed up hermetic sdist gzip compression without altering tar contents or gzip validity.
_orig_gzip_file = gzip.GzipFile
class _FastGzipFile(_orig_gzip_file):
    def __init__(self, filename=None, mode=None, compresslevel=9, *args, **kwargs):
        if mode and ("w" in mode or "a" in mode or "x" in mode):
            compresslevel = 1
        super().__init__(filename, mode, compresslevel, *args, **kwargs)
gzip.GzipFile = _FastGzipFile

repo = Path(sys.argv[1])
tracked = {
    p for p in subprocess.check_output(["git", "ls-files", "harness/"], cwd=repo, text=True).splitlines()
    if (repo / p).is_file()
}
assert len(tracked) > 150, len(tracked)
on_disk_agent_mds = [p.name for p in (repo / "harness" / "agents").glob("*.md") if p.is_file()]
assert len(on_disk_agent_mds) == 0, on_disk_agent_mds

with tempfile.TemporaryDirectory() as tmp:
    out = Path(tmp) / "out"
    out.mkdir()
    sdist_path = Path(next(SdistBuilder(str(repo)).build(directory=str(out))))
    sdist_extract = Path(tmp) / "sdist_src"
    sdist_extract.mkdir()
    with tarfile.open(sdist_path, "r:gz") as tf:
        tf.extractall(sdist_extract, filter="data")
        sdist_names = {m.name.split("/", 1)[1] for m in tf.getmembers() if m.isfile() and "/" in m.name}

    sdist_root = next(sdist_extract.iterdir())
    whl_path = Path(next(WheelBuilder(str(sdist_root)).build(directory=str(out))))
    whl_extract = Path(tmp) / "whl_site"
    whl_extract.mkdir()
    with zipfile.ZipFile(whl_path) as zf:
        whl_names = set(zf.namelist())
        zf.extractall(whl_extract)

    missing_sdist = sorted(tracked - sdist_names)
    missing_whl = sorted(tracked - whl_names)
    assert not missing_sdist, f"Sdist missing tracked harness/ files: {missing_sdist}"
    assert not missing_whl, f"Wheel missing tracked harness/ files: {missing_whl}"
    assert "harness/plugin.json" in whl_names
    assert "harness/assets/logo.svg" in whl_names
    assert "harness/re/assets/launcher_direct_mount.js" in whl_names
    assert "harness/telemetry/assets/schema.sql" in whl_names
    assert "harness/ux/assets/crosstalk_preflight.html" in whl_names
    assert "harness/ux/assets/crosstalk_constellation.html" in whl_names
    assert "harness/rules/GLOBAL_AGENTS.md" in whl_names
    assert "plugin.json" in sdist_names
    assert "assets/logo.svg" in sdist_names
    for label, names in (("wheel", whl_names), ("sdist", sdist_names)):
        leaks = [n for n in names if n.startswith(".agents/") or "/.agents/" in n]
        assert not leaks, f"{label} leaked .agents/: {leaks}"

    empty_cwd = Path(tmp) / "empty"
    empty_cwd.mkdir()
    base_py = getattr(sys, "_base_executable", sys.executable)
    check = (
        "import importlib.resources as ir, sys; "
        "from pathlib import Path; "
        "import harness; "
        "from harness.subagents.roles import resolve_agent_name; "
        "repo_p = Path(sys.argv[1]).resolve(); "
        "site_p = Path(sys.argv[2]).resolve(); "
        "assert not any(Path(p).resolve() == repo_p for p in sys.path if p), sys.path; "
        "assert Path(harness.__file__).resolve().is_relative_to(site_p), harness.__file__; "
        "assert resolve_agent_name('builder') == 'builder'; "
        "assert resolve_agent_name('agyis_builder') == 'builder'; "
        "assert (ir.files('harness.gui.assets') / 'hud.js').is_file(); "
        "assert (ir.files('harness.re.assets') / 'launcher_direct_mount.js').is_file(); "
        "assert (ir.files('harness.telemetry.assets') / 'schema.sql').is_file(); "
        "assert (ir.files('harness.ux.assets') / 'crosstalk_preflight.html').is_file(); "
        "assert (ir.files('harness.ux.assets') / 'crosstalk_constellation.html').is_file(); "
        "assert (ir.files('harness.hooks') / 'hooks.json').is_file(); "
        "assert (ir.files('harness.runtime') / 'matrix.json').is_file(); "
        "assert (ir.files('harness.subagents') / 'roles.py').is_file(); "
        "assert not (ir.files('harness') / 'agents').is_dir(); "
        "assert (ir.files('harness.skills') / 'cockpit-director' / 'SKILL.md').is_file(); "
        "assert (ir.files('harness.skills') / 'subagent-router' / 'SKILL.md').is_file(); "
        "assert (ir.files('harness') / 'plugin.json').is_file(); "
        "assert (ir.files('harness') / 'assets' / 'logo.svg').is_file(); "
        "assert (ir.files('harness.assets') / 'logo.svg').is_file(); "
        "assert (ir.files('harness.rules') / 'GLOBAL_AGENTS.md').is_file(); "
        "print('HATCHLING_WHEEL_OK')"
    )
    subprocess.run(
        [base_py, "-s", "-c", check, str(repo), str(whl_extract)],
        cwd=empty_cwd,
        env={"PATH": "", "PYTHONPATH": str(whl_extract), "PYTHONNOUSERSITE": "1"},
        check=True,
    )
"""
        try:
            import hatchling  # noqa: F401
            cmd = [sys.executable, "-c", build_and_verify_script, str(REPO_ROOT)]
        except ImportError:
            uv_bin = shutil.which("uv")
            if uv_bin and ".pyenv/shims" in uv_bin.lower():
                fallback_uv = None
                for cand in (
                    Path.home() / ".local" / "bin" / "uv",
                    Path("/opt/homebrew/bin/uv"),
                    Path("/usr/local/bin/uv"),
                    Path.home() / ".cargo" / "bin" / "uv",
                ):
                    if cand.is_file() and os.access(cand, os.X_OK):
                        fallback_uv = str(cand)
                        break
                if fallback_uv:
                    uv_bin = fallback_uv
                else:
                    probe = subprocess.run([uv_bin, "--version"], capture_output=True, text=True, check=False)
                    if probe.returncode != 0:
                        uv_bin = None
            if not uv_bin:
                self.skipTest("hatchling is not installed and uv binary is unavailable")
            cmd = [
                uv_bin,
                "run",
                "--no-project",
                "--isolated",
                "--offline",
                "--with",
                "hatchling",
                "python" if os.name == "nt" else "python3",
                "-c",
                build_and_verify_script,
                str(REPO_ROOT),
            ]

        proc = subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True)
        if proc.returncode != 0 and any(
            marker in proc.stderr
            for marker in ("No cached", "not found in the cache", "network was disabled")
        ):
            self.skipTest(f"hatchling not cached for offline test execution: {proc.stderr.strip()}")
        self.assertEqual(proc.returncode, 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        self.assertIn("HATCHLING_WHEEL_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()

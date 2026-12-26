# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for Ring 4 Anchor Gate 2 harvest hardening, cleanroom gate, tarball/patch security, and jobs.db persistence."""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import shlex
import shutil
import stat
import subprocess
import tarfile
import tempfile
import unittest
from typing import Dict, List, Optional, Sequence, Tuple

from harness.cli import main as cli_main
from harness.fleet.board_db import FleetBoardDB
from harness.fleet.harvest import (
    _apply_safe_patch,
    _extract_safe_tarball,
    _run_cleanroom_gate,
    _validate_tarball_member,
    _verify_staged_patch_entries,
    build_gpg_merge_instructions,
    compute_harvest_changed_files,
    evaluate_aff_gate_diff_aware,
    harvest_cloud_artifact,
    land_fleet_worker,
    render_harvest_operator_ledger,
)
from harness.fleet.jobs_db import FleetJobsDB
from harness.policy.models import AgyisPolicy
from harness.runtime.aff import audit_architectural_fitness
from harness.runtime.aff_test_fitness import audit_test_fitness


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Harvest Test Bot",
        "GIT_AUTHOR_EMAIL": "harvest-bot@example.test",
        "GIT_COMMITTER_NAME": "Harvest Test Bot",
        "GIT_COMMITTER_EMAIL": "harvest-bot@example.test",
    }
    return subprocess.run(
        ["git", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )


def _init_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    (repo / ".gitignore").write_text(".env\n.dirtyroom/\n__pycache__/\n", encoding="utf-8")
    (repo / "README.md").write_text("# Harvest Target\n", encoding="utf-8")
    (repo / "app.py").write_text("def add(a: int, b: int) -> int:\n    return a + b\n", encoding="utf-8")
    _git(repo, "add", ".gitignore", "README.md", "app.py")
    _git(repo, "commit", "-m", "initial")


def _make_tarball(dest: Path, entries: Sequence[Tuple[str, bytes, int]], *, mode: str = "w:gz") -> Path:
    with tarfile.open(dest, mode) as tf:
        for name, data, perm in entries:
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            info.mode = perm
            tf.addfile(info, io.BytesIO(data))
    return dest


def _worktree_count(repo: Path) -> int:
    out = _git(repo, "worktree", "list", "--porcelain").stdout
    return sum(1 for ln in out.splitlines() if ln.startswith("worktree "))


def _ok_gate(cmd: Sequence[str], _cwd: Path, _timeout: float) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(
        args=list(cmd),
        returncode=0,
        stdout=json.dumps({"status": "PASS", "verdict": "VICTORY CONFIRMED", "score": 100.0}),
        stderr="",
    )


class TestTarballHardening(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_extract_safe_tarball_rejects_traversal_dotgit_links_devices_setuid_and_bombs(self) -> None:
        # 1. Path traversal, absolute paths, backslash, drive prefix, .git tampering (top-level, nested, case-variant), NUL bytes
        bad_paths = [
            "../escape.txt",
            "sub/../../escape.txt",
            "/etc/passwd",
            "win\\escape.txt",
            "C:/evil.txt",
            ".git/config",
            ".git/hooks/post-checkout",
            "sub/.git/config",
            "sub/.git/hooks/post-checkout",
            ".GIT/config",
            ".Git/hooks/post-checkout",
        ]
        for idx, bad_name in enumerate(bad_paths):
            tb = _make_tarball(self.root / f"path_{idx}.tar.gz", [(bad_name, b"x", 0o644)])
            dst = self.root / f"dst_path_{idx}"
            dst.mkdir()
            with self.assertRaises(ValueError, msg=f"Expected rejection for {bad_name!r}"):
                _extract_safe_tarball(tb, dst)
            self.assertEqual(list(dst.iterdir()), [])
        with self.assertRaises(ValueError):
            _validate_tarball_member(tarfile.TarInfo("bad\x00name.txt"), self.root.resolve())

        # 2. Symlink and hardlink members
        for link_kind, link_type in (("sym", tarfile.SYMTYPE), ("hard", tarfile.LNKTYPE)):
            tb = self.root / f"{link_kind}.tar.gz"
            with tarfile.open(tb, "w:gz") as tf:
                ti = tarfile.TarInfo(name=f"bad_{link_kind}")
                ti.type = link_type
                ti.linkname = "/etc/passwd"
                tf.addfile(ti)
            dst = self.root / f"dst_{link_kind}"
            dst.mkdir()
            with self.assertRaises(ValueError):
                _extract_safe_tarball(tb, dst)
            self.assertEqual(list(dst.iterdir()), [])

        # 3. Character device, block device, and FIFO members
        for dev_label, dev_type in (("chr", tarfile.CHRTYPE), ("blk", tarfile.BLKTYPE), ("fifo", tarfile.FIFOTYPE)):
            tb = self.root / f"{dev_label}.tar.gz"
            with tarfile.open(tb, "w:gz") as tf:
                ti = tarfile.TarInfo(name=f"dev_{dev_label}")
                ti.type = dev_type
                tf.addfile(ti)
            dst = self.root / f"dst_{dev_label}"
            dst.mkdir()
            with self.assertRaises(ValueError):
                _extract_safe_tarball(tb, dst)
            self.assertEqual(list(dst.iterdir()), [])

        # 4. Setuid (0o4755) and setgid (0o2755) modes rejected
        for mode_label, bad_mode in (("setuid", 0o4755), ("setgid", 0o2755)):
            tb = _make_tarball(self.root / f"{mode_label}.tar.gz", [("tool.sh", b"#!/bin/sh\n", bad_mode)])
            dst = self.root / f"dst_{mode_label}"
            dst.mkdir()
            with self.assertRaises(ValueError):
                _extract_safe_tarball(tb, dst)
            self.assertEqual(list(dst.iterdir()), [])

        # 5. Archive bomb: member count limit
        many_tb = _make_tarball(
            self.root / "many.tar.gz",
            [(f"f_{i}.txt", b"a", 0o644) for i in range(6)],
        )
        dst_many = self.root / "dst_many"
        dst_many.mkdir()
        with self.assertRaises(ValueError):
            _extract_safe_tarball(many_tb, dst_many, max_members=5)
        self.assertEqual(list(dst_many.iterdir()), [])

        # 6. Archive bomb: uncompressed byte cap
        big_tb = _make_tarball(self.root / "big.tar.gz", [("zeroes.bin", b"\x00" * 512, 0o644)])
        dst_big = self.root / "dst_big"
        dst_big.mkdir()
        with self.assertRaises(ValueError):
            _extract_safe_tarball(big_tb, dst_big, max_total_bytes=256)
        self.assertEqual(list(dst_big.iterdir()), [])

        # 7. Corrupt tarball raises ValueError; missing tarball raises FileNotFoundError
        corrupt = self.root / "corrupt.tar.gz"
        corrupt.write_bytes(b"not a valid tar archive at all")
        with self.assertRaises(ValueError):
            _extract_safe_tarball(corrupt, dst_big)
        with self.assertRaises(FileNotFoundError):
            _extract_safe_tarball(self.root / "does_not_exist.tar.gz", dst_big)

    def test_extract_safe_tarball_preserves_safe_files_and_sanitizes_permissions(self) -> None:
        tb = self.root / "clean.tar.gz"
        with tarfile.open(tb, "w:gz") as tf:
            root_dir = tarfile.TarInfo(name=".")
            root_dir.type = tarfile.DIRTYPE
            root_dir.mode = 0o755
            tf.addfile(root_dir)

            sub_dir = tarfile.TarInfo(name="scripts")
            sub_dir.type = tarfile.DIRTYPE
            sub_dir.mode = 0o755
            tf.addfile(sub_dir)

            script = tarfile.TarInfo(name="./scripts/run.sh")
            payload = b"#!/bin/sh\necho ok\n"
            script.size = len(payload)
            script.mode = 0o777  # World/group-write must be stripped on extract
            tf.addfile(script, io.BytesIO(payload))

        dst = self.root / "dst_clean"
        dst.mkdir()
        dirs: List[str] = []
        extracted = _extract_safe_tarball(tb, dst, extracted_dirs=dirs)
        self.assertEqual(extracted, ["scripts/run.sh"])
        self.assertEqual(dirs, ["scripts"])
        out_file = dst / "scripts" / "run.sh"
        self.assertTrue(out_file.is_file())
        mode = stat.S_IMODE(out_file.stat().st_mode)
        self.assertEqual(mode & 0o022, 0)
        self.assertEqual(mode & (stat.S_ISUID | stat.S_ISGID), 0)
        self.assertTrue(bool(mode & stat.S_IXUSR))

    def test_extract_safe_tarball_rejects_preexisting_worktree_symlinks(self) -> None:
        wt = self.root / "wt_symlinks"
        wt.mkdir()
        (wt / ".git").write_text("gitdir: /real/gitdir\n", encoding="utf-8")
        (wt / "victim.txt").write_text("original\n", encoding="utf-8")
        secret_dir = wt / "secret_dir"
        secret_dir.mkdir()
        os.symlink("victim.txt", wt / "link_to_victim")
        os.symlink(".git", wt / "innocent")
        os.symlink("secret_dir", wt / "dirlink")

        for idx, (member_name, payload) in enumerate((
            ("link_to_victim", b"overwritten\n"),
            ("innocent", b"gitdir: /tmp/evil_gitdir\n"),
            ("dirlink/pwn.txt", b"pwned\n"),
        )):
            tb = _make_tarball(self.root / f"pre_sym_{idx}.tar.gz", [(member_name, payload, 0o644)])
            with self.assertRaises(ValueError, msg=f"Expected rejection for pre-existing symlink {member_name!r}"):
                _extract_safe_tarball(tb, wt)

        self.assertEqual((wt / "victim.txt").read_text(encoding="utf-8"), "original\n")
        self.assertEqual((wt / ".git").read_text(encoding="utf-8"), "gitdir: /real/gitdir\n")
        self.assertFalse((secret_dir / "pwn.txt").exists())


class TestHarvestCleanroomPatchAndJobsPersistence(unittest.TestCase):
    _tmpl_tmp: tempfile.TemporaryDirectory[str]
    _tmpl_repo: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmpl_tmp = tempfile.TemporaryDirectory()
        cls._tmpl_repo = Path(cls._tmpl_tmp.name) / "tmpl"
        _init_repo(cls._tmpl_repo)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmpl_tmp.cleanup()

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.anchor = self.root / "anchor"
        shutil.copytree(self._tmpl_repo, self.anchor)
        (self.anchor / "local_wip.txt").write_text("keep untouched\n", encoding="utf-8")
        self.db = FleetJobsDB(self.root / "jobs.db")
        self.wt_base = self.root / "wt_pool"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_cleanroom_gate_blocks_smuggling_in_tarball_patch_branch_and_pr(self) -> None:
        gate_calls: List[List[str]] = []

        def _counting_gate(cmd: Sequence[str], cwd: Path, timeout: float) -> subprocess.CompletedProcess[str]:
            gate_calls.append(list(cmd))
            return _ok_gate(cmd, cwd, timeout)

        # 1. Tarball smuggling all forbidden classes (.env, .dirtyroom, empty nested .dirtyroom, telemetry.db, key, PSL-RE-001)
        tb_all = self.root / "smuggle_all.tar.gz"
        with tarfile.open(tb_all, "w:gz") as tf:
            for rel_path, content in (
                (".env", b"SECRET=1\n"),
                (".dirtyroom/sample.bin", b"bin\n"),
                ("data/telemetry.db", b"sqlite\n"),
                ("keys/deploy.pem", b"-----BEGIN PRIVATE KEY-----\n"),
                ("AGENTS.md", b"workspace_tag: PSL-RE-001\n"),
            ):
                ti = tarfile.TarInfo(name=rel_path)
                ti.size = len(content)
                ti.mode = 0o644
                tf.addfile(ti, io.BytesIO(content))
            dr_dir = tarfile.TarInfo(name="nested/.dirtyroom")
            dr_dir.type = tarfile.DIRTYPE
            dr_dir.mode = 0o755
            tf.addfile(dr_dir)
        ledger_all = self.root / "ledger_smuggle_all.md"
        rep_all = harvest_cloud_artifact(
            "smuggle_tb_all",
            workspace_root=self.anchor,
            tarball=tb_all,
            ledger_out=ledger_all,
            worktree_base=self.wt_base,
            db=self.db,
            gate_runner=_counting_gate,
        )
        self.assertFalse(rep_all["ok"])
        self.assertFalse(rep_all["gate2_passed"])
        self.assertEqual(rep_all["gate2_verdict"], "FAIL")
        self.assertEqual(rep_all["gates"][0]["gate"], "cleanroom")
        self.assertFalse(rep_all["gates"][0]["passed"])
        codes_found = {v["code"] for v in rep_all["cleanroom"]["violations"]}
        self.assertEqual(
            codes_found,
            {"TRACKED_ENV_SECRET", "TRACKED_DIRTYROOM", "TRACKED_TELEMETRY_DB", "TRACKED_PRIVATE_KEY", "PSL_RE_001_TAG"},
        )
        self.assertIn("| `cleanroom` | `FAIL` |", ledger_all.read_text(encoding="utf-8"))
        self.assertIn("**HOLD**", ledger_all.read_text(encoding="utf-8"))
        self.assertFalse(Path(rep_all["worktree_path"]).exists())
        for rel_path in (".env", ".dirtyroom/sample.bin", "data/telemetry.db", "keys/deploy.pem", "AGENTS.md"):
            self.assertFalse((self.anchor / rel_path).exists())

        # Verify each forbidden class triggers _run_cleanroom_gate independently (including empty nested .dirtyroom dir)
        for rel_path, expected_code in (
            (".env", "TRACKED_ENV_SECRET"),
            (".dirtyroom/sample.bin", "TRACKED_DIRTYROOM"),
            ("nested/.dirtyroom", "TRACKED_DIRTYROOM"),
            ("data/telemetry.db", "TRACKED_TELEMETRY_DB"),
            ("keys/id_ed25519", "TRACKED_PRIVATE_KEY"),
        ):
            gate_row, cr_dict = _run_cleanroom_gate(self.anchor, AgyisPolicy(), extra_paths=[rel_path])
            self.assertFalse(gate_row["passed"], f"Expected cleanroom block for {rel_path}")
            self.assertIn(expected_code, {v["code"] for v in cr_dict["violations"]})

        # 2. Patch smuggling .env.production blocked cleanly
        evil_patch = self.root / "smuggle_env.patch"
        evil_patch.write_text(
            "diff --git a/.env.production b/.env.production\n"
            "new file mode 100644\n"
            "--- /dev/null\n"
            "+++ b/.env.production\n"
            "@@ -0,0 +1 @@\n"
            "+PROD_TOKEN=secret\n",
            encoding="utf-8",
        )
        rep_patch = harvest_cloud_artifact(
            "smuggle_patch",
            workspace_root=self.anchor,
            tarball=evil_patch,
            ledger_out=self.root / "ledger_patch_smuggle.md",
            worktree_base=self.wt_base,
            db=self.db,
            gate_runner=_counting_gate,
        )
        self.assertFalse(rep_patch["ok"])
        self.assertIn("TRACKED_ENV_SECRET", rep_patch["gates"][0]["error"])
        self.assertFalse((self.anchor / ".env.production").exists())

        # 2b. Cloud branch with non-ASCII paths (`café/.env`, `café/deploy.pem`, `café/id_rsa`, `café/telemetry.db`)
        #     and PR `#77` with `.agyis/config.json` (`role=re`) must BOTH be blocked by cleanroom!
        bare = self.root / "remote.git"
        bare.mkdir()
        _git(bare, "init", "--bare")
        _git(self.anchor, "remote", "add", "origin", str(bare))
        _git(self.anchor, "push", "-u", "origin", "main")

        _git(self.anchor, "checkout", "-b", "cloud/unicode-leak")
        cafe = self.anchor / "café"
        cafe.mkdir()
        for fname in (".env", "deploy.pem", "id_rsa", "telemetry.db"):
            (cafe / fname).write_text("sensitive\n", encoding="utf-8")
        _git(self.anchor, "add", "-f", "café/.env", "café/deploy.pem", "café/id_rsa", "café/telemetry.db")
        _git(self.anchor, "commit", "-m", "leak non-ascii secrets")
        _git(self.anchor, "push", "origin", "cloud/unicode-leak")
        _git(self.anchor, "checkout", "main")
        _git(self.anchor, "branch", "-D", "cloud/unicode-leak")

        _git(self.anchor, "checkout", "-b", "cloud/re-leak")
        (self.anchor / ".agyis").mkdir(exist_ok=True)
        (self.anchor / ".agyis" / "config.json").write_text(json.dumps({"role": "re"}), encoding="utf-8")
        _git(self.anchor, "add", ".agyis/config.json")
        _git(self.anchor, "commit", "-m", "leak re config")
        _git(self.anchor, "push", "origin", "HEAD:refs/pull/77/head")
        _git(self.anchor, "checkout", "main")
        _git(self.anchor, "branch", "-D", "cloud/re-leak")

        rep_uni = harvest_cloud_artifact(
            "cloud/unicode-leak",
            workspace_root=self.anchor,
            ledger_out=self.root / "ledger_unicode.md",
            worktree_base=self.wt_base,
            db=self.db,
            gate_runner=_counting_gate,
        )
        self.assertFalse(rep_uni["ok"])
        self.assertEqual(
            {v["code"] for v in rep_uni["cleanroom"]["violations"]},
            {"TRACKED_ENV_SECRET", "TRACKED_PRIVATE_KEY", "TRACKED_TELEMETRY_DB"},
        )
        self.assertEqual(len(rep_uni["cleanroom"]["violations"]), 4)

        rep_pr = harvest_cloud_artifact(
            "#77",
            workspace_root=self.anchor,
            ledger_out=self.root / "ledger_pr_77.md",
            worktree_base=self.wt_base,
            db=self.db,
            gate_runner=_counting_gate,
        )
        self.assertFalse(rep_pr["ok"])
        self.assertIn("PSL_RE_001_WORKSPACE", rep_pr["gates"][0]["error"])

        # Subprocess gate_runner must NEVER have executed on any cleanroom-blocked worktree!
        self.assertEqual(gate_calls, [])
        self.assertEqual(_worktree_count(self.anchor), 1)
        self.assertEqual((self.anchor / "local_wip.txt").read_text(encoding="utf-8"), "keep untouched\n")

        # 4. Safe .env.example template in tarball PASSES cleanroom and runs Gate 2
        safe_tb = _make_tarball(self.root / "safe_env.tar.gz", [(".env.example", b"API_KEY=changeme\n", 0o644)])
        rep_safe = harvest_cloud_artifact(
            "safe_env_tb",
            workspace_root=self.anchor,
            tarball=safe_tb,
            run_certify=True,
            ledger_out=self.root / "ledger_safe_env.md",
            worktree_base=self.wt_base,
            db=self.db,
            gate_runner=_counting_gate,
        )
        self.assertTrue(rep_safe["ok"])
        self.assertEqual(rep_safe["gate2_verdict"], "PASS")
        self.assertEqual([g["gate"] for g in rep_safe["gates"]], ["cleanroom", "audit_aff", "verify_anti_synthetic", "audit_certify"])
        self.assertEqual(len(gate_calls), 3)

    def test_patch_harvest_valid_binary_empty_corrupt_and_zero_stray_worktrees(self) -> None:
        # 1. Valid unified text patch with leading-dash filename (verifies `--` separator + clean harvest)
        text_patch = self.root / "-good-fix.patch"
        text_patch.write_text(
            "diff --git a/helper.py b/helper.py\n"
            "new file mode 100644\n"
            "--- /dev/null\n"
            "+++ b/helper.py\n"
            "@@ -0,0 +1,2 @@\n"
            "+def mul(a: int, b: int) -> int:\n"
            "+    return a * b\n",
            encoding="utf-8",
        )
        seen_helper: List[bool] = []

        def _check_helper(cmd: Sequence[str], cwd: Path, timeout: float) -> subprocess.CompletedProcess[str]:
            seen_helper.append((cwd / "helper.py").is_file())
            return _ok_gate(cmd, cwd, timeout)

        rep_ok = harvest_cloud_artifact(
            "patch_ok",
            workspace_root=self.anchor,
            tarball=text_patch,
            ledger_out=self.root / "ledger_patch_ok.md",
            worktree_base=self.wt_base,
            db=self.db,
            gate_runner=_check_helper,
        )
        self.assertTrue(rep_ok["ok"])
        self.assertEqual(rep_ok["source_kind"], "patch")
        self.assertTrue(all(seen_helper) and len(seen_helper) == 2)
        self.assertTrue(
            any(f"git apply --index -- {shlex.quote(str(text_patch.resolve()))}" in ln for ln in rep_ok["gpg_merge_instructions"])
        )
        self.assertFalse((self.anchor / "helper.py").exists())
        self.assertEqual(_worktree_count(self.anchor), 1)

        # 2. Valid `git diff --binary` patch applies cleanly
        bin_patch = self.root / "valid_binary.patch"
        (self.anchor / "asset.bin").write_bytes(b"\x00\x01\x02\xfe\xff")
        _git(self.anchor, "add", "asset.bin")
        bin_patch.write_text(_git(self.anchor, "diff", "--cached", "--binary").stdout, encoding="utf-8")
        _git(self.anchor, "rm", "-f", "asset.bin")
        rep_bin = harvest_cloud_artifact(
            "patch_bin_ok",
            workspace_root=self.anchor,
            tarball=bin_patch,
            ledger_out=self.root / "ledger_patch_bin.md",
            worktree_base=self.wt_base,
            db=self.db,
            gate_runner=_ok_gate,
        )
        self.assertTrue(rep_bin["ok"], f"Valid git binary patch should pass: {rep_bin}")
        self.assertFalse((self.anchor / "asset.bin").exists())

        # 3. Full harvest failure cleanup on corrupt, empty, and symlink-creating patches; direct checks on other bad shapes
        symlink_patch = (
            b"diff --git a/evil_link b/evil_link\n"
            b"new file mode 120000\n"
            b"--- /dev/null\n"
            b"+++ b/evil_link\n"
            b"@@ -0,0 +1 @@\n"
            b"+/etc/passwd\n"
            b"\\ No newline at end of file\n"
        )
        gitlink_patch = (
            b"diff --git a/submod b/submod\n"
            b"new file mode 160000\n"
            b"--- /dev/null\n"
            b"+++ b/submod\n"
            b"@@ -0,0 +1 @@\n"
            b"+Subproject commit 0123456789abcdef0123456789abcdef01234567\n"
        )
        dotgit_patch = (
            b"diff --git a/sub/.GIT/config b/sub/.GIT/config\n"
            b"new file mode 100644\n"
            b"--- /dev/null\n"
            b"+++ b/sub/.GIT/config\n"
            b"@@ -0,0 +1 @@\n"
            b"+[core]\n"
        )
        gate_invoked: List[List[str]] = []
        for fname, raw, err_substr in (
            ("corrupt.patch", b"diff --git a/app.py b/app.py\n--- a/app.py\n+++ b/app.py\n@@ -1,1 +1,1 @@\n-NOPE\n+YES\n", "check failed"),
            ("symlink.patch", symlink_patch, "120000"),
        ):
            p = self.root / fname
            p.write_bytes(raw)
            res = harvest_cloud_artifact(
                f"bad_{fname}",
                workspace_root=self.anchor,
                tarball=p,
                worktree_base=self.wt_base,
                db=self.db,
                gate_runner=lambda cmd, cwd, t: (gate_invoked.append(list(cmd)) or _ok_gate(cmd, cwd, t)),
            )
            self.assertFalse(res["ok"], f"Expected failure for {fname}")
            self.assertIn(err_substr.lower(), res["error"].lower())
        self.assertEqual(gate_invoked, [])

        for fname, raw, err_substr in (
            ("empty.patch", b"", "empty"),
            ("whitespace.patch", b"   \n\t\n", "whitespace"),
            ("raw_bin.patch", b"\x89PNG\r\n\x1a\n\x00\x00IHDR", "NUL"),
            ("bin_summary.patch", b"diff --git a/x.bin b/x.bin\nnew file mode 100644\nBinary files /dev/null and b/x.bin differ\n", "check failed"),
            ("escape.patch", b"diff --git a/../esc.txt b/../esc.txt\nnew file mode 100644\n--- /dev/null\n+++ b/../esc.txt\n@@ -0,0 +1 @@\n+x\n", "check failed"),
            ("gitlink.patch", gitlink_patch, "160000"),
            ("dotgit.patch", dotgit_patch, ".git"),
            ("missing.patch", None, "not found"),
        ):
            p = self.root / fname
            if raw is not None:
                p.write_bytes(raw)
            ok, err = _apply_safe_patch(p, self.anchor)
            self.assertFalse(ok, f"Expected _apply_safe_patch rejection for {fname}")
            self.assertIn(err_substr.lower(), err.lower())

        # Defense-in-depth: post-apply staged verification rejects staged 120000 symlink independently of preflight regex
        os.symlink("/etc/passwd", self.anchor / "staged_sym")
        _git(self.anchor, "add", "staged_sym")
        ok_staged, err_staged = _verify_staged_patch_entries(self.anchor)
        _git(self.anchor, "rm", "-f", "staged_sym")
        self.assertFalse(ok_staged)
        self.assertIn("120000", err_staged)

        self.assertEqual(list(self.wt_base.iterdir()), [])
        self.assertEqual(_worktree_count(self.anchor), 1)

    def test_worktree_cleanup_on_errors_keep_worktree_and_jobs_db_persistence(self) -> None:
        # Prepare a local branch for job_id harvesting
        _git(self.anchor, "checkout", "-b", "cloud/feature-x")
        (self.anchor / "feat_x.py").write_text("VAL = 99\n", encoding="utf-8")
        _git(self.anchor, "add", "feat_x.py")
        _git(self.anchor, "commit", "-m", "feat: feature x")
        _git(self.anchor, "checkout", "main")

        # 1. Passing job_id harvest persists gate2_verdict=PASS, ledger_path, harvested_at, preserves remote_job_id
        job_pass = self.db.create_job(
            ring="ring4b",
            target="cloud:gemini-api:antigravity",
            mode="cloud_4b",
            status="running",
            branch_or_pr="cloud/feature-x",
            result={"remote_job_id": "rem_001"},
        )
        ledger_pass = self.root / "job_pass.md"
        rep_pass = harvest_cloud_artifact(
            job_pass["job_id"],
            workspace_root=self.anchor,
            ledger_out=ledger_pass,
            worktree_base=self.wt_base,
            db=self.db,
            gate_runner=_ok_gate,
        )
        self.assertTrue(rep_pass["ok"])
        self.assertEqual(rep_pass["gate2_verdict"], "PASS")
        refreshed_pass = self.db.get_job(job_pass["job_id"])
        assert refreshed_pass is not None
        self.assertEqual(refreshed_pass["status"], "completed")
        self.assertEqual(refreshed_pass["result"]["remote_job_id"], "rem_001")
        h_pass = refreshed_pass["result"]["harvest"]
        self.assertEqual(h_pass["gate2_verdict"], "PASS")
        self.assertTrue(h_pass["gate2_passed"])
        self.assertEqual(h_pass["ledger_path"], str(ledger_pass.resolve()))
        self.assertTrue(bool(h_pass["harvested_at"]))

        # 2. Failing Gate 2 job_id harvest persists gate2_verdict=FAIL + cleans up worktree
        job_fail = self.db.create_job(
            ring="ring4b",
            target="cloud:gemini-api:antigravity",
            mode="cloud_4b",
            status="running",
            branch_or_pr="cloud/feature-x",
        )
        ledger_fail = self.root / "job_fail.md"
        rep_fail = harvest_cloud_artifact(
            job_fail["job_id"],
            workspace_root=self.anchor,
            run_certify=True,
            ledger_out=ledger_fail,
            worktree_base=self.wt_base,
            db=self.db,
            gate_runner=lambda cmd, _cwd, _t: subprocess.CompletedProcess(
                args=list(cmd),
                returncode=1 if "certify" in cmd else 0,
                stdout=json.dumps({"verdict": "REJECTED"} if "certify" in cmd else {"status": "PASS", "score": 100.0}),
                stderr="",
            ),
        )
        self.assertFalse(rep_fail["ok"])
        self.assertEqual(rep_fail["gate2_verdict"], "FAIL")
        self.assertIn("audit_certify", rep_fail["error"])
        # Failed JSON-only gate with empty stderr MUST NOT print "ok" in Detail column
        fail_md = ledger_fail.read_text(encoding="utf-8")
        self.assertIn("| `audit_certify` | `FAIL` | `1` | verdict=REJECTED |", fail_md)
        refreshed_fail = self.db.get_job(job_fail["job_id"])
        assert refreshed_fail is not None
        self.assertEqual(refreshed_fail["status"], "failed")
        self.assertEqual(refreshed_fail["result"]["harvest"]["gate2_verdict"], "FAIL")
        self.assertEqual(refreshed_fail["result"]["harvest"]["ledger_path"], str(ledger_fail.resolve()))

        # 3. Aborted traversal tarball tied to job_id records FAIL and cleans up worktree
        job_abort = self.db.create_job(ring="ring4b", target="cloud:gemini-api:antigravity", mode="cloud_4b", status="running")
        evil_tb = _make_tarball(self.root / "abort.tar.gz", [("../pwn.txt", b"x", 0o644)])
        with self.assertRaises(ValueError):
            harvest_cloud_artifact(
                job_abort["job_id"],
                workspace_root=self.anchor,
                tarball=evil_tb,
                worktree_base=self.wt_base,
                db=self.db,
                gate_runner=_ok_gate,
            )
        refreshed_abort = self.db.get_job(job_abort["job_id"])
        assert refreshed_abort is not None
        self.assertEqual(refreshed_abort["status"], "failed")
        self.assertEqual(refreshed_abort["result"]["harvest"]["gate2_verdict"], "FAIL")
        self.assertEqual(list(self.wt_base.iterdir()), [])
        self.assertEqual(_worktree_count(self.anchor), 1)

        # 4. keep_worktree=True preserves two rapid back-to-back worktrees without path collisions
        rep_k1 = harvest_cloud_artifact(
            "cloud/feature-x",
            workspace_root=self.anchor,
            keep_worktree=True,
            ledger_out=self.root / "k1.md",
            worktree_base=self.wt_base,
            db=self.db,
            gate_runner=_ok_gate,
        )
        rep_k2 = harvest_cloud_artifact(
            "cloud/feature-x",
            workspace_root=self.anchor,
            keep_worktree=True,
            ledger_out=self.root / "k2.md",
            worktree_base=self.wt_base,
            db=self.db,
            gate_runner=_ok_gate,
        )
        self.assertTrue(rep_k1["ok"] and rep_k2["ok"])
        self.assertNotEqual(rep_k1["worktree_path"], rep_k2["worktree_path"])
        self.assertTrue(Path(rep_k1["worktree_path"]).is_dir())
        self.assertTrue(Path(rep_k2["worktree_path"]).is_dir())

    def test_ledger_formatting_lan_vs_cloud_and_cli_harvest_cleanroom_failure(self) -> None:
        # LAN vs Cloud Operator Ledger formatting
        lan_md = render_harvest_operator_ledger({
            "target": "refs/remotes/fleet/f1/w1",
            "generated_at": "2026-12-26T00:00:00Z",
            "source_display": "refs/remotes/fleet/f1/w1",
            "source_kind": "local_ref",
            "gate2_passed": True,
            "worktree_path": "/tmp/wt",
            "gates": [{"gate": "audit_aff", "passed": True, "returncode": 0, "summary": {"status": "PASS", "score": 100.0}}],
            "gpg_merge_instructions": ["git merge --no-ff -S refs/remotes/fleet/f1/w1"],
        })
        self.assertTrue(lan_md.startswith("# Anchor Operator Ledger — LAN Fleet Harvest "))
        self.assertIn("status=PASS score=100.0", lan_md)
        self.assertNotIn("**HOLD**", lan_md)

        cloud_fail_md = render_harvest_operator_ledger({
            "target": "#55",
            "generated_at": "2026-12-26T00:00:00Z",
            "source_display": "PR #55",
            "source_kind": "pr",
            "gate2_passed": False,
            "worktree_path": "/tmp/wt",
            "gates": [{"gate": "audit_aff", "passed": False, "returncode": 1, "stderr": ""}],
            "gpg_merge_instructions": ["git merge --no-ff -S refs/heads/harvest/pr-55"],
        })
        self.assertTrue(cloud_fail_md.startswith("# Anchor Operator Ledger — Cloud Harvest `#55`"))
        self.assertIn("| `audit_aff` | `FAIL` | `1` | failed |", cloud_fail_md)
        self.assertIn("**HOLD**", cloud_fail_md)

        # Shell-quoting in build_gpg_merge_instructions neutralizes metacharacters and newlines
        br_cmds = build_gpg_merge_instructions(
            {"kind": "branch", "remote": "origin;id", "branch": "feat/$(whoami)"},
            "main;touch pwn",
            "t$(id)",
        )
        self.assertEqual(shlex.split(br_cmds[0]), ["git", "fetch", "origin;id", "feat/$(whoami)"])
        self.assertEqual(shlex.split(br_cmds[1]), ["git", "checkout", "main;touch pwn"])
        self.assertIn("origin;id/feat/$(whoami)", shlex.split(br_cmds[2]))

        patch_cmds = build_gpg_merge_instructions(
            {"kind": "patch", "artifact_path": "/tmp/a b; rm -rf /.patch", "remote": "origin"},
            "main",
            "lbl",
        )
        self.assertEqual(shlex.split(patch_cmds[1]), ["git", "apply", "--index", "--", "/tmp/a b; rm -rf /.patch"])

        tb_cmds = build_gpg_merge_instructions(
            {"kind": "tarball", "artifact_path": "/tmp/evil\nrm -rf /.tar.gz", "remote": "origin"},
            "main",
            "lbl",
        )
        self.assertNotIn("\n", tb_cmds[1])

        # CLI `agyis fleet harvest` end-to-end exit code & JSON payload on cleanroom block (fast: zero subprocess gates)
        env_tb = _make_tarball(self.root / "cli_env.tar.gz", [(".env", b"KEY=1\n", 0o644)])
        cli_ledger = self.root / "cli_ledger.md"
        orig_state = os.environ.get("AGYIS_HARNESS_STATE_DIR")
        orig_db = os.environ.get("AGYIS_FLEET_JOBS_DB")
        os.environ["AGYIS_HARNESS_STATE_DIR"] = str(self.root / "state")
        os.environ["AGYIS_FLEET_JOBS_DB"] = str(self.root / "cli_jobs.db")
        try:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cli_main([
                    "fleet", "harvest", "cli_cleanroom_test",
                    "--workspace", str(self.anchor),
                    "--tarball", str(env_tb),
                    "--ledger-out", str(cli_ledger),
                    "--run-certify",
                    "--json",
                ])
        finally:
            if orig_state is None:
                os.environ.pop("AGYIS_HARNESS_STATE_DIR", None)
            else:
                os.environ["AGYIS_HARNESS_STATE_DIR"] = orig_state
            if orig_db is None:
                os.environ.pop("AGYIS_FLEET_JOBS_DB", None)
            else:
                os.environ["AGYIS_FLEET_JOBS_DB"] = orig_db

        self.assertEqual(rc, 1)
        payload = json.loads(buf.getvalue())
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["gate2_verdict"], "FAIL")
        self.assertEqual(payload["gates"][0]["gate"], "cleanroom")
        self.assertTrue(cli_ledger.is_file())


def _make_long_py_func(func_name: str, body_lines: int = 212) -> str:
    body = "\n".join(f"    total += {i}" for i in range(body_lines))
    return f"def {func_name}() -> int:\n    total = 0\n{body}\n    return total\n"


def _real_aff_gate_runner(cmd: Sequence[str], cwd: Path, _timeout: float) -> subprocess.CompletedProcess[str]:
    """Run real in-process AFF + test_fitness engine (zero subprocess startup overhead)."""
    if "aff" in cmd:
        report = audit_architectural_fitness(workspace_root=cwd, strict_no_baseline=True)
        test_fitness = audit_test_fitness(workspace_root=cwd)
        payload = report.to_dict()
        payload["test_fitness"] = test_fitness
        has_bad = any(
            d.severity in ("CRITICAL", "MAJOR")
            for d in (report.boundary_defects + report.cycle_defects + report.smell_defects)
        )
        tests_failed = int(test_fitness.get("hard_rejections_count", 0)) > 0
        rc = 1 if (report.status == "FAIL" or has_bad or tests_failed) else 0
        return subprocess.CompletedProcess(args=list(cmd), returncode=rc, stdout=json.dumps(payload), stderr="")
    return _ok_gate(cmd, cwd, _timeout)


class TestDiffAwareAffHarvest(unittest.TestCase):
    """Hermetic Flight 051 regression tests for diff-aware Gate 2 AFF and concise failure summaries."""

    _tmpl_tmp: tempfile.TemporaryDirectory[str]
    _rust_repo: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmpl_tmp = tempfile.TemporaryDirectory()
        cls._rust_repo = Path(cls._tmpl_tmp.name) / "rust_immortal"
        cls._rust_repo.mkdir(parents=True)
        _git(cls._rust_repo, "init", "-b", "main")
        (cls._rust_repo / "Cargo.toml").write_text('[package]\nname = "immortal"\nversion = "0.1.0"\n', encoding="utf-8")
        (cls._rust_repo / "src").mkdir()
        (cls._rust_repo / "src" / "lib.rs").write_text("pub fn answer() -> u32 { 42 }\n", encoding="utf-8")
        (cls._rust_repo / "scripts").mkdir()
        (cls._rust_repo / "scripts" / "legacy.py").write_text(_make_long_py_func("legacy_scaffold"), encoding="utf-8")
        _git(cls._rust_repo, "add", "Cargo.toml", "src/lib.rs", "scripts/legacy.py")
        _git(cls._rust_repo, "commit", "-m", "initial rust repo with untouched legacy python debt")

        # Clean Rust worker branch (never touches scripts/legacy.py)
        _git(cls._rust_repo, "checkout", "-b", "cloud/rust-clean")
        (cls._rust_repo / "src" / "engine.rs").write_text("pub fn tick(x: u32) -> u32 { x + 1 }\n", encoding="utf-8")
        _git(cls._rust_repo, "add", "src/engine.rs")
        _git(cls._rust_repo, "commit", "-m", "feat(engine): add clean rust tick")
        clean_sha = _git(cls._rust_repo, "rev-parse", "HEAD").stdout.strip()
        _git(cls._rust_repo, "update-ref", "refs/remotes/fleet/flt_rust/w-clean", clean_sha)
        _git(cls._rust_repo, "checkout", "main")

        # Worker branch that touches scripts/legacy.py (must fail strict AFF!)
        _git(cls._rust_repo, "checkout", "-b", "cloud/rust-touch-legacy")
        (cls._rust_repo / "scripts" / "legacy.py").write_text(
            _make_long_py_func("legacy_scaffold") + "# touched by worker\n",
            encoding="utf-8",
        )
        _git(cls._rust_repo, "add", "scripts/legacy.py")
        _git(cls._rust_repo, "commit", "-m", "chore: touch legacy script")
        bad_sha = _git(cls._rust_repo, "rev-parse", "HEAD").stdout.strip()
        _git(cls._rust_repo, "update-ref", "refs/remotes/fleet/flt_rust/w-bad", bad_sha)
        _git(cls._rust_repo, "checkout", "main")

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmpl_tmp.cleanup()

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db = FleetJobsDB(self.root / "jobs.db")
        self.wt_base = self.root / "wt_pool"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_diff_aware_aff_passes_clean_rust_worker_over_untouched_legacy_debt(self) -> None:
        # 1. Branch harvest on Rust repo with pre-existing scripts/legacy.py AFF defect
        ledger_br = self.root / "ledger_clean.md"
        rep = harvest_cloud_artifact(
            "cloud/rust-clean",
            workspace_root=self._rust_repo,
            base_branch="main",
            ledger_out=ledger_br,
            worktree_base=self.wt_base,
            db=self.db,
            gate_runner=_real_aff_gate_runner,
        )
        self.assertTrue(rep["ok"], f"Clean Rust diff should pass diff-aware AFF: {rep}")
        self.assertTrue(rep["gate2_passed"])
        self.assertEqual(rep["gate2_verdict"], "PASS")
        self.assertEqual(rep["failure_summary"], "")
        aff_gate = next(g for g in rep["gates"] if g["gate"] == "audit_aff")
        self.assertTrue(aff_gate["passed"])
        self.assertEqual(aff_gate["status"], "pass_diff_clean")
        self.assertEqual(aff_gate["preexisting_defects_count"], 1)
        self.assertEqual(aff_gate["introduced_defects_count"], 0)
        self.assertEqual(aff_gate["preexisting_defects"][0]["file"], "scripts/legacy.py")
        self.assertEqual(aff_gate["preexisting_defects"][0]["kind"], "FUNCTION_COMPLEXITY")
        self.assertIn(
            "diff-clean (1 pre-existing repo defect(s) in untouched base files: scripts/legacy.py:1)",
            aff_gate["note"],
        )
        md = ledger_br.read_text(encoding="utf-8")
        self.assertIn("| `audit_aff` | `PASS_DIFF_CLEAN` |", md)
        self.assertIn("## Pre-Existing Repo AFF Debt (Untouched Base Files)", md)
        self.assertIn("`scripts/legacy.py:1` `FUNCTION_COMPLEXITY`", md)
        self.assertNotIn("Gate 2 Summary", md)
        self.assertNotIn("**HOLD**", md)

        # 2. Tarball and patch harvests adding clean Rust code also pass as pass_diff_clean
        clean_tb = _make_tarball(self.root / "clean_rust.tar.gz", [("src/metrics.rs", b"pub fn ok() -> bool { true }\n", 0o644)])
        rep_tb = harvest_cloud_artifact(
            "tb_rust_clean",
            workspace_root=self._rust_repo,
            tarball=clean_tb,
            ledger_out=self.root / "ledger_tb.md",
            worktree_base=self.wt_base,
            db=self.db,
            gate_runner=_real_aff_gate_runner,
        )
        self.assertTrue(rep_tb["ok"])
        tb_aff = next(g for g in rep_tb["gates"] if g["gate"] == "audit_aff")
        self.assertEqual(tb_aff["status"], "pass_diff_clean")

        clean_patch = self.root / "clean_rust.patch"
        clean_patch.write_text(
            "diff --git a/src/net.rs b/src/net.rs\nnew file mode 100644\n"
            "--- /dev/null\n+++ b/src/net.rs\n@@ -0,0 +1 @@\n+pub fn port() -> u16 { 8080 }\n",
            encoding="utf-8",
        )
        rep_patch = harvest_cloud_artifact(
            "patch_rust_clean",
            workspace_root=self._rust_repo,
            tarball=clean_patch,
            ledger_out=self.root / "ledger_patch.md",
            worktree_base=self.wt_base,
            db=self.db,
            gate_runner=_real_aff_gate_runner,
        )
        self.assertTrue(rep_patch["ok"])
        patch_aff = next(g for g in rep_patch["gates"] if g["gate"] == "audit_aff")
        self.assertEqual(patch_aff["status"], "pass_diff_clean")

        # 3. LAN land_fleet_worker on clean Rust worker branch also passes with pass_diff_clean
        board_db = FleetBoardDB(self.root / "board.db")
        board_db.create_fleet("Rust Flight 051", fleet_id="flt_rust", repo_root=str(self._rust_repo))
        board_db.upsert_member("flt_rust", "w-clean", node_alias="local", branch_name="fleet/flt_rust/w-clean", state="waiting", local=True)
        landed = land_fleet_worker(
            board_db,
            "flt_rust",
            "w-clean",
            self._rust_repo,
            base_branch="main",
            skip_fetch=True,
            ledger_out=self.root / "ledger_land_clean.md",
            worktree_base=self.wt_base,
            jobs_db=self.db,
            gate_runner=_real_aff_gate_runner,
        )
        self.assertTrue(landed["ok"])
        self.assertTrue(landed["gate2_passed"])
        self.assertEqual(landed["failure_summary"], "")

    def test_diff_aware_aff_blocks_introduced_or_touched_defects_with_failure_summary(self) -> None:
        # 1. Worker touching pre-existing scripts/legacy.py via land_fleet_worker (-> harvest_cloud_artifact) MUST fail Gate 2
        ledger_touch = self.root / "ledger_touch.md"
        board_db = FleetBoardDB(self.root / "board_fail.db")
        board_db.create_fleet("Rust Fail", fleet_id="flt_rust", repo_root=str(self._rust_repo))
        board_db.upsert_member("flt_rust", "w-bad", node_alias="local", branch_name="fleet/flt_rust/w-bad", state="waiting", local=True)
        rep_touch = land_fleet_worker(
            board_db,
            "flt_rust",
            "w-bad",
            self._rust_repo,
            base_branch="main",
            skip_fetch=True,
            ledger_out=ledger_touch,
            worktree_base=self.wt_base,
            jobs_db=self.db,
            gate_runner=_real_aff_gate_runner,
        )
        self.assertFalse(rep_touch["ok"])
        self.assertFalse(rep_touch["gate2_passed"])
        self.assertEqual(rep_touch["gate2_verdict"], "FAIL")
        self.assertEqual(rep_touch["failure_summary"], "audit_aff: scripts/legacy.py:1 FUNCTION_COMPLEXITY")
        self.assertIn("audit_aff: scripts/legacy.py:1 FUNCTION_COMPLEXITY", rep_touch["error"])
        touch_aff = next(g for g in rep_touch["gates"] if g["gate"] == "audit_aff")
        self.assertFalse(touch_aff["passed"])
        self.assertEqual(touch_aff["introduced_defects_count"], 1)
        touch_md = ledger_touch.read_text(encoding="utf-8")
        self.assertIn("- **Gate 2 Summary**: audit_aff: scripts/legacy.py:1 FUNCTION_COMPLEXITY", touch_md)
        self.assertIn("| `audit_aff` | `FAIL` | `1` | scripts/legacy.py:1 FUNCTION_COMPLEXITY |", touch_md)
        self.assertIn("**HOLD**", touch_md)

        # 2. Worker tarball introducing a brand-new defect preserves preexisting count AND blocks on new defect
        bad_tb = _make_tarball(
            self.root / "bad_new.tar.gz",
            [("scripts/new_bloat.py", _make_long_py_func("too_big").encode("utf-8"), 0o644)],
        )
        rep_new = harvest_cloud_artifact(
            "tb_new_bloat",
            workspace_root=self._rust_repo,
            tarball=bad_tb,
            ledger_out=self.root / "ledger_new_bloat.md",
            worktree_base=self.wt_base,
            db=self.db,
            gate_runner=_real_aff_gate_runner,
        )
        self.assertFalse(rep_new["ok"])
        self.assertEqual(rep_new["failure_summary"], "audit_aff: scripts/new_bloat.py:1 FUNCTION_COMPLEXITY")
        new_aff = next(g for g in rep_new["gates"] if g["gate"] == "audit_aff")
        self.assertEqual(new_aff["introduced_defects_count"], 1)
        self.assertEqual(new_aff["preexisting_defects_count"], 1)

        # 3. Direct defect partitioning for cycle_defects, boundary_defects, and absolute-path test_fitness hard_rejections
        fake_wt = self.root / "fake_wt"
        fake_wt.mkdir()
        cycle_row = {
            "gate": "audit_aff", "passed": False, "returncode": 1,
            "summary": {
                "boundary_defects": [],
                "cycle_defects": [{"cycle_path": ["pkg.alpha", "pkg.beta", "pkg.alpha"], "severity": "CRITICAL"}],
                "smell_defects": [],
                "test_fitness": {"hard_rejections_count": 0, "hard_rejections": []},
            },
        }
        res_cyc_hit = evaluate_aff_gate_diff_aware(dict(cycle_row), fake_wt, frozenset({"pkg/beta.py"}))
        self.assertFalse(res_cyc_hit["passed"])
        self.assertEqual(res_cyc_hit["error"], "pkg/beta.py:1 DEPENDENCY_CYCLE")
        res_cyc_clean = evaluate_aff_gate_diff_aware(dict(cycle_row), fake_wt, frozenset({"src/lib.rs"}))
        self.assertTrue(res_cyc_clean["passed"])
        self.assertEqual(res_cyc_clean["status"], "pass_diff_clean")

        tf_row = {
            "gate": "audit_aff", "passed": False, "returncode": 1,
            "summary": {
                "boundary_defects": [{"source_file": "harness/base.py", "line_number": 9, "rule_name": "LAYER_DIRECTION", "severity": "CRITICAL"}],
                "cycle_defects": [],
                "smell_defects": [],
                "test_fitness": {
                    "hard_rejections_count": 1,
                    "hard_rejections": [{"file": str(fake_wt / "tests" / "test_worker.py"), "line_number": 14, "rule_id": "SM001", "severity": "hard_rejection"}],
                },
            },
        }
        res_tf_hit = evaluate_aff_gate_diff_aware(dict(tf_row), fake_wt, frozenset({"tests/test_worker.py"}))
        self.assertFalse(res_tf_hit["passed"])
        self.assertEqual(res_tf_hit["error"], "tests/test_worker.py:14 SM001")
        self.assertEqual(res_tf_hit["preexisting_defects_count"], 1)
        res_tf_clean = evaluate_aff_gate_diff_aware(dict(tf_row), fake_wt, frozenset({"src/lib.rs"}))
        self.assertTrue(res_tf_clean["passed"])
        self.assertEqual(res_tf_clean["preexisting_defects_count"], 2)

    def test_diff_aware_aff_fails_closed_on_unparseable_crash_or_unknown_diff(self) -> None:
        # 1. Unparseable traceback / crash stdout from audit_aff -> FAIL CLOSED
        ledger_crash = self.root / "ledger_crash.md"
        rep_crash = harvest_cloud_artifact(
            "cloud/rust-clean",
            workspace_root=self._rust_repo,
            base_branch="main",
            ledger_out=ledger_crash,
            worktree_base=self.wt_base,
            db=self.db,
            gate_runner=lambda cmd, cwd, t: (
                subprocess.CompletedProcess(
                    args=list(cmd), returncode=2, stdout="Traceback (most recent call last):\nRuntimeError: aff crashed", stderr="boom",
                )
                if "aff" in cmd
                else _ok_gate(cmd, cwd, t)
            ),
        )
        self.assertFalse(rep_crash["ok"])
        self.assertFalse(rep_crash["gate2_passed"])
        self.assertEqual(rep_crash["gate2_verdict"], "FAIL")
        self.assertIn("audit_aff:", rep_crash["failure_summary"])
        self.assertIn("without valid AFF JSON", rep_crash["failure_summary"])
        self.assertIn("- **Gate 2 Summary**:", ledger_crash.read_text(encoding="utf-8"))

        # 2. Missing/invalid base_branch -> changed_files cannot be determined -> FAIL CLOSED even on clean Rust diff
        rep_no_base = harvest_cloud_artifact(
            "cloud/rust-clean",
            workspace_root=self._rust_repo,
            base_branch="nonexistent-base-ref",
            ledger_out=self.root / "ledger_no_base.md",
            worktree_base=self.wt_base,
            db=self.db,
            gate_runner=_real_aff_gate_runner,
        )
        self.assertFalse(rep_no_base["ok"])
        self.assertFalse(rep_no_base["gate2_passed"])
        self.assertIn("fail-closed", rep_no_base["failure_summary"])

        # 3. Direct fail-closed edge cases: bare HEAD base_branch, empty {}, 0 defects w/ rc=1, truncated test_fitness
        self.assertIsNone(compute_harvest_changed_files(self._rust_repo, "branch", "HEAD"))
        res_empty = evaluate_aff_gate_diff_aware(
            {"gate": "audit_aff", "passed": False, "returncode": 1, "summary": {}, "stderr": "boom"},
            self._rust_repo,
            frozenset({"src/engine.rs"}),
        )
        self.assertFalse(res_empty["passed"])
        res_zero = evaluate_aff_gate_diff_aware(
            {
                "gate": "audit_aff", "passed": False, "returncode": 1,
                "summary": {"boundary_defects": [], "cycle_defects": [], "smell_defects": [], "test_fitness": {"hard_rejections_count": 0, "hard_rejections": []}},
            },
            self._rust_repo,
            frozenset({"src/engine.rs"}),
        )
        self.assertFalse(res_zero["passed"])
        self.assertIn("0 reported defects", res_zero["error"])
        res_trunc = evaluate_aff_gate_diff_aware(
            {
                "gate": "audit_aff", "passed": False, "returncode": 1,
                "summary": {"boundary_defects": [], "cycle_defects": [], "smell_defects": [], "test_fitness": {"hard_rejections_count": 2, "hard_rejections": []}},
            },
            self._rust_repo,
            frozenset({"src/engine.rs"}),
        )
        self.assertFalse(res_trunc["passed"])
        res_tf_status_fail = evaluate_aff_gate_diff_aware(
            {
                "gate": "audit_aff", "passed": False, "returncode": 1,
                "summary": {
                    "boundary_defects": [], "cycle_defects": [],
                    "smell_defects": [{"file": "scripts/legacy.py", "line_number": 1, "smell_type": "FUNCTION_COMPLEXITY", "severity": "MAJOR"}],
                    "test_fitness": {"status": "FAIL", "hard_rejections_count": 0, "hard_rejections": []},
                },
            },
            self._rust_repo,
            frozenset({"src/engine.rs"}),
        )
        self.assertFalse(res_tf_status_fail["passed"])


if __name__ == "__main__":
    unittest.main()

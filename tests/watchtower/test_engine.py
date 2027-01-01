# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit and integration tests for Watchtower v2 core engine."""

from __future__ import annotations

import datetime
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import pytest

from tests.helpers.git import commit_file, git_run, make_repo

pytestmark = pytest.mark.integration

from harness.watchtower import (
    MAX_ENGINE_CACHE,
    SCHEMA_VERSION,
    TranscriptMetricsCache,
    WatchtowerEngine,
    aggregate_24h_metrics,
    compute_ai_psychosis,
    compute_vibe_score,
    detect_local_gemma_runtime,
    discover_repo_roots,
    fmt_tokens_m,
    generate_personalized_fleet_brief,
    get_default_engine,
    resolve_watchtower_state_dir,
)
from harness.watchtower.engine import _ENGINE_CACHE
from harness.watchtower.scanners import scan_health, scan_opencode, scan_repos, scan_transcripts_and_lineage


def _iso_utc(ts: float) -> str:
    return datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc).isoformat().replace("+00:00", "Z")


def _write_transcript(brain_dir: Path, cid: str, events: list[dict], *, mtime: float | None = None) -> Path:
    tf = brain_dir / cid / ".system_generated" / "logs" / "transcript.jsonl"
    tf.parent.mkdir(parents=True, exist_ok=True)
    tf.write_text("\n".join(json.dumps(ev) for ev in events) + "\n", encoding="utf-8")
    if mtime is not None:
        os.utime(tf, (mtime, mtime))
    return tf


def _init_git_repo(
    repo_dir: Path,
    *,
    commit_ts: int,
    dirty: bool = False,
    tracked_dirty: bool = False,
    subdir_dirty_ts: float | None = None,
    branch_name: str | None = None,
    touch_ts: float | None = None,
) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Watchtower Test",
        "GIT_AUTHOR_EMAIL": "watchtower@example.com",
        "GIT_COMMITTER_NAME": "Watchtower Test",
        "GIT_COMMITTER_EMAIL": "watchtower@example.com",
        "GIT_AUTHOR_DATE": f"{commit_ts} +0000",
        "GIT_COMMITTER_DATE": f"{commit_ts} +0000",
    }
    init_cmd = ["git", "-C", str(repo_dir), "init", "-q"]
    if branch_name:
        init_cmd.extend(["-b", branch_name])
    subprocess.run(init_cmd, check=True, env=env)
    (repo_dir / "README.md").write_text("hello\n", encoding="utf-8")
    (repo_dir / "src").mkdir(exist_ok=True)
    (repo_dir / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo_dir), "add", "README.md", "src/app.py"], check=True, env=env)
    subprocess.run(["git", "-C", str(repo_dir), "commit", "-q", "-m", "initial commit"], check=True, env=env)
    if dirty:
        wip_file = repo_dir / "wip.txt"
        wip_file.write_text("uncommitted work\n", encoding="utf-8")
        if touch_ts is not None:
            os.utime(wip_file, (touch_ts, touch_ts))
    if tracked_dirty:
        app_file = repo_dir / "src" / "app.py"
        app_file.write_text("x = 2\n", encoding="utf-8")
        if subdir_dirty_ts is not None:
            os.utime(app_file, (subdir_dirty_ts, subdir_dirty_ts))
        elif touch_ts is not None:
            os.utime(app_file, (touch_ts, touch_ts))
    if touch_ts is not None:
        head_log = repo_dir / ".git" / "logs" / "HEAD"
        if head_log.is_file():
            os.utime(head_log, (touch_ts, touch_ts))
        git_idx = repo_dir / ".git" / "index"
        if git_idx.is_file():
            os.utime(git_idx, (touch_ts, touch_ts))
        os.utime(repo_dir, (touch_ts, touch_ts))


class TestWatchtowerMetrics(unittest.TestCase):
    """Tests for bounded transcript cache, Vibe Score, and AI Psychosis Index."""

    def test_transcript_cache_hit_invalidation_and_lru_eviction(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            brain = Path(tmp) / "brain"
            now = time.time()
            cache = TranscriptMetricsCache(max_entries=2)

            tf_a = _write_transcript(
                brain,
                "11111111-1111-1111-1111-111111111111",
                [{"type": "USER_INPUT", "content": "Alpha task", "created_at": _iso_utc(now - 60)}],
            )
            tf_b = _write_transcript(
                brain,
                "22222222-2222-2222-2222-222222222222",
                [{"type": "USER_INPUT", "content": "Beta task", "created_at": _iso_utc(now - 30)}],
            )
            tf_c = _write_transcript(
                brain,
                "33333333-3333-3333-3333-333333333333",
                [{"type": "USER_INPUT", "content": "Gamma task", "created_at": _iso_utc(now - 10)}],
            )

            first_a = cache.get_or_parse("11111111-1111-1111-1111-111111111111", tf_a, now_ts=now)
            second_a = cache.get_or_parse("11111111-1111-1111-1111-111111111111", tf_a, now_ts=now)
            self.assertIs(first_a, second_a)
            self.assertEqual(first_a["first_title"], "Alpha task")

            # Mutating file invalidates cached entry via (st_mtime_ns, st_size)
            with tf_a.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps({"type": "PLANNER_RESPONSE", "created_at": _iso_utc(now - 20)}) + "\n")
            third_a = cache.get_or_parse("11111111-1111-1111-1111-111111111111", tf_a, now_ts=now)
            self.assertIsNot(third_a, first_a)
            self.assertEqual(third_a["total_steps"], 2)

            # LRU eviction: populate B, touch A so B is LRU, then insert C -> B evicted
            cache.get_or_parse("22222222-2222-2222-2222-222222222222", tf_b, now_ts=now)
            cache.get_or_parse("11111111-1111-1111-1111-111111111111", tf_a, now_ts=now)
            cache.get_or_parse("33333333-3333-3333-3333-333333333333", tf_c, now_ts=now)
            self.assertEqual(len(cache), 2)
            self.assertIn("11111111-1111-1111-1111-111111111111", cache)
            self.assertIn("33333333-3333-3333-3333-333333333333", cache)
            self.assertNotIn("22222222-2222-2222-2222-222222222222", cache)

    def test_vibe_score_all_sleep_brackets(self) -> None:
        cases = [
            (8, "Recharged"),
            (14, "Deep Rest"),
            (5, "Rested"),
            (2, "Power Nap"),
            (0, "No-Sleep Grind"),
        ]
        for sleep_h, expected_label in cases:
            res = compute_vibe_score(cache_hit_pct=92.0, sleep_hours=sleep_h, p0_count=0, steps_24h=400)
            self.assertEqual(res["label"], expected_label)
            self.assertEqual(res["sleep_hours"], sleep_h)
            self.assertGreaterEqual(res["score"], 50)
            self.assertLessEqual(res["score"], 100)

        # Floor never drops below 50 even with heavy P0s and zero steps
        low = compute_vibe_score(cache_hit_pct=0.0, sleep_hours=0, p0_count=10, steps_24h=0)
        self.assertEqual(low["score"], 50)

    def test_ai_psychosis_all_tiers(self) -> None:
        singularity = compute_ai_psychosis(15000, 700.0, 140, 0, 5, 30)
        self.assertEqual(singularity["tier"], "Full Singularity")
        self.assertEqual(singularity["short_tier"], "Singularity")
        self.assertGreaterEqual(singularity["score"], 90)

        term_vel = compute_ai_psychosis(10000, 550.0, 100, 2, 3, 18)
        self.assertEqual(term_vel["tier"], "Terminal Velocity")
        self.assertEqual(term_vel["short_tier"], "Term. Vel.")

        orchestrator = compute_ai_psychosis(6000, 340.0, 90, 8, 4, 10)
        self.assertEqual(orchestrator["tier"], "Orchestrator Brain")
        self.assertEqual(orchestrator["short_tier"], "Orchestrator")
        self.assertIn("clinically productive", orchestrator["tooltip"])

        prompt_curious = compute_ai_psychosis(1500, 180.0, 40, 5, 2, 4)
        self.assertEqual(prompt_curious["tier"], "Prompt Curious")
        self.assertEqual(prompt_curious["short_tier"], "Prompting")

        grass = compute_ai_psychosis(100, 10.0, 3, 10, 1, 1)
        self.assertEqual(grass["tier"], "Grass Touched")
        self.assertEqual(grass["short_tier"], "Grounded")
        self.assertLess(grass["score"], 25)

        with self.subTest("fmt_tokens_m_rollover_and_billion_metrics_display"):
            self.assertEqual(fmt_tokens_m(None), "--")
            self.assertEqual(fmt_tokens_m(True), "--")
            self.assertEqual(fmt_tokens_m(-5.0), "--")
            self.assertEqual(fmt_tokens_m(float("nan")), "--")
            self.assertEqual(fmt_tokens_m(float("inf")), "--")
            self.assertEqual(fmt_tokens_m(0.0), "0.0M")
            self.assertEqual(fmt_tokens_m(365.3), "365.3M")
            self.assertEqual(fmt_tokens_m(999.9), "999.9M")
            self.assertEqual(fmt_tokens_m(999.96), "1.00B")
            self.assertEqual(fmt_tokens_m(1000.0), "1.00B")
            self.assertEqual(fmt_tokens_m(1202.2), "1.20B")
            self.assertEqual(fmt_tokens_m(999999.0), "1.00T")
            self.assertEqual(fmt_tokens_m(1_000_000.0), "1.00T")

            now = time.time()
            parsed = {
                "cid-billion": {
                    "events_30h": [
                        (now - 120, 60_000_000, 1_140_000_000, 2_200_000, 0),
                    ],
                }
            }
            metrics = aggregate_24h_metrics(parsed, now, max_gen=2, commits_24h=132)
            self.assertEqual(metrics["total_tokens"], 1_202_200_000)
            self.assertEqual(metrics["total_tokens_m"], 1202.2)
            self.assertEqual(metrics["total_tokens_display"], "1.20B")
            self.assertEqual(metrics["safety_blocks_24h"], 0)

            psy = compute_ai_psychosis(26000, metrics["total_tokens_m"], 132, 13, 2, 132)
            self.assertIn("1.20B tok", psy["tooltip"])
            self.assertNotIn("1202.2M", psy["tooltip"])

        with self.subTest("safety_blocks_24h_detection_window_and_bound"):
            with tempfile.TemporaryDirectory() as tmp:
                brain = Path(tmp) / "brain"
                now = time.time()
                c_safe = "44444444-4444-4444-4444-444444444441"
                c_bound = "55555555-5555-5555-5555-555555555552"
                _write_transcript(
                    brain,
                    c_safe,
                    [
                        # Prose mentioning safety filters in non-ERROR_MESSAGE must NOT count
                        {
                            "type": "USER_INPUT",
                            "content": "Why was output blocked by content safety filters?",
                            "created_at": _iso_utc(now - 600),
                        },
                        {
                            "type": "PLANNER_RESPONSE",
                            "content": "Sometimes blocked by Gemini's filters happens.",
                            "created_at": _iso_utc(now - 550),
                        },
                        # Non-safety ERROR_MESSAGE must NOT count
                        {
                            "type": "ERROR_MESSAGE",
                            "content": "RESOURCE_EXHAUSTED: HTTP 429 quota exceeded",
                            "created_at": _iso_utc(now - 500),
                        },
                        # Safety ERROR_MESSAGE older than 24h (within 30h) must NOT count in 24h metric
                        {
                            "type": "ERROR_MESSAGE",
                            "content": "Model output blocked by content safety filters.",
                            "created_at": _iso_utc(now - 26 * 3600),
                        },
                        # 3 valid trailing-24h safety block events across content, error string, and dict error
                        {
                            "type": "ERROR_MESSAGE",
                            "content": "Model output blocked by content safety filters. Retries remaining: 2",
                            "created_at": _iso_utc(now - 400),
                        },
                        {
                            "type": "ERROR_MESSAGE",
                            "error": "Response was blocked by Gemini's filters.",
                            "created_at": _iso_utc(now - 300),
                        },
                        {
                            "type": "CORTEX_STEP_TYPE_ERROR_MESSAGE",
                            "error": {"message": "Output blocked by content safety filter."},
                            "created_at": _iso_utc(now - 200),
                        },
                    ],
                    mtime=now - 200,
                )
                cache = TranscriptMetricsCache()
                _, m_safe, _ = scan_transcripts_and_lineage(brain, cache, now, {})
                self.assertEqual(m_safe["safety_blocks_24h"], 3)

                # Verify per-transcript safety block timestamp buffer is strictly bounded at 256
                _write_transcript(
                    brain,
                    c_bound,
                    [
                        {
                            "type": "ERROR_MESSAGE",
                            "content": "Blocked by content safety filters",
                            "created_at": _iso_utc(now - 300 + i),
                        }
                        for i in range(270)
                    ],
                    mtime=now - 10,
                )
                parsed_bound = cache.get_or_parse(
                    c_bound,
                    brain / c_bound / ".system_generated" / "logs" / "transcript.jsonl",
                    now_ts=now,
                )
                self.assertEqual(len(parsed_bound["safety_block_ts_30h"]), 256)
                _, m_both, _ = scan_transcripts_and_lineage(brain, cache, now, {})
                self.assertEqual(m_both["safety_blocks_24h"], 259)


class TestWatchtowerScanners(unittest.TestCase):
    """Tests for Crosstalk lineage collapse, Git active-WIP grace, OpenCode RO, and health probes."""

    _template_td: tempfile.TemporaryDirectory[str]
    _old_template_repo: Path
    _recent_template_repo: Path

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls._template_td = tempfile.TemporaryDirectory()
        now_i = int(time.time())
        cls._old_template_repo = make_repo(
            Path(cls._template_td.name) / "old_template_repo",
            user_name="Watchtower Test",
            user_email="watchtower@example.com",
        )
        (cls._old_template_repo / "README.md").write_text("hello\n", encoding="utf-8")
        (cls._old_template_repo / "src").mkdir(exist_ok=True)
        (cls._old_template_repo / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
        git_run(cls._old_template_repo, "add", "README.md", "src/app.py")
        old_ts = f"{now_i - 96 * 3600} +0000"
        git_run(
            cls._old_template_repo,
            "commit",
            "-q",
            "-m",
            "initial commit",
            env_extra={"GIT_AUTHOR_DATE": old_ts, "GIT_COMMITTER_DATE": old_ts},
        )
        cls._recent_template_repo = Path(cls._template_td.name) / "recent_template_repo"
        shutil.copytree(cls._old_template_repo, cls._recent_template_repo, symlinks=True)
        recent_ts = f"{now_i - 3600} +0000"
        git_run(
            cls._recent_template_repo,
            "commit",
            "-q",
            "--amend",
            "--no-edit",
            f"--date={recent_ts}",
            env_extra={"GIT_AUTHOR_DATE": recent_ts, "GIT_COMMITTER_DATE": recent_ts},
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls._template_td.cleanup()
        super().tearDownClass()

    def _clone_template_repo(
        self,
        repo_dir: Path,
        *,
        recent: bool = False,
        dirty: bool = False,
        tracked_dirty: bool = False,
        subdir_dirty_ts: float | None = None,
        branch_name: str | None = None,
        touch_ts: float | None = None,
    ) -> None:
        src = self._recent_template_repo if recent else self._old_template_repo
        shutil.copytree(src, repo_dir, symlinks=True)
        if branch_name:
            subprocess.run(["git", "-C", str(repo_dir), "checkout", "-q", "-b", branch_name], check=True)
        if dirty:
            wip_file = repo_dir / "wip.txt"
            wip_file.write_text("uncommitted work\n", encoding="utf-8")
            if touch_ts is not None:
                os.utime(wip_file, (touch_ts, touch_ts))
        if tracked_dirty:
            app_file = repo_dir / "src" / "app.py"
            app_file.write_text("x = 2\n", encoding="utf-8")
            if subdir_dirty_ts is not None:
                os.utime(app_file, (subdir_dirty_ts, subdir_dirty_ts))
            elif touch_ts is not None:
                os.utime(app_file, (touch_ts, touch_ts))
        if touch_ts is not None:
            head_log = repo_dir / ".git" / "logs" / "HEAD"
            if head_log.is_file():
                os.utime(head_log, (touch_ts, touch_ts))
            git_idx = repo_dir / ".git" / "index"
            if git_idx.is_file():
                os.utime(git_idx, (touch_ts, touch_ts))
            os.utime(repo_dir, (touch_ts, touch_ts))

    def test_crosstalk_3gen_lineage_collapse_and_superseded_p0_suppression(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            brain = Path(tmp) / "brain"
            now = time.time()
            c1 = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaa1"
            c2 = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbb2"
            c3 = "cccccccc-cccc-cccc-cccc-ccccccccccc3"

            # Gen 1 had an unresolved ask_question AND an error, but was handed off to Gen 2
            _write_transcript(
                brain,
                c1,
                [
                    {"type": "USER_INPUT", "content": "Wave 1 root task", "created_at": _iso_utc(now - 3600), "input_tokens": 1000, "cache_read_tokens": 9000},
                    {
                        "type": "PLANNER_RESPONSE",
                        "status": "ERROR",
                        "created_at": _iso_utc(now - 3500),
                        "tool_calls": [{"name": "ask_question", "status": "PENDING"}],
                    },
                ],
                mtime=now - 3500,
            )
            # Gen 2 succeeded Gen 1, also ended in error, but handed off to Gen 3
            _write_transcript(
                brain,
                c2,
                [
                    {
                        "type": "USER_INPUT",
                        "content": f"[CROSSTALK-V1]\nfrom: {c1}\n[CROSSTALK-HOP: 1]\nWave 2 continuation",
                        "created_at": _iso_utc(now - 1800),
                        "input_tokens": 2000,
                        "cache_read_tokens": 18000,
                    },
                    {"type": "PLANNER_RESPONSE", "status": "ERROR", "created_at": _iso_utc(now - 1700)},
                ],
                mtime=now - 1700,
            )
            # Gen 3 is the live active successor
            _write_transcript(
                brain,
                c3,
                [
                    {
                        "type": "USER_INPUT",
                        "content": f"[CROSSTALK-V1]\nsource: {c2}\n[CROSSTALK-HOP: 2]\nWave 3 active",
                        "created_at": _iso_utc(now - 120),
                        "input_tokens": 500,
                        "cache_read_tokens": 4500,
                    },
                    {"type": "PLANNER_RESPONSE", "status": "DONE", "created_at": _iso_utc(now - 60)},
                ],
                mtime=now - 60,
            )

            cache = TranscriptMetricsCache()
            items, metrics, newest_ts = scan_transcripts_and_lineage(brain, cache, now, {})
            by_id = {item["id"]: item for item in items}

            self.assertEqual(by_id[f"thread:{c1}"]["tier"], "retired")
            self.assertEqual(by_id[f"thread:{c1}"]["badge"], "HANDED OFF")
            self.assertTrue(by_id[f"thread:{c1}"]["superseded"])

            self.assertEqual(by_id[f"thread:{c2}"]["tier"], "retired")
            self.assertEqual(by_id[f"thread:{c2}"]["badge"], "HANDED OFF")
            self.assertEqual(by_id[f"thread:{c2}"]["gen"], 2)

            self.assertEqual(by_id[f"thread:{c3}"]["tier"], "p1")
            self.assertEqual(by_id[f"thread:{c3}"]["gen"], 3)
            self.assertIn("Gen 3", by_id[f"thread:{c3}"]["badge"])
            self.assertEqual(metrics["max_gen"], 3)
            self.assertEqual(metrics["active_transcripts_24h"], 3)
            self.assertGreater(newest_ts, now - 120)

    def test_git_scan_active_wip_grace_vs_stale_wip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            dev_root = home / "workspace"
            now = time.time()

            # 1. Active edited repo in subdir even when last commit is >72h old -> P1 ACTIVE WIP (never dropped, never false stale!)
            active_subdir_repo = dev_root / "active-app"
            self._clone_template_repo(
                active_subdir_repo,
                tracked_dirty=True,
                subdir_dirty_ts=now - 120,
                touch_ts=now - 96 * 3600,
            )
            # 2. Stale tracked dirty repo (>45m idle) -> Strict P0 keeps it in P1 · STALE WIP
            stale_tracked_repo = dev_root / "stale-tracked"
            self._clone_template_repo(stale_tracked_repo, recent=True, tracked_dirty=True, touch_ts=now - 3600)
            # 3. Stale untracked-only repo (>45m idle) -> P2 · UNTRACKED
            untracked_repo = dev_root / "untracked-only"
            self._clone_template_repo(untracked_repo, recent=True, dirty=True, touch_ts=now - 3600)
            # 4. Merge conflict repo -> immediate P0 · CONFLICT
            conflict_repo = dev_root / "conflict-app"
            self._clone_template_repo(conflict_repo, recent=True, touch_ts=now - 300)
            env = {
                **os.environ,
                "GIT_AUTHOR_NAME": "Watchtower Test",
                "GIT_AUTHOR_EMAIL": "watchtower@example.com",
                "GIT_COMMITTER_NAME": "Watchtower Test",
                "GIT_COMMITTER_EMAIL": "watchtower@example.com",
            }
            subprocess.run(["git", "-C", str(conflict_repo), "checkout", "-q", "-b", "feat/c"], check=True, env=env)
            (conflict_repo / "README.md").write_text("branch side\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(conflict_repo), "commit", "-q", "-am", "branch edit"], check=True, env=env)
            subprocess.run(["git", "-C", str(conflict_repo), "checkout", "-q", "-"], check=True, env=env)
            (conflict_repo / "README.md").write_text("main side\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(conflict_repo), "commit", "-q", "-am", "main edit"], check=True, env=env)
            subprocess.run(["git", "-C", str(conflict_repo), "merge", "feat/c"], check=False, capture_output=True, env=env)

            # 5. Secondary worktree on a feature branch with unmerged commits -> P1 · WT (not 0 via HEAD..HEAD!)
            wt_repo = dev_root / "wt-app"
            self._clone_template_repo(wt_repo, branch_name="feat/base", touch_ts=now - 4000)
            wt_dir = dev_root / "wt-secondary"
            subprocess.run(["git", "-C", str(wt_repo), "worktree", "add", "-q", "-b", "feat/wt", str(wt_dir)], check=True, env=env)
            (wt_dir / "wt_change.txt").write_text("ahead commit\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(wt_dir), "add", "wt_change.txt"], check=True, env=env)
            wt_env = {**env, "GIT_AUTHOR_DATE": f"{int(now - 3800)} +0000", "GIT_COMMITTER_DATE": f"{int(now - 3800)} +0000"}
            subprocess.run(["git", "-C", str(wt_dir), "commit", "-q", "-m", "wt commit"], check=True, env=wt_env)
            os.utime(wt_repo / ".git" / "logs" / "HEAD", (now - 3800, now - 3800))
            os.utime(wt_repo, (now - 3800, now - 3800))

            items, heads, commits_24h = scan_repos([dev_root], now, home_dir=home)
            by_title = {item["title"]: item for item in items}

            self.assertGreaterEqual(commits_24h, 4)
            self.assertEqual(len(heads), 5)
            self.assertEqual(by_title["~/workspace/active-app"]["tier"], "p1")
            self.assertEqual(by_title["~/workspace/active-app"]["badge"], "P1 · ACTIVE WIP")
            self.assertLess(by_title["~/workspace/active-app"]["age_s"], 300)

            self.assertEqual(by_title["~/workspace/stale-tracked"]["tier"], "p1")
            self.assertEqual(by_title["~/workspace/stale-tracked"]["badge"], "P1 · STALE WIP")

            self.assertEqual(by_title["~/workspace/untracked-only"]["tier"], "p2")
            self.assertEqual(by_title["~/workspace/untracked-only"]["badge"], "P2 · UNTRACKED")

            self.assertEqual(by_title["~/workspace/conflict-app"]["tier"], "p0")
            self.assertEqual(by_title["~/workspace/conflict-app"]["badge"], "P0 · CONFLICT")

            self.assertEqual(by_title["~/workspace/wt-app"]["tier"], "p1")
            self.assertEqual(by_title["~/workspace/wt-app"]["badge"], "P1 · WT")
            self.assertIn("1 unmerged wt", by_title["~/workspace/wt-app"]["sub"])

        with self.subTest("conversation_summaries_db_crosstalk_titles_and_tail_accuracy"):
            with tempfile.TemporaryDirectory() as tmp:
                app_root = Path(tmp)
                brain = app_root / "brain"
                now = time.time()

                c_run = "11111111-1111-1111-1111-111111111101"
                c_ask_answered = "11111111-1111-1111-1111-111111111102"
                c_err_recovered = "11111111-1111-1111-1111-111111111103"
                c_err_stale = "11111111-1111-1111-1111-111111111104"
                c_xtalk = "11111111-1111-1111-1111-111111111105"
                c_sub = "11111111-1111-1111-1111-111111111106"

                # Running thread with canonical title in conversation_summaries.db
                _write_transcript(
                    brain,
                    c_run,
                    [{"type": "USER_INPUT", "content": "raw prompt text", "created_at": _iso_utc(now - 30)}],
                    mtime=now - 30,
                )
                # Answered ask_question followed by GENERIC + PLANNER_RESPONSE -> MUST NOT be P0 ASK
                _write_transcript(
                    brain,
                    c_ask_answered,
                    [
                        {"type": "USER_INPUT", "content": "Initial task", "created_at": _iso_utc(now - 120)},
                        {"type": "PLANNER_RESPONSE", "status": "DONE", "tool_calls": [{"name": "ask_question"}], "created_at": _iso_utc(now - 90)},
                        {"type": "GENERIC", "status": "DONE", "created_at": _iso_utc(now - 60)},
                        {"type": "PLANNER_RESPONSE", "status": "DONE", "created_at": _iso_utc(now - 40)},
                    ],
                    mtime=now - 40,
                )
                # Error 2 steps ago followed by clean recovery -> MUST NOT be P0 ERR
                _write_transcript(
                    brain,
                    c_err_recovered,
                    [
                        {"type": "USER_INPUT", "content": "Recoverable task", "created_at": _iso_utc(now - 180)},
                        {"type": "ERROR_MESSAGE", "status": "ERROR", "created_at": _iso_utc(now - 120)},
                        {"type": "PLANNER_RESPONSE", "status": "DONE", "created_at": _iso_utc(now - 50)},
                    ],
                    mtime=now - 50,
                )
                # Old settled (>90m) abandoned thread ending in error -> MUST retire, NOT P0 ERR
                _write_transcript(
                    brain,
                    c_err_stale,
                    [
                        {"type": "USER_INPUT", "content": "Old abandoned thread", "created_at": _iso_utc(now - 7200)},
                        {"type": "PLANNER_RESPONSE", "status": "ERROR", "created_at": _iso_utc(now - 6000)},
                    ],
                    mtime=now - 6000,
                )
                # Crosstalk envelope without DB title -> MUST strip entire envelope (including custom headers) and leading tags/blanks
                c_origin = "11111111-1111-1111-1111-111111111199"
                _write_transcript(
                    brain,
                    c_xtalk,
                    [
                        {
                            "type": "USER_INPUT",
                            "content": (
                                "<USER_REQUEST>\n[CROSSTALK-V1] [CROSSTALK-HOP: 1/2]\n"
                                f"from_cid: {c_origin}\nenvelope_banner_ignore_me\nintent: succession\n[/CROSSTALK-V1]\n\n"
                                "<meta-tag>\n## Summary\nFlight 047 pipeline continuation\n</USER_REQUEST>"
                            ),
                            "created_at": _iso_utc(now - 80),
                        },
                    ],
                    mtime=now - 80,
                )
                # Subagent whose parent_conversation_id only appears in conversation_summaries.db
                _write_transcript(
                    brain,
                    c_sub,
                    [{"type": "USER_INPUT", "content": "Subagent helper", "created_at": _iso_utc(now - 20)}],
                    mtime=now - 20,
                )

                con = sqlite3.connect(str(app_root / "conversation_summaries.db"))
                con.execute(
                    "CREATE TABLE conversation_summaries ("
                    "conversation_id TEXT PRIMARY KEY, title TEXT, agent_name TEXT, "
                    "parent_conversation_id TEXT, step_count INTEGER, status TEXT)"
                )
                con.executemany(
                    "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?)",
                    [
                        (c_run, "Watchtower Fleet View Audit", "", "", 12, "CASCADE_RUN_STATUS_RUNNING"),
                        (c_sub, "", "self", c_run, 5, "CASCADE_RUN_STATUS_IDLE"),
                    ],
                )
                con.commit()
                con.close()

                cache = TranscriptMetricsCache()
                items, _, _ = scan_transcripts_and_lineage(brain, cache, now, {})
                by_id = {it["id"]: it for it in items}

                self.assertEqual(by_id[f"thread:{c_run}"]["title"], "Watchtower Fleet View Audit")
                self.assertEqual(by_id[f"thread:{c_run}"]["tier"], "p1")
                self.assertEqual(by_id[f"thread:{c_run}"]["badge"], "P1 · RUN")
                self.assertEqual(by_id[f"thread:{c_ask_answered}"]["tier"], "p1")
                self.assertEqual(by_id[f"thread:{c_err_recovered}"]["tier"], "p1")
                self.assertEqual(by_id[f"thread:{c_err_stale}"]["tier"], "retired")
                self.assertEqual(by_id[f"thread:{c_xtalk}"]["title"], "Flight 047 pipeline continuation")
                self.assertNotIn(f"thread:{c_sub}", by_id)

                # Contiguous sleep_hours vs total idle_hours: 1h on / 1h off should report sleep_hours == 1, idle_hours == 12
                alt_events = [(now - (h * 3600) - 60, 100, 900, 10, 0) for h in range(0, 24, 2)]
                alt_metrics = aggregate_24h_metrics({"alt": {"events_30h": alt_events}}, now)
                self.assertEqual(alt_metrics["sleep_hours"], 1)
                self.assertEqual(alt_metrics["idle_hours"], 12)

    def test_opencode_ro_scan_and_missing_graceful_degradation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            now = time.time()
            errors: list[str] = []

            # Missing DB -> graceful empty list, zero errors
            self.assertEqual(scan_opencode(root / "missing.db", now, errors), [])
            self.assertEqual(errors, [])

            # Empty DB missing session_v2 table -> graceful no-op, zero errors
            empty_db = root / "empty.db"
            sqlite3.connect(str(empty_db)).close()
            self.assertEqual(scan_opencode(empty_db, now, errors), [])
            self.assertEqual(errors, [])

            # Valid DB with top-level & child sessions
            oc_db = root / "opencode.db"
            work_dir = root / "proj"
            work_dir.mkdir()
            con = sqlite3.connect(str(oc_db))
            con.execute(
                "CREATE TABLE session_v2 (id TEXT, title TEXT, directory TEXT, time_updated INTEGER, parent_id TEXT)"
            )
            con.execute(
                "INSERT INTO session_v2 VALUES (?, ?, ?, ?, ?)",
                ("oc-1", "Refactor engine", str(work_dir), int((now - 300) * 1000), None),
            )
            con.execute(
                "INSERT INTO session_v2 VALUES (?, ?, ?, ?, ?)",
                ("oc-child", "Child task", str(work_dir), int((now - 100) * 1000), "oc-1"),
            )
            con.commit()
            con.close()

            oc_items = scan_opencode(oc_db, now, errors, home_dir=root)
            self.assertEqual(len(oc_items), 1)
            self.assertEqual(oc_items[0]["id"], "opencode:oc-1")
            self.assertEqual(oc_items[0]["tier"], "p1")
            self.assertIn("(non-git)", oc_items[0]["sub"])
            self.assertEqual(errors, [])

    def test_health_probes_telemetry_lag_systemd_and_disk_pressure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            now = time.time()
            tdb = root / "telemetry.db"
            con = sqlite3.connect(str(tdb))
            con.execute("CREATE TABLE sessions (id TEXT, end_time TEXT)")
            con.execute("INSERT INTO sessions VALUES (?, ?)", ("s1", _iso_utc(now - 7200)))
            con.commit()
            con.close()

            fake_usage = SimpleNamespace(total=100 * 1024**3, used=95 * 1024**3, free=5 * 1024**3)
            errors: list[str] = []
            with (
                patch("harness.watchtower.scanners.sys.platform", "linux"),
                patch(
                    "harness.watchtower.scanners.subprocess.check_output",
                    return_value="● agyis-sync.service loaded failed failed Agyis Telemetry Sync\n",
                ),
                patch("harness.watchtower.scanners.shutil.disk_usage", return_value=fake_usage),
            ):
                items, info = scan_health(now, now - 60, tdb, errors, home_dir=root)

            by_id = {item["id"]: item for item in items}
            self.assertIn("health:telemetry_db_stall", by_id)
            self.assertTrue(by_id["health:telemetry_db_stall"]["remediation"]["eligible"])
            self.assertFalse(info["telemetry_db_ok"])

            self.assertIn("env:systemd_failed:agyis-sync.service", by_id)
            self.assertTrue(by_id["env:systemd_failed:agyis-sync.service"]["remediation"]["eligible"])
            self.assertEqual(info["failed_critical_units"], ["agyis-sync.service"])

            # Optional WATCHTOWER_CRITICAL_SYSTEMD_PREFIXES extension routes cleanly to default_target_project
            with (
                patch("harness.watchtower.scanners.sys.platform", "linux"),
                patch.dict(os.environ, {"WATCHTOWER_CRITICAL_SYSTEMD_PREFIXES": "custom-"}, clear=False),
                patch(
                    "harness.watchtower.scanners.subprocess.check_output",
                    return_value="● custom-worker.service loaded failed failed Custom Worker\n",
                ),
                patch("harness.watchtower.scanners.shutil.disk_usage", return_value=fake_usage),
            ):
                ext_items, ext_info = scan_health(now, now - 60, None, errors, home_dir=root, default_target_project="my-app")
            ext_by_id = {item["id"]: item for item in ext_items}
            self.assertIn("env:systemd_failed:custom-worker.service", ext_by_id)
            self.assertEqual(ext_by_id["env:systemd_failed:custom-worker.service"]["remediation"]["target_project"], "my-app")
            self.assertEqual(ext_info["failed_critical_units"], ["custom-worker.service"])

            self.assertIn("env:disk_pressure", by_id)
            self.assertTrue(by_id["env:disk_pressure"]["remediation"]["eligible"])
            self.assertEqual(by_id["env:disk_pressure"]["remediation"]["target_project"], "")
            self.assertEqual(info["disk_free_gb"], 5.0)
            self.assertEqual(info["disk_free_pct"], 5.0)

    def test_state_dir_and_repo_root_discovery(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_dir = root / "config"
            proj_dir = root / "registered_repo"
            env_dir = root / "env_repo"
            proj_dir.mkdir()
            env_dir.mkdir()
            (cfg_dir / "projects").mkdir(parents=True)
            (cfg_dir / "projects" / "p1.json").write_text(
                json.dumps({
                    "id": "p1",
                    "name": "RegisteredRepo",
                    "projectResources": {"resources": [{"gitFolder": {"folderUri": proj_dir.as_uri()}}]},
                }),
                encoding="utf-8",
            )

            with patch.dict(
                os.environ,
                {
                    "WATCHTOWER_STATE_DIR": "",
                    "AGYIS_HARNESS_STATE_DIR": str(root / "harness_state"),
                    "WATCHTOWER_REPO_ROOTS": str(env_dir),
                },
                clear=False,
            ):
                self.assertEqual(resolve_watchtower_state_dir(), root / "harness_state" / "watchtower")
                roots = discover_repo_roots(config_dir=cfg_dir)
                resolved = [p.resolve() for p in roots]
                self.assertIn(env_dir.resolve(), resolved)
                self.assertIn(proj_dir.resolve(), resolved)


class TestWatchtowerEngine(unittest.TestCase):
    """End-to-end hermetic WatchtowerEngine contract tests."""

    def test_hot_reload_macro_mutes_dispatch_healing_pulse_and_mcp_cap(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            brain = root / "brain"
            state_dir = root / "state"
            state_dir.mkdir()
            now = time.time()

            # Telemetry DB lagging 3 hours -> P0 health item
            tdb = root / "telemetry.db"
            con = sqlite3.connect(str(tdb))
            con.execute("CREATE TABLE sessions (id TEXT, end_time TEXT)")
            con.execute("INSERT INTO sessions VALUES (?, ?)", ("s1", _iso_utc(now - 3 * 3600)))
            con.commit()
            con.close()

            # Two active transcripts; one will be muted via macro_verdict.json
            c_keep = "dddddddd-dddd-dddd-dddd-ddddddddddd1"
            c_mute = "eeeeeeee-eeee-eeee-eeee-eeeeeeeeeee2"
            _write_transcript(
                brain,
                c_keep,
                [{"type": "USER_INPUT", "content": "Active feature build", "created_at": _iso_utc(now - 60)}],
                mtime=now - 60,
            )
            _write_transcript(
                brain,
                c_mute,
                [{"type": "USER_INPUT", "content": "Parked side experiment", "created_at": _iso_utc(now - 90)}],
                mtime=now - 90,
            )

            engine = WatchtowerEngine(
                brain_dir=brain,
                state_dir=state_dir,
                telemetry_db=tdb,
                opencode_db=root / "none.db",
                repo_roots=[],
                enable_systemd_probe=False,
                enable_disk_probe=False,
                home_dir=root,
            )

            st0 = engine.get_state(force_slow=True)
            self.assertEqual(st0["schema_version"], SCHEMA_VERSION)
            self.assertEqual(st0["counts"]["p0"], 1)
            self.assertEqual(st0["counts"]["p1"], 2)

            # Hot-reload macro_verdict.json, dispatch_ledger.json, dispatch_policy.json WITHOUT force_slow
            (state_dir / "macro_verdict.json").write_text(
                json.dumps({
                    "tick": 4,
                    "verdict": "Steady fleet velocity",
                    "focus": "Telemetry recovery",
                    "updated_ts": int(now),
                    "muted_ids": [f"thread:{c_mute}"],
                }),
                encoding="utf-8",
            )
            (state_dir / "dispatch_ledger.json").write_text(
                json.dumps({
                    "updated_ts": int(now),
                    "records": {
                        "health:telemetry_db_stall": {
                            "status": "DISPATCHED",
                            "conversation_id": "ffffffff-ffff-ffff-ffff-fffffffffff9",
                            "dispatched_local": "10:15",
                        }
                    },
                }),
                encoding="utf-8",
            )
            (state_dir / "dispatch_policy.json").write_text(
                json.dumps({"armed": True, "cooldown_s": 3600, "max_daily_per_id": 2}),
                encoding="utf-8",
            )

            st1 = engine.get_state(force_slow=False)
            self.assertEqual(st1["macro"]["tick"], 4)
            self.assertEqual(st1["dispatches"]["mode"], "armed")
            self.assertEqual(st1["counts"]["p0"], 1)
            self.assertEqual(st1["counts"]["p1"], 1)  # c_mute removed & recounted

            by_id = {it["id"]: it for it in st1["items"]}
            self.assertNotIn(f"thread:{c_mute}", by_id)
            health_item = by_id["health:telemetry_db_stall"]
            self.assertEqual(health_item["badge"], "P0 · HEALING")
            self.assertEqual(health_item["dispatch"]["status"], "DISPATCHED")
            self.assertEqual(health_item["dispatch"]["href"], "conversation://ffffffff-ffff-ffff-ffff-fffffffffff9")

            pulse = engine.get_pulse()
            self.assertEqual(pulse["schema_version"], SCHEMA_VERSION)
            self.assertEqual(pulse["tick"], 4)
            self.assertEqual(pulse["p0"], 1)
            self.assertEqual(pulse["p1"], 1)

            # Bounded MCP state strictly enforces max_bytes
            bounded = engine.get_bounded_mcp_state(force_slow=False, max_bytes=450)
            self.assertLessEqual(len(json.dumps(bounded).encode("utf-8")), 450)

    def test_muted_ids_recount_across_all_retained_items_before_slicing_top_40(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            brain = root / "brain"
            state_dir = root / "state"
            state_dir.mkdir()
            now = time.time()

            cids: list[str] = []
            for idx in range(45):
                cid = f"10000000-0000-0000-0000-{idx:012d}"
                cids.append(cid)
                _write_transcript(
                    brain,
                    cid,
                    [{"type": "USER_INPUT", "content": f"Thread {idx}", "created_at": _iso_utc(now - 60 - idx)}],
                    mtime=now - 60 - idx,
                )

            engine = WatchtowerEngine(
                brain_dir=brain,
                state_dir=state_dir,
                telemetry_db=root / "none.db",
                opencode_db=root / "none_oc.db",
                repo_roots=[],
                enable_systemd_probe=False,
                enable_disk_probe=False,
                home_dir=root,
            )
            st0 = engine.get_state(force_slow=True)
            self.assertEqual(st0["counts"]["p1"], 45)
            self.assertEqual(len(st0["items"]), 40)

            (state_dir / "macro_verdict.json").write_text(
                json.dumps({"tick": 2, "muted_ids": [f"thread:{cids[0]}", f"thread:{cids[1]}"]}),
                encoding="utf-8",
            )
            st1 = engine.get_state(force_slow=False)
            self.assertEqual(st1["counts"]["p1"], 43)
            self.assertEqual(len(st1["items"]), 40)
            ids1 = {it["id"] for it in st1["items"]}
            self.assertNotIn(f"thread:{cids[0]}", ids1)
            self.assertNotIn(f"thread:{cids[1]}", ids1)

            # Tier-balanced visible window never starves P2/Retired when >40 P1s exist,
            # and intra-tier severity puts health/env before repo conflicts before threads.
            from harness.watchtower.engine import _item_sort_key, _select_visible_items
            mixed = [
                {"id": "thread:p0-ask", "kind": "thread", "tier": "p0", "badge": "P0 · ASK", "age_s": 5},
                {"id": "repo:p0-conflict", "kind": "repo", "tier": "p0", "badge": "P0 · CONFLICT", "age_s": 30},
                {"id": "health:stall", "kind": "health", "tier": "p0", "badge": "P0 · HEALTH", "age_s": 7200},
                *[{"id": f"thread:p1-{i}", "kind": "thread", "tier": "p1", "badge": "P1 · ACTIVE", "age_s": i} for i in range(45)],
                {"id": "repo:p2-untracked", "kind": "repo", "tier": "p2", "badge": "P2 · UNTRACKED", "age_s": 4000},
                {"id": "thread:ret-1", "kind": "thread", "tier": "retired", "badge": "RETIRED", "age_s": 9000},
            ]
            mixed.sort(key=_item_sort_key)
            self.assertEqual([m["id"] for m in mixed[:3]], ["health:stall", "repo:p0-conflict", "thread:p0-ask"])
            vis = _select_visible_items(mixed, limit=40)
            self.assertEqual(len(vis), 40)
            vis_tiers = {v["tier"] for v in vis}
            self.assertEqual(vis_tiers, {"p0", "p1", "p2", "retired"})

    def test_extended_macro_sidecars_runtime_ttl_and_trim_cap(self) -> None:
        self.assertTrue(callable(detect_local_gemma_runtime))
        self.assertTrue(callable(generate_personalized_fleet_brief))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            brain = root / "brain"
            state_dir = root / "state"
            state_dir.mkdir()

            (state_dir / "macro_verdict.json").write_text(
                json.dumps({
                    "tick": 7,
                    "verdict": "Focus on telemetry recovery",
                    "focus": "Heal agyis-sync",
                    "backend": "litert",
                    "model": "gemma4-26b",
                    "cost_usd": 0.0,
                    "latency_ms": 42.5,
                    "operator_coaching": "Vibe 88 · steady pace.",
                    "recommendations": [
                        {"priority": "p0", "item_id": "health:live_p0", "action": "Heal live P0", "auto_heal_eligible": True},
                        {"priority": "p0", "item_id": "health:resolved_p0", "action": "Stale resolved P0", "auto_heal_eligible": True},
                        *[
                            {"priority": "p1", "item_id": f"id:{i}", "action": f"Act {i}", "auto_heal_eligible": False}
                            for i in range(6)
                        ],
                    ],
                    "item_hints": {f"id:{i}": f"Hint {i} " + ("h" * 60) for i in range(20)},
                    "runtime_status": {
                        "local_openai_ready": True,
                        "local_openai_model": "gemma4:26b",
                        "active_backend": "litert",
                        "model": "gemma4-26b",
                    },
                }),
                encoding="utf-8",
            )

            engine = WatchtowerEngine(
                brain_dir=brain,
                state_dir=state_dir,
                telemetry_db=root / "none.db",
                opencode_db=root / "none_oc.db",
                repo_roots=[],
                enable_systemd_probe=False,
                enable_disk_probe=False,
                home_dir=root,
            )
            fake_rt = {
                "litert_ready": False,
                "litert_model_path": "",
                "litert_cli": False,
                "litert_sdk": False,
                "local_openai_ready": False,
                "local_openai_model": "",
                "active_backend": "heuristic",
                "model": "heuristic-v2",
                "cost_usd": 0.0,
                "setup_hint": "hint",
            }
            live_p0_item = {
                "id": "health:live_p0",
                "kind": "health",
                "tier": "p0",
                "badge": "P0 · HEALTH",
                "title": "Live health P0",
                "sub": "Active issue",
                "age_s": 10,
                "age": "10s",
                "remediation": {"eligible": True, "target_project": "agyis-harness", "title": "Heal", "task": "Fix"},
            }
            with patch("harness.watchtower.engine.detect_local_gemma_runtime", return_value=fake_rt) as mock_det:
                st1 = engine.get_state(force_slow=True)
                engine._all_items = [live_p0_item]
                engine._cached_state["items"] = [live_p0_item]
                st2 = engine.get_state(force_slow=False)
            # Cached for 60s TTL across fast sidecar reads with probe_http=False
            mock_det.assert_called_once()
            self.assertFalse(mock_det.call_args.kwargs["probe_http"])

            macro = st2["macro"]
            self.assertEqual(macro["backend"], "litert")
            self.assertEqual(macro["model"], "gemma4-26b")
            self.assertEqual(macro["cost_usd"], 0.0)
            self.assertEqual(macro["latency_ms"], 42.5)
            self.assertEqual(macro["operator_coaching"], "Vibe 88 · steady pace.")
            self.assertEqual(len(macro["recommendations"]), 5)
            # Live health P0 stays auto_heal_eligible=True; resolved P0 is immediately re-clamped to False
            self.assertTrue(macro["recommendations"][0]["auto_heal_eligible"])
            self.assertFalse(macro["recommendations"][1]["auto_heal_eligible"])
            self.assertEqual(len(macro["item_hints"]), 16)
            # Stale cached active_backend="litert" transitions cleanly to local_openai when live litert_ready=False
            self.assertTrue(macro["runtime_status"]["local_openai_ready"])
            self.assertEqual(macro["runtime_status"]["active_backend"], "local_openai")
            self.assertEqual(macro["runtime_status"]["model"], "gemma4:26b")

            # Trimming cleanly clears macro recommendations and item_hints before dropping core structure
            full_size = len(json.dumps(st1).encode("utf-8"))
            tight_cap = full_size - 400
            trimmed = engine.get_bounded_mcp_state(force_slow=False, max_bytes=tight_cap)
            self.assertLessEqual(len(json.dumps(trimmed).encode("utf-8")), tight_cap)
            self.assertEqual(trimmed["macro"]["item_hints"], {})
            self.assertEqual(trimmed["macro"]["recommendations"], [])

    def test_default_engine_cache_is_bounded(self) -> None:
        _ENGINE_CACHE.clear()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for idx in range(MAX_ENGINE_CACHE + 4):
                get_default_engine(
                    brain_dir=root / f"b{idx}",
                    state_dir=root / f"s{idx}",
                    repo_roots=[],
                    enable_systemd_probe=False,
                    enable_disk_probe=False,
                )
            self.assertEqual(len(_ENGINE_CACHE), MAX_ENGINE_CACHE)
        _ENGINE_CACHE.clear()


if __name__ == "__main__":
    unittest.main()

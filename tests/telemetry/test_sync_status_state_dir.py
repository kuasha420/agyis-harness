# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for PLUGIN_DATA vs /tmp state-dir bridging in read_sync_status()."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pytest

from harness.telemetry.sync import daemon

pytestmark = pytest.mark.unit


def _write_json(path: Path, payload: object, *, mtime: float | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


class TestSyncStatusStateDirBridge(unittest.TestCase):
    """Verifies safe PLUGIN_DATA <-> fallback /tmp bridging and strict test isolation."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.plugin_data = self.root / "plugin_data"
        self.plugin_state = self.plugin_data / "state"
        self.fallback_state = self.root / "fallback_tmp_state"
        self.plugin_state.mkdir(parents=True, exist_ok=True)
        self.fallback_state.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _clean_env(self, **extra: str) -> dict[str, str]:
        env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("AGYIS_HARNESS_STATE_DIR", "PLUGIN_DATA")
        }
        env.update(extra)
        return env

    def test_plugin_data_set_reads_live_status_from_fallback_dir(self) -> None:
        """When PLUGIN_DATA is set but systemd daemon wrote to /tmp fallback, returns live ok."""
        live_payload = {
            "status": "ok",
            "updated_at": "2026-12-27T12:00:00Z",
            "last_harvest_at": "2026-12-27T12:00:00Z",
            "consecutive_failures": 0,
            "pid": 4242,
        }
        _write_json(self.fallback_state / "telemetry_sync_status.json", live_payload)

        with patch.dict(os.environ, self._clean_env(PLUGIN_DATA=str(self.plugin_data)), clear=True), \
             patch.object(daemon, "_default_fallback_state_dir", return_value=self.fallback_state):
            result = daemon.read_sync_status()

        self.assertEqual(result.get("status"), "ok")
        self.assertEqual(result.get("pid"), 4242)
        self.assertEqual(result.get("updated_at"), "2026-12-27T12:00:00Z")

        # Verify canonical /tmp fallback path construction (read-only path check)
        expected_uid = os.getuid() if hasattr(os, "getuid") else 0
        self.assertEqual(
            daemon._default_fallback_state_dir(),
            Path(f"/tmp/agyis_harness_state_{expected_uid}"),
        )

        # Verify duplicate candidate directories are deduplicated to a single entry
        with patch.dict(os.environ, self._clean_env(PLUGIN_DATA=str(self.plugin_data)), clear=True), \
             patch.object(daemon, "_default_fallback_state_dir", return_value=self.plugin_state):
            candidates = daemon._candidate_sync_status_dirs()
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].resolve(), self.plugin_state.resolve())

    def test_explicit_state_dir_env_and_arg_stay_strictly_isolated(self) -> None:
        """Explicit state_dir arg, AGYIS_HARNESS_STATE_DIR, and monkeypatched get_state_dir never leak fallback."""
        fallback_payload = {
            "status": "ok",
            "updated_at": "2026-12-27T15:00:00Z",
            "pid": 9999,
        }
        _write_json(self.fallback_state / "telemetry_sync_status.json", fallback_payload)

        isolated_empty = self.root / "isolated_empty"
        isolated_empty.mkdir(parents=True, exist_ok=True)
        isolated_populated = self.root / "isolated_populated"
        _write_json(
            isolated_populated / "telemetry_sync_status.json",
            {"status": "degraded", "updated_at": "2026-12-27T08:00:00Z"},
        )

        with patch.object(daemon, "_default_fallback_state_dir", return_value=self.fallback_state):
            # 1. Explicit state_dir arg (empty) returns {}
            with patch.dict(os.environ, self._clean_env(PLUGIN_DATA=str(self.plugin_data)), clear=True):
                self.assertEqual(daemon.read_sync_status(state_dir=isolated_empty), {})

            # 2. AGYIS_HARNESS_STATE_DIR pointing to empty dir returns {}
            with patch.dict(
                os.environ,
                self._clean_env(
                    AGYIS_HARNESS_STATE_DIR=str(isolated_empty),
                    PLUGIN_DATA=str(self.plugin_data),
                ),
                clear=True,
            ):
                self.assertEqual(daemon.read_sync_status(), {})

            # 3. AGYIS_HARNESS_STATE_DIR with older status is NOT shadowed by newer fallback
            with patch.dict(
                os.environ,
                self._clean_env(
                    AGYIS_HARNESS_STATE_DIR=str(isolated_populated),
                    PLUGIN_DATA=str(self.plugin_data),
                ),
                clear=True,
            ):
                res = daemon.read_sync_status()
                self.assertEqual(res.get("status"), "degraded")

            # 4. Monkeypatched daemon.get_state_dir stays isolated
            with patch.dict(os.environ, self._clean_env(), clear=True), \
                 patch.object(daemon, "get_state_dir", return_value=isolated_empty):
                self.assertEqual(daemon.read_sync_status(), {})

    def test_freshest_status_wins_by_parsed_timestamp(self) -> None:
        """When both PLUGIN_DATA/state and fallback have status files, newer parsed timestamp wins."""
        plugin_file = self.plugin_state / "telemetry_sync_status.json"
        fallback_file = self.fallback_state / "telemetry_sync_status.json"

        # Fallback has newer updated_at even though plugin file has newer filesystem mtime
        _write_json(
            fallback_file,
            {"status": "ok", "updated_at": "2026-12-27T12:10:00Z", "source": "fallback"},
            mtime=1_700_000_100.0,
        )
        _write_json(
            plugin_file,
            {"status": "error", "updated_at": "2026-12-27T12:00:00Z", "source": "plugin"},
            mtime=1_700_000_900.0,
        )

        with patch.dict(os.environ, self._clean_env(PLUGIN_DATA=str(self.plugin_data)), clear=True), \
             patch.object(daemon, "_default_fallback_state_dir", return_value=self.fallback_state):
            res_fallback_newer = daemon.read_sync_status()
        self.assertEqual(res_fallback_newer.get("source"), "fallback")
        self.assertEqual(res_fallback_newer.get("status"), "ok")

        # Now plugin file has newer updated_at even with older mtime
        _write_json(
            plugin_file,
            {"status": "ok", "updated_at": "2026-12-27T12:20:00Z", "source": "plugin"},
            mtime=1_700_000_050.0,
        )
        with patch.dict(os.environ, self._clean_env(PLUGIN_DATA=str(self.plugin_data)), clear=True), \
             patch.object(daemon, "_default_fallback_state_dir", return_value=self.fallback_state):
            res_plugin_newer = daemon.read_sync_status()
        self.assertEqual(res_plugin_newer.get("source"), "plugin")

    def test_freshest_status_falls_back_to_mtime_when_timestamps_missing_or_tied(self) -> None:
        """Falls back to file mtime when payloads omit timestamps or share identical timestamps."""
        plugin_file = self.plugin_state / "telemetry_sync_status.json"
        fallback_file = self.fallback_state / "telemetry_sync_status.json"

        # 1. No timestamps -> newer mtime wins
        _write_json(plugin_file, {"status": "idle", "source": "plugin"}, mtime=1_700_000_100.0)
        _write_json(fallback_file, {"status": "ok", "source": "fallback"}, mtime=1_700_000_200.0)
        with patch.dict(os.environ, self._clean_env(PLUGIN_DATA=str(self.plugin_data)), clear=True), \
             patch.object(daemon, "_default_fallback_state_dir", return_value=self.fallback_state):
            self.assertEqual(daemon.read_sync_status().get("source"), "fallback")

        # 2. Equal timestamps -> newer mtime breaks tie
        same_ts = "2026-12-27T12:30:00Z"
        _write_json(plugin_file, {"status": "ok", "updated_at": same_ts, "source": "plugin"}, mtime=1_700_000_500.0)
        _write_json(fallback_file, {"status": "degraded", "updated_at": same_ts, "source": "fallback"}, mtime=1_700_000_300.0)
        with patch.dict(os.environ, self._clean_env(PLUGIN_DATA=str(self.plugin_data)), clear=True), \
             patch.object(daemon, "_default_fallback_state_dir", return_value=self.fallback_state):
            self.assertEqual(daemon.read_sync_status().get("source"), "plugin")

        # 3. Exact tie on both timestamp and mtime -> primary (PLUGIN_DATA/state) wins deterministically
        _write_json(plugin_file, {"status": "ok", "updated_at": same_ts, "source": "plugin"}, mtime=1_700_000_500.0)
        _write_json(fallback_file, {"status": "degraded", "updated_at": same_ts, "source": "fallback"}, mtime=1_700_000_500.0)
        with patch.dict(os.environ, self._clean_env(PLUGIN_DATA=str(self.plugin_data)), clear=True), \
             patch.object(daemon, "_default_fallback_state_dir", return_value=self.fallback_state):
            self.assertEqual(daemon.read_sync_status().get("source"), "plugin")

    def test_corrupt_or_empty_primary_falls_back_to_valid_fallback(self) -> None:
        """Malformed JSON or empty object in PLUGIN_DATA/state does not mask valid fallback status."""
        plugin_file = self.plugin_state / "telemetry_sync_status.json"
        fallback_file = self.fallback_state / "telemetry_sync_status.json"
        _write_json(fallback_file, {"status": "ok", "updated_at": "2026-12-27T12:00:00Z"})

        plugin_file.write_text("{corrupt-json", encoding="utf-8")
        with patch.dict(os.environ, self._clean_env(PLUGIN_DATA=str(self.plugin_data)), clear=True), \
             patch.object(daemon, "_default_fallback_state_dir", return_value=self.fallback_state):
            self.assertEqual(daemon.read_sync_status().get("status"), "ok")

        _write_json(plugin_file, {})
        with patch.dict(os.environ, self._clean_env(PLUGIN_DATA=str(self.plugin_data)), clear=True), \
             patch.object(daemon, "_default_fallback_state_dir", return_value=self.fallback_state):
            self.assertEqual(daemon.read_sync_status().get("status"), "ok")

    def test_write_sync_status_is_atomic_and_backward_compatible(self) -> None:
        """_write_sync_status() atomically writes enriched metadata with no leftover temp files."""
        target_dir = self.root / "atomic_state"
        daemon._write_sync_status(
            {"status": "ok", "updated_at": "2026-12-27T12:45:00Z", "consecutive_failures": 0},
            state_dir=target_dir,
        )
        entries = [p.name for p in target_dir.iterdir()]
        self.assertEqual(entries, ["telemetry_sync_status.json"])

        loaded = daemon.read_sync_status(state_dir=target_dir)
        self.assertEqual(loaded["status"], "ok")
        self.assertEqual(loaded["pid"], os.getpid())
        self.assertIn("daemon_version", loaded)
        self.assertEqual(loaded["started_at"], "2026-12-27T12:45:00Z")


if __name__ == "__main__":
    unittest.main()

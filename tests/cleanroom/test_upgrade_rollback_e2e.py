#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Tier 2 Local-HTTP Upgrade & Persistent Rollback E2E Suite.

Serves two real wheel artifacts (vA, vB) and SHA256SUMS.txt over an ephemeral
loopback ThreadingHTTPServer (127.0.0.1:0) without mocking urllib:
  1. Verifies real HTTP download + SHA-256 verification succeeds for clean wheel.
  2. Verifies tampered wheel is rejected fail-closed over real HTTP.
  3. Verifies upgrade_history.py persists in AGYIS_DATA_DIR and survives full
     deletion of AGYIS_HARNESS_STATE_DIR (/tmp volatility).
  4. Exercises upgrade -> rollback target resolution -> rollback state transition.
"""

from __future__ import annotations

import hashlib
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import zipfile

from harness.delivery.upgrade_history import (
    get_latest_rollback_target,
    get_upgrade_history_path,
    read_upgrade_history,
    record_upgrade_event,
)
from harness.delivery.upgrade_release import (
    MAX_CHECKSUMS_BYTES,
    MAX_WHEEL_BYTES,
    verify_wheel_sha256,
)

import pytest

pytestmark = pytest.mark.cleanroom


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest().lower()


def _create_minimal_wheel(dest: Path, version: str) -> Path:
    """Create a valid minimal PEP 427 wheel archive for local HTTP upgrade verification."""
    whl_path = dest / f"agyis_harness-{version}-py3-none-any.whl"
    dist_info = f"agyis_harness-{version}.dist-info"
    with zipfile.ZipFile(whl_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("harness_stub/__init__.py", f'__version__ = "{version}"\n')
        zf.writestr(
            f"{dist_info}/METADATA",
            f"Metadata-Version: 2.1\nName: agyis-harness\nVersion: {version}\n",
        )
        zf.writestr(
            f"{dist_info}/WHEEL",
            "Wheel-Version: 1.0\nGenerator: cleanroom-test\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        )
        zf.writestr(f"{dist_info}/RECORD", "")
    return whl_path


class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return


class TestUpgradeRollbackE2E(unittest.TestCase):
    """Real loopback HTTP artifact verification & persistent rollback history tests."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="agyis-upgrade-e2e-")
        self.root = Path(self._tmp.name).resolve()
        self.serve_dir = self.root / "artifacts"
        self.download_dir = self.root / "downloads"
        self.data_dir = self.root / "xdg_data"
        self.state_dir = self.root / "tmp_state"
        for d in (self.serve_dir, self.download_dir, self.data_dir, self.state_dir):
            d.mkdir(parents=True, exist_ok=True)

        self._orig_env = os.environ.copy()
        os.environ["AGYIS_DATA_DIR"] = str(self.data_dir)
        os.environ["AGYIS_HARNESS_STATE_DIR"] = str(self.state_dir)

        self.whl_a = _create_minimal_wheel(self.serve_dir, "2.1.0")
        self.whl_b = _create_minimal_wheel(self.serve_dir, "2.2.0")
        self.whl_tampered = self.serve_dir / "agyis_harness-2.2.0-tampered-py3-none-any.whl"
        tampered_bytes = bytearray(self.whl_b.read_bytes())
        tampered_bytes[-1] ^= 0xFF
        self.whl_tampered.write_bytes(bytes(tampered_bytes))

        self.sums_path = self.serve_dir / "SHA256SUMS.txt"
        self.sums_path.write_text(
            f"{_sha256_bytes(self.whl_a.read_bytes())}  {self.whl_a.name}\n"
            f"{_sha256_bytes(self.whl_b.read_bytes())}  {self.whl_b.name}\n"
            f"{_sha256_bytes(self.whl_b.read_bytes())}  {self.whl_tampered.name}\n",
            encoding="utf-8",
        )

        serve_root = str(self.serve_dir)

        class _BoundHandler(_QuietHandler):
            def __init__(self, *args: object, **kwargs: object) -> None:
                super().__init__(*args, directory=serve_root, **kwargs)  # type: ignore[arg-type]

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _BoundHandler)
        self.port = int(self.server.server_address[1])
        self.base_url = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._thread.join(timeout=5.0)
        os.environ.clear()
        os.environ.update(self._orig_env)
        self._tmp.cleanup()

    def _http_get(self, rel_path: str, max_bytes: int) -> bytes:
        with urllib.request.urlopen(f"{self.base_url}/{rel_path}", timeout=5.0) as resp:
            self.assertEqual(resp.status, 200)
            return resp.read(max_bytes)

    def test_real_http_download_and_sha256_verification(self) -> None:
        sums_text = self._http_get("SHA256SUMS.txt", MAX_CHECKSUMS_BYTES).decode("utf-8")
        whl_bytes = self._http_get(self.whl_b.name, MAX_WHEEL_BYTES)
        target = self.download_dir / self.whl_b.name
        target.write_bytes(whl_bytes)

        digest = verify_wheel_sha256(target, sums_text)
        self.assertEqual(digest, _sha256_bytes(self.whl_b.read_bytes()))

    def test_real_http_rejects_tampered_wheel(self) -> None:
        sums_text = self._http_get("SHA256SUMS.txt", MAX_CHECKSUMS_BYTES).decode("utf-8")
        bad_bytes = self._http_get(self.whl_tampered.name, MAX_WHEEL_BYTES)
        target = self.download_dir / self.whl_tampered.name
        target.write_bytes(bad_bytes)

        with self.assertRaises(RuntimeError) as ctx:
            verify_wheel_sha256(target, sums_text)
        self.assertIn("SHA256 mismatch", str(ctx.exception))

    def test_upgrade_history_persists_across_state_dir_wipe_and_rollback(self) -> None:
        hist_path = get_upgrade_history_path()
        self.assertEqual(hist_path.parent.resolve(), self.data_dir.resolve())

        record_upgrade_event(
            {
                "action": "upgrade",
                "mode": "release",
                "from_version": "2.1.0",
                "to_version": "2.2.0",
                "wheel": self.whl_b.name,
            }
        )
        # Simulate /tmp reboot wipe by deleting AGYIS_HARNESS_STATE_DIR completely.
        shutil.rmtree(self.state_dir)
        self.assertFalse(self.state_dir.exists())

        history = read_upgrade_history()
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["from_version"], "2.1.0")
        self.assertEqual(history[0]["to_version"], "2.2.0")

        rollback_target = get_latest_rollback_target(current_version="2.2.0")
        self.assertIsNotNone(rollback_target)
        assert rollback_target is not None
        self.assertEqual(rollback_target["from_version"], "2.1.0")

        # Record rollback transition and verify history tracks both events.
        record_upgrade_event(
            {
                "action": "rollback",
                "mode": "release",
                "from_version": "2.2.0",
                "to_version": rollback_target["from_version"],
            }
        )
        updated = read_upgrade_history()
        self.assertEqual(len(updated), 2)
        self.assertEqual(updated[-1]["action"], "rollback")
        self.assertEqual(updated[-1]["to_version"], "2.1.0")


if __name__ == "__main__":
    unittest.main()

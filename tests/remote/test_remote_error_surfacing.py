#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic regression tests for P2-CI-6 remote error surfacing (`PSL-INV-003`)."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import patch

from harness.remote.runner import RemoteRunner, get_socket_dir
from harness.remote.safety import ensure_ssh_socket_dir


class TestRemoteErrorSurfacing(unittest.TestCase):
    """Verify remote socket directory helpers log OSError warnings instead of silent pass."""

    def test_socket_dir_helpers_log_oserror_warnings(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": td}, clear=False), \
                 patch.object(Path, "mkdir", side_effect=OSError("permission denied")):
                with self.assertLogs("harness.remote.runner", level="WARNING") as runner_logs:
                    sock_dir = get_socket_dir()
                self.assertEqual(sock_dir, Path(td) / "ssh")
                self.assertTrue(any("permission denied" in m for m in runner_logs.output))

                with self.assertLogs("harness.remote.safety", level="WARNING") as safety_logs:
                    ssh_dir = ensure_ssh_socket_dir()
                self.assertEqual(ssh_dir, Path(td) / "ssh")
                self.assertTrue(any("permission denied" in m for m in safety_logs.output))

    def test_get_target_socket_path_falls_back_to_username_and_getuser(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sock_dir = Path(td)
            runner = RemoteRunner(socket_dir=sock_dir)
            host = "example.internal"
            hostname = socket.gethostname()

            # Case 1: USER empty, USERNAME set -> uses USERNAME
            expected_user = "win-agent"
            digest = hashlib.sha1(f"{hostname}{host}22{expected_user}".encode("utf-8")).hexdigest()
            with patch.dict(os.environ, {"USER": "", "USERNAME": expected_user}, clear=False), \
                 patch("subprocess.run", side_effect=OSError("no ssh")):
                got = runner.get_target_socket_path(host)
            self.assertEqual(got, sock_dir / f"cm_{digest}")

            # Case 2: Both USER and USERNAME empty -> falls back to getpass.getuser()
            fallback_user = "getpass-agent"
            digest2 = hashlib.sha1(f"{hostname}{host}22{fallback_user}".encode("utf-8")).hexdigest()
            with patch.dict(os.environ, {"USER": "", "USERNAME": ""}, clear=False), \
                 patch("getpass.getuser", return_value=fallback_user), \
                 patch("subprocess.run", side_effect=OSError("no ssh")):
                got2 = runner.get_target_socket_path(host)
            self.assertEqual(got2, sock_dir / f"cm_{digest2}")


if __name__ == "__main__":
    unittest.main()

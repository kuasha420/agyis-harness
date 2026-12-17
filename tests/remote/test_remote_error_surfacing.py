#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic regression tests for P2-CI-6 remote error surfacing (`PSL-INV-003`)."""

from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from harness.remote.runner import get_socket_dir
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


if __name__ == "__main__":
    unittest.main()

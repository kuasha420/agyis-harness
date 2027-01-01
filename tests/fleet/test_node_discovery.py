# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit tests for LAN mDNS/Bonjour discovery and SSH diagnostics."""

from __future__ import annotations

import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness.fleet import node_discovery as nd
from harness.fleet import node_onboarding as no
from harness.remote.runner import RemoteRunner
import pytest

pytestmark = pytest.mark.unit


class TestNodeDiscovery(unittest.TestCase):
    def test_parse_avahi_output_filters_local_and_dedups(self) -> None:
        local_host = socket.gethostname().split(".", 1)[0]
        sample = "\n".join([
            "+;eth0;IPv4;ignored;_ssh._tcp;local",
            f"=;eth0;IPv4;{local_host};_ssh._tcp;local;{local_host}.local;192.168.1.10;22;",
            "=;eth0;IPv4;loopback;_ssh._tcp;local;localhost;127.0.0.1;22;",
            "=;eth0;IPv4;Mini Mac;_ssh._tcp;local;mac-mini.local;192.168.1.42;2222;",
            "=;eth0;IPv6;Mini Mac;_ssh._tcp;local;mac-mini.local;fe80::1;2222;",
        ])
        cands = nd.discover_mdns_candidates(
            timeout_s=1.0,
            platform_name="linux",
            runner=lambda _cmd, _t: (0, sample),
        )
        self.assertEqual(len(cands), 1)
        self.assertEqual(cands[0]["alias"], "mac-mini")
        self.assertEqual(cands[0]["ssh_host"], "mac-mini.local")
        self.assertEqual(cands[0]["port"], 2222)
        self.assertEqual(cands[0]["source"], "mdns")

    def test_parse_dnssd_output_darwin(self) -> None:
        browse_sample = "\n".join([
            "Browsing for _ssh._tcp.local.",
            "DATE: ---Sun 28 Dec 2026---",
            "22:10:01.123  ...STARTING...",
            "Timestamp     A/R    Flags  if Domain               Service Type         Instance Name",
            "22:10:01.123  Add        2   4 local.               _ssh._tcp.           Arafat's Mac mini",
            "22:10:01.124  Add        3   4 local.               _ssh._tcp.           studio-box",
            "22:10:01.125  Rmv        0   4 local.               _ssh._tcp.           gone-host",
            "22:10:01.126  Add        2   4 local.               _ssh._tcp.           bad-host",
        ])
        lookups = {
            "Arafat's Mac mini": (
                "Lookup Arafat's Mac mini._ssh._tcp.local.\n"
                "22:10:01.512  Arafat's\\032Mac\\032mini._ssh._tcp.local. can be reached at mac-mini.local.:2222 (interface 4)\n"
            ),
            "studio-box": (
                "22:10:01.600  studio-box._ssh._tcp.local. can be reached at studio.local.:22 (interface 11)\n"
            ),
            "bad-host": (
                "22:10:01.700  bad-host._ssh._tcp.local. can be reached at evil;id.local.:22 (interface 4)\n"
            ),
        }
        seen_cmds: list[list[str]] = []

        def fake_runner(cmd: list[str], _t: float) -> tuple[int, str]:
            seen_cmds.append(list(cmd))
            if "-B" in cmd:
                return 0, browse_sample
            if "-L" in cmd:
                return 0, lookups.get(cmd[2], "")
            return 1, ""

        cands = nd.discover_mdns_candidates(
            timeout_s=1.0,
            platform_name="darwin",
            runner=fake_runner,
        )
        self.assertEqual(len(cands), 2)
        self.assertEqual(cands[0]["alias"], "mac-mini")
        self.assertEqual(cands[0]["ssh_host"], "mac-mini.local")
        self.assertEqual(cands[0]["port"], 2222)
        self.assertEqual(cands[1]["alias"], "studio")
        self.assertEqual(cands[1]["ssh_host"], "studio.local")
        self.assertEqual(cands[1]["port"], 22)
        self.assertEqual(cands[1]["source"], "mdns")
        # Instance name with quote/spaces passed safely as a single argv element
        self.assertTrue(any(len(c) >= 3 and c[1] == "-L" and c[2] == "Arafat's Mac mini" for c in seen_cmds))

    def test_fail_open_when_mdns_tools_absent(self) -> None:
        with patch.object(nd.shutil, "which", return_value=None):
            self.assertEqual(nd.discover_mdns_candidates(platform_name="linux"), [])
            self.assertEqual(nd.discover_mdns_candidates(platform_name="darwin"), [])

    def test_diagnose_ssh_failure_modes(self) -> None:
        hk = nd.diagnose_ssh_failure("Host key verification failed.", "mac-mini.local", 22)
        self.assertTrue(any("StrictHostKeyChecking=accept-new" in h for h in hk))

        pd = nd.diagnose_ssh_failure("Permission denied (publickey,password).", "box.local", 2222)
        self.assertTrue(any("ssh-copy-id" in h and "-p 2222" in h for h in pd))

        cr = nd.diagnose_ssh_failure("ssh: connect to host box port 22: Connection refused", "box.local")
        self.assertTrue(any("Remote Login" in h and "sshd" in h for h in cr))

        nr = nd.diagnose_ssh_failure("Could not resolve hostname ghost.local", "ghost.local")
        self.assertTrue(any("LAN/mDNS/IP" in h for h in nr))

    def test_discover_ssh_candidates_merges_and_dedups_mdns(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config"
            cfg.write_text("Host mac-mini\n  HostName mac-mini.local\n  Port 22\n", encoding="utf-8")
            avahi_out = "\n".join([
                "=;eth0;IPv4;mac-mini;_ssh._tcp;local;mac-mini.local;192.168.1.42;22;",
                "=;eth0;IPv4;worker;_ssh._tcp;local;worker.local;192.168.1.55;22;",
            ])
            with patch("harness.fleet.node_discovery.sys.platform", "linux"), \
                 patch("harness.fleet.node_discovery.shutil.which", side_effect=lambda b: "/usr/bin/avahi-browse" if b == "avahi-browse" else None):
                cands = no.discover_ssh_candidates(
                    ssh_config_path=cfg,
                    include_tailscale=False,
                    include_mdns=True,
                    mdns_runner=lambda _cmd, _t: (0, avahi_out),
                )
                hosts = [c["ssh_host"] for c in cands]
                self.assertIn("mac-mini", hosts)
                self.assertIn("worker.local", hosts)
                self.assertEqual(len([c for c in cands if "mac-mini" in c["alias"]]), 1)

                # Mutant #6 (node_onboarding.py:214): include_mdns defaults to True
                default_cands = no.discover_ssh_candidates(
                    ssh_config_path=cfg,
                    include_tailscale=False,
                    mdns_runner=lambda _cmd, _t: (0, avahi_out),
                )
                self.assertIn("worker.local", [c["ssh_host"] for c in default_cands])

    def test_remote_runner_login_shell_detects_shell(self) -> None:
        runner = RemoteRunner()
        cmd = runner.build_command("user@mac-mini.local", "echo hi", login_shell=True)
        remote_str = cmd[-1]
        self.assertIn("$SHELL", remote_str)
        self.assertIn("zsh -l -c", remote_str)
        self.assertIn("bash -l -c", remote_str)


if __name__ == "__main__":
    unittest.main()

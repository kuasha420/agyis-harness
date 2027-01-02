# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit & CLI contract tests for standalone automated Fleet Node Onboarding."""

from __future__ import annotations

import argparse
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest

import pytest

pytestmark = pytest.mark.integration
from unittest import mock

from harness.commands.fleet import cmd_fleet, register_fleet_parser
from harness.commands.fleet_nodes import _can_prompt, _emit_json, interactive_select_candidates
from harness.fleet.manifest import FleetManifest, FleetNode, load_manifest
from harness.fleet.node_onboarding import (
    _split_ssh_directive,
    derive_hardware_tags,
    discover_remote_repos,
    discover_ssh_candidates,
    discover_tailscale_peers,
    ensure_manifest_with_anchor,
    infer_node_role,
    list_fleet_nodes,
    parse_ssh_config_hosts,
    parse_target_endpoint,
    probe_candidates_parallel,
    probe_onboarding_candidate,
    refresh_fleet_nodes,
    remove_fleet_node,
    set_fleet_node_enabled,
    upsert_fleet_node,
)
from harness.fleet.status import build_node_probe_command, parse_node_probe_output


def _completed(stdout: str = "", stderr: str = "", rc: int = 0) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args=["sh"], returncode=rc, stdout=stdout, stderr=stderr)


class _FakeRemoteRunner:
    def __init__(self, responses: dict[str, subprocess.CompletedProcess[str]] | None = None, default_stdout: str = ""):
        self.responses = responses or {}
        self.default_stdout = default_stdout
        self.calls: list[dict] = []

    def run(self, *, target: str, remote_cmd: str, port=None, timeout=8, capture_output=True, text=True):
        self.calls.append({"target": target, "remote_cmd": remote_cmd, "port": port, "timeout": timeout})
        if target in self.responses:
            return self.responses[target]
        return _completed(stdout=self.default_stdout)


def _mac_probe_stdout() -> str:
    return "\n".join([
        "HOST=mac-mini",
        "OS=Darwin",
        "ARCH=arm64",
        "CPU_CORES=10",
        "LOADAVG=1.20",
        "MEM=8192/24576",
        "DISK=100Gi/500Gi (20%)",
        "GPU=Apple M4",
        "RC_DAEMON=active",
        "LS_COUNT=1",
        "AGY_CLI=agy 2.43.1",
        "AGENTAPI=available",
        "AGYIS_CLI=agyis 2.2.0-rc4",
    ])


def _linux_cuda_probe_stdout() -> str:
    return "\n".join([
        "HOST=gpu-box",
        "OS=Linux",
        "ARCH=x86_64",
        "CPU_CORES=24",
        "LOADAVG=0.50",
        "MEM=4096/65536",
        "DISK=200G/1T (20%)",
        "GPU=NVIDIA GeForce RTX 4090",
        "RC_DAEMON=inactive",
        "LS_COUNT=0",
        "AGY_CLI=missing",
        "AGENTAPI=missing",
        "AGYIS_CLI=missing",
    ])


def _steam_deck_probe_stdout() -> str:
    return "\n".join([
        "HOST=steamdeck",
        "OS=Linux",
        "ARCH=x86_64",
        "CPU_CORES=8",
        "LOADAVG=0.30",
        "MEM=4096/16384",
        "DISK=80G/512G (16%)",
        "GPU=AMD Custom GPU 0405 (RADV VANGOGH)",
        "RC_DAEMON=inactive",
        "LS_COUNT=0",
        "AGY_CLI=agy 2.43.0",
        "AGENTAPI=missing",
        "AGYIS_CLI=agyis 2.2.0",
    ])


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agyis")
    sub = parser.add_subparsers(dest="command")
    register_fleet_parser(sub)
    return parser


class TestStatusProbeExtensions(unittest.TestCase):
    def test_build_probe_emits_os_arch_and_agyis_cli(self) -> None:
        cmd = build_node_probe_command()
        self.assertIn("OS=$(uname -s", cmd)
        self.assertIn("ARCH=$(uname -m", cmd)
        self.assertIn("AGYIS_CLI=", cmd)
        self.assertIn("[ -f \"$_p\" ] && [ -x \"$_p\" ]", cmd)
        self.assertIn("timeout 2", cmd)

    def test_parse_probe_macos_with_agyis_prerelease(self) -> None:
        parsed = parse_node_probe_output(_mac_probe_stdout())
        self.assertEqual(parsed["os_name"], "darwin")
        self.assertEqual(parsed["arch"], "arm64")
        self.assertTrue(parsed["agyis_cli_available"])
        self.assertEqual(parsed["agyis_cli_version"], "2.2.0-rc4")
        self.assertTrue(parsed["agy_cli_available"])
        self.assertIn("visible", parsed["supported_transports"])

    def test_parse_probe_missing_and_unknown_values(self) -> None:
        raw = "HOST=bare\nOS=unknown\nARCH=unknown\nAGYIS_CLI=missing\nAGY_CLI=missing\nAGENTAPI=missing\n"
        parsed = parse_node_probe_output(raw)
        self.assertEqual(parsed["os_name"], "")
        self.assertEqual(parsed["arch"], "")
        self.assertFalse(parsed["agyis_cli_available"])
        self.assertIsNone(parsed["agyis_cli_version"])

    def test_parse_probe_agyis_available_without_semver(self) -> None:
        parsed = parse_node_probe_output("AGYIS_CLI=available\n")
        self.assertTrue(parsed["agyis_cli_available"])
        self.assertIsNone(parsed["agyis_cli_version"])


class TestSshAndTailscaleDiscovery(unittest.TestCase):
    def test_parse_ssh_config_includes_filters_and_never_reads_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ssh_dir = Path(tmp) / ".ssh"
            conf_d = ssh_dir / "config.d"
            conf_d.mkdir(parents=True)
            key_file = ssh_dir / "id_ed25519"
            key_file.write_text("SECRET-PRIVATE-KEY-MATERIAL", encoding="utf-8")
            (conf_d / "nodes.conf").write_text(
                "\n".join([
                    "Host mac-mini",
                    "  HostName 192.168.1.40",
                    "  User dev",
                    "  Port 2222",
                    f"  IdentityFile {key_file}",
                    "Host github.com gh",
                    "  HostName github.com",
                    "Host localbox",
                    "  HostName 127.0.0.1",
                    "Host *.lan !blocked",
                    "  User wildcard",
                ]),
                encoding="utf-8",
            )
            cfg = ssh_dir / "config"
            cfg.write_text(
                f"Include config.d/*.conf\nInclude {cfg}\nMatch host something\n  User ignored\nHost worker-a worker-b\n  HostName 10.0.0.5\n",
                encoding="utf-8",
            )
            hosts = parse_ssh_config_hosts(cfg)
            aliases = [h["alias"] for h in hosts]
            self.assertEqual(aliases, ["mac-mini", "worker-a", "worker-b"])
            mac = hosts[0]
            self.assertEqual(mac["hostname"], "192.168.1.40")
            self.assertEqual(mac["user"], "dev")
            self.assertEqual(mac["port"], 2222)
            self.assertTrue(mac["has_identity_file"])
            self.assertEqual(mac["source"], "ssh_config")
            self.assertNotIn("SECRET-PRIVATE-KEY-MATERIAL", json.dumps(hosts))

            with_forges = parse_ssh_config_hosts(cfg, include_forges=True)
            forge_aliases = [h["alias"] for h in with_forges]
            self.assertIn("github.com", forge_aliases)
            self.assertIn("gh", forge_aliases)

    def test_tailscale_discovery_and_fail_open(self) -> None:
        payload = {
            "Peer": {
                "1": {"HostName": "mac-mini", "DNSName": "mac-mini.tail.ts.net.", "OS": "macOS", "Online": True, "Self": False},
                "2": {"HostName": "offline-box", "DNSName": "offline.tail.ts.net.", "OS": "linux", "Online": False, "Self": False},
                "3": {"HostName": "self-box", "DNSName": "self.tail.ts.net.", "OS": "linux", "Online": True, "Self": True},
                "4": {"HostName": "ip-only", "TailscaleIPs": ["100.64.0.9"], "OS": "linux", "Online": True, "Self": False},
            }
        }
        peers = discover_tailscale_peers(runner=lambda _c, _t: _completed(json.dumps(payload)))
        self.assertEqual([p["alias"] for p in peers], ["mac-mini", "ip-only"])
        self.assertEqual(peers[0]["ssh_host"], "mac-mini.tail.ts.net")
        self.assertEqual(peers[0]["os_hint"], "macos")
        self.assertEqual(peers[1]["ssh_host"], "100.64.0.9")

        # Fail-open on missing binary, nonzero rc, and invalid JSON.
        def _missing(_c, _t):
            raise FileNotFoundError("tailscale")

        self.assertEqual(discover_tailscale_peers(runner=_missing), [])
        self.assertEqual(discover_tailscale_peers(runner=lambda _c, _t: _completed("", "err", rc=1)), [])
        self.assertEqual(discover_tailscale_peers(runner=lambda _c, _t: _completed("{bad json")), [])

    def test_discover_ssh_candidates_dedupes_and_marks_registered(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config"
            cfg.write_text(
                "Host mac-mini\n  HostName mac-mini.tail.ts.net\n"
                "Host local\n  HostName 192.168.1.10\n"
                "Host aur.archlinux.org\n  HostName aur.archlinux.org\n",
                encoding="utf-8",
            )
            manifest = FleetManifest(
                anchor="local",
                nodes=[
                    FleetNode(alias="local", ssh_host="localhost", role="anchor", is_local=True),
                    FleetNode(alias="mac-mini", ssh_host="mac-mini", role="worker"),
                ],
            )
            ts_payload = {
                "Peer": {
                    "1": {"HostName": "mac-mini", "DNSName": "mac-mini.tail.ts.net.", "OS": "macOS", "Online": True},
                    "2": {"HostName": "deck", "DNSName": "deck.tail.ts.net.", "OS": "linux", "Online": True},
                }
            }
            cands = discover_ssh_candidates(
                ssh_config_path=cfg,
                include_mdns=False,
                manifest=manifest,
                tailscale_runner=lambda _c, _t: _completed(json.dumps(ts_payload)),
            )
            self.assertEqual([c["alias"] for c in cands], ["mac-mini", "deck"])
            self.assertTrue(cands[0]["already_registered"])
            self.assertFalse(cands[1]["already_registered"])


class TestTargetParsingAndTagging(unittest.TestCase):
    def test_parse_target_endpoint_variants(self) -> None:
        self.assertEqual(parse_target_endpoint("mac-mini"), ("mac-mini", "mac-mini", None, None, ()))
        self.assertEqual(parse_target_endpoint("dev@192.168.1.50"), ("192.168.1.50", "dev@192.168.1.50", None, None, ()))
        self.assertEqual(
            parse_target_endpoint("dev@mac-mini.local:2222"),
            ("mac-mini", "dev@mac-mini.local", 2222, None, ()),
        )
        self.assertEqual(
            parse_target_endpoint("gpu=10.0.0.8:compute:cuda,nvme", port_override=2200),
            ("gpu", "10.0.0.8", 2200, "compute", ("cuda", "nvme")),
        )
        with self.assertRaises(ValueError):
            parse_target_endpoint("")
        with self.assertRaises(ValueError):
            parse_target_endpoint("dev@host:99999")
        with self.assertRaises(ValueError):
            parse_target_endpoint("host", alias_override="!bad!")

    def test_derive_hardware_tags_and_roles(self) -> None:
        mac_probe = parse_node_probe_output(_mac_probe_stdout())
        mac_tags = derive_hardware_tags(mac_probe)
        for expected in ("arm64", "macos", "apple_silicon", "cpu_10", "ram_24gb", "gpu", "metal", "build"):
            self.assertIn(expected, mac_tags)
        self.assertEqual(infer_node_role(mac_probe), "worker")
        self.assertEqual(infer_node_role(mac_probe, is_local=True), "anchor")

        cuda_probe = parse_node_probe_output(_linux_cuda_probe_stdout())
        cuda_tags = derive_hardware_tags(cuda_probe)
        for expected in ("x86_64", "linux", "cpu_24", "ram_64gb", "gpu", "cuda", "build"):
            self.assertIn(expected, cuda_tags)
        self.assertEqual(infer_node_role(cuda_probe), "compute")

        deck_probe = parse_node_probe_output(_steam_deck_probe_stdout())
        deck_tags = derive_hardware_tags(deck_probe)
        for expected in ("x86_64", "linux", "cpu_8", "ram_16gb", "gpu", "rocm", "vulkan", "handheld"):
            self.assertIn(expected, deck_tags)
        self.assertEqual(infer_node_role(deck_probe), "handheld")

    def test_discover_remote_repos_and_probe_candidates(self) -> None:
        node = FleetNode(alias="gpu-box", ssh_host="gpu-box", role="compute")
        fake_runner = _FakeRemoteRunner(
            responses={
                "gpu-box": _completed("~/Dev/alpha\n~/Dev/beta\n~/Dev/alpha\n~/Dev/gamma\n"),
            }
        )
        repos = discover_remote_repos(node, runner=fake_runner, max_repos=2)
        self.assertEqual(repos, ["~/Dev/alpha", "~/Dev/beta"])

        cand_info = probe_onboarding_candidate(
            {"alias": "gpu-box", "ssh_host": "gpu-box", "source": "ssh_config"},
            runner=_FakeRemoteRunner(responses={"gpu-box": _completed(_linux_cuda_probe_stdout())}),
            discover_repos=True,
        )
        self.assertTrue(cand_info["reachable"])
        self.assertEqual(cand_info["recommended_role"], "compute")
        self.assertIn("cuda", cand_info["recommended_tags"])
        self.assertIsNotNone(cand_info["bootstrap_command"])
        self.assertTrue(any("agyis" in s.lower() for s in cand_info["next_steps"]))

        parallel = probe_candidates_parallel(
            [
                {"alias": "mac-mini", "ssh_host": "mac-mini", "source": "ssh_config"},
                {"alias": "dead", "ssh_host": "dead", "source": "ssh_config"},
            ],
            runner=_FakeRemoteRunner(
                responses={
                    "mac-mini": _completed(_mac_probe_stdout()),
                    "dead": _completed("", "Connection refused", rc=255),
                }
            ),
        )
        self.assertEqual([c["alias"] for c in parallel], ["mac-mini", "dead"])
        self.assertTrue(parallel[0]["reachable"])
        self.assertFalse(parallel[1]["reachable"])
        self.assertTrue(parallel[1]["next_steps"])


class TestManifestBootstrapAndCrud(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp_path = Path(self._tmp.name)
        self.state_dir = self.tmp_path / "state"
        self.manifest_path = self.tmp_path / "fleet.json"
        self._env = mock.patch.dict(
            os.environ,
            {
                "AGYIS_HARNESS_STATE_DIR": str(self.state_dir),
                "AGYIS_DATA_DIR": "",
                "AGYIS_CONFIG_DIR": "",
                "AGYIS_FLEET_NODES_FILE": "",
                "AGYIS_FLEET_MANIFEST": "",
            },
        )
        self._env.start()
        self.addCleanup(self._env.stop)

    def test_ensure_manifest_with_anchor_creates_0600_file(self) -> None:
        path, manifest, created = ensure_manifest_with_anchor(
            manifest_path=self.manifest_path,
            workspace_root=self.tmp_path,
            local_runner=lambda _c, _t: _completed(_linux_cuda_probe_stdout()),
        )
        self.assertTrue(created)
        self.assertEqual(path.resolve(), self.manifest_path.resolve())
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(manifest.nodes[0].role, "anchor")
        self.assertTrue(manifest.nodes[0].is_local)
        self.assertIn("cuda", manifest.nodes[0].hardware_tags)
        self.assertGreaterEqual(len(manifest.virtual_targets), 1)

        _path2, _manifest2, created2 = ensure_manifest_with_anchor(manifest_path=self.manifest_path)
        self.assertFalse(created2)

    def test_upsert_preserves_custom_tags_repos_and_virtual_targets(self) -> None:
        res1 = upsert_fleet_node(
            "dev@mac-mini.local:2222",
            manifest_path=self.manifest_path,
            tags=["custom-lab"],
            repo_roots=["~/custom-repo"],
            runner=_FakeRemoteRunner(default_stdout=_mac_probe_stdout()),
            local_runner=lambda _c, _t: _completed(_linux_cuda_probe_stdout()),
            refresh_snapshot=False,
        )
        self.assertEqual(res1["action"], "added")
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(self.manifest_path.stat().st_mode), 0o600)

        res2 = upsert_fleet_node(
            "dev@mac-mini.local:2222",
            manifest_path=self.manifest_path,
            tags=["studio"],
            runner=_FakeRemoteRunner(default_stdout=_mac_probe_stdout()),
            refresh_snapshot=False,
        )
        self.assertEqual(res2["action"], "updated")
        node = res2["node"]
        self.assertIn("custom-lab", node["hardware_tags"])
        self.assertIn("studio", node["hardware_tags"])
        self.assertIn("apple_silicon", node["hardware_tags"])
        self.assertIn("~/custom-repo", node["repo_roots"])

        loaded = load_manifest(self.manifest_path)
        self.assertGreaterEqual(len(loaded.virtual_targets), 1)

    def test_crud_list_disable_enable_refresh_and_anchor_guard(self) -> None:
        ensure_manifest_with_anchor(
            manifest_path=self.manifest_path,
            local_runner=lambda _c, _t: _completed(_linux_cuda_probe_stdout()),
        )
        upsert_fleet_node(
            "mac-mini",
            manifest_path=self.manifest_path,
            probe=False,
            refresh_snapshot=False,
        )
        listing = list_fleet_nodes(manifest_path=self.manifest_path)
        self.assertEqual(listing["node_count"], 2)

        dis = set_fleet_node_enabled("mac-mini", False, manifest_path=self.manifest_path, refresh_snapshot=False)
        self.assertEqual(dis["action"], "disabled")
        self.assertFalse(dis["node"]["enabled"])

        ena = set_fleet_node_enabled("mac-mini", True, manifest_path=self.manifest_path, refresh_snapshot=False)
        self.assertEqual(ena["action"], "enabled")
        self.assertTrue(ena["node"]["enabled"])

        ref = refresh_fleet_nodes(
            "mac-mini",
            manifest_path=self.manifest_path,
            runner=_FakeRemoteRunner(default_stdout=_mac_probe_stdout()),
            refresh_snapshot=False,
        )
        self.assertTrue(ref["refreshed"][0]["reachable"])
        reloaded = load_manifest(self.manifest_path).get_node("mac-mini")
        assert reloaded is not None
        self.assertIn("apple_silicon", reloaded.hardware_tags)

        anchor_alias = load_manifest(self.manifest_path).anchor
        with self.assertRaises(ValueError):
            remove_fleet_node(anchor_alias, manifest_path=self.manifest_path, refresh_snapshot=False)

        rem = remove_fleet_node("mac-mini", manifest_path=self.manifest_path, refresh_snapshot=False)
        self.assertEqual(rem["action"], "removed")
        self.assertEqual(list_fleet_nodes(manifest_path=self.manifest_path)["node_count"], 1)


class TestInteractiveAndAgentCliFlows(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp_path = Path(self._tmp.name)
        self.state_dir = self.tmp_path / "state"
        self.manifest_path = self.tmp_path / "fleet.json"
        self.ssh_cfg = self.tmp_path / "ssh_config"
        self.ssh_cfg.write_text("Host mac-mini\n  HostName 192.168.1.40\nHost deck\n  HostName 192.168.1.41\n", encoding="utf-8")
        self._env = mock.patch.dict(
            os.environ,
            {
                "AGYIS_HARNESS_STATE_DIR": str(self.state_dir),
                "AGYIS_DATA_DIR": "",
                "AGYIS_CONFIG_DIR": "",
                "AGYIS_FLEET_NODES_FILE": "",
                "AGYIS_FLEET_MANIFEST": "",
            },
        )
        self._env.start()
        self.addCleanup(self._env.stop)

    def test_interactive_select_candidates_modes(self) -> None:
        cands = [
            {"alias": "mac-mini", "ssh_host": "mac-mini", "source": "ssh_config", "reachable": True, "os_name": "darwin", "arch": "arm64", "ram_total_mb": 24576, "agy_cli_available": True, "agyis_cli_available": True, "recommended_role": "worker"},
            {"alias": "deck", "ssh_host": "deck", "source": "tailscale", "reachable": False, "error": "timeout"},
        ]
        out = io.StringIO()
        self.assertEqual([c["alias"] for c in interactive_select_candidates(cands, input_stream=io.StringIO("1\n"), output_stream=out)], ["mac-mini"])
        self.assertEqual(len(interactive_select_candidates(cands, input_stream=io.StringIO("all\n"), output_stream=io.StringIO())), 2)
        self.assertEqual(interactive_select_candidates(cands, input_stream=io.StringIO("q\n"), output_stream=io.StringIO()), [])
        manual = interactive_select_candidates(cands, input_stream=io.StringIO("dev@box.lan:2222\n"), output_stream=io.StringIO())
        self.assertEqual(manual[0]["alias"], "box")
        self.assertEqual(manual[0]["port"], 2222)

    def _run_cli(self, argv: list[str]) -> tuple[int, str]:
        parser = _build_parser()
        args = parser.parse_args(argv)
        buf = io.StringIO()
        with mock.patch.object(sys, "stdout", buf):
            rc = cmd_fleet(args)
        return rc, buf.getvalue()

    def test_agent_cli_dry_run_onboard_and_node_crud_never_write_or_block(self) -> None:
        with mock.patch("harness.fleet.node_discovery.discover_mdns_candidates", return_value=[]):
            rc, out = self._run_cli([
                "fleet", "onboard", "--dry-run", "--json", "--no-tailscale", "--no-probe",
                "--ssh-config", str(self.ssh_cfg), "--manifest", str(self.manifest_path),
            ])
        self.assertEqual(rc, 0)
        payload = json.loads(out)
        self.assertTrue(payload["dry_run"])
        self.assertEqual(payload["candidate_count"], 2)
        self.assertFalse(self.manifest_path.exists())

        with mock.patch("harness.fleet.node_onboarding._refresh_snapshot_safe", return_value=None), \
             mock.patch("harness.fleet.node_discovery.discover_mdns_candidates", return_value=[]):
            rc2, out2 = self._run_cli([
                "fleet", "onboard", "--all", "--yes", "--json", "--no-tailscale", "--no-probe",
                "--ssh-config", str(self.ssh_cfg), "--manifest", str(self.manifest_path),
            ])
            self.assertEqual(rc2, 0)
            self.assertEqual(json.loads(out2)["selected_count"], 2)
            self.assertTrue(self.manifest_path.exists())

            rc3, out3 = self._run_cli([
                "fleet", "node", "discover", "--json", "--no-tailscale", "--no-probe",
                "--ssh-config", str(self.ssh_cfg), "--manifest", str(self.manifest_path),
            ])
            self.assertEqual(rc3, 0)
            disc = json.loads(out3)
            self.assertEqual(disc["count"], 2)
            self.assertTrue(all(c["already_registered"] for c in disc["candidates"]))

            rc4, out4 = self._run_cli([
                "fleet", "node", "add", "dev@extra.lan:2222", "--no-probe", "--yes", "--json",
                "--manifest", str(self.manifest_path),
            ])
            self.assertEqual(rc4, 0)
            self.assertEqual(json.loads(out4)["node"]["alias"], "extra")

            rc5, out5 = self._run_cli(["fleet", "node", "list", "--json", "--manifest", str(self.manifest_path)])
            self.assertEqual(rc5, 0)
            self.assertEqual(json.loads(out5)["node_count"], 4)

            rc6, _ = self._run_cli(["fleet", "node", "disable", "extra", "--json", "--manifest", str(self.manifest_path)])
            self.assertEqual(rc6, 0)
            rc7, _ = self._run_cli(["fleet", "node", "enable", "extra", "--json", "--manifest", str(self.manifest_path)])
            self.assertEqual(rc7, 0)
            rc8, _ = self._run_cli(["fleet", "node", "remove", "extra", "--yes", "--json", "--manifest", str(self.manifest_path)])
            self.assertEqual(rc8, 0)

            # Anchor removal via CLI returns nonzero error cleanly.
            anchor = load_manifest(self.manifest_path).anchor
            rc9, out9 = self._run_cli(["fleet", "node", "remove", anchor, "--yes", "--json", "--manifest", str(self.manifest_path)])
            self.assertEqual(rc9, 1)
            self.assertFalse(json.loads(out9)["ok"])

            # Missing target in non-interactive mode fails cleanly.
            rc10, out10 = self._run_cli(["fleet", "node", "add", "--yes", "--json", "--manifest", str(self.manifest_path)])
            self.assertEqual(rc10, 1)
            self.assertFalse(json.loads(out10)["ok"])

    def test_p1_security_ipv6_ssh_hardening_and_role_preservation(self) -> None:
        # IPv6 bracketed, bare, and rejected unsafe hosts.
        self.assertEqual(parse_target_endpoint("[fe80::1]:2222"), ("fe80-1", "fe80::1", 2222, None, ()))
        self.assertEqual(parse_target_endpoint("dev@[2001:db8::1]:2200"), ("2001-db8-1", "dev@2001:db8::1", 2200, None, ()))
        self.assertEqual(parse_target_endpoint("2001:db8::1"), ("2001-db8-1", "2001:db8::1", None, None, ()))
        for bad in ("-oProxyCommand=id", "@host", "host:abc", "host name", "a=-badhost:worker", "dev@-bad"):
            with self.assertRaises(ValueError, msg=bad):
                parse_target_endpoint(bad)

        # Comment/blank directive returns ("", "") instead of parsing "#" as a directive key.
        self.assertEqual(_split_ssh_directive(""), ("", ""))
        self.assertEqual(_split_ssh_directive("# Host commented-out"), ("", ""))

        # SSH config '=' syntax, tab separator, unmatched quote in Include, '-' host skipped, alias sanitized.
        cfg = self.tmp_path / "hardened_ssh"
        cfg.write_text(
            "\n"
            "# Host commented-out\n"
            "Include \"unterminated.conf\n"
            "Host -evil\n  HostName evil.lan\n"
            "Host \"my$node\"\n  HostName = 10.0.0.7\n  User\tdev\n  Port = 2222\n",
            encoding="utf-8",
        )
        parsed_hosts = parse_ssh_config_hosts(cfg)
        self.assertEqual(len(parsed_hosts), 1)
        self.assertEqual(parsed_hosts[0]["alias"], "my-node")
        self.assertEqual(parsed_hosts[0]["hostname"], "10.0.0.7")
        self.assertEqual(parsed_hosts[0]["user"], "dev")
        self.assertEqual(parsed_hosts[0]["port"], 2222)

        # Bootstrap command & unreachable next_steps include -p and '--' + shell quoting.
        info = probe_onboarding_candidate(
            {"alias": "mac-mini", "ssh_host": "mac-mini.lan", "port": 2222},
            runner=_FakeRemoteRunner(default_stdout=_linux_cuda_probe_stdout()),
        )
        self.assertIn("ssh -p 2222 -- mac-mini.lan ", info["bootstrap_command"])
        dead = probe_onboarding_candidate(
            {"alias": "dead", "ssh_host": "dead.lan", "port": 2222},
            runner=_FakeRemoteRunner(responses={"dead.lan": _completed("", "down", rc=255)}),
        )
        self.assertIn("ssh -p 2222 -- dead.lan echo ok", dead["next_steps"][0])

        # discover_remote_repos max_repos <= 0 and awk literal $HOME prefix command.
        node = FleetNode(alias="gpu", ssh_host="gpu", role="compute")
        fake_r = _FakeRemoteRunner(default_stdout="~/Dev/a\n")
        self.assertEqual(discover_remote_repos(node, runner=fake_r, max_repos=0), [])
        self.assertEqual(fake_r.calls, [])
        self.assertEqual(discover_remote_repos(node, runner=fake_r, max_repos=2), ["~/Dev/a"])
        self.assertIn("awk -v h=\"$HOME\"", fake_r.calls[0]["remote_cmd"])
        self.assertIn("substr($0, 1, length(h) + 1)", fake_r.calls[0]["remote_cmd"])

        # Existing role preserved when recommended_role is fallback 'worker'; local anchor clobber rejected.
        ensure_manifest_with_anchor(manifest_path=self.manifest_path, probe_local=False)
        upsert_fleet_node("gpu-box", manifest_path=self.manifest_path, role="compute", probe=False, refresh_snapshot=False)
        upd = upsert_fleet_node(
            "gpu-box", manifest_path=self.manifest_path, recommended_role="worker", probe=False, refresh_snapshot=False,
        )
        self.assertEqual(upd["node"]["role"], "compute")
        for reserved in ("local", "anchor", "localhost"):
            with self.assertRaises(ValueError):
                upsert_fleet_node(f"{reserved}=evil.lan", manifest_path=self.manifest_path, probe=False, refresh_snapshot=False)
        anchor_alias = load_manifest(self.manifest_path).anchor
        with self.assertRaises(ValueError):
            upsert_fleet_node(f"{anchor_alias}=evil.lan", manifest_path=self.manifest_path, probe=False, refresh_snapshot=False)

    def test_non_blocking_tty_never_reads_stdin_and_no_probe_skips_refresh(self) -> None:
        class _ExplodingTty(io.StringIO):
            def isatty(self) -> bool:
                return True

            def readline(self, size: int | None = -1) -> str:
                raise AssertionError("stdin.readline() must never be called in non-interactive mode")

        parser = _build_parser()
        with mock.patch.object(sys, "stdin", _ExplodingTty()), mock.patch(
            "harness.fleet.node_onboarding._refresh_snapshot_safe"
        ) as refresh_mock, mock.patch(
            "harness.fleet.node_discovery.discover_mdns_candidates", return_value=[]
        ):
            for argv in (
                ["fleet", "onboard", "--json", "--no-tailscale", "--no-probe", "--ssh-config", str(self.ssh_cfg), "--manifest", str(self.manifest_path)],
                ["fleet", "onboard", "--yes", "--no-tailscale", "--no-probe", "--ssh-config", str(self.ssh_cfg), "--manifest", str(self.manifest_path)],
                ["fleet", "onboard", "--dry-run", "--no-tailscale", "--no-probe", "--ssh-config", str(self.ssh_cfg), "--manifest", str(self.manifest_path)],
                ["fleet", "node", "add", "bare-host", "--no-probe", "--yes", "--json", "--manifest", str(self.manifest_path)],
            ):
                buf = io.StringIO()
                with mock.patch.object(sys, "stdout", buf):
                    rc = cmd_fleet(parser.parse_args(argv))
                self.assertEqual(rc, 0)
            refresh_mock.assert_not_called()

        # Bare alias entry supported in interactive_select_candidates.
        picked = interactive_select_candidates([], input_stream=io.StringIO("mac-mini\n"), output_stream=io.StringIO())
        self.assertEqual(picked[0]["alias"], "mac-mini")

        # Cancelling interactive onboard does not create a new manifest.
        fresh_manifest = self.tmp_path / "never_created.json"
        class _CancelTty(io.StringIO):
            def isatty(self) -> bool:
                return True
        # Verify _emit_json default ok=True and _can_prompt on bare Namespace with TTY/non-TTY stdin.
        with mock.patch.object(sys, "stdout", io.StringIO()):
            self.assertEqual(_emit_json({"ok": True}), 0)
        with mock.patch.object(sys, "stdin", _CancelTty("")):
            self.assertTrue(_can_prompt(argparse.Namespace()))
        with mock.patch.object(sys, "stdin", None):
            self.assertFalse(_can_prompt(argparse.Namespace()))

        with mock.patch.object(sys, "stdin", _CancelTty("q\n")), mock.patch.object(sys, "stdout", io.StringIO()), \
             mock.patch("harness.fleet.node_discovery.discover_mdns_candidates", return_value=[]):
            rc_cancel = cmd_fleet(parser.parse_args([
                "fleet", "onboard", "--no-tailscale", "--no-probe",
                "--ssh-config", str(self.ssh_cfg), "--manifest", str(fresh_manifest),
            ]))
        self.assertEqual(rc_cancel, 0)
        self.assertFalse(fresh_manifest.exists())

        # Local anchor alias present in synced SSH config is excluded from dry-run onboard.
        anchor_alias = load_manifest(self.manifest_path).anchor
        synced_cfg = self.tmp_path / "synced_ssh"
        synced_cfg.write_text(f"Host {anchor_alias}\n  HostName 192.168.1.9\nHost worker-ok\n  HostName 192.168.1.20\n", encoding="utf-8")
        dry_buf = io.StringIO()
        with mock.patch.object(sys, "stdout", dry_buf), \
             mock.patch("harness.fleet.node_discovery.discover_mdns_candidates", return_value=[]):
            rc_dry = cmd_fleet(parser.parse_args([
                "fleet", "onboard", "--dry-run", "--json", "--no-tailscale", "--no-probe",
                "--ssh-config", str(synced_cfg), "--manifest", str(self.manifest_path),
            ]))
        self.assertEqual(rc_dry, 0)
        dry_payload = json.loads(dry_buf.getvalue())
        self.assertTrue(dry_payload["ok"])
        self.assertEqual([c["alias"] for c in dry_payload["candidates"]], ["worker-ok"])


if __name__ == "__main__":
    unittest.main()

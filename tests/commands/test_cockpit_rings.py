# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic tests for 4-Ring `cockpit-director` CLI routing, status rings,
legacy `psl_stage_transition_payload.json` removal (#71), and plugin validation.
"""

from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from harness.cli import build_parser
from harness.cockpit.rings import (
    CONCENTRIC_RINGS,
    OPERATIONAL_RING_ROUTES,
    get_ring_route,
    get_rings_summary,
    list_ring_routes,
    list_rings,
)
from harness.commands.cockpit import _has_teamwork_artifacts, cmd_cockpit

import pytest

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[2]


class TestCockpitFourRings(unittest.TestCase):
    """Verify 4-Ring topology, operational route aliases, and stale legacy payload removal."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.workspace = Path(self._tmp.name).resolve()
        self._orig_env = {
            k: os.environ.get(k)
            for k in (
                "ANTIGRAVITY_APP_DATA_DIR",
                "ANTIGRAVITY_BRAIN_DIR",
                "GEMINI_BRAIN_DIR",
                "ANTIGRAVITY_CONVERSATION_ID",
                "ANTIGRAVITY_ROOT_CONVERSATION_ID",
            )
        }
        os.environ["ANTIGRAVITY_APP_DATA_DIR"] = str(self.workspace / ".antigravity")
        for k in (
            "ANTIGRAVITY_BRAIN_DIR",
            "GEMINI_BRAIN_DIR",
            "ANTIGRAVITY_CONVERSATION_ID",
            "ANTIGRAVITY_ROOT_CONVERSATION_ID",
        ):
            os.environ.pop(k, None)

    def tearDown(self) -> None:
        for k, prev in self._orig_env.items():
            if prev is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = prev
        self._tmp.cleanup()

    def test_four_concentric_rings_registry_and_status(self) -> None:
        """`agyis cockpit status` exposes all 4 concentric rings in JSON and plain text."""
        rings = list_rings()
        self.assertEqual([r.ring for r in rings], [1, 2, 3, 4])
        self.assertEqual([r.slug for r in rings], ["inward", "workstation", "local-fleet", "cloud-burst"])
        self.assertEqual(len(get_rings_summary()), 4)

        parser = build_parser()
        args_json = parser.parse_args(["cockpit", "status", "--workspace", str(self.workspace), "--json"])
        out_json = io.StringIO()
        with redirect_stdout(out_json):
            rc = cmd_cockpit(args_json)
        self.assertEqual(rc, 0)
        payload = json.loads(out_json.getvalue())
        self.assertIn("rings", payload)
        self.assertEqual([r["ring"] for r in payload["rings"]], [1, 2, 3, 4])
        self.assertEqual(payload["rings"][0]["name"], "Inward")
        self.assertEqual(payload["rings"][1]["name"], "Workstation")
        self.assertEqual(payload["rings"][2]["name"], "Local Fleet")
        self.assertEqual(payload["rings"][3]["name"], "Cloud Burst")

        args_txt = parser.parse_args(["cockpit", "status", "--workspace", str(self.workspace)])
        out_txt = io.StringIO()
        with redirect_stdout(out_txt):
            rc_txt = cmd_cockpit(args_txt)
        self.assertEqual(rc_txt, 0)
        txt = out_txt.getvalue()
        for expected in ("4-Ring Routing", "Ring 1 (Inward)", "Ring 2 (Workstation)", "Ring 3 (Local Fleet)", "Ring 4 (Cloud Burst)"):
            self.assertIn(expected, txt)

    def test_cockpit_route_all_four_ring_and_efficiency_aliases(self) -> None:
        """`agyis cockpit route` resolves fleet, cloud, remote-agent, harvest, code, prefix, crosstalk, and inward."""
        parser = build_parser()
        expected_cases = (
            ("crosstalk", 2, "Workstation", "crosstalk", "agyis crosstalk"),
            ("ring2", 2, "Workstation", "crosstalk", "agyis crosstalk"),
            ("fleet", 3, "Local Fleet", "fleet + fleet-ops", "agyis fleet status"),
            ("ring3", 3, "Local Fleet", "fleet + fleet-ops", "agyis fleet dispatch <node> --prompt"),
            ("cloud", 4, "Cloud Burst", "fleet + fleet-ops", "agyis fleet dispatch --cloud --prompt"),
            ("ultra", 4, "Cloud Burst", "fleet + fleet-ops", "agyis fleet harvest"),
            ("remote-agent", 4, "Cloud Burst", "fleet-ops + onboard", "agyis onboard --remote-agent"),
            ("harvest", 4, "Cloud Burst", "fleet-ops + code-review", "agyis fleet harvest"),
            ("code", 1, "Inward", "cockpit-director", "agyis code slice <path> <start> <end>"),
            ("prefix", 1, "Inward", "cockpit-director + agyis-audit-toolkit", "agyis audit prefix"),
            ("inward", 1, "Inward", "cockpit-director + subagent-router + specialist-roles", "agyis cockpit route"),
        )
        for query, exp_ring, exp_ring_name, exp_playbook, exp_cmd in expected_cases:
            with self.subTest(query=query):
                resolved = get_ring_route(query)
                self.assertIsNotNone(resolved)

                args_json = parser.parse_args(["cockpit", "route", query, "--task-id", "T-4RING", "--json"])
                buf_json = io.StringIO()
                with redirect_stdout(buf_json):
                    rc_json = cmd_cockpit(args_json)
                self.assertEqual(rc_json, 0)
                data = json.loads(buf_json.getvalue())
                self.assertEqual(data["status"], "ok")
                self.assertEqual(data["route_kind"], "ring")
                self.assertEqual(data["ring"], exp_ring)
                self.assertEqual(data["ring_name"], exp_ring_name)
                self.assertEqual(data["skill_playbook"], exp_playbook)
                self.assertEqual(data["task_id"], "T-4RING")
                self.assertTrue(any(exp_cmd in cmd for cmd in data["primary_commands"]), data["primary_commands"])

                args_txt = parser.parse_args(["cockpit", "route", query, "--task-id", "T-4RING"])
                buf_txt = io.StringIO()
                with redirect_stdout(buf_txt):
                    rc_txt = cmd_cockpit(args_txt)
                self.assertEqual(rc_txt, 0)
                text = buf_txt.getvalue()
                self.assertIn(f"RING {exp_ring} ({exp_ring_name.upper()})", text)
                self.assertIn("T-4RING", text)
                self.assertIn(exp_cmd, text)

    def test_canonical_workflow_route_includes_ring1_metadata_and_unknown_lists_ring_aliases(self) -> None:
        """Canonical workflows A-L report ring=1 in JSON; unknown routes advertise valid_ring_aliases."""
        parser = build_parser()
        args_a = parser.parse_args(["cockpit", "route", "A", "--json"])
        out_a = io.StringIO()
        with redirect_stdout(out_a):
            self.assertEqual(cmd_cockpit(args_a), 0)
        data_a = json.loads(out_a.getvalue())
        self.assertEqual(data_a["ring"], 1)
        self.assertEqual(data_a["ring_name"], "Inward")

        args_bad = parser.parse_args(["cockpit", "route", "does-not-exist", "--json"])
        out_bad = io.StringIO()
        with redirect_stdout(out_bad):
            self.assertEqual(cmd_cockpit(args_bad), 1)
        bad_data = json.loads(out_bad.getvalue())
        self.assertEqual(bad_data["status"], "error")
        for alias in ("crosstalk", "fleet", "cloud", "remote-agent", "harvest", "code", "prefix"):
            self.assertIn(alias, bad_data["valid_ring_aliases"])

        args_bad_txt = parser.parse_args(["cockpit", "route", "does-not-exist"])
        err_txt = io.StringIO()
        with redirect_stderr(err_txt):
            self.assertEqual(cmd_cockpit(args_bad_txt), 1)
        self.assertIn("Valid 4-ring aliases:", err_txt.getvalue())
        self.assertIn("fleet", err_txt.getvalue())

    def test_legacy_psl_stage_transition_payload_no_longer_recognized(self) -> None:
        """Stale psl_stage_transition_payload.json is ignored while agyis_stage_transition_payload.json is detected (#71)."""
        app_tw = self.workspace / "app_teamwork"
        app_tw.mkdir(parents=True)

        # Legacy filename must NOT trigger teamwork artifact detection
        legacy_file = self.workspace / "psl_stage_transition_payload.json"
        legacy_file.write_text('{"status": "PASS"}\n', encoding="utf-8")
        legacy_glob = self.workspace / "psl_stage_transition_stage1.json"
        legacy_glob.write_text('{"status": "PASS"}\n', encoding="utf-8")
        self.assertFalse(_has_teamwork_artifacts(self.workspace, app_tw, frozenset()))

        # Canonical agyis_stage_transition_payload.json MUST trigger detection
        canonical_file = self.workspace / "agyis_stage_transition_payload.json"
        canonical_file.write_text('{"status": "PASS"}\n', encoding="utf-8")
        self.assertTrue(_has_teamwork_artifacts(self.workspace, app_tw, frozenset()))

    def test_cockpit_director_spec_documents_four_rings(self) -> None:
        """docs/official-specs/cockpit-director.md formalizes Rings 1-4 and route aliases."""
        spec_path = REPO_ROOT / "docs" / "official-specs" / "cockpit-director.md"
        text = spec_path.read_text(encoding="utf-8")
        for token in (
            "Pillar 0: 4-Ring Concentric Orchestration Architecture",
            "Ring 1 — Inward",
            "Ring 2 — Workstation",
            "Ring 3 — Local Fleet",
            "Ring 4 — Cloud Burst",
            "strictly zero-SSH",
            "[CROSSTALK-V1]",
            "agyis onboard --remote-agent",
            "agyis fleet dispatch --cloud",
            "agyis fleet cloud-status",
            "agyis fleet harvest",
            "agyis code",
            "agyis audit prefix",
            "subagent_router_hook",
            "fleet_init_session",
            "PeerWakeupRelay",
            "gemini-api agent run --body",
        ):
            self.assertIn(token, text, f"cockpit-director.md missing '{token}'")

    def test_v22_parity_and_zero_stale_interactive_remote_agent_tui(self) -> None:
        """All owned cockpit modules, skills, and specs reflect v2.2 parity with zero stale `agy agentview --remote-agent`."""
        owned_paths = [
            REPO_ROOT / "harness" / "cockpit" / "rings.py",
            REPO_ROOT / "harness" / "commands" / "cockpit.py",
            REPO_ROOT / "harness" / "skills" / "cockpit-director" / "SKILL.md",
            REPO_ROOT / "harness" / "skills" / "cockpit-director" / "references" / "cli-and-runtime-notes.md",
            REPO_ROOT / "harness" / "skills" / "cockpit-director" / "references" / "flight-control-diagrams.md",
            REPO_ROOT / "docs" / "official-specs" / "cockpit-director.md",
        ]
        for path in owned_paths:
            content = path.read_text(encoding="utf-8")
            self.assertNotIn(
                "agy agentview --remote-agent",
                content,
                f"Stale interactive TUI command found in {path}",
            )

        inward = get_ring_route("inward")
        self.assertIsNotNone(inward)
        self.assertIn("subagent_router_hook", inward.invariants)
        self.assertIn("swarm{action:\"add\"}", inward.invariants)
        self.assertIn("read-only MCP anti-loop", inward.invariants)

        prefix = get_ring_route("prefix")
        self.assertIsNotNone(prefix)
        self.assertIn("dual-load", prefix.invariants)

        fleet = get_ring_route("fleet")
        self.assertIsNotNone(fleet)
        fleet_blob = " ".join(fleet.primary_commands) + " " + fleet.invariants
        for tok in (
            "fleet_init_session",
            "fleet_add",
            "fleet_post",
            "fleet_read",
            "fleet_plan",
            "fleet_land",
            "fleet_kill",
            "agyis fleet offload",
            "agyis fleet send",
            "PeerWakeupRelay",
            "nested /swarm",
            "auto-resume",
            "[blocker]/[need-human]",
        ):
            self.assertIn(tok, fleet_blob, f"Ring 3 fleet route missing '{tok}'")
        self.assertIn('agyis fleet send <node> <cid> "<msg>" [--dry-run]', fleet_blob)
        self.assertNotIn("--message", fleet_blob)
        ring3 = next(r for r in CONCENTRIC_RINGS if r.ring == 3)
        self.assertIn('agyis fleet send <node> <cid> "<msg>" [--dry-run]', ring3.primary_cli)
        self.assertNotIn("--message", " ".join(ring3.primary_cli))

        cloud = get_ring_route("cloud")
        self.assertIsNotNone(cloud)
        cloud_blob = " ".join(cloud.primary_commands) + " " + cloud.invariants
        self.assertIn("agyis fleet cloud-status", cloud_blob)
        self.assertIn("gemini-api agent run --body", cloud_blob)

        remote_agent = get_ring_route("remote-agent")
        self.assertIsNotNone(remote_agent)
        ra_blob = " ".join(remote_agent.primary_commands) + " " + remote_agent.invariants
        self.assertIn("agyis fleet cloud-status", ra_blob)
        self.assertIn("frontmatter-based", ra_blob)
        self.assertIn("24 KiB", ra_blob)

        harvest = get_ring_route("harvest")
        self.assertIsNotNone(harvest)
        self.assertIn("cleanroom smuggling gate", harvest.invariants)
        self.assertIn("diff-aware AFF", harvest.invariants)

    def test_plugin_validate_strict_zero_findings(self) -> None:
        """`agy plugin validate . --strict --json` (or pure-Python manifest parity fallback) reports 0 findings and live skill count."""
        plugin_manifest = json.loads((REPO_ROOT / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(plugin_manifest["name"], "agyis-harness")
        skill_mds = sorted((REPO_ROOT / "harness" / "skills").glob("*/SKILL.md"))
        self.assertGreater(len(skill_mds), 0)
        sidecar_manifests = sorted((REPO_ROOT / "sidecars").glob("*/sidecar.json"))
        self.assertGreaterEqual(len(sidecar_manifests), 1)
        self.assertEqual(len(CONCENTRIC_RINGS), 4)
        self.assertEqual(len(OPERATIONAL_RING_ROUTES), len(list_ring_routes()))
        self.assertGreaterEqual(len(list_ring_routes()), 8)

        agy_bin = shutil.which("agy")
        if agy_bin:
            proc = subprocess.run(
                [agy_bin, "plugin", "validate", ".", "--strict", "--json"],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, f"agy plugin validate failed: {proc.stderr or proc.stdout}")
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["findings"], [])
            self.assertEqual(payload["components"]["skills"], len(skill_mds))
            self.assertEqual(payload["components"]["sidecars"], 1)


if __name__ == "__main__":
    unittest.main()

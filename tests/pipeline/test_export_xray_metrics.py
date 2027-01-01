# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit tests for `pipeline.export_xray_metrics`."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from harness.fleet.mcp_tools import FLEET_MCP_TOOL_NAMES
from pipeline.export_website_metrics import _assert_no_leaks
from pipeline.export_xray_metrics import build_xray_metrics_payload, export_xray_metrics

import pytest

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[2]


class TestExportXrayMetrics(unittest.TestCase):
    """Verify canonical v2.2 X-Ray benchmark & 4-Ring Fleet JSON exporter."""

    def test_build_payload_matches_canonical_v22_benchmarks_and_3os_fleet(self) -> None:
        payload = build_xray_metrics_payload(REPO_ROOT)
        serialized = json.dumps(payload, indent=2) + "\n"
        _assert_no_leaks(serialized, "xray.json")

        self.assertEqual(payload["era"]["codename"], "X-Ray")
        self.assertIsInstance(payload["constants"]["code_index_warm_ms"], (int, float))
        self.assertGreater(payload["constants"]["code_index_warm_ms"], 0.0)
        self.assertIsInstance(payload["constants"]["ttl_hard_cliff_seconds"], int)
        self.assertGreater(payload["constants"]["ttl_hard_cliff_seconds"], 0)
        expected_mcp = len(FLEET_MCP_TOOL_NAMES)
        self.assertEqual(payload["constants"]["fleet_mcp_tools_count"], expected_mcp)
        self.assertEqual(payload["fleet_mcp_tools"], sorted(FLEET_MCP_TOOL_NAMES))
        self.assertEqual(
            payload["constants"]["os_support"],
            ["linux", "macos-arm64", "windows-11"],
        )

        self.assertEqual(set(payload["turn0_archetypes"].keys()), {"desktop", "self", "swarm", "fork"})
        self.assertGreater(len(payload["ttl_curves"]["gemini"]), 0)
        self.assertGreater(len(payload["ttl_curves"]["claude"]), 0)

        comp = payload["compactor_benchmarks"]["summary"]
        for pct_key in ("l3_saved_pct", "l2_saved_pct", "l1_saved_pct"):
            val = comp[pct_key]
            self.assertIsInstance(val, (int, float))
            self.assertGreaterEqual(val, 0.0)
            self.assertLessEqual(val, 100.0)
        self.assertLessEqual(comp["l3_saved_pct"], comp["l2_saved_pct"])
        self.assertLessEqual(comp["l2_saved_pct"], comp["l1_saved_pct"])
        self.assertGreater(comp["min_latency_ms"], 0.0)
        self.assertGreaterEqual(comp["max_latency_ms"], comp["min_latency_ms"])

        rings = {r["id"]: r for r in payload["rings"]}
        self.assertEqual(set(rings.keys()), {"ring1", "ring2", "ring3", "ring4"})
        ring3_text = json.dumps(rings["ring3"])
        self.assertIn("Windows 11", ring3_text)
        self.assertIn("macOS Apple Silicon", ring3_text)
        self.assertIn("Linux", ring3_text)
        self.assertIn(f"{expected_mcp} fleet_* MCP tools", ring3_text)

    def test_export_xray_metrics_writes_valid_lf_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_file = Path(tmp) / "website" / "data" / "xray.json"
            res = export_xray_metrics(out_file, repo_root=REPO_ROOT)
            self.assertEqual(res["status"], "exported")
            self.assertTrue(out_file.is_file())
            raw = out_file.read_bytes()
            self.assertNotIn(b"\r\n", raw)
            parsed = json.loads(raw.decode("utf-8"))
            self.assertEqual(parsed["constants"]["fleet_mcp_tools_count"], len(FLEET_MCP_TOOL_NAMES))


if __name__ == "__main__":
    unittest.main()

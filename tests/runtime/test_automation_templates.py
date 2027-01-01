# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit tests for Antigravity sidecar.json automation templates and CLI."""

from __future__ import annotations

import argparse
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest

from harness.automation.templates import (
    AUTOMATION_TEMPLATES,
    build_sidecar_config,
    detect_local_iana_timezone,
    scaffold_automation,
    validate_sidecar_config,
)
from harness.commands.automation import cmd_automation

import pytest

pytestmark = pytest.mark.unit


class TestAutomationTemplates(unittest.TestCase):
    def test_detect_local_iana_timezone_valid_or_utc(self) -> None:
        tz = detect_local_iana_timezone()
        self.assertTrue(tz == "UTC" or "/" in tz, f"Expected IANA tz or UTC, got {tz!r}")
        self.assertNotIn(tz.upper(), {"PST", "PDT", "EST", "EDT", "CST", "CDT", "MST", "MDT", "GMT"})
        self.assertFalse(tz.startswith(("+", "-")))

    def test_scaffold_all_three_templates_disabled_no_config_mutation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_dir = Path(tmp) / "config"
            ws_dir = Path(tmp) / "workspace"
            cfg_dir.mkdir()
            ws_dir.mkdir()
            sentinel = json.dumps({"sidecars": {"other": {"enabled": False}}}, indent=2)
            config_json = cfg_dir / "config.json"
            config_json.write_text(sentinel, encoding="utf-8")

            for name, tpl in AUTOMATION_TEMPLATES.items():
                res = scaffold_automation(
                    name,
                    config_dir=cfg_dir,
                    workspace_root=ws_dir,
                    tz="America/New_York",
                )
                self.assertFalse(res["enabled"])
                self.assertTrue(res["written"])
                self.assertEqual(res["sidecar_id"], tpl["sidecar_id"])
                self.assertEqual(
                    res["automation_card"],
                    f'<automation-card sidecar-id="{tpl["sidecar_id"]}"></automation-card>',
                )

                out_file = Path(res["path"])
                self.assertTrue(out_file.is_file())
                loaded = json.loads(out_file.read_text(encoding="utf-8"))
                ok, errors = validate_sidecar_config(loaded)
                self.assertTrue(ok, f"Template {name} invalid: {errors}")
                self.assertEqual(loaded["builtin"], "schedule")
                self.assertEqual(loaded["restart_policy"], "always")
                self.assertEqual(loaded["agent_permissions"]["access_grants"], tpl["grants"])
                self.assertEqual(loaded["agent_permissions"]["workspace_uris"], [ws_dir.resolve().as_uri()])
                self.assertTrue(loaded["args"][0].startswith("CRON_TZ=America/New_York "))

            self.assertEqual(config_json.read_text(encoding="utf-8"), sentinel)

    def test_scaffold_dry_run_and_no_overwrite_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_dir = Path(tmp) / "config"
            ws_dir = Path(tmp) / "workspace"
            ws_dir.mkdir()

            dry = scaffold_automation(
                "telemetry-sync",
                config_dir=cfg_dir,
                workspace_root=ws_dir,
                tz="UTC",
                dry_run=True,
            )
            self.assertTrue(dry["dry_run"])
            self.assertFalse(dry["written"])
            self.assertFalse(Path(dry["path"]).exists())
            self.assertFalse((cfg_dir / "config.json").exists())

            first = scaffold_automation(
                "telemetry-sync",
                config_dir=cfg_dir,
                workspace_root=ws_dir,
                tz="UTC",
            )
            self.assertTrue(Path(first["path"]).is_file())

            with self.assertRaises(FileExistsError):
                scaffold_automation(
                    "telemetry-sync",
                    config_dir=cfg_dir,
                    workspace_root=ws_dir,
                    tz="UTC",
                    overwrite=False,
                )

            replaced = scaffold_automation(
                "telemetry-sync",
                config_dir=cfg_dir,
                workspace_root=ws_dir,
                tz="Europe/London",
                cron="15 2 * * *",
                overwrite=True,
            )
            self.assertEqual(replaced["schedule"], "CRON_TZ=Europe/London 15 2 * * *")

    def test_validator_rejects_wildcards_camelcase_and_missing_separator(self) -> None:
        _, base = build_sidecar_config("cleanroom-verify", workspace_root="/tmp/ws", tz="UTC")
        ok, errors = validate_sidecar_config(base)
        self.assertTrue(ok, f"Unexpected errors: {errors}")

        for wildcard in ("command(*)", "read_file(*)", "read_file(/)", "write_file(*)", "mcp(*)", "read_url(*)"):
            bad = json.loads(json.dumps(base))
            bad["agent_permissions"]["access_grants"].append(wildcard)
            ok, errs = validate_sidecar_config(bad)
            self.assertFalse(ok)
            self.assertTrue(any("wildcard" in e.lower() for e in errs), errs)

        camel = json.loads(json.dumps(base))
        camel["restartPolicy"] = "always"
        camel.pop("restart_policy")
        ok, errs = validate_sidecar_config(camel)
        self.assertFalse(ok)
        self.assertTrue(any("snake_case" in e for e in errs), errs)

        no_sep = json.loads(json.dumps(base))
        no_sep["args"] = ["CRON_TZ=UTC 30 3 * * *", "agentapi", "new-conversation", "prompt without separator"]
        ok, errs = validate_sidecar_config(no_sep)
        self.assertFalse(ok)
        self.assertTrue(any("'--'" in e for e in errs), errs)

        bad_tz = json.loads(json.dumps(base))
        bad_tz["args"][0] = "CRON_TZ=PST 30 3 * * *"
        ok, errs = validate_sidecar_config(bad_tz)
        self.assertFalse(ok)
        self.assertTrue(any("CRON_TZ" in e for e in errs), errs)

    def test_cli_list_scaffold_and_validate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_dir = Path(tmp) / "config"
            ws_dir = Path(tmp) / "ws"
            ws_dir.mkdir()

            out = io.StringIO()
            with redirect_stdout(out):
                rc = cmd_automation(argparse.Namespace(automation_action="list", json=True))
            self.assertEqual(rc, 0)
            listed = json.loads(out.getvalue())
            self.assertEqual(listed["count"], 4)

            out = io.StringIO()
            with redirect_stdout(out):
                rc = cmd_automation(
                    argparse.Namespace(
                        automation_action="scaffold",
                        template="dirtyroom-hygiene",
                        config_dir=str(cfg_dir),
                        workspace=str(ws_dir),
                        tz="UTC",
                        cron=None,
                        overwrite=False,
                        dry_run=False,
                        json=False,
                    )
                )
            self.assertEqual(rc, 0)
            lines = out.getvalue().splitlines()
            self.assertEqual(
                lines[0],
                "**Agyis Weekly Dirtyroom Hygiene is created DISABLED and will not run until you enable it.**",
            )
            self.assertIn(
                '<automation-card sidecar-id="agyis-weekly-dirtyroom-hygiene"></automation-card>',
                lines,
            )

            err = io.StringIO()
            with redirect_stderr(err):
                rc = cmd_automation(
                    argparse.Namespace(
                        automation_action="scaffold",
                        template="dirtyroom-hygiene",
                        config_dir=str(cfg_dir),
                        workspace=str(ws_dir),
                        tz="UTC",
                        cron=None,
                        overwrite=False,
                        dry_run=False,
                        json=False,
                    )
                )
            self.assertEqual(rc, 1)
            self.assertIn("already exists", err.getvalue())

            out = io.StringIO()
            with redirect_stdout(out):
                rc = cmd_automation(
                    argparse.Namespace(
                        automation_action="validate",
                        path=None,
                        config_dir=str(cfg_dir),
                        json=True,
                    )
                )
            self.assertEqual(rc, 0)
            validated = json.loads(out.getvalue())
            self.assertTrue(validated["success"])
            self.assertEqual(validated["valid_count"], 1)

            sidecar_path = next((cfg_dir / "sidecars").glob("*/sidecar.json"))
            sidecar_path.write_text(json.dumps({"builtin": "schedule"}), encoding="utf-8")
            out = io.StringIO()
            with redirect_stdout(out):
                rc = cmd_automation(
                    argparse.Namespace(
                        automation_action="validate",
                        path=str(sidecar_path),
                        config_dir=None,
                        json=True,
                    )
                )
            self.assertEqual(rc, 1)
            self.assertFalse(json.loads(out.getvalue())["success"])


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic Wave 8-10 docs-parity, frontmatter, and ADR-014 privacy contract tests."""

from __future__ import annotations

import argparse
from pathlib import Path
import re
import unittest
from typing import Any, Dict, List, Sequence, Tuple

from harness.commands.fleet import register_fleet_parser
from harness.fleet import board_server_routes
from harness.fleet.mcp_tools import build_fleet_tool_definitions
from harness.skills import parse_frontmatter
import pytest

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[2]

FLEET_SKILL_MD = REPO_ROOT / "harness" / "skills" / "fleet" / "SKILL.md"
FLEET_REF_MD = REPO_ROOT / "harness" / "skills" / "fleet" / "references" / "fleet-board-and-plan.md"
WATCHTOWER_SKILL_MD = REPO_ROOT / "harness" / "skills" / "watchtower" / "SKILL.md"
USER_GUIDE_MD = REPO_ROOT / "docs" / "user_guide.md"

TARGET_DOCS: Tuple[Path, ...] = (
    FLEET_SKILL_MD,
    FLEET_REF_MD,
    WATCHTOWER_SKILL_MD,
    USER_GUIDE_MD,
)

WATCHTOWER_SHELL_HTML = REPO_ROOT / "harness" / "gui" / "assets" / "watchtower_shell.html"
WATCHTOWER_V2_CSS = REPO_ROOT / "harness" / "gui" / "assets" / "watchtower_v2.css"
WATCHTOWER_V2_JS = REPO_ROOT / "harness" / "gui" / "assets" / "watchtower_v2.js"
WATCHTOWER_FLEET_CLOUD_PY = REPO_ROOT / "harness" / "watchtower" / "fleet_cloud.py"

WATCHTOWER_SKILL_MAX_LINES = 115

_FRONTMATTER_FENCE_RE = re.compile(r"\A---\r?\n.*?\r?\n---(?:\r?\n|\Z)", re.DOTALL)

# ADR-014 / PSL-INV-008 privacy guard patterns.
# Carefully scoped to avoid false positives on loopback (127.0.0.1), generic placeholders
# (`node-a`, `<host>`, `/path/to/repo`), SPDX attribution, and canonical repo terminology
# ("Anchor Gate 2", "Anchor worktree", "Anchor-hosted", "Anchor Operator Ledger").
_PRIVACY_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    (
        "private LAN IPv4 (192.168.x.x)",
        re.compile(r"(?<!\.)\b192\.168\.\d{1,3}\.\d{1,3}\b(?!\.)"),
    ),
    (
        "CGNAT / Tailscale IPv4 (100.64-127.x.x)",
        re.compile(r"(?<!\.)\b100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3}\b(?!\.)"),
    ),
    (
        "RFC1918 10.x.x.x IPv4",
        re.compile(r"(?<!\.)\b10\.\d{1,3}\.\d{1,3}\.\d{1,3}\b(?!\.)"),
    ),
    (
        "RFC1918 172.16-31.x.x IPv4",
        re.compile(r"(?<!\.)\b172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}\b(?!\.)"),
    ),
    (
        "personal /home/<user> or /Users/<user> path",
        re.compile(r"(?:^|[\s`'\"(\[,=:])/(?:home|Users)/(?:<[^>\s]+>|[A-Za-z0-9._-]+)"),
    ),
    (
        "personal device/distro hostname",
        re.compile(
            r"\b(?:steamdeck|bazzite|fedora|archlinux|thinkpad|macbook|zephyrus|rog-ally)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "personal anchor SSH host/FQDN",
        re.compile(
            r"(?:[A-Za-z0-9._-]+@anchor\b|\banchor\.(?:local|lan|ts\.net|home(?:\.arpa)?)\b|\bssh\s+(?:-[^\s]+\s+)*anchor\b)",
            re.IGNORECASE,
        ),
    ),
    (
        "personal SSH username@host",
        re.compile(r"\b(?:psl|deck|arafat)@[A-Za-z0-9._-]+\b", re.IGNORECASE),
    ),
    (
        "private LAN/Tailscale FQDN",
        re.compile(r"\b[A-Za-z0-9_-]+\.(?:ts\.net|lan|localdomain|home\.arpa)\b", re.IGNORECASE),
    ),
    (
        "hardcoded Bearer token",
        re.compile(r"\bBearer\s+[A-Za-z0-9_.-]{16,}\b"),
    ),
    (
        "hardcoded API or provider secret token",
        re.compile(
            r"(?:\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"
            r"|\bgithub_pat_[A-Za-z0-9_]{20,}\b"
            r"|\bsk-(?:proj-|ant-)?[A-Za-z0-9_-]{20,}\b"
            r"|\bAIza[0-9A-Za-z_-]{35}\b"
            r"|\bAKIA[0-9A-Z]{16}\b"
            r"|-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----)"
        ),
    ),
    (
        "hardcoded hex token assignment",
        re.compile(
            r"""\b(?:operator_token|api_key|secret_token|auth_token)\s*[:=]\s*["']?[0-9a-fA-F]{24,}["']?""",
            re.IGNORECASE,
        ),
    ),
)


def scan_privacy_violations(text: str, *, label: str = "<text>") -> List[str]:
    """Return ADR-014 / PSL-INV-008 privacy violation messages for `text`."""
    violations: List[str] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        for rule_name, pattern in _PRIVACY_PATTERNS:
            match = pattern.search(line)
            if match is not None:
                violations.append(
                    f"{label}:{lineno} matched {rule_name} ({match.group(0)!r}): {line.strip()}"
                )
    return violations


def _mk_stub_tool(
    name: str,
    description: str,
    properties: Dict[str, Any],
    meta: Dict[str, Any],
    *,
    required: Sequence[str] = (),
    read_only: bool = True,
) -> Dict[str, Any]:
    return {
        "name": name,
        "description": description,
        "inputSchema": {
            "type": "object",
            "properties": properties,
            "required": list(required),
        },
        "_meta": meta,
        "annotations": {"readOnlyHint": read_only},
    }


def _assert_patterns_present(
    test_case: unittest.TestCase,
    text: str,
    patterns: Sequence[Tuple[str, str]],
    *,
    doc_label: str,
) -> None:
    """Assert each (label, regex) matches in `text`."""
    for label, regex in patterns:
        test_case.assertIsNotNone(
            re.search(regex, text, re.IGNORECASE),
            f"{doc_label} missing expected Wave 8-10 contract reference: {label}",
        )


class TestFleetDocsParity(unittest.TestCase):
    """Wave 8-10 documentation parity, frontmatter, and privacy contracts."""

    def test_target_docs_exist_and_non_empty(self) -> None:
        """All 4 Fleet & Watchtower docs exist as readable non-empty UTF-8 files."""
        for doc_path in TARGET_DOCS:
            rel = doc_path.relative_to(REPO_ROOT).as_posix()
            self.assertTrue(doc_path.is_file(), f"Missing target doc: {rel}")
            text = doc_path.read_text(encoding="utf-8")
            self.assertGreater(len(text.strip()), 100, f"Target doc unexpectedly empty: {rel}")

    def test_live_code_contracts_match_documented_symbols(self) -> None:
        """Documented CLI subcommands, MCP params, routes, and Watchtower UI tokens exist in live code."""
        from harness.cli import build_parser

        parser = build_parser()
        self.assertEqual(parser.parse_args(["fleet", "init", "--anchor", "mybox"]).anchor, "mybox")
        self.assertTrue(parser.parse_args(["fleet", "route", "gpu", "--offload"]).offload)

        root_parser = argparse.ArgumentParser(prog="agyis")
        subparsers = root_parser.add_subparsers(dest="cmd")
        register_fleet_parser(subparsers)
        fleet_parser = subparsers.choices["fleet"]
        fleet_sub_action = next(
            action for action in fleet_parser._actions if isinstance(action, argparse._SubParsersAction)
        )
        for subcmd in ("swarms", "threads", "send", "handoff", "add", "start", "plan", "land", "kill"):
            self.assertIn(subcmd, fleet_sub_action.choices, f"Live CLI missing `agyis fleet {subcmd}`")

        tools = {t["name"]: t for t in build_fleet_tool_definitions(_mk_stub_tool)}
        fleet_add_props = tools["fleet_add"]["inputSchema"]["properties"]
        for param in ("role", "nested_swarm", "provision"):
            self.assertIn(param, fleet_add_props, f"Live MCP fleet_add missing parameter {param!r}")
        self.assertIn("lead", fleet_add_props["role"]["enum"])

        for handler_name in (
            "handle_crosstalk_create",
            "handle_crosstalk_swarms",
            "handle_crosstalk_threads",
            "handle_crosstalk_send",
            "handle_sse_events",
            "handle_action",
        ):
            self.assertTrue(
                hasattr(board_server_routes, handler_name),
                f"Live board_server_routes missing {handler_name}",
            )

        shell_html = WATCHTOWER_SHELL_HTML.read_text(encoding="utf-8")
        for token in ("Pulse &amp; DAG", "Fleet &amp; Cloud", "Open Fleet Board", "Active Sessions"):
            self.assertIn(token, shell_html, f"watchtower_shell.html missing {token!r}")

        wt_css = WATCHTOWER_V2_CSS.read_text(encoding="utf-8")
        self.assertIn("prefers-reduced-motion", wt_css)

        wt_js = WATCHTOWER_V2_JS.read_text(encoding="utf-8")
        wt_py = WATCHTOWER_FLEET_CLOUD_PY.read_text(encoding="utf-8")
        for key in ("board_summary", "sub_swarms"):
            self.assertIn(key, wt_js, f"watchtower_v2.js missing {key!r}")
            self.assertIn(key, wt_py, f"harness/watchtower/fleet_cloud.py missing {key!r}")

    def test_fleet_skill_and_reference_wave8_to_10_parity(self) -> None:
        """`fleet/SKILL.md` and `references/fleet-board-and-plan.md` cover Wave 8-10 contracts."""
        skill_text = FLEET_SKILL_MD.read_text(encoding="utf-8")
        _assert_patterns_present(
            self,
            skill_text,
            (
                ("fleet swarms", r"\bfleet\s+swarms\b"),
                ("fleet threads", r"\bfleet\s+threads\b"),
                ("fleet send", r"\bfleet\s+send\b"),
                ("nested_swarm", r"\bnested_swarm\b"),
                (".dirtyroom/", r"\.dirtyroom/"),
            ),
            doc_label="harness/skills/fleet/SKILL.md",
        )

        ref_text = FLEET_REF_MD.read_text(encoding="utf-8")
        _assert_patterns_present(
            self,
            ref_text,
            (
                ("fleet swarms", r"\bfleet\s+swarms\b"),
                ("fleet threads", r"\bfleet\s+threads\b"),
                ("fleet send", r"\bfleet\s+send\b"),
                ("fleet handoff", r"\bfleet\s+handoff\b"),
                ("nested_swarm", r"\bnested_swarm\b"),
                ("provision", r"\bprovision\b"),
                ("operator_token", r"\boperator_token\b"),
                ("broker.json", r"\bbroker\.json\b"),
                (".dirtyroom/", r"\.dirtyroom/"),
                ("/api/crosstalk/create", r"/api/crosstalk/create\b"),
                ("/api/events", r"/api/events\b"),
                ("/api/action", r"/api/action\b"),
            ),
            doc_label="harness/skills/fleet/references/fleet-board-and-plan.md",
        )

    def test_watchtower_skill_wave8_to_10_parity_and_line_budget(self) -> None:
        """`watchtower/SKILL.md` stays <= 115 lines and covers Holistic Watchtower Refresh."""
        raw = WATCHTOWER_SKILL_MD.read_text(encoding="utf-8")
        line_count = len(raw.splitlines())
        self.assertLessEqual(
            line_count,
            WATCHTOWER_SKILL_MAX_LINES,
            f"watchtower/SKILL.md exceeds {WATCHTOWER_SKILL_MAX_LINES}-line budget ({line_count} lines)",
        )
        _assert_patterns_present(
            self,
            raw,
            (
                ("Pulse & DAG", r"Pulse\s*&\s*DAG"),
                ("Fleet & Cloud", r"Fleet\s*&\s*Cloud"),
                ("Open Fleet Board", r"Open\s+Fleet\s+Board"),
                ("Active Sessions", r"Active\s+Sessions"),
                ("board_summary", r"\bboard_summary\b"),
                ("sub_swarms", r"\bsub_swarms\b"),
                ("prefers-reduced-motion", r"\bprefers-reduced-motion\b"),
            ),
            doc_label="harness/skills/watchtower/SKILL.md",
        )

    def test_user_guide_wave8_to_10_parity(self) -> None:
        """`docs/user_guide.md` documents Watchtower Refresh and Fleet-of-Swarms steering."""
        raw = USER_GUIDE_MD.read_text(encoding="utf-8")
        _assert_patterns_present(
            self,
            raw,
            (
                ("Pulse & DAG", r"Pulse\s*&\s*DAG"),
                ("Fleet & Cloud", r"Fleet\s*&\s*Cloud"),
                ("Open Fleet Board", r"Open\s+Fleet\s+Board"),
                ("Active Sessions", r"Active\s+Sessions"),
                ("board_summary", r"\bboard_summary\b"),
                ("sub_swarms", r"\bsub_swarms\b"),
                ("prefers-reduced-motion", r"\bprefers-reduced-motion\b"),
                ("fleet swarms", r"\bfleet\s+swarms\b"),
                ("fleet threads", r"\bfleet\s+threads\b"),
                ("fleet send", r"\bfleet\s+send\b"),
                ("fleet handoff", r"\bfleet\s+handoff\b"),
                ("nested_swarm", r"\bnested_swarm\b"),
            ),
            doc_label="docs/user_guide.md",
        )

    def test_skill_yaml_frontmatter_validity(self) -> None:
        """`fleet/SKILL.md` and `watchtower/SKILL.md` have valid `---` YAML frontmatter."""
        for skill_path, expected_name in (
            (FLEET_SKILL_MD, "fleet"),
            (WATCHTOWER_SKILL_MD, "watchtower"),
        ):
            rel = skill_path.relative_to(REPO_ROOT).as_posix()
            raw = skill_path.read_text(encoding="utf-8")
            self.assertIsNotNone(
                _FRONTMATTER_FENCE_RE.match(raw),
                f"{rel} must begin with valid `---` YAML frontmatter fences",
            )
            fm, body = parse_frontmatter(raw)
            self.assertIsInstance(fm, dict, f"{rel} frontmatter must parse as a mapping")
            self.assertEqual(fm.get("name"), expected_name, f"{rel} frontmatter name mismatch")
            desc = fm.get("description")
            self.assertIsInstance(desc, str, f"{rel} frontmatter description must be a string")
            assert isinstance(desc, str)
            self.assertGreaterEqual(len(desc.strip()), 20, f"{rel} frontmatter description too short")
            self.assertGreater(len(body.strip()), 100, f"{rel} markdown body unexpectedly short")

    def test_adr014_privacy_guard_across_all_target_docs(self) -> None:
        """All 4 docs contain zero private IPs, personal paths, personal hostnames, or tokens."""
        all_violations: List[str] = []
        for doc_path in TARGET_DOCS:
            rel = doc_path.relative_to(REPO_ROOT).as_posix()
            text = doc_path.read_text(encoding="utf-8")
            all_violations.extend(scan_privacy_violations(text, label=rel))
        self.assertEqual(
            all_violations,
            [],
            "ADR-014 / PSL-INV-008 privacy guard violations found:\n" + "\n".join(all_violations),
        )

    def test_privacy_guard_detects_real_leaks_and_allows_generic_terms(self) -> None:
        """Privacy scanner flags real leaks and never false-positives on generic docs terminology."""
        must_flag = (
            "ssh node at 192.168.1.42",
            "tailscale ip 100.100.12.34",
            "lan box 10.0.0.15",
            "subnet 172.16.4.9",
            "repo at /home/alice/dev/app",
            "repo at /Users/bob/project",
            "run on steamdeck node",
            "ssh host bazzite",
            "workstation fedora",
            "ssh user@anchor.local",
            "ssh anchor",
            "deck@node-a",
            "box.ts.net",
            "Authorization: Bearer abcdef0123456789abcdef0123456789",
            "token: ghp_1234567890abcdefghij1234567890",
            "operator_token=0123456789abcdef0123456789abcdef",
        )
        for sample in must_flag:
            self.assertTrue(
                scan_privacy_violations(sample),
                f"Privacy scanner failed to flag leak sample: {sample!r}",
            )

        must_allow = (
            "Anchor-hosted shared Fleet Board (`board.db`) and local Anchor Gate 2 landing.",
            "Anchor Operator Ledger tracks `board_summary` and `sub_swarms`.",
            "Loopback Watchtower server: http://127.0.0.1:40624 and `broker.json` (`0600`).",
            "Use generic placeholders: `node-a`, `<host>`, `<cid>`, `/path/to/repo`, `~/.config/agyis/fleet.json`.",
            "Antigravity IDE v2.10.0, REA v6.9.0, `operator_token` in `0600` `broker.json`.",
            "Copyright (c) 2026 Arafat Zahan (@kuasha420) — Purrfect Software Limited (PSL-INV-008).",
        )
        for sample in must_allow:
            self.assertEqual(
                scan_privacy_violations(sample),
                [],
                f"Privacy scanner false-positived on generic text: {sample!r}",
            )


if __name__ == "__main__":
    unittest.main()

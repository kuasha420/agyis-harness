# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Contract tests for shared Wave 1 test helpers and fixtures."""

from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import pytest

from harness.discovery_py_imports import _is_python_test_path
from tests.helpers import (
    REPO_ROOT,
    build_gen_blob,
    build_step_ts_blob,
    commit_file,
    encode_varint,
    git_fast_import,
    git_run,
    init_git_repo,
    invoke_hook_main,
    make_repo,
    pb_ld,
    pb_string,
    pb_varint,
    pb_varint_field,
    require_node,
    run_cli,
)
from tests.helpers.fixtures import (
    cleanup_sqlite_tmpdir,
    fast_doctor_probes,
    symlink_or_skip,
)
from tests.re._fixtures import (
    build_elf64,
    build_pe32plus,
    isolate_registry,
    make_synthetic_pcap,
    rip_disp32,
)
from tests.telemetry._db_fixtures import (
    create_conversation_db,
    create_summaries_db,
    init_legacy_telemetry_db,
    seed_session,
    seed_tool_call,
)


pytestmark = pytest.mark.unit


@pytest.mark.unit
class TestSharedHelpers(unittest.TestCase):
    """Fast hermetic unit tests covering every W1 shared helper module."""

    def test_git_helpers_make_commit_and_fast_import(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = make_repo(root / "r1", remote_url="https://example.com/demo.git")
            sha = commit_file(repo, "sub/a.txt", "hello\n", "feat: add a", ts="2026-10-01T12:00:00Z")
            self.assertEqual(len(sha), 40)
            self.assertEqual(git_run(repo, "log", "-1", "--pretty=%s"), "feat: add a")

            repo2 = root / "r2"
            init_git_repo(repo2)
            git_fast_import(
                repo2,
                [
                    ("feat: initial", "2026-10-01T10:00:00Z", "v0.1.0", True),
                    ("fix: patch", "2026-10-02T10:00:00Z", "v0.1.1", False),
                ],
            )
            tags = git_run(repo2, "tag", "--sort=v:refname").splitlines()
            self.assertEqual(tags, ["v0.1.0", "v0.1.1"])
            self.assertEqual(git_run(repo2, "rev-list", "--count", "HEAD"), "2")

    def test_run_cli_in_process_captures_streams_and_exit_codes(self) -> None:
        def fake_main(argv=None):
            print(f"args={argv}")
            print("warn", file=sys.stderr)
            raise SystemExit(3)

        with tempfile.TemporaryDirectory() as tmp:
            res = run_cli(
                ["status", "--json"],
                cwd=tmp,
                env={"AGYIS_TEST_FLAG": "on"},
                main_fn=fake_main,
            )
            self.assertEqual(res.returncode, 3)
            self.assertIn("['status', '--json']", res.stdout)
            self.assertIn("warn", res.stderr)

        res_ok = run_cli(["--version"], main_fn=lambda argv: 0)
        self.assertEqual(res_ok.returncode, 0)

    def test_invoke_hook_main_json_and_buffer(self) -> None:
        def hook_fn() -> int:
            raw = sys.stdin.buffer.read().decode("utf-8")
            data = json.loads(raw)
            print(json.dumps({"decision": "allow", "tool": data["tool"]}))
            return 0

        res = invoke_hook_main(hook_fn, {"tool": "run_command"})
        self.assertEqual(res.returncode, 0)
        self.assertEqual(res.json_output, {"decision": "allow", "tool": "run_command"})

        def hook_err() -> None:
            print("blocked", file=sys.stderr)
            raise SystemExit(2)

        res2 = invoke_hook_main(hook_err, "{}")
        self.assertEqual(res2.returncode, 2)
        self.assertIn("blocked", res2.stderr)
        self.assertIsNone(res2.json_output)

    def test_require_node_hard_fails_when_missing(self) -> None:
        node_path = require_node()
        self.assertTrue(Path(node_path).exists())

        with patch("tests.helpers.fixtures.shutil.which", return_value=None):
            with self.assertRaises(AssertionError) as ctx:
                require_node()
            self.assertIn("Node.js", str(ctx.exception))

    def test_fast_doctor_probes_context_and_fs_helpers(self) -> None:
        import harness.runtime.doctor as doc_mod

        with fast_doctor_probes():
            self.assertEqual(doc_mod.check_architectural_fitness()["score"], 100.0)
            self.assertEqual(doc_mod.check_duplicate_agents()["status"], "OK")
            self.assertEqual(doc_mod.check_rea_tooling()["status"], "optional_missing")

        tmp = tempfile.TemporaryDirectory()
        target = Path(tmp.name) / "target.txt"
        target.write_text("ok", encoding="utf-8")
        link = Path(tmp.name) / "link.txt"
        symlink_or_skip(self, link, target)
        self.assertTrue(link.is_symlink())
        cleanup_sqlite_tmpdir(tmp)
        self.assertFalse(Path(tmp.name).exists())

    def test_protobuf_encoders(self) -> None:
        self.assertEqual(encode_varint(300), b"\xac\x02")
        self.assertEqual(pb_varint(1, 150), pb_varint_field(1, 150))
        self.assertEqual(pb_ld(2, b"hi"), b"\x12\x02hi")
        self.assertEqual(pb_string(2, "hi"), b"\x12\x02hi")
        blob = build_gen_blob(
            inp=100,
            cache=50,
            out=20,
            thought=10,
            tb_groups=((1, 40),),
            tb_total=180,
        )
        self.assertGreater(len(blob), 10)
        self.assertIn(b"gemini-4-hydrogen", blob)
        self.assertTrue(build_step_ts_blob(1_700_000_000).startswith(b"\x0a"))

    def test_mock_dom_js_deterministic_fake_timers(self) -> None:
        node = require_node()
        dom_path = REPO_ROOT / "tests" / "fixtures" / "mock_dom.js"
        script = f"""
const assert = require("node:assert/strict");
const {{ createMockDom }} = require({json.dumps(str(dom_path))});

(async () => {{
  const dom = createMockDom({{
    ids: ["app", "btn", "graph"],
    svgIds: ["graph"],
    search: "?token=abc",
    localStorageData: {{ k: "v" }},
  }});
  assert.equal(dom.doc.getElementById("app").id, "app");
  assert.equal(dom.localStorage.getItem("k"), "v");
  assert.throws(() => {{ dom.byId.graph.className = "boom"; }}, TypeError);

  const btn = dom.byId.btn;
  btn.classList.add("active");
  assert.equal(btn.classList.contains("active"), true);
  dom.byId.app.appendChild(btn);
  dom.doc.body.appendChild(dom.byId.app);
  assert.equal(dom.doc.querySelector(".active"), btn);

  let fired = [];
  dom.timers.setTimeout(() => fired.push("t50"), 50);
  dom.timers.setTimeout(() => {{
    fired.push("t10");
    dom.timers.setTimeout(() => fired.push("t25"), 15);
  }}, 10);
  const cancelled = dom.timers.setTimeout(() => fired.push("never"), 20);
  dom.timers.clearTimeout(cancelled);

  dom.advanceTimersByTime(30);
  assert.deepEqual(fired, ["t10", "t25"]);
  assert.equal(dom.timers.now(), 30);

  let ticks = 0;
  const iv = dom.timers.setInterval(() => {{ ticks += 1; }}, 10);
  dom.advanceTimersByTime(35);
  assert.equal(ticks, 3);
  dom.timers.clearInterval(iv);

  dom.flushTimers();
  assert.deepEqual(fired, ["t10", "t25", "t50"]);

  let micro = false;
  Promise.resolve().then(() => {{ micro = true; }});
  await dom.flushMicrotasks();
  assert.equal(micro, true);

  let observed = 0;
  const mo = new dom.win.MutationObserver(() => {{ observed += 1; }});
  mo.observe(dom.doc.documentElement, {{ attributes: true }});
  dom.observers[0].trigger();
  assert.equal(observed, 1);
  console.log("OK");
}})().catch((e) => {{ console.error(e); process.exit(1); }});
"""
        proc = subprocess.run([node, "-e", script], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, msg=f"stderr={proc.stderr}\nstdout={proc.stdout}")
        self.assertEqual(proc.stdout.strip(), "OK")

    def test_re_fixtures(self) -> None:
        reg_path = isolate_registry(self)
        self.assertEqual(reg_path.name, "agyis_dirtyrooms.json")
        elf = build_elf64(b"\xc3", b"hello\x00")
        self.assertTrue(elf.startswith(b"\x7fELF\x02\x01\x01"))
        pe = build_pe32plus(b"\xc3", b"world\x00")
        self.assertTrue(pe.startswith(b"MZ"))
        self.assertIn(b"PE\x00\x00", pe)
        pcap = make_synthetic_pcap([(1700000000, 0, 17, "10.0.0.1", "10.0.0.2", 1234, 5678, b"ping")])
        self.assertTrue(pcap.startswith(b"\xd4\xc3\xb2\xa1"))
        self.assertEqual(len(rip_disp32(0x401000, 7, 0x402000)), 4)

    def test_telemetry_db_fixtures(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "telemetry.db"
            conn = init_legacy_telemetry_db(db_path)
            try:
                seed_session(conn, "s-1", total_steps=4, tool_call_count=1)
                seed_tool_call(conn, "s-1", tool_name="read_file")
                row = conn.execute("SELECT COUNT(*) FROM tool_calls WHERE session_id = 's-1'").fetchone()
                self.assertEqual(row[0], 1)
            finally:
                conn.close()

            conv_db = create_conversation_db(
                root / "conv.db",
                gen_blobs=[build_gen_blob(inp=10, out=5)],
                step_epochs=[1_700_000_000],
            )
            with closing(sqlite3.connect(conv_db)) as c:
                self.assertEqual(c.execute("SELECT COUNT(*) FROM gen_metadata").fetchone()[0], 1)
                self.assertEqual(c.execute("SELECT COUNT(*) FROM steps").fetchone()[0], 1)

            sum_db = create_summaries_db(root, edges=[("child-1", "parent-1", "worker")])
            with closing(sqlite3.connect(sum_db)) as s:
                self.assertEqual(s.execute("SELECT COUNT(*) FROM conversation_summaries").fetchone()[0], 1)

    def test_discovery_ignores_helpers_and_private_fixtures(self) -> None:
        helper_paths = [
            "tests/helpers/__init__.py",
            "tests/helpers/git.py",
            "tests/helpers/cli.py",
            "tests/helpers/hooks.py",
            "tests/helpers/fixtures.py",
            "tests/helpers/protobuf.py",
            "tests/re/_fixtures.py",
            "tests/telemetry/_db_fixtures.py",
        ]
        for rel in helper_paths:
            self.assertFalse(_is_python_test_path(rel), f"{rel} must not be classified as a test file")
        self.assertTrue(_is_python_test_path("tests/utils/test_test_helpers.py"))

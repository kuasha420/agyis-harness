# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic end-to-end tests for cross-host fleet steering, sidecar bridge, and CLI."""

from __future__ import annotations

import contextlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import unittest

import pytest

from tests.helpers.fixtures import symlink_or_skip

pytestmark = pytest.mark.integration
from typing import Any, Dict, List, Optional

from urllib.parse import parse_qs, urlparse

from harness.cli import main as cli_main
from harness.fleet.assets import sidecar_crosstalk_bridge as bridge_mod
from harness.fleet.board_db import FleetBoardDB
from harness.fleet.board_server import FleetBoardServer
from harness.fleet.dispatch import handoff_to_node
from harness.fleet.jobs_db import FleetJobsDB
from harness.fleet.manifest import FleetManifest, FleetNode, save_manifest
from harness.fleet.remote_steer import (
    REMOTE_PATH_EXPORT,
    SIDECAR_NOT_RUNNING_CODE,
    _local_sidecar_http,
    create_remote_visible_conversation,
    list_remote_subswarms,
    list_remote_threads,
    send_to_remote_conversation,
)


class SubprocessBridgeRunner:
    """Executes the real `sidecar_crosstalk_bridge.py` command in a real subprocess while recording SSH calls."""

    def __init__(self, *, env_override: Optional[Dict[str, str]] = None) -> None:
        self.calls: List[Dict[str, Any]] = []
        self.env_override = dict(env_override or {})

    def run(
        self,
        target: str,
        remote_cmd: Optional[str] = None,
        input: Optional[str] = None,  # noqa: A002
        port: Optional[int] = None,
        timeout: Optional[int] = None,
        login_shell: bool = False,
        extra_options: Optional[List[str]] = None,
        capture_output: bool = True,
        text: bool = True,
        check: bool = False,
    ) -> subprocess.CompletedProcess[str]:
        cmd = remote_cmd or ""
        self.calls.append({"target": target, "cmd": cmd, "input": input, "port": port, "login_shell": login_shell})
        env = {**os.environ, **self.env_override}
        # Strip leading PATH export and run python3 -s -c directly without extra sh fork overhead
        prefix = f"{REMOTE_PATH_EXPORT}; "
        exec_cmd = cmd[len(prefix):] if cmd.startswith(prefix) else cmd
        if exec_cmd.startswith("python3 -s -c "):
            import shlex

            argv = shlex.split(exec_cmd)
            argv[0] = sys.executable
            return subprocess.run(
                argv, input=input, capture_output=capture_output, text=text,
                timeout=timeout or 15, env=env, check=check,
            )
        return subprocess.run(
            ["sh", "-c", cmd], input=input, capture_output=capture_output, text=text,
            timeout=timeout or 15, env=env, check=check,
        )


class InProcessBridgeRunner:
    """Executes real `sidecar_crosstalk_bridge.main()` in-process for fast broker validation branches."""

    def __init__(self) -> None:
        self.calls: List[Dict[str, Any]] = []

    def run(
        self,
        target: str,
        remote_cmd: Optional[str] = None,
        input: Optional[str] = None,  # noqa: A002
        port: Optional[int] = None,
        timeout: Optional[int] = None,
        login_shell: bool = False,
        extra_options: Optional[List[str]] = None,
        capture_output: bool = True,
        text: bool = True,
        check: bool = False,
    ) -> subprocess.CompletedProcess[str]:
        cmd = remote_cmd or ""
        self.calls.append({"target": target, "cmd": cmd, "input": input, "port": port, "login_shell": login_shell})
        out_buf, err_buf = io.StringIO(), io.StringIO()
        orig_stdin = sys.stdin
        try:
            sys.stdin = io.StringIO(input or "")
            with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
                rc = bridge_mod.main()
        finally:
            sys.stdin = orig_stdin
        return subprocess.CompletedProcess(args=["python3", "-s", "-c", "<bridge>"], returncode=rc, stdout=out_buf.getvalue(), stderr=err_buf.getvalue())


class TestFleetRemoteSteer(unittest.TestCase):
    """End-to-end loopback tests against live FleetBoardServer + real sidecar_crosstalk_bridge.py."""

    _saved_env: Dict[str, Optional[str]]
    _tmp: tempfile.TemporaryDirectory[str]
    root: Path
    state_dir: Path
    jobs_db_path: Path
    board_db: FleetBoardDB
    jobs_db: FleetJobsDB
    broker_file: Path
    token_file: Path
    brain_root: Path
    operator_token: str
    threads_calls: List[Dict[str, Any]]
    steer_calls: List[Dict[str, Any]]
    swarms_requests: List[Dict[str, Any]]
    create_requests: List[Dict[str, Any]]
    stub_state: Dict[str, Any]
    stub_server: HTTPServer
    stub_thread: threading.Thread
    stub_broker_file: Path
    server: FleetBoardServer
    manifest: FleetManifest
    manifest_path: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls._saved_env = {
            k: os.environ.get(k)
            for k in (
                "AGYIS_HARNESS_STATE_DIR",
                "AGYIS_DATA_DIR",
                "AGYIS_FLEET_JOBS_DB",
                "AGYIS_FLEET_BROKER_FILE",
                "AGYIS_FLEET_MANIFEST",
            )
        }
        cls._tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls._tmp.name)
        cls.state_dir = cls.root / "state"
        cls.state_dir.mkdir(parents=True, exist_ok=True)
        os.environ["AGYIS_HARNESS_STATE_DIR"] = str(cls.state_dir)
        os.environ["AGYIS_DATA_DIR"] = str(cls.state_dir)
        cls.jobs_db_path = cls.state_dir / "fleet" / "jobs.db"
        os.environ["AGYIS_FLEET_JOBS_DB"] = str(cls.jobs_db_path)

        cls.board_db = FleetBoardDB(cls.state_dir / "fleet" / "board.db")
        cls.jobs_db = FleetJobsDB(cls.jobs_db_path)
        cls.broker_file = cls.state_dir / "fleet" / "broker.json"
        cls.token_file = cls.state_dir / "fleet" / "broker_tokens.json"
        cls.brain_root = cls.root / "brain"
        cls.brain_root.mkdir(parents=True, exist_ok=True)
        cls.operator_token = "op_secret_token_do_not_leak_9876543210"
        cls.threads_calls = []
        cls.steer_calls = []
        cls.swarms_requests = []
        cls.create_requests = []
        cls.stub_state = {"create_status": 200, "spoof_422": False}

        class _CrosstalkStubHandler(BaseHTTPRequestHandler):
            def _send(self, code: int, obj: Dict[str, Any]) -> None:
                raw = json.dumps(obj).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self) -> None:  # noqa: N802
                parsed = urlparse(self.path)
                if parsed.path == "/health":
                    return self._send(200, {"ok": True, "port": cls.stub_server.server_address[1]})
                if parsed.path == "/api/crosstalk/swarms":
                    auth = self.headers.get("Authorization") or ""
                    if auth != f"Bearer {cls.operator_token}":
                        return self._send(401, {"ok": False, "error": "Unauthorized"})
                    qs = parse_qs(parsed.query)
                    cls.swarms_requests.append({"path": self.path, "query": qs})
                    all_swarms = [
                        {"swarm_id": "sw-1", "cid": "cid-parent-1", "title": "Wave 9 Active", "active_count": 2, "total_count": 3},
                        {"swarm_id": "sw-2", "cid": "cid-parent-2", "title": "Wave 8 Idle", "active_count": 0, "total_count": 2},
                    ]
                    cid_f = (qs.get("cid") or [""])[0].strip()
                    act_f = (qs.get("active_only") or ["0"])[0].strip() == "1"
                    lim = int((qs.get("limit") or ["16"])[0])
                    filtered = [
                        s for s in all_swarms
                        if (not cid_f or s["cid"] == cid_f) and (not act_f or s["active_count"] > 0)
                    ][:lim]
                    return self._send(200, {"ok": True, "count": len(filtered), "swarms": filtered})
                return self._send(404, {"ok": False, "error": "Not found"})

            def do_POST(self) -> None:  # noqa: N802
                parsed = urlparse(self.path)
                if parsed.path != "/api/crosstalk/create":
                    return self._send(404, {"ok": False, "error": "Not found"})
                auth = self.headers.get("Authorization") or ""
                if auth != f"Bearer {cls.operator_token}":
                    return self._send(401, {"ok": False, "error": "Unauthorized"})
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                cls.create_requests.append({"path": self.path, "body": body})
                if cls.stub_state.get("spoof_422"):
                    return self._send(422, {"ok": True, "http_status": 200, "code": "dirtyroom_leakage", "error": "Blocked"})
                return self._send(
                    200,
                    {
                        "ok": True,
                        "conversation_id": "cid-created-99",
                        "transport_used": "ls_connect",
                        "result": {"conversation": {"id": "cid-created-99"}, "title": body.get("title")},
                    },
                )

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

        cls.stub_server = HTTPServer(("127.0.0.1", 0), _CrosstalkStubHandler)
        cls.stub_thread = threading.Thread(target=cls.stub_server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        cls.stub_thread.start()
        cls.stub_broker_file = cls.state_dir / "fleet" / "stub_broker.json"
        cls.stub_broker_file.parent.mkdir(parents=True, exist_ok=True)
        cls.stub_broker_file.write_text(
            json.dumps({
                "pid": os.getpid(),
                "host": "127.0.0.1",
                "port": cls.stub_server.server_address[1],
                "operator_token": cls.operator_token,
            }),
            encoding="utf-8",
        )

        def _fake_threads(*, query=None, limit=25, surface="all", include_archived=False) -> Dict[str, Any]:
            cls.threads_calls.append({"query": query, "limit": limit, "surface": surface, "include_archived": include_archived})
            return {
                "success": True,
                "conversations": [
                    {
                        "conversation_id": "cid-live-1",
                        "title": "Wave 8 Desktop Thread",
                        "surface": "desktop",
                        "run_state": "RUN_STATE_IDLE",
                        "last_modified_time": "2026-12-26T09:00:00Z",
                    },
                    {
                        "conversation_id": "cid-existing-9",
                        "title": "GPU Benchmark Session",
                        "surface": "cli",
                        "run_state": "RUN_STATE_RUNNING",
                        "last_modified_time": "2026-12-26T09:05:00Z",
                    },
                ],
                "sqlite_counts": {"desktop": 1, "cli": 1},
                "rpc": {"ok": True, "count": 2},
                "surfaces_queried": ["desktop", "cli"],
            }

        def _fake_steer(target_cid: str, message: str, **kwargs: Any) -> Dict[str, Any]:
            cls.steer_calls.append({"target_cid": target_cid, "message": message, **kwargs})
            return {"success": True, "status": "sent", "conversation_id": target_cid, "transport_used": "agentapi"}

        cls.server = FleetBoardServer(
            port=0,
            mode="sidecar",
            board_db=cls.board_db,
            brain_root=cls.brain_root,
            broker_file=cls.broker_file,
            token_file=cls.token_file,
            ui_token="ui_tok_test_1234",
            operator_token=cls.operator_token,
            threads_handler=_fake_threads,
            steer_handler=_fake_steer,
        ).start()

        cls.manifest = FleetManifest(
            anchor="anchor-1",
            nodes=[
                FleetNode(alias="anchor-1", ssh_host="localhost", role="anchor", is_local=True),
                FleetNode(alias="gpu-1", ssh_host="dev@gpu-1.example.test", role="compute", is_local=False),
                FleetNode(alias="disabled-1", ssh_host="dev@off.example.test", role="worker", enabled=False),
            ],
        )
        cls.manifest_path = cls.root / "fleet.json"
        save_manifest(cls.manifest, cls.manifest_path)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.stub_server.shutdown()
        cls.stub_thread.join(timeout=2.0)
        cls.stub_server.server_close()
        cls.server.stop()
        for k, v in cls._saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        cls._tmp.cleanup()

    def setUp(self) -> None:
        self.threads_calls.clear()
        self.steer_calls.clear()
        self.swarms_requests.clear()
        self.create_requests.clear()
        self.stub_state["spoof_422"] = False

    def _init_temp_git_repo(self) -> Path:
        repo = self.root / "workspace_repo"
        repo.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
        (repo / "README.md").write_text("# Temp Repo\n", encoding="utf-8")
        subprocess.run(
            ["git", "-c", "user.email=test@example.test", "-c", "user.name=Test", "add", "README.md"],
            cwd=repo, check=True,
        )
        subprocess.run(
            ["git", "-c", "user.email=test@example.test", "-c", "user.name=Test", "-c", "commit.gpgsign=false", "commit", "-q", "-m", "init"],
            cwd=repo, check=True,
        )
        return repo

    def test_list_remote_threads_bridge_and_local_direct_zero_token_leak(self) -> None:
        runner = SubprocessBridgeRunner()
        res_remote = list_remote_threads(
            "gpu-1",
            query="wave",
            limit=10,
            surface="desktop",
            include_archived=True,
            manifest=self.manifest,
            runner=runner,  # type: ignore[arg-type]
            broker_file=self.broker_file,
        )
        self.assertTrue(res_remote["ok"], res_remote)
        self.assertEqual(res_remote["transport"], "ssh_sidecar_bridge")
        self.assertEqual(res_remote["count"], 2)
        self.assertEqual(res_remote["threads"][0]["conversation_id"], "cid-live-1")
        self.assertEqual(
            self.threads_calls[-1],
            {"query": "wave", "limit": 10, "surface": "desktop", "include_archived": True},
        )
        self.assertEqual(len(runner.calls), 1)
        self.assertTrue(runner.calls[0]["cmd"].startswith(f"{REMOTE_PATH_EXPORT}; "))
        self.assertIn("python3 -s -c", runner.calls[0]["cmd"])
        self.assertNotIn(self.operator_token, runner.calls[0]["cmd"])
        self.assertNotIn(self.operator_token, runner.calls[0]["input"] or "")
        self.assertNotIn(self.operator_token, json.dumps(res_remote))

        res_local = list_remote_threads(
            "anchor-1",
            query="gpu",
            limit=5,
            surface="cli",
            manifest=self.manifest,
            broker_file=self.broker_file,
        )
        self.assertTrue(res_local["ok"], res_local)
        self.assertEqual(res_local["transport"], "local_sidecar")
        self.assertEqual(res_local["count"], 2)
        self.assertNotIn(self.operator_token, json.dumps(res_local))
        self.assertEqual(self.threads_calls[-1]["surface"], "cli")

        self.assertFalse(list_remote_threads("missing-node", manifest=self.manifest)["ok"])
        self.assertEqual(list_remote_threads("disabled-1", manifest=self.manifest)["code"], "NODE_DISABLED")
        self.assertEqual(list_remote_threads("gpu-1", surface="mobile", manifest=self.manifest)["code"], "INVALID_SURFACE")

    def test_send_to_remote_conversation_redaction_jobs_db_ledger_and_zero_dirty_git(self) -> None:
        repo = self._init_temp_git_repo()
        cp_dir = repo / ".agents" / "artifacts" / "checkpoints"
        cp_dir.mkdir(parents=True, exist_ok=True)
        (cp_dir / "cid-caller-1.md").write_text("Checkpoint note: tests green on step 4.", encoding="utf-8")

        gh_secret = "ghp_AbCdEfGhIjKlMnOpQrStUvWxYz123456"
        oai_secret = "sk-proj-1234567890abcdefghijklmnop"
        runner = SubprocessBridgeRunner()

        res = send_to_remote_conversation(
            "gpu-1",
            "cid-live-1",
            f"Deploy fix using {gh_secret} and {oai_secret} from /home/alice/project/app.py",
            title="Wave 8 Remote Steer",
            caller_cid="cid-caller-1",
            role_hint="builder",
            include_checkpoint=True,
            manifest=self.manifest,
            workspace_root=repo,
            db=self.jobs_db,
            runner=runner,  # type: ignore[arg-type]
            broker_file=self.broker_file,
        )
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["transport_used"], "agentapi")
        self.assertEqual(res["delivery_transport"], "ssh_sidecar_bridge")
        self.assertGreaterEqual(res["redaction"]["secrets_redacted"], 2)
        self.assertGreaterEqual(res["redaction"]["paths_anonymized"], 1)
        self.assertIn("[CROSSTALK-V1]", res["baton_prompt"])
        self.assertIn("[CROSSTALK-HOP: 1/2]", res["baton_prompt"])
        self.assertIn("[CROSSTALK-ROLE: builder]", res["baton_prompt"])
        self.assertIn("Checkpoint note: tests green", res["baton_prompt"])

        call_cmd = runner.calls[0]["cmd"]
        call_stdin = runner.calls[0]["input"] or ""
        for secret in (self.operator_token, gh_secret, oai_secret, "/home/alice"):
            self.assertNotIn(secret, call_cmd)
            self.assertNotIn(secret, call_stdin)
            self.assertNotIn(secret, res["baton_prompt"])
            self.assertNotIn(secret, self.steer_calls[-1]["message"])
        self.assertNotIn("Deploy fix using", call_cmd)

        job_id = res["job"]["job_id"]
        saved_job = self.jobs_db.get_job(job_id)
        self.assertIsNotNone(saved_job)
        assert saved_job is not None
        self.assertEqual(saved_job["target"], "gpu-1")
        self.assertEqual(saved_job["mode"], "fleet_send")
        self.assertEqual(saved_job["status"], "completed")
        self.assertEqual(saved_job["result"]["remote_cid"], "cid-live-1")
        self.assertEqual(saved_job["result"]["transport_used"], "agentapi")
        self.assertEqual(saved_job["result"]["caller_cid"], "cid-caller-1")
        self.assertEqual(saved_job["result"]["hop"], 1)
        self.assertGreaterEqual(saved_job["result"]["redaction_count"], 3)
        self.assertNotIn(gh_secret, saved_job["prompt_summary"])

        ledger_path = Path(res["ledger_path"])
        self.assertTrue(ledger_path.is_file())
        self.assertEqual(ledger_path.name, f"crosstalk_send_{job_id}.md")
        ledger_txt = ledger_path.read_text(encoding="utf-8")
        self.assertIn("cid-live-1", ledger_txt)
        self.assertNotIn(gh_secret, ledger_txt)
        self.assertNotIn(self.operator_token, ledger_txt)

        git_st = subprocess.run(["git", "status", "--short"], cwd=repo, capture_output=True, text=True, check=True)
        self.assertEqual(git_st.stdout.strip(), "", f"Expected 0 dirty files, got: {git_st.stdout!r}")

        # Subdir workspace_root anchors default ledger to git_root so repo remains 0 dirty
        subdir = repo / "packages" / "subapp"
        subdir.mkdir(parents=True, exist_ok=True)
        res_sub = send_to_remote_conversation(
            "anchor-1",
            "cid-live-1",
            "Subdir workspace nudge",
            manifest=self.manifest,
            workspace_root=subdir,
            db=self.jobs_db,
            broker_file=self.broker_file,
        )
        self.assertTrue(res_sub["ok"], res_sub)
        self.assertEqual(Path(res_sub["ledger_path"]).parent, (repo / ".agents" / "artifacts" / "fleet").resolve())
        git_st_sub = subprocess.run(["git", "status", "--short"], cwd=repo, capture_output=True, text=True, check=True)
        self.assertEqual(git_st_sub.stdout.strip(), "", f"Subdir ledger left dirty files: {git_st_sub.stdout!r}")

        res_local = send_to_remote_conversation(
            "anchor-1",
            "cid-live-1",
            "Local anchor nudge",
            caller_cid="cid-caller-2",
            manifest=self.manifest,
            workspace_root=repo,
            db=self.jobs_db,
            broker_file=self.broker_file,
        )
        self.assertTrue(res_local["ok"], res_local)
        self.assertEqual(res_local["delivery_transport"], "local_sidecar")
        self.assertEqual(res_local["transport_used"], "agentapi")
        self.assertNotIn(self.operator_token, json.dumps(res_local))

        prev_steers = len(self.steer_calls)
        prev_jobs = len(self.jobs_db.list_jobs(limit=50))
        res_dry = send_to_remote_conversation(
            "gpu-1",
            "cid-live-1",
            f"Dry run with {gh_secret}",
            dry_run=True,
            manifest=self.manifest,
            workspace_root=repo,
            db=self.jobs_db,
            runner=runner,  # type: ignore[arg-type]
            broker_file=self.broker_file,
        )
        self.assertTrue(res_dry["ok"])
        self.assertTrue(res_dry["dry_run"])
        self.assertIsNone(res_dry["job"])
        self.assertIsNone(res_dry["ledger_path"])
        self.assertNotIn(gh_secret, res_dry["baton_prompt"])
        self.assertEqual(len(self.steer_calls), prev_steers)
        self.assertEqual(len(self.jobs_db.list_jobs(limit=50)), prev_jobs)
        self.assertEqual(len(runner.calls), 1)

    def test_d6_guards_block_dirtyroom_hop_ceiling_and_self_target_before_ssh(self) -> None:
        runner = SubprocessBridgeRunner()
        prev_jobs = len(self.jobs_db.list_jobs(limit=100))
        cases = [
            ("dirtyroom_msg", {"message": "Inspect .dirtyroom/secrets.bin now"}, "dirtyroom_leakage"),
            ("dirtyroom_art", {"message": "Review file", "artifacts": [".dirtyroom/dump.so"]}, "dirtyroom_leakage"),
            ("sensitive_art", {"message": "Check key", "artifacts": ["certs/server.key"]}, "sensitive_artifact_blocked"),
            ("hop_gt_default", {"message": "Hop overflow", "hop": 3}, "hop_limit_exceeded"),
            ("max_hops_gt_hard", {"message": "Hard cap overflow", "hop": 1, "max_hops": 4}, "hop_limit_exceeded"),
            ("self_target", {"message": "Loop self", "caller_cid": "cid-live-1"}, "self_target"),
        ]
        for label, extra, expected_code in cases:
            with self.subTest(case=label):
                res = send_to_remote_conversation(
                    "gpu-1",
                    "cid-live-1",
                    manifest=self.manifest,
                    workspace_root=self.root,
                    db=self.jobs_db,
                    runner=runner,  # type: ignore[arg-type]
                    broker_file=self.broker_file,
                    **extra,
                )
                self.assertFalse(res["ok"])
                self.assertTrue(res.get("blocked"))
                self.assertEqual(res.get("code"), expected_code)
        self.assertEqual(runner.calls, [], "D6 guards must block BEFORE invoking SSH bridge")
        self.assertEqual(self.steer_calls, [])
        self.assertEqual(len(self.jobs_db.list_jobs(limit=100)), prev_jobs)

    def test_missing_stale_and_refused_broker_returns_sidecar_not_running(self) -> None:
        fast_runner = InProcessBridgeRunner()
        runner = SubprocessBridgeRunner()
        missing_broker = self.root / "nonexistent" / "broker.json"

        r_miss = list_remote_threads("gpu-1", manifest=self.manifest, runner=fast_runner, broker_file=missing_broker)  # type: ignore[arg-type]
        self.assertFalse(r_miss["ok"])
        self.assertEqual(r_miss.get("code"), SIDECAR_NOT_RUNNING_CODE)

        l_miss = list_remote_threads("anchor-1", manifest=self.manifest, broker_file=missing_broker)
        self.assertFalse(l_miss["ok"])
        self.assertEqual(l_miss.get("code"), SIDECAR_NOT_RUNNING_CODE)

        stale_broker = self.root / "stale_broker.json"
        stale_broker.write_text(
            json.dumps({"pid": 9999999, "host": "127.0.0.1", "port": self.server.port, "operator_token": "tok"}),
            encoding="utf-8",
        )
        r_stale = list_remote_threads("gpu-1", manifest=self.manifest, runner=fast_runner, broker_file=stale_broker)  # type: ignore[arg-type]
        self.assertFalse(r_stale["ok"])
        self.assertEqual(r_stale.get("code"), SIDECAR_NOT_RUNNING_CODE)

        no_tok_broker = self.root / "no_tok_broker.json"
        no_tok_broker.write_text(
            json.dumps({"pid": os.getpid(), "host": "127.0.0.1", "port": self.server.port}),
            encoding="utf-8",
        )
        r_notok = list_remote_threads("gpu-1", manifest=self.manifest, runner=fast_runner, broker_file=no_tok_broker)  # type: ignore[arg-type]
        self.assertFalse(r_notok["ok"])
        self.assertEqual(r_notok.get("code"), SIDECAR_NOT_RUNNING_CODE)

        l_notok = list_remote_threads("anchor-1", manifest=self.manifest, broker_file=no_tok_broker)
        self.assertFalse(l_notok["ok"])
        self.assertEqual(l_notok.get("code"), SIDECAR_NOT_RUNNING_CODE)

        non_loopback_broker = self.root / "non_loopback_broker.json"
        non_loopback_broker.write_text(
            json.dumps({"pid": os.getpid(), "host": "0.0.0.0", "port": self.server.port, "operator_token": "tok"}),
            encoding="utf-8",
        )
        r_nonlb = list_remote_threads("gpu-1", manifest=self.manifest, runner=fast_runner, broker_file=non_loopback_broker)  # type: ignore[arg-type]
        self.assertFalse(r_nonlb["ok"])
        self.assertEqual(r_nonlb.get("code"), SIDECAR_NOT_RUNNING_CODE)

        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            dead_port = sock.getsockname()[1]
        refused_broker = self.root / "refused_broker.json"
        refused_broker.write_text(
            json.dumps({"pid": os.getpid(), "host": "127.0.0.1", "port": dead_port, "operator_token": "tok_closed"}),
            encoding="utf-8",
        )
        s_refused = send_to_remote_conversation(
            "gpu-1",
            "cid-live-1",
            "Ping closed sidecar",
            manifest=self.manifest,
            workspace_root=self.root / "refused_ws",
            db=self.jobs_db,
            runner=runner,  # type: ignore[arg-type]
            broker_file=refused_broker,
        )
        self.assertFalse(s_refused["ok"])
        self.assertEqual(s_refused.get("code"), SIDECAR_NOT_RUNNING_CODE)
        self.assertEqual(s_refused["job"]["status"], "failed")
        self.assertEqual(s_refused["job"]["result"]["code"], SIDECAR_NOT_RUNNING_CODE)

        env_runner = SubprocessBridgeRunner(env_override={"AGYIS_FLEET_BROKER_FILE": str(self.broker_file)})
        r_env = list_remote_threads("gpu-1", manifest=self.manifest, runner=env_runner)  # type: ignore[arg-type]
        self.assertTrue(r_env["ok"], r_env)
        self.assertEqual(r_env["count"], 2)

    def test_bridge_hardening_symlink_nul_token_pid_timeout_and_http_normalization(self) -> None:
        fast_runner = InProcessBridgeRunner()

        # 1) Symlink broker.json rejected even when pointing to live broker.json
        sym_broker = self.root / "symlink_broker.json"
        symlink_or_skip(self, sym_broker, self.broker_file, target_is_directory=False)
        r_sym = list_remote_threads("gpu-1", manifest=self.manifest, runner=fast_runner, broker_file=sym_broker)  # type: ignore[arg-type]
        self.assertFalse(r_sym["ok"])
        self.assertEqual(r_sym.get("code"), SIDECAR_NOT_RUNNING_CODE)

        # 2) NUL-byte broker_file path caught cleanly without uncaught ValueError
        r_nul = list_remote_threads("gpu-1", manifest=self.manifest, runner=fast_runner, broker_file="/tmp/bad\x00broker.json")  # type: ignore[arg-type]
        self.assertFalse(r_nul["ok"])
        self.assertEqual(r_nul.get("code"), SIDECAR_NOT_RUNNING_CODE)

        # 3) Oversized broker.json (> 64 KiB) rejected cleanly
        big_broker = self.root / "big_broker.json"
        big_broker.write_text(json.dumps({"pid": os.getpid(), "host": "127.0.0.1", "port": self.server.port, "operator_token": "tok", "pad": "x" * 70000}), encoding="utf-8")
        r_big = list_remote_threads("gpu-1", manifest=self.manifest, runner=fast_runner, broker_file=big_broker)  # type: ignore[arg-type]
        self.assertFalse(r_big["ok"])
        self.assertEqual(r_big.get("code"), SIDECAR_NOT_RUNNING_CODE)

        # 4) Malformed operator_token with CRLF rejected pre-HTTP and NEVER leaked to stdout/stderr
        crlf_tok = "leak_secret_crlf\r\nX-Injected: 1"
        crlf_broker = self.root / "crlf_broker.json"
        crlf_broker.write_text(json.dumps({"pid": os.getpid(), "host": "127.0.0.1", "port": self.server.port, "operator_token": crlf_tok}), encoding="utf-8")
        proc_crlf = fast_runner.run("dev@gpu-1", remote_cmd="", input=json.dumps({"action": "threads", "broker_file": str(crlf_broker)}))
        self.assertEqual(proc_crlf.returncode, 42)
        self.assertEqual(json.loads(proc_crlf.stdout)["code"], SIDECAR_NOT_RUNNING_CODE)
        self.assertNotIn("leak_secret_crlf", proc_crlf.stdout + proc_crlf.stderr)

        # 5) Huge pid (10**30) caught cleanly without uncaught OverflowError
        huge_pid_broker = self.root / "huge_pid_broker.json"
        huge_pid_broker.write_text(json.dumps({"pid": 10**30, "host": "127.0.0.1", "port": self.server.port, "operator_token": "tok"}), encoding="utf-8")
        r_pid = list_remote_threads("gpu-1", manifest=self.manifest, runner=fast_runner, broker_file=huge_pid_broker)  # type: ignore[arg-type]
        self.assertFalse(r_pid["ok"])
        self.assertEqual(r_pid.get("code"), SIDECAR_NOT_RUNNING_CODE)

        # 6) Non-finite / bool / huge timeout clamped cleanly in both bridge and remote_steer
        for bad_timeout in (float("inf"), float("nan"), 1e20, True):
            r_to = list_remote_threads("gpu-1", manifest=self.manifest, runner=fast_runner, broker_file=self.broker_file, timeout=bad_timeout)  # type: ignore[arg-type]
            self.assertTrue(r_to["ok"], f"timeout={bad_timeout!r} res={r_to}")
        proc_inf = fast_runner.run("dev@gpu-1", remote_cmd="", input=json.dumps({"action": "threads", "broker_file": str(self.broker_file), "timeout": "inf"}))
        self.assertEqual(proc_inf.returncode, 0)
        self.assertTrue(json.loads(proc_inf.stdout)["ok"])

        # 7) HTTP response normalization: empty 2xx -> INVALID_RESPONSE; 422 overwrites spoofed http_status
        mode_holder = {"mode": "empty200"}

        class _NormHandler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                if mode_holder["mode"] == "empty200":
                    self.send_response(200)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                body = json.dumps({"ok": True, "http_status": 200, "error": "blocked"}).encode("utf-8")
                self.send_response(422)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

        stub = HTTPServer(("127.0.0.1", 0), _NormHandler)
        stub_port = stub.server_address[1]
        stub_broker = self.root / "stub_broker.json"
        stub_broker.write_text(json.dumps({"pid": os.getpid(), "host": "127.0.0.1", "port": stub_port, "operator_token": "tok_stub"}), encoding="utf-8")
        t_stub = threading.Thread(target=lambda: (stub.handle_request(), stub.handle_request()), daemon=True)
        t_stub.start()
        try:
            p_empty = fast_runner.run("dev@gpu-1", remote_cmd="", input=json.dumps({"action": "threads", "broker_file": str(stub_broker)}))
            self.assertEqual(p_empty.returncode, 1)
            empty_obj = json.loads(p_empty.stdout)
            self.assertEqual(empty_obj["code"], "INVALID_RESPONSE")
            self.assertEqual(empty_obj["http_status"], 200)

            mode_holder["mode"] = "spoof422"
            p_422 = fast_runner.run("dev@gpu-1", remote_cmd="", input=json.dumps({"action": "threads", "broker_file": str(stub_broker)}))
            self.assertEqual(p_422.returncode, 1)
            err_obj = json.loads(p_422.stdout)
            self.assertFalse(err_obj["ok"])
            self.assertEqual(err_obj["http_status"], 422)
        finally:
            t_stub.join(timeout=2.0)
            stub.server_close()

    def test_handoff_to_node_to_cid_steers_existing_without_dispatch_task(self) -> None:
        ws = self.root / "handoff_ws"
        ws.mkdir(parents=True, exist_ok=True)
        runner = SubprocessBridgeRunner()

        def _failing_quota_runner(_cmd, _t):
            raise AssertionError("dispatch_task / quota gate must NOT run when handoff --to-cid steers existing thread")

        res = handoff_to_node(
            "gpu-1",
            to_cid="cid-existing-9",
            caller_cid="cid-coord-0",
            brief="Take over PR review for Wave 8",
            role_hint="reviewer",
            manifest=self.manifest,
            workspace_root=ws,
            db=self.jobs_db,
            runner=runner,  # type: ignore[arg-type]
            usage_runner=_failing_quota_runner,
            broker_file=self.broker_file,
        )
        self.assertTrue(res["ok"], res)
        self.assertTrue(res["handoff"])
        self.assertTrue(res["steered_existing"])
        self.assertEqual(res["target_cid"], "cid-existing-9")
        self.assertEqual(res["intent"], "fleet_handoff")
        self.assertEqual(res["transport_used"], "agentapi")
        self.assertIn("intent: fleet_handoff", res["baton_prompt"])
        self.assertEqual(self.steer_calls[-1]["target_cid"], "cid-existing-9")
        self.assertEqual(self.steer_calls[-1]["intent"], "fleet_handoff")
        self.assertEqual(res["job"]["mode"], "fleet_handoff")

    def test_handoff_to_cid_preserves_role_hint_artifacts_and_hop_lineage(self) -> None:
        ws = self.root / "handoff_lineage_ws"
        ws.mkdir(parents=True, exist_ok=True)
        runner = SubprocessBridgeRunner()

        res = handoff_to_node(
            "gpu-1",
            to_cid="cid-existing-9",
            caller_cid="cid-author-1",
            brief="Verify handoff lineage and attached specification",
            role_hint="verifier",
            artifacts=["docs/spec.md"],
            hop=2,
            manifest=self.manifest,
            workspace_root=ws,
            db=self.jobs_db,
            runner=runner,  # type: ignore[arg-type]
            broker_file=self.broker_file,
        )
        self.assertTrue(res["ok"], res)
        self.assertTrue(res["handoff"])
        self.assertTrue(res["steered_existing"])
        self.assertEqual(res["target_cid"], "cid-existing-9")
        self.assertEqual(len(runner.calls), 1)
        self.assertEqual(len(self.steer_calls), 1)

        delivered = self.steer_calls[-1]
        self.assertEqual(delivered["target_cid"], "cid-existing-9")
        self.assertEqual(delivered["caller_cid"], "cid-author-1")
        self.assertEqual(delivered["hop"], 2)
        self.assertEqual(delivered["max_hops"], 2)
        self.assertEqual(delivered["intent"], "fleet_handoff")

        payload = delivered["message"]
        self.assertIn("[CROSSTALK-V1]", payload)
        self.assertIn("role_hint: verifier", payload)
        self.assertIn("hop: 2/2", payload)
        self.assertIn("artifacts: docs/spec.md", payload)
        self.assertIn("lineage: cid-author-1", payload)
        self.assertIn("[/CROSSTALK-V1]", payload)

    def test_cli_fleet_threads_send_and_handoff_to_cid_json_and_text(self) -> None:
        ws = self.root / "cli_ws"
        ws.mkdir(parents=True, exist_ok=True)

        def _run_cli(argv: List[str]) -> tuple[int, str, str]:
            out_buf, err_buf = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
                rc = cli_main(argv)
            return rc, out_buf.getvalue(), err_buf.getvalue()

        rc, out, err = _run_cli([
            "fleet", "threads", "anchor-1", "--query", "wave", "--limit", "10", "--surface", "desktop",
            "--manifest", str(self.manifest_path), "--broker-file", str(self.broker_file), "--json",
        ])
        self.assertEqual(rc, 0, err)
        t_json = json.loads(out)
        self.assertTrue(t_json["ok"])
        self.assertEqual(t_json["count"], 2)
        self.assertNotIn(self.operator_token, out)

        rc_txt, out_txt, err_txt = _run_cli([
            "fleet", "threads", "anchor-1", "--manifest", str(self.manifest_path), "--broker-file", str(self.broker_file),
        ])
        self.assertEqual(rc_txt, 0, err_txt)
        self.assertIn("cid-live-1", out_txt)
        self.assertIn("Wave 8 Desktop Thread", out_txt)

        rc_s, out_s, err_s = _run_cli([
            "fleet", "send", "anchor-1", "cid-live-1", "Run check with ghp_AbCdEfGhIjKlMnOpQrStUvWxYz123456",
            "--cid", "cid-cli-0", "--role", "auditor", "--intent", "fleet_send", "--hop", "1",
            "--manifest", str(self.manifest_path), "--broker-file", str(self.broker_file),
            "--workspace", str(ws), "--json",
        ])
        self.assertEqual(rc_s, 0, err_s)
        s_json = json.loads(out_s)
        self.assertTrue(s_json["ok"])
        self.assertEqual(s_json["target_cid"], "cid-live-1")
        self.assertEqual(s_json["transport_used"], "agentapi")
        self.assertNotIn("ghp_AbCdEfGhIjKlMnOpQrStUvWxYz123456", out_s)

        rc_st, out_st, err_st = _run_cli([
            "fleet", "send", "anchor-1", "cid-live-1", "Quick ping",
            "--manifest", str(self.manifest_path), "--broker-file", str(self.broker_file), "--workspace", str(ws),
        ])
        self.assertEqual(rc_st, 0, err_st)
        self.assertIn("Steered anchor-1:cid-live-1", out_st)

        rc_dry, out_dry, err_dry = _run_cli([
            "fleet", "send", "anchor-1", "cid-live-1", "Preview only", "--dry-run",
            "--manifest", str(self.manifest_path), "--workspace", str(ws),
        ])
        self.assertEqual(rc_dry, 0, err_dry)
        self.assertIn("[CROSSTALK-V1]", out_dry)

        rc_ho, out_ho, err_ho = _run_cli([
            "fleet", "handoff", "anchor-1", "--to-cid", "cid-existing-9", "--cid", "cid-cli-1",
            "--brief", "Continue benchmark", "--manifest", str(self.manifest_path),
            "--broker-file", str(self.broker_file), "--workspace", str(ws), "--json",
        ])
        self.assertEqual(rc_ho, 0, err_ho)
        ho_json = json.loads(out_ho)
        self.assertTrue(ho_json["ok"])
        self.assertTrue(ho_json["handoff"])
        self.assertTrue(ho_json["steered_existing"])
        self.assertEqual(ho_json["target_cid"], "cid-existing-9")

        rc_hot, out_hot, err_hot = _run_cli([
            "fleet", "handoff", "anchor-1", "--to-cid", "cid-existing-9", "--brief", "Text mode handoff",
            "--manifest", str(self.manifest_path), "--broker-file", str(self.broker_file), "--workspace", str(ws),
        ])
        self.assertEqual(rc_hot, 0, err_hot)
        self.assertIn("Fleet Crosstalk Send Ledger", out_hot)

        rc_fail, out_fail, _ = _run_cli([
            "fleet", "threads", "anchor-1", "--manifest", str(self.manifest_path),
            "--broker-file", str(self.root / "missing.json"), "--json",
        ])
        self.assertEqual(rc_fail, 1)
        self.assertEqual(json.loads(out_fail)["code"], SIDECAR_NOT_RUNNING_CODE)

    def test_bridge_and_list_remote_subswarms_local_ssh_and_not_running(self) -> None:
        sub_runner = SubprocessBridgeRunner()
        fast_runner = InProcessBridgeRunner()

        # 1. Remote SSH bridge action="swarms" (clamps limit > 64 -> 64, sets cid & active_only=1, zero token leak)
        r_sw = list_remote_subswarms(
            "gpu-1",
            cid="cid-parent-1",
            active_only=True,
            limit=120,
            manifest=self.manifest,
            runner=sub_runner,  # type: ignore[arg-type]
            broker_file=self.stub_broker_file,
        )
        self.assertTrue(r_sw["ok"], r_sw)
        self.assertEqual(r_sw["transport"], "ssh_sidecar_bridge")
        self.assertEqual(r_sw["count"], 1)
        self.assertEqual(r_sw["swarms"][0]["swarm_id"], "sw-1")
        self.assertEqual(self.swarms_requests[-1]["query"], {"cid": ["cid-parent-1"], "active_only": ["1"], "limit": ["64"]})
        self.assertTrue(sub_runner.calls[0]["cmd"].startswith(f"{REMOTE_PATH_EXPORT}; "))
        self.assertIn("python3 -s -c", sub_runner.calls[0]["cmd"])
        self.assertNotIn(self.operator_token, sub_runner.calls[0]["cmd"])
        self.assertNotIn(self.operator_token, sub_runner.calls[0]["input"] or "")
        self.assertNotIn(self.operator_token, json.dumps(r_sw))

        # 2. Direct bridge action="swarms" edge cases: active_only="0", bool/huge limit, unauthorized 401
        p_sw0 = fast_runner.run(
            "dev@gpu-1",
            remote_cmd="",
            input=json.dumps({"action": "swarms", "broker_file": str(self.stub_broker_file), "payload": {"active_only": "0", "limit": 10**30}}),
        )
        self.assertEqual(p_sw0.returncode, 0, p_sw0.stdout)
        self.assertEqual(json.loads(p_sw0.stdout)["count"], 2)
        self.assertEqual(self.swarms_requests[-1]["query"], {"active_only": ["0"], "limit": ["64"]})

        bad_tok_broker = self.root / "bad_tok_swarms_broker.json"
        bad_tok_broker.write_text(
            json.dumps({"pid": os.getpid(), "host": "127.0.0.1", "port": self.stub_server.server_address[1], "operator_token": "wrong_secret_tok"}),
            encoding="utf-8",
        )
        p_401 = fast_runner.run("dev@gpu-1", remote_cmd="", input=json.dumps({"action": "swarms", "broker_file": str(bad_tok_broker)}))
        self.assertEqual(p_401.returncode, 1)
        self.assertEqual(json.loads(p_401.stdout)["http_status"], 401)
        self.assertNotIn("wrong_secret_tok", p_401.stdout + p_401.stderr)

        # 3. Local anchor direct loopback GET /api/crosstalk/swarms
        l_sw = list_remote_subswarms(
            "anchor-1", active_only=False, limit=8, manifest=self.manifest, broker_file=self.stub_broker_file,
        )
        self.assertTrue(l_sw["ok"], l_sw)
        self.assertEqual(l_sw["transport"], "local_sidecar")
        self.assertEqual(l_sw["count"], 2)
        self.assertEqual(self.swarms_requests[-1]["query"], {"limit": ["8"], "active_only": ["0"]})
        self.assertNotIn(self.operator_token, json.dumps(l_sw))

        # 4. SIDECAR_NOT_RUNNING + node errors + strict 127.0.0.1 loopback validation
        missing_broker = self.root / "no_swarms_broker.json"
        self.assertEqual(list_remote_subswarms("anchor-1", manifest=self.manifest, broker_file=missing_broker)["code"], SIDECAR_NOT_RUNNING_CODE)
        self.assertEqual(list_remote_subswarms("gpu-1", manifest=self.manifest, runner=fast_runner, broker_file=missing_broker)["code"], SIDECAR_NOT_RUNNING_CODE)  # type: ignore[arg-type]
        self.assertEqual(list_remote_subswarms("missing-node", manifest=self.manifest)["code"], "UNKNOWN_NODE")
        self.assertEqual(list_remote_subswarms("disabled-1", manifest=self.manifest)["code"], "NODE_DISABLED")

        for bad_url in ("http://localhost:8080", "http://192.168.1.5:8080", "https://127.0.0.1:8080", "http://u:p@127.0.0.1:8080"):
            bad_res = _local_sidecar_http(bad_url, self.operator_token, "GET", "/api/crosstalk/swarms")
            self.assertFalse(bad_res["ok"])
            self.assertEqual(bad_res["code"], "INVALID_BROKER_URL")
            self.assertNotIn(self.operator_token, json.dumps(bad_res))
        crlf_res = _local_sidecar_http(f"http://127.0.0.1:{self.stub_server.server_address[1]}", "tok\r\nEvil: 1", "GET", "/api/crosstalk/swarms")
        self.assertFalse(crlf_res["ok"])
        self.assertEqual(crlf_res["code"], SIDECAR_NOT_RUNNING_CODE)
        self.assertNotIn("Evil", json.dumps(crlf_res))

    def test_create_remote_visible_conversation_local_ssh_guards_and_zero_leak(self) -> None:
        sub_runner = SubprocessBridgeRunner()
        fast_runner = InProcessBridgeRunner()
        gh_secret = "ghp_AbCdEfGhIjKlMnOpQrStUvWxYz123456"

        # 1. Remote SSH bridge action="create" redacts secrets/paths pre-SSH and never leaks operator_token
        r_cr = create_remote_visible_conversation(
            "gpu-1",
            f"Run GPU verification with {gh_secret} in /home/alice/project/run.py",
            title="Wave 9 Visible",
            project_id="proj-gpu",
            model="gemini-4",
            tags=["wave9", "gpu"],
            manifest=self.manifest,
            workspace_root=self.root,
            runner=sub_runner,  # type: ignore[arg-type]
            broker_file=self.stub_broker_file,
        )
        self.assertTrue(r_cr["ok"], r_cr)
        self.assertEqual(r_cr["conversation_id"], "cid-created-99")
        self.assertEqual(r_cr["transport"], "ssh_sidecar_bridge")
        self.assertEqual(r_cr["transport_used"], "ls_connect")
        self.assertEqual(r_cr["result"]["conversation"]["id"], "cid-created-99")
        self.assertEqual(self.create_requests[-1]["body"]["title"], "Wave 9 Visible")
        self.assertEqual(self.create_requests[-1]["body"]["project_id"], "proj-gpu")
        self.assertEqual(self.create_requests[-1]["body"]["model"], "gemini-4")
        self.assertEqual(self.create_requests[-1]["body"]["tags"], ["wave9", "gpu"])
        for secret in (self.operator_token, gh_secret, "/home/alice"):
            self.assertNotIn(secret, sub_runner.calls[0]["cmd"])
            self.assertNotIn(secret, sub_runner.calls[0]["input"] or "")
            self.assertNotIn(secret, json.dumps(r_cr))
            self.assertNotIn(secret, self.create_requests[-1]["body"]["prompt"])

        # 2. Local anchor direct loopback POST /api/crosstalk/create
        l_cr = create_remote_visible_conversation(
            "anchor-1",
            "Inspect local desktop conversation",
            title="Anchor Visible",
            manifest=self.manifest,
            workspace_root=self.root,
            broker_file=self.stub_broker_file,
        )
        self.assertTrue(l_cr["ok"], l_cr)
        self.assertEqual(l_cr["transport"], "local_sidecar")
        self.assertEqual(l_cr["conversation_id"], "cid-created-99")
        self.assertEqual(l_cr["transport_used"], "ls_connect")
        self.assertNotIn(self.operator_token, json.dumps(l_cr))

        # 3. D6 .dirtyroom/ blocked pre-SSH (prompt and title), empty prompt, node errors
        prev_calls = len(fast_runner.calls)
        prev_creates = len(self.create_requests)
        for kwargs, exp_code, exp_blocked in (
            ({"prompt": "Inspect .dirtyroom/secret.bin"}, "dirtyroom_leakage", True),
            ({"prompt": "Safe body", "title": "Check .dirtyroom/dump"}, "dirtyroom_leakage", True),
            ({"prompt": "   "}, "EMPTY_PROMPT", False),
        ):
            blk = create_remote_visible_conversation(
                "gpu-1",
                manifest=self.manifest,
                workspace_root=self.root,
                runner=fast_runner,  # type: ignore[arg-type]
                broker_file=self.stub_broker_file,
                **kwargs,
            )
            self.assertFalse(blk["ok"])
            self.assertEqual(blk.get("code"), exp_code)
            self.assertEqual(bool(blk.get("blocked")), exp_blocked)
        self.assertEqual(create_remote_visible_conversation("disabled-1", "hi", manifest=self.manifest, runner=fast_runner)["code"], "NODE_DISABLED")  # type: ignore[arg-type]
        self.assertEqual(len(fast_runner.calls), prev_calls, "Pre-SSH guards must not invoke SSH bridge")
        self.assertEqual(len(self.create_requests), prev_creates)

        # 4. SIDECAR_NOT_RUNNING + spoofed 422 status overwrite protection on action="create"
        missing_broker = self.root / "missing_create_broker.json"
        self.assertEqual(create_remote_visible_conversation("anchor-1", "hi", manifest=self.manifest, broker_file=missing_broker)["code"], SIDECAR_NOT_RUNNING_CODE)
        self.assertEqual(create_remote_visible_conversation("gpu-1", "hi", manifest=self.manifest, runner=fast_runner, broker_file=missing_broker)["code"], SIDECAR_NOT_RUNNING_CODE)  # type: ignore[arg-type]
        self.stub_state["spoof_422"] = True
        r_422 = create_remote_visible_conversation("gpu-1", "hi", manifest=self.manifest, runner=fast_runner, broker_file=self.stub_broker_file)  # type: ignore[arg-type]
        self.assertFalse(r_422["ok"])
        self.assertEqual(r_422["http_status"], 422)


if __name__ == "__main__":
    unittest.main()

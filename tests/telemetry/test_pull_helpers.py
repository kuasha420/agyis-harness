# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic unit tests for harness.telemetry.sync.pull_helpers using a local loopback HTTPServer.
"""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import socket
import threading
import unittest
from unittest.mock import patch
import urllib.error

import pytest

from harness.telemetry.sync.pull_helpers import (
    advance_pull_cursor,
    build_dry_run_summary,
    build_pull_query_params,
    fetch_pull_page,
)

pytestmark = pytest.mark.integration


class _LoopbackPullServer:
    """Minimal hermetic loopback HTTP server returning scripted responses."""

    def __init__(self, routes: dict[str, list[tuple[int, dict]]]) -> None:
        self.routes = {k: list(v) for k, v in routes.items()}
        self.requests: list[str] = []
        outer = self

        class _Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                path = self.path.split("?", 1)[0]
                outer.requests.append(self.path)
                queue = outer.routes.get(path, [(404, {"error": "not found"})])
                status, payload = queue.pop(0) if len(queue) > 1 else queue[0]
                raw = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, format: str, *args: object) -> None:
                return

        self._server = HTTPServer(("127.0.0.1", 0), _Handler)
        self.base_url = f"http://127.0.0.1:{self._server.server_port}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def __enter__(self) -> "_LoopbackPullServer":
        self._thread.start()
        return self

    def __exit__(self, *args: object) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2.0)


class TestPullHelpers(unittest.TestCase):
    def test_fetch_pull_page_primary_and_delta_fallback(self) -> None:
        with _LoopbackPullServer({
            "/api/v1/sync/pull": [(200, {"sessions": [{"id": "s1"}], "next_seq": 2})],
        }) as srv:
            data = fetch_pull_page(srv.base_url, "limit=10", {"Accept": "application/json"}, 0.0)
            self.assertEqual(data["sessions"], [{"id": "s1"}])
            self.assertEqual(data["next_seq"], 2)

        with _LoopbackPullServer({
            "/api/v1/sync/pull": [(404, {"error": "missing"})],
            "/api/v1/telemetry/delta": [(200, {"sessions": [{"id": "s2"}]})],
        }) as srv:
            data = fetch_pull_page(srv.base_url, "limit=5", {}, 0.0)
            self.assertEqual(data["sessions"], [{"id": "s2"}])
            self.assertEqual(len(srv.requests), 2)

    def test_fetch_pull_page_4xx_no_retry_and_5xx_retry_with_backoff(self) -> None:
        with _LoopbackPullServer({
            "/api/v1/sync/pull": [(400, {"error": "bad request"})],
        }) as srv:
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                fetch_pull_page(srv.base_url, "limit=10", {}, 0.05)
            self.assertEqual(ctx.exception.code, 400)
            ctx.exception.close()
            self.assertEqual(len(srv.requests), 1)

        with _LoopbackPullServer({
            "/api/v1/sync/pull": [
                (503, {"error": "busy"}),
                (200, {"sessions": [], "ok": True}),
            ],
        }) as srv:
            recorded_sleeps: list[float] = []
            with patch("harness.telemetry.sync.pull_helpers.time.sleep", side_effect=recorded_sleeps.append):
                data = fetch_pull_page(srv.base_url, "limit=10", {}, 0.05)
            self.assertTrue(data["ok"])
            self.assertEqual(len(srv.requests), 2)
            self.assertEqual(recorded_sleeps, [0.05])

        with _LoopbackPullServer({
            "/api/v1/sync/pull": [(500, {"error": "internal"})],
        }) as srv:
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                fetch_pull_page(srv.base_url, "limit=10", {}, 0.0)
            self.assertEqual(ctx.exception.code, 500)
            ctx.exception.close()
            self.assertEqual(len(srv.requests), 1)

        with _LoopbackPullServer({
            "/api/v1/sync/pull": [(503, {"error": "down"})],
        }) as srv:
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                fetch_pull_page(srv.base_url, "limit=10", {}, 0.0)
            self.assertEqual(ctx.exception.code, 503)
            ctx.exception.close()
            self.assertEqual(len(srv.requests), 3)

        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            closed_port = sock.getsockname()[1]
        url_sleeps: list[float] = []
        with patch("harness.telemetry.sync.pull_helpers.time.sleep", side_effect=url_sleeps.append):
            with self.assertRaises(urllib.error.URLError):
                fetch_pull_page(f"http://127.0.0.1:{closed_port}", "limit=10", {}, 0.03)
        self.assertEqual(url_sleeps, [0.03, 0.03])

    def test_build_pull_query_params_after_seq_and_fallbacks(self) -> None:
        qs_after_seq = build_pull_query_params(
            limit=50,
            since="2026-01-01",
            after_seq=42,
            cursor=None,
            offset=10,
            started_with_after_seq=True,
            all_devs=False,
            include_self=False,
            developer=None,
            machine=None,
        )
        self.assertEqual(qs_after_seq, "limit=50&after_seq=42&offset=0")

        qs_started_none = build_pull_query_params(
            limit=50,
            since="2026-01-01",
            after_seq=None,
            cursor=None,
            offset=10,
            started_with_after_seq=True,
            all_devs=False,
            include_self=False,
            developer=None,
            machine=None,
        )
        self.assertEqual(qs_started_none, "limit=50&since=2026-01-01&offset=10")

        qs_not_started = build_pull_query_params(
            limit=50,
            since="2026-01-01",
            after_seq=42,
            cursor="cur_1",
            offset=10,
            started_with_after_seq=False,
            all_devs=True,
            include_self=True,
            developer="alice",
            machine="box1",
        )
        self.assertEqual(
            qs_not_started,
            "limit=50&cursor=cur_1&offset=0&all_developers=true&include_self=true&developer=alice&machine=box1",
        )

    def test_build_dry_run_summary(self) -> None:
        with _LoopbackPullServer({
            "/api/v1/sync/pull": [(200, {"total_matching": 7, "sessions": [{"id": "s1"}]})],
        }) as srv:
            summary = build_dry_run_summary(
                endpoint_clean=srv.base_url,
                headers={},
                eff_backoff=0.0,
                since="2026-01-01",
                after_seq=0,
                scope_key="all",
                all_devs=False,
                include_self=False,
                developer=None,
                machine=None,
            )
            self.assertIn("after_seq=0", srv.requests[0])
            self.assertEqual(summary["status"], "dry_run")
            self.assertEqual(summary["sessions_pulled"], 7)
            self.assertEqual(summary["sessions_to_pull"], 7)
            self.assertIs(summary["dry_run"], True)
            self.assertEqual(summary["since"], "2026-01-01")
            self.assertEqual(summary["scope_key"], "all")

        with _LoopbackPullServer({
            "/api/v1/sync/pull": [(200, {"sessions": [{"id": "s1"}, {"id": "s2"}]})],
        }) as srv:
            summary_neg = build_dry_run_summary(
                endpoint_clean=srv.base_url,
                headers={},
                eff_backoff=0.0,
                since="2026-01-01",
                after_seq=-1,
                scope_key="self",
                all_devs=False,
                include_self=False,
                developer=None,
                machine=None,
            )
            self.assertIn("since=2026-01-01", srv.requests[0])
            self.assertNotIn("after_seq=", srv.requests[0])
            self.assertEqual(summary_neg["sessions_pulled"], 2)

    def test_advance_pull_cursor(self) -> None:
        self.assertEqual(
            advance_pull_cursor({"next_after_seq": 20}, True, 10, None, 0, 15, 5, 50),
            (True, 20, None, 0),
        )
        self.assertEqual(
            advance_pull_cursor({"next_after_seq": 5}, True, 10, None, 0, 5, 5, 50),
            (False, 10, None, 0),
        )
        self.assertEqual(
            advance_pull_cursor({"next_cursor": "c2"}, False, None, "c1", 0, 0, 5, 50),
            (True, None, "c2", 0),
        )
        self.assertEqual(
            advance_pull_cursor({}, False, None, None, 10, 0, 50, 50),
            (True, None, None, 60),
        )
        self.assertEqual(
            advance_pull_cursor({}, False, None, None, 10, 0, 3, 50),
            (False, None, None, 10),
        )


if __name__ == "__main__":
    unittest.main()

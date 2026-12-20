# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Google Antigravity Watchtower GUI & MCP App CLI Controller.

Launches either:
- The standalone localhost HTTP Trajectory Playback server (default / ``--server``, port 40624), or
- The zero-dependency stdio MCP App server (``--mcp``, ``ui://agyis/hud.html``).

Legacy Electron Chromium DevTools Protocol (CDP) DOM injection was removed in v2.1.0.
"""

from __future__ import annotations

import argparse
import json

from harness.utils import theme


def _run_gui_server_mode(args: argparse.Namespace) -> int:
    """Starts the standalone localhost Trajectory Playback HTTP API server."""
    from harness.gui.server import (
        DEFAULT_HOST,
        DEFAULT_TRAJECTORY_PORT,
        TrajectoryRequestHandler,
        TrajectoryServer,
    )

    raw_port = getattr(args, "server_port", None)
    server_port = DEFAULT_TRAJECTORY_PORT if raw_port is None else int(raw_port)
    server = TrajectoryServer((DEFAULT_HOST, server_port), RequestHandlerClass=TrajectoryRequestHandler)
    if not getattr(args, "json", False):
        print(
            theme.badge(
                "PASS",
                f"Trajectory API server (offline/headless playback) listening on http://{DEFAULT_HOST}:{server_port}",
            )
        )
    else:
        print(
            json.dumps(
                {
                    "status": "running",
                    "host": DEFAULT_HOST,
                    "port": server_port,
                    "mode": "offline_playback",
                }
            )
        )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


def cmd_gui(args: argparse.Namespace) -> int:
    """Primary handler for 'agyis gui' subcommand (standalone :40624 server or stdio MCP App)."""
    if getattr(args, "mcp", False):
        from harness.gui.mcp_app import run_mcp_app_server

        return run_mcp_app_server(
            brain_dir=getattr(args, "brain_dir", None),
            dev_html_path=getattr(args, "mcp_dev_html", None),
        )

    # Default and --server both launch the standalone localhost :40624 Trajectory Playback server
    return _run_gui_server_mode(args)

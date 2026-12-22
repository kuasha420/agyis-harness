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
import sys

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


def _run_watchtower_service_mode(args: argparse.Namespace, action: str) -> int:
    """Delegate opt-in agyis-watchtower.service management to harness.gui.systemd."""
    from harness.gui.systemd import (
        DEFAULT_WATCHTOWER_PORT,
        format_watchtower_service_report,
        manage_watchtower_service,
    )

    raw_port = getattr(args, "server_port", None)
    port = DEFAULT_WATCHTOWER_PORT if raw_port is None else int(raw_port)
    res = manage_watchtower_service(action, port=port)
    if getattr(args, "json", False):
        print(json.dumps(res, indent=2))
    else:
        stream = sys.stdout if res.get("success") else sys.stderr
        print(format_watchtower_service_report(res), file=stream)
    return 0 if res.get("success") else int(res.get("exit_code", 1))


def _run_watchtower_json_snapshot(args: argparse.Namespace) -> int:
    """Emit a live watchtower.v2 JSON snapshot without blocking."""
    from harness.watchtower.engine import get_default_engine

    engine = get_default_engine(brain_dir=getattr(args, "brain_dir", None))
    state = engine.get_state(force_slow=True)
    print(json.dumps(state, indent=2))
    return 0


def _run_watchtower_gemma_brief(args: argparse.Namespace) -> int:
    """Generate and persist a $0-cost personalized Watchtower fleet brief."""
    from harness.watchtower.engine import get_default_engine
    from harness.watchtower.local_intel import generate_personalized_fleet_brief

    engine = get_default_engine(brain_dir=getattr(args, "brain_dir", None))
    state = engine.get_state(force_slow=True)
    prefer_backend = str(getattr(args, "backend", None) or "auto").strip().lower()
    model_override = getattr(args, "model", None)
    brief = generate_personalized_fleet_brief(
        state,
        prefer_backend=prefer_backend,
        model=str(model_override).strip() if model_override else None,
    )
    if getattr(args, "json", False):
        print(json.dumps(brief, indent=2))
        return 0

    backend = str(brief.get("backend") or "heuristic")
    model = str(brief.get("model") or "heuristic-v2")
    print(
        theme.banner(
            "Watchtower Personalized Fleet Brief",
            subtitle=f"Backend: {backend} ({model}) · Cost: $0.00 · Tick #{brief.get('tick', 1)}",
            badge_label=backend.upper(),
            status="PASS",
        )
    )
    print(f"• Verdict  : {brief.get('verdict', '')}")
    print(f"• Focus    : {brief.get('focus', '')}")
    if brief.get("operator_coaching"):
        print(f"• Coaching : {brief['operator_coaching']}")
    if brief.get("privacy_notice"):
        print(f"• Privacy  : {brief['privacy_notice']}")
    recs = brief.get("recommendations") or []
    if recs:
        print("• Actions  :")
        for rec in recs[:3]:
            tag = " [AUTO-HEAL]" if rec.get("auto_heal_eligible") else ""
            print(f"  - [{str(rec.get('priority') or 'p1').upper()}] {rec.get('action', '')}{tag}")
    print(theme.rule("━"))
    return 0


def cmd_gui(args: argparse.Namespace) -> int:
    """Primary handler for 'agyis gui' subcommand (standalone :40624 server, Watchtower, or stdio MCP App)."""
    wt_service_action = getattr(args, "watchtower_service", None)
    if wt_service_action:
        return _run_watchtower_service_mode(args, str(wt_service_action))

    if getattr(args, "gemma_brief", False):
        return _run_watchtower_gemma_brief(args)

    if getattr(args, "watchtower", False) and getattr(args, "json", False) and not getattr(args, "server", False):
        return _run_watchtower_json_snapshot(args)

    if getattr(args, "mcp", False):
        from harness.gui.mcp_app import run_mcp_app_server

        return run_mcp_app_server(
            brain_dir=getattr(args, "brain_dir", None),
            dev_html_path=getattr(args, "mcp_dev_html", None),
        )

    # Default, --server, and --watchtower (non-JSON) launch the standalone localhost :40624 server
    return _run_gui_server_mode(args)

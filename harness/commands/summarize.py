# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Ranged Streaming Checkpoint Summarizer CLI Command (`agyis summarize`, WS1).

Summarizes Antigravity conversation checkpoints and step ranges from SQLite,
`.pb`, or `transcript.jsonl` (with selective `transcript_full.jsonl` hydration),
adapting output cleanly between Desktop (`<agent-embed>` + `conversation://` pills)
and headless CLI (plain-Unicode + `agy --conversation <id>` hints).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any, Dict, Optional

from harness.trajectory.checkpoint_summarizer import (
    DEFAULT_MAX_CHARS,
    build_summarize_view_data,
    render_summarize_cli,
    summarize_conversation,
)
from harness.utils import theme
from harness.utils.context import get_active_workspace
from harness.utils.state import atomic_write_text
from harness.ux import is_desktop_surface, render_crosstalk_widget, render_pill_strip


def _emit_error(message: str, *, is_json: bool, status: str = "error", **extra: Any) -> int:
    """Emit a structured JSON or themed stderr error and return exit code 1."""
    if is_json:
        payload: Dict[str, Any] = {"success": False, "status": status, "error": message}
        payload.update(extra)
        print(json.dumps(payload, indent=2))
    else:
        sys.stderr.write(theme.badge("FAIL", f"Error: {message}", stream=sys.stderr) + "\n")
    return 1


def _resolve_ui_surface(explicit: Optional[str] = None) -> str:
    """Resolve effective UX surface string ('desktop' or 'cli')."""
    if explicit and explicit.strip().lower() != "auto":
        return "desktop" if is_desktop_surface(explicit) else "cli"
    return "desktop" if is_desktop_surface(None) else "cli"


def cmd_summarize(args: argparse.Namespace) -> int:
    """Handle `agyis summarize` across ranged checkpoints, surfaces, widgets, and JSON."""
    is_json = bool(getattr(args, "json", False))
    raw_surface = str(getattr(args, "surface", "auto") or "auto").strip().lower()
    try:
        ui_surface = _resolve_ui_surface(raw_surface)
    except ValueError as exc:
        return _emit_error(str(exc), is_json=is_json, status="invalid_surface")

    cid = getattr(args, "cid", None) or getattr(args, "conversation_id", None)
    step_range = getattr(args, "range", None)
    checkpoint = getattr(args, "checkpoint", None)
    fmt = str(getattr(args, "format", "summary") or "summary").strip().lower()
    try:
        max_chars = int(getattr(args, "max_chars", DEFAULT_MAX_CHARS) or DEFAULT_MAX_CHARS)
    except (TypeError, ValueError):
        return _emit_error("Invalid --max-chars value.", is_json=is_json, status="invalid_args")

    ws_arg = getattr(args, "workspace", None)
    ws = Path(ws_arg).expanduser().resolve() if ws_arg else get_active_workspace()
    cfg_arg = getattr(args, "config_dir", None)
    cfg = Path(cfg_arg).expanduser().resolve() if cfg_arg else None
    db_arg = getattr(args, "db_dir", None)
    db_dir = Path(db_arg).expanduser().resolve() if db_arg else None
    brain_arg = getattr(args, "brain_dir", None)
    brain_dir = Path(brain_arg).expanduser().resolve() if brain_arg else None
    app_roots = getattr(args, "app_data_roots", None)

    redact = bool(getattr(args, "redact", False))
    strict_redact = bool(getattr(args, "strict", False))

    res = summarize_conversation(
        cid,
        step_range=step_range,
        checkpoint=checkpoint,
        fmt=fmt,
        max_chars=max_chars,
        redact=redact,
        strict_redact=strict_redact,
        workspace_root=ws,
        app_data_roots=app_roots,
        config_dir=cfg,
        db_dir=db_dir,
        brain_dir=brain_dir,
    )
    if not res.get("success"):
        return _emit_error(
            str(res.get("error") or "Failed to summarize conversation."),
            is_json=is_json,
            status=str(res.get("status") or "error"),
            conversation_id=res.get("conversation_id"),
        )

    widget_flag = bool(getattr(args, "widget", False))
    cli_output = render_summarize_cli(res, surface=ui_surface)

    if widget_flag:
        artifact_dir_arg = getattr(args, "artifact_dir", None)
        write_flag = bool(getattr(args, "write", False))
        eff_artifact_dir: Optional[Path] = None
        if artifact_dir_arg is not None and str(artifact_dir_arg).strip():
            eff_artifact_dir = Path(artifact_dir_arg).expanduser().resolve()
        elif write_flag:
            eff_artifact_dir = ws / ".agents" / "artifacts"

        view_data = build_summarize_view_data(res, surface=ui_surface)
        rendered = render_crosstalk_widget(
            view_data,
            mode="constellation",
            artifact_dir=eff_artifact_dir,
            surface=ui_surface,
        )
        rendered["fallback_markdown"] = cli_output

        written_path: Optional[str] = None
        if eff_artifact_dir is not None:
            eff_artifact_dir.mkdir(parents=True, exist_ok=True)
            out_path = eff_artifact_dir / rendered["suggested_filename"]
            atomic_write_text(out_path, rendered["html"])
            written_path = str(out_path)

        if is_json:
            payload = {
                **res,
                "detected_surface": ui_surface,
                "written_path": written_path,
                "widget": rendered,
            }
            print(json.dumps(payload, indent=2))
            return 0

        if rendered["is_desktop"]:
            print(rendered["embed_hint"])
            links = rendered.get("json_payload", {}).get("links") or []
            strip = render_pill_strip(item.get("markdown", "") for item in links[:4])
            if strip:
                print(strip)
            print(res["summary_text"])
            if written_path:
                print(f"Widget HTML: {written_path}")
        else:
            print(cli_output)
        return 0

    if is_json:
        print(json.dumps({**res, "detected_surface": ui_surface}, indent=2))
        return 0

    print(cli_output)
    return 0


summarize_command = cmd_summarize

__all__ = ["cmd_summarize", "summarize_command"]

# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Pure-stdlib <4 KiB secret-scrubbed Mission Briefing builder for Regent Governor (ADR-037)."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
from typing import Any, List, Optional, Tuple

from harness.telemetry.redaction import anonymize_paths, strip_secrets

DEFAULT_MAX_BRIEFING_BYTES = 4096
_EXCERPT_LIMIT_CHARS = 900
_BOARD_TAIL_LIMIT = 5
_BOARD_MSG_LIMIT_CHARS = 260


def _scrub(text: str, workspace_root: Path) -> str:
    """Strips secrets and anonymizes workspace/home paths."""
    return anonymize_paths(strip_secrets(text), workspace_root=workspace_root)


def _read_text_safe(path: Path, max_read_bytes: int = 131_072) -> str:
    """Reads up to max_read_bytes of UTF-8 text from a file, failing open on errors."""
    try:
        if not path.is_file():
            return ""
        with path.open("rb") as fh:
            raw = fh.read(max_read_bytes)
        return raw.decode("utf-8", errors="replace")
    except OSError:
        return ""


def _read_tail_lines(path: Path, limit: int = _BOARD_TAIL_LIMIT, max_read_bytes: int = 65_536) -> List[str]:
    """Reads the last `limit` non-empty lines from a JSONL file."""
    try:
        if not path.is_file():
            return []
        with path.open("rb") as fh:
            fh.seek(0, 2)
            size = fh.tell()
            fh.seek(max(0, size - max_read_bytes), 0)
            chunk = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return []
    lines = [ln.strip() for ln in chunk.splitlines() if ln.strip()]
    return lines[-limit:] if limit > 0 else []


def _git_summary(workspace_root: Path) -> Optional[str]:
    """Returns compact branch/HEAD summary or None if unavailable."""
    try:
        branch_res = subprocess.run(
            ["git", "--no-optional-locks", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=str(workspace_root),
            capture_output=True,
            text=True,
            timeout=1.5,
            check=False,
        )
        head_res = subprocess.run(
            ["git", "--no-optional-locks", "rev-parse", "--short", "HEAD"],
            cwd=str(workspace_root),
            capture_output=True,
            text=True,
            timeout=1.5,
            check=False,
        )
        if branch_res.returncode != 0 or head_res.returncode != 0:
            return None
        branch = branch_res.stdout.strip()
        head = head_res.stdout.strip()
        if not branch and not head:
            return None
        return f"branch={branch or 'DETACHED'} head={head or 'unknown'}"
    except (OSError, subprocess.SubprocessError):
        return None


def _excerpt(text: str, limit: int = _EXCERPT_LIMIT_CHARS) -> str:
    """Returns a compact whitespace-trimmed excerpt of `text`."""
    cleaned = text.strip()
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: max(0, limit - 16)].rstrip() + "\n...[excerpt]"


def _first_existing(candidates: List[Path]) -> Optional[Path]:
    """Returns the first existing regular file among candidates."""
    for cand in candidates:
        try:
            if cand.is_file():
                return cand
        except OSError:
            continue
    return None


def _target_brain_candidates(target_cid: str, brain_dir: Optional[Path], workspace_root: Path) -> List[Path]:
    """Returns ordered base directories where target brain artifacts may live."""
    bases: List[Path] = []
    if brain_dir is not None:
        if target_cid:
            bases.append(brain_dir / target_cid)
        bases.append(brain_dir)
    bases.append(workspace_root)
    return bases


def _format_roster(plan_path: Optional[Path], members_path: Optional[Path]) -> Optional[str]:
    """Formats a compact swarm roster digest from plan.json and/or members.json."""
    parts: List[str] = []
    if plan_path is not None:
        raw = _read_text_safe(plan_path, 32_768)
        if raw:
            try:
                data = json.loads(raw)
                if isinstance(data, dict):
                    title = str(data.get("title") or data.get("goal") or "").strip()
                    tasks = data.get("tasks") or data.get("items") or []
                    t_count = len(tasks) if isinstance(tasks, list) else 0
                    parts.append(f"plan={title[:80] or 'untitled'} tasks={t_count}")
            except (json.JSONDecodeError, ValueError):
                parts.append(_excerpt(raw, 200))
    if members_path is not None:
        raw = _read_text_safe(members_path, 32_768)
        if raw:
            try:
                data = json.loads(raw)
                names: List[str] = []
                rows = data.get("members") if isinstance(data, dict) and "members" in data else data
                if isinstance(rows, list):
                    for item in rows[:12]:
                        if isinstance(item, dict):
                            nm = str(item.get("name") or item.get("id") or "").strip()
                            st = str(item.get("status") or item.get("state") or "").strip()
                            if nm:
                                names.append(f"{nm}({st})" if st else nm)
                        elif isinstance(item, str) and item.strip():
                            names.append(item.strip())
                elif isinstance(rows, dict):
                    for key, item in list(rows.items())[:12]:
                        nm = str(key or "").strip()
                        if isinstance(item, dict):
                            nm = str(item.get("name") or nm or item.get("id") or "").strip()
                            st = str(item.get("status") or item.get("state") or "").strip()
                            if nm:
                                names.append(f"{nm}({st})" if st else nm)
                        elif isinstance(item, str) and item.strip() and nm:
                            names.append(f"{nm}({item.strip()})")
                        elif nm:
                            names.append(nm)
                if names:
                    parts.append("members=" + ", ".join(names))
            except (json.JSONDecodeError, ValueError):
                parts.append(_excerpt(raw, 200))
    return "\n".join(parts) if parts else None


def _format_board_tail(board_path: Path) -> Optional[str]:
    """Formats up to the last 5 board.jsonl posts into concise single-line bullets."""
    lines = _read_tail_lines(board_path, limit=_BOARD_TAIL_LIMIT)
    if not lines:
        return None
    formatted: List[str] = []
    for ln in lines:
        try:
            obj = json.loads(ln)
            if isinstance(obj, dict):
                seq = obj.get("seq", "?")
                agent = str(obj.get("agent") or obj.get("sender") or "?").strip()
                msg = str(obj.get("text") or obj.get("message") or "").replace("\n", " ").strip()
                if len(msg) > _BOARD_MSG_LIMIT_CHARS:
                    msg = msg[: _BOARD_MSG_LIMIT_CHARS - 3] + "..."
                formatted.append(f"- #{seq} {agent}: {msg}")
                continue
        except (json.JSONDecodeError, ValueError):
            pass
        snippet = ln.replace("\n", " ").strip()
        if len(snippet) > _BOARD_MSG_LIMIT_CHARS:
            snippet = snippet[: _BOARD_MSG_LIMIT_CHARS - 3] + "..."
        formatted.append(f"- {snippet}")
    return "\n".join(formatted) if formatted else None


def _truncate_utf8(text: str, max_bytes: int) -> Tuple[str, bool]:
    """Truncates `text` cleanly on a UTF-8 boundary so encoded length <= max_bytes."""
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return text, False
    suffix = "\n...[truncated]"
    suffix_bytes = len(suffix.encode("utf-8"))
    if max_bytes <= suffix_bytes:
        return raw[:max_bytes].decode("utf-8", errors="ignore"), True
    budget = max_bytes - suffix_bytes
    clipped = raw[:budget].decode("utf-8", errors="ignore").rstrip()
    return f"{clipped}{suffix}", True


def build_mission_briefing(
    target_cid: str,
    *,
    workspace_root: Path,
    brain_dir: Optional[Path] = None,
    max_bytes: int = DEFAULT_MAX_BRIEFING_BYTES,
) -> dict[str, Any]:
    """Builds a <4 KiB secret-scrubbed Mission Briefing Digest for a Regent Governor."""
    ws = Path(workspace_root)
    bdir = Path(brain_dir) if brain_dir is not None else None
    budget = max(64, int(max_bytes))
    bases = _target_brain_candidates(target_cid, bdir, ws)

    sections: List[str] = [f"# Mission Briefing: {target_cid}"]
    sources: List[str] = []

    git_info = _git_summary(ws)
    if git_info:
        sections.append(f"## Git\n{git_info}")
        sources.append("git")

    plan_md = _first_existing([base / "implementation_plan.md" for base in bases])
    if plan_md is not None:
        raw_plan = _read_text_safe(plan_md)
        if raw_plan.strip():
            sections.append(f"## Implementation Plan\n{_excerpt(raw_plan)}")
            sources.append(str(plan_md))

    swarm_plan = _first_existing(
        [base / ".system_generated" / "swarm" / "plan.json" for base in bases]
        + [base / "plan.json" for base in bases]
    )
    swarm_members = _first_existing(
        [base / ".system_generated" / "swarm" / "members.json" for base in bases]
        + [base / "members.json" for base in bases]
    )
    roster_text = _format_roster(swarm_plan, swarm_members)
    if roster_text:
        sections.append(f"## Swarm Roster\n{roster_text}")
        if swarm_plan is not None:
            sources.append(str(swarm_plan))
        if swarm_members is not None:
            sources.append(str(swarm_members))

    board_path = _first_existing(
        [base / ".system_generated" / "swarm" / "board.jsonl" for base in bases]
        + [base / "board.jsonl" for base in bases]
    )
    if board_path is not None:
        board_text = _format_board_tail(board_path)
        if board_text:
            sections.append(f"## Board Tail (last {_BOARD_TAIL_LIMIT})\n{board_text}")
            sources.append(str(board_path))

    ledger_path = _first_existing(
        [ws / "project_ledger.md", ws / "docs" / "project_ledger.md"]
        + [base / "project_ledger.md" for base in bases]
    )
    if ledger_path is not None:
        raw_ledger = _read_text_safe(ledger_path)
        if raw_ledger.strip():
            sections.append(f"## Project Ledger\n{_excerpt(raw_ledger)}")
            sources.append(str(ledger_path))

    scrubbed = _scrub("\n\n".join(sections), ws)
    scrubbed_sources = [_scrub(s, ws) for s in sources]
    final_text, truncated = _truncate_utf8(scrubbed, budget)
    return {
        "text": final_text,
        "bytes": len(final_text.encode("utf-8")),
        "sources": scrubbed_sources,
        "truncated": truncated,
    }


__all__ = ["DEFAULT_MAX_BRIEFING_BYTES", "build_mission_briefing"]

# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Universal PostToolUse MCP Pruner & Spilled-Output Recovery Router (Wave 2.1).

Routes `rea` tool responses to `mcp_pruner_rea` for lossless-default structural
pruning and handles generic non-`rea` MCP JSON compaction (empty-field removal
and base64 redaction). Enforces ADR-008 error immutability, strict path
containment on spilled `>10 KiB` `output.txt` recovery, and bounded JSONL metrics.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import sys
from typing import Any, Dict, List, Optional, Tuple
from urllib.request import url2pathname

from harness.hooks.mcp_pruner_rea import prune_rea_text, resolve_prune_profile
from harness.utils.state import atomic_write_text, get_state_dir, sanitize_conv_id, utc_now_iso

_EXECUTION_ERROR_RE = re.compile(r"Encountered error in (?:step|tool) execution:")
_HEADER_LINE_RE = re.compile(r"^(?:Created At:|Completed At:|Duration:|A pre-tool hook changed)")
_SPILL_PATH_RE = re.compile(
    r"(?:The output was large and was saved to:|You can find the full output in a file at)\s*file://([^\s\"'<>]+)"
)
_BASE64_OMIT_RE = re.compile(r"^(?:data:[^;]+;base64,)?[A-Za-z0-9+/=]{2048,}$")
_PRESERVED_EMPTY_LIST_KEYS = frozenset({
    "items", "results", "matches", "files", "events", "messages", "windows", "elements",
})
_MAX_SPILL_READ_BYTES = 16 * 1024 * 1024
_INLINE_SPILL_THRESHOLD = 10_240
_MAX_DIGEST_CHARS = 8_192
_MAX_METRICS_BYTES = 262_144
_GENERIC_MIN_CHARS = 1024


def _strip_antigravity_headers(text: str) -> str:
    """Strips leading Antigravity metadata headers while preserving body lines verbatim."""
    if not text:
        return text
    lines = text.splitlines(keepends=True)
    idx = 0
    while idx < len(lines):
        stripped = lines[idx].strip()
        if not stripped or _HEADER_LINE_RE.match(stripped):
            idx += 1
            continue
        break
    return "".join(lines[idx:])


def _resolve_server_and_tool(payload: Dict[str, Any]) -> Tuple[str, str]:
    """Resolves (server_name, subtool) for call_mcp_tool and direct mcp_<srv>_<tool> calls."""
    tc = payload.get("toolCall") if isinstance(payload.get("toolCall"), dict) else {}
    tool_name = str(tc.get("name") or payload.get("toolName") or payload.get("tool_name") or "").strip()
    args = tc.get("args") if isinstance(tc.get("args"), dict) else (
        tc.get("arguments") if isinstance(tc.get("arguments"), dict) else {}
    )
    if tool_name == "call_mcp_tool":
        srv = str(args.get("ServerName") or args.get("server_name") or args.get("serverName") or "").strip()
        sub = str(args.get("ToolName") or args.get("tool_name") or args.get("toolName") or "").strip()
        return srv, sub
    if tool_name.startswith("mcp_"):
        rest = tool_name[4:]
        try:
            from harness.hooks.mcp_normalizer import _split_direct_mcp_name
            srv, sub = _split_direct_mcp_name(rest)
            return str(srv), str(sub)
        except (ImportError, ValueError):
            parts = rest.split("_", 1)
            return (parts[0], parts[1]) if len(parts) == 2 else (rest, "")
    return "", tool_name


def _extract_workspace_dir(payload: Dict[str, Any]) -> Optional[Path]:
    """Extracts workspace root from common hook payload keys without crashing."""
    for key in ("workspaceDir", "workspace_dir", "cwd"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            return Path(val.strip())
    paths = payload.get("workspacePaths")
    if isinstance(paths, list) and paths and isinstance(paths[0], str) and paths[0].strip():
        return Path(paths[0].strip())
    return None


def _coerce_step_int(payload: Dict[str, Any]) -> Optional[int]:
    """Extracts stepIdx / step_index as int if present."""
    for key in ("stepIdx", "step_index"):
        raw = payload.get(key)
        if isinstance(raw, bool):
            continue
        if isinstance(raw, int):
            return raw
        if isinstance(raw, str) and raw.strip().lstrip("-").isdigit():
            try:
                return int(raw.strip())
            except ValueError:
                return None
    return None


def _is_contained_regular_file(cand: Path, allowed_roots: List[Path]) -> bool:
    """Rejects symlinks, oversized files, and paths escaping allowed artifact/steps roots."""
    try:
        if cand.is_symlink() or not cand.is_file():
            return False
        size = cand.stat().st_size
        if size <= 0 or size > _MAX_SPILL_READ_BYTES:
            return False
        resolved = cand.resolve(strict=True)
    except OSError:
        return False
    for root in allowed_roots:
        try:
            if resolved.is_relative_to(root.resolve()):
                return True
        except (OSError, ValueError):
            continue
    return False


def _resolve_spilled_output(payload: Dict[str, Any], raw_output: str) -> Tuple[str, bool, Optional[Path]]:
    """Recovers spilled >10 KiB MCP output from disk with strict root containment."""
    artifact_raw = payload.get("artifactDirectoryPath") or payload.get("artifact_dir")
    artifact_dir = Path(artifact_raw) if isinstance(artifact_raw, str) and artifact_raw.strip() else None
    raw_cid = payload.get("conversationId") or payload.get("conversation_id") or ""
    allowed_roots: List[Path] = []
    if artifact_dir is not None:
        allowed_roots.append(artifact_dir)
    if isinstance(raw_cid, str) and raw_cid.strip():
        safe_cid = sanitize_conv_id(raw_cid)
        allowed_roots.append(Path.home() / ".gemini" / "antigravity" / "brain" / safe_cid / ".system_generated" / "steps")
    if not allowed_roots:
        return raw_output, False, None

    candidates: List[Path] = []
    m = _SPILL_PATH_RE.search(raw_output)
    if m:
        candidates.append(Path(url2pathname(m.group(1))))
    else:
        body = _strip_antigravity_headers(raw_output).strip()
        step_idx = _coerce_step_int(payload)
        if body.startswith("{") and artifact_dir is not None and step_idx is not None:
            try:
                json.loads(body)
            except (json.JSONDecodeError, ValueError):
                steps_root = artifact_dir / ".system_generated" / "steps"
                candidates.append(steps_root / str(step_idx) / "output.txt")
                candidates.append(steps_root / str(step_idx + 1) / "output.txt")

    for cand in candidates:
        if not _is_contained_regular_file(cand, allowed_roots):
            continue
        try:
            text = cand.read_text(encoding="utf-8", errors="replace")
            return text, True, cand
        except OSError as exc:
            sys.stderr.write(f"[AGYIS MCP PRUNER] Warning: Failed reading spill file '{cand}': {exc}\n")
    return raw_output, False, None


def _prune_generic_value(val: Any, *, is_top_level: bool = False) -> Any:
    """Recursively drops empty fields (preserving semantic top-level lists) and redacts base64."""
    if isinstance(val, str):
        if len(val) >= 2048 and _BASE64_OMIT_RE.match(val):
            digest = hashlib.sha256(val.encode("utf-8", errors="replace")).hexdigest()[:12]
            return f"[base64 omitted: {len(val)} chars, sha256={digest}]"
        return val
    if isinstance(val, list):
        return [_prune_generic_value(item) for item in val]
    if isinstance(val, dict):
        cleaned: Dict[str, Any] = {}
        for k, v in val.items():
            pv = _prune_generic_value(v)
            if pv is None or pv == "" or pv == {}:
                continue
            if pv == [] and not (is_top_level and k in _PRESERVED_EMPTY_LIST_KEYS):
                continue
            cleaned[k] = pv
        return cleaned
    return val


def _prune_generic_mcp(body: str) -> Tuple[str, bool]:
    """Prunes generic non-REA MCP JSON payloads >1024 chars if saving >=10%."""
    if len(body) <= _GENERIC_MIN_CHARS:
        return body, False
    stripped = body.strip()
    if not (stripped.startswith("{") or stripped.startswith("[")):
        return body, False
    try:
        parsed = json.loads(stripped)
    except (json.JSONDecodeError, ValueError):
        return body, False
    if not isinstance(parsed, (dict, list)):
        return body, False
    if isinstance(parsed, dict):
        res_obj = parsed.get("result")
        if (
            bool(parsed.get("error"))
            or parsed.get("isError") is True
            or parsed.get("ok") is False
            or str(parsed.get("status") or "").upper() == "ERROR"
            or (
                isinstance(res_obj, dict)
                and (
                    bool(res_obj.get("error"))
                    or res_obj.get("isError") is True
                    or res_obj.get("ok") is False
                    or str(res_obj.get("status") or "").upper() == "ERROR"
                )
            )
        ):
            return body, False
    pruned_obj = _prune_generic_value(parsed, is_top_level=True)
    out = json.dumps(pruned_obj, separators=(",", ":"), ensure_ascii=False)
    if len(out) < len(body) * 0.90:
        return out, True
    return body, False


def _build_spilled_digest(
    pruned_text: str,
    spill_path: Path,
    *,
    server: str,
    subtool: str,
    workspace_dir: Optional[Path],
    state_dir: Optional[Path],
) -> Tuple[str, bool]:
    """Writes oversized pruned spill to disk and returns a bounded head+tail digest."""
    safe_tool = sanitize_conv_id(f"{server}_{subtool}", default="mcp")
    digest_hex = hashlib.sha256(pruned_text.encode("utf-8", errors="replace")).hexdigest()[:8]
    fname = f"{safe_tool}_{digest_hex}.txt"
    dr = (workspace_dir / ".dirtyroom") if (workspace_dir is not None and (workspace_dir / ".dirtyroom").is_dir()) else None
    if dr is not None:
        cache_path = dr / "cache" / "mcp_pruned" / fname
        display_path = f".dirtyroom/cache/mcp_pruned/{fname}"
    else:
        base = Path(state_dir) if state_dir is not None else get_state_dir()
        cache_path = base / "mcp_pruned" / fname
        display_path = str(cache_path)
    cache_written = False
    try:
        atomic_write_text(cache_path, pruned_text)
        cache_written = True
    except OSError as exc:
        sys.stderr.write(f"[AGYIS MCP PRUNER] Warning: Failed writing pruned spill '{cache_path}': {exc}\n")

    pointer = (
        f"\n... [pruned spill: {len(pruned_text)} chars; "
        f"full_pruned_file={display_path if cache_written else 'unavailable'}; "
        f"orig_spill_file={spill_path}] ...\n"
    )
    budget = max(512, _MAX_DIGEST_CHARS - len(pointer))
    head = pruned_text[: budget // 2]
    tail = pruned_text[-(budget - len(head)) :]
    return head + pointer + tail, cache_written


def _resolve_metrics_path(state_dir: Optional[Path] = None) -> Path:
    """Resolves metrics JSONL path: explicit state_dir, AGYIS_HARNESS_STATE_DIR, PLUGIN_DATA, else default."""
    if state_dir is not None:
        return Path(state_dir) / "mcp_pruner_metrics.jsonl"
    if (os.environ.get("AGYIS_HARNESS_STATE_DIR") or "").strip():
        return get_state_dir() / "mcp_pruner_metrics.jsonl"
    plugin_data = (os.environ.get("PLUGIN_DATA") or "").strip()
    if plugin_data:
        return Path(os.path.expanduser(plugin_data)) / "mcp_pruner_metrics.jsonl"
    return get_state_dir() / "mcp_pruner_metrics.jsonl"


def _append_metrics_record(record: Dict[str, Any], *, state_dir: Optional[Path] = None) -> None:
    """Appends one compact JSONL metrics entry, rotating at 256 KiB to .jsonl.1."""
    log_path = _resolve_metrics_path(state_dir=state_dir)
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        if log_path.is_file() and log_path.stat().st_size >= _MAX_METRICS_BYTES:
            os.replace(log_path, log_path.with_suffix(".jsonl.1"))
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, separators=(",", ":"), ensure_ascii=False) + "\n")
    except OSError as exc:
        sys.stderr.write(f"[AGYIS MCP PRUNER] Warning: Failed appending metrics '{log_path}': {exc}\n")


def prune_mcp_payload(
    payload: Dict[str, Any],
    *,
    raw_output: str,
    exit_code: int = 0,
    is_error: bool = False,
    state_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Prunes an MCP PostToolUse output with ADR-008 error immutability and spill recovery."""
    orig_raw = raw_output or ""
    if exit_code != 0 or is_error or _EXECUTION_ERROR_RE.search(orig_raw):
        return {
            "output": orig_raw,
            "was_pruned": False,
            "orig_chars": len(orig_raw),
            "pruned_chars": len(orig_raw),
            "saved_chars": 0,
            "spill_avoided": False,
        }

    server, subtool = _resolve_server_and_tool(payload)
    raw_cid = str(payload.get("conversationId") or payload.get("conversation_id") or "default")
    step_idx = _coerce_step_int(payload) or 0
    workspace_dir = _extract_workspace_dir(payload)
    profile = resolve_prune_profile(workspace_dir)

    effective_text, spilled_in, spill_path = _resolve_spilled_output(payload, orig_raw)
    body = _strip_antigravity_headers(effective_text)
    if _EXECUTION_ERROR_RE.search(effective_text):
        return {
            "output": orig_raw,
            "was_pruned": False,
            "orig_chars": len(orig_raw),
            "pruned_chars": len(orig_raw),
            "saved_chars": 0,
            "spill_avoided": False,
        }

    cache_written = False
    safety_neutralized = 0
    if server.lower() == "rea":
        rea_res = prune_rea_text(
            body,
            subtool=subtool,
            conv_id=raw_cid,
            profile=profile,
            workspace_dir=workspace_dir,
            state_dir=state_dir,
        )
        candidate_out = rea_res["output"]
        was_pruned = bool(rea_res["was_pruned"])
        cache_written = bool(rea_res["cache_written"])
        safety_neutralized = int(rea_res["safety_neutralized"])
        if not was_pruned and profile != "off":
            candidate_out, was_pruned = _prune_generic_mcp(body)
        if was_pruned and not spilled_in and len(candidate_out) >= len(orig_raw) * 0.90:
            candidate_out = orig_raw
            was_pruned = False
    else:
        if profile == "off":
            candidate_out, was_pruned = orig_raw, False
        else:
            candidate_out, was_pruned = _prune_generic_mcp(body)
            if was_pruned and not spilled_in and len(candidate_out) >= len(orig_raw) * 0.90:
                candidate_out = orig_raw
                was_pruned = False

    spill_avoided = False
    if spilled_in and was_pruned:
        if len(candidate_out) < _INLINE_SPILL_THRESHOLD:
            spill_avoided = True
        elif spill_path is not None:
            candidate_out, digest_cached = _build_spilled_digest(
                candidate_out,
                spill_path,
                server=server or "mcp",
                subtool=subtool or "tool",
                workspace_dir=workspace_dir,
                state_dir=state_dir,
            )
            cache_written = cache_written or digest_cached
    elif not was_pruned:
        candidate_out = orig_raw

    orig_chars = len(effective_text) if spilled_in else len(orig_raw)
    pruned_chars = len(candidate_out)
    saved_chars = max(0, orig_chars - pruned_chars) if was_pruned else 0

    _append_metrics_record(
        {
            "ts": utc_now_iso(strip_microseconds=True),
            "cid": sanitize_conv_id(raw_cid),
            "step": step_idx,
            "server": server,
            "tool": subtool,
            "profile": profile,
            "orig_chars": orig_chars,
            "pruned_chars": pruned_chars,
            "saved_chars": saved_chars,
            "est_tokens_saved": (saved_chars + 3) // 4 if saved_chars > 0 else 0,
            "spilled_in": spilled_in,
            "spill_avoided": spill_avoided,
            "cache_written": cache_written,
            "safety_neutralized": safety_neutralized,
        },
        state_dir=state_dir,
    )

    return {
        "output": candidate_out,
        "was_pruned": was_pruned,
        "orig_chars": orig_chars,
        "pruned_chars": pruned_chars,
        "saved_chars": saved_chars,
        "spill_avoided": spill_avoided,
    }


__all__ = ["prune_mcp_payload"]

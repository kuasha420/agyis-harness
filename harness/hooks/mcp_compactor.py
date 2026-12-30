# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Lossless Specialized MCP Pruners & Structured Tool Compactors (v2.2 D2).

Provides:
1. Lossless specialized MCP pruners for:
   - `cua-driver`: strips null/empty/false-default ARIA attributes and redundant
     zero-box boilerplate while preserving element tokens, roles, names, and bounds.
   - `chrome-devtools`: strips redundant DOM/CSS noise while preserving text,
     selectors, errors, and network status.
   - `google_workspace`: strips API envelope/style/transport boilerplate while
     preserving message/doc/sheet content and IDs.
2. Bounded compactors with restorable spill paths for built-in exploration tools:
   - `grep_search`, `find_by_name`, `list_dir`, `read_board`, `search_web`.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.request import url2pathname

from harness.policy.loader import load_policy_safe
from harness.utils.state import atomic_write_text, get_state_dir, sanitize_conv_id

_EXECUTION_ERROR_RE = re.compile(r"Encountered error in (?:step|tool) execution:")
_HEADER_LINE_RE = re.compile(r"^(?:Created At:|Completed At:|Duration:|A pre-tool hook changed)", re.I)
_SPILL_PATH_RE = re.compile(
    r"(?:The output was large and was saved to:|You can find the full output in a file at)\s*file://([^\s\"'<>]+)"
)
_BASE64_BLOB_RE = re.compile(r"^(?:data:[^;]+;base64,)?[A-Za-z0-9+/=]{1024,}$")
_DATA_URI_RE = re.compile(r"data:[^;\"'\s]+;base64,[A-Za-z0-9+/=]{256,}")
_HTML_STYLE_RE = re.compile(r"<style\b[^>]*>[\s\S]{120,}?</style>", re.I)
_HTML_SVG_RE = re.compile(r"<svg\b[^>]*>[\s\S]{256,}?</svg>", re.I)
_HTML_COMMENT_RE = re.compile(r"<!--[\s\S]*?-->")
_CUA_EMPTY_ARIA_ATTR_RE = re.compile(
    r"""\s+aria[-_][a-zA-Z0-9_-]+=(?:""|''|null|none|false)\b""",
    re.I,
)
_CUA_ZERO_BOX_LINE_RE = re.compile(
    r"^\s*(?:generic|group|none|presentation|div|container)\s*(?:\[\s*0\s*,\s*0\s*,\s*0\s*,\s*0\s*\]|\(0,0,0,0\))\s*$",
    re.I,
)
_GREP_LINE_RE = re.compile(r"^([^:\n]+?):(\d+):(.*)$")
_LS_DIR_MODE_RE = re.compile(r"^d[rwxstST-]{9}\b")

_MAX_SPILL_FILES = 64
_MAX_SPILL_READ_BYTES = 16 * 1024 * 1024
_STRUCTURED_TOOL_THRESHOLD = 2048
_BOARD_RAW_PASS_BYTES = 4096
_BOARD_SMALL_FETCH_MAX_MSGS = 2
_BOARD_SMALL_FETCH_MAX_BYTES = 6144
_BOARD_SMALL_FETCH_PREVIEW_CHARS = 1500

STRUCTURED_TOOL_NAMES = frozenset({
    "grep_search",
    "find_by_name",
    "list_dir",
    "read_board",
    "search_web",
})

_CUA_TOKEN_KEYS = frozenset({"ref", "token", "id", "uid", "element_id", "elementId", "handle"})
_CUA_CONTENT_KEYS = frozenset({"name", "label", "text", "value", "title", "url", "href"})
_CUA_BOUNDS_KEYS = frozenset({"bounds", "rect", "bbox", "box", "frame"})
_CUA_DROP_FALSE_ARIA = frozenset({
    "aria-hidden", "aria_hidden", "aria-disabled", "aria_disabled",
    "aria-busy", "aria_busy", "aria-selected", "aria_selected",
    "aria-expanded", "aria_expanded", "aria-pressed", "aria_pressed",
    "aria-invalid", "aria_invalid", "aria-readonly", "aria_readonly",
    "aria-required", "aria_required", "aria-multiline", "aria_multiline",
    "aria-modal", "aria_modal", "aria-atomic", "aria_atomic",
})

_DEVTOOLS_DROP_KEYS = frozenset({
    "computedStyle", "computedStyles", "matchedCSSRules", "inheritedStyles",
    "inlineStyle", "cssProperties", "layoutMetrics", "paintOrder",
    "pseudoElements", "xmlVersion", "publicId", "systemId", "frameId",
    "documentURL", "baseURL", "compatibilityMode", "quirksMode",
    "requestHeadersText", "responseHeadersText",
})
_DEVTOOLS_DEFAULT_CSS = frozenset({
    "", "none", "auto", "normal", "0px", "0", "static", "visible",
    "initial", "inherit", "transparent", "rgba(0, 0, 0, 0)", "rgb(0, 0, 0)",
})
_DEVTOOLS_KEEP_HEADERS = frozenset({
    "content-type", "location", "cache-control", "x-request-id", "authorization",
    "status", "retry-after", "www-authenticate", "content-length",
})

_GWS_DROP_KEYS = frozenset({
    "kind", "etag", "nextSyncToken", "incompleteSearch", "capabilities",
    "thumbnailLink", "iconLink", "hasThumbnail", "thumbnailVersion",
    "spaces", "quotaBytesUsed", "md5Checksum", "sha1Checksum", "sha256Checksum",
    "viewedByMe", "ownedByMe", "shared", "explicitlyTrashed", "isAppAuthorized",
    "copyRequiresWriterPermission", "writersCanShare", "linkShareMetadata",
    "namedStyles", "documentStyle", "lists", "inlineObjects", "positionedObjects",
    "textStyle", "paragraphStyle", "sectionStyle", "suggestedInsertionIds",
    "suggestedDeletionIds", "defaultFormat", "effectiveFormat", "userEnteredFormat",
    "themeColors", "spreadsheetTheme", "bandedRanges", "conditionalFormats",
    "tableCellStyle", "tableRowStyle", "tableStyle",
})
_GWS_KEEP_EMAIL_HEADERS = frozenset({
    "from", "to", "cc", "bcc", "subject", "date", "message-id", "reply-to", "in-reply-to",
})
_PRESERVED_EMPTY_LISTS = frozenset({
    "items", "results", "messages", "files", "values", "events", "elements", "windows", "errors",
})


def _strip_headers(text: str) -> str:
    lines = text.splitlines(keepends=True)
    idx = 0
    while idx < len(lines):
        s = lines[idx].strip()
        if not s or _HEADER_LINE_RE.match(s):
            idx += 1
            continue
        break
    return "".join(lines[idx:])


def _resolve_server_and_tool(payload: Dict[str, Any]) -> Tuple[str, str]:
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
        low = rest.replace("-", "_").lower()
        for prefix, canon in (
            ("cua_driver_", "cua-driver"),
            ("chrome_devtools_", "chrome-devtools"),
            ("google_workspace_", "google_workspace"),
        ):
            if low.startswith(prefix) and len(rest) > len(prefix):
                return canon, rest[len(prefix):]
        parts = rest.split("_", 1)
        return (parts[0], parts[1]) if len(parts) == 2 else (rest, "")
    return "", tool_name


def _canonical_server(server: str) -> Optional[str]:
    norm = (server or "").strip().lower().replace("_", "-")
    if norm == "cua-driver":
        return "cua-driver"
    if norm == "chrome-devtools":
        return "chrome-devtools"
    if norm in ("google-workspace", "gworkspace"):
        return "google_workspace"
    return None


def _has_json_error(obj: Any) -> bool:
    if not isinstance(obj, dict):
        return False
    if (
        bool(obj.get("error"))
        or obj.get("isError") is True
        or obj.get("ok") is False
        or str(obj.get("status") or "").upper() == "ERROR"
    ):
        return True
    res = obj.get("result")
    return isinstance(res, dict) and _has_json_error(res)


def _is_zero_box(val: Any) -> bool:
    if isinstance(val, dict):
        w = val.get("width", val.get("w"))
        h = val.get("height", val.get("h"))
        if isinstance(w, (int, float)) and isinstance(h, (int, float)):
            return w <= 0 or h <= 0
    elif isinstance(val, list) and len(val) == 4 and all(isinstance(x, (int, float)) for x in val):
        return val[2] <= 0 or val[3] <= 0
    return False


def _prune_cua_obj(node: Any, *, is_top_level: bool = False) -> Any:
    if isinstance(node, list):
        kept = []
        for item in node:
            p = _prune_cua_obj(item)
            if p is not None and p != {}:
                kept.append(p)
        return kept
    if not isinstance(node, dict):
        return node

    out: Dict[str, Any] = {}
    had_zero_box = False
    for k, v in node.items():
        kl = k.lower()
        if v is None or v == "":
            continue
        if (kl.startswith("aria-") or kl.startswith("aria_")) and (
            v is None or v == "" or v == [] or v == {} or (kl in _CUA_DROP_FALSE_ARIA and v is False)
        ):
            continue
        if kl in _CUA_BOUNDS_KEYS and _is_zero_box(v):
            had_zero_box = True
            continue
        pv = _prune_cua_obj(v)
        if pv is None or pv == "" or pv == {}:
            continue
        if pv == [] and not (is_top_level and k in _PRESERVED_EMPTY_LISTS):
            continue
        out[k] = pv

    if not is_top_level and had_zero_box:
        has_token = any(k in out for k in _CUA_TOKEN_KEYS)
        has_content = any(k in out for k in _CUA_CONTENT_KEYS)
        has_children = bool(out.get("children") or out.get("elements") or out.get("nodes"))
        if not (has_token or has_content or has_children):
            return None
    return out


def prune_cua_driver(raw_text: str) -> Tuple[str, bool]:
    """Losslessly strips null/empty aria attrs & redundant zero-box boilerplate from cua-driver output."""
    body = _strip_headers(raw_text)
    stripped = body.strip()
    if stripped.startswith(("{", "[")):
        try:
            parsed = json.loads(stripped)
        except (json.JSONDecodeError, ValueError):
            parsed = None
        if isinstance(parsed, (dict, list)) and not _has_json_error(parsed):
            pruned = _prune_cua_obj(parsed, is_top_level=True)
            out = json.dumps(pruned, separators=(",", ":"), ensure_ascii=False)
            if len(out) < len(raw_text):
                return out, True
            return raw_text, False

    cleaned_lines: List[str] = []
    for line in body.splitlines():
        if _CUA_ZERO_BOX_LINE_RE.match(line):
            continue
        cleaned = _CUA_EMPTY_ARIA_ATTR_RE.sub("", line).rstrip()
        cleaned_lines.append(cleaned)
    out_text = "\n".join(cleaned_lines)
    if len(out_text) < len(raw_text):
        return out_text, True
    return raw_text, False


def _prune_devtools_str(text: str) -> str:
    if len(text) >= 1024 and _BASE64_BLOB_RE.match(text):
        digest = hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()[:10]
        return f"[base64 omitted: {len(text)} chars, sha256={digest}]"
    out = _DATA_URI_RE.sub(lambda m: f"[data-uri omitted: {len(m.group(0))} chars]", text)
    if "<" in out:
        out = _HTML_STYLE_RE.sub(lambda m: f"<style>/* {len(m.group(0))} chars omitted */</style>", out)
        out = _HTML_SVG_RE.sub(lambda m: f"<svg><!-- {len(m.group(0))} chars omitted --></svg>", out)
        out = _HTML_COMMENT_RE.sub("", out)
    return out


def _prune_devtools_obj(node: Any, *, is_top_level: bool = False) -> Any:
    if isinstance(node, str):
        return _prune_devtools_str(node)
    if isinstance(node, list):
        return [_prune_devtools_obj(item) for item in node]
    if not isinstance(node, dict):
        return node

    out: Dict[str, Any] = {}
    for k, v in node.items():
        if k in _DEVTOOLS_DROP_KEYS:
            continue
        if k == "childNodeCount" and v == 0:
            continue
        if k in ("style", "styles") and isinstance(v, dict):
            compact_css = {
                ck: cv for ck, cv in v.items()
                if isinstance(cv, str) and cv.strip().lower() not in _DEVTOOLS_DEFAULT_CSS
            }
            if compact_css:
                out[k] = compact_css
            continue
        if k in ("requestHeaders", "responseHeaders") and isinstance(v, dict):
            kept_hdrs = {hk: hv for hk, hv in v.items() if hk.lower() in _DEVTOOLS_KEEP_HEADERS}
            if kept_hdrs:
                out[k] = kept_hdrs
            continue
        if k == "callFrames" and isinstance(v, list) and len(v) > 3:
            out[k] = [_prune_devtools_obj(f) for f in v[:3]]
            out["omittedCallFrames"] = len(v) - 3
            continue
        pv = _prune_devtools_obj(v)
        if pv is None or pv == "" or pv == {}:
            continue
        if pv == [] and not (is_top_level and k in _PRESERVED_EMPTY_LISTS):
            continue
        out[k] = pv
    return out


def prune_chrome_devtools(raw_text: str) -> Tuple[str, bool]:
    """Losslessly strips redundant DOM/CSS boilerplate while preserving text/selectors/errors/network."""
    body = _strip_headers(raw_text)
    stripped = body.strip()
    if stripped.startswith(("{", "[")):
        try:
            parsed = json.loads(stripped)
        except (json.JSONDecodeError, ValueError):
            parsed = None
        if isinstance(parsed, (dict, list)) and not _has_json_error(parsed):
            pruned = _prune_devtools_obj(parsed, is_top_level=True)
            out = json.dumps(pruned, separators=(",", ":"), ensure_ascii=False)
            if len(out) < len(raw_text):
                return out, True
            return raw_text, False

    out_text = _prune_devtools_str(body)
    if len(out_text) < len(raw_text):
        return out_text, True
    return raw_text, False


def _prune_gws_obj(node: Any, *, is_top_level: bool = False) -> Any:
    if isinstance(node, str):
        if len(node) >= 1024 and _BASE64_BLOB_RE.match(node):
            digest = hashlib.sha256(node.encode("utf-8", errors="replace")).hexdigest()[:10]
            return f"[base64 omitted: {len(node)} chars, sha256={digest}]"
        return node
    if isinstance(node, list):
        kept = []
        for item in node:
            p = _prune_gws_obj(item)
            if p is not None and p != {} and p != "":
                kept.append(p)
        return kept
    if not isinstance(node, dict):
        return node

    out: Dict[str, Any] = {}
    for k, v in node.items():
        if k in _GWS_DROP_KEYS:
            continue
        if k == "headers" and isinstance(v, list) and all(isinstance(h, dict) and "name" in h for h in v):
            kept_hdrs = [
                {"name": h.get("name"), "value": h.get("value")}
                for h in v
                if str(h.get("name") or "").lower() in _GWS_KEEP_EMAIL_HEADERS
            ]
            if kept_hdrs:
                out[k] = kept_hdrs
            continue
        if k == "body" and isinstance(v, dict) and v == {"size": 0}:
            continue
        pv = _prune_gws_obj(v)
        if pv is None or pv == "" or pv == {}:
            continue
        if pv == [] and not (is_top_level and k in _PRESERVED_EMPTY_LISTS):
            continue
        out[k] = pv
    return out


def prune_google_workspace(raw_text: str) -> Tuple[str, bool]:
    """Losslessly strips Google Workspace API envelope/style boilerplate while preserving content & IDs."""
    body = _strip_headers(raw_text)
    stripped = body.strip()
    if not stripped.startswith(("{", "[")):
        return raw_text, False
    try:
        parsed = json.loads(stripped)
    except (json.JSONDecodeError, ValueError):
        return raw_text, False
    if not isinstance(parsed, (dict, list)) or _has_json_error(parsed):
        return raw_text, False
    pruned = _prune_gws_obj(parsed, is_top_level=True)
    out = json.dumps(pruned, separators=(",", ":"), ensure_ascii=False)
    if len(out) < len(raw_text):
        return out, True
    return raw_text, False


def _read_contained_spill(payload: Dict[str, Any], raw_output: str) -> Tuple[str, bool]:
    m = _SPILL_PATH_RE.search(raw_output)
    if not m:
        return raw_output, False
    cand = Path(url2pathname(m.group(1)))
    allowed_roots: List[Path] = []
    art = payload.get("artifactDirectoryPath") or payload.get("artifact_dir")
    if isinstance(art, str) and art.strip():
        allowed_roots.append(Path(art.strip()))
    raw_cid = payload.get("conversationId") or payload.get("conversation_id") or ""
    if isinstance(raw_cid, str) and raw_cid.strip():
        allowed_roots.append(
            Path.home() / ".gemini" / "antigravity" / "brain" / sanitize_conv_id(raw_cid) / ".system_generated" / "steps"
        )
    try:
        if cand.is_symlink() or not cand.is_file():
            return raw_output, False
        size = cand.stat().st_size
        if size <= 0 or size > _MAX_SPILL_READ_BYTES:
            return raw_output, False
        resolved = cand.resolve(strict=True)
        if not any(resolved.is_relative_to(r.resolve()) for r in allowed_roots):
            return raw_output, False
        return resolved.read_text(encoding="utf-8", errors="replace"), True
    except (OSError, ValueError):
        return raw_output, False


def _unchanged_mcp_result(orig_raw: str, server: str) -> Dict[str, Any]:
    return {
        "handled": True, "output": orig_raw, "was_pruned": False,
        "orig_chars": len(orig_raw), "pruned_chars": len(orig_raw),
        "saved_chars": 0, "server": server,
    }


def prune_specialized_mcp_payload(
    payload: Dict[str, Any],
    *,
    raw_output: str,
    exit_code: int = 0,
    is_error: bool = False,
    workspace_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Routes `cua-driver`, `chrome-devtools`, and `google_workspace` MCP calls to lossless pruners."""
    orig_raw = raw_output or ""
    server, subtool = _resolve_server_and_tool(payload)
    canon = _canonical_server(server)
    if canon is None:
        return {"handled": False}
    if exit_code != 0 or is_error or bool(payload.get("error")) or _EXECUTION_ERROR_RE.search(orig_raw):
        return _unchanged_mcp_result(orig_raw, canon)

    mp = load_policy_safe(workspace_root=workspace_dir).mcp_pruner
    if (
        not mp.enabled
        or mp.profile == "off"
        or canon in mp.deny_servers
        or server in mp.deny_servers
        or (subtool and subtool in mp.deny_tools)
    ):
        return _unchanged_mcp_result(orig_raw, canon)

    effective, spilled = _read_contained_spill(payload, orig_raw)
    if _EXECUTION_ERROR_RE.search(effective):
        return _unchanged_mcp_result(orig_raw, canon)

    pruners = {
        "cua-driver": prune_cua_driver,
        "chrome-devtools": prune_chrome_devtools,
        "google_workspace": prune_google_workspace,
    }
    pruned_out, was_pruned = pruners[canon](effective)
    orig_chars = len(effective) if spilled else len(orig_raw)
    out = pruned_out if was_pruned else orig_raw
    return {
        "handled": True, "output": out, "was_pruned": was_pruned,
        "orig_chars": orig_chars, "pruned_chars": len(out),
        "saved_chars": max(0, orig_chars - len(out)) if was_pruned else 0,
        "server": canon,
    }


def _write_restorable_spill(
    raw_output: str,
    tool_name: str,
    conv_id: str,
    step_idx: int,
    state_dir: Optional[Path],
) -> str:
    """Persists full raw output to bounded spill directory (`<= 64` files) and returns path."""
    base = (state_dir or get_state_dir()) / "tool_spills"
    safe_cid = sanitize_conv_id(conv_id, default="default")
    safe_tool = sanitize_conv_id(tool_name, default="tool")
    digest = hashlib.sha256(raw_output.encode("utf-8", errors="replace")).hexdigest()[:8]
    spill_path = base / f"{safe_cid}_{step_idx}_{safe_tool}_{digest}.txt"
    try:
        base.mkdir(parents=True, exist_ok=True)
        atomic_write_text(spill_path, raw_output, fsync=False)
        existing = sorted(
            (p for p in base.iterdir() if p.is_file()),
            key=lambda p: (p.stat().st_mtime_ns, p.name),
        )
        while len(existing) > _MAX_SPILL_FILES:
            victim = existing.pop(0)
            if victim != spill_path:
                victim.unlink(missing_ok=True)
        return str(spill_path)
    except OSError:
        return "unavailable"


def _compact_grep_search(raw_output: str, spill_path: str) -> str:
    grouped: Dict[str, List[Tuple[str, str]]] = {}
    seen: set[Tuple[str, str, str]] = set()
    other_lines: List[str] = []
    total_matches = 0

    for line in raw_output.splitlines():
        m = _GREP_LINE_RE.match(line)
        if m:
            fpath, lno, text = m.group(1).strip(), m.group(2), m.group(3).strip()[:120]
            key = (fpath, lno, text)
            if key not in seen:
                seen.add(key)
                grouped.setdefault(fpath, []).append((lno, text))
                total_matches += 1
        elif line.strip():
            other_lines.append(line.strip()[:140])

    if not grouped:
        dedup_other = list(dict.fromkeys(other_lines))
        shown = dedup_other[:25]
        omitted = max(0, len(dedup_other) - len(shown))
        header = (
            f"[AGYIS:GREP_COMPACT lines={len(dedup_other)} shown={len(shown)} "
            f"omitted={omitted} spill={spill_path}]"
        )
        return header + "\n" + "\n".join(shown)

    max_files = 18
    max_per_file = 3
    lines_out: List[str] = []
    shown_files = 0
    shown_matches = 0
    for fpath, matches in list(grouped.items())[:max_files]:
        shown_files += 1
        lines_out.append(f"{fpath} ({len(matches)} matches):")
        for lno, snippet in matches[:max_per_file]:
            lines_out.append(f"  L{lno}: {snippet}")
            shown_matches += 1
        if len(matches) > max_per_file:
            lines_out.append(f"  [+{len(matches) - max_per_file} more in file]")

    omitted_files = max(0, len(grouped) - shown_files)
    omitted_matches = max(0, total_matches - shown_matches)
    if omitted_files:
        lines_out.append(f"[+{omitted_files} more files, +{omitted_matches} total omitted matches]")
    header = (
        f"[AGYIS:GREP_COMPACT matches={total_matches} files={len(grouped)} "
        f"shown_files={shown_files} omitted_matches={omitted_matches} spill={spill_path}]"
    )
    return header + "\n" + "\n".join(lines_out)


def _compact_find_by_name(raw_output: str, spill_path: str) -> str:
    raw_lines = [ln.strip() for ln in raw_output.splitlines() if ln.strip()]
    unique = list(dict.fromkeys(raw_lines))
    dir_counts: Dict[str, int] = {}
    for p in unique:
        parent = os.path.dirname(p) or "."
        dir_counts[parent] = dir_counts.get(parent, 0) + 1

    max_show = 35
    shown = unique[:max_show]
    omitted = max(0, len(unique) - len(shown))
    lines_out = list(shown)
    if omitted:
        top_dirs = sorted(dir_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:6]
        dir_summary = ", ".join(f"{d} ({c})" for d, c in top_dirs)
        lines_out.append(f"[+{omitted} more paths omitted | top dirs: {dir_summary}]")
    header = (
        f"[AGYIS:FIND_COMPACT total={len(raw_lines)} unique={len(unique)} "
        f"dirs={len(dir_counts)} shown={len(shown)} omitted={omitted} spill={spill_path}]"
    )
    return header + "\n" + "\n".join(lines_out)


def _compact_list_dir(raw_output: str, spill_path: str) -> str:
    stripped = raw_output.strip()
    entries: List[Tuple[str, bool]] = []
    if stripped.startswith(("{", "[")):
        try:
            parsed = json.loads(stripped)
            items = parsed if isinstance(parsed, list) else parsed.get("entries") or parsed.get("items") or []
            if isinstance(items, list):
                for it in items:
                    if isinstance(it, dict):
                        name = str(it.get("name") or it.get("path") or "").strip()
                        is_d = bool(it.get("isDir") or it.get("is_dir") or it.get("type") == "dir")
                        if name:
                            entries.append((name, is_d))
                    elif isinstance(it, str) and it.strip():
                        entries.append((it.strip(), it.strip().endswith("/")))
        except (json.JSONDecodeError, ValueError):
            entries = []

    if not entries:
        for ln in raw_output.splitlines():
            s = ln.strip()
            if not s:
                continue
            is_d = s.endswith("/") or "(dir)" in s.lower() or bool(_LS_DIR_MODE_RE.match(s))
            entries.append((s, is_d))

    dedup = list(dict.fromkeys(entries))
    dirs = [name for name, is_d in dedup if is_d]
    files = [name for name, is_d in dedup if not is_d]
    ordered = dirs + files
    max_show = 40
    shown = ordered[:max_show]
    omitted = max(0, len(ordered) - len(shown))
    lines_out = list(shown)
    if omitted:
        lines_out.append(f"[+{omitted} more entries omitted]")
    header = (
        f"[AGYIS:LIST_DIR_COMPACT total={len(ordered)} dirs={len(dirs)} "
        f"files={len(files)} shown={len(shown)} omitted={omitted} spill={spill_path}]"
    )
    return header + "\n" + "\n".join(lines_out)


def _parse_read_board_json(raw_output: str) -> Optional[Tuple[Dict[str, Any], List[Dict[str, Any]]]]:
    stripped = _strip_headers(raw_output).strip()
    if not stripped.startswith("{"):
        return None
    try:
        parsed = json.loads(stripped)
    except (json.JSONDecodeError, ValueError):
        return None
    if not isinstance(parsed, dict) or not isinstance(parsed.get("messages"), list):
        return None
    dedup_msgs: List[Dict[str, Any]] = []
    seen_seqs: set[Any] = set()
    for m in parsed["messages"]:
        if not isinstance(m, dict):
            continue
        seq = m.get("seq")
        if seq is not None and seq in seen_seqs:
            continue
        if seq is not None:
            seen_seqs.add(seq)
        dedup_msgs.append(m)
    return parsed, dedup_msgs


def _compact_read_board(
    raw_output: str,
    spill_path: str,
    parsed_board: Optional[Tuple[Dict[str, Any], List[Dict[str, Any]]]] = None,
) -> str:
    board = parsed_board if parsed_board is not None else _parse_read_board_json(raw_output)
    if board is not None:
        parsed, dedup_msgs = board
        kept = dedup_msgs[-20:]
        omitted = max(0, len(dedup_msgs) - len(kept))
        is_small_fetch = len(dedup_msgs) <= _BOARD_SMALL_FETCH_MAX_MSGS
        tail_full_start = max(0, len(kept) - 2)
        lines_out: List[str] = []
        for idx, m in enumerate(kept):
            text = str(m.get("text") or "").strip()
            limit = _BOARD_SMALL_FETCH_PREVIEW_CHARS if is_small_fetch else (420 if idx >= tail_full_start else 140)
            one_line = " ".join(text.split())
            if len(one_line) > limit:
                one_line = one_line[: limit - 3] + "..."
            lines_out.append(f"#{m.get('seq', '?')} @{m.get('agent', '?')}: {one_line}")
        if parsed.get("note"):
            lines_out.append(f"note: {parsed['note']}")
        header = (
            f"[AGYIS:BOARD_COMPACT head={parsed.get('head', '?')} messages={len(dedup_msgs)} "
            f"shown={len(kept)} omitted={omitted} spill={spill_path}]"
        )
        return header + "\n" + "\n".join(lines_out)

    dedup = list(dict.fromkeys(ln.strip() for ln in raw_output.splitlines() if ln.strip()))
    shown = dedup[-25:]
    header = (
        f"[AGYIS:BOARD_COMPACT messages={len(dedup)} shown={len(shown)} "
        f"omitted={max(0, len(dedup) - len(shown))} spill={spill_path}]"
    )
    return header + "\n" + "\n".join(shown)


def _compact_search_web(raw_output: str, spill_path: str) -> str:
    stripped = raw_output.strip()
    results: List[Tuple[str, str, str]] = []
    if stripped.startswith(("{", "[")):
        try:
            parsed = json.loads(stripped)
            raw_list = parsed if isinstance(parsed, list) else (
                parsed.get("results") or parsed.get("items") or parsed.get("citations") or []
            )
            if isinstance(raw_list, list):
                for item in raw_list:
                    if isinstance(item, dict):
                        url = str(item.get("url") or item.get("link") or item.get("href") or "").strip()
                        title = str(item.get("title") or item.get("name") or "").strip()[:100]
                        snip = " ".join(str(item.get("snippet") or item.get("summary") or item.get("content") or "").split())[:180]
                        if url or title or snip:
                            results.append((title, url, snip))
        except (json.JSONDecodeError, ValueError):
            results = []

    if results:
        seen_urls: set[str] = set()
        unique: List[Tuple[str, str, str]] = []
        for title, url, snip in results:
            key = url.lower() if url else f"{title}|{snip[:40]}"
            if key in seen_urls:
                continue
            seen_urls.add(key)
            unique.append((title, url, snip))

        max_show = 8
        shown = unique[:max_show]
        omitted = max(0, len(unique) - len(shown))
        lines_out = [
            f"- {t or '(untitled)'} | {u} — {s}".strip(" —|")
            for t, u, s in shown
        ]
        if omitted:
            lines_out.append(f"[+{omitted} more results omitted]")
        header = (
            f"[AGYIS:WEB_COMPACT results={len(results)} unique={len(unique)} "
            f"shown={len(shown)} omitted={omitted} spill={spill_path}]"
        )
        return header + "\n" + "\n".join(lines_out)

    raw_lines = [ln.strip() for ln in raw_output.splitlines() if ln.strip()]
    unique_lines = list(dict.fromkeys(raw_lines))
    shown_lines = [ln[:200] for ln in unique_lines[:20]]
    omitted = max(0, len(unique_lines) - len(shown_lines))
    header = (
        f"[AGYIS:WEB_COMPACT lines={len(unique_lines)} shown={len(shown_lines)} "
        f"omitted={omitted} spill={spill_path}]"
    )
    return header + "\n" + "\n".join(shown_lines)


def compact_structured_tool(
    tool_name: str,
    raw_output: str,
    *,
    conv_id: str,
    step_idx: int,
    state_dir: Optional[Path] = None,
    threshold: int = _STRUCTURED_TOOL_THRESHOLD,
) -> Tuple[str, bool]:
    """Compacts `grep_search`, `find_by_name`, `list_dir`, `read_board`, and `search_web`."""
    if tool_name not in STRUCTURED_TOOL_NAMES or len(raw_output) <= threshold:
        return raw_output, False

    parsed_board: Optional[Tuple[Dict[str, Any], List[Dict[str, Any]]]] = None
    if tool_name == "read_board":
        raw_bytes = len(raw_output.encode("utf-8", errors="replace"))
        if raw_bytes <= _BOARD_RAW_PASS_BYTES:
            return raw_output, False
        parsed_board = _parse_read_board_json(raw_output)
        if (
            parsed_board is not None
            and len(parsed_board[1]) <= _BOARD_SMALL_FETCH_MAX_MSGS
            and raw_bytes <= _BOARD_SMALL_FETCH_MAX_BYTES
        ):
            return raw_output, False

    spill_path = _write_restorable_spill(raw_output, tool_name, conv_id, step_idx, state_dir)
    if tool_name == "grep_search":
        compacted = _compact_grep_search(raw_output, spill_path)
    elif tool_name == "find_by_name":
        compacted = _compact_find_by_name(raw_output, spill_path)
    elif tool_name == "list_dir":
        compacted = _compact_list_dir(raw_output, spill_path)
    elif tool_name == "read_board":
        compacted = _compact_read_board(raw_output, spill_path, parsed_board=parsed_board)
    else:
        compacted = _compact_search_web(raw_output, spill_path)

    if len(compacted) < len(raw_output):
        return compacted, True
    return raw_output, False


__all__ = [
    "STRUCTURED_TOOL_NAMES",
    "compact_structured_tool",
    "prune_chrome_devtools",
    "prune_cua_driver",
    "prune_google_workspace",
    "prune_specialized_mcp_payload",
]

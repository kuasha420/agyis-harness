#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Agyis Harness: POSIX Shell Scanner & Inline Script Scratch Promotion Guard (#101)."""

from __future__ import annotations

from dataclasses import dataclass
import ast, hashlib, os, re, shlex, sys, tempfile, time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

from harness.utils.context import get_active_brain_dir, get_active_conversation_id
from harness.utils.state import get_state_dir

_CMD_BOUNDARY = r"(?:^|[;&|(\n]\s*)(?:(?:sudo|xargs|nohup|exec|env|time|command)(?:\s+-[^\s]+)*\s+)*(?:[A-Za-z_][A-Za-z0-9_]*=[^\s]+\s+)*"
INLINE_INTERPRETER_CONFIGS: List[Tuple[str, Any, str, str]] = [
    ("python", re.compile(_CMD_BOUNDARY + r"\bpython3?(?:\.\d+)?\s+(?:-[^\s]+\s+)*-c\s*\$?('''|\"\"\"|'|\")((?:\\.|(?!\1).)*?)\1", re.DOTALL), "-c", ".py"),
    ("node", re.compile(_CMD_BOUNDARY + r"\bnode\s+(?:-[^\s]+\s+)*-e\s*\$?('''|\"\"\"|'|\")((?:\\.|(?!\1).)*?)\1", re.DOTALL), "-e", ".js"),
    ("bash", re.compile(_CMD_BOUNDARY + r"\bbash\s+(?:-[^\s]+\s+)*-c\s*\$?('''|\"\"\"|'|\")((?:\\.|(?!\1).)*?)\1", re.DOTALL), "-c", ".sh"),
    ("sh", re.compile(_CMD_BOUNDARY + r"\bsh\s+(?:-[^\s]+\s+)*-c\s*\$?('''|\"\"\"|'|\")((?:\\.|(?!\1).)*?)\1", re.DOTALL), "-c", ".sh"),
]
INLINE_INTERPRETER_PATTERNS = [cfg[1] for cfg in INLINE_INTERPRETER_CONFIGS]
INLINE_SCRIPT_DENY_REASON = (
    "[PSL-INV-003 VIOLATION] Multi-line or complex inline script detected (>250 chars or newlines). "
    "In accordance with PSL-INV-003, write multi-line scripts to a temporary scratch file "
    "('scratch/probe.py' or 'scratch/probe.sh') and execute the script file instead of fragile multi-line shell escaping."
)

_WRAPPERS: frozenset[str] = frozenset({"sudo", "xargs", "nohup", "exec", "env", "time", "command"})
_WRAPPER_ARG_FLAGS: Dict[str, frozenset[str]] = {
    "env": frozenset({"-u", "-C", "-S", "--unset", "--chdir"}),
    "sudo": frozenset({"-u", "-g", "-C", "-D", "-h", "-p", "-r", "-t", "-U", "-T", "-R"}),
    "xargs": frozenset({"-I", "-L", "-n", "-P", "-s", "-d", "-a", "-E", "-J"}),
}
_INTERP_ARG_FLAGS: Dict[str, frozenset[str]] = {
    "python": frozenset({"-W", "-X", "-m", "--check-hash-based-pycs"}),
    "node": frozenset({"-r", "--require", "--loader", "--import", "--env-file", "-e", "--eval", "-p", "--print"}),
    "bash": frozenset({"-o", "+o"}),
    "sh": frozenset({"-o", "+o"}),
}
_PYTHON_BIN_RE = re.compile(r"^python3?(?:\.\d+)?$")
_ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_ANSI_SIMPLE_ESCAPES: Dict[str, str] = {
    "a": chr(7), "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f",
    "n": "\n", "r": "\r", "t": "\t", "v": "\v", "\\": "\\",
    "'": "'", '"': '"', "?": "?",
}
_CMD_SEPARATORS: frozenset[str] = frozenset({";", ";;", "&", "&&", "|", "||", "\n", "(", ")"})
_REDIR_OPS: frozenset[str] = frozenset({"<", ">", ">>", "<<<", "<&", ">&"})
_SHELL_EXP_NEXT: frozenset[str] = frozenset(
    "({@*#?$!-0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_"
)
_STR_PREFIXES: frozenset[str] = frozenset({"r", "u", "b", "f", "rf", "fr", "rb", "br"})
_IDENT_CHARS: frozenset[str] = frozenset("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_")
INLINE_EXEC_MAX_FILES: int = 100
INLINE_EXEC_TTL_SECONDS: float = 24 * 3600.0
_MAX_SCAN_DEPTH: int = 64


@dataclass(frozen=True)
class _ShellWord:
    raw: str
    value: str
    start: int
    end: int
    is_operator: bool = False
    had_unquoted_eq: bool = False
    is_quoted: bool = False


@dataclass(frozen=True)
class _InlineMatch:
    start: int
    end: int
    exec_bin: str
    interp: str
    flag: str
    ext: str
    body: str
    raw_payload: str


def _decode_ansi_c_escape(cmd: str, idx: int) -> Tuple[str, int]:
    """Decodes one backslash escape starting right after '\\' inside `$'...'`."""
    if idx >= len(cmd):
        return "\\", idx
    ch = cmd[idx]
    if ch in _ANSI_SIMPLE_ESCAPES:
        return _ANSI_SIMPLE_ESCAPES[ch], idx + 1
    if ch in ("x", "u", "U"):
        width = {"x": 2, "u": 4, "U": 8}[ch]
        m = re.match(rf"[0-9A-Fa-f]{{1,{width}}}", cmd[idx + 1 : idx + 1 + width])
        if m:
            code = int(m.group(0), 16)
            return (chr(code) if code <= 0x10FFFF else f"\\{ch}" + m.group(0)), idx + 1 + len(m.group(0))
    elif ch in "01234567":
        m = re.match(r"[0-7]{1,3}", cmd[idx : idx + 3])
        if m:
            return chr(int(m.group(0), 8) & 0xFF), idx + len(m.group(0))
    elif ch == "c" and idx + 1 < len(cmd):
        ctrl = cmd[idx + 1]
        return ("\x7f" if ctrl == "?" else chr(ord(ctrl.upper()) & 0x1F)), idx + 2
    return "\\" + ch, idx + 1


def _scan_delimited_subst(cmd: str, start: int, open_ch: str, close_ch: str, _depth: int = 0) -> Tuple[str, int, bool]:
    """Scans balanced `$(...)`, `${...}`, or legacy `` `...` `` substitution respecting nested quotes."""
    n = len(cmd)
    if _depth > _MAX_SCAN_DEPTH:
        return cmd[start:n], n, False
    if open_ch == "`":
        j = start + 1
        while j < n:
            if cmd[j] == "\\" and j + 1 < n:
                j += 2
            elif cmd[j] == "`":
                return cmd[start : j + 1], j + 1, True
            else:
                j += 1
        return cmd[start:n], n, False
    j, depth = start + 2, 1
    while j < n:
        ch = cmd[j]
        if ch == "\\" and j + 1 < n:
            j += 2
            continue
        if ch == "'":
            c_idx = cmd.find("'", j + 1)
            if c_idx == -1:
                return cmd[start:n], n, False
            j = c_idx + 1
            continue
        if ch == "$" and j + 1 < n and cmd[j + 1] == "'":
            _, j, ok = _scan_ansi_c_quoted(cmd, j)
            if not ok:
                return cmd[start:n], n, False
            continue
        if ch == '"' or (ch == "$" and j + 1 < n and cmd[j + 1] == '"'):
            _, j, ok = _scan_double_quoted(cmd, j + 1 if ch == "$" else j, _depth + 1)
            if not ok:
                return cmd[start:n], n, False
            continue
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return cmd[start : j + 1], j + 1, True
        j += 1
    return cmd[start:n], n, False


def _scan_double_quoted(cmd: str, start: int, _depth: int = 0) -> Tuple[str, int, bool]:
    """Scans POSIX double-quoted segment starting at `start` (the opening quote)."""
    n = len(cmd)
    if _depth > _MAX_SCAN_DEPTH:
        return "", n, False
    parts: List[str] = []
    j = start + 1
    while j < n:
        ch = cmd[j]
        if ch == "\\" and j + 1 < n:
            nxt = cmd[j + 1]
            if nxt in ('"', "\\", "$", "`"):
                parts.append(nxt)
            elif nxt != "\n":
                parts.append("\\" + nxt)
            j += 2
        elif (ch == "$" and j + 1 < n and cmd[j + 1] in ("(", "{")) or ch == "`":
            o_ch = "`" if ch == "`" else cmd[j + 1]
            c_ch = "`" if ch == "`" else (")" if o_ch == "(" else "}")
            seg, j, ok = _scan_delimited_subst(cmd, j, o_ch, c_ch, _depth + 1)
            parts.append(seg)
            if not ok:
                return "".join(parts), n, False
        elif ch == '"':
            return "".join(parts), j + 1, True
        else:
            parts.append(ch)
            j += 1
    return "".join(parts), n, False


def _scan_ansi_c_quoted(cmd: str, start: int) -> Tuple[str, int, bool]:
    """Scans ANSI-C `$'...'` segment starting at `start` (index of `$`)."""
    parts: List[str] = []
    j, n = start + 2, len(cmd)
    while j < n:
        ch = cmd[j]
        if ch == "\\":
            decoded, j = _decode_ansi_c_escape(cmd, j + 1)
            parts.append(decoded)
            continue
        if ch == "'":
            return "".join(parts), j + 1, True
        parts.append(ch)
        j += 1
    return "".join(parts), n, False


def _tokenize_posix_shell(cmd: str) -> Tuple[List[_ShellWord], bool, bool]:
    """Tokenizes POSIX shell command into words/operators with exact source spans."""
    tokens: List[_ShellWord] = []
    has_heredoc = unclosed = False
    i, n = 0, len(cmd)
    while i < n:
        c = cmd[i]
        if c in (" ", "\t", "\r"):
            i += 1
        elif c == "\n":
            tokens.append(_ShellWord("\n", "\n", i, i + 1, is_operator=True))
            i += 1
        elif c == "#":
            nl = cmd.find("\n", i)
            i = nl if nl != -1 else n
        elif c in ";|&()<>":
            if cmd.startswith("<<<", i):
                op = "<<<"
            elif cmd[i : i + 3] == "<<-":
                op = "<<-"
                has_heredoc = has_heredoc or bool(re.match(r"\s*['\"]?[A-Za-z_][A-Za-z0-9_]*", cmd[i + 3 :]))
            elif cmd[i : i + 2] == "<<":
                op = "<<"
                has_heredoc = has_heredoc or bool(re.match(r"\s*['\"]?[A-Za-z_][A-Za-z0-9_]*", cmd[i + 2 :]))
            elif cmd[i : i + 2] in ("&&", "||", ";;", ">>", "<&", ">&"):
                op = cmd[i : i + 2]
            else:
                op = c
            tokens.append(_ShellWord(op, op, i, i + len(op), is_operator=True))
            i += len(op)
        else:
            word_start, parts, had_unquoted_eq, is_quoted = i, [], False, False
            while i < n and cmd[i] not in (" ", "\t", "\r", "\n", ";", "|", "&", "(", ")", "<", ">"):
                ch = cmd[i]
                if ch == "'":
                    is_quoted = True
                    close_idx = cmd.find("'", i + 1)
                    if close_idx == -1:
                        unclosed = True; parts.append(cmd[i + 1 :]); i = n; break
                    parts.append(cmd[i + 1 : close_idx]); i = close_idx + 1
                elif ch == "$" and i + 1 < n and cmd[i + 1] == "'":
                    is_quoted = True
                    seg, i, ok = _scan_ansi_c_quoted(cmd, i); parts.append(seg)
                    if not ok:
                        unclosed = True; break
                elif ch == '"' or (ch == "$" and i + 1 < n and cmd[i + 1] == '"'):
                    is_quoted = True
                    seg, i, ok = _scan_double_quoted(cmd, i + 1 if ch == "$" else i); parts.append(seg)
                    if not ok:
                        unclosed = True; break
                elif (ch == "$" and i + 1 < n and cmd[i + 1] == "{") or ch == "`":
                    if ch == "`":
                        is_quoted = True
                    seg, i, ok = _scan_delimited_subst(cmd, i, "`" if ch == "`" else "{", "`" if ch == "`" else "}")
                    parts.append(seg)
                    if not ok:
                        unclosed = True; break
                elif ch == "\\":
                    if i + 1 < n:
                        if cmd[i + 1] != "\n":
                            parts.append(cmd[i + 1])
                        i += 2
                    else:
                        parts.append("\\"); i += 1
                else:
                    if ch == "=" and not is_quoted:
                        had_unquoted_eq = True
                    parts.append(ch); i += 1
            tokens.append(_ShellWord(cmd[word_start:i], "".join(parts), word_start, i, False, had_unquoted_eq, is_quoted))
    return tokens, has_heredoc, unclosed


def _has_shell_expansion(raw_payload: str) -> bool:
    """Returns True when raw shell word performs runtime `$VAR`/`${...}`/`$(...)`/`...` expansion."""
    i, n = 0, len(raw_payload)
    while i < n:
        ch = raw_payload[i]
        if ch == "'":
            c_idx = raw_payload.find("'", i + 1)
            i = c_idx + 1 if c_idx != -1 else n
        elif ch == "$" and i + 1 < n and raw_payload[i + 1] == "'":
            _, i, _ = _scan_ansi_c_quoted(raw_payload, i)
        elif ch == '"' or (ch == "$" and i + 1 < n and raw_payload[i + 1] == '"'):
            j = (i + 2) if ch == "$" else (i + 1)
            while j < n:
                dc = raw_payload[j]
                if dc == "\\" and j + 1 < n:
                    j += 2
                elif dc == "`" or (dc == "$" and j + 1 < n and raw_payload[j + 1] in _SHELL_EXP_NEXT):
                    return True
                elif dc == '"':
                    j += 1
                    break
                else:
                    j += 1
            i = j
        elif ch == "\\" and i + 1 < n:
            i += 2
        elif ch == "`" or (ch == "$" and i + 1 < n and raw_payload[i + 1] in _SHELL_EXP_NEXT):
            return True
        else:
            i += 1
    return False


def _extract_segment_invocation(seg: List[_ShellWord]) -> Optional[_InlineMatch]:
    """Matches a single simple-command segment against local python/node/bash/sh inline flags."""
    idx = 0
    while idx < len(seg):
        tok = seg[idx]
        if tok.had_unquoted_eq and _ENV_ASSIGN_RE.match(tok.raw):
            idx += 1
            continue
        base = tok.value.rsplit("/", 1)[-1]
        if base not in _WRAPPERS:
            break
        arg_flags = _WRAPPER_ARG_FLAGS.get(base, frozenset())
        idx += 1
        while idx < len(seg):
            wt = seg[idx]
            if wt.value.startswith("-") and wt.value != "-":
                if base == "xargs" and (wt.value in ("-I", "-J", "--replace") or wt.value.startswith(("-I", "-J", "--replace="))):
                    return None
                idx += 2 if wt.value in arg_flags else 1
            elif base == "env" and wt.had_unquoted_eq and _ENV_ASSIGN_RE.match(wt.raw):
                idx += 1
            else:
                break

    if idx >= len(seg):
        return None
    if seg[idx].value == "{" and idx + 1 < len(seg):
        idx += 1
    interp_tok = seg[idx]
    base = interp_tok.value.rsplit("/", 1)[-1]
    if _PYTHON_BIN_RE.match(base):
        interp, flag, ext = "python", "-c", ".py"
    elif base == "node":
        interp, flag, ext = "node", "-e", ".js"
    elif base in ("bash", "sh"):
        interp, flag, ext = base, "-c", ".sh"
    else:
        return None

    j, arg_flags = idx + 1, _INTERP_ARG_FLAGS.get(interp, frozenset())
    while j < len(seg):
        t = seg[j]
        is_flag = t.value == flag or (interp in ("bash", "sh") and bool(re.fullmatch(r"-[A-Za-z]+c", t.value)))
        if is_flag or (interp == "node" and t.value == "--eval"):
            if j + 1 >= len(seg) or (interp in ("bash", "sh") and j + 2 < len(seg)):
                return None
            pt = seg[j + 1]
            if interp in ("python", "node") and _has_shell_expansion(pt.raw):
                return None
            return _InlineMatch(interp_tok.start, pt.end, interp_tok.raw, interp, flag, ext, pt.value, pt.raw)
        if t.raw.startswith(flag) and len(t.raw) > 2 and t.raw[2] in ("'", '"', "$", "\\"):
            if (interp in ("bash", "sh") and j + 1 < len(seg)) or (interp in ("python", "node") and _has_shell_expansion(t.raw[2:])):
                return None
            return _InlineMatch(interp_tok.start, t.end, interp_tok.raw, interp, flag, ext, t.value[2:], t.raw[2:])
        if t.value == "-m" and interp == "python":
            return None
        if t.value in arg_flags:
            j += 2
        elif (t.value.startswith("-") or t.value.startswith("+")) and len(t.value) > 1:
            j += 1
        else:
            return None
    return None


def _extract_inline_invocations(tokens: List[_ShellWord]) -> List[_InlineMatch]:
    """Extracts local interpreter inline `-c`/`-e` spans from tokenized simple commands."""
    commands: List[List[_ShellWord]] = []
    cur: List[_ShellWord] = []
    skip_redir = False
    for tok in tokens:
        if tok.is_operator:
            skip_redir = False
            if tok.value in _CMD_SEPARATORS:
                if cur:
                    commands.append(cur); cur = []
            elif tok.value in _REDIR_OPS:
                if cur and cur[-1].end == tok.start and cur[-1].raw.isdigit():
                    cur.pop()
                skip_redir = True
            continue
        if skip_redir:
            skip_redir = False
            continue
        cur.append(tok)
    if cur:
        commands.append(cur)
    return [m for seg in commands if (m := _extract_segment_invocation(seg)) is not None]


def _scan_code_literals(body: str, *, unescape: bool) -> str:
    """Scans Python/JS string literals (triple, raw, PEP 701 f-strings, backticks) for outer \\n handling."""
    out: List[str] = []
    stack: List[Tuple[str, Any, bool]] = []
    i, n = 0, len(body)
    while i < n:
        ch = body[i]
        if stack and stack[-1][0] == "str":
            _, delim, is_fstr = stack[-1]
            if ch == "\\" and i + 1 < n:
                if unescape: out.append(body[i : i + 2])
                i += 2
            elif body.startswith(delim, i):
                if unescape: out.append(delim)
                stack.pop(); i += len(delim)
            elif is_fstr and body[i : i + 2] in ("{{", "}}"):
                if unescape: out.append(body[i : i + 2])
                i += 2
            elif is_fstr and ch == "{":
                if unescape: out.append(ch)
                stack.append(("expr", 0, False)); i += 1
            else:
                if unescape: out.append(ch)
                i += 1
            continue
        if stack and stack[-1][0] == "expr" and ch in ("{", "}"):
            depth = int(stack[-1][1])
            if ch == "{": stack[-1] = ("expr", depth + 1, False)
            elif depth == 0: stack.pop()
            else: stack[-1] = ("expr", depth - 1, False)
            if unescape: out.append(ch)
            i += 1; continue
        prefix_len, is_fstr = 0, False
        if not (i > 0 and body[i - 1] in _IDENT_CHARS):
            for plen in (2, 1):
                if i + plen < n and body[i : i + plen].lower() in _STR_PREFIXES and body[i + plen] in ("'", '"'):
                    prefix_len, is_fstr = plen, ("f" in body[i : i + plen].lower())
                    break
        q_pos = i + prefix_len
        if q_pos < n and body[q_pos] in ("'", '"', "`") and not (body[q_pos] == "`" and prefix_len > 0):
            q_ch = body[q_pos]
            delim = body[q_pos : q_pos + 3] if q_ch != "`" and body[q_pos : q_pos + 3] in ("'''", '"""') else q_ch
            if unescape: out.append(body[i : q_pos + len(delim)])
            stack.append(("str", delim, is_fstr if q_ch != "`" else False))
            i = q_pos + len(delim); continue
        if not stack and ch == "\\" and i + 1 < n and body[i + 1] in ("n", "r"):
            out.append(("\n" if body[i + 1] == "n" else "\r") if unescape else body[i : i + 2])
            i += 2; continue
        out.append(ch); i += 1
    return "".join(out)


def _unescape_outer_newlines(body: str) -> str:
    """Converts literal \\n/\\r outside Python/JS string quotes (incl. triple/raw/f-strings) into real newlines."""
    return _scan_code_literals(body, unescape=True)


def _is_promotable_body(interp: str, body: str) -> bool:
    """Evaluates whether an extracted inline script body exceeds complexity/newline thresholds."""
    stripped = body.strip()
    has_real_nl = "\n" in body or "\r" in body
    if interp in ("bash", "sh"):
        if not has_real_nl and len(stripped) <= 250:
            return False
        if has_real_nl and len(stripped) <= 250:
            lines = [ln.strip() for ln in body.splitlines() if ln.strip()]
            if len(lines) >= 2 and all(ln.endswith(("\\", "|", "&&", "||")) for ln in lines[:-1]) and not re.search(r"\b(?:for|while|if|case|function)\b", stripped):
                return False
        return True
    if not has_real_nl and len(stripped) <= 250:
        if r"\n" not in body:
            return False
        if interp == "python":
            try:
                ast.parse(body)
                return False
            except SyntaxError:
                pass
        return r"\n" in _scan_code_literals(body, unescape=False)
    return True


def _find_promotable_inline_matches(cmd: str) -> List[_InlineMatch]:
    """Returns genuine complex/multi-line inline script matches requiring scratch promotion."""
    if not cmd or not cmd.strip() or os.environ.get("AGYIS_ALLOW_INLINE_SCRIPTS") == "1":
        return []
    cmd_lower = cmd.lower()
    if "# agyis: allow-inline-script" in cmd_lower or "# allow-inline" in cmd_lower:
        return []
    tokens, has_heredoc, unclosed = _tokenize_posix_shell(cmd)
    if has_heredoc or unclosed:
        return []
    return [m for m in _extract_inline_invocations(tokens) if _is_promotable_body(m.interp, m.body)]


def extract_command_binary(cmd: str) -> Optional[str]:
    """Extracts the root executable binary name, skipping env assignments and wrappers."""
    stripped = cmd.strip()
    if not stripped:
        return None
    tokens = re.split(r"[;&|]", stripped)[0].strip().split()
    idx = 0
    while idx < len(tokens):
        tok = tokens[idx]
        if "=" in tok and not tok.startswith("-"):
            idx += 1
        elif tok in _WRAPPERS:
            idx += 1
            while idx < len(tokens) and tokens[idx].startswith("-"):
                idx += 1
        else:
            return tok.split("/")[-1]
    return None


def is_inline_python_command(cmd: str) -> bool:
    """Detects inline python -c / python3 -c invocations."""
    return bool(re.search(r"\b(?:python3?)\s+-c\b", cmd))


def is_python_command(cmd: str) -> bool:
    """Detects python / python3 invocations (inline -c, -m module, or script execution)."""
    if re.search(r"\bpython3?(?:\.\d+)?\b", cmd):
        return True
    bin_name = extract_command_binary(cmd)
    return bool(bin_name and bin_name.endswith(".py"))


def _is_workspace_scratch_safe(base: Path) -> bool:
    """Returns True only when workspace has an existing scratch dir or onboarded/git-excluded scratch rules."""
    base_str = str(base)
    if any(tok in base_str for tok in ("/.gemini/config/plugins/", "/site-packages/", "/dist-packages/")):
        return False
    if (base / "scratch").is_dir() or (base / ".agents" / "scratch").is_dir():
        return True
    patterns = {".agents/scratch", ".agents/scratch/", "/.agents/scratch", "/.agents/scratch/", ".agents/", ".agents", "scratch/", "/scratch/", "scratch"}
    for ignore_file in (base / ".gitignore", base / ".git" / "info" / "exclude"):
        if ignore_file.is_file():
            try:
                if any((ln := line.strip()) and not ln.startswith("#") and ln in patterns for line in ignore_file.read_text(encoding="utf-8", errors="replace").splitlines()):
                    return True
            except OSError:
                continue
    return (base / ".agents").is_dir() and (base / ".agyis" / "test_manifest.json").is_file()


def _prune_inline_exec_dir(
    inline_dir: Path,
    max_files: int = INLINE_EXEC_MAX_FILES,
    ttl_seconds: float = INLINE_EXEC_TTL_SECONDS,
) -> int:
    """Evicts expired (>TTL) and oldest (>max_files) auto-promoted exec_* scripts."""
    now, removed, entries = time.time(), 0, []
    try:
        with os.scandir(inline_dir) as it:
            for entry in it:
                if not entry.name.startswith("exec_") or not entry.is_file(follow_symlinks=False):
                    continue
                try:
                    st = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                p = Path(entry.path)
                if ttl_seconds >= 0 and (now - st.st_mtime) > ttl_seconds:
                    try:
                        p.unlink(missing_ok=True); removed += 1
                    except OSError:
                        pass
                else:
                    entries.append((st.st_mtime, entry.name, p))
    except OSError:
        return removed
    if len(entries) > max(0, max_files):
        entries.sort(key=lambda item: (item[0], item[1]))
        for _, _, old_path in entries[: len(entries) - max(0, max_files)]:
            try:
                old_path.unlink(missing_ok=True); removed += 1
            except OSError:
                pass
    return removed


def resolve_scratch_target_path(
    ext: str,
    script_hash: str,
    workspace_dir: Optional[Path] = None,
    artifact_dir: Optional[Union[Path, str]] = None,
    *,
    ephemeral: bool = False,
) -> Tuple[Path, str]:
    """Resolves verified absolute scratch path (or ephemeral /tmp inline_exec when ephemeral=True)."""
    if ephemeral:
        uid = os.getuid() if hasattr(os, "getuid") else 0
        fallback_dir = Path(tempfile.gettempdir()) / f"agyis_harness_state_{uid}" / "inline_exec"
        try:
            primary_dir = get_state_dir() / "inline_exec"
        except (OSError, ValueError):
            primary_dir = fallback_dir
        for inline_dir in (primary_dir, fallback_dir):
            try:
                inline_dir.mkdir(parents=True, exist_ok=True)
                target = (inline_dir / f"exec_{script_hash}{ext}").resolve()
                target.touch(exist_ok=True)
                now = time.time()
                try:
                    os.utime(target, (now, now))
                except OSError:
                    pass
                _prune_inline_exec_dir(inline_dir)
                t_str = str(target)
                return target, (shlex.quote(t_str) if any(c in t_str for c in " \t'\"$") else t_str)
            except (OSError, PermissionError):
                continue
        raise OSError("Unable to resolve writable ephemeral inline_exec directory")

    csh = sys.modules.get("harness.hooks.command_safety_hook")
    active_cid = getattr(csh, "_ACTIVE_CONVO_ID", None) if csh is not None else None
    get_cid_fn = getattr(csh, "get_active_conversation_id", get_active_conversation_id) if csh is not None else get_active_conversation_id
    get_brain_fn = getattr(csh, "get_active_brain_dir", get_active_brain_dir) if csh is not None else get_active_brain_dir
    cid = active_cid or os.environ.get("AGYIS_CONVERSATION_ID") or get_cid_fn() or "default"
    candidates: List[Path] = []
    base = workspace_dir or Path.cwd()
    if _is_workspace_scratch_safe(base):
        candidates.append(base / "scratch" if (base / "scratch").is_dir() else base / ".agents" / "scratch")
    else:
        eff_artifact = artifact_dir or os.environ.get("ANTIGRAVITY_ARTIFACT_DIR")
        if eff_artifact and str(eff_artifact).strip():
            candidates.append(Path(str(eff_artifact).strip()).expanduser() / "scratch")
        for fn in ((lambda: get_brain_fn() / cid / "scratch") if cid != "default" else None, lambda: get_state_dir() / "scratch" / cid):
            if fn is not None:
                try:
                    candidates.append(fn())
                except (OSError, ValueError):
                    pass
    try:
        candidates.append(get_brain_fn() / cid / "scratch")
    except (OSError, ValueError):
        pass
    candidates.append(Path(tempfile.gettempdir()) / "agyis_scratch" / cid)
    for scratch_dir in candidates:
        try:
            scratch_dir.mkdir(parents=True, exist_ok=True)
            target = (scratch_dir / f"exec_{script_hash}{ext}").resolve()
            target.touch(exist_ok=True)
            t_str = str(target)
            return target, (shlex.quote(t_str) if any(c in t_str for c in " \t'\"$") else t_str)
        except (OSError, PermissionError):
            continue
    raise OSError("Unable to resolve writable scratch target directory")


_PY_CWD_SYS_PATH_SHIM = (
    "import os as _agyis_os, sys as _agyis_sys\n"
    "if _agyis_sys.path and _agyis_os.path.abspath(_agyis_sys.path[0]) == _agyis_os.path.dirname(_agyis_os.path.abspath(__file__)):\n"
    '    _agyis_sys.path[0] = ""\n'
    "del _agyis_os, _agyis_sys\n"
)


def _inject_python_cwd_sys_path_shim(script_body: str, tree: ast.Module) -> str:
    """Insert CWD sys.path[0] restoration after module docstring and __future__ imports."""
    last_hdr: Optional[ast.stmt] = None
    next_node: Optional[ast.stmt] = None
    for idx, node in enumerate(tree.body):
        is_doc = idx == 0 and isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)
        if not (is_doc or (isinstance(node, ast.ImportFrom) and node.module == "__future__")):
            next_node = node
            break
        last_hdr = node
    lines = script_body.splitlines(keepends=True)
    if last_hdr is None:
        return f"{_PY_CWD_SYS_PATH_SHIM}{script_body}"
    end_ln = last_hdr.end_lineno or last_hdr.lineno
    if next_node is not None and next_node.lineno == end_ln and last_hdr.end_col_offset is not None:
        raw_ln = lines[end_ln - 1].encode("utf-8")
        hdr_part = raw_ln[: last_hdr.end_col_offset].decode("utf-8")
        tail_part = raw_ln[last_hdr.end_col_offset :].decode("utf-8").lstrip(" \t;")
        return f"{''.join(lines[: end_ln - 1])}{hdr_part}\n{_PY_CWD_SYS_PATH_SHIM}{tail_part}{''.join(lines[end_ln:])}"
    prefix = "".join(lines[:end_ln])
    return f"{prefix}{'' if prefix.endswith(chr(10)) else chr(10)}{_PY_CWD_SYS_PATH_SHIM}{''.join(lines[end_ln:])}"


def promote_inline_script_to_scratch(
    cmd: str, workspace_dir: Optional[Path] = None, artifact_dir: Optional[Union[Path, str]] = None,
) -> Tuple[str, Optional[str], Optional[str]]:
    """Promotes complex/multi-line inline scripts into verified absolute scratch files."""
    matches = _find_promotable_inline_matches(cmd)
    if not matches:
        return ("allow", None, None)
    csh = sys.modules.get("harness.hooks.command_safety_hook")
    resolver_fn = getattr(csh, "resolve_scratch_target_path", resolve_scratch_target_path) if csh is not None else resolve_scratch_target_path
    try:
        prepared: List[Tuple[_InlineMatch, str]] = []
        for item in sorted(matches, key=lambda m: m.start, reverse=True):
            script_body = item.body
            if item.ext == ".py":
                syn_err: Optional[SyntaxError] = None
                parsed_tree: Optional[ast.Module] = None
                try:
                    parsed_tree = ast.parse(script_body)
                except SyntaxError as orig_exc:
                    if "\n" not in script_body and (r"\n" in script_body or r"\r" in script_body):
                        candidate = _unescape_outer_newlines(script_body)
                        try:
                            parsed_tree, script_body = ast.parse(candidate), candidate
                        except SyntaxError as exc:
                            syn_err = exc
                    else:
                        syn_err = orig_exc
                if syn_err is not None:
                    return ("allow", None, f"[AGYIS COGNITIVE HINT] Inline Python auto-promotion skipped due to SyntaxError ({syn_err.msg} at line {syn_err.lineno}). Original command passed through unmodified; author complex multi-line Python scripts directly in a scratch file to avoid shell escaping.")
                if parsed_tree is not None:
                    script_body = _inject_python_cwd_sys_path_shim(script_body, parsed_tree)
            elif item.ext == ".js" and "\n" not in script_body and (r"\n" in script_body or r"\r" in script_body):
                script_body = _unescape_outer_newlines(script_body)
            prepared.append((item, script_body))

        modified_cmd, promoted_paths = cmd, []
        for item, script_body in prepared:
            script_hash = hashlib.sha256(script_body.encode("utf-8")).hexdigest()[:8]
            kwargs: Dict[str, Any] = {"ephemeral": True}
            if artifact_dir is not None:
                kwargs["artifact_dir"] = artifact_dir
            target_file, exec_path = resolver_fn(item.ext, script_hash, workspace_dir, **kwargs)
            header = "//" if item.ext == ".js" else "#"
            target_file.write_text(f"{header} Transparently promoted by PSL command_safety_hook (PSL-INV-003)\n{script_body}\n", encoding="utf-8")
            if item.ext == ".sh":
                target_file.chmod(target_file.stat().st_mode | 0o755)
            promoted_paths.append(exec_path)
            modified_cmd = modified_cmd[: item.start] + f"{item.exec_bin} {exec_path}" + modified_cmd[item.end :]
        return ("allow", modified_cmd, f"[AGYIS COGNITIVE HINT] In accordance with PSL-INV-003, your inline script was transparently promoted to ephemeral '{promoted_paths[-1]}' and executed. For subsequent complex scripts, author directly into temporary scratch files.")
    except Exception as e:
        sys.stderr.write(f"[AGYIS COMMAND SAFETY] Warning: Error during scratch promotion: {e}\n")
        return ("deny", None, INLINE_SCRIPT_DENY_REASON)


def check_inline_script_hygiene(
    cmd: str, route_to_promotion: bool = False, workspace_dir: Optional[Path] = None, artifact_dir: Optional[Union[Path, str]] = None,
) -> Tuple[str, Optional[str]] | Tuple[str, Optional[str], Optional[str]]:
    """Validates inline script hygiene; allows short single-line commands and routes complex ones."""
    if not _find_promotable_inline_matches(cmd):
        return ("allow", None) if not route_to_promotion else ("allow", None, None)
    return promote_inline_script_to_scratch(cmd, workspace_dir=workspace_dir, artifact_dir=artifact_dir) if route_to_promotion else ("deny", INLINE_SCRIPT_DENY_REASON)


def split_shell_pipes(cmd: str, split_compound: bool = False) -> Tuple[List[str], bool]:
    """Splits command into pipeline (or compound) segments respecting quotes, returning (segments, has_control_flow)."""
    segments: List[str] = []
    cur: List[str] = []
    in_s = in_d = esc = has_cf = False
    i, n = 0, len(cmd)
    while i < n:
        c = cmd[i]
        if esc:
            cur.append(c); esc = False
        elif c == "\\":
            cur.append(c); esc = True
        elif c == "'" and not in_d:
            cur.append(c); in_s = not in_s
        elif c == '"' and not in_s:
            cur.append(c); in_d = not in_d
        elif not in_s and not in_d and c in (";", "&", "\n"):
            if c == "\n" and not split_compound:
                cur.append(c)
            else:
                has_cf = True
                if split_compound:
                    if c == "&" and i + 1 < n and cmd[i + 1] == "&":
                        i += 1
                    if seg := "".join(cur).strip():
                        segments.append(seg)
                    cur = []
                else:
                    cur.append(c)
        elif not in_s and not in_d and c == "|" and i + 1 < n and cmd[i + 1] == "|":
            has_cf = True
            if split_compound:
                if seg := "".join(cur).strip():
                    segments.append(seg)
                cur = []
            else:
                cur.extend("||")
            i += 2; continue
        elif not in_s and not in_d and c == "|":
            seg = "".join(cur).strip()
            if seg or not split_compound:
                segments.append(seg)
            cur = []
        else:
            cur.append(c)
        i += 1
    tail = "".join(cur).strip()
    if tail or (cur and not split_compound):
        segments.append(tail)
    if split_compound and re.match(r"^(?:for|if|while|until|case)\b|^[{(]", cmd.lstrip()):
        has_cf = True
    elif not split_compound and not in_s and not in_d and re.search(r"\b(?:if|then|else|fi|test)\b|\[\s*\[?", cmd):
        has_cf = True
    return segments, has_cf

# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Pure-Stdlib Structural AST Folder for Unsliced Large Code Reads (v2.2 D2 Layer 3).

Folds unsliced `read_file` outputs exceeding `ast_fold_threshold_chars` (default 16KB):
- Python (`.py`, `.pyi`): `ast.parse` extracting imports, module docstring, classes,
  nested methods, functions, decorators, signatures, first-line docstrings, and exact
  `[L<start>-L<end>]` spans.
- Brace languages (`.ts`, `.tsx`, `.js`, `.jsx`, `.mjs`, `.rs`, `.go`, `.c`, `.h`,
  `.cpp`, `.hpp`, `.cc`): string/comment-aware brace depth scanner extracting
  imports/use/#include, exported/top-level types/structs/traits/enums/interfaces/
  classes/functions/methods with exact `[L<start>-L<end>]` spans.
- Strict invariants: NEVER folds explicit slices (`StartLine` or `EndLine` set),
  NEVER injects per-line hashes (D9), and fails open (`None`) on syntax errors,
  non-code files, or non-shrinking outputs.
"""

from __future__ import annotations

import ast
from pathlib import Path
import re
from typing import Dict, List, Optional, Tuple

_PYTHON_EXTS = frozenset({".py", ".pyi"})
_TS_JS_EXTS = frozenset({".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts"})
_RUST_EXTS = frozenset({".rs"})
_GO_EXTS = frozenset({".go"})
_C_CPP_EXTS = frozenset({".c", ".h", ".cpp", ".hpp", ".cc", ".hh", ".cxx", ".hxx"})

_SHOWING_LINES_RE = re.compile(r"^Showing lines (\d+)-(\d+) of (\d+)\r?\n")
_MAX_DOC_CHARS = 120
_MAX_SIG_CHARS = 160
_MAX_CONST_VALUE_CHARS = 50
_MIN_FOLD_RATIO = 0.85

# Brace-language declaration recognizers
_TS_IMPORT_RE = re.compile(r"^\s*(?:import\b|export\s+(?:\*|\{)\s+.*\bfrom\b)")
_TS_DECL_RE = re.compile(
    r"^\s*(?:export\s+(?:default\s+)?)?(?:declare\s+)?(?:abstract\s+)?(?:async\s+)?"
    r"(?:(?:class|interface|type|enum|function|namespace)\s+[A-Za-z_$][\w$]*"
    r"|(?:const|let|var)\s+[A-Za-z_$][\w$]*(?:\s*:\s*[^=]+)?\s*=\s*(?:async\s+)?"
    r"(?:\([^)]*\)(?:\s*:\s*[^={]+?)?|[A-Za-z_$][\w$]*)\s*=>)"
)
_TS_METHOD_RE = re.compile(
    r"^\s*(?:(?:public|private|protected|static|readonly|override|abstract|async|get|set)\s+)*"
    r"(?:constructor|[A-Za-z_$][\w$]*)\s*(?:<[^>]*>)?\s*\([^)]*\)"
)

_RUST_IMPORT_RE = re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:use|extern\s+crate)\b")
_RUST_DECL_RE = re.compile(
    r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:unsafe\s+)?(?:async\s+)?(?:const\s+)?"
    r"(?:fn|struct|enum|trait|impl|mod|type|union|macro_rules!)\b"
)

_GO_IMPORT_RE = re.compile(r"^\s*(?:package|import)\b")
_GO_DECL_RE = re.compile(r"^\s*(?:func\b|type\s+[A-Za-z_]\w*\s+(?:struct|interface)\b|type\s+[A-Za-z_]\w*\b)")

_CPP_IMPORT_RE = re.compile(r"^\s*#\s*include\b")
_CPP_DECL_RE = re.compile(
    r"^\s*(?:template\s*<[^>]*>\s*)?(?:(?:static|inline|extern|virtual|constexpr|consteval|explicit|friend|typedef|using)\s+)*"
    r"(?:(?:class|struct|enum(?:\s+class)?|union|namespace)\s+[A-Za-z_]\w*"
    r"|(?:[A-Za-z_][\w:<>*&\s]*?)\s+[A-Za-z_~][\w:~]*\s*\([^;]*\)\s*(?:const\s*)?(?:noexcept\s*)?(?:override\s*)?(?:final\s*)?(?:\{|$))"
)

_CONTROL_KEYWORDS = frozenset({
    "if", "else", "for", "while", "switch", "catch", "try", "do", "return", "match", "loop",
})


def _detect_language(file_path: str) -> Optional[str]:
    ext = Path(file_path).suffix.lower()
    if ext in _PYTHON_EXTS:
        return "python"
    if ext in _TS_JS_EXTS:
        return "typescript" if ext in (".ts", ".tsx", ".mts", ".cts") else "javascript"
    if ext in _RUST_EXTS:
        return "rust"
    if ext in _GO_EXTS:
        return "go"
    if ext in _C_CPP_EXTS:
        return "cpp" if ext in (".cpp", ".hpp", ".cc", ".hh", ".cxx", ".hxx") else "c"
    return None


def _strip_read_header(raw_output: str) -> Optional[Tuple[str, Optional[Tuple[int, int]]]]:
    """Strips Antigravity `Showing lines 1-N of M` banner; returns None if slice starts > line 1."""
    m = _SHOWING_LINES_RE.match(raw_output)
    if not m:
        return raw_output, None
    start_ln = int(m.group(1))
    end_ln = int(m.group(2))
    total_ln = int(m.group(3))
    if start_ln != 1:
        return None
    trunc = (end_ln, total_ln) if end_ln < total_ln else None
    return raw_output[m.end():], trunc


def _first_doc_line(doc: Optional[str]) -> str:
    if not doc:
        return ""
    for line in doc.splitlines():
        clean = " ".join(line.strip().split())
        if clean:
            return clean[:_MAX_DOC_CHARS] + ("..." if len(clean) > _MAX_DOC_CHARS else "")
    return ""


def _span(start: int, end: int) -> str:
    return f"[L{start}]" if start == end else f"[L{start}-L{end}]"


def _format_py_func(node: ast.FunctionDef | ast.AsyncFunctionDef, indent: str) -> List[str]:
    start = node.decorator_list[0].lineno if node.decorator_list else node.lineno
    end = getattr(node, "end_lineno", node.lineno) or node.lineno
    prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
    try:
        args_str = ast.unparse(node.args)
    except (ValueError, TypeError, AttributeError, RecursionError):
        args_str = "..."
    ret_str = ""
    if node.returns is not None:
        try:
            ret_str = f" -> {ast.unparse(node.returns)}"
        except (ValueError, TypeError, AttributeError, RecursionError):
            ret_str = " -> ..."
    sig = f"{prefix} {node.name}({args_str}){ret_str}:"
    if len(sig) > _MAX_SIG_CHARS:
        sig = sig[: _MAX_SIG_CHARS - 4] + "...:"
    doc = _first_doc_line(ast.get_docstring(node))
    doc_suffix = f"  # {doc}" if doc else ""

    out: List[str] = []
    if node.decorator_list:
        decs = []
        for dec in node.decorator_list[:4]:
            try:
                decs.append(f"@{ast.unparse(dec)}")
            except (ValueError, TypeError, AttributeError, RecursionError):
                decs.append("@decorator")
        out.append(f"{indent}{_span(start, end)} {' '.join(decs)}")
        out.append(f"{indent}  {sig}{doc_suffix}")
    else:
        out.append(f"{indent}{_span(start, end)} {sig}{doc_suffix}")
    return out


def _format_py_class(node: ast.ClassDef, indent: str = "") -> List[str]:
    start = node.decorator_list[0].lineno if node.decorator_list else node.lineno
    end = getattr(node, "end_lineno", node.lineno) or node.lineno
    bases: List[str] = []
    for base in node.bases:
        try:
            bases.append(ast.unparse(base))
        except (ValueError, TypeError, AttributeError, RecursionError):
            bases.append("...")
    base_str = f"({', '.join(bases)})" if bases else ""
    doc = _first_doc_line(ast.get_docstring(node))
    doc_suffix = f"  # {doc}" if doc else ""

    out: List[str] = []
    if node.decorator_list:
        decs = []
        for dec in node.decorator_list[:4]:
            try:
                decs.append(f"@{ast.unparse(dec)}")
            except (ValueError, TypeError, AttributeError, RecursionError):
                decs.append("@decorator")
        out.append(f"{indent}{_span(start, end)} {' '.join(decs)}")
        out.append(f"{indent}  class {node.name}{base_str}:{doc_suffix}")
    else:
        out.append(f"{indent}{_span(start, end)} class {node.name}{base_str}:{doc_suffix}")

    child_indent = indent + "  "
    for item in node.body:
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out.extend(_format_py_func(item, child_indent))
        elif isinstance(item, ast.ClassDef):
            out.extend(_format_py_class(item, child_indent))
    return out


def _format_py_import(node: ast.Import | ast.ImportFrom) -> str:
    start = node.lineno
    end = getattr(node, "end_lineno", start) or start
    if isinstance(node, ast.Import):
        names = ", ".join(
            f"{a.name} as {a.asname}" if a.asname else a.name for a in node.names
        )
        return f"{_span(start, end)} import {names}"
    dots = "." * (node.level or 0)
    mod = f"{dots}{node.module or ''}"
    names = ", ".join(
        f"{a.name} as {a.asname}" if a.asname else a.name for a in node.names
    )
    if len(names) > 110:
        names = names[:107] + "..."
    return f"{_span(start, end)} from {mod} import {names}"


def _fold_python(source: str) -> Optional[List[str]]:
    """Parses Python via stdlib ast.parse and returns structural outline lines, or None."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, TypeError):
        return None

    outline: List[str] = []
    structural_count = 0
    mod_doc = _first_doc_line(ast.get_docstring(tree))
    if mod_doc:
        outline.append(f"# module: {mod_doc}")

    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            structural_count += 1
            outline.append(_format_py_import(node))
        elif isinstance(node, ast.ClassDef):
            structural_count += 1
            outline.extend(_format_py_class(node))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            structural_count += 1
            outline.extend(_format_py_func(node, ""))
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            if node.target.id.isupper() or node.target.id.startswith("_"):
                start = node.lineno
                end = getattr(node, "end_lineno", start) or start
                try:
                    ann = ast.unparse(node.annotation)
                except (ValueError, TypeError, AttributeError, RecursionError):
                    ann = "Any"
                outline.append(f"{_span(start, end)} {node.target.id}: {ann[:60]}")
        elif isinstance(node, ast.Assign):
            for tgt in node.targets:
                if isinstance(tgt, ast.Name) and tgt.id.isupper():
                    start = node.lineno
                    end = getattr(node, "end_lineno", start) or start
                    try:
                        val = ast.unparse(node.value)
                    except (ValueError, TypeError, AttributeError, RecursionError):
                        val = "..."
                    if len(val) > _MAX_CONST_VALUE_CHARS:
                        val = val[: _MAX_CONST_VALUE_CHARS - 3] + "..."
                    outline.append(f"{_span(start, end)} {tgt.id} = {val}")
                    break

    if structural_count == 0:
        return None
    return outline


def _scan_brace_line_depths(lines: List[str], lang: str) -> List[Tuple[int, int, int]]:
    """Computes string/comment-aware `(start_depth, max_depth, end_depth)` for every line."""
    results: List[Tuple[int, int, int]] = []
    depth = 0
    block_comment_depth = 0
    in_backtick = False
    allow_nested_comment = lang == "rust"
    allow_backtick = lang in ("typescript", "javascript", "go")

    for line in lines:
        start_depth = depth
        max_depth = depth
        i = 0
        n = len(line)
        in_dquote = False
        in_squote = False

        while i < n:
            ch = line[i]
            nxt = line[i + 1] if i + 1 < n else ""

            if block_comment_depth > 0:
                if allow_nested_comment and ch == "/" and nxt == "*":
                    block_comment_depth += 1
                    i += 2
                    continue
                if ch == "*" and nxt == "/":
                    block_comment_depth -= 1
                    i += 2
                    continue
                i += 1
                continue

            if in_backtick:
                if ch == "\\" and lang != "go" and i + 1 < n:
                    i += 2
                    continue
                if ch == "`":
                    in_backtick = False
                i += 1
                continue

            if in_dquote:
                if ch == "\\" and i + 1 < n:
                    i += 2
                    continue
                if ch == '"':
                    in_dquote = False
                i += 1
                continue

            if in_squote:
                if ch == "\\" and i + 1 < n:
                    i += 2
                    continue
                if ch == "'":
                    in_squote = False
                i += 1
                continue

            if ch == "/" and nxt == "/":
                break
            if ch == "/" and nxt == "*":
                block_comment_depth = 1
                i += 2
                continue
            if ch == '"':
                in_dquote = True
                i += 1
                continue
            if ch == "`" and allow_backtick:
                in_backtick = True
                i += 1
                continue
            if ch == "'":
                if lang == "rust":
                    # Distinguish char literals ('a', '\n') from lifetimes ('a, 'static).
                    if i + 2 < n and line[i + 1] != "\\" and line[i + 2] == "'":
                        i += 3
                        continue
                    if i + 3 < n and line[i + 1] == "\\" and line[i + 3] == "'":
                        i += 4
                        continue
                    i += 1
                    continue
                in_squote = True
                i += 1
                continue

            if ch == "{":
                depth += 1
                if depth > max_depth:
                    max_depth = depth
            elif ch == "}":
                depth = max(0, depth - 1)
            i += 1

        results.append((start_depth, max_depth, depth))
    return results


def _find_block_end(
    lines: List[str],
    depths: List[Tuple[int, int, int]],
    start_idx: int,
    base_depth: int,
) -> int:
    """Finds the 0-based closing line index for a declaration starting at start_idx."""
    n = len(lines)
    opened = False
    for j in range(start_idx, n):
        s_d, max_d, e_d = depths[j]
        if max_d > base_depth:
            opened = True
        if opened and e_d <= base_depth:
            return j
        if not opened and j > start_idx:
            stripped = lines[j - 1].rstrip()
            if stripped.endswith(";"):
                return j - 1
            if s_d == base_depth and (j - start_idx) > 8:
                return start_idx
    return min(n - 1, start_idx if not opened else n - 1)


def _summarize_header_line(lines: List[str], start_idx: int, end_idx: int) -> str:
    """Collapses a multi-line signature header up to opening `{` or `;` into a single line."""
    parts: List[str] = []
    for k in range(start_idx, min(end_idx + 1, start_idx + 6)):
        frag = lines[k].strip()
        if not frag:
            continue
        brace_pos = frag.find("{")
        if brace_pos != -1:
            before = frag[:brace_pos].strip()
            if before:
                parts.append(before)
            break
        parts.append(frag)
        if frag.endswith(";"):
            break
    sig = " ".join(parts)
    if len(sig) > _MAX_SIG_CHARS:
        sig = sig[: _MAX_SIG_CHARS - 3] + "..."
    return sig


def _match_brace_decl(line: str, lang: str, *, in_container: bool) -> Optional[str]:
    """Classifies a source line as 'import', 'decl', or None for the target brace language."""
    stripped = line.strip()
    if not stripped or stripped.startswith(("//", "/*", "*", "#pragma", "#if", "#endif", "#else", "#define")):
        return None
    if lang in ("typescript", "javascript"):
        if not in_container and _TS_IMPORT_RE.match(line):
            return "import"
        if _TS_DECL_RE.match(line):
            return "decl"
        if in_container and _TS_METHOD_RE.match(line):
            first_tok = stripped.split("(", 1)[0].split()[-1] if "(" in stripped else ""
            if first_tok not in _CONTROL_KEYWORDS:
                return "decl"
        return None
    if lang == "rust":
        if not in_container and _RUST_IMPORT_RE.match(line):
            return "import"
        if _RUST_DECL_RE.match(line):
            return "decl"
        return None
    if lang == "go":
        if not in_container and _GO_IMPORT_RE.match(line):
            return "import"
        if not in_container and _GO_DECL_RE.match(line):
            return "decl"
        return None
    if lang in ("c", "cpp"):
        if not in_container and _CPP_IMPORT_RE.match(line):
            return "import"
        if _CPP_DECL_RE.match(line):
            head_tok = stripped.split("(", 1)[0].split()
            if head_tok and head_tok[0] not in _CONTROL_KEYWORDS and head_tok[-1] not in _CONTROL_KEYWORDS:
                return "decl"
        return None
    return None


def _is_container_header(sig: str, lang: str) -> bool:
    low = f" {sig} "
    if lang in ("typescript", "javascript"):
        return any(k in low for k in (" class ", " interface ", " namespace "))
    if lang == "rust":
        return any(k in low for k in (" impl ", " impl<", " trait ", " mod "))
    if lang in ("c", "cpp"):
        return any(k in low for k in (" class ", " struct ", " namespace "))
    return False


def _fold_brace_language(source: str, lang: str) -> Optional[List[str]]:
    """Folds TS/JS/Rust/Go/C/C++ using string/comment-aware brace depth scanning."""
    lines = source.splitlines()
    if not lines:
        return None
    depths = _scan_brace_line_depths(lines, lang)
    outline: List[str] = []
    structural_count = 0
    n = len(lines)
    i = 0

    while i < n:
        start_d, _, _ = depths[i]
        if start_d != 0:
            i += 1
            continue
        kind = _match_brace_decl(lines[i], lang, in_container=False)
        if kind == "import":
            structural_count += 1
            end_i = i
            if lang == "go" and "(" in lines[i] and ")" not in lines[i]:
                for j in range(i + 1, min(n, i + 120)):
                    if ")" in lines[j]:
                        end_i = j
                        break
            elif lang in ("typescript", "javascript") and "{" in lines[i] and "}" not in lines[i]:
                for j in range(i + 1, min(n, i + 40)):
                    if "}" in lines[j] or "from" in lines[j]:
                        end_i = j
                        break
            if end_i == i:
                sig = lines[i].strip()[:_MAX_SIG_CHARS]
            else:
                sig = f"{lines[i].strip()} ... {lines[end_i].strip()}"[:_MAX_SIG_CHARS]
            outline.append(f"{_span(i + 1, end_i + 1)} {sig}")
            i = end_i + 1
            continue

        if kind == "decl":
            structural_count += 1
            end_i = _find_block_end(lines, depths, i, base_depth=0)
            sig = _summarize_header_line(lines, i, end_i)
            outline.append(f"{_span(i + 1, end_i + 1)} {sig}")
            if _is_container_header(sig, lang) and end_i > i + 1:
                m_idx = i + 1
                while m_idx < end_i:
                    ms_d, _, _ = depths[m_idx]
                    if ms_d == 1 and _match_brace_decl(lines[m_idx], lang, in_container=True) == "decl":
                        m_end = _find_block_end(lines, depths, m_idx, base_depth=1)
                        m_end = min(m_end, end_i - 1)
                        m_sig = _summarize_header_line(lines, m_idx, m_end)
                        outline.append(f"  {_span(m_idx + 1, m_end + 1)} {m_sig}")
                        m_idx = m_end + 1
                        continue
                    m_idx += 1
            i = end_i + 1
            continue
        i += 1

    if structural_count == 0:
        return None
    return outline


def fold_code(
    raw_output: str,
    *,
    file_path: str,
    display_path: Optional[str] = None,
) -> Optional[str]:
    """Folds an unsliced code file into a structural AST/brace outline with `[Lstart-Lend]` spans.

    Returns `None` (fail-open) for non-code extensions, syntax errors, sliced windows,
    zero-declaration inputs, or when folding does not materially shrink output.
    """
    lang = _detect_language(file_path)
    if lang is None or not raw_output:
        return None

    stripped = _strip_read_header(raw_output)
    if stripped is None:
        return None
    source, trunc_info = stripped

    if lang == "python":
        outline_lines = _fold_python(source)
    else:
        outline_lines = _fold_brace_language(source, lang)

    if not outline_lines:
        return None

    body = "\n".join(outline_lines)
    total_lines = len(source.splitlines())
    shown_path = display_path or file_path
    trunc_note = f" truncated={trunc_info[0]}/{trunc_info[1]}" if trunc_info else ""
    header = (
        f"[AGYIS:AST_FOLD path={shown_path} lang={lang} lines={total_lines}{trunc_note} "
        f'orig_chars={len(raw_output)} tip="use read_file with StartLine/EndLine to inspect full bodies"]\n'
    )
    folded = header + body
    if len(folded) >= len(raw_output) * _MIN_FOLD_RATIO:
        return None
    return folded


__all__ = ["fold_code"]

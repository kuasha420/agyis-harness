# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Pure-stdlib Polyglot Symbol & Import Parsers for `agyis code`.

Supports:
- Python (.py, .pyi) via `ast.parse`
- TypeScript/JavaScript (.ts, .tsx, .js, .jsx, .mjs, .cjs, .mts, .cts) via deterministic regex/brace scanner
- Rust (.rs) via deterministic regex/brace scanner
- Go (.go) via deterministic regex/brace scanner
- C/C++ (.c, .h, .cpp, .hpp, .cc, .hh, .cxx, .hxx) via deterministic regex/brace scanner
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
import hashlib
from pathlib import Path
import re
from typing import Dict, List, Optional, Tuple

LANG_BY_EXT: Dict[str, str] = {
    ".py": "python",
    ".pyi": "python",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".mts": "typescript",
    ".cts": "typescript",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".rs": "rust",
    ".go": "go",
    ".c": "c",
    ".h": "c",
    ".cpp": "cpp",
    ".hpp": "cpp",
    ".cc": "cpp",
    ".hh": "cpp",
    ".cxx": "cpp",
    ".hxx": "cpp",
}

_MAX_SIG_LEN = 200
_MAX_DOC_LEN = 160
_CONTROL_KEYWORDS = frozenset({
    "if", "else", "for", "while", "switch", "case", "catch", "try", "finally",
    "return", "throw", "new", "delete", "typeof", "void", "sizeof", "do", "with",
    "super", "this", "get", "set", "static", "async", "public", "private", "protected",
})

_TS_CLASS_RE = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?(?:abstract\s+)?class\s+([A-Za-z_$][\w$]*)"
)
_TS_IFACE_RE = re.compile(
    r"^\s*(?:export\s+)?interface\s+([A-Za-z_$][\w$]*)"
)
_TS_TYPE_RE = re.compile(
    r"^\s*(?:export\s+)?type\s+([A-Za-z_$][\w$]*)\s*(?:<[^>]*>)?\s*="
)
_TS_ENUM_RE = re.compile(
    r"^\s*(?:export\s+)?(?:const\s+)?enum\s+([A-Za-z_$][\w$]*)"
)
_TS_FUNC_RE = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s*\*?\s+([A-Za-z_$][\w$]*)\s*(?:<[^>]*>)?\s*\("
)
_TS_ARROW_RE = re.compile(
    r"^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*(?::[^=]+)?=\s*(?:async\s+)?(?:<[^>]*>)?\s*(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*(?::[^=]+)?=>"
)
_TS_METHOD_RE = re.compile(
    r"^\s*(?:(?:public|private|protected|static|readonly|override|abstract|async)\s+)*"
    r"(?:(get|set)\s+)?([A-Za-z_$][\w$]*)\s*(?:<[^>]*>)?\s*\([^)]*\)\s*(?::[^{;]+)?\{"
)
_TS_IMPORT_FROM_RE = re.compile(
    r"^\s*(?:import|export)\s+(?:type\s+)?(?:\*\s+as\s+([A-Za-z_$][\w$]*)|\{([^}]*)\}|([A-Za-z_$][\w$]*))?\s*(?:,\s*\{([^}]*)\})?\s*from\s+['\"]([^'\"]+)['\"]"
)
_TS_IMPORT_BARE_RE = re.compile(r"^\s*import\s+['\"]([^'\"]+)['\"]")
_TS_REQUIRE_RE = re.compile(r"\b(?:require|import)\s*\(\s*['\"]([^'\"]+)['\"]\s*\)")

_RS_IMPL_RE = re.compile(
    r"^\s*(?:unsafe\s+)?impl(?:<[^>]*>)?\s+(?:[A-Za-z_][\w:<>', ]*?\s+for\s+)?([A-Za-z_]\w*)"
)
_RS_FN_RE = re.compile(
    r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:const\s+)?(?:async\s+)?(?:unsafe\s+)?(?:extern\s+\"[^\"]*\"\s+)?fn\s+([A-Za-z_]\w*)"
)
_RS_TYPE_DECL_RE = re.compile(
    r"^\s*(?:pub(?:\([^)]*\))?\s+)?(struct|enum|trait|type|mod)\s+([A-Za-z_]\w*)"
)
_RS_USE_RE = re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?use\s+([^;]+);")
_RS_MOD_DECL_RE = re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?mod\s+([A-Za-z_]\w*)\s*;")

_GO_FUNC_RE = re.compile(
    r"^\s*func\s+(?:\(\s*(?:\w+\s+)?\*?([A-Za-z_]\w*)(?:\[[^\]]*\])?\s*\)\s+)?([A-Za-z_]\w*)\s*(?:\[[^\]]*\])?\s*\("
)
_GO_TYPE_RE = re.compile(r"^\s*type\s+([A-Za-z_]\w*)(?:\[[^\]]*\])?\s+(struct|interface|\S+)")
_GO_IMPORT_SINGLE_RE = re.compile(r'^\s*import\s+(?:[A-Za-z_.]\w*\s+)?"([^"]+)"')
_GO_IMPORT_LINE_RE = re.compile(r'^\s*(?:[A-Za-z_.]\w*\s+)?"([^"]+)"')

_CPP_NS_RE = re.compile(r"^\s*namespace\s+([A-Za-z_][\w:]*)")
_CPP_TYPE_RE = re.compile(r"^\s*(?:template\s*<[^>]*>\s*)?(class|struct|enum(?:\s+class)?|union)\s+([A-Za-z_]\w*)\b[^;]*\{")
_CPP_FUNC_RE = re.compile(
    r"^\s*(?:(?:static|inline|virtual|extern|constexpr|consteval|explicit|friend|unsigned|signed|long|short|const|volatile|struct|class|typename)\s+)*"
    r"[A-Za-z_][\w:<>*&\s]*?\b([A-Za-z_][\w:~]*)\s*\(([^;]*)\)\s*(?:const\b|noexcept\b|override\b|final\b|\s)*\{"
)
_CPP_INCLUDE_RE = re.compile(r'^\s*#\s*include\s*[<"]([^>"]+)[>"]')


@dataclass(frozen=True)
class SymbolRecord:
    """Single symbol definition discovered inside a source file."""

    name: str
    qualified_name: str
    kind: str
    start_line: int
    end_line: int
    signature: str = ""
    doc_summary: str = ""


@dataclass(frozen=True)
class ImportRecord:
    """Single module or symbol import statement discovered inside a source file."""

    imported_module: str
    imported_name: str = ""
    line_no: int = 0


@dataclass
class ParsedFile:
    """Complete parse output for a single workspace source file."""

    lang: str
    line_count: int
    sha256: str
    symbols: List[SymbolRecord] = field(default_factory=list)
    imports: List[ImportRecord] = field(default_factory=list)


def detect_language(path: Path | str) -> Optional[str]:
    """Return canonical language identifier for a file path, or None if unsupported."""
    suffix = Path(path).suffix.lower()
    return LANG_BY_EXT.get(suffix)


def is_supported_file(path: Path | str) -> bool:
    """Return True if the file extension has a built-in pure-stdlib parser."""
    return detect_language(path) is not None


def _truncate(text: str, limit: int) -> str:
    compact = " ".join(text.strip().split())
    if len(compact) <= limit:
        return compact
    return compact[: max(0, limit - 3)].rstrip() + "..."


def _first_doc_line(doc: Optional[str]) -> str:
    if not doc:
        return ""
    for line in doc.splitlines():
        stripped = line.strip()
        if stripped:
            return _truncate(stripped, _MAX_DOC_LEN)
    return ""


def _format_py_func_sig(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
    try:
        args_txt = ast.unparse(node.args)
    except (AttributeError, RecursionError, TypeError, ValueError):
        args_txt = "..."
    ret_txt = ""
    if node.returns is not None:
        try:
            ret_txt = f" -> {ast.unparse(node.returns)}"
        except (AttributeError, RecursionError, TypeError, ValueError):
            ret_txt = ""
    return _truncate(f"{prefix} {node.name}({args_txt}){ret_txt}", _MAX_SIG_LEN)


def _resolve_py_relative_module(rel_path: str, module: Optional[str], level: int) -> str:
    if level <= 0:
        return module or ""
    p = Path(rel_path.replace("\\", "/"))
    pkg_parts = list(p.parts[:-1])
    trim = level - 1
    if trim > len(pkg_parts):
        return module or ""
    base = pkg_parts[: len(pkg_parts) - trim] if trim else pkg_parts
    if module:
        return ".".join([*base, *module.split(".")])
    return ".".join(base)


def _parse_python(source: str, rel_path: str) -> Tuple[List[SymbolRecord], List[ImportRecord]]:
    """Parse Python source with stdlib `ast.parse` into symbols and resolved imports."""
    try:
        tree = ast.parse(source, filename=rel_path)
    except SyntaxError:
        return [], []

    symbols: List[SymbolRecord] = []
    imports: List[ImportRecord] = []

    def _visit_block(body: List[ast.stmt], scope: List[str], in_class: bool) -> None:
        for node in body:
            if isinstance(node, ast.ClassDef):
                qname = ".".join([*scope, node.name]) if scope else node.name
                bases: List[str] = []
                for base in node.bases:
                    try:
                        bases.append(ast.unparse(base))
                    except (AttributeError, RecursionError, TypeError, ValueError):
                        bases.append("object")
                base_str = f"({', '.join(bases)})" if bases else ""
                sig = _truncate(f"class {node.name}{base_str}", _MAX_SIG_LEN)
                symbols.append(SymbolRecord(
                    name=node.name,
                    qualified_name=qname,
                    kind="class",
                    start_line=getattr(node, "lineno", 1),
                    end_line=getattr(node, "end_lineno", getattr(node, "lineno", 1)) or getattr(node, "lineno", 1),
                    signature=sig,
                    doc_summary=_first_doc_line(ast.get_docstring(node)),
                ))
                _visit_block(node.body, [*scope, node.name], True)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                qname = ".".join([*scope, node.name]) if scope else node.name
                kind = "method" if in_class else "function"
                symbols.append(SymbolRecord(
                    name=node.name,
                    qualified_name=qname,
                    kind=kind,
                    start_line=getattr(node, "lineno", 1),
                    end_line=getattr(node, "end_lineno", getattr(node, "lineno", 1)) or getattr(node, "lineno", 1),
                    signature=_format_py_func_sig(node),
                    doc_summary=_first_doc_line(ast.get_docstring(node)),
                ))
                _visit_block(node.body, [*scope, node.name], False)
            elif isinstance(node, ast.Import):
                line_no = getattr(node, "lineno", 0)
                for alias in node.names:
                    imports.append(ImportRecord(imported_module=alias.name, imported_name="", line_no=line_no))
            elif isinstance(node, ast.ImportFrom):
                line_no = getattr(node, "lineno", 0)
                resolved_mod = _resolve_py_relative_module(rel_path, node.module, node.level or 0)
                for alias in node.names:
                    imports.append(ImportRecord(
                        imported_module=resolved_mod,
                        imported_name=alias.name,
                        line_no=line_no,
                    ))
            else:
                for attr in ("body", "orelse", "finalbody"):
                    sub = getattr(node, attr, None)
                    if isinstance(sub, list) and sub and isinstance(sub[0], ast.stmt):
                        _visit_block(sub, scope, in_class)
                for grp_attr in ("handlers", "cases"):
                    for item in getattr(node, grp_attr, None) or ():
                        sub = getattr(item, "body", None)
                        if isinstance(sub, list):
                            _visit_block(sub, scope, in_class)

    _visit_block(tree.body, [], False)
    return symbols, imports


def _is_rust_char_literal(source: str, quote_idx: int) -> bool:
    """Return True if `source[quote_idx]` opens a valid Rust char literal rather than a lifetime."""
    n = len(source)
    j = quote_idx + 1
    if j >= n:
        return False
    if source[j] == "\\":
        j += 2
        while j < n and j - quote_idx <= 12 and source[j] != "'" and source[j] != "\n":
            j += 1
        return j < n and source[j] == "'"
    return j + 1 < n and source[j + 1] == "'" and source[j] != "\n"


def _strip_rust_raw_string(source: str, r_idx: int) -> Optional[Tuple[int, str]]:
    """Consume a Rust raw string (`r"..."` or `r#"..."#`) starting at `r_idx`, preserving newlines."""
    n = len(source)
    j = r_idx + 1
    hashes = 0
    while j < n and source[j] == "#":
        hashes += 1
        j += 1
    if j >= n or source[j] != '"':
        return None
    end_marker = '"' + ("#" * hashes)
    j += 1
    end_pos = source.find(end_marker, j)
    if end_pos == -1:
        end_pos = n
    body = source[j:end_pos]
    blanked = "".join("\n" if c == "\n" else " " for c in body)
    next_i = min(n, end_pos + len(end_marker))
    return next_i, (' ' * (j - r_idx - 1)) + '"' + blanked + ('"' if end_pos < n else "")


def _strip_c_style_comments(source: str, *, is_rust: bool = False) -> str:
    """Strip // and /* ... */ comments while preserving string literals and newline counts."""
    out: List[str] = []
    n = len(source)
    i = 0
    while i < n:
        ch = source[i]
        if is_rust and ch == "r" and (i == 0 or not (source[i - 1].isalnum() or source[i - 1] == "_")):
            raw_res = _strip_rust_raw_string(source, i)
            if raw_res is not None:
                i, blanked = raw_res
                out.append(blanked)
                continue
        if is_rust and ch == "'" and not _is_rust_char_literal(source, i):
            out.append(ch)
            i += 1
            continue
        if ch in ("'", '"', "`"):
            if is_rust and ch == "`":
                out.append(ch)
                i += 1
                continue
            quote = ch
            out.append(ch)
            i += 1
            while i < n:
                c = source[i]
                if c == "\\" and i + 1 < n:
                    out.append("  ")
                    i += 2
                    continue
                if c == quote:
                    out.append(c)
                    i += 1
                    break
                if c == "\n":
                    out.append("\n")
                    i += 1
                    if quote != "`":
                        break
                    continue
                out.append(" ")
                i += 1
            continue
        if ch == "/" and i + 1 < n:
            nxt = source[i + 1]
            if nxt == "/":
                i += 2
                while i < n and source[i] != "\n":
                    i += 1
                continue
            if nxt == "*":
                i += 2
                while i < n:
                    if source[i] == "\n":
                        out.append("\n")
                        i += 1
                    elif source[i] == "*" and i + 1 < n and source[i + 1] == "/":
                        i += 2
                        break
                    else:
                        i += 1
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def _find_brace_end_line(stripped_lines: List[str], start_idx: int) -> int:
    """Find the 1-indexed closing brace line for a block starting near 0-based `start_idx`."""
    total = len(stripped_lines)
    depth = 0
    opened = False
    search_limit = min(total, start_idx + 8)
    for idx in range(start_idx, total):
        line = stripped_lines[idx]
        if not opened:
            if idx >= search_limit:
                return start_idx + 1
            if "{" not in line:
                if ";" in line:
                    return idx + 1
                continue
        for ch in line:
            if ch == "{":
                depth += 1
                opened = True
            elif ch == "}" and opened:
                depth -= 1
                if depth == 0:
                    return idx + 1
    return start_idx + 1


def _extract_preceding_doc(raw_lines: List[str], start_idx: int) -> str:
    """Extract concise comment summary immediately above 0-based `start_idx`."""
    idx = start_idx - 1
    collected: List[str] = []
    while idx >= 0 and len(collected) < 6:
        s = raw_lines[idx].strip()
        if not s:
            break
        if s.startswith("///") or s.startswith("//!") or s.startswith("//"):
            txt = s.lstrip("/! ").strip()
            if txt:
                collected.append(txt)
            idx -= 1
            continue
        if s.endswith("*/") or s.startswith("*") or s.startswith("/*"):
            cleaned = s.lstrip("/* ").rstrip("*/ ").strip()
            if cleaned and not cleaned.startswith("@"):
                collected.append(cleaned)
            idx -= 1
            if s.startswith("/*"):
                break
            continue
        break
    if not collected:
        return ""
    collected.reverse()
    return _truncate(collected[0], _MAX_DOC_LEN)


def _clean_sig_line(raw_line: str) -> str:
    sig = raw_line.strip()
    if sig.endswith("{"):
        sig = sig[:-1].rstrip()
    return _truncate(sig, _MAX_SIG_LEN)


def _parse_ts_js(raw_lines: List[str], stripped_lines: List[str]) -> Tuple[List[SymbolRecord], List[ImportRecord]]:
    """Extract classes, interfaces, types, enums, functions, methods, and imports from TS/JS."""
    symbols: List[SymbolRecord] = []
    imports: List[ImportRecord] = []
    class_stack: List[Tuple[str, int]] = []

    for idx, line in enumerate(stripped_lines):
        lineno = idx + 1
        while class_stack and lineno > class_stack[-1][1]:
            class_stack.pop()

        raw_line = raw_lines[idx]
        m_imp = _TS_IMPORT_FROM_RE.match(raw_line)
        if m_imp:
            mod = m_imp.group(5)
            ns_name, named_a, def_name, named_b = m_imp.group(1), m_imp.group(2), m_imp.group(3), m_imp.group(4)
            names: List[str] = []
            if ns_name:
                names.append(ns_name)
            if def_name:
                names.append(def_name)
            for grp in (named_a, named_b):
                if grp:
                    for item in grp.split(","):
                        tok = item.strip().split(" as ")[0].strip()
                        if tok:
                            names.append(tok)
            if names:
                for nm in names:
                    imports.append(ImportRecord(imported_module=mod, imported_name=nm, line_no=lineno))
            else:
                imports.append(ImportRecord(imported_module=mod, imported_name="", line_no=lineno))
            continue

        m_bare = _TS_IMPORT_BARE_RE.match(raw_line)
        if m_bare:
            imports.append(ImportRecord(imported_module=m_bare.group(1), imported_name="", line_no=lineno))
            continue

        for req_m in _TS_REQUIRE_RE.finditer(raw_line):
            imports.append(ImportRecord(imported_module=req_m.group(1), imported_name="", line_no=lineno))

        m_cls = _TS_CLASS_RE.match(line)
        if m_cls:
            name = m_cls.group(1)
            end_line = _find_brace_end_line(stripped_lines, idx)
            symbols.append(SymbolRecord(
                name=name, qualified_name=name, kind="class",
                start_line=lineno, end_line=end_line,
                signature=_clean_sig_line(raw_line), doc_summary=_extract_preceding_doc(raw_lines, idx),
            ))
            class_stack.append((name, end_line))
            continue

        m_iface = _TS_IFACE_RE.match(line)
        if m_iface:
            name = m_iface.group(1)
            end_line = _find_brace_end_line(stripped_lines, idx)
            symbols.append(SymbolRecord(
                name=name, qualified_name=name, kind="interface",
                start_line=lineno, end_line=end_line,
                signature=_clean_sig_line(raw_line), doc_summary=_extract_preceding_doc(raw_lines, idx),
            ))
            continue

        m_enum = _TS_ENUM_RE.match(line)
        if m_enum:
            name = m_enum.group(1)
            end_line = _find_brace_end_line(stripped_lines, idx)
            symbols.append(SymbolRecord(
                name=name, qualified_name=name, kind="enum",
                start_line=lineno, end_line=end_line,
                signature=_clean_sig_line(raw_line), doc_summary=_extract_preceding_doc(raw_lines, idx),
            ))
            continue

        m_type = _TS_TYPE_RE.match(line)
        if m_type:
            name = m_type.group(1)
            end_line = _find_brace_end_line(stripped_lines, idx) if "{" in line else lineno
            symbols.append(SymbolRecord(
                name=name, qualified_name=name, kind="type",
                start_line=lineno, end_line=end_line,
                signature=_clean_sig_line(raw_line), doc_summary=_extract_preceding_doc(raw_lines, idx),
            ))
            continue

        m_fn = _TS_FUNC_RE.match(line)
        if m_fn:
            name = m_fn.group(1)
            end_line = _find_brace_end_line(stripped_lines, idx)
            symbols.append(SymbolRecord(
                name=name, qualified_name=name, kind="function",
                start_line=lineno, end_line=end_line,
                signature=_clean_sig_line(raw_line), doc_summary=_extract_preceding_doc(raw_lines, idx),
            ))
            continue

        m_arrow = _TS_ARROW_RE.match(line)
        if m_arrow and not class_stack:
            name = m_arrow.group(1)
            end_line = _find_brace_end_line(stripped_lines, idx) if "{" in line else lineno
            symbols.append(SymbolRecord(
                name=name, qualified_name=name, kind="function",
                start_line=lineno, end_line=end_line,
                signature=_clean_sig_line(raw_line), doc_summary=_extract_preceding_doc(raw_lines, idx),
            ))
            continue

        if class_stack:
            m_meth = _TS_METHOD_RE.match(line)
            if m_meth:
                name = m_meth.group(2)
                if name not in _CONTROL_KEYWORDS:
                    cls_name = class_stack[-1][0]
                    end_line = _find_brace_end_line(stripped_lines, idx)
                    symbols.append(SymbolRecord(
                        name=name, qualified_name=f"{cls_name}.{name}", kind="method",
                        start_line=lineno, end_line=end_line,
                        signature=_clean_sig_line(raw_line), doc_summary=_extract_preceding_doc(raw_lines, idx),
                    ))

    return symbols, imports


def _parse_rust(raw_lines: List[str], stripped_lines: List[str]) -> Tuple[List[SymbolRecord], List[ImportRecord]]:
    """Extract structs, enums, traits, impl methods, functions, and use/mod imports from Rust."""
    symbols: List[SymbolRecord] = []
    imports: List[ImportRecord] = []
    impl_stack: List[Tuple[str, int]] = []

    for idx, line in enumerate(stripped_lines):
        lineno = idx + 1
        while impl_stack and lineno > impl_stack[-1][1]:
            impl_stack.pop()
        raw_line = raw_lines[idx]

        m_use = _RS_USE_RE.match(line)
        if m_use:
            use_path = m_use.group(1).strip()
            base = use_path.split("{", 1)[0].rstrip(":")
            imports.append(ImportRecord(imported_module=base, imported_name="", line_no=lineno))
            continue

        m_mod_decl = _RS_MOD_DECL_RE.match(line)
        if m_mod_decl:
            imports.append(ImportRecord(imported_module=m_mod_decl.group(1), imported_name="", line_no=lineno))
            continue

        m_impl = _RS_IMPL_RE.match(line)
        if m_impl:
            end_line = _find_brace_end_line(stripped_lines, idx)
            impl_stack.append((m_impl.group(1), end_line))
            continue

        m_fn = _RS_FN_RE.match(line)
        if m_fn:
            name = m_fn.group(1)
            end_line = _find_brace_end_line(stripped_lines, idx)
            qname = f"{impl_stack[-1][0]}.{name}" if impl_stack else name
            kind = "method" if impl_stack else "function"
            symbols.append(SymbolRecord(
                name=name, qualified_name=qname, kind=kind,
                start_line=lineno, end_line=end_line,
                signature=_clean_sig_line(raw_line), doc_summary=_extract_preceding_doc(raw_lines, idx),
            ))
            continue

        m_decl = _RS_TYPE_DECL_RE.match(line)
        if m_decl:
            kind, name = m_decl.group(1), m_decl.group(2)
            end_line = _find_brace_end_line(stripped_lines, idx) if "{" in line else lineno
            symbols.append(SymbolRecord(
                name=name, qualified_name=name, kind=kind,
                start_line=lineno, end_line=end_line,
                signature=_clean_sig_line(raw_line), doc_summary=_extract_preceding_doc(raw_lines, idx),
            ))

    return symbols, imports


def _parse_go(raw_lines: List[str], stripped_lines: List[str]) -> Tuple[List[SymbolRecord], List[ImportRecord]]:
    """Extract functions, receiver methods, structs/interfaces/types, and imports from Go."""
    symbols: List[SymbolRecord] = []
    imports: List[ImportRecord] = []
    in_import_block = False

    for idx, line in enumerate(stripped_lines):
        lineno = idx + 1
        raw_line = raw_lines[idx]
        s = line.strip()

        if in_import_block:
            if s.startswith(")"):
                in_import_block = False
                continue
            m_imp_line = _GO_IMPORT_LINE_RE.match(raw_line)
            if m_imp_line:
                imports.append(ImportRecord(imported_module=m_imp_line.group(1), imported_name="", line_no=lineno))
            continue

        if s.startswith("import") and "(" in s and ")" not in s:
            in_import_block = True
            continue

        m_imp_single = _GO_IMPORT_SINGLE_RE.match(raw_line)
        if m_imp_single:
            imports.append(ImportRecord(imported_module=m_imp_single.group(1), imported_name="", line_no=lineno))
            continue

        m_fn = _GO_FUNC_RE.match(line)
        if m_fn:
            recv, name = m_fn.group(1), m_fn.group(2)
            end_line = _find_brace_end_line(stripped_lines, idx)
            qname = f"{recv}.{name}" if recv else name
            kind = "method" if recv else "function"
            symbols.append(SymbolRecord(
                name=name, qualified_name=qname, kind=kind,
                start_line=lineno, end_line=end_line,
                signature=_clean_sig_line(raw_line), doc_summary=_extract_preceding_doc(raw_lines, idx),
            ))
            continue

        m_type = _GO_TYPE_RE.match(line)
        if m_type:
            name, kind_raw = m_type.group(1), m_type.group(2)
            kind = kind_raw if kind_raw in ("struct", "interface") else "type"
            end_line = _find_brace_end_line(stripped_lines, idx) if "{" in line else lineno
            symbols.append(SymbolRecord(
                name=name, qualified_name=name, kind=kind,
                start_line=lineno, end_line=end_line,
                signature=_clean_sig_line(raw_line), doc_summary=_extract_preceding_doc(raw_lines, idx),
            ))

    return symbols, imports


def _parse_c_cpp(raw_lines: List[str], stripped_lines: List[str]) -> Tuple[List[SymbolRecord], List[ImportRecord]]:
    """Extract classes, structs, namespaces, functions, methods, and #include directives from C/C++."""
    symbols: List[SymbolRecord] = []
    imports: List[ImportRecord] = []
    scope_stack: List[Tuple[str, int, bool]] = []

    for idx, line in enumerate(stripped_lines):
        lineno = idx + 1
        while scope_stack and lineno > scope_stack[-1][1]:
            scope_stack.pop()
        raw_line = raw_lines[idx]

        m_inc = _CPP_INCLUDE_RE.match(raw_line)
        if m_inc:
            imports.append(ImportRecord(imported_module=m_inc.group(1), imported_name="", line_no=lineno))
            continue

        m_ns = _CPP_NS_RE.match(line)
        if m_ns and "{" in line:
            ns_name = m_ns.group(1)
            end_line = _find_brace_end_line(stripped_lines, idx)
            scope_stack.append((ns_name, end_line, False))
            continue

        m_type = _CPP_TYPE_RE.match(line)
        if m_type:
            raw_kind, name = m_type.group(1), m_type.group(2)
            kind = "enum" if raw_kind.startswith("enum") else raw_kind
            end_line = _find_brace_end_line(stripped_lines, idx)
            prefix = "::".join(s[0] for s in scope_stack)
            qname = f"{prefix}::{name}" if prefix else name
            symbols.append(SymbolRecord(
                name=name, qualified_name=qname, kind=kind,
                start_line=lineno, end_line=end_line,
                signature=_clean_sig_line(raw_line), doc_summary=_extract_preceding_doc(raw_lines, idx),
            ))
            if kind in ("class", "struct"):
                scope_stack.append((name, end_line, True))
            continue

        m_fn = _CPP_FUNC_RE.match(line)
        if m_fn:
            raw_name = m_fn.group(1)
            leaf_name = raw_name.rsplit("::", 1)[-1]
            if leaf_name in _CONTROL_KEYWORDS or raw_name in _CONTROL_KEYWORDS:
                continue
            end_line = _find_brace_end_line(stripped_lines, idx)
            in_cls = any(s[2] for s in scope_stack)
            prefix = "::".join(s[0] for s in scope_stack)
            if raw_name.startswith("::"):
                qname = raw_name[2:]
            elif prefix and not raw_name.startswith(prefix + "::"):
                qname = f"{prefix}::{raw_name}"
            else:
                qname = raw_name
            kind = "method" if (in_cls or "::" in raw_name) else "function"
            symbols.append(SymbolRecord(
                name=leaf_name, qualified_name=qname, kind=kind,
                start_line=lineno, end_line=end_line,
                signature=_clean_sig_line(raw_line), doc_summary=_extract_preceding_doc(raw_lines, idx),
            ))

    return symbols, imports


def parse_source(source: str, rel_path: str, lang: Optional[str] = None) -> ParsedFile:
    """Parse source text into a `ParsedFile` with symbols, imports, line count, and SHA-256."""
    resolved_lang = lang or detect_language(rel_path) or "text"
    raw_bytes = source.encode("utf-8", errors="replace")
    digest = hashlib.sha256(raw_bytes).hexdigest()
    raw_lines = source.splitlines()
    line_count = len(raw_lines)

    if resolved_lang == "python":
        symbols, imports = _parse_python(source, rel_path)
    elif resolved_lang in ("typescript", "javascript", "rust", "go", "c", "cpp"):
        stripped_lines = _strip_c_style_comments(source, is_rust=(resolved_lang == "rust")).splitlines()
        if len(stripped_lines) < line_count:
            stripped_lines.extend([""] * (line_count - len(stripped_lines)))
        if resolved_lang in ("typescript", "javascript"):
            symbols, imports = _parse_ts_js(raw_lines, stripped_lines)
        elif resolved_lang == "rust":
            symbols, imports = _parse_rust(raw_lines, stripped_lines)
        elif resolved_lang == "go":
            symbols, imports = _parse_go(raw_lines, stripped_lines)
        else:
            symbols, imports = _parse_c_cpp(raw_lines, stripped_lines)
    else:
        symbols, imports = [], []

    return ParsedFile(
        lang=resolved_lang,
        line_count=line_count,
        sha256=digest,
        symbols=symbols,
        imports=imports,
    )


def parse_file(file_path: Path, rel_path: str) -> ParsedFile:
    """Read and parse a source file from disk into a `ParsedFile`."""
    raw_bytes = file_path.read_bytes()
    digest = hashlib.sha256(raw_bytes).hexdigest()
    source = raw_bytes.decode("utf-8", errors="replace")
    parsed = parse_source(source, rel_path)
    parsed.sha256 = digest
    return parsed


__all__ = [
    "ImportRecord",
    "LANG_BY_EXT",
    "ParsedFile",
    "SymbolRecord",
    "detect_language",
    "is_supported_file",
    "parse_file",
    "parse_source",
]

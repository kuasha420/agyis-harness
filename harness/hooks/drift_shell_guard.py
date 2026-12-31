#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
PSL Harness: Shell-Mutation & Scratch-Target Verifier for Anti-Drift Guards.

Extracted from `drift_auditor.py` for modular complexity and AFF compliance:
- Quote & nested substitution masking (`_mask_shell_quotes`)
- Variable-aware redirect & operand resolution (`_resolve_shell_redir_target`)
- Strict fail-closed scratch-scoped file-op verification (`mkdir`, `chmod`, `touch`, `rm`, `cp`, `mv`)
- Recursive shell-mutation detection (`_is_mutating_shell_command`)
"""

from __future__ import annotations

import os
from pathlib import Path
import posixpath
import re
from typing import Dict, List, Optional, Tuple

_HARMLESS_REDIR_RE = re.compile(
    r"(?:(?<![A-Za-z0-9_=-])[012])?>(?![>=])&\s*(?:[012]\b|-)"
    r"|(?:(?<![A-Za-z0-9_=-])(?:[012]|&))?(?<![-=])(?:>>|>\|?)(?![>=])\s*/dev/null(?=$|[\s;&|)}])"
    r"|(?:(?<![A-Za-z0-9_=-])0)?(?<![-=])<(?![<=])\s*/dev/null(?=$|[\s;&|)}])"
)
_QUOTED_LITERAL_RE = re.compile(r"\$'(?:\\.|[^'\\])*'|'[^']*'|\"(?:\\.|[^\"\\])*\"")
_CMD_START_MUTATION_RE = re.compile(
    r"(?:^|(?:[;&|()]|(?<!\$)\{\s)\s*|\b(?:sudo|env|xargs|nohup|exec|time|command)(?:\s+-[^\s]+)*\s+)"
    r"(?:[A-Za-z_][A-Za-z0-9_]*=[^\s]+\s+)*"
    r"\\?(?:rm|rmdir|mv|cp|touch|mkdir|chmod|chown|truncate|dd|tee|ln|patch)\b",
    re.I,
)
_CMD_START_MUTATION_HARD_RE = re.compile(
    r"(?:^|(?:[;&|()]|(?<!\$)\{\s)\s*|\b(?:sudo|env|xargs|nohup|exec|time|command)(?:\s+-[^\s]+)*\s+)"
    r"(?:[A-Za-z_][A-Za-z0-9_]*=[^\s]+\s+)*"
    r"\\?(?:rmdir|chown|truncate|dd|tee|ln|patch)\b",
    re.I,
)
_SCRATCH_FILE_OP_BINS = frozenset({"mkdir", "chmod", "touch", "rm", "cp", "mv"})
_SCRATCH_FILE_OP_RE = re.compile(r"(?:\\|\b)(?:mkdir|chmod|touch|rm|cp|mv)\b", re.I)
_CHMOD_MODE_RE = re.compile(r"^(?:[0-7]{3,4}|[ugoa]*[+-=][rwxXstugo]+(?:,[ugoa]*[+-=][rwxXstugo]+)*)$")
# Per-command safe flag spec: (bool_short, bool_long, eq_prefixes, opt_arg_flags, attached_short_prefixes)
_SCRATCH_OP_SPECS: Dict[str, Tuple[frozenset[str], frozenset[str], Tuple[str, ...], frozenset[str], Tuple[str, ...]]] = {
    "mkdir": (frozenset("pvZ"), frozenset({"--parents", "--verbose"}), ("--mode=", "--context="), frozenset({"-m", "--mode", "--context"}), ("-m",)),
    "touch": (frozenset("acfhmu"), frozenset({"--no-create", "--no-dereference"}), ("--date=", "--reference=", "--time="), frozenset({"-d", "--date", "-r", "--reference", "-t", "--time"}), ("-d", "-r", "-t")),
    "rm": (frozenset("fiIrRdv"), frozenset({"--force", "--interactive", "--one-file-system", "--no-preserve-root", "--preserve-root", "--recursive", "--dir", "--verbose"}), ("--interactive=", "--preserve-root="), frozenset(), ()),
    "chmod": (frozenset("cfvRHLP"), frozenset({"--changes", "--silent", "--quiet", "--verbose", "--recursive", "--no-preserve-root", "--preserve-root"}), ("--reference=",), frozenset({"--reference"}), ()),
    "cp": (frozenset("afinpPrRuvLPHTdx"), frozenset({"--archive", "--force", "--interactive", "--no-clobber", "--preserve", "--recursive", "--update", "--verbose", "--dereference", "--no-dereference", "--no-target-directory", "--one-file-system"}), ("--preserve=", "--no-preserve="), frozenset(), ()),
    "mv": (frozenset("finuvT"), frozenset({"--force", "--interactive", "--no-clobber", "--update", "--verbose", "--no-target-directory"}), (), frozenset(), ()),
}
_SAFE_PREFIX_WRAPPERS = frozenset({"env", "nohup", "exec", "time", "command"})
_UNSAFE_EXEC_WRAPPERS = frozenset({
    "sudo", "xargs", "timeout", "nice", "ionice", "stdbuf", "setsid", "strace", "ltrace",
    "watch", "eval", "parallel", "busybox", "chroot", "su", "doas", "runuser", "taskset",
    "chrt", "unshare", "nsenter", "coproc", "script", "sh", "bash", "zsh", "dash", "fish",
    "ksh", "ash",
})
_FIND_MUTATING_FLAGS = frozenset({"-exec", "-execdir", "-ok", "-okdir", "-delete"})
_CONTROL_PREFIXES = frozenset({"if", "while", "until", "then", "do", "else", "elif", "!", "{"})
_CWD_CHANGE_BINS = frozenset({"cd", "pushd", "popd"})
_REDIR_TOKEN_RE = re.compile(r"^(?:[012]|&)?(?:>>|>\|?)")
_GIT_OPT_PREFIX = r"(?:\s+(?:-[Cc]\s+\S+|-[Cc]\S+|--(?:git-dir|work-tree|namespace|config-env)(?:=|\s+)\S+|--[a-z-]+|-[pP]))*"
_INPLACE_OR_GIT_MUTATION_RE = re.compile(
    r"(?:\\|\b)sed\b[^;&|()\n]*?\s(?:(?-i:-[Enruzlsv]*i(?:__Q\d+__|[^\s;&|()]*)?)|--in-place(?:=[^\s;&|()]*)?)(?=$|[\s;&|()])"
    r"|(?:\\|\b)perl\b[^;&|()\n]*?\s(?-i:-[pnalwWTtucCsSvF]*i(?:__Q\d+__|[^\s;&|()]*)?)(?=$|[\s;&|()])"
    r"|(?:\\|\b)find\b[^;&|()\n]*?\s-delete(?=$|[\s;&|()])"
    r"|(?:\\|\b)env\b[^;&|()\n]*?\s(?:-S|--split-string)(?=$|[\s=;&|()])"
    r"|(?:\\|\b)git" + _GIT_OPT_PREFIX + r"\s+"
    r"(?:add|commit|push|reset|rebase|merge|cherry-pick|stash|clean|apply|restore"
    r"|checkout\s+--|tag|branch\s+-[dDmM]|rm|mv|am|revert|switch|worktree\s+(?:add|remove|prune|move))\b",
    re.I,
)
_INLINE_FILE_WRITE_RE = re.compile(
    r"(?:\bpython3?(?:\.\d+)?\s+(?:-[^\s]+\s+)*-c\b.*?"
    r"(?:write_text|write_bytes|os\.remove|os\.unlink|os\.replace|os\.rename|os\.mkdir|os\.makedirs|os\.chmod|os\.chown"
    r"|\.unlink\s*\(|Path\([^)]*\)\.(?:rename|replace|mkdir|rmdir|touch|write_text|write_bytes)\s*\(|shutil\."
    r"|open\([^)]*(?:,\s*['\"][^'\"]*[wax+]|\bmode\s*=\s*['\"][^'\"]*[wax+]))"
    r"|\bnode\s+(?:-[^\s]+\s+)*-e\b.*?(?:fs|require\(['\"](?:node:)?fs(?:/promises)?['\"]\))\."
    r"(?:writeFile(?:Sync)?|appendFile(?:Sync)?|rm(?:Sync)?|unlink(?:Sync)?|mkdir(?:Sync)?|rename(?:Sync)?))",
    re.I | re.DOTALL,
)
_NESTED_SHELL_C_RE = re.compile(
    r"(?:^|[;&|(\n{]\s*)(?:(?:sudo|env|xargs|nohup|exec|time|command)(?:\s+-[^\s]+)*\s+)*"
    r"(?:/[^\s]+/)?\b(?:bash|sh|zsh|dash)\b(?:\s+(?!-c\b)[^\s;|&]+)*\s+-[a-zA-Z]*c\b\s*"
    r"(?:\$'((?:\\.|[^'\\])*)'|'([^']*)'|\$?\"((?:\\.|[^\"\\])*)\")",
    re.I | re.DOTALL,
)
_FILE_REDIR_RE = re.compile(r"(?:(?<![A-Za-z0-9_=-])(?:[012]|&))?(?<![-=])(?:>>|>\|?)(?![>=])\s*([^\s;&|&)}]+)")
_QUOTED_PLACEHOLDER_RE = re.compile(r"__Q(\d+)__")
_SHELL_ASSIGN_RE = re.compile(
    r"(?:^|[;&|\n(\s])(?:(?:export|local|declare(?:\s+-[a-zA-Z]+)*|readonly)\s+)?"
    r"([A-Za-z_][A-Za-z0-9_]*)(\+?=)([^\s;|&)]*)"
)
_SHELL_UNSET_RE = re.compile(r"(?:^|[;&|\n(\s])unset\s+([A-Za-z_][A-Za-z0-9_]*(?:\s+[A-Za-z_][A-Za-z0-9_]*)*)")
_SHELL_READ_RE = re.compile(r"(?:^|[;&|\n(\s])read(?:\s+-[^\s]+)*\s+([A-Za-z_][A-Za-z0-9_]*(?:\s+[A-Za-z_][A-Za-z0-9_]*)*)")
_STRICT_VAR_RE = re.compile(r"\$(?:([A-Za-z_][A-Za-z0-9_]*)|\{([A-Za-z_][A-Za-z0-9_]*)\})")
_BRANCHING_CF_RE = re.compile(r"\|\||\b(?:if|elif|else|case)\b")
_BAD_REDIR_CHARS_RE = re.compile(r"[\\$`*?\x00-\x1f\x7f\[\]{}]")
_CWD_CHANGE_SEGMENT_RE = re.compile(
    r"(?:^|[;&|()\n]\s*)(?:(?:if|then|else|elif|do|!|\{)\s+)*"
    r"(?:\\?(?:cd|pushd|popd)\b|env\s+(?:[^\s;|&]*\s+)*(?:-C|--chdir(?:=|\s|$)))"
)
_MAX_SUBST_DEPTH = 64


def _expand_shell_expr(
    raw_expr: str, quoted_entries: List[Tuple[str, str]], env_map: Dict[str, Optional[str]], max_depth: int = 2,
) -> Optional[str]:
    """Unmask __Q(n)__ tokens (single quotes literal) and expand strict $VAR/${VAR}."""
    def _exp_seg(seg: str) -> Optional[str]:
        if any(bad in seg for bad in ("`", "$(", "<(", ">(")):
            return None
        cur = seg
        for _ in range(max_depth):
            if "$" not in cur:
                break
            failed = False

            def _sub_var(vm: re.Match[str]) -> str:
                nonlocal failed
                val = env_map.get(vm.group(1) or vm.group(2))
                if val is None:
                    failed = True
                    return ""
                return val

            nxt = _STRICT_VAR_RE.sub(_sub_var, cur)
            if failed:
                return None
            if nxt == cur:
                break
            cur = nxt
        return None if "$" in cur else cur

    parts: List[str] = []
    for tok in re.split(r"(__Q\d+__)", raw_expr):
        if not tok:
            continue
        qm = _QUOTED_PLACEHOLDER_RE.fullmatch(tok)
        if qm:
            qchar, inner = quoted_entries[int(qm.group(1))]
            exp = inner if qchar == "'" else _exp_seg(inner)
        else:
            exp = _exp_seg(tok)
        if exp is None:
            return None
        parts.append(exp)
    return "".join(parts)


def _strip_dot_slash(path_str: str) -> str:
    cur = path_str.replace("\\", "/").strip()
    while cur.startswith("./"):
        cur = cur[2:]
    return cur


def _norm_posix_path(path_str: str) -> Optional[str]:
    """Rejects raw traversal/backslashes/.git, then normalizes with posixpath.normpath (collapsing //)."""
    raw = path_str.strip()
    if not raw or "\\" in raw or "{" in raw or "}" in raw:
        return None
    raw_parts = [p for p in raw.split("/") if p]
    if ".." in raw_parts or ".git" in raw_parts:
        return None
    norm = posixpath.normpath(raw)
    if norm.startswith("//"):
        norm = "/" + norm.lstrip("/")
    if norm in ("", ".") or ".." in norm.split("/") or ".git" in norm.split("/"):
        return None
    return norm


def _macos_private_alias(norm: str) -> str:
    """Canonicalizes macOS /private/tmp and /private/var symlink aliases for prefix checks."""
    if norm == "/private/tmp" or norm.startswith("/private/tmp/"):
        return norm[len("/private"):]
    if norm == "/private/var" or norm.startswith("/private/var/"):
        return norm[len("/private"):]
    return norm


def _is_under_scratch_roots(target_norm: str, scratch_roots: Optional[List[str]]) -> bool:
    if scratch_roots is None:
        return True
    if not scratch_roots:
        return False
    norm = _norm_posix_path(target_norm)
    if norm is None:
        return False
    norm_alias = _macos_private_alias(norm)
    for root in scratch_roots:
        r_raw = root.replace("\\", "/") if os.name == "nt" else root
        r_norm = _norm_posix_path(r_raw)
        if not r_norm:
            continue
        r_alias = _macos_private_alias(r_norm)
        if norm == r_norm or norm.startswith(r_norm + "/") or norm_alias == r_alias or norm_alias.startswith(r_alias + "/"):
            return True
    return False


def _is_abs_norm_path(norm: str) -> bool:
    return norm.startswith("/") or (os.name == "nt" and len(norm) >= 3 and norm[0].isalpha() and norm[1:3] == ":/")


def _is_exempt_redir_norm(
    target_norm: str,
    allow_scratch: bool,
    scratch_roots: Optional[List[str]] = None,
    denied_roots: Optional[List[str]] = None,
    *,
    cwd_changed: bool = False,
) -> bool:
    norm = _norm_posix_path(target_norm)
    if norm is None:
        return False
    if cwd_changed and not _is_abs_norm_path(norm):
        return False
    if norm == "/dev/null" or norm.startswith(".agents/artifacts/"):
        return True
    if allow_scratch and (norm.startswith("scratch/") or "/scratch/" in norm) and _is_under_scratch_roots(norm, scratch_roots):
        return True
    eff = _macos_private_alias(norm)
    return eff.startswith("/tmp/") and not (denied_roots and _is_under_scratch_roots(norm, denied_roots))


def _is_exempt_scratch_dir_norm(target_norm: str, scratch_roots: Optional[List[str]] = None) -> bool:
    norm = _norm_posix_path(target_norm)
    if norm is None:
        return False
    in_scratch = norm == "scratch" or norm.startswith("scratch/") or norm.endswith("/scratch") or "/scratch/" in norm
    return bool(in_scratch and _is_under_scratch_roots(norm, scratch_roots))


def _is_exempt_scratch_target_norm(
    target_norm: str,
    scratch_roots: Optional[List[str]] = None,
    denied_roots: Optional[List[str]] = None,
    *,
    cwd_changed: bool = False,
) -> bool:
    """Returns True only when target_norm is strictly inside scratch_roots or allowed /tmp/<child>."""
    norm = _norm_posix_path(target_norm)
    if norm is None:
        return False
    if cwd_changed and not _is_abs_norm_path(norm):
        return False
    if _is_exempt_scratch_dir_norm(norm, scratch_roots=scratch_roots):
        return True
    eff = _macos_private_alias(norm)
    if eff == "/tmp" or not eff.startswith("/tmp/"):
        return False
    if scratch_roots is not None and not _is_under_scratch_roots(norm, scratch_roots):
        return False
    return not (denied_roots and _is_under_scratch_roots(norm, denied_roots))


def _consume_scratch_op_flag(
    cmd_bin: str,
    eff_tok: str,
    arg_tokens: List[re.Match[str]],
    j: int,
    seg_start: int,
    abs_pos: int,
    target_dirs: List[Tuple[str, int]],
    chmod_has_mode: bool,
) -> Optional[Tuple[int, bool]]:
    """Validates one option flag for a scratch file-op; returns (next_idx, chmod_has_mode) or None."""
    short_ok, long_ok, eq_ok, opt_arg_flags, att_prefixes = _SCRATCH_OP_SPECS[cmd_bin]
    if cmd_bin == "chmod" and not chmod_has_mode and _CHMOD_MODE_RE.match(eff_tok):
        return j + 1, True
    if cmd_bin in ("cp", "mv"):
        if eff_tok in ("-t", "--target-directory"):
            if j + 1 >= len(arg_tokens):
                return None
            nt = arg_tokens[j + 1]
            target_dirs.append((nt.group(0), seg_start + nt.start()))
            return j + 2, chmod_has_mode
        if eff_tok.startswith("--target-directory=") or (eff_tok.startswith("-t") and len(eff_tok) > 2):
            val = eff_tok[len("--target-directory=") :] if eff_tok.startswith("--") else eff_tok[2:]
            if not val:
                return None
            target_dirs.append((val, abs_pos))
            return j + 1, chmod_has_mode
    if eff_tok in opt_arg_flags:
        if j + 1 >= len(arg_tokens):
            return None
        return j + 2, (True if cmd_bin == "chmod" and eff_tok == "--reference" else chmod_has_mode)
    if eq_ok and eff_tok.startswith(eq_ok):
        return j + 1, (True if cmd_bin == "chmod" and eff_tok.startswith("--reference=") else chmod_has_mode)
    if att_prefixes and len(eff_tok) > 2 and eff_tok.startswith(att_prefixes):
        return j + 1, chmod_has_mode
    if eff_tok in long_ok or (not eff_tok.startswith("--") and all(c in short_ok for c in eff_tok[1:])):
        return j + 1, chmod_has_mode
    return None


def _extract_scratch_op_targets(
    cmd_bin: str,
    arg_tokens: List[re.Match[str]],
    seg_start: int,
    unquoted: str,
    quoted_entries: List[Tuple[str, str]],
    *,
    allow_scratch: bool = True,
    scratch_roots: Optional[List[str]] = None,
    denied_roots: Optional[List[str]] = None,
) -> Optional[List[Tuple[str, int]]]:
    """Parses scratch-eligible file-op args fail-closed, returning destination/mutated (raw, pos) pairs."""
    operands: List[Tuple[str, int]] = []
    target_dirs: List[Tuple[str, int]] = []
    after_dd, chmod_has_mode, j = False, cmd_bin != "chmod", 0
    while j < len(arg_tokens):
        mt = arg_tokens[j]
        tok, abs_pos = mt.group(0), seg_start + mt.start()
        if tok == "}":
            j += 1; continue
        if _REDIR_TOKEN_RE.match(tok):
            j += 2 if tok in (">", ">>", ">|", "1>", "1>>", "1>|", "2>", "2>>", "2>|", "&>", "&>>") else 1
            continue
        eff_tok = tok
        if not after_dd and ("__Q" in tok or "$" in tok or "`" in tok):
            eff_tok = _resolve_shell_redir_target(
                tok, abs_pos, unquoted, quoted_entries,
                allow_scratch=allow_scratch, scratch_roots=scratch_roots, denied_roots=denied_roots, for_file_op=True,
            ) or ""
            if not eff_tok:
                return None
        if not after_dd and eff_tok == "--":
            after_dd = True; j += 1; continue
        if not after_dd and eff_tok.startswith("-") and eff_tok != "-":
            step = _consume_scratch_op_flag(cmd_bin, eff_tok, arg_tokens, j, seg_start, abs_pos, target_dirs, chmod_has_mode)
            if step is None:
                return None
            j, chmod_has_mode = step
            continue
        if cmd_bin == "chmod" and not chmod_has_mode:
            mode_val = eff_tok if not after_dd else _resolve_shell_redir_target(
                tok, abs_pos, unquoted, quoted_entries,
                allow_scratch=allow_scratch, scratch_roots=scratch_roots, denied_roots=denied_roots, for_file_op=True,
            )
            if not mode_val or not _CHMOD_MODE_RE.match(mode_val):
                return None
            chmod_has_mode = True; j += 1; continue
        if cmd_bin == "cp" and ("$" in tok or "`" in tok):
            return None
        operands.append((tok, abs_pos))
        j += 1
    if cmd_bin == "cp":
        return (target_dirs if operands else None) if target_dirs else ([operands[-1]] if len(operands) >= 2 else None)
    if cmd_bin == "mv":
        return (operands + target_dirs if operands else None) if target_dirs else (operands if len(operands) >= 2 else None)
    return operands or None


def _are_scratch_file_op_segments_exempt(
    unquoted: str,
    quoted_entries: List[Tuple[str, str]],
    scratch_roots: Optional[List[str]] = None,
    denied_roots: Optional[List[str]] = None,
    *,
    allow_scratch: bool = True,
) -> bool:
    """Fail-closed verifier for segments mentioning mkdir/chmod/touch/rm/cp/mv."""
    cwd_changed = False
    for seg_m in re.finditer(r"[^;&|()\n]+", unquoted):
        seg_text = seg_m.group(0)
        tokens = list(re.finditer(r"\S+", seg_text))
        idx = 0
        saw_seg_op = bool(_SCRATCH_FILE_OP_RE.search(seg_text))
        is_command_lookup = False
        while idx < len(tokens):
            tok = tokens[idx].group(0)
            tok_low = tok.lower()
            if "=" in tok and not tok.startswith("-"):
                idx += 1; continue
            if tok_low in _UNSAFE_EXEC_WRAPPERS:
                return not saw_seg_op
            if tok_low in _CONTROL_PREFIXES:
                idx += 1; continue
            if tok_low in _SAFE_PREFIX_WRAPPERS:
                idx += 1
                while idx < len(tokens):
                    wt = tokens[idx].group(0)
                    if wt.startswith("-") and wt != "-":
                        if tok_low == "env" and (wt in ("-C", "--chdir", "-S", "--split-string") or wt.startswith(("-C", "--chdir=", "-S", "--split-string="))):
                            return False
                        if tok_low == "command" and wt in ("-v", "-V"):
                            is_command_lookup = True
                        idx += 2 if (tok_low == "env" and wt in ("-u", "--unset")) else 1
                    elif tok_low == "env" and "=" in wt:
                        idx += 1
                    else:
                        break
                continue
            break
        if idx >= len(tokens):
            continue
        raw_cmd = tokens[idx].group(0)
        cmd_bin = raw_cmd.rsplit("/", 1)[-1].lower()
        if cmd_bin in _CWD_CHANGE_BINS or raw_cmd.lstrip("\\").lower() in _CWD_CHANGE_BINS:
            cwd_changed = True
            continue
        if cmd_bin == "find" and any(t.group(0) in _FIND_MUTATING_FLAGS for t in tokens[idx + 1 :]):
            return False
        if not saw_seg_op or is_command_lookup:
            continue
        if raw_cmd.startswith("\\") or cmd_bin in _UNSAFE_EXEC_WRAPPERS:
            return False
        if cmd_bin not in _SCRATCH_FILE_OP_BINS:
            continue
        if not allow_scratch:
            return False
        targets = _extract_scratch_op_targets(
            cmd_bin, tokens[idx + 1 :], seg_m.start(), unquoted, quoted_entries,
            allow_scratch=allow_scratch, scratch_roots=scratch_roots, denied_roots=denied_roots,
        )
        if not targets:
            return False
        for raw_target, abs_pos in targets:
            resolved = _resolve_shell_redir_target(
                raw_target, abs_pos, unquoted, quoted_entries,
                allow_scratch=allow_scratch, scratch_roots=scratch_roots, denied_roots=denied_roots, for_file_op=True,
            )
            if resolved is None or not _is_exempt_scratch_target_norm(
                resolved, scratch_roots=scratch_roots, denied_roots=denied_roots, cwd_changed=cwd_changed,
            ):
                return False
    return True


_are_mkdir_segments_exempt = _are_scratch_file_op_segments_exempt


def _extract_scratch_roots(payload: dict) -> List[str]:
    """Extracts explicit `<artifactDir>/scratch`, `<repo>/scratch`, `scratch`, and `/tmp` roots from payload."""
    ws_raw = payload.get("workspacePaths") or payload.get("workspace_paths") or []
    raw_dirs = [
        *(payload.get(k) for k in ("artifactDirectoryPath", "artifact_directory_path", "artifactDirectory", "artifact_dir")),
        *(item.get("path") if isinstance(item, dict) else item for item in (ws_raw if isinstance(ws_raw, (list, tuple)) else ())),
        *(payload.get(k) for k in ("workspacePath", "workspace", "cwd")),
    ]
    roots: List[str] = []
    for r in raw_dirs:
        if isinstance(r, str) and r.strip():
            base = Path(os.path.expanduser(r.strip()))
            roots.append((base / "scratch").as_posix())
            try:
                roots.append((base.resolve() / "scratch").as_posix())
            except OSError:
                pass
    roots.extend(("scratch", "/tmp", "/private/tmp"))
    return list(dict.fromkeys(roots))


_IDENT_CHARS = frozenset("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_")


def _scan_subst_span(cmd: str, start: int, o_ch: str, c_ch: str, substs: List[str], depth: int = 0) -> Tuple[int, bool]:
    """Scans balanced `$(...)` or `${...}` tracking nested parens, `case...esac`, and inner substitutions."""
    n = len(cmd)
    if depth > _MAX_SUBST_DEPTH:
        return n, False
    sub_start, k, in_sq, in_dq, paren_depth, case_depth = start + 2, start + 2, False, False, 1, 0
    while k < n:
        sc = cmd[k]
        if not in_sq and sc == "\\" and k + 1 < n:
            k += 2; continue
        if sc == "'" and not in_dq:
            in_sq = not in_sq; k += 1; continue
        if sc == '"' and not in_sq:
            in_dq = not in_dq; k += 1; continue
        if not in_sq and sc == "$" and k + 1 < n and cmd[k + 1] in ("(", "{"):
            nested_o = cmd[k + 1]
            nested_c = ")" if nested_o == "(" else "}"
            k, ok = _scan_subst_span(cmd, k, nested_o, nested_c, substs, depth + 1)
            if not ok:
                return n, False
            continue
        if not in_sq and sc == "`":
            bk = k + 1
            while bk < n and cmd[bk] != "`":
                bk += 2 if (cmd[bk] == "\\" and bk + 1 < n) else 1
            if bk >= n:
                return n, False
            substs.append(cmd[k + 1 : bk])
            k = bk + 1
            continue
        if not in_sq and not in_dq:
            if o_ch == "(" and (k == sub_start or cmd[k - 1] not in _IDENT_CHARS):
                if cmd.startswith("case", k) and (k + 4 == n or cmd[k + 4] not in _IDENT_CHARS):
                    case_depth += 1; k += 4; continue
                if cmd.startswith("esac", k) and (k + 4 == n or cmd[k + 4] not in _IDENT_CHARS):
                    case_depth = max(0, case_depth - 1); k += 4; continue
            if sc == o_ch:
                paren_depth += 1
            elif sc == c_ch:
                if o_ch == "(" and paren_depth == 1 and case_depth > 0:
                    k += 1; continue
                paren_depth -= 1
                if paren_depth == 0:
                    if o_ch == "(":
                        substs.append(cmd[sub_start:k])
                    return k + 1, True
        k += 1
    return n, False


def _mask_shell_quotes(cmd: str) -> Tuple[str, List[Tuple[str, str]], List[str]]:
    """Masks single, ANSI-C, double-quoted, and backtick literals while extracting nested substitutions."""
    out: List[str] = []
    quoted: List[Tuple[str, str]] = []
    substs: List[str] = []
    i, n = 0, len(cmd)
    while i < n:
        ch = cmd[i]
        if ch == "\\" and i + 1 < n:
            out.append(cmd[i : i + 2]); i += 2
        elif ch == "'":
            end = cmd.find("'", i + 1)
            if end == -1:
                out.append(ch); i += 1
            else:
                out.append(f"__Q{len(quoted)}__"); quoted.append(("'", cmd[i + 1 : end])); i = end + 1
        elif ch == "$" and i + 1 < n and cmd[i + 1] == "'":
            j = i + 2
            while j < n and cmd[j] != "'":
                j += 2 if (cmd[j] == "\\" and j + 1 < n) else 1
            if j >= n:
                out.append(cmd[i : i + 2]); i += 2
            else:
                out.append(f"__Q{len(quoted)}__"); quoted.append(("'", cmd[i + 2 : j])); i = j + 1
        elif ch == "`":
            j = i + 1
            while j < n and cmd[j] != "`":
                j += 2 if (cmd[j] == "\\" and j + 1 < n) else 1
            if j < n:
                substs.append(cmd[i + 1 : j])
                out.append(f"__Q{len(quoted)}__"); quoted.append(("'", cmd[i + 1 : j])); i = j + 1
            else:
                out.append(ch); i += 1
        elif ch == "$" and i + 1 < n and cmd[i + 1] == "{":
            end_i, ok = _scan_subst_span(cmd, i, "{", "}", substs, 0)
            out.append(cmd[i:end_i]); i = end_i if ok else (i + 2)
        elif ch == '"':
            j, ok = i + 1, False
            while j < n:
                dc = cmd[j]
                if dc == "\\" and j + 1 < n:
                    j += 2
                elif dc == "$" and j + 1 < n and cmd[j + 1] in ("(", "{"):
                    o_ch = cmd[j + 1]
                    j, sub_ok = _scan_subst_span(cmd, j, o_ch, ")" if o_ch == "(" else "}", substs, 0)
                    if not sub_ok:
                        break
                elif dc == "`":
                    k = j + 1
                    while k < n and cmd[k] != "`":
                        k += 2 if (cmd[k] == "\\" and k + 1 < n) else 1
                    if k < n:
                        substs.append(cmd[j + 1 : k]); j = k + 1
                    else:
                        j = n
                elif dc == '"':
                    ok = True; break
                else:
                    j += 1
            if ok:
                out.append(f"__Q{len(quoted)}__"); quoted.append(('"', cmd[i + 1 : j])); i = j + 1
            else:
                out.append(ch); i += 1
        else:
            out.append(ch); i += 1
    return "".join(out), quoted, substs


def _resolve_shell_redir_target(
    raw_target: str,
    match_start: int,
    unquoted: str,
    quoted_entries: List[Tuple[str, str]],
    *,
    allow_scratch: bool = False,
    scratch_roots: Optional[List[str]] = None,
    denied_roots: Optional[List[str]] = None,
    for_file_op: bool = False,
) -> Optional[str]:
    """Resolve variable-path redirect/operand target using sequential pre-position assignments."""
    prefix = unquoted[:match_start]
    events: List[Tuple[int, str, str, str, str]] = (
        [(m.start(), "assign", m.group(1), m.group(2), m.group(3)) for m in _SHELL_ASSIGN_RE.finditer(prefix)]
        + [(m.start(), "taint", v, "", "") for m in _SHELL_UNSET_RE.finditer(prefix) for v in m.group(1).split()]
        + [(m.start(), "taint", v, "", "") for m in _SHELL_READ_RE.finditer(prefix) for v in m.group(1).split()]
    )
    events.sort(key=lambda e: e[0])
    env_map: Dict[str, Optional[str]] = {}
    history: Dict[str, List[Optional[str]]] = {}
    for _, kind, vname, op, rhs in events:
        val = None if (kind == "taint" or op == "+=") else _expand_shell_expr(rhs, quoted_entries, env_map)
        env_map[vname] = val
        history.setdefault(vname, []).append(val)
    if _BRANCHING_CF_RE.search(prefix):
        for vname, vals in history.items():
            if len(set(vals)) > 1:
                all_safe = True
                for v in vals:
                    if v is None or _BAD_REDIR_CHARS_RE.search(v):
                        all_safe = False; break
                    ok_v = (
                        _is_exempt_scratch_target_norm(v, scratch_roots=scratch_roots, denied_roots=denied_roots)
                        if for_file_op
                        else _is_exempt_redir_norm(v, allow_scratch=allow_scratch, scratch_roots=scratch_roots, denied_roots=denied_roots)
                    )
                    if not ok_v:
                        all_safe = False; break
                if not all_safe:
                    env_map[vname] = None
    resolved = _expand_shell_expr(raw_target, quoted_entries, env_map)
    if resolved is None:
        return None
    target_norm = resolved.strip()
    if not target_norm or _BAD_REDIR_CHARS_RE.search(target_norm) or ".." in Path(target_norm).parts:
        return None
    return target_norm


def _is_mutating_shell_command(
    cmd: str,
    allow_scratch: bool = False,
    _depth: int = 0,
    *,
    scratch_roots: Optional[List[str]] = None,
    denied_roots: Optional[List[str]] = None,
) -> bool:
    """Returns True when a shell command performs filesystem or git mutations."""
    if not cmd or not cmd.strip():
        return False
    if _INLINE_FILE_WRITE_RE.search(cmd):
        return True
    if _depth < 3:
        for nested in _NESTED_SHELL_C_RE.finditer(cmd):
            single_ansi, single_body, double_body = nested.group(1), nested.group(2), nested.group(3)
            if single_ansi is not None:
                inner_cmd = single_ansi.replace("\\'", "'").replace("\\\\", "\\")
            elif single_body is not None:
                inner_cmd = single_body
            else:
                inner_cmd = (double_body or "").replace('\\"', '"').replace("\\\\", "\\")
            if inner_cmd and _is_mutating_shell_command(
                inner_cmd, allow_scratch=allow_scratch, _depth=_depth + 1,
                scratch_roots=scratch_roots, denied_roots=denied_roots,
            ):
                return True
    masked, quoted_entries, cmd_substs = _mask_shell_quotes(cmd)
    if _depth < 3:
        for sub_cmd in cmd_substs:
            if sub_cmd.strip() and _is_mutating_shell_command(
                sub_cmd, allow_scratch=allow_scratch, _depth=_depth + 1,
                scratch_roots=scratch_roots, denied_roots=denied_roots,
            ):
                return True
    unquoted = _HARMLESS_REDIR_RE.sub(" ", masked)
    mut_re = _CMD_START_MUTATION_HARD_RE if allow_scratch else _CMD_START_MUTATION_RE
    if mut_re.search(unquoted) or _INPLACE_OR_GIT_MUTATION_RE.search(unquoted):
        return True
    if _SCRATCH_FILE_OP_RE.search(unquoted):
        if not _are_scratch_file_op_segments_exempt(
            unquoted, quoted_entries, scratch_roots=scratch_roots, denied_roots=denied_roots, allow_scratch=allow_scratch,
        ):
            return True
    for m in _FILE_REDIR_RE.finditer(unquoted):
        cwd_changed = bool(_CWD_CHANGE_SEGMENT_RE.search(unquoted[: m.start()]))
        target_norm = _resolve_shell_redir_target(
            m.group(1), m.start(), unquoted, quoted_entries,
            allow_scratch=allow_scratch, scratch_roots=scratch_roots, denied_roots=denied_roots,
        )
        if target_norm is None or not _is_exempt_redir_norm(
            target_norm, allow_scratch=allow_scratch, scratch_roots=scratch_roots,
            denied_roots=denied_roots, cwd_changed=cwd_changed,
        ):
            return True
    return False

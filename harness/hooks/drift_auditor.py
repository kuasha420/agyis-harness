#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
PSL Harness: Auditor Write-Block, Crosstalk Role & Shell-Mutation Guards.

Extracted from `drift_guards.py` for modular complexity and AFF compliance:
- File exemption predicates (`is_exempt_file`)
- Recursive shell mutation detection (`_is_mutating_shell_command`)
- Crosstalk role advisory guard (`check_crosstalk_role_guard`)
- Live role & lineage write-block guard (`check_auditor_write_block`)
"""

from __future__ import annotations

import os
from pathlib import Path
import re
from typing import Dict, List, Optional, Tuple

from harness.hooks.role_lineage import resolve_hook_role_and_agent
from harness.hooks.role_pinning import _WRAPPER_AGENT_NAMES
from harness.hooks.wire_compat import emit_stderr_diagnostic, enqueue_pending_advisory
from harness.utils.state import get_state_dir

_MUTATION_TOOL_NAMES = frozenset({
    "write_file", "edit_file", "create_file", "insert_edit_into_file",
    "write_to_file", "replace_file_content", "multi_replace_file_content",
})

_HARMLESS_REDIR_RE = re.compile(
    r"(?:(?<![A-Za-z0-9_=-])[012])?>(?![>=])&\s*(?:[012]\b|-)"
    r"|(?:(?<![A-Za-z0-9_=-])(?:[012]|&))?(?<![-=])>{1,2}(?![>=])\s*/dev/null(?=$|[\s;&|)}])"
    r"|(?:(?<![A-Za-z0-9_=-])0)?(?<![-=])<(?![<=])\s*/dev/null(?=$|[\s;&|)}])"
)
_QUOTED_LITERAL_RE = re.compile(r"\$'(?:\\.|[^'\\])*'|'[^']*'|\"(?:\\.|[^\"\\])*\"")
_CMD_START_MUTATION_RE = re.compile(
    r"(?:^|(?:[;&|()]|(?<!\$)\{\s)\s*|\b(?:sudo|env|xargs|nohup|exec|time|command)(?:\s+-[^\s]+)*\s+)"
    r"(?:[A-Za-z_][A-Za-z0-9_]*=[^\s]+\s+)*"
    r"(?:rm|rmdir|mv|cp|touch|mkdir|chmod|chown|truncate|dd|tee|ln|patch)\b",
    re.I,
)
_CMD_START_MUTATION_HARD_RE = re.compile(
    r"(?:^|(?:[;&|()]|(?<!\$)\{\s)\s*|\b(?:sudo|env|xargs|nohup|exec|time|command)(?:\s+-[^\s]+)*\s+)"
    r"(?:[A-Za-z_][A-Za-z0-9_]*=[^\s]+\s+)*"
    r"(?:rmdir|chown|truncate|dd|tee|ln|patch)\b",
    re.I,
)
_SCRATCH_FILE_OP_BINS = frozenset({"mkdir", "chmod", "touch", "rm", "cp", "mv"})
_SCRATCH_FILE_OP_RE = re.compile(r"\b(?:mkdir|chmod|touch|rm|cp|mv)\b", re.I)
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
_UNSAFE_PREFIX_WRAPPERS = frozenset({"sudo", "xargs"})
_CONTROL_PREFIXES = frozenset({"if", "while", "until", "then", "do", "else", "elif", "!", "{"})
_REDIR_TOKEN_RE = re.compile(r"^(?:[012]|&)?>>?")
_INPLACE_OR_GIT_MUTATION_RE = re.compile(
    r"\bsed\s+(?:-[a-zA-Z]*i|--in-place)\b"
    r"|\bperl\s+-[a-zA-Z]*i\b"
    r"|\bgit\s+(?:add|commit|push|reset|rebase|merge|cherry-pick|stash|clean|apply|restore|checkout\s+--|tag|branch\s+-[dDmM])\b",
    re.I,
)
_INLINE_FILE_WRITE_RE = re.compile(
    r"(?:\bpython3?(?:\.\d+)?\s+(?:-[^\s]+\s+)*-c\b.*?"
    r"(?:write_text|write_bytes|os\.remove|os\.unlink|os\.replace|os\.rename|os\.mkdir|os\.makedirs|os\.chmod|os\.chown"
    r"|\.unlink\s*\(|Path\([^)]*\)\.(?:rename|replace|mkdir|rmdir|touch|write_text|write_bytes)\s*\(|shutil\."
    r"|open\([^)]*(?:,\s*['\"][^'\"]*[wax+]|\bmode\s*=\s*['\"][^'\"]*[wax+]))"
    r"|\bnode\s+(?:-[^\s]+\s+)*-e\b.*?(?:fs|require\(['\"](?:node:)?fs(?:/promises)?['\"]\))\.(?:writeFile(?:Sync)?|appendFile(?:Sync)?|rm(?:Sync)?|unlink(?:Sync)?|mkdir(?:Sync)?|rename(?:Sync)?))",
    re.I | re.DOTALL,
)
_NESTED_SHELL_C_RE = re.compile(
    r"(?:^|[;&|(\n{]\s*)(?:(?:sudo|env|xargs|nohup|exec|time|command)(?:\s+-[^\s]+)*\s+)*"
    r"(?:/[^\s]+/)?\b(?:bash|sh|zsh|dash)\b(?:\s+(?!-c\b)[^\s;|&]+)*\s+-[a-zA-Z]*c\b\s*"
    r"(?:\$'((?:\\.|[^'\\])*)'|'([^']*)'|\$?\"((?:\\.|[^\"\\])*)\")",
    re.I | re.DOTALL,
)
_FILE_REDIR_RE = re.compile(r"(?:(?<![A-Za-z0-9_=-])(?:[012]|&))?(?<![-=])>{1,2}(?![>=])\s*([^\s;&|&)}]+)")
_QUOTED_PLACEHOLDER_RE = re.compile(r"__Q(\d+)__")
_SHELL_ASSIGN_RE = re.compile(
    r"(?:^|[;&|\n(\s])(?:(?:export|local|declare(?:\s+-[a-zA-Z]+)*|readonly)\s+)?"
    r"([A-Za-z_][A-Za-z0-9_]*)(\+?=)([^\s;|&)]*)"
)
_SHELL_UNSET_RE = re.compile(r"(?:^|[;&|\n(\s])unset\s+([A-Za-z_][A-Za-z0-9_]*(?:\s+[A-Za-z_][A-Za-z0-9_]*)*)")
_SHELL_READ_RE = re.compile(r"(?:^|[;&|\n(\s])read(?:\s+-[^\s]+)*\s+([A-Za-z_][A-Za-z0-9_]*(?:\s+[A-Za-z_][A-Za-z0-9_]*)*)")
_STRICT_VAR_RE = re.compile(r"\$(?:([A-Za-z_][A-Za-z0-9_]*)|\{([A-Za-z_][A-Za-z0-9_]*)\})")
_BRANCHING_CF_RE = re.compile(r"\|\||\b(?:if|elif|else|case)\b")
_BAD_REDIR_CHARS_RE = re.compile(r"[$`*?\x00-\x1f\x7f\[]")

_ROLE_EXTRACT_KEYS = (
    "subagent_role", "subagentRole", "agent_role", "agentRole",
    "agent_type", "agentType", "role", "agent_name", "agentName", "agent",
)
_ROLE_EXTRACT_ENV_KEYS = (
    "AGYIS_SUBAGENT_ROLE", "AGYIS_AGENT_ROLE", "AGYIS_ROLE", "AGYIS_AGENT_NAME", "ANTIGRAVITY_AGENT_ROLE",
)
_CROSSTALK_DRIFT_CMD_RE = re.compile(
    r"(?:"
    r"(?:(?:exa\.)?language_server_pb\.)?ConversationService/"
    r"(?:DeleteConversation|CreateConversation|UpdateConversation|GetConversation|ListConversations)"
    r"|(?:(?:exa\.)?language_server_pb\.)?LanguageServerService/SendUserCascadeMessage"
    r"|\bagentapi\s+(?:send-message|new-conversation)\b"
    r"|\bagyis(?:\.py)?\s+crosstalk\s+(?:handoff|send|archive)\b"
    r")",
    re.I,
)
_SUBAGENTS_FALSE_ROLES = frozenset({
    "auditor", "harness_auditor", "agyis_auditor", "forensic_auditor", "qa", "qa_verifier",
    "reviewer", "harness_reviewer", "agyis_reviewer", "inspector", "hammer",
    "investigator", "agyis_investigator", "detective", "forensic",
    "custodian", "harness_custodian", "agyis_custodian", "git_custodian", "commit_gate",
    "builder", "worker", "implementer", "harness_builder", "agyis_builder", "executioner",
})

_EXACT_ROLE_BUCKETS: Dict[str, frozenset[str]] = {
    "investigator": frozenset({"investigator", "agyis_investigator", "detective", "forensic"}),
    "auditor": frozenset({"auditor", "harness_auditor", "agyis_auditor", "qa_verifier", "qa", "research"}),
    "planner": frozenset({"planner", "agyis_planner", "designer", "researcher"}),
    "coordinator": frozenset({"coordinator", "agyis_coordinator", "orchestrator", "swarm_lead", "swarm_orchestrator"}),
    "reviewer": frozenset({"hammer", "reviewer", "inspector", "harness_reviewer", "agyis_reviewer"}),
    "custodian": frozenset({"custodian", "harness_custodian", "agyis_custodian", "git_custodian", "commit_gate"}),
    "main": frozenset({"main", "lead", "architect", "agyis_architect"}),
    "builder": frozenset({"builder", "worker", "implementer", "harness_builder", "agyis_builder", "executioner", "deep_execution"}),
}
_SUBSTR_ROLE_TOKENS: Dict[str, Tuple[str, ...]] = {
    "investigator": ("investigator", "detective"),
    "auditor": ("auditor",),
    "planner": ("planner",),
    "coordinator": ("coordinator",),
    "reviewer": ("reviewer",),
    "custodian": ("custodian",),
    "main": ("master", "agyis_architect"),
    "builder": ("builder",),
}
_OVERRIDE_EXPLICIT_ROLES = frozenset({"deep_execution", "forensic_auditor", "swarm_orchestrator", "flight_director"})


def is_exempt_file(path_str: str) -> bool:
    """Returns True for markdown/docs, artifact dirs, brain dirs, and temporary scratch/tmp paths."""
    if not path_str or not path_str.strip():
        return True
    p = Path(path_str)
    if p.suffix.lower() in (".md", ".markdown", ".txt", ".rst", ".adoc"):
        return True
    norm = path_str.replace("\\", "/").lower()
    exempt_patterns = (
        ".agents/artifacts/", "scratch/", "/scratch/", "tmp/", "/tmp/",
        ".system_generated/", "/brain/", ".gemini/antigravity/",
    )
    if any(pat in norm or norm.startswith(pat.lstrip("/")) for pat in exempt_patterns):
        return True
    return any(part.lower() in ("scratch", "tmp") for part in p.parts)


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


def _is_under_scratch_roots(target_norm: str, scratch_roots: Optional[List[str]]) -> bool:
    if scratch_roots is None:
        return True
    if not scratch_roots:
        return False
    stripped = _strip_dot_slash(target_norm).rstrip("/")
    return any(
        (r_norm := _strip_dot_slash(root).rstrip("/")) and (stripped == r_norm or stripped.startswith(r_norm + "/"))
        for root in scratch_roots
    )


def _is_exempt_redir_norm(
    target_norm: str, allow_scratch: bool, scratch_roots: Optional[List[str]] = None, denied_roots: Optional[List[str]] = None,
) -> bool:
    norm = _strip_dot_slash(target_norm)
    parts = Path(norm).parts if norm else ()
    if not norm or ".." in parts or ".git" in parts:
        return False
    if norm == "/dev/null" or norm.startswith(".agents/artifacts/"):
        return True
    if allow_scratch and (norm.startswith("scratch/") or "/scratch/" in norm) and _is_under_scratch_roots(norm, scratch_roots):
        return True
    return norm.startswith("/tmp/") and not (denied_roots and _is_under_scratch_roots(norm, denied_roots))


def _is_exempt_scratch_dir_norm(target_norm: str, scratch_roots: Optional[List[str]] = None) -> bool:
    norm = _strip_dot_slash(target_norm)
    parts = Path(norm).parts if norm else ()
    if not norm or ".." in parts or ".git" in parts:
        return False
    stripped = norm.rstrip("/")
    in_scratch = stripped == "scratch" or stripped.startswith("scratch/") or stripped.endswith("/scratch") or "/scratch/" in stripped
    return bool(in_scratch and _is_under_scratch_roots(stripped, scratch_roots))


def _is_exempt_scratch_target_norm(
    target_norm: str,
    scratch_roots: Optional[List[str]] = None,
    denied_roots: Optional[List[str]] = None,
) -> bool:
    """Returns True only when target_norm is strictly inside scratch_roots or allowed /tmp/<child>."""
    norm = _strip_dot_slash(target_norm)
    if not norm or "{" in norm or "}" in norm:
        return False
    parts = Path(norm).parts
    if ".." in parts or ".git" in parts:
        return False
    if _is_exempt_scratch_dir_norm(norm, scratch_roots=scratch_roots):
        return True
    if norm.startswith("/tmp/"):
        rel = [p for p in Path(norm[len("/tmp/") :]).parts if p not in ("", ".")]
        if not rel:
            return False
        if scratch_roots is not None and not _is_under_scratch_roots(norm, scratch_roots):
            return False
        return not (denied_roots and _is_under_scratch_roots(norm, denied_roots))
    return False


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
            j += 2 if tok in (">", ">>", "1>", "1>>", "2>", "2>>", "&>", "&>>") else 1
            continue
        eff_tok = tok
        if not after_dd and ("__Q" in tok or "$" in tok or "`" in tok):
            eff_tok = _resolve_shell_redir_target(tok, abs_pos, unquoted, quoted_entries) or ""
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
            mode_val = eff_tok if not after_dd else _resolve_shell_redir_target(tok, abs_pos, unquoted, quoted_entries)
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
) -> bool:
    """Allows mkdir/chmod/touch/rm/cp/mv only when every mutated target resolves inside scratch_roots or /tmp/."""
    for seg_m in re.finditer(r"[^;&|()\n]+", unquoted):
        tokens = list(re.finditer(r"\S+", seg_m.group(0)))
        idx = 0
        while idx < len(tokens):
            tok = tokens[idx].group(0)
            tok_low = tok.lower()
            if "=" in tok and not tok.startswith("-"):
                idx += 1
                continue
            if tok_low in _UNSAFE_PREFIX_WRAPPERS:
                if any(t.group(0).rsplit("/", 1)[-1].lower() in _SCRATCH_FILE_OP_BINS for t in tokens[idx + 1 :]):
                    return False
                break
            if tok_low in _CONTROL_PREFIXES:
                idx += 1
                continue
            if tok_low in _SAFE_PREFIX_WRAPPERS:
                idx += 1
                while idx < len(tokens):
                    wt = tokens[idx].group(0)
                    if wt.startswith("-") and wt != "-":
                        idx += 2 if (tok_low == "env" and wt in ("-u", "-C", "--unset", "--chdir")) else 1
                    elif tok_low == "env" and "=" in wt:
                        idx += 1
                    else:
                        break
                continue
            break
        if idx >= len(tokens):
            continue
        cmd_bin = tokens[idx].group(0).rsplit("/", 1)[-1].lower()
        if cmd_bin == "find" and any(t.group(0) in ("-exec", "-execdir", "-delete") for t in tokens[idx + 1 :]):
            return False
        if cmd_bin not in _SCRATCH_FILE_OP_BINS:
            continue
        targets = _extract_scratch_op_targets(cmd_bin, tokens[idx + 1 :], seg_m.start(), unquoted, quoted_entries)
        if not targets:
            return False
        for raw_target, abs_pos in targets:
            resolved = _resolve_shell_redir_target(raw_target, abs_pos, unquoted, quoted_entries)
            if resolved is None or not _is_exempt_scratch_target_norm(resolved, scratch_roots=scratch_roots, denied_roots=denied_roots):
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
    roots = [str(Path(os.path.expanduser(r.strip())) / "scratch") for r in raw_dirs if isinstance(r, str) and r.strip()]
    roots.extend(("scratch", "/tmp"))
    return list(dict.fromkeys(roots))


def _mask_shell_quotes(cmd: str) -> Tuple[str, List[Tuple[str, str]], List[str]]:
    """Masks single, ANSI-C, and double-quoted literals (respecting nested `$(...)`/`${...}`/backticks)."""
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
        elif ch == '"':
            j, ok = i + 1, False
            while j < n:
                dc = cmd[j]
                if dc == "\\" and j + 1 < n:
                    j += 2
                elif dc == "$" and j + 1 < n and cmd[j + 1] in ("(", "{"):
                    o_ch, c_ch = cmd[j + 1], (")" if cmd[j + 1] == "(" else "}")
                    sub_start, k, depth, in_sq, in_dq = j + 2, j + 2, 1, False, False
                    while k < n and depth > 0:
                        sc = cmd[k]
                        if not in_sq and sc == "\\" and k + 1 < n:
                            k += 2; continue
                        if sc == "'" and not in_dq: in_sq = not in_sq
                        elif sc == '"' and not in_sq: in_dq = not in_dq
                        elif not in_sq and not in_dq:
                            depth += (1 if sc == o_ch else (-1 if sc == c_ch else 0))
                        k += 1
                    if o_ch == "(" and depth == 0:
                        substs.append(cmd[sub_start : k - 1])
                    j = k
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
) -> Optional[str]:
    """Resolve variable-path redirect target using sequential pre-redirect assignments."""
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
            if len(set(vals)) > 1 and not all(
                v is not None and _is_exempt_redir_norm(v.replace("\\", "/").strip(), allow_scratch=True)
                for v in vals
            ):
                env_map[vname] = None
    resolved = _expand_shell_expr(raw_target, quoted_entries, env_map)
    if resolved is None:
        return None
    target_norm = resolved.replace("\\", "/").strip()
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
    if allow_scratch and _SCRATCH_FILE_OP_RE.search(unquoted):
        if not _are_scratch_file_op_segments_exempt(unquoted, quoted_entries, scratch_roots=scratch_roots, denied_roots=denied_roots):
            return True
    for m in _FILE_REDIR_RE.finditer(unquoted):
        target_norm = _resolve_shell_redir_target(m.group(1), m.start(), unquoted, quoted_entries)
        if target_norm is None or not _is_exempt_redir_norm(
            target_norm, allow_scratch=allow_scratch, scratch_roots=scratch_roots, denied_roots=denied_roots,
        ):
            return True
    return False


def _extract_target_file(payload: dict) -> str:
    """Extracts target file path from tool arguments or payload."""
    tool_call = payload.get("toolCall", {})
    tool_args = tool_call.get("args", {}) if isinstance(tool_call, dict) else {}
    if not isinstance(tool_args, dict):
        tool_args = {}
    keys = ("Path", "TargetFile", "target_file", "FilePath", "file_path", "AbsolutePath", "path")
    target = next((v for src in (tool_args, payload) for k in keys if (v := src.get(k))), "")
    return str(target).strip()


def _extract_explicit_raw_role(payload: dict) -> str:
    """Extracts raw non-wrapper role/agent string from payload keys or environment variables."""
    for key in _ROLE_EXTRACT_KEYS:
        val = payload.get(key)
        if isinstance(val, str) and val.strip() and val.strip().lower() not in _WRAPPER_AGENT_NAMES:
            return val.strip()
    for env_key in _ROLE_EXTRACT_ENV_KEYS:
        val = os.environ.get(env_key)
        if isinstance(val, str) and val.strip() and val.strip().lower() not in _WRAPPER_AGENT_NAMES:
            return val.strip()
    return ""


def _has_explicit_subagents_false(payload: dict) -> bool:
    """Returns True when payload explicitly marks subagents delegation disabled."""
    if payload.get("subagents") is False:
        return True
    for key in ("permissions", "agent_meta", "agentMeta", "subagent", "agent"):
        nested = payload.get(key)
        if isinstance(nested, dict) and nested.get("subagents") is False:
            return True
    return False


def check_crosstalk_role_guard(
    payload: dict,
    *,
    role: Optional[str] = None,
    exact_agent: Optional[str] = None,
    explicit_raw: str = "",
    conv_id: Optional[str] = None,
) -> Optional[dict]:
    """Advisory-only (D6) role-boundary check for cross-thread shell patterns; never denies."""
    if not isinstance(payload, dict):
        return None
    tool_call = payload.get("toolCall", {})
    tool_name = (tool_call.get("name") or "" if isinstance(tool_call, dict) else "") or payload.get("tool_name") or payload.get("action") or ""
    if tool_name.strip().lower() not in ("run_command", "execute_command", "bash"):
        return None
    tool_args = tool_call.get("args", {}) if isinstance(tool_call, dict) and isinstance(tool_call.get("args"), dict) else {}
    cmd = str(tool_args.get("CommandLine") or tool_args.get("command") or payload.get("CommandLine") or payload.get("command") or "")
    if not cmd or not _CROSSTALK_DRIFT_CMD_RE.search(cmd):
        return None
    if conv_id is None:
        conv_id = str(payload.get("conversationId") or payload.get("conversation_id") or "default")
    if role is None:
        explicit_raw = explicit_raw or _extract_explicit_raw_role(payload)
        resolved_role, exact_agent = resolve_hook_role_and_agent(payload, role=explicit_raw or None, conv_id=conv_id, state_dir=get_state_dir())
        role = explicit_raw or exact_agent or resolved_role or ""
    r_lower = role.strip().lower().replace("-", "_")
    explicit_subagents_false = _has_explicit_subagents_false(payload)
    if any(tok in r_lower for tok in ("coordinator", "planner", "architect", "orchestrator", "flight_director")) and not explicit_subagents_false:
        return None
    is_restricted = (
        r_lower in _SUBAGENTS_FALSE_ROLES
        or any(tok in r_lower for tok in ("auditor", "reviewer", "investigator", "custodian"))
        or ("builder" in r_lower and bool(exact_agent or explicit_raw))
    )
    if not (explicit_subagents_false or is_restricted):
        return None
    display_role = role or "subagents:false"
    reason = (
        f"[AGYIS CROSSTALK ROLE ADVISORY] Restricted/non-spawning role '{display_role}' "
        "invoked cross-thread control in a shell command. Return findings to your coordinator "
        "or let an orchestrator drive `agyis crosstalk` rather than raw ConversationService/agentapi RPCs (advisory-only, D6)."
    )
    user_md = (
        f"**[Agyis Crosstalk Role Advisory]** Role `{display_role}` (`subagents: false`) "
        "invoked cross-thread RPC/CLI via shell — allowed (D6 advisory-only)."
    )
    emit_stderr_diagnostic(reason)
    enqueue_pending_advisory(conv_id, reason, state_dir=get_state_dir(), user_markdown=user_md)
    return {"decision": "allow", "reason": reason}


def _resolve_effective_role(payload: dict) -> Tuple[str, str, str, str]:
    """Resolves (effective_role, exact_agent, explicit_raw, conv_id) for write-block checks."""
    explicit_raw = _extract_explicit_raw_role(payload)
    conv_id = str(payload.get("conversationId") or payload.get("conversation_id") or "default")
    resolved_role, exact_agent = resolve_hook_role_and_agent(
        payload,
        role=explicit_raw or None,
        conv_id=conv_id,
        state_dir=get_state_dir(),
    )
    eff_exact = exact_agent if (exact_agent and exact_agent.strip().lower() not in _WRAPPER_AGENT_NAMES) else ""
    eff_explicit = explicit_raw if (explicit_raw and explicit_raw.strip().lower() not in _WRAPPER_AGENT_NAMES) else ""
    if eff_exact and (not eff_explicit or eff_explicit.strip().lower() in _OVERRIDE_EXPLICIT_ROLES):
        role = eff_exact
    else:
        role = eff_explicit or eff_exact or resolved_role or exact_agent or explicit_raw or ""
    return role, exact_agent, explicit_raw, conv_id


def _classify_role_flags(role: str, payload: dict) -> Dict[str, bool]:
    """Classifies normalized role string and explicit write permissions into guard flags."""
    r_lower = role.strip().lower().replace("-", "_")
    flags: Dict[str, bool] = {}
    for bucket, exact_set in _EXACT_ROLE_BUCKETS.items():
        substrs = _SUBSTR_ROLE_TOKENS[bucket]
        flags[bucket] = r_lower in exact_set or any(tok in r_lower for tok in substrs)
    perms = payload.get("permissions")
    flags["explicit_write_false"] = (
        payload.get("write") is False
        or payload.get("can_write") is False
        or (isinstance(perms, dict) and perms.get("write") is False)
    )
    return flags


def _evaluate_mutation_tool_block(payload: dict, role: str, flags: Dict[str, bool]) -> Optional[dict]:
    """Evaluates file-mutation tool blocks for read-only / artifact-only roles."""
    target_path = _extract_target_file(payload)
    if flags["investigator"]:
        if target_path and is_exempt_file(target_path):
            return None
        return {
            "decision": "deny",
            "reason": "[AGYIS WRITE GUARD] Investigator Invariant: investigator is strictly read-only on product code and can only write to scratch or artifacts.",
        }
    if flags["planner"] or flags["coordinator"]:
        if target_path and is_exempt_file(target_path):
            return None
        agent_type = "coordinator" if flags["coordinator"] else "planner"
        return {
            "decision": "deny",
            "reason": f"[AGYIS WRITE GUARD] {role or agent_type} is artifact-only and cannot mutate code files directly.",
        }
    if flags["auditor"]:
        if target_path and is_exempt_file(target_path):
            return None
        reason = "[AGYIS WRITE GUARD] Auditor Invariant: auditor is strictly verification-only and cannot mutate files."
    elif flags["custodian"]:
        reason = "[AGYIS WRITE GUARD] Custodian Invariant: custodian is strictly git commit gate / workspace hygiene and cannot mutate code files directly."
    else:
        reason = f"[AGYIS WRITE GUARD] agent '{role or 'agent'}' has write: false and cannot mutate files."
    return {"decision": "deny", "reason": reason}


def _evaluate_shell_tool_block(
    payload: dict, tool_call: object, role: str, flags: Dict[str, bool], exact_agent: str, explicit_raw: str, conv_id: str,
) -> Optional[dict]:
    """Evaluates mutating shell commands and crosstalk role advisories for restricted roles."""
    shell_restricted = any(flags[k] for k in ("reviewer", "planner", "coordinator", "auditor", "investigator", "explicit_write_false"))
    if not flags["custodian"] and shell_restricted:
        tool_args = tool_call.get("args", {}) if isinstance(tool_call, dict) and isinstance(tool_call.get("args"), dict) else {}
        cmd = tool_args.get("CommandLine") or tool_args.get("command") or payload.get("CommandLine") or payload.get("command") or ""
        allow_scratch = (flags["investigator"] or flags["coordinator"]) and not (
            flags["reviewer"] or flags["planner"] or flags["auditor"] or flags["explicit_write_false"]
        )
        scratch_roots = _extract_scratch_roots(payload) if allow_scratch else None
        ws_raw = payload.get("workspacePaths") or payload.get("workspace_paths") or []
        denied_roots = [
            str(Path(os.path.expanduser(s.strip())))
            for s in (
                *(item.get("path") if isinstance(item, dict) else item for item in (ws_raw if isinstance(ws_raw, (list, tuple)) else ())),
                *(payload.get(k) for k in ("workspacePath", "workspace", "cwd")),
            )
            if isinstance(s, str) and s.strip()
        ] or None
        if _is_mutating_shell_command(cmd, allow_scratch=allow_scratch, scratch_roots=scratch_roots, denied_roots=denied_roots):
            return {
                "decision": "deny",
                "reason": (
                    f"[AGYIS SHELL GUARD] Agent role '{role or 'agent'}' is restricted from executing "
                    "mutating shell commands (filesystem modifications, git write operations, or unexempted output redirections)."
                ),
            }
    return check_crosstalk_role_guard(payload, role=role, exact_agent=exact_agent, explicit_raw=explicit_raw, conv_id=conv_id)


def check_auditor_write_block(payload: dict) -> Optional[dict]:
    """PSL PreToolUse Write-Block Guard (ADR-024 / ADR-025) for read-only and artifact-only roles."""
    if not isinstance(payload, dict):
        return None
    role, exact_agent, explicit_raw, conv_id = _resolve_effective_role(payload)
    flags = _classify_role_flags(role, payload)
    if (flags["builder"] or flags["main"]) and not flags["explicit_write_false"]:
        if not flags["main"] or _has_explicit_subagents_false(payload):
            return check_crosstalk_role_guard(payload, role=role, exact_agent=exact_agent, explicit_raw=explicit_raw, conv_id=conv_id)
        return None
    should_block = any(flags[k] for k in ("investigator", "auditor", "planner", "coordinator", "reviewer", "custodian", "explicit_write_false"))
    if not should_block:
        return check_crosstalk_role_guard(payload, role=role, exact_agent=exact_agent, explicit_raw=explicit_raw, conv_id=conv_id)
    tool_call = payload.get("toolCall", {})
    tool_name = (tool_call.get("name") or "" if isinstance(tool_call, dict) else "") or payload.get("tool_name") or payload.get("action") or ""
    tool_lower = tool_name.strip().lower()
    if tool_lower in _MUTATION_TOOL_NAMES:
        return _evaluate_mutation_tool_block(payload, role, flags)
    if tool_lower in ("run_command", "execute_command", "bash"):
        return _evaluate_shell_tool_block(payload, tool_call, role, flags, exact_agent, explicit_raw, conv_id)
    return None

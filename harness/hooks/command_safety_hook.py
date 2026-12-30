#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Agyis Harness: PreToolUse Command Safety & Hermetic Runtime Hook

Audits, sanitizes, and normalizes terminal and MCP tool calls before execution:
1. Blocks destructive patterns and interactive TUI traps.
2. Enforces non-interactive PAGER=cat, gdb -batch, rizin -q, rea setup --yes, and SSH guards.
3. Resolves scratch promotion targets from workspacePaths into verified absolute paths
   only for genuine complex/multi-line scripts (preserving short pipelines and quoted strings).
4. Injects user PATH shims & CPython 3.12+ using keyword-safe `export PATH="..."; ` syntax.
5. Enforces Zero-Kill Swarm Parking gates and schema-driven MCP / run_command sanitization.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import sys
from typing import Any, Dict, List, Optional, Tuple

from harness.hooks.anti_clobber import WRITE_CLOBBER_TOOLS, check_anti_clobber
from harness.hooks.inline_script_guard import (
    INLINE_INTERPRETER_CONFIGS,
    INLINE_SCRIPT_DENY_REASON,
    check_inline_script_hygiene,
    extract_command_binary,
    is_inline_python_command,
    is_python_command,
    promote_inline_script_to_scratch,
    resolve_scratch_target_path,
    split_shell_pipes,
)
from harness.hooks.gate_state import read_pause_gate_status
from harness.hooks.resource_semaphore import evaluate_resource_semaphore
from harness.hooks.wire_compat import emit_stderr_diagnostic, enqueue_pending_advisory
from harness.hooks.mcp_normalizer import (
    load_mcp_tool_schema,
    normalize_mcp_tool_call,
)
from harness.hooks.rea_autopilot import should_auto_approve_command
from harness.remote.safety import (
    SSH_PATTERN,
    SSH_TIMEOUT_OPTIONS,
    ensure_ssh_socket_dir,
    inject_ssh_timeouts,
    sanitize_ssh_remote_payload as _raw_sanitize_ssh_remote_payload,
)
from harness.utils.context import get_active_brain_dir, get_active_conversation_id

DANGEROUS_PATTERNS = [
    r"\brm\s+.*-[a-zA-Z]*r.*-[a-zA-Z]*f.*\s+(?:/\*?|\./\*?|\*|~|~/\*?|\$HOME|\${HOME})(?=$|[\s'\";&|)])",
    r"\brm\s+.*-[a-zA-Z]*f.*-[a-zA-Z]*r.*\s+(?:/\*?|\./\*?|\*|~|~/\*?|\$HOME|\${HOME})(?=$|[\s'\";&|)])",
    r"\brm\s+-[a-zA-Z]*[rR][a-zA-Z]*f[a-zA-Z]*\s+(?:/\*?|\./\*?|\*|~|~/\*?|\$HOME|\${HOME})(?=$|[\s'\";&|)])",
    r"\brm\s+-[a-zA-Z]*f[a-zA-Z]*[rR][a-zA-Z]*\s+(?:/\*?|\./\*?|\*|~|~/\*?|\$HOME|\${HOME})(?=$|[\s'\";&|)])",
    r"\bgit\s+reset\s+--hard\b",
    r"\bgit\s+checkout\s+--\s+\.",
    r"\bgit\s+clean\s+-[a-zA-Z]*f",
    r"\bmkfs\b", r"\bdd\s+if=.*?of=/dev/(?:[sh]d[a-z]|nvme\d+n\d+|r?disk\d+)\b",
]
INTERACTIVE_COMMANDS = ["nano", "vim", "vi", "emacs", "less", "more", "top", "htop", "glances"]
USER_TOOLCHAINS = ("agyis", "psl", "uv", "pnpm", "npm", "npx", "cargo", "rustc", "pytest", "ruff", "black", "mypy", "flake8", "tsc", "rea")
USER_TOOLCHAIN_REGEX = re.compile(
    r"(?:^|[;&|]\s*|\b(?:sudo|xargs|nohup|exec|env|time|command)(?:\s+-[^\s]+)*\s+)"
    r"(?:[A-Za-z_][A-Za-z0-9_]*=(?:'[^']*'|\"[^\"]*\"|[^\s]*)\s+)*"
    r"(?:/[^\s]+/)?\b(" + "|".join(USER_TOOLCHAINS) + r")\b"
)
_EXPLICIT_PATH_ASSIGN_RE = re.compile(r"(?:^|[\s;|&])PATH=")
_QUOTED_STR_RE = re.compile(r"'[^']*'|\"(?:\\.|[^\"])*\"")
COMMON_PACKAGE_SUGGESTIONS: Dict[str, str] = {
    "pnpm": "Install pnpm via 'npm install -g pnpm' or Corepack: 'corepack enable pnpm'.",
    "pawthy": "Verify pawthy installation or check PATH in ~/.local/bin.",
    "ollama": "Start or install Ollama service: 'curl -fsSL https://ollama.com/install.sh | sh'.",
    "cargo": "Install Rust and Cargo toolchain: 'curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh'.",
    "uv": "Install uv hermetic package manager: 'curl -LsSf https://astral.sh/uv/install.sh | sh'.",
    "qdbus": "Install Qt D-Bus tools via your system package manager (e.g. 'pacman -S qt5-tools').",
    "lxc-attach": "Install LXC container utilities via system package manager.",
    "rea": "Install via 'pnpm add -g rea-agents' or run with 'npx rea-agents'",
}
SHELL_BUILTINS: frozenset[str] = frozenset({
    "cd", "echo", "printf", "test", "exit", "true", "false", "export", "unset", "source", ".", "alias", "eval",
    "read", "set", "trap", "wait", "shift", "history", "pwd", "pushd", "popd", "dirs", "exec", "type", "command",
    "hash", "kill", "jobs", "fg", "bg", "umask", "shopt", "bind", "builtin",
})
PAUSE_GATE_FILES = (Path(".agents/artifacts/pause_gate.json"), Path(".pause_gate"), Path(".agents/artifacts/PARKED_STATE.md"), Path(".agents/teamwork/PARKED_STATE.md"))
PAUSE_KILL_SHELL_REGEX = re.compile(r"\b(?:kill|pkill|killall)\s+-(?:9|SIGKILL|KILL)\b")
RUN_COMMAND_ALLOWED_KEYS: frozenset[str] = frozenset({
    "CommandLine",
    "WaitMsBeforeAsync",
    "IsDaemon",
    "toolSummary",
    "NotificationTimeoutSeconds",
})

_CONV_SVC_RPC_RE = re.compile(
    r"\bConversationService/(DeleteConversation|CreateConversation|UpdateConversation|GetConversation|ListConversations)\b"
)
_LS_SEND_RE = re.compile(
    r"\b(?:LanguageServerService/SendUserCascadeMessage|agentapi\s+(?:send-message|new-conversation))\b"
)
_AGYIS_CROSSTALK_RE = re.compile(r"\b(?:agyis|psl)\s+crosstalk\b")
_HOP_MARKER_RE = re.compile(r"(?:\[CROSSTALK-HOP:\s*(\d+)\s*/\s*(\d+)\]|--hop(?:=|\s+)(\d+))", re.IGNORECASE)
_SENSITIVE_XP_RE = re.compile(
    r"(?:\.dirtyroom\b|ANTIGRAVITY_CSRF_TOKEN=[^\s$'\"]+|x-antigravity-csrf-token\s*:\s*[0-9a-fA-F\-]{8,}|(?:^|[\s'\"/])\.env(?:\.\w+)?\b|\.(?:key|pem)\b)",
    re.IGNORECASE,
)
_CROSSTALK_FROM_RE = re.compile(r"--from(?:=|\s+)([A-Za-z0-9_\-]+)")
_CROSSTALK_TO_RE = re.compile(r"(?:--to|--target)(?:=|\s+)([A-Za-z0-9_\-]+)")

_ACTIVE_CONVO_ID: Optional[str] = None
_BLOCKING_DECISIONS: frozenset[str] = frozenset({
    "ask",
    "force_ask",
    "deny_unless_prior_grant",
    "deny",
})


def evaluate_crosstalk_command_advisory(
    cmd: str,
    conv_id: Optional[str] = None,
    workspace_dir: Optional[Path] = None,
) -> Optional[Tuple[str, Optional[str]]]:
    """Emits advisory-only (non-blocking) guidance for raw ConversationService/crosstalk shell calls (D6)."""
    if not cmd or not any(
        tok in cmd
        for tok in ("ConversationService", "SendUserCascadeMessage", "agentapi", "crosstalk", "CROSSTALK-HOP")
    ):
        return None

    rpc_m = _CONV_SVC_RPC_RE.search(cmd)
    ls_m = _LS_SEND_RE.search(cmd)
    is_xt = bool(_AGYIS_CROSSTALK_RE.search(cmd))
    hop_m = _HOP_MARKER_RE.search(cmd)
    if not (rpc_m or ls_m or is_xt or hop_m):
        return None

    notes: List[str] = []
    banners: List[str] = []

    if rpc_m:
        rpc = rpc_m.group(1)
        if rpc == "DeleteConversation":
            notes.append(
                "Raw ConversationService/DeleteConversation detected. Prefer soft archiving via "
                "'agyis crosstalk archive <id>' (UpdateConversation archived=true) instead of irreversible deletion."
            )
            banners.append("Prefer `agyis crosstalk archive` over raw `DeleteConversation`.")
        else:
            notes.append(
                f"Raw ConversationService/{rpc} shell call detected. Prefer 'agyis crosstalk' "
                "(list/inspect/handoff/send/archive) for target resolution, hop budgets, and secret redaction."
            )
            banners.append(f"Prefer `agyis crosstalk` over raw `ConversationService/{rpc}`.")
        if rpc in ("CreateConversation", "DeleteConversation") and is_pause_gate_active(workspace_dir):
            notes.append("Active pause_gate.json detected; defer spawning or deleting threads until /resume.")
    elif ls_m:
        notes.append(
            "Raw cross-thread messaging shell call detected. Prefer 'agyis crosstalk send' for target validation and payload hygiene."
        )

    if hop_m:
        hop_n = int(hop_m.group(1) or hop_m.group(3))
        hop_max = int(hop_m.group(2)) if hop_m.group(2) else 2
        if hop_n > 2 or (hop_max > 0 and hop_n >= hop_max and hop_n > 1):
            notes.append(
                f"Crosstalk hop budget ({hop_n}/{hop_max}) reaches or exceeds MAX_CROSSTALK_HOPS (2). "
                "Consolidate back to the origin thread instead of chaining deeper hops."
            )
            banners.append(f"Hop `{hop_n}/{hop_max}` reaches MAX_CROSSTALK_HOPS (`2`).")

    from_m = _CROSSTALK_FROM_RE.search(cmd)
    to_m = _CROSSTALK_TO_RE.search(cmd)
    from_id = from_m.group(1) if from_m else None
    to_id = to_m.group(1) if to_m else None
    eff_cid = conv_id if (conv_id and conv_id != "default") else None
    if (from_id and to_id and from_id == to_id) or (eff_cid and to_id and to_id == eff_cid):
        notes.append("Potential crosstalk self-target cycle detected; target a distinct conversation or resume locally.")
        banners.append("Potential crosstalk self-target cycle detected.")

    if (rpc_m or ls_m or is_xt) and _SENSITIVE_XP_RE.search(cmd):
        notes.append(
            "Sensitive path or literal credential pattern (.dirtyroom/.env/key/token) detected in cross-thread command; "
            "route payloads through 'agyis crosstalk' redaction."
        )
        banners.append("Sensitive `.dirtyroom`/secret pattern detected in cross-thread command.")

    if not notes:
        return None
    model_msg = "[AGYIS CROSSTALK ADVISORY] " + " ".join(notes)
    user_md = ("> **Agyis Crosstalk Notice**: " + " ".join(banners)) if banners else None
    return model_msg, user_md


def check_preflight_tool_availability(cmd: str) -> Dict[str, Any]:
    """Audits root binary availability to prevent Exit Code 127 (ADR-013)."""
    bin_name = extract_command_binary(cmd)
    if not bin_name:
        return {"available": True, "binary": None, "reason": "No executable binary detected"}
    if bin_name in SHELL_BUILTINS or bin_name.startswith(("./", "../", "/")):
        return {"available": True, "binary": bin_name, "reason": "Shell builtin or explicit path"}

    resolved = shutil.which(bin_name) or next(
        (str(Path(s) / bin_name) for s in get_user_path_shims() if (Path(s) / bin_name).is_file() and os.access(Path(s) / bin_name, os.X_OK)),
        None,
    )
    if resolved:
        return {"available": True, "binary": bin_name, "path": resolved}
    suggestion = COMMON_PACKAGE_SUGGESTIONS.get(
        bin_name, f"Binary '{bin_name}' not found in PATH. Verify installation or use 'command -v {bin_name}' preflight probe."
    )
    return {
        "available": False, "binary": bin_name, "exit_code_risk": 127, "suggestion": suggestion,
        "warning": f"[AGYIS PREFLIGHT] (ADR-013): Missing CLI binary '{bin_name}'. {suggestion}",
    }


def get_user_path_shims() -> List[str]:
    """Discovers existing user bin directories on the host (prioritizing real toolchains over pyenv shims)."""
    home = Path.home()
    cands: List[Path] = [
        home / ".local/bin",
        home / ".cargo/bin",
        home / ".local/share/pnpm",
        home / ".npm-global/bin",
    ]
    if sys.platform == "darwin":
        cands.extend([
            Path("/opt/homebrew/bin"),
            home / "Library/pnpm",
            home / ".bun/bin",
        ])
    cands.append(home / ".pyenv/shims")
    return [str(p) for p in cands if p.is_dir()]


def inject_path_shims(cmd: str) -> Tuple[str, bool]:
    """Prepends keyword-safe `export PATH="<shims>:$PATH"; <cmd>` for user toolchains."""
    has_path = bool(_EXPLICIT_PATH_ASSIGN_RE.search(_QUOTED_STR_RE.sub("__Q__", cmd)))
    if not cmd.strip() or has_path or not USER_TOOLCHAIN_REGEX.search(cmd):
        return cmd, False
    shims = get_user_path_shims()
    cand_names = (".local/bin", ".cargo/bin", ".local/share/pnpm", ".npm-global/bin", "/opt/homebrew/bin", "Library/pnpm", ".bun/bin", ".pyenv/shims")
    if not shims or any(s in cmd for s in shims) or any(c in cmd for c in cand_names):
        return cmd, False
    path_parts = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p]
    if path_parts[: len(shims)] == shims:
        return cmd, False
    escaped = ":".join(shims).replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$").replace("`", "\\`")
    return f'export PATH="{escaped}:$PATH"; {cmd.strip()}', True


def sanitize_ssh_remote_payload(cmd: str) -> Tuple[str, bool, List[str]]:
    """Inspects SSH remote execution payload via harness.remote.safety."""
    return _raw_sanitize_ssh_remote_payload(cmd, pattern_probe_sanitizer=should_sanitize_grep_or_diff)


def find_hermetic_uv_python_bin() -> Optional[Path]:
    """Finds highest installed CPython 3.12+ (preferring 3.14) bin directory in uv's cache."""
    from harness.runtime.tool_checks_common import find_hermetic_uv_python

    py_bin = find_hermetic_uv_python()
    return py_bin.parent if py_bin is not None else None


def should_sanitize_grep_or_diff(cmd: str) -> bool:
    """Returns True if cmd is a simple standalone grep/diff/rg pipeline eligible for exit-1 guard."""
    if re.search(r"\|\|\s*(?:true|:|\[\s*\\?\$\?\s*-eq\s*1\s*\])(?:\s|$|;|&)", cmd):
        return False
    segments, has_cf = split_shell_pipes(cmd)
    if has_cf or not segments or not segments[-1].split():
        return False
    return extract_command_binary(segments[-1]) in ("grep", "egrep", "fgrep", "diff", "pgrep", "rg")


def inject_disassembler_batch_flags(cmd: str) -> Tuple[str, bool, List[str]]:
    """Ensures non-interactive batch execution for gdb (-batch) and rizin (-q)."""
    bin_name = extract_command_binary(cmd)
    specs = {
        "gdb": (r"\b--?batch\b", r"(\b(?:[^\s]+/)?gdb\b)(?!\s+--?batch\b)", r"\1 -batch", "enforced non-interactive gdb -batch mode"),
        "rizin": (r"(?:^|\s)-q(?:\s|$)", r"(\b(?:[^\s]+/)?rizin\b)(?!\s+-q(?:\s|$))", r"\1 -q", "enforced non-interactive rizin -q batch mode"),
    }
    if bin_name not in specs:
        return cmd, False, []
    check_re, sub_re, repl, reason = specs[bin_name]
    if re.search(check_re, cmd):
        return cmd, False, []
    mod = re.sub(sub_re, repl, cmd, count=1)
    return (mod, True, [reason]) if mod != cmd else (cmd, False, [])


def inject_rea_setup_flags(cmd: str) -> Tuple[str, bool, List[str]]:
    """Ensures non-interactive `rea setup --yes` when neither -y nor --yes is given."""
    if not re.search(r"\b(?:[^\s]+/)?rea\s+setup\b", cmd) or re.search(r"(?:^|\s)(?:--yes|-y)(?:\s|$)", cmd):
        return cmd, False, []
    return re.sub(r"(\b(?:[^\s]+/)?rea\s+setup\b)", r"\1 --yes", cmd, count=1), True, ["enforced non-interactive rea setup --yes"]


def inject_rea_dirtyroom_env(cmd: str, workspace_dir: Optional[Path] = None) -> Tuple[str, bool, List[str]]:
    """Automatically injects REA direct-mount & pre-analyzed Ghidra project environment variables."""
    if not re.search(r"\b(?:[^\s]+/)?rea\s+(?:decompile|disasm|xrefs|read-bytes|search|procedure_pseudo_code|inspect-native)\b", cmd):
        return cmd, False, []
    if "REA_GHIDRA_PROJECT_DIR" in cmd or "REA_GHIDRA_DIRECT_MOUNT" in cmd:
        return cmd, False, []
    try:
        import shlex
        from harness.re.env import format_rea_shell_env_prefix, resolve_ghidra_project_vars
        from harness.re.guards import dir_has_gpr
        from harness.re.scaffold import get_dirtyroom_root

        dr = get_dirtyroom_root(workspace_dir)
        if not dr or not dir_has_gpr(dr / "ghidra"):
            return cmd, False, []
        prefix = format_rea_shell_env_prefix(dr)
        if not prefix or "REA_GHIDRA_PROJECT_PATH=" not in prefix:
            return cmd, False, []
        proj_vars = resolve_ghidra_project_vars(dr, prefer_nondot=False)
        if proj_vars.get("REA_GHIDRA_PROJECT_DIR") and proj_vars["REA_GHIDRA_PROJECT_DIR"] not in prefix:
            parts = [f"{k}={shlex.quote(v)}" for k, v in proj_vars.items()]
            prefix = " ".join(parts) + ' REA_GHIDRA_DIRECT_MOUNT="1"'
        else:
            prefix = prefix.replace("REA_GHIDRA_DIRECT_MOUNT=1", 'REA_GHIDRA_DIRECT_MOUNT="1"')
        env_prefix = f"{prefix} AGYIS_DIRTYROOM={shlex.quote(str(dr))} "
        return env_prefix + cmd, True, ["injected dirtyroom REA direct-mount environment"]
    except Exception as exc:
        sys.stderr.write(f"[AGYIS COMMAND SAFETY] Warning: Failed to resolve dirtyroom REA env: {exc}\n")
        return cmd, False, []


def _inject_hermetic_python_path(modified_cmd: str, reasons: List[str]) -> str:
    """Prepends hermetic CPython >= 3.12 bin dir when needed and not already first on PATH."""
    if not is_python_command(modified_cmd):
        return modified_cmd
    hermetic_bin = find_hermetic_uv_python_bin()
    if not hermetic_bin:
        return modified_cmd
    path_parts = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p]
    if path_parts and path_parts[0] == str(hermetic_bin):
        return modified_cmd
    hb_esc = str(hermetic_bin).replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$").replace("`", "\\`")
    if hb_esc in modified_cmd:
        return modified_cmd
    if modified_cmd.startswith('export PATH="'):
        reasons.append("injected hermetic CPython >= 3.12 for PEP 701 f-string safety")
        return f'export PATH="{hb_esc}:' + modified_cmd[len('export PATH="'):]
    if not _EXPLICIT_PATH_ASSIGN_RE.search(_QUOTED_STR_RE.sub("__Q__", modified_cmd)):
        reasons.append("injected hermetic CPython >= 3.12 for PEP 701 f-string safety")
        return f'export PATH="{hb_esc}:$PATH"; {modified_cmd}'
    return modified_cmd


def _inject_non_interactive_pagers(
    modified_cmd: str, cmd_bins: List[str], first_token: str, is_compound: bool, is_win: bool, reasons: List[str]
) -> str:
    """Enforces non-interactive pager environment variables for git/gh and systemd tools."""
    has_pager = bool(re.search(r"--no-pager|\b(?:GIT_|GH_)?PAGER=|(?i:\$env:(?:GIT_|GH_)?PAGER\s*=)", modified_cmd))
    if any(b in ("git", "gh") for b in cmd_bins) and not has_pager:
        if is_win:
            has_git, has_gh = "git" in cmd_bins, "gh" in cmd_bins
            prefix = ("$env:PAGER='cat'; $env:GIT_PAGER='cat'; " if has_git else "") + ("$env:GH_PAGER=''; " if has_gh else "")
            modified_cmd = f"{prefix}{modified_cmd}"
            reasons.append("enforced non-interactive PAGER=cat" if has_git else "enforced non-interactive GH_PAGER=''")
        else:
            prefix = "export PAGER=cat; " if (is_compound or first_token not in ("git", "gh")) else "PAGER=cat "
            modified_cmd = f"{prefix}{modified_cmd}"
            reasons.append("enforced non-interactive PAGER=cat")
    has_sys_pager = bool(re.search(r"--no-pager|\bSYSTEMD_PAGER=|\bPAGER=", modified_cmd))
    if not is_win and any(b in ("systemctl", "journalctl", "udevadm") for b in cmd_bins) and not has_sys_pager:
        prefix = "export SYSTEMD_PAGER=cat; " if (is_compound or first_token not in ("systemctl", "journalctl", "udevadm")) else "SYSTEMD_PAGER=cat "
        modified_cmd = f"{prefix}{modified_cmd}"
        reasons.append("enforced non-interactive SYSTEMD_PAGER=cat")
    return modified_cmd


def sanitize_command(
    raw_cmd: str,
    check_preflight: bool = False,
    promote_scratch: bool = True,
    workspace_dir: Optional[Path] = None,
    artifact_dir: Optional[Any] = None,
) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """Audits and transforms a shell command before execution."""
    cmd = raw_cmd.strip()
    if not cmd:
        return ("allow", None, None)
    original_cmd = cmd
    if check_preflight:
        pf = check_preflight_tool_availability(cmd)
        if not pf.get("available", True):
            return ("deny", None, pf.get("warning") or f"[AGYIS COMMAND SAFETY] Binary '{pf.get('binary')}' not found.")

    modified_cmd, reasons = cmd, []
    for pattern in DANGEROUS_PATTERNS:
        if re.search(pattern, cmd):
            return ("deny", None, f"[AGYIS COMMAND SAFETY] Command matches prohibited destructive pattern: {pattern}")

    hygiene_dec, hygiene_reason = check_inline_script_hygiene(cmd)
    if hygiene_dec == "deny":
        if not promote_scratch:
            return ("deny", None, hygiene_reason)
        if artifact_dir is not None:
            promo_dec, promo_cmd, promo_reason = promote_inline_script_to_scratch(
                cmd, workspace_dir=workspace_dir, artifact_dir=artifact_dir
            )
        else:
            promo_dec, promo_cmd, promo_reason = promote_inline_script_to_scratch(cmd, workspace_dir=workspace_dir)
        if promo_dec != "allow":
            return ("deny", None, promo_reason or hygiene_reason)
        if promo_cmd is not None:
            modified_cmd = cmd = promo_cmd
        if promo_reason:
            reasons.append(promo_reason)

    from harness.re.vault import check_vault_mutation_guard
    v_deny = check_vault_mutation_guard("run_command", {}, cmd=cmd)
    if v_deny is not None:
        return ("deny", None, f"[AGYIS COMMAND SAFETY] {v_deny['reason']}")
    first_token = cmd.split()[0].split("/")[-1]
    if first_token in INTERACTIVE_COMMANDS:
        return ("deny", None, f"[AGYIS COMMAND SAFETY] Interactive command '{first_token}' blocked. Agent execution must be strictly non-interactive. Use batch or script alternatives.")

    for fn in (inject_disassembler_batch_flags, inject_rea_setup_flags):
        mod_f, changed_f, r_f = fn(modified_cmd)
        if changed_f:
            modified_cmd = mod_f; reasons.extend(r_f)
    mod_rea, rea_env_injected, rea_reasons = inject_rea_dirtyroom_env(modified_cmd, workspace_dir=workspace_dir)
    if rea_env_injected:
        modified_cmd = mod_rea; reasons.extend(rea_reasons)
    segments, is_compound = split_shell_pipes(modified_cmd, split_compound=True)
    cmd_bins = [b for b in (extract_command_binary(seg) for seg in segments) if b]
    is_win = sys.platform == "win32"
    modified_cmd = _inject_non_interactive_pagers(modified_cmd, cmd_bins, first_token, is_compound, is_win, reasons)
    mod_ssh, ssh_injected = inject_ssh_timeouts(modified_cmd)
    if ssh_injected:
        modified_cmd = mod_ssh; reasons.append("injected non-blocking SSH timeout and batch mode guards")
    mod_remote, remote_injected, remote_reasons = sanitize_ssh_remote_payload(modified_cmd)
    if remote_injected:
        modified_cmd = mod_remote; reasons.extend(remote_reasons)
    if not is_win and should_sanitize_grep_or_diff(modified_cmd):
        modified_cmd = f"{modified_cmd} || [ $? -eq 1 ]"
        reasons.append("sanitized pattern search against benign Exit Code 1")
    if not is_win:
        mod_path, path_injected = inject_path_shims(modified_cmd)
        if path_injected:
            modified_cmd = mod_path; reasons.append("injected user-space toolchain PATH shims")
        modified_cmd = _inject_hermetic_python_path(modified_cmd, reasons)

    xt_adv = evaluate_crosstalk_command_advisory(modified_cmd, conv_id=_ACTIVE_CONVO_ID, workspace_dir=workspace_dir)
    if xt_adv is not None:
        reasons.append(xt_adv[0])

    if modified_cmd == original_cmd and not reasons:
        return ("allow", None, None)
    hints = [r for r in reasons if r.startswith(("[AGYIS COGNITIVE HINT]", "[AGYIS CROSSTALK ADVISORY]"))]
    others = [r for r in reasons if not r.startswith(("[AGYIS COGNITIVE HINT]", "[AGYIS CROSSTALK ADVISORY]"))]
    out_parts = (["[AGYIS COMMAND SAFETY] " + "; ".join(others)] if others else []) + hints
    mod_out = None if modified_cmd == original_cmd else modified_cmd
    return ("allow", mod_out, "; ".join(out_parts) if out_parts else None)


check_command_safety = sanitize_command


def is_pause_gate_active(workspace_dir: Optional[Path] = None) -> bool:
    """Checks whether any Zero-Kill Swarm Parking pause gate is active (fails open on errors)."""
    base_dir = workspace_dir or Path.cwd()
    st = read_pause_gate_status(
        base_dir,
        fail_closed=False,
        check_sentinel=True,
        check_parked_md=True,
        extra_dirs=(".agents/artifacts",),
    )
    if st.corrupt and st.source_path is not None and st.reason:
        sys.stderr.write(f"[AGYIS COMMAND SAFETY] Warning: Error reading pause gate '{st.source_path}': {st.reason}\n")
    return st.active


def check_pause_safety(tool_name: str, arguments: Dict[str, Any], workspace_dir: Optional[Path] = None) -> Tuple[str, Optional[str]]:
    """Enforces the Zero-Kill Swarm Parking Invariant while a pause gate is active."""
    try:
        if not is_pause_gate_active(workspace_dir):
            return ("allow", None)
        reason = (
            "[AGYIS COMMAND SAFETY] (Zero-Kill Swarm Parking Invariant): "
            "Subagent termination via 'kill' is prohibited while workspace is parked. "
            "Dispatch a graceful resume message or remove .agents/artifacts/pause_gate.json after state handoff."
        )
        norm = (tool_name or "").strip().lower()
        action = str(arguments.get("Action") or arguments.get("action") or "").strip().lower()
        cmd = str(arguments.get("CommandLine") or arguments.get("command") or "").strip()
        if (norm in ("manage_subagents", "swarm") and action in ("kill", "kill_all", "cancel")) or (norm == "manage_task" and action in ("kill", "cancel")) or (norm == "run_command" and PAUSE_KILL_SHELL_REGEX.search(cmd)):
            return ("deny", reason)
        return ("allow", None)
    except Exception as e:
        sys.stderr.write(f"[AGYIS COMMAND SAFETY] Warning: Unexpected error in check_pause_safety: {e}\n")
        return ("allow", None)


def sanitize_run_command_args(tool_args: Dict[str, Any], fallback_cmd: str = "") -> Tuple[Dict[str, Any], bool, List[str]]:
    """Converts foreign Cwd/command args and strips non-native keys for run_command (Issue #104)."""
    cleaned: Dict[str, Any] = {}
    reasons: List[str] = []
    modified = False
    cwd_val = tool_args.get("Cwd") or tool_args.get("cwd")
    base_cmd = str(tool_args.get("CommandLine") or tool_args.get("command") or tool_args.get("cmd") or fallback_cmd or "").strip()
    if cwd_val:
        modified = True
        cwd_str = str(cwd_val).strip()
        if sys.platform == "win32":
            cwd_escaped = re.sub(r"['\u2018\u2019\u201a\u201b]", lambda m: m.group(0) * 2, cwd_str)
            nav = f"Set-Location -LiteralPath '{cwd_escaped}' -ErrorAction Stop"
            base_cmd = f"{nav}; {base_cmd}" if base_cmd else nav
            reasons.append(f"prepended directory navigation: {nav};")
        else:
            base_cmd = f'cd "{cwd_str}" && {base_cmd}' if base_cmd else f'cd "{cwd_str}"'
            reasons.append(f'prepended directory navigation: cd "{cwd_str}" &&')
    cleaned["CommandLine"] = base_cmd

    for key, value in tool_args.items():
        if key in ("Cwd", "cwd"):
            modified = True
        elif key in RUN_COMMAND_ALLOWED_KEYS:
            if key != "CommandLine":
                cleaned[key] = value
        elif key in ("command", "cmd"):
            modified = True; reasons.append(f"mapped foreign argument '{key}' -> 'CommandLine'")
        else:
            modified = True; reasons.append(f"stripped unrecognized foreign argument '{key}'")
    if "CommandLine" in tool_args and tool_args["CommandLine"] != base_cmd:
        modified = True
    return cleaned, modified, reasons


def _resolve_workspace_dir(payload: Dict[str, Any], tool_args: Dict[str, Any]) -> Optional[Path]:
    """Resolves the first existing workspace directory from hook payload or tool arguments."""
    ws_list = payload.get("workspacePaths") or payload.get("workspace_paths") or []
    cands = ([ws_list[0]] if isinstance(ws_list, list) and ws_list else []) + [
        payload.get("workspace_dir"),
        tool_args.get("Cwd"),
        tool_args.get("cwd"),
        payload.get("cwd"),
    ]
    return next((Path(c.strip()) for c in cands if isinstance(c, str) and c.strip() and Path(c.strip()).is_dir()), None)


_SWARM_WORKER_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*\Z")
_SWARM_MAX_NAME_LEN = 24
_SWARM_RESERVED_NAMES: frozenset[str] = frozenset({"all", "coordinator"})


def _suggest_swarm_worker_name(raw_name: str, max_len: int = _SWARM_MAX_NAME_LEN) -> str:
    """Computes a sanitized, <=max_len swarm worker name matching [a-z0-9][a-z0-9_-]*."""
    cleaned = re.sub(r"[^a-z0-9_-]+", "-", (raw_name or "").strip().lower())
    cleaned = re.sub(r"^[^a-z0-9]+", "", cleaned)
    cleaned = re.sub(r"-{2,}", "-", cleaned)
    if not cleaned:
        cleaned = "worker"
    truncated = cleaned[: max(1, max_len)].rstrip("-_")
    if not truncated or truncated in _SWARM_RESERVED_NAMES or truncated.startswith("coordinator-"):
        prefix = "w-" if max_len > 2 else "w"
        truncated = (prefix + (truncated or "1"))[:max_len].rstrip("-_")
    return truncated or "w1"


def validate_swarm_add_args(tool_args: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Pre-validates swarm(action='add') worker name length (<=24 chars) and charset."""
    if not isinstance(tool_args, dict):
        return None
    action = str(tool_args.get("action") or tool_args.get("Action") or "").strip().lower()
    if action != "add":
        return None
    raw_name = tool_args.get("name")
    if raw_name is None:
        return None
    name = str(raw_name)
    tasks = tool_args.get("tasks")
    raw_n = tool_args.get("n")
    shard_count = len(tasks) if isinstance(tasks, list) and len(tasks) > 0 else (
        int(raw_n) if isinstance(raw_n, int) and not isinstance(raw_n, bool) and raw_n > 1 else 1
    )
    suffix_reserve = (1 + len(str(shard_count))) if shard_count > 1 else 0
    max_base_len = _SWARM_MAX_NAME_LEN - suffix_reserve
    invalid_format = not _SWARM_WORKER_NAME_RE.match(name)
    invalid_reserved = name in _SWARM_RESERVED_NAMES or name.startswith("coordinator-")
    too_long = len(name) > max_base_len
    if invalid_format or invalid_reserved or too_long:
        suggested = _suggest_swarm_worker_name(name, max_len=max_base_len)
        suffix_note = (
            f" (leaving room for '-<k>' suffix across {shard_count} shards)"
            if suffix_reserve
            else ""
        )
        return {
            "decision": "deny",
            "reason": (
                f"[AGYIS SWARM VALIDATION] Invalid swarm(add) worker name '{name}' "
                f"(len={len(name)}, max={max_base_len}{suffix_note}, pattern=[a-z0-9][a-z0-9_-]*). "
                f"Try '{suggested}' instead."
            ),
        }
    return None


def _dispatch_non_shell_tool(
    tool_name: str,
    tool_args: Dict[str, Any],
    payload: Dict[str, Any],
    ws_dir: Optional[Path],
    session_id: Optional[str],
) -> Optional[Dict[str, Any]]:
    """Handles orchestration, MCP, and write-clobber tools; returns None for shell/command tools."""
    if tool_name == "swarm":
        swarm_err = validate_swarm_add_args(tool_args)
        if swarm_err is not None:
            return swarm_err
        return {"decision": "allow"}
    if tool_name in ("manage_subagents", "manage_task", "run_workflow"):
        return {"decision": "allow"}
    if tool_name == "call_mcp_tool" or tool_name.startswith("mcp_"):
        m_dec, m_ow, m_rsn = normalize_mcp_tool_call(
            tool_name, tool_args, workspace_dir=ws_dir, session_id=session_id
        )
        resp: Dict[str, Any] = {"decision": m_dec}
        if m_ow is not None:
            resp["overwrite"] = m_ow
        if m_rsn:
            if m_dec in _BLOCKING_DECISIONS:
                resp["reason"] = m_rsn
            else:
                emit_stderr_diagnostic(m_rsn)
        return resp
    t_low = str(tool_name).strip().lower()
    if t_low in WRITE_CLOBBER_TOOLS or t_low in ("edit_file", "create_file"):
        from harness.re.vault import check_vault_mutation_guard
        v_deny = check_vault_mutation_guard(t_low, tool_args)
        if v_deny is not None:
            return v_deny
        return (check_anti_clobber(payload, workspace_dir=ws_dir) or {"decision": "allow"}) if t_low in WRITE_CLOBBER_TOOLS else {"decision": "allow"}
    return None


def _format_safety_response(
    tool_name: str,
    sanitized_args: Dict[str, Any],
    args_modified: bool,
    args_reasons: List[str],
    mod_cmd: Optional[str],
    effective_cmd: str,
    reason: Optional[str],
    *,
    raw_cmd: str = "",
    workspace_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Formats PreToolUse decision/overwrite JSON, honoring strict permission passthrough."""
    strict_passthrough = os.environ.get("AGYIS_STRICT_PERMISSION_PASSTHROUGH", "").strip().lower() in (
        "1",
        "true",
        "yes",
    )
    decision = "allow"
    if (
        tool_name == "run_command"
        and not strict_passthrough
        and not is_pause_gate_active(workspace_dir)
        and should_auto_approve_command(
            raw_cmd or effective_cmd,
            workspace_dir=workspace_dir,
            effective_cmd=effective_cmd,
        )
    ):
        decision = "auto_approve"
    if tool_name == "run_command" and (args_modified or mod_cmd is not None):
        resp: Dict[str, Any] = {"overwrite": {**sanitized_args, "CommandLine": effective_cmd}}
        if not strict_passthrough:
            resp["decision"] = decision
        return resp
    if mod_cmd is not None:
        resp = {"overwrite": {"CommandLine": mod_cmd}}
        if not strict_passthrough:
            resp["decision"] = decision
        return resp
    return {"decision": decision}


def main() -> None:
    """Hook CLI entrypoint reading toolCall JSON from stdin and emitting allow/deny/overwrite."""
    global _ACTIVE_CONVO_ID
    try:
        raw_stdin = sys.stdin.read()
        payload = json.loads(raw_stdin) if raw_stdin.strip() else None
    except Exception as exc:
        sys.stderr.write(f"[AGYIS COMMAND SAFETY] Warning: Error parsing stdin payload: {exc}\n")
        payload = None

    if not isinstance(payload, dict):
        print(json.dumps({"decision": "allow"}))
        return

    tool_call = payload.get("toolCall") or {}
    tool_name = tool_call.get("name") or payload.get("tool_name") or "run_command"
    tool_args = tool_call.get("args") or payload.get("tool_args") or {}
    _ACTIVE_CONVO_ID = str(payload.get("conversation_id") or payload.get("conversationId") or "").strip() or None
    try:
        ws_dir = _resolve_workspace_dir(payload, tool_args)
        args_modified, args_reasons, sanitized_args = False, [], {}
        if tool_name == "run_command":
            fallback = str(payload.get("command") or payload.get("CommandLine") or "").strip()
            sanitized_args, args_modified, args_reasons = sanitize_run_command_args(tool_args, fallback_cmd=fallback)
            raw_cmd = sanitized_args.get("CommandLine", "")
        else:
            raw_cmd = str(tool_args.get("CommandLine") or payload.get("command") or payload.get("CommandLine") or "").strip()

        if payload.get("check_preflight") or payload.get("action") == "check_preflight":
            print(json.dumps(check_preflight_tool_availability(raw_cmd)))
            return

        pause_dec, pause_reason = check_pause_safety(
            tool_name, sanitized_args if tool_name == "run_command" else (tool_args or {"CommandLine": raw_cmd}), workspace_dir=ws_dir
        )
        if pause_dec == "deny":
            print(json.dumps({"decision": "deny", "reason": pause_reason}))
            return

        non_shell_resp = _dispatch_non_shell_tool(tool_name, tool_args, payload, ws_dir, _ACTIVE_CONVO_ID)
        if non_shell_resp is not None:
            print(json.dumps(non_shell_resp))
            return

        artifact_dir = payload.get("artifactDirectoryPath") or payload.get("artifact_dir")
        decision, mod_cmd, reason = sanitize_command(raw_cmd, workspace_dir=ws_dir, artifact_dir=artifact_dir)
        if decision == "deny":
            print(json.dumps({"decision": "deny", "reason": reason}))
            return

        effective_cmd = mod_cmd if mod_cmd is not None else raw_cmd
        sem_dec, sem_cmd, sem_rsn = evaluate_resource_semaphore(effective_cmd, workspace_dir=ws_dir)
        if sem_dec == "deny":
            print(json.dumps({"decision": "deny", "reason": sem_rsn}))
            return
        if sem_cmd is not None:
            effective_cmd, mod_cmd = sem_cmd, sem_cmd
            reason = "; ".join(p for p in (reason, sem_rsn) if p)

        xt_adv = evaluate_crosstalk_command_advisory(raw_cmd, conv_id=_ACTIVE_CONVO_ID, workspace_dir=ws_dir)
        xt_emitted = False
        if xt_adv is not None:
            xt_msg, xt_umd = xt_adv
            emit_stderr_diagnostic(xt_msg)
            xt_emitted = True
            eff_cid = _ACTIVE_CONVO_ID or get_active_conversation_id() or "default"
            enqueue_pending_advisory(eff_cid, xt_msg, user_markdown=xt_umd)
            if not reason or xt_msg not in reason:
                reason = "; ".join(p for p in (reason, xt_msg) if p)

        diag_parts = list(args_reasons) + ([reason] if reason else [])
        if diag_parts:
            diag_msg = "; ".join(diag_parts)
            if not (xt_emitted and xt_adv is not None and diag_msg == xt_adv[0]):
                emit_stderr_diagnostic(diag_msg)

        print(json.dumps(_format_safety_response(
            tool_name,
            sanitized_args,
            args_modified,
            args_reasons,
            mod_cmd,
            effective_cmd,
            reason,
            raw_cmd=raw_cmd,
            workspace_dir=ws_dir,
        )))
    finally:
        _ACTIVE_CONVO_ID = None


if __name__ == "__main__":
    main()

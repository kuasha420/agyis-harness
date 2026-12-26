# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Diff-aware Gate 2 evaluation, failure summary, and Operator Ledger rendering helpers.

Pure stdlib helpers extracted from `harness.fleet.harvest` to keep `harvest.py`
modular and enforce fail-closed diff-aware AFF defect partitioning against
pre-existing untouched base-branch debt.
"""

from __future__ import annotations

import json
from pathlib import Path
import posixpath
import re
import shlex
import subprocess
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from harness.utils.git import run_git
from harness.utils.state import sanitize_conv_id

GateRunner = Callable[[Sequence[str], Path, float], subprocess.CompletedProcess[str]]

MAX_DEFECT_SAMPLE = 10
MAX_NOTE_PREVIEW = 3
MAX_DETAIL_LEN = 200
MAX_FAILURE_SUMMARY_LEN = 320
_MULTI_SLASH_RE = re.compile(r"/+")
_UNSAFE_BASE_REF_RE = re.compile(r"^(?:HEAD(?:$|[\^~@:])|@(?:$|[\^~@:{]))", re.IGNORECASE)


def normalize_repo_rel_path(raw_path: str, wt_dir: Optional[Path] = None) -> str:
    """Normalize a repo-relative or worktree-absolute path to a POSIX relative path."""
    text = str(raw_path or "").strip()
    if not text:
        return ""
    text = _MULTI_SLASH_RE.sub("/", text.replace("\\", "/"))
    if wt_dir is not None:
        prefixes = [_MULTI_SLASH_RE.sub("/", wt_dir.as_posix()).rstrip("/") + "/"]
        try:
            resolved_prefix = _MULTI_SLASH_RE.sub("/", wt_dir.resolve().as_posix()).rstrip("/") + "/"
            if resolved_prefix not in prefixes:
                prefixes.append(resolved_prefix)
        except OSError:
            pass
        matched = False
        for pref in prefixes:
            if text.startswith(pref):
                text = text[len(pref) :].lstrip("/")
                matched = True
                break
        if not matched and Path(text).is_absolute():
            try:
                text = Path(text).resolve().relative_to(wt_dir.resolve()).as_posix()
            except (OSError, ValueError):
                pass
    while text.startswith("./"):
        text = text[2:]
    if not text or text == ".":
        return ""
    norm = posixpath.normpath(text)
    if norm in ("", "."):
        return ""
    return norm


def _parse_nul_paths(stdout: Optional[str], wt_dir: Path) -> List[str]:
    out: List[str] = []
    for raw in (stdout or "").split("\x00"):
        norm = normalize_repo_rel_path(raw, wt_dir)
        if norm:
            out.append(norm)
    return out


def compute_harvest_changed_files(
    wt_dir: Path,
    source_kind: str,
    base_branch: str,
    extracted_files: Sequence[str] = (),
) -> Optional[frozenset[str]]:
    """Deterministically compute repo-relative POSIX paths touched by a harvested artifact.

    Returns None (fail-closed) if git cannot deterministically compute the changed set.
    """
    changed: set[str] = set()
    if source_kind == "tarball":
        for path_item in extracted_files:
            norm = normalize_repo_rel_path(path_item, wt_dir)
            if norm:
                changed.add(norm)
        diff_proc = run_git(
            ["-c", "core.quotePath=false", "diff", "--name-only", "-z", "HEAD"],
            cwd=wt_dir,
            timeout=15.0,
        )
        if diff_proc is None or diff_proc.returncode != 0:
            return None
        changed.update(_parse_nul_paths(diff_proc.stdout, wt_dir))
        untracked_proc = run_git(
            ["-c", "core.quotePath=false", "ls-files", "--others", "-z"],
            cwd=wt_dir,
            timeout=15.0,
        )
        if untracked_proc is None or untracked_proc.returncode != 0:
            return None
        changed.update(_parse_nul_paths(untracked_proc.stdout, wt_dir))
        return frozenset(changed)

    if source_kind == "patch":
        cached_proc = run_git(
            ["-c", "core.quotePath=false", "diff", "--cached", "--name-only", "-z"],
            cwd=wt_dir,
            timeout=15.0,
        )
        if cached_proc is None or cached_proc.returncode != 0:
            return None
        changed.update(_parse_nul_paths(cached_proc.stdout, wt_dir))
        wt_proc = run_git(
            ["-c", "core.quotePath=false", "diff", "--name-only", "-z", "HEAD"],
            cwd=wt_dir,
            timeout=15.0,
        )
        if wt_proc is None or wt_proc.returncode != 0:
            return None
        changed.update(_parse_nul_paths(wt_proc.stdout, wt_dir))
        untracked_proc = run_git(
            ["-c", "core.quotePath=false", "ls-files", "--others", "-z"],
            cwd=wt_dir,
            timeout=15.0,
        )
        if untracked_proc is None or untracked_proc.returncode != 0:
            return None
        changed.update(_parse_nul_paths(untracked_proc.stdout, wt_dir))
        return frozenset(changed)

    eff_base = (base_branch or "").strip()
    if (
        not eff_base
        or eff_base.startswith("-")
        or ".." in eff_base
        or any(ch.isspace() or ch == "\x00" for ch in eff_base)
        or _UNSAFE_BASE_REF_RE.match(eff_base) is not None
    ):
        return None
    diff_proc = run_git(
        ["-c", "core.quotePath=false", "diff", "--name-only", "-z", f"{eff_base}...HEAD", "--"],
        cwd=wt_dir,
        timeout=15.0,
    )
    if diff_proc is None or diff_proc.returncode != 0:
        return None
    changed.update(_parse_nul_paths(diff_proc.stdout, wt_dir))
    return frozenset(changed)


def run_gate_command(
    name: str,
    cmd: Sequence[str],
    wt_dir: Path,
    gate_runner: GateRunner,
    timeout: float = 120.0,
) -> Dict[str, Any]:
    """Execute one Gate 2 verification command and parse JSON summary if present."""
    try:
        proc = gate_runner(cmd, wt_dir, timeout)
    except (FileNotFoundError, OSError, subprocess.SubprocessError) as exc:
        return {"gate": name, "passed": False, "returncode": 1, "command": list(cmd), "error": str(exc)}

    parsed: Any = None
    raw_out = (proc.stdout or "").strip()
    if raw_out:
        try:
            parsed = json.loads(raw_out)
        except json.JSONDecodeError:
            parsed = None
    return {
        "gate": name,
        "passed": proc.returncode == 0,
        "returncode": proc.returncode,
        "command": list(cmd),
        "summary": parsed if isinstance(parsed, dict) else (raw_out[:300] if raw_out else ""),
        "stderr": (proc.stderr or "").strip()[:300],
    }


def _coerce_line(val: Any) -> int:
    if isinstance(val, int) and not isinstance(val, bool) and val > 0:
        return val
    try:
        parsed = int(val)
        return parsed if parsed > 0 else 1
    except (TypeError, ValueError):
        return 1


def _build_changed_module_map(changed_files: frozenset[str]) -> Dict[str, str]:
    """Map Python dotted module names for changed `.py` files back to repo-relative paths."""
    mod_to_file: Dict[str, str] = {}
    for rel in sorted(changed_files):
        if not rel.endswith(".py"):
            continue
        parts = rel[:-3].split("/")
        if parts and parts[-1] == "__init__":
            parts = parts[:-1]
        if parts:
            mod_to_file[".".join(parts)] = rel
    return mod_to_file


def _resolve_cycle_display_file(node: str, wt_dir: Path) -> str:
    if "/" in node or "\\" in node or node.endswith(".py"):
        return normalize_repo_rel_path(node, wt_dir) or node
    base = node.replace(".", "/")
    if (wt_dir / f"{base}.py").is_file():
        return f"{base}.py"
    if (wt_dir / base / "__init__.py").is_file():
        return f"{base}/__init__.py"
    return node


def _validate_aff_summary_schema(summary: Any) -> Tuple[bool, List[Any], List[Any], List[Any], List[Any]]:
    """Validate that `summary` is a complete AFF JSON report dict (fail-closed on missing keys)."""
    if not isinstance(summary, dict):
        return False, [], [], [], []
    boundary = summary.get("boundary_defects")
    cycles = summary.get("cycle_defects")
    smells = summary.get("smell_defects")
    if not (isinstance(boundary, list) and isinstance(cycles, list) and isinstance(smells, list)):
        return False, [], [], [], []

    hard_rejections: List[Any] = []
    tf = summary.get("test_fitness")
    if tf is not None:
        if not isinstance(tf, dict):
            return False, [], [], [], []
        raw_hard = tf.get("hard_rejections")
        if raw_hard is None:
            raw_hard = []
        if not isinstance(raw_hard, list):
            return False, [], [], [], []
        reported_cnt = tf.get("hard_rejections_count")
        if isinstance(reported_cnt, int) and not isinstance(reported_cnt, bool) and reported_cnt > len(raw_hard):
            return False, [], [], [], []
        if str(tf.get("status") or "").upper() == "FAIL" and not raw_hard:
            return False, [], [], [], []
        hard_rejections = raw_hard
    return True, boundary, cycles, smells, hard_rejections


def _classify_file_defect(
    item: Any,
    *,
    category: str,
    file_keys: Tuple[str, ...],
    kind_keys: Tuple[str, ...],
    default_kind: str,
    default_severity: str,
    wt_dir: Path,
    changed_files: frozenset[str],
) -> Tuple[bool, Dict[str, Any]]:
    """Normalize a file-scoped defect and return (is_in_diff_or_unattributed, compact_dict)."""
    if not isinstance(item, dict):
        return True, {"category": category, "file": "<unknown>", "line": 1, "kind": default_kind, "severity": default_severity}
    raw_file = ""
    for fk in file_keys:
        if item.get(fk):
            raw_file = str(item[fk])
            break
    norm_file = normalize_repo_rel_path(raw_file, wt_dir)
    raw_line = item.get("line_number") if item.get("line_number") is not None else item.get("line")
    line = _coerce_line(raw_line)
    kind = default_kind
    for kk in kind_keys:
        if item.get(kk):
            kind = str(item[kk]).strip() or default_kind
            break
    severity = str(item.get("severity") or default_severity).strip() or default_severity
    if not norm_file:
        return True, {"category": category, "file": "<unknown>", "line": line, "kind": kind, "severity": severity}
    rec = {"category": category, "file": norm_file, "line": line, "kind": kind, "severity": severity}
    return (norm_file in changed_files), rec


def _classify_cycle_defect(
    item: Any,
    *,
    wt_dir: Path,
    changed_files: frozenset[str],
    mod_to_file: Dict[str, str],
) -> Tuple[bool, Dict[str, Any]]:
    """Normalize a cycle defect and determine if any node in the cycle touches `changed_files`."""
    if not isinstance(item, dict):
        return True, {"category": "cycle", "file": "<unknown>", "line": 1, "kind": "DEPENDENCY_CYCLE", "severity": "CRITICAL"}
    severity = str(item.get("severity") or "CRITICAL").strip() or "CRITICAL"
    cycle_path = item.get("cycle_path")
    if not isinstance(cycle_path, list) or not cycle_path:
        return True, {"category": "cycle", "file": "<unknown>", "line": 1, "kind": "DEPENDENCY_CYCLE", "severity": severity}

    nodes = [str(n or "").strip() for n in cycle_path if str(n or "").strip()]
    if not nodes:
        return True, {"category": "cycle", "file": "<unknown>", "line": 1, "kind": "DEPENDENCY_CYCLE", "severity": severity}

    cycle_str = " -> ".join(nodes[:6])
    for node in nodes:
        if node in mod_to_file:
            return True, {
                "category": "cycle", "file": mod_to_file[node], "line": 1,
                "kind": "DEPENDENCY_CYCLE", "severity": severity, "cycle": cycle_str,
            }
        if "/" in node or "\\" in node or node.endswith(".py"):
            norm = normalize_repo_rel_path(node, wt_dir)
            if norm and norm in changed_files:
                return True, {
                    "category": "cycle", "file": norm, "line": 1,
                    "kind": "DEPENDENCY_CYCLE", "severity": severity, "cycle": cycle_str,
                }
        else:
            cand_base = node.replace(".", "/")
            for cand in (f"{cand_base}.py", f"{cand_base}/__init__.py"):
                if cand in changed_files:
                    return True, {
                        "category": "cycle", "file": cand, "line": 1,
                        "kind": "DEPENDENCY_CYCLE", "severity": severity, "cycle": cycle_str,
                    }

    display_file = _resolve_cycle_display_file(nodes[0], wt_dir)
    return False, {
        "category": "cycle", "file": display_file, "line": 1,
        "kind": "DEPENDENCY_CYCLE", "severity": severity, "cycle": cycle_str,
    }


def _partition_aff_defects(
    boundary: Sequence[Any],
    cycles: Sequence[Any],
    smells: Sequence[Any],
    hard_rejections: Sequence[Any],
    wt_dir: Path,
    changed_files: frozenset[str],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Partition all AFF defects into (introduced_in_diff, preexisting_untouched)."""
    introduced: List[Dict[str, Any]] = []
    preexisting: List[Dict[str, Any]] = []
    mod_to_file = _build_changed_module_map(changed_files)

    for item in boundary:
        in_diff, rec = _classify_file_defect(
            item, category="boundary", file_keys=("source_file", "file"),
            kind_keys=("rule_name",), default_kind="BOUNDARY_DEFECT", default_severity="CRITICAL",
            wt_dir=wt_dir, changed_files=changed_files,
        )
        (introduced if in_diff else preexisting).append(rec)

    for item in cycles:
        in_diff, rec = _classify_cycle_defect(item, wt_dir=wt_dir, changed_files=changed_files, mod_to_file=mod_to_file)
        (introduced if in_diff else preexisting).append(rec)

    for item in smells:
        in_diff, rec = _classify_file_defect(
            item, category="smell", file_keys=("file", "file_path"),
            kind_keys=("smell_type",), default_kind="SMELL_DEFECT", default_severity="MAJOR",
            wt_dir=wt_dir, changed_files=changed_files,
        )
        (introduced if in_diff else preexisting).append(rec)

    for item in hard_rejections:
        in_diff, rec = _classify_file_defect(
            item, category="test_fitness", file_keys=("file", "file_path"),
            kind_keys=("rule_id", "smell_type"), default_kind="TEST_FITNESS", default_severity="hard_rejection",
            wt_dir=wt_dir, changed_files=changed_files,
        )
        (introduced if in_diff else preexisting).append(rec)

    return introduced, preexisting


def _format_defect_ref(defect: Dict[str, Any]) -> str:
    return f"{defect.get('file', '<unknown>')}:{defect.get('line', 1)} {defect.get('kind', 'DEFECT')}"


def evaluate_aff_gate_diff_aware(
    gate_row: Dict[str, Any],
    wt_dir: Path,
    changed_files: Optional[frozenset[str]],
) -> Dict[str, Any]:
    """Apply fail-closed diff-aware evaluation to a non-zero `audit_aff` gate result."""
    if gate_row.get("passed"):
        return gate_row

    rc = gate_row.get("returncode", 1)
    if gate_row.get("error"):
        return gate_row

    summary = gate_row.get("summary")
    valid_schema, boundary, cycles, smells, hard_rejections = _validate_aff_summary_schema(summary)
    if not valid_schema:
        raw_hint = ""
        if isinstance(summary, dict) and summary.get("error"):
            raw_hint = str(summary["error"]).strip()
        elif isinstance(summary, str) and summary.strip():
            raw_hint = summary.strip()
        if not raw_hint:
            raw_hint = str(gate_row.get("stderr") or "").strip()
        raw_hint = " ".join(raw_hint.replace("\r", " ").replace("\n", " ").split())[:120]
        if raw_hint:
            gate_row["error"] = f"audit_aff exited {rc} without valid AFF JSON: {raw_hint}"
        else:
            gate_row["error"] = f"audit_aff exited {rc} without valid AFF JSON"
        return gate_row

    if changed_files is None:
        unattributed, attributed = _partition_aff_defects(
            boundary, cycles, smells, hard_rejections, wt_dir, frozenset(),
        )
        first_pool = unattributed or attributed
        prefix = f"{_format_defect_ref(first_pool[0])} — " if first_pool else ""
        gate_row["error"] = f"{prefix}changed files could not be determined (fail-closed)"
        return gate_row

    introduced, preexisting = _partition_aff_defects(boundary, cycles, smells, hard_rejections, wt_dir, changed_files)
    if introduced:
        first_ref = _format_defect_ref(introduced[0])
        suffix = f" (+{len(introduced) - 1} more in diff)" if len(introduced) > 1 else ""
        gate_row["error"] = f"{first_ref}{suffix}"
        gate_row["introduced_defects_count"] = len(introduced)
        gate_row["introduced_defects"] = introduced[:MAX_DEFECT_SAMPLE]
        if preexisting:
            gate_row["preexisting_defects_count"] = len(preexisting)
            gate_row["preexisting_defects"] = preexisting[:MAX_DEFECT_SAMPLE]
        return gate_row

    if not preexisting:
        gate_row["error"] = f"audit_aff exited {rc} with 0 reported defects (fail-closed)"
        return gate_row

    loc_samples = [f"{d['file']}:{d['line']}" for d in preexisting[:MAX_NOTE_PREVIEW]]
    more = f" (+{len(preexisting) - MAX_NOTE_PREVIEW} more)" if len(preexisting) > MAX_NOTE_PREVIEW else ""
    gate_row["passed"] = True
    gate_row["status"] = "pass_diff_clean"
    gate_row["note"] = (
        f"diff-clean ({len(preexisting)} pre-existing repo defect(s) in untouched base files: "
        f"{', '.join(loc_samples)}{more})"
    )
    gate_row["preexisting_defects_count"] = len(preexisting)
    gate_row["preexisting_defects"] = preexisting[:MAX_DEFECT_SAMPLE]
    gate_row["introduced_defects_count"] = 0
    gate_row["changed_files_count"] = len(changed_files)
    return gate_row


def _format_anti_synthetic_rejection(summary: Dict[str, Any], wt_dir: Optional[Path] = None) -> str:
    hard = summary.get("hard_rejections")
    if isinstance(hard, list) and hard and isinstance(hard[0], dict):
        first = hard[0]
        rel = normalize_repo_rel_path(str(first.get("file") or first.get("file_path") or ""), wt_dir) or "<unknown>"
        line = _coerce_line(first.get("line_number") if first.get("line_number") is not None else first.get("line"))
        rule = str(first.get("rule_id") or first.get("smell_type") or "HARD_REJECTION").strip() or "HARD_REJECTION"
        extra = f" (+{len(hard) - 1} more)" if len(hard) > 1 else ""
        return f"{rel}:{line} {rule}{extra}"
    return ""


def format_gate_detail(g: Dict[str, Any], wt_dir: Optional[Path] = None) -> str:
    """Format a compact single-line detail string for a Gate 2 table cell."""
    raw = g.get("error") or g.get("note") or g.get("stderr")
    if not raw and isinstance(g.get("summary"), dict):
        s = g["summary"]
        if not g.get("passed") and g.get("gate") == "verify_anti_synthetic":
            raw = _format_anti_synthetic_rejection(s, wt_dir=wt_dir)
        if not raw:
            parts: List[str] = []
            if s.get("verdict"):
                parts.append(f"verdict={s['verdict']}")
            if s.get("status"):
                parts.append(f"status={s['status']}")
            if "score" in s:
                parts.append(f"score={s['score']}")
            if parts:
                raw = " ".join(parts)
    if not raw:
        raw = "ok" if g.get("passed") else "failed"
    return str(raw).replace("\r", " ").replace("\n", " ").replace("|", "/")[:MAX_DETAIL_LEN]


def build_gate2_failure_summary(gates: Sequence[Dict[str, Any]], wt_dir: Optional[Path] = None) -> str:
    """Build a concise single-line summary of failing Gate 2 checks for UI and Operator Ledger."""
    parts: List[str] = []
    for g in gates:
        if g.get("passed"):
            continue
        gate_name = str(g.get("gate") or "unknown").strip() or "unknown"
        reason = format_gate_detail(g, wt_dir=wt_dir)
        reason = " ".join(reason.split())
        parts.append(f"{gate_name}: {reason}")
    if not parts:
        return ""
    joined = "; ".join(parts)
    if len(joined) > MAX_FAILURE_SUMMARY_LEN:
        return joined[: MAX_FAILURE_SUMMARY_LEN - 3].rstrip() + "..."
    return joined


def render_harvest_operator_ledger(report: Dict[str, Any]) -> str:
    """Render standardized Anchor Operator Ledger markdown artifact for Desktop/Mobile review."""
    verdict = "PASS" if report.get("gate2_passed") else "FAIL"
    harvest_label = "LAN Fleet Harvest" if report.get("source_kind") == "local_ref" else "Cloud Harvest"
    gates = report.get("gates") or []
    wt_raw = str(report.get("worktree_path") or "").strip()
    wt_path = Path(wt_raw) if wt_raw else None
    lines = [
        f"# Anchor Operator Ledger — {harvest_label} `{report['target']}`",
        "",
        f"- **Generated**: `{report['generated_at']}`",
        f"- **Source**: `{report['source_display']}` (`{report['source_kind']}`)",
        f"- **Gate 2 Verdict**: **`{verdict}`**",
    ]
    if not report.get("gate2_passed"):
        summary_line = str(report.get("failure_summary") or "").strip() or build_gate2_failure_summary(gates, wt_dir=wt_path)
        if summary_line:
            clean_summary = summary_line.replace("\r", " ").replace("\n", " ")
            lines.append(f"- **Gate 2 Summary**: {clean_summary}")
    lines.extend([
        f"- **Main Working Copy**: `untouched` (verified in isolated worktree `{report['worktree_path']}`)",
        "- **Cloud Keys / Auto-Merge**: `disabled` (local operator GPG sign-off required)",
        "",
        "## Local Gate 2 Verification Results",
        "",
        "| Gate | Status | Exit Code | Detail |",
        "| :--- | :--- | :---: | :--- |",
    ])
    for g in gates:
        if g.get("status") == "hook_ready":
            st = "HOOK_READY"
        elif g.get("status") == "pass_diff_clean":
            st = "PASS_DIFF_CLEAN"
        elif g.get("passed"):
            st = "PASS"
        else:
            st = "FAIL"
        rc = g.get("returncode", "-")
        lines.append(f"| `{g['gate']}` | `{st}` | `{rc}` | {format_gate_detail(g, wt_dir=wt_path)} |")

    preexisting_rows: List[Tuple[str, int, List[Dict[str, Any]]]] = []
    for g in gates:
        pre_cnt = int(g.get("preexisting_defects_count") or 0)
        if pre_cnt > 0:
            preexisting_rows.append((str(g.get("gate") or "audit_aff"), pre_cnt, list(g.get("preexisting_defects") or ())))
    if preexisting_rows:
        lines.extend(["", "## Pre-Existing Repo AFF Debt (Untouched Base Files)", ""])
        for gate_name, pre_cnt, sample in preexisting_rows:
            lines.append(f"- `{gate_name}` observed `{pre_cnt}` pre-existing defect(s) strictly outside this diff:")
            for item in sample[:MAX_DEFECT_SAMPLE]:
                loc = f"{item.get('file', '<unknown>')}:{item.get('line', 1)}"
                kind = str(item.get("kind") or "DEFECT").replace("\r", " ").replace("\n", " ")
                sev = str(item.get("severity") or "").strip()
                sev_txt = f" [{sev}]" if sev else ""
                lines.append(f"  - `{loc}` `{kind}`{sev_txt}")
            if pre_cnt > len(sample[:MAX_DEFECT_SAMPLE]):
                lines.append(f"  - `... (+{pre_cnt - len(sample[:MAX_DEFECT_SAMPLE])} more)`")

    diff_stat = (report.get("diff_stat") or "").strip()
    if diff_stat:
        lines.extend(["", "## Diff Summary", "", "```text", diff_stat[:1500], "```"])

    lines.extend(["", "## Local GPG-Signed Merge Instructions (Operator Approval)", ""])
    if not report.get("gate2_passed"):
        lines.extend(["> **HOLD**: Gate 2 verdict is `FAIL`. Resolve all failing gates before executing any local GPG-signed merge.", ""])
    lines.append("```bash")
    lines.extend(report.get("gpg_merge_instructions", []))
    lines.append("```")
    lines.append("")
    return "\n".join(lines)


def build_gpg_merge_instructions(
    source: Dict[str, Any],
    base_branch: str,
    target_label: str,
) -> List[str]:
    """Generate exact local GPG-signed merge instructions for operator approval (never auto-merged)."""
    remote = str(source.get("remote") or "origin")
    q_remote = shlex.quote(remote)
    q_base = shlex.quote(base_branch)
    kind = source.get("kind")
    if kind == "pr":
        pr_num = str(source["pr_number"])
        q_spec = shlex.quote(f"pull/{pr_num}/head:refs/heads/harvest/pr-{pr_num}")
        q_ref = shlex.quote(f"refs/heads/harvest/pr-{pr_num}")
        q_msg = shlex.quote(f"merge: harvest PR #{pr_num} (Gate 2 certified)")
        return [
            f"git fetch {q_remote} {q_spec}",
            f"git checkout {q_base}",
            f"git merge --no-ff -S {q_ref} -m {q_msg}",
        ]
    if kind == "local_ref":
        q_ref = shlex.quote(str(source["local_ref"]))
        q_msg = shlex.quote(f"merge: land {target_label} (Gate 2 certified)")
        return [
            f"git checkout {q_base}",
            f"git merge --no-ff -S {q_ref} -m {q_msg}",
        ]
    if kind == "branch":
        br = str(source["branch"])
        q_msg = shlex.quote(f"merge: harvest {br} (Gate 2 certified)")
        return [
            f"git fetch {q_remote} {shlex.quote(br)}",
            f"git checkout {q_base}",
            f"git merge --no-ff -S {shlex.quote(f'{remote}/{br}')} -m {q_msg}",
        ]
    art = str(source.get("artifact_path") or target_label)
    q_hbr = shlex.quote(f"harvest/{sanitize_conv_id(target_label)}")
    q_art = shlex.quote(art)
    q_msg = shlex.quote(f"feat: harvest {target_label} (Gate 2 certified)")
    if kind == "patch":
        return [
            f"git checkout -b {q_hbr} {q_base}",
            f"git apply --index -- {q_art}",
            f"git commit -S -m {q_msg}",
            f"git checkout {q_base} && git merge --no-ff -S {q_hbr}",
        ]
    return [
        f"git checkout -b {q_hbr} {q_base}",
        f"# Apply verified artifact from {shlex.quote(art.replace(chr(13), ' ').replace(chr(10), ' '))}, review diff, and sign commit locally:",
        f"git commit -S -m {q_msg}",
        f"git checkout {q_base} && git merge --no-ff -S {q_hbr}",
    ]


__all__ = [
    "GateRunner",
    "MAX_DEFECT_SAMPLE",
    "MAX_DETAIL_LEN",
    "MAX_FAILURE_SUMMARY_LEN",
    "MAX_NOTE_PREVIEW",
    "build_gate2_failure_summary",
    "build_gpg_merge_instructions",
    "compute_harvest_changed_files",
    "evaluate_aff_gate_diff_aware",
    "format_gate_detail",
    "normalize_repo_rel_path",
    "render_harvest_operator_ledger",
    "run_gate_command",
]

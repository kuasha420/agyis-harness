# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Rendering, Redaction & MRE Synthesis Helpers for Onboarding Reports.

Extracted from `harness.delivery.onboard_report` to keep diagnostic collection
and `gh` CLI execution separate from pure markdown/MRE/payload formatting.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import shlex
from typing import Any, Dict, List, Mapping, Optional, Set, Tuple

DEFAULT_TARGET_REPO = "kuasha420/agyis-harness"
_GENERIC_GIT_REMOTE_RE = re.compile(
    r"(?:(?:https?|ssh|git)://[^\s\"'<>]+?\.git\b|git@[A-Za-z0-9._-]+:[A-Za-z0-9._-]+/[A-Za-z0-9._-]+(?:\.git)?)",
    flags=re.IGNORECASE,
)


def _extract_repo_slug(topology: Optional[Any]) -> Optional[str]:
    """Extract canonical GitHub `owner/repo` slug from a GitTopology object or dict."""
    if topology is None:
        return None
    if isinstance(topology, Mapping):
        pr_target = topology.get("pr_target_repo")
        if isinstance(pr_target, str) and "/" in pr_target:
            return pr_target.strip()
        remotes = topology.get("remotes") if isinstance(topology.get("remotes"), Mapping) else {}
        for rname in ("upstream", "origin"):
            rem = remotes.get(rname)
            if isinstance(rem, Mapping) and rem.get("is_github") and rem.get("owner") and rem.get("repo"):
                return f"{rem['owner']}/{rem['repo']}"
        for rem in remotes.values():
            if isinstance(rem, Mapping) and rem.get("is_github") and rem.get("owner") and rem.get("repo"):
                return f"{rem['owner']}/{rem['repo']}"
        return None

    pr_target = getattr(topology, "pr_target_repo", None)
    if isinstance(pr_target, str) and "/" in pr_target:
        return pr_target.strip()
    remotes_obj = getattr(topology, "remotes", None) or {}
    for rname in ("upstream", "origin"):
        rem = remotes_obj.get(rname)
        if rem and getattr(rem, "is_github", False) and getattr(rem, "owner", None) and getattr(rem, "repo", None):
            return f"{rem.owner}/{rem.repo}"
    for rem in remotes_obj.values():
        if rem and getattr(rem, "is_github", False) and getattr(rem, "owner", None) and getattr(rem, "repo", None):
            return f"{rem.owner}/{rem.repo}"
    return None


def _scrub_private_identifiers(text: str, diagnostics: Mapping[str, Any]) -> Tuple[str, int]:
    """Scrub private repo remotes (`[PRIVATE_REMOTE]`) and `owner/repo` slugs (`[PRIVATE_REPO]`)."""
    if not text:
        return text, 0

    topo = diagnostics.get("topology") if isinstance(diagnostics.get("topology"), Mapping) else {}
    remotes = topo.get("remotes") if isinstance(topo.get("remotes"), Mapping) else {}

    remote_urls: Set[str] = set()
    slugs: Set[str] = set()
    primary_slug = topo.get("repo_slug") or topo.get("pr_target_repo")
    if isinstance(primary_slug, str) and "/" in primary_slug:
        slugs.add(primary_slug.strip())

    for rem in remotes.values():
        if not isinstance(rem, Mapping):
            continue
        for url_key in ("fetch_url", "push_url"):
            u = rem.get(url_key)
            if isinstance(u, str) and u.strip():
                remote_urls.add(u.strip())
        if rem.get("owner") and rem.get("repo"):
            slugs.add(f"{rem['owner']}/{rem['repo']}")

    scrubbed = 0
    cleaned = text
    # Replace remote URLs before slugs so URLs become `[PRIVATE_REMOTE]` cleanly.
    for url in sorted(remote_urls, key=len, reverse=True):
        cnt = cleaned.count(url)
        if cnt:
            cleaned = cleaned.replace(url, "[PRIVATE_REMOTE]")
            scrubbed += cnt

    def _generic_remote_repl(match: re.Match) -> str:
        nonlocal scrubbed
        val = match.group(0)
        if DEFAULT_TARGET_REPO in val:
            return val
        scrubbed += 1
        return "[PRIVATE_REMOTE]"

    cleaned = _GENERIC_GIT_REMOTE_RE.sub(_generic_remote_repl, cleaned)

    for slug in sorted(slugs, key=len, reverse=True):
        if slug == DEFAULT_TARGET_REPO:
            continue
        cnt = cleaned.count(slug)
        if cnt:
            cleaned = cleaned.replace(slug, "[PRIVATE_REPO]")
            scrubbed += cnt

    return cleaned, scrubbed


def _mre_manifest_setup(tm: Mapping[str, Any], eng: Mapping[str, Any]) -> str:
    """Build native minimal manifest setup lines for the diagnosed repository stack."""
    mtype = str(tm.get("manifest_type") or "").strip().lower()
    fw = str(tm.get("framework") or "").strip().lower()
    pm = str(tm.get("package_manager") or "").strip().lower()
    eng_status = str(eng.get("status") or "SKIPPED")

    if mtype in ("tests", "test") or fw == "unittest":
        return (
            '    # Python unittest workspace (tests/)\n'
            '    (repo / "tests").mkdir(exist_ok=True)\n'
            '    (repo / "tests" / "test_sample.py").write_text(\n'
            '        "import unittest\\n\\nclass TestSample(unittest.TestCase):\\n    def test_ok(self):\\n        self.assertTrue(True)\\n",\n'
            '        encoding="utf-8",\n'
            '    )'
        )
    if mtype in ("pyproject.toml", "setup.py", "setup.cfg", "requirements.txt") or (
        not mtype and (pm in ("uv", "pip", "poetry", "pdm", "pipenv") or fw in ("pytest", "tox"))
    ):
        return '    (repo / "pyproject.toml").write_text(\'[project]\\nname = "mre-repro"\\nversion = "0.1.0"\\n\', encoding="utf-8")'
    if mtype == "cargo.toml" or pm == "cargo" or fw in ("cargo", "rust"):
        return '    (repo / "Cargo.toml").write_text(\'[package]\\nname = "mre-repro"\\nversion = "0.1.0"\\nedition = "2021"\\n\', encoding="utf-8")'
    if mtype == "go.mod" or pm == "go" or fw in ("go", "gotest"):
        return '    (repo / "go.mod").write_text("module example.com/mre-repro\\n\\ngo 1.22\\n", encoding="utf-8")'
    if mtype == "makefile" or pm == "make" or fw == "make":
        return '    (repo / "Makefile").write_text("test:\\n\\t@echo ok\\n", encoding="utf-8")'

    is_node = mtype == "package.json" or (
        mtype not in ("pyproject.toml", "cargo.toml", "makefile", "go.mod")
        and (pm in ("npm", "pnpm", "yarn", "bun") or fw in ("vitest", "jest", "mocha", "ava", "playwright", "node:test", "bun:test", "bun"))
    )
    if not is_node:
        return "    # No manifest setup required"

    pkg_obj: Dict[str, Any] = {"name": "mre-repro"}
    if eng_status in ("WARNING", "ERROR"):
        raw_pm = eng.get("package_manager")
        if isinstance(raw_pm, str) and raw_pm.strip():
            pkg_obj["packageManager"] = raw_pm.strip()
        engines_map: Dict[str, str] = {}
        for chk in eng.get("checks") or []:
            if not isinstance(chk, Mapping):
                continue
            if chk.get("source") == "packageManager" and "packageManager" not in pkg_obj:
                req = chk.get("required")
                if isinstance(req, str) and "@" in req:
                    pkg_obj["packageManager"] = req
                elif chk.get("tool") and chk.get("installed"):
                    pkg_obj["packageManager"] = f"{chk['tool']}@{chk['installed']}"
            elif chk.get("source") == "engines" and chk.get("tool") and chk.get("required"):
                engines_map[str(chk["tool"])] = str(chk["required"])
        if engines_map:
            pkg_obj["engines"] = engines_map
    return f'    (repo / "package.json").write_text({json.dumps(pkg_obj)!r}, encoding="utf-8")'


def synthesize_mre_snippet(diagnostics: Mapping[str, Any], *, visibility: str = "private") -> str:
    """Synthesize a standalone, non-proprietary `tempfile.TemporaryDirectory()` MRE snippet."""
    topo = diagnostics.get("topology") if isinstance(diagnostics.get("topology"), Mapping) else {}
    tm = diagnostics.get("test_manifest") if isinstance(diagnostics.get("test_manifest"), Mapping) else {}
    doctor = diagnostics.get("doctor_checks") if isinstance(diagnostics.get("doctor_checks"), Mapping) else {}
    eng = doctor.get("engine_checks") if isinstance(doctor.get("engine_checks"), Mapping) else {}

    framework = str(tm.get("framework") or "none")
    branch = str(topo.get("current_branch") or "main")
    eng_status = str(eng.get("status") or "SKIPPED")
    manifest_setup = _mre_manifest_setup(tm, eng)

    lines = [
        "```python",
        "import subprocess",
        "import tempfile",
        "from pathlib import Path",
        "from harness.commands.onboard import cmd_onboard",
        "",
        f"# Standalone MRE ({visibility} mode | framework={framework} | engine_status={eng_status})",
        "with tempfile.TemporaryDirectory() as tmpdir:",
        '    repo = Path(tmpdir) / "sample-repo"',
        "    repo.mkdir()",
        f'    subprocess.run(["git", "init", "-b", {branch!r}], cwd=repo, check=True)',
        '    subprocess.run(["git", "config", "user.name", "MRE"], cwd=repo, check=True)',
        '    subprocess.run(["git", "config", "user.email", "mre-local"], cwd=repo, check=True)',
        '    (repo / "README.md").write_text("# MRE\\n", encoding="utf-8")',
        manifest_setup,
        '    subprocess.run(["git", "add", "."], cwd=repo, check=True)',
        '    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True)',
        "    rc = cmd_onboard(repo, dry_run=True, json_output=True)",
        "    print('exit_code=', rc)",
        "```",
    ]
    return "\n".join(lines)


def _format_raw_report_body(
    diagnostics: Mapping[str, Any],
    *,
    visibility: str,
    mre_snippet: Optional[str],
) -> Tuple[str, Optional[str]]:
    """Assemble the unredacted issue body and optional OSS cross-link line."""
    topo = diagnostics.get("topology") if isinstance(diagnostics.get("topology"), Mapping) else {}
    doctor = diagnostics.get("doctor_checks") if isinstance(diagnostics.get("doctor_checks"), Mapping) else {}
    eng = doctor.get("engine_checks") if isinstance(doctor.get("engine_checks"), Mapping) else {}
    dups = doctor.get("duplicate_skills") if isinstance(doctor.get("duplicate_skills"), Mapping) else {}
    hooks = doctor.get("hooks_health") if isinstance(doctor.get("hooks_health"), Mapping) else {}
    tm = diagnostics.get("test_manifest") if isinstance(diagnostics.get("test_manifest"), Mapping) else {}
    py = diagnostics.get("python_runtime") if isinstance(diagnostics.get("python_runtime"), Mapping) else {}
    os_sum = diagnostics.get("os_summary") if isinstance(diagnostics.get("os_summary"), Mapping) else {}
    systemd = os_sum.get("systemd") if isinstance(os_sum.get("systemd"), Mapping) else {}

    slug = topo.get("repo_slug") or "unknown/repo"
    sha = topo.get("short_sha") or "HEAD"
    branch = topo.get("current_branch") or "main"
    cross_link_line: Optional[str] = None

    sections: List[str] = ["## Onboarding Diagnostics Summary"]
    if visibility == "oss":
        cross_link_line = f"Observed during onboarding of {slug} ({sha}) on {branch}"
        sections.append(f"- **Context**: {cross_link_line}")
        sections.append(f"- **Repository**: `{slug}@{sha}` (branch `{branch}`)")
        remotes = topo.get("remotes") if isinstance(topo.get("remotes"), Mapping) else {}
        for rname, rinfo in remotes.items():
            if isinstance(rinfo, Mapping) and rinfo.get("is_github") and rinfo.get("owner") and rinfo.get("repo"):
                pub_url = f"https://github.com/{rinfo['owner']}/{rinfo['repo']}"
                sections.append(f"- **Remote (`{rname}`)**: {pub_url}")
                break
    else:
        sections.append("- **Visibility Mode**: `Private -> OSS` (strict redaction applied)")
        sections.append(f"- **Repository**: {slug} (branch `{branch}`)")
        remotes = topo.get("remotes") if isinstance(topo.get("remotes"), Mapping) else {}
        for rname, rinfo in remotes.items():
            if isinstance(rinfo, Mapping) and rinfo.get("fetch_url"):
                sections.append(f"- **Remote (`{rname}`)**: {rinfo['fetch_url']}")
                break

    sections.extend([
        f"- **Workspace**: `{diagnostics.get('workspace')}`",
        f"- **Agyis Harness**: `{diagnostics.get('agyis_version')}`",
        f"- **Python Runtime**: `{py.get('version')} ({py.get('implementation')})`",
        f"- **OS / Systemd**: `{os_sum.get('system')} {os_sum.get('release')} ({os_sum.get('machine')})` | systemd={systemd.get('version') or systemd.get('available')}",
        "",
        "## Doctor & Manifest Checks",
        f"- **Engine Checks**: `{eng.get('status')}` — {eng.get('details', '')}",
        f"- **Duplicate Skills**: `{dups.get('status')}` (count={len(dups.get('duplicates') or [])})",
        f"- **Hooks Health**: `{hooks.get('status')}` (failures={len(hooks.get('failures') or [])})",
        f"- **Test Manifest**: exists=`{tm.get('exists')}`, framework=`{tm.get('framework')}`, package_manager=`{tm.get('package_manager')}`",
    ])

    trace = diagnostics.get("last_failure_trace")
    if trace:
        sections.extend([
            "",
            "## Failure Trace",
            "```text",
            str(trace).strip(),
            "```",
        ])

    if mre_snippet:
        sections.extend([
            "",
            "## Minimal Reproducible Example (MRE)",
            mre_snippet,
        ])

    return "\n".join(sections), cross_link_line


def _assemble_report_payload(
    ws: Path,
    diag: Dict[str, Any],
    vis_info: Dict[str, Any],
    *,
    target_repo: str,
    issue_title: Optional[str],
    mre_snippet: Optional[str],
    cross_link_line: Optional[str],
    redacted_body: str,
    audit: Mapping[str, Any],
    raw_dirtyroom: bool,
    priv_scrubbed: int,
) -> Dict[str, Any]:
    """Assemble the final structured report dictionary and `gh issue create` command."""
    eff_vis = vis_info["visibility"]
    is_private = eff_vis == "private"
    vis_badge = "Private -> OSS" if is_private else "OSS -> OSS"
    dirtyroom_detected = bool(raw_dirtyroom or audit.get("dirtyroom_detected"))
    blocked = dirtyroom_detected
    error_code = "dirtyroom_leakage" if blocked else None
    error_msg = (
        "Hard-blocked (dirtyroom_leakage): .dirtyroom/ reference detected in attached diagnostics, failure trace, or MRE."
        if blocked
        else None
    )

    resolved_target = (target_repo or DEFAULT_TARGET_REPO).strip() or DEFAULT_TARGET_REPO
    resolved_title = (issue_title or "").strip() or (
        f"chore(onboard): diagnostic report ({vis_badge})"
        if is_private
        else f"chore(onboard): diagnostic report for {diag.get('topology', {}).get('repo_slug') or ws.name}"
    )

    gh_command = [
        "gh", "issue", "create", "-R", resolved_target,
        "--title", resolved_title, "--body", redacted_body,
    ]
    gh_command_str = " ".join(shlex.quote(tok) for tok in gh_command)

    counters = {
        "secrets_redacted": int(audit.get("secrets_redacted") or 0),
        "paths_anonymized": int(audit.get("paths_anonymized") or 0),
        "blocked_refs": int(audit.get("blocked_refs") or 0),
        "blocked_categories": list(audit.get("blocked_categories") or []),
        "dirtyroom_detected": dirtyroom_detected,
        "private_identifiers_scrubbed": priv_scrubbed,
    }

    return {
        "success": not blocked,
        "blocked": blocked,
        "passed": not blocked,
        "can_submit": not blocked,
        "error_code": error_code,
        "error": error_msg,
        "workspace": str(ws),
        "visibility": eff_vis,
        "visibility_badge": vis_badge,
        "visibility_info": vis_info,
        "target_repo": resolved_target,
        "issue_title": resolved_title,
        "cross_link_line": cross_link_line,
        "body": "" if blocked else redacted_body,
        "mre": None if blocked else mre_snippet,
        "counters": counters,
        "gh_command": gh_command if not blocked else [],
        "gh_command_str": "" if blocked else gh_command_str,
        "diagnostics": diag,
    }

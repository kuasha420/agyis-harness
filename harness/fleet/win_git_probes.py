# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Windows PowerShell Git command builders and cross-platform remote path helpers for Fleet."""

from __future__ import annotations

import re
from typing import Optional, Sequence

from harness.fleet.win_probes import (
    encode_powershell_command,
    is_windows_drive_path,
    is_windows_style_path,
    ps_single_quote,
)

_SAFE_WT_RE = re.compile(r"[^a-zA-Z0-9._-]+")
_DRIVE_ONLY_RE = re.compile(r"^[A-Za-z]:$")


def _ps_expand_path(raw_path: str, var_name: str) -> str:
    """Emit PowerShell expanding leading ``~`` and neutralizing trailing backslashes for MSVCRT."""
    return (
        f"${var_name}={ps_single_quote(raw_path)};"
        f"if(${var_name} -eq '~' -and $env:USERPROFILE){{${var_name}=$env:USERPROFILE}}"
        f"elseif(${var_name} -match '^~[\\\\/]' -and $env:USERPROFILE){{"
        f"${var_name}=Join-Path $env:USERPROFILE (${var_name}.Substring(2).Replace('/','\\'))}};"
        f"if(${var_name} -match '^[A-Za-z]:[\\\\/]+$'){{${var_name}=${var_name}.Substring(0,2)+'/'}}"
        f"else{{${var_name}=${var_name} -replace '[\\\\/]+$',''}};"
    )


def join_remote_child(base_path: str, *parts: str, force_windows: bool = False) -> str:
    """Join child path segments onto a POSIX or Windows remote path without corrupting separators."""
    win_style = force_windows or is_windows_style_path(base_path)
    sep = "\\" if (win_style and ("\\" in base_path or "/" not in base_path)) else "/"
    cleaned = base_path.strip().rstrip("/\\")
    tail = sep.join(p.strip("/\\") for p in parts if p.strip("/\\"))
    if not cleaned:
        return tail
    if not tail:
        return f"{cleaned}{sep}" if _DRIVE_ONLY_RE.match(cleaned) else cleaned
    return f"{cleaned}{sep}{tail}"


def parent_remote_path(raw_path: str) -> str:
    """Return the parent directory of a POSIX or Windows remote path."""
    cleaned = raw_path.strip().rstrip("/\\")
    if is_windows_style_path(cleaned):
        sep_idx = max(cleaned.rfind("\\"), cleaned.rfind("/"))
        if sep_idx < 0:
            return cleaned
        parent = cleaned[:sep_idx]
        return f"{parent}{cleaned[sep_idx]}" if _DRIVE_ONLY_RE.match(parent) else parent
    from pathlib import Path

    return str(Path(cleaned).parent)


def repo_basename(raw_path: str) -> str:
    """Return the final path component of a POSIX, tilde-prefixed, or Windows repo path."""
    cleaned = raw_path.strip().rstrip("/\\")
    if not cleaned or cleaned == "~" or _DRIVE_ONLY_RE.match(cleaned):
        return ""
    if cleaned.startswith(("~/", "~\\")):
        cleaned = cleaned[2:]
    last_sep = max(cleaned.rfind("/"), cleaned.rfind("\\"))
    return cleaned[last_sep + 1:] if last_sep >= 0 else cleaned


def derive_sibling_repo_path(first_root: str, anchor_name: str) -> str:
    """Derive ``<parent_of_first_root>/<anchor_name>``, preserving tilde and Windows drive roots."""
    cleaned = first_root.strip().rstrip("/\\")
    if not cleaned:
        return anchor_name
    if cleaned == "~":
        return f"~/{anchor_name}"
    if cleaned.startswith("~/"):
        rel = cleaned[2:]
        return f"~/{rel.rsplit('/', 1)[0]}/{anchor_name}" if "/" in rel else f"~/{anchor_name}"
    if is_windows_style_path(cleaned):
        sep = "\\" if ("\\" in first_root or "/" not in first_root) else "/"
        if _DRIVE_ONLY_RE.match(cleaned):
            return f"{cleaned}{sep}{anchor_name}"
        last_sep = max(cleaned.rfind("\\"), cleaned.rfind("/"))
        return f"{cleaned[:last_sep]}{sep}{anchor_name}" if last_sep >= 0 else anchor_name
    if "/" in cleaned:
        parent = cleaned.rsplit("/", 1)[0]
        return f"{parent}/{anchor_name}" if parent else f"/{anchor_name}"
    return anchor_name


def resolve_worktree_target(repo_root: str, worktree: str) -> tuple[str, str]:
    """Return ``(worktree_path, safe_slug)`` for a requested worktree name or explicit path."""
    from pathlib import Path

    raw = worktree.strip()
    if "/" in raw or "\\" in raw or raw.startswith(".") or is_windows_drive_path(raw):
        leaf = repo_basename(raw) or Path(raw).name
        slug = _SAFE_WT_RE.sub("-", leaf).strip("-") or "wt"
        return raw, slug
    slug = _SAFE_WT_RE.sub("-", raw).strip("-") or "wt"
    return join_remote_child(repo_root, ".worktrees", slug), slug


def build_win_git_worktree_audit_command(repos: Sequence[str]) -> str:
    """Build encoded PowerShell Stage-3 git dirty/lock/worktree audit emitting ``REPO=...``."""
    items = ", ".join(ps_single_quote(str(r)) for r in repos if str(r).strip())
    script = (
        "$ErrorActionPreference='SilentlyContinue';"
        f"$repos=@({items});"
        "foreach($raw in $repos){"
        "$rp=$raw;if($rp -eq '~' -and $env:USERPROFILE){$rp=$env:USERPROFILE}"
        "elseif($rp -match '^~[\\\\/]' -and $env:USERPROFILE){"
        "$rp=Join-Path $env:USERPROFILE ($rp.Substring(2).Replace('/','\\'))};"
        "if($rp -match '^[A-Za-z]:[\\\\/]+$'){$rp=$rp.Substring(0,2)+'/'}"
        "else{$rp=$rp -replace '[\\\\/]+$',''};"
        "if(Test-Path -LiteralPath $rp -PathType Container){"
        "$lck=if(Test-Path -LiteralPath (Join-Path $rp '.git\\index.lock')){'yes'}else{'no'};"
        "$st=@(git -C $rp status --porcelain 2>$null|Where-Object{([string]$_).Trim().Length -gt 0}).Count;"
        "$wt=@(git -C $rp worktree list --porcelain 2>$null|Where-Object{([string]$_).StartsWith('worktree ')}).Count;"
        "Write-Output ('REPO='+$raw+'|'+$st+'|'+$lck+'|'+$wt)}}"
    )
    return encode_powershell_command(script)


def build_win_git_status_command(repo_root: str) -> str:
    """Build encoded PowerShell ``git status --porcelain`` command."""
    return encode_powershell_command(_ps_expand_path(repo_root, "rp") + "git -C $rp status --porcelain; exit $LASTEXITCODE")


def build_win_git_root_commits_command(repo_root: str) -> str:
    """Build encoded PowerShell ``git rev-list --max-parents=0 HEAD`` command."""
    return encode_powershell_command(_ps_expand_path(repo_root, "rp") + "git -C $rp rev-list --max-parents=0 HEAD; exit $LASTEXITCODE")


def build_win_git_fetch_command(repo_root: str, *, remote: str = "--all", prune: bool = True) -> str:
    """Build encoded PowerShell ``git fetch`` command."""
    flags = "--all" if remote == "--all" else ps_single_quote(remote)
    prune_flag = " --prune" if prune else ""
    return encode_powershell_command(_ps_expand_path(repo_root, "rp") + f"git -C $rp fetch {flags}{prune_flag}; exit $LASTEXITCODE")


def build_win_git_pull_command(repo_root: str, *, branch: Optional[str] = None) -> str:
    """Build encoded PowerShell ``git pull --ff-only`` (with optional checkout) command."""
    init = _ps_expand_path(repo_root, "rp")
    if branch and branch.strip():
        qb = ps_single_quote(branch.strip())
        return encode_powershell_command(
            init + f"git -C $rp checkout {qb}; if($LASTEXITCODE -ne 0){{exit $LASTEXITCODE}};"
            "git -C $rp pull --ff-only; exit $LASTEXITCODE"
        )
    return encode_powershell_command(init + "git -C $rp pull --ff-only; exit $LASTEXITCODE")


def build_win_git_worktree_sync_command(repo_root: str, wt_path: str, wt_parent: str, branch: str) -> str:
    """Build encoded PowerShell command adding an isolated worktree if it does not already exist."""
    qb = ps_single_quote(branch)
    return encode_powershell_command(
        _ps_expand_path(repo_root, "rp")
        + _ps_expand_path(wt_path, "wt")
        + _ps_expand_path(wt_parent, "wp")
        + "if(Test-Path -LiteralPath $wt -PathType Container){Write-Output 'WORKTREE_EXISTS'; exit 0};"
        "New-Item -ItemType Directory -Force -Path $wp | Out-Null;"
        f"git -C $rp worktree add $wt -B {qb}; exit $LASTEXITCODE"
    )


def build_win_git_provision_worktree_command(
    repo_root: str,
    wt_parent: str,
    wt_path: str,
    branch_name: str,
    *,
    start_ref: str,
    from_origin: bool = False,
    is_default_head: bool = False,
) -> str:
    """Build encoded PowerShell command updating info/exclude and adding an isolated worktree."""
    qb = ps_single_quote(branch_name)
    ref_init = (
        "git -C $rp rev-parse --verify -q origin/HEAD *> $null;"
        "$sref=if($LASTEXITCODE -eq 0){'origin/HEAD'}else{'FETCH_HEAD'};"
        if (from_origin and is_default_head)
        else f"$sref={ps_single_quote(start_ref)};"
    )
    return encode_powershell_command(
        _ps_expand_path(repo_root, "rp")
        + _ps_expand_path(wt_parent, "wp")
        + _ps_expand_path(wt_path, "wt")
        + "$excl=(git -C $rp rev-parse --git-path info/exclude 2>$null|Select-Object -First 1);"
        "if($excl){$excl=([string]$excl).Trim();"
        "if(-not [System.IO.Path]::IsPathRooted($excl)){$excl=Join-Path $rp $excl};"
        "$edir=[System.IO.Path]::GetDirectoryName($excl);"
        "if($edir){New-Item -ItemType Directory -Force -Path $edir | Out-Null};"
        "$has=$false;if(Test-Path -LiteralPath $excl){"
        "$has=@(Get-Content -LiteralPath $excl -ErrorAction SilentlyContinue|Where-Object{$_.Trim() -eq '.worktrees/'}).Count -gt 0};"
        "if(-not $has){Add-Content -LiteralPath $excl -Value '.worktrees/'}};"
        "New-Item -ItemType Directory -Force -Path $wp | Out-Null;"
        "if(Test-Path -LiteralPath $wt -PathType Container){Write-Output 'WORKTREE_EXISTS'; exit 0};"
        + ref_init
        + f"git -C $rp worktree add $wt -B {qb} $sref; exit $LASTEXITCODE"
    )


def build_win_git_cleanup_worktree_command(
    repo_root: str,
    wt_parent: str,
    wt_path: str,
    branch_name: str,
    base_ref_name: str,
    fleet_slug: str,
    *,
    delete_branch: bool = True,
    prune_base_ref: bool = False,
) -> str:
    """Build encoded PowerShell command safely removing a fleet worktree and pruning metadata."""
    qb, qbase = ps_single_quote(branch_name), ps_single_quote(base_ref_name)
    parts = [
        _ps_expand_path(repo_root, "rp"),
        _ps_expand_path(wt_parent, "wp"),
        _ps_expand_path(wt_path, "wt"),
        "if(Test-Path -LiteralPath $wt -PathType Container){git -C $rp worktree remove --force $wt; if($LASTEXITCODE -ne 0){exit $LASTEXITCODE}};",
        "git -C $rp worktree prune; if($LASTEXITCODE -ne 0){exit $LASTEXITCODE};",
    ]
    if delete_branch:
        parts.append(f"git -C $rp branch -D {qb} *> $null;")
    if prune_base_ref:
        parts.append(f"git -C $rp update-ref -d {qbase} *> $null;")
    else:
        marker = ps_single_quote(f".worktrees/fleet-{fleet_slug}-")
        parts.append(
            "$wl=(git -C $rp worktree list --porcelain 2>$null);$wrc=$LASTEXITCODE;"
            "$wlNorm=($wl -join \"`n\").Replace('\\','/').ToLowerInvariant();"
            f"$mk=({marker}).ToLowerInvariant();"
            f"if($wrc -eq 0 -and -not $wlNorm.Contains($mk)){{git -C $rp update-ref -d {qbase} *> $null; Write-Output 'BASE_REF_PRUNED'}};"
        )
    parts.append(
        "if((Test-Path -LiteralPath $wp -PathType Container) -and "
        "@(Get-ChildItem -LiteralPath $wp -Force -ErrorAction SilentlyContinue).Count -eq 0)"
        "{Remove-Item -LiteralPath $wp -Force -ErrorAction SilentlyContinue}; exit 0"
    )
    return encode_powershell_command("".join(parts))


__all__ = [
    "build_win_git_cleanup_worktree_command",
    "build_win_git_fetch_command",
    "build_win_git_provision_worktree_command",
    "build_win_git_pull_command",
    "build_win_git_root_commits_command",
    "build_win_git_status_command",
    "build_win_git_worktree_audit_command",
    "build_win_git_worktree_sync_command",
    "derive_sibling_repo_path",
    "join_remote_child",
    "parent_remote_path",
    "repo_basename",
    "resolve_worktree_target",
]

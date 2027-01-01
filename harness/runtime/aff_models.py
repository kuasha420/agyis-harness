# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Data models, default boundary rules, and constants for Architectural Fitness (AFF)."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import asdict, dataclass, field
import hashlib
import os
from pathlib import Path
import subprocess
import threading
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple


def aff_exempt(obj: Any = None) -> Any:
    """Decorator or marker to exempt functions, classes, or modules from architectural fitness checks."""
    if obj is None:
        return lambda target: target
    return obj


@dataclass
class BoundaryRule:
    """Declares an architectural boundary constraint between source packages and target modules."""

    source_pattern: str
    forbidden_targets: List[str]
    rule_name: str
    severity: str = "CRITICAL"  # "CRITICAL", "MAJOR", "WARNING"
    description: str = ""
    remediation: str = ""
    exemptions: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class BoundaryDefect:
    """Represents an illegal import violating an architectural boundary rule."""

    source_file: str
    line_number: int
    imported_module: str
    rule_name: str
    severity: str  # "CRITICAL", "MAJOR", "WARNING"
    remediation: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class CycleDefect:
    """Represents a circular dependency path detected across package modules."""

    cycle_path: List[str]
    severity: str = "CRITICAL"
    remediation: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class SmellDefect:
    """Represents a structural anti-pattern or code smell detected via AST."""

    file: str
    line_number: int
    smell_type: str  # "FOREIGN_LANGUAGE_MONOLITH", "GOD_COMPONENT", "UNBOUNDED_CACHE"
    severity: str  # "CRITICAL", "MAJOR", "WARNING"
    description: str
    remediation: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ArchitecturalFitnessReport:
    """Consolidated assessment report containing fitness score, status, and defect breakdown."""

    status: str  # "PASS", "FAIL", "WARNING"
    score: float  # 0.0 to 100.0
    boundary_defects: List[BoundaryDefect]
    cycle_defects: List[CycleDefect]
    smell_defects: List[SmellDefect]
    benchmark_latency_s: float
    scanned_files_count: int
    scanned_assets_count: int = 0
    grandfathered_count: int = 0
    stale_baseline_count: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "status": self.status,
            "score": round(self.score, 1),
            "boundary_defects": [d.to_dict() for d in self.boundary_defects],
            "cycle_defects": [d.to_dict() for d in self.cycle_defects],
            "smell_defects": [d.to_dict() for d in self.smell_defects],
            "benchmark_latency_s": round(self.benchmark_latency_s, 4),
            "scanned_files_count": self.scanned_files_count,
            "scanned_assets_count": self.scanned_assets_count,
            "grandfathered_count": self.grandfathered_count,
            "stale_baseline_count": self.stale_baseline_count,
        }


DEFAULT_BOUNDARY_RULES: List[BoundaryRule] = [
    BoundaryRule(
        source_pattern="harness/**",
        forbidden_targets=["pipeline", "tests", "data", "scripts", "scratch"],
        rule_name="BIFURCATION_INVARIANT",
        severity="CRITICAL",
        description="Distributable harness product runtime must never import project-level pipeline, tests, data, scripts, or scratch (ADR-014, PSL-INV-008).",
        remediation="Decouple product runtime from development pipeline scripts and test suites.",
        exemptions=[],
    ),
    BoundaryRule(
        source_pattern="harness/runtime/**",
        forbidden_targets=["harness.commands", "harness/commands", "harness.cli", "harness/cli"],
        rule_name="LAYER_DIRECTION",
        severity="CRITICAL",
        description="Runtime core must never import command dispatchers or CLI entrypoints.",
        remediation="Invert dependency or extract shared utility down into harness/runtime or harness/core.",
    ),
    BoundaryRule(
        source_pattern="harness/**",
        forbidden_targets=[".dirtyroom", "dirtyroom"],
        rule_name="CLEANROOM_MEMBRANE",
        severity="CRITICAL",
        description="Harness product must maintain a strict cleanroom membrane and never import dirtyroom artifacts (PSL-RE-001 / PSL-INV-008).",
        remediation="Maintain cleanroom isolation; reverse-engineering artifacts must remain quarantined in .dirtyroom/.",
    ),
]

IGNORED_DIRS = {
    ".git",
    "__pycache__",
    ".dirtyroom",
    "node_modules",
    ".venv",
    "venv",
    ".system_generated",
    "build",
    "dist",
    ".cache",
    ".next",
    ".turbo",
    ".agyis",
    ".psl",
}

WARN_MODULE_LINES = 1000
MAX_MODULE_LINES = 2000
MAX_TOP_LEVEL_DEFS = 60
WARN_FUNCTION_LINES = 200
MAX_FUNCTION_LINES = 300
MAX_FUNCTION_CC = 50
MAX_AFF_DISK_CACHE = 1024
MAX_GITIGNORE_CACHE = 32
MAX_SCANNED_FILES = 10_000
MAX_JS_ASSETS = 2_000
_AFF_CACHE_VERSION = 2
_EXTRA_IGNORED_DIRS = {"public", "dist-scripts", "out", ".out", "coverage"}
_GITIGNORE_CACHE_LOCK = threading.Lock()
_GITIGNORE_CACHE: OrderedDict[
    Tuple[str, Tuple[Tuple[str, int, int, int, int, str], ...], Tuple[str, ...]],
    frozenset[str],
] = OrderedDict()


def _find_git_root(resolved_base: Path) -> Optional[Path]:
    """Return nearest ancestor directory containing .git, else None."""
    from harness.utils.git import find_git_root

    return find_git_root(resolved_base)


def _stat_ignore_files(
    git_root: Path,
    extra_ignore_files: Optional[Iterable[Path]] = None,
) -> Tuple[Tuple[str, int, int, int, int, str], ...]:
    """Compute stat signature over repo ignore files with content hash for small files.

    Hashing small ignore files (<= 64 KiB) catches rapid same-length rewrites on
    coarse-mtime filesystems AND avoids spurious cache misses when a subsequent
    check crosses a racy-mtime time boundary without modifying the file.
    """
    candidates: List[str] = [
        str(git_root / ".gitignore"),
        str(git_root / ".git" / "info" / "exclude"),
    ]
    seen: Set[str] = set(candidates)
    if extra_ignore_files:
        for ig_str in sorted({str(p) for p in extra_ignore_files}):
            if ig_str not in seen:
                seen.add(ig_str)
                candidates.append(ig_str)
    sig: List[Tuple[str, int, int, int, int, str]] = []
    for ig_str in candidates:
        try:
            st = os.stat(ig_str)
            digest = ""
            if st.st_size <= 65_536:
                try:
                    with open(ig_str, "rb") as fh:
                        digest = hashlib.blake2b(fh.read(), digest_size=8).hexdigest()
                except OSError:
                    digest = ""
            sig.append((ig_str, st.st_ino, st.st_mtime_ns, st.st_ctime_ns, st.st_size, digest))
        except OSError:
            sig.append((ig_str, 0, -1, -1, -1, ""))
    return tuple(sig)


def filter_gitignored_paths(
    base_dir: Path,
    paths: List[Path],
    *,
    extra_ignore_files: Optional[Iterable[Path]] = None,
) -> List[Path]:
    """Filter out gitignored paths using bounded caching and one batched `git check-ignore --stdin -z` call."""
    if not paths:
        return paths
    resolved_base = base_dir.resolve()
    git_root = _find_git_root(resolved_base)
    if git_root is None:
        return paths

    base_str = str(base_dir)
    base_prefix_str = base_str if base_str.endswith(os.sep) else base_str + os.sep
    try:
        sub_rel = resolved_base.relative_to(git_root).as_posix()
        git_rel_prefix: Optional[str] = "" if sub_rel == "." else f"{sub_rel}/"
    except ValueError:
        git_rel_prefix = None

    rel_by_path: Dict[Path, str] = {}
    rel_inputs: List[str] = []
    seen_rels: Set[str] = set()
    for p in paths:
        p_str = str(p)
        if git_rel_prefix is not None and p_str.startswith(base_prefix_str):
            tail = p_str[len(base_prefix_str):]
            if ".." not in tail:
                if os.sep != "/":
                    tail = tail.replace(os.sep, "/")
                rel = f"{git_rel_prefix}{tail}" if git_rel_prefix else tail
            else:
                try:
                    rel = (resolved_base / p.relative_to(base_dir)).relative_to(git_root).as_posix()
                except (ValueError, OSError):
                    continue
        else:
            try:
                rel = (resolved_base / p.relative_to(base_dir)).relative_to(git_root).as_posix()
            except (ValueError, OSError):
                try:
                    rel = p.resolve().relative_to(git_root).as_posix()
                except (ValueError, OSError):
                    continue
        rel_by_path[p] = rel
        if rel not in seen_rels:
            seen_rels.add(rel)
            rel_inputs.append(rel)

    if not rel_inputs:
        return paths

    ancestor_dirs: Set[str] = set()
    for rel in rel_inputs:
        idx = rel.rfind("/")
        while idx > 0:
            parent = rel[:idx]
            if parent in ancestor_dirs:
                break
            ancestor_dirs.add(parent)
            idx = parent.rfind("/")

    all_extra_ignores: List[Path] = [git_root / d / ".gitignore" for d in sorted(ancestor_dirs)]
    if extra_ignore_files:
        all_extra_ignores.extend(extra_ignore_files)

    ignore_sig = _stat_ignore_files(git_root, all_extra_ignores or None)
    cache_key = (str(git_root), ignore_sig, tuple(rel_inputs))
    with _GITIGNORE_CACHE_LOCK:
        cached_ignored = _GITIGNORE_CACHE.get(cache_key)
        if cached_ignored is not None:
            _GITIGNORE_CACHE.move_to_end(cache_key)
    if cached_ignored is not None:
        if not cached_ignored:
            return paths
        return [p for p in paths if rel_by_path.get(p) not in cached_ignored]

    try:
        proc = subprocess.run(
            ["git", "-C", str(git_root), "check-ignore", "--stdin", "-z"],
            input="\0".join(rel_inputs) + "\0",
            capture_output=True,
            text=True,
            errors="replace",
            timeout=10.0,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return paths

    if proc.returncode not in (0, 1):
        return paths

    ignored = frozenset(item for item in proc.stdout.split("\0") if item)
    with _GITIGNORE_CACHE_LOCK:
        _GITIGNORE_CACHE[cache_key] = ignored
        _GITIGNORE_CACHE.move_to_end(cache_key)
        while len(_GITIGNORE_CACHE) > MAX_GITIGNORE_CACHE:
            _GITIGNORE_CACHE.popitem(last=False)
    if not ignored:
        return paths
    return [p for p in paths if rel_by_path.get(p) not in ignored]

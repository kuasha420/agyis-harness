# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Atomic barrier ledger for .agents/teamwork/manifest.json (Issue #91)."""

from __future__ import annotations

from collections import deque
from contextlib import contextmanager
import json
from pathlib import Path
import posixpath
from typing import Any, Dict, Iterator, List, Optional, Tuple

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX fallback
    fcntl = None  # type: ignore[assignment]

from harness.utils.state import atomic_write_json, utc_now_iso

SCHEMA_VERSION = 1
MANIFEST_REL_PATH = Path(".agents") / "teamwork" / "manifest.json"
LOCK_REL_PATH = Path(".agents") / "teamwork" / ".manifest.lock"
VALID_WORKFLOW_STATUSES = frozenset({"pending", "running", "completed", "failed", "aborted"})
VALID_TASK_STATUSES = frozenset({"pending", "running", "completed", "failed", "skipped"})
VALID_BARRIERS = frozenset({"all_pass"})
_DONE_TASK_STATUSES = frozenset({"completed", "skipped"})


def manifest_path(workspace_root: Path | str) -> Path:
    """Returns canonical .agents/teamwork/manifest.json path for a workspace."""
    return Path(workspace_root) / MANIFEST_REL_PATH


def _lock_path(workspace_root: Path | str) -> Path:
    """Returns sibling flock file path for manifest synchronization."""
    return Path(workspace_root) / LOCK_REL_PATH


def _norm_file_path(raw: str) -> str:
    """Normalizes a relative file path for deterministic overlap detection."""
    cleaned = raw.replace("\\", "/").strip()
    if not cleaned:
        return ""
    norm = posixpath.normpath(cleaned)
    return norm[2:] if norm.startswith("./") else norm


@contextmanager
def _manifest_flock(workspace_root: Path | str) -> Iterator[None]:
    """Acquires an exclusive advisory flock on .agents/teamwork/.manifest.lock."""
    lp = _lock_path(workspace_root)
    if lp.is_symlink():
        raise OSError(f"Refusing to lock symlink: {lp}")
    lp.parent.mkdir(parents=True, exist_ok=True)
    if fcntl is None:
        yield
        return
    with lp.open("a+", encoding="utf-8") as lf:
        fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            try:
                fcntl.flock(lf.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass


def _write_manifest_unlocked(workspace_root: Path | str, manifest: Dict[str, Any]) -> Path:
    """Writes manifest JSON atomically while caller holds _manifest_flock."""
    target = manifest_path(workspace_root)
    atomic_write_json(target, manifest, indent=2, trailing_newline=True, reject_symlink=True)
    return target


def load_manifest(workspace_root: Path | str, *, path: Optional[Path | str] = None) -> Dict[str, Any]:
    """Loads and parses a teamwork manifest JSON file."""
    target = Path(path) if path is not None else manifest_path(workspace_root)
    data = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Manifest must be a JSON object: {target}")
    return data


def save_manifest_atomic(workspace_root: Path | str, manifest: Dict[str, Any]) -> Path:
    """Atomically persists manifest.json under flock with symlink rejection."""
    if not isinstance(manifest, dict):
        raise ValueError("Manifest must be a dict")
    payload = dict(manifest)
    payload["updated_at"] = utc_now_iso(strip_microseconds=True)
    with _manifest_flock(workspace_root):
        return _write_manifest_unlocked(workspace_root, payload)


def _collect_tasks(manifest: Dict[str, Any], errors: List[str]) -> Optional[Dict[str, Dict[str, Any]]]:
    """Collects unique tasks by task_id across all phases, recording schema issues."""
    if not isinstance(manifest, dict):
        errors.append("manifest must be a JSON object")
        return None
    phases = manifest.get("phases")
    if not isinstance(phases, list):
        errors.append("manifest 'phases' must be a list")
        return None
    tasks_by_id: Dict[str, Dict[str, Any]] = {}
    for p_idx, phase in enumerate(phases):
        if not isinstance(phase, dict):
            errors.append(f"phase[{p_idx}] must be an object")
            continue
        tasks = phase.get("tasks")
        if not isinstance(tasks, list):
            errors.append(f"phase[{p_idx}] 'tasks' must be a list")
            continue
        for t_idx, task in enumerate(tasks):
            if not isinstance(task, dict):
                errors.append(f"phase[{p_idx}].tasks[{t_idx}] must be an object")
                continue
            tid = task.get("task_id")
            if not isinstance(tid, str) or not tid.strip():
                errors.append(f"phase[{p_idx}].tasks[{t_idx}] missing valid 'task_id'")
            elif tid in tasks_by_id:
                errors.append(f"duplicate task_id '{tid}'")
            else:
                tasks_by_id[tid] = task
    return tasks_by_id


def validate_task_dag(manifest: Dict[str, Any]) -> Tuple[bool, List[str]]:
    """Validates task IDs, dependencies, and acyclicity via Kahn's topological sort."""
    errors: List[str] = []
    tasks_by_id = _collect_tasks(manifest, errors)
    if tasks_by_id is None:
        return False, errors

    indegree: Dict[str, int] = {tid: 0 for tid in tasks_by_id}
    dependents: Dict[str, List[str]] = {tid: [] for tid in tasks_by_id}
    for tid, task in tasks_by_id.items():
        deps = task.get("depends_on", [])
        if not isinstance(deps, list):
            errors.append(f"task '{tid}' 'depends_on' must be a list")
            continue
        for dep in deps:
            if not isinstance(dep, str) or dep not in tasks_by_id:
                errors.append(f"task '{tid}' has dangling dependency '{dep}'")
                continue
            if dep == tid:
                errors.append(f"task '{tid}' depends on itself (cycle)")
            dependents[dep].append(tid)
            indegree[tid] += 1

    queue: deque[str] = deque(sorted(tid for tid, deg in indegree.items() if deg == 0))
    visited = 0
    while queue:
        cur = queue.popleft()
        visited += 1
        for nxt in dependents[cur]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                queue.append(nxt)
    if visited < len(tasks_by_id):
        cycle_nodes = sorted(tid for tid, deg in indegree.items() if deg > 0)
        errors.append(f"dependency cycle detected involving: {', '.join(cycle_nodes)}")
    return len(errors) == 0, errors


def validate_disjoint_ownership(phase: Dict[str, Any]) -> Tuple[bool, List[str]]:
    """Verifies pairwise disjoint owned_files across tasks within a single phase."""
    if not isinstance(phase, dict):
        return False, ["phase must be an object"]
    phase_name, tasks = str(phase.get("name", "<unnamed>")), phase.get("tasks", [])
    if not isinstance(tasks, list):
        return False, [f"phase '{phase_name}' 'tasks' must be a list"]
    errors: List[str] = []
    owners: Dict[str, str] = {}
    for task in tasks:
        if not isinstance(task, dict):
            continue
        tid, files = str(task.get("task_id", "<unknown>")), task.get("owned_files", [])
        if not isinstance(files, list):
            errors.append(f"task '{tid}' 'owned_files' must be a list")
            continue
        for norm in {_norm_file_path(f) for f in files if isinstance(f, str)} - {""}:
            prev_owner = owners.get(norm)
            if prev_owner is not None and prev_owner != tid:
                errors.append(f"phase '{phase_name}': overlapping owned_files '{norm}' claimed by '{prev_owner}' and '{tid}'")
            else:
                owners[norm] = tid
    return len(errors) == 0, errors


def validate_manifest(manifest: Dict[str, Any]) -> Tuple[bool, List[str]]:
    """Runs schema, DAG, and per-phase disjoint ownership validation."""
    if not isinstance(manifest, dict):
        return False, ["manifest must be a JSON object"]
    errors: List[str] = []
    if manifest.get("schema_version") != SCHEMA_VERSION:
        errors.append(f"unsupported schema_version: {manifest.get('schema_version')!r}")
    if manifest.get("status") not in VALID_WORKFLOW_STATUSES:
        errors.append(f"invalid workflow status: {manifest.get('status')!r}")
    errors.extend(validate_task_dag(manifest)[1])
    for phase in manifest.get("phases") if isinstance(manifest.get("phases"), list) else []:
        if not isinstance(phase, dict):
            continue
        errors.extend(validate_disjoint_ownership(phase)[1])
        for task in phase.get("tasks", []):
            if isinstance(task, dict) and task.get("status") not in VALID_TASK_STATUSES:
                errors.append(f"task '{task.get('task_id', '<unknown>')}' has invalid status: {task.get('status')!r}")
    return len(errors) == 0, errors


def evaluate_barrier(phase: Dict[str, Any]) -> str:
    """Evaluates phase barrier state: 'passed', 'failed', or 'waiting'."""
    tasks = phase.get("tasks", [])
    if not tasks:
        return "passed"
    statuses = [str(t.get("status", "pending")) for t in tasks if isinstance(t, dict)]
    if any(s == "failed" for s in statuses):
        return "failed"
    if all(s in _DONE_TASK_STATUSES for s in statuses):
        return "passed"
    return "waiting"


def _normalize_phase(raw_phase: Dict[str, Any]) -> Dict[str, Any]:
    """Normalizes phase and task defaults for schema v1 manifest creation."""
    tasks = [
        {
            "task_id": t["task_id"], "role": t.get("role", ""),
            "conversation_id": t.get("conversation_id"), "status": t.get("status", "pending"),
            "depends_on": list(t.get("depends_on", [])), "owned_files": list(t.get("owned_files", [])),
            "artifact_path": t.get("artifact_path"), "error": t.get("error"),
        }
        for t in raw_phase.get("tasks", [])
    ]
    return {"name": raw_phase.get("name", ""), "barrier": raw_phase.get("barrier", "all_pass"),
            "status": raw_phase.get("status", "pending"), "tasks": tasks}


def create_manifest(
    workspace_root: Path | str, workflow_id: str, template: str,
    phases: List[Dict[str, Any]], *, root_conversation_id: str = "", status: str = "pending",
) -> Dict[str, Any]:
    """Validates and atomically creates .agents/teamwork/manifest.json."""
    now = utc_now_iso(strip_microseconds=True)
    manifest: Dict[str, Any] = {
        "schema_version": SCHEMA_VERSION, "workflow_id": workflow_id, "template": template,
        "root_conversation_id": root_conversation_id, "status": status,
        "created_at": now, "updated_at": now, "phases": [_normalize_phase(p) for p in phases],
    }
    ok, errors = validate_manifest(manifest)
    if not ok:
        raise ValueError(f"Invalid workflow manifest: {'; '.join(errors)}")
    save_manifest_atomic(workspace_root, manifest)
    return manifest


def _refresh_statuses(manifest: Dict[str, Any]) -> None:
    """Recomputes phase and top-level workflow status from task states."""
    phase_statuses: List[str] = []
    for phase in manifest.get("phases", []):
        barrier = evaluate_barrier(phase)
        tasks = phase.get("tasks", [])
        if barrier == "failed":
            p_status = "failed"
        elif barrier == "passed":
            p_status = "completed"
        elif any(t.get("status") in ("running", "completed", "skipped") for t in tasks):
            p_status = "running"
        else:
            p_status = "pending"
        phase["status"] = p_status
        phase_statuses.append(p_status)

    if any(s == "failed" for s in phase_statuses):
        manifest["status"] = "failed"
    elif phase_statuses and all(s == "completed" for s in phase_statuses):
        manifest["status"] = "completed"
    elif any(s in ("running", "completed") for s in phase_statuses):
        manifest["status"] = "running"
    else:
        manifest["status"] = "pending"


def _find_task(manifest: Dict[str, Any], task_id: str) -> Optional[Dict[str, Any]]:
    """Finds a task dict by task_id across all manifest phases."""
    for phase in manifest.get("phases", []):
        for task in phase.get("tasks", []):
            if task.get("task_id") == task_id:
                return task
    return None


def update_task_status(
    workspace_root: Path | str,
    task_id: str,
    status: str,
    *,
    conversation_id: Optional[str] = None,
    artifact_path: Optional[str] = None,
    error: Optional[str] = None,
) -> Dict[str, Any]:
    """Atomically updates a task under flock and recomputes barrier statuses."""
    if status not in VALID_TASK_STATUSES:
        raise ValueError(f"Invalid task status '{status}'. Valid: {sorted(VALID_TASK_STATUSES)}")

    with _manifest_flock(workspace_root):
        manifest = load_manifest(workspace_root)
        target_task = _find_task(manifest, task_id)
        if target_task is None:
            raise KeyError(f"Task '{task_id}' not found in manifest")

        target_task["status"] = status
        if conversation_id is not None:
            target_task["conversation_id"] = conversation_id
        if artifact_path is not None:
            target_task["artifact_path"] = artifact_path
        if error is not None:
            target_task["error"] = error

        _refresh_statuses(manifest)
        manifest["updated_at"] = utc_now_iso(strip_microseconds=True)
        _write_manifest_unlocked(workspace_root, manifest)
        return manifest


__all__ = [
    "SCHEMA_VERSION", "MANIFEST_REL_PATH", "VALID_WORKFLOW_STATUSES", "VALID_TASK_STATUSES",
    "manifest_path", "load_manifest", "save_manifest_atomic", "create_manifest",
    "update_task_status", "validate_task_dag", "validate_disjoint_ownership",
    "validate_manifest", "evaluate_barrier",
]

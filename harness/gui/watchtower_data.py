# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Shared Observatory data layer for Regent Cockpit and Watchtower v2 (pure stdlib)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import time
import tomllib
from typing import Any, Dict, List, Optional, Tuple, Union

from harness.gui.trajectory_hud import get_active_brain_dir, get_recent_conversations
from harness.re.knowledge import VALID_CONFIDENCES, VALID_UNKNOWN_STATUSES, add_unknown, resolve_unknown, upsert_annotation
from harness.re.scaffold import discover_dirtyroom_dbs, get_dirtyroom_root
from harness.trajectory.quota_pricing import CARBON_SURCHARGE_FLAG, PAID_PRO_3P_5H_USD, PAID_PRO_GEMINI_5H_USD, resolve_model_pricing
from harness.utils.sqlite import get_db_connection, open_readonly_sqlite
from harness.utils.state import atomic_write_json, get_state_dir
from harness.workflows.ledger import MANIFEST_REL_PATH, evaluate_barrier

MAX_RE_ARTIFACT_BYTES = 512 * 1024
MAX_RE_ARTIFACT_ENTRIES = 500
MAX_PREFS_BYTES = 8 * 1024
MAX_METRICS_READ_BYTES = 512 * 1024
MAX_OBLIGATION_ITEMS = 100
_ALLOWED_ARTIFACT_EXTS = frozenset({".rekb", ".ghidramap"})
_ALLOWED_PREF_KEYS = frozenset({"active_tab", "filter_mode", "compact_cards", "selected_cid"})
_ALLOWED_TABS = frozenset({"trajectory", "re", "mcp", "fleet", "obligations", "policy", "re_artifact"})
_ALLOWED_MUTATIONS = frozenset({"upsert_annotation", "add_unknown", "resolve_unknown"})
_PREFS_FILENAME = "cockpit_ui_prefs.json"
_METRICS_FILENAME = "mcp_pruner_metrics.jsonl"


def _resolve_state_dir(state_dir: Optional[Union[str, Path]] = None) -> Path:
    if state_dir is not None and str(state_dir).strip():
        return Path(state_dir)
    return get_state_dir()


def _candidate_metrics_dirs(state_dir: Optional[Union[str, Path]] = None) -> List[Path]:
    """Returns explicit state_dir only when provided; otherwise all live plugin/state candidates."""
    if state_dir is not None and str(state_dir).strip():
        return [Path(state_dir)]
    raw_dirs: List[Path] = [get_state_dir()]
    plugin_data = (os.environ.get("PLUGIN_DATA") or "").strip()
    if plugin_data:
        pd_path = Path(os.path.expanduser(plugin_data))
        raw_dirs.extend([pd_path / "state", pd_path])
    home = Path.home()
    raw_dirs.extend([
        home / ".gemini" / "antigravity" / "plugin_data" / "agyis-harness" / "state",
        home / ".gemini" / "antigravity" / "plugin_data" / "agyis-harness",
        home / ".gemini" / "antigravity-cli" / "plugin_data" / "agyis-harness" / "state",
        home / ".gemini" / "antigravity-cli" / "plugin_data" / "agyis-harness",
    ])
    out: List[Path] = []
    seen: set[Path] = set()
    for cand in raw_dirs:
        try:
            key = cand.resolve()
        except OSError:
            key = cand
        if key not in seen:
            seen.add(key)
            out.append(cand)
    return out


def _find_dirtyroom_db(workspace_root: Optional[Union[str, Path]]) -> Tuple[Optional[Path], Optional[Path]]:
    dr_root: Optional[Path] = None
    if workspace_root is not None and str(workspace_root).strip():
        cand = Path(workspace_root) / ".dirtyroom"
        dr_root = cand if cand.is_dir() and not cand.is_symlink() else None
    else:
        dr_root = get_dirtyroom_root()
    if dr_root is None or not dr_root.is_dir():
        return dr_root, None
    cands = discover_dirtyroom_dbs(dr_root)
    if cands:
        return dr_root, cands[0]
    direct = dr_root / "dirtyroom.db"
    try:
        if direct.is_file() and not direct.is_symlink() and direct.resolve().is_relative_to(dr_root.resolve()):
            return dr_root, direct
    except OSError:
        pass
    return dr_root, None


def _parse_va_int(raw_va: Any) -> int:
    if isinstance(raw_va, bool):
        raise ValueError(f"Invalid virtual address: {raw_va!r}")
    if isinstance(raw_va, int):
        val = raw_va
    elif isinstance(raw_va, str) and raw_va.strip():
        text = raw_va.strip()
        val = int(text, 16) if text.lower().startswith("0x") else int(text, 0)
    else:
        raise ValueError(f"Invalid virtual address: {raw_va!r}")
    if val < 0:
        raise ValueError(f"Virtual address must be non-negative: {raw_va!r}")
    return val


def _read_tail_jsonl(path: Path, max_bytes: int = MAX_METRICS_READ_BYTES) -> List[Dict[str, Any]]:
    if not path.is_file():
        return []
    try:
        size = path.stat().st_size
        with path.open("rb") as fh:
            if size > max_bytes:
                fh.seek(size - max_bytes)
                raw = fh.read()
                nl = raw.find(b"\n")
                raw = raw[nl + 1 :] if nl != -1 else raw
            else:
                raw = fh.read()
    except OSError:
        return []
    out: List[Dict[str, Any]] = []
    for line in raw.decode("utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
            if isinstance(obj, dict):
                out.append(obj)
        except json.JSONDecodeError:
            continue
    return out


def _hex_va(raw: Any) -> str:
    return f"0x{int(raw):x}" if raw is not None else ""


def _match_query(q_low: str, *fields: Any) -> bool:
    return not q_low or q_low in " ".join(str(f or "") for f in fields).lower()


def _query_overlay_tables(conn: sqlite3.Connection, tables: set[str], eff_limit: int, q_low: str) -> Dict[str, Any]:
    counts = {"annotations": 0, "structs": 0, "unknowns_open": 0, "unknowns_resolved": 0, "working_set": 0}
    annotations: List[Dict[str, Any]] = []
    structs: List[Dict[str, Any]] = []
    unknowns: List[Dict[str, Any]] = []
    working_set: List[Dict[str, Any]] = []
    fetch_lim = eff_limit if not q_low else min(eff_limit * 5, 1000)

    if "annotations" in tables:
        counts["annotations"] = int(conn.execute("SELECT COUNT(*) FROM annotations").fetchone()[0])
        for r in conn.execute(
            "SELECT id, binary_name, va, symbol_name, signature, summary, confidence, evidence_ref, updated_at "
            "FROM annotations ORDER BY updated_at DESC, id DESC LIMIT ?", (fetch_lim,),
        ).fetchall():
            item = {
                "id": r[0], "binary_name": r[1] or "", "va": _hex_va(r[2]), "va_int": r[2],
                "symbol_name": r[3] or "", "signature": r[4] or "", "summary": r[5] or "",
                "confidence": r[6] or "inferred", "evidence_ref": r[7] or "", "updated_at": r[8] or "",
            }
            if _match_query(q_low, item["va"], item["symbol_name"], item["summary"], item["binary_name"]) and len(annotations) < eff_limit:
                annotations.append(item)
    if "structs" in tables:
        counts["structs"] = int(conn.execute("SELECT COUNT(*) FROM structs").fetchone()[0])
        sql = (
            "SELECT s.name, s.size_bytes, s.notes, s.updated_at, COUNT(f.id) FROM structs s "
            "LEFT JOIN struct_fields f ON f.struct_name = s.name GROUP BY s.name ORDER BY s.name ASC LIMIT ?"
            if "struct_fields" in tables else
            "SELECT name, size_bytes, notes, updated_at, 0 FROM structs ORDER BY name ASC LIMIT ?"
        )
        for r in conn.execute(sql, (eff_limit,)).fetchall():
            item = {"name": r[0] or "", "size_bytes": int(r[1] or 0), "notes": r[2] or "", "updated_at": r[3] or "", "field_count": int(r[4] or 0)}
            if _match_query(q_low, item["name"], item["notes"]):
                structs.append(item)
    if "unknowns" in tables:
        for st_val, cnt in conn.execute("SELECT status, COUNT(*) FROM unknowns GROUP BY status").fetchall():
            counts["unknowns_resolved" if str(st_val) == "resolved" else "unknowns_open"] += int(cnt)
        for r in conn.execute(
            "SELECT id, binary_name, va, question, status, resolution, evidence_ref, updated_at FROM unknowns "
            "ORDER BY CASE WHEN status='resolved' THEN 1 ELSE 0 END ASC, updated_at DESC LIMIT ?", (fetch_lim,),
        ).fetchall():
            item = {
                "id": str(r[0]), "binary_name": r[1] or "", "va": _hex_va(r[2]), "question": r[3] or "",
                "status": r[4] or "open", "resolution": r[5] or "", "evidence_ref": r[6] or "", "updated_at": r[7] or "",
            }
            if _match_query(q_low, item["id"], item["va"], item["question"], item["resolution"]) and len(unknowns) < eff_limit:
                unknowns.append(item)
    if "working_set" in tables:
        counts["working_set"] = int(conn.execute("SELECT COUNT(*) FROM working_set").fetchone()[0])
        for r in conn.execute(
            "SELECT session_id, binary_name, va, tool, cache_path, summary, step_idx, updated_at "
            "FROM working_set ORDER BY updated_at DESC LIMIT ?", (eff_limit,),
        ).fetchall():
            item = {
                "session_id": r[0] or "", "binary_name": r[1] or "", "va": _hex_va(r[2]), "tool": r[3] or "",
                "cache_path": r[4] or "", "summary": r[5] or "", "step_idx": int(r[6] or 0), "updated_at": r[7] or "",
            }
            if _match_query(q_low, item["va"], item["tool"], item["summary"], item["binary_name"]):
                working_set.append(item)
    return {"counts": counts, "annotations": annotations, "structs": structs, "unknowns": unknowns, "working_set": working_set}


def load_re_overlay_snapshot(
    workspace_root: Optional[Union[str, Path]] = None,
    *,
    limit: int = 100,
    query: Optional[str] = None,
) -> Dict[str, Any]:
    """Read-only snapshot of RE overlay v2 tables (`annotations`, `structs`, `unknowns`, `working_set`)."""
    empty: Dict[str, Any] = {
        "available": False, "db_path": "",
        "counts": {"annotations": 0, "structs": 0, "unknowns_open": 0, "unknowns_resolved": 0, "working_set": 0},
        "annotations": [], "structs": [], "unknowns": [], "working_set": [],
    }
    _, db_path = _find_dirtyroom_db(workspace_root)
    if db_path is None:
        return empty
    conn: Optional[sqlite3.Connection] = None
    try:
        conn = open_readonly_sqlite(db_path, timeout=0.3)
        tables = {str(r[0]) for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        data = _query_overlay_tables(conn, tables, max(1, min(200, int(limit))), (query or "").strip().lower())
        return {"available": True, "db_path": str(db_path), **data}
    except (sqlite3.Error, OSError):
        return empty
    finally:
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass


def mutate_re_overlay(workspace_root: Optional[Union[str, Path]], action: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    """Delegates eager RE overlay writes strictly inside `.dirtyroom/` to `harness.re.knowledge`."""
    if action not in _ALLOWED_MUTATIONS:
        raise ValueError(f"Unsupported mutation action {action!r}. Expected one of: {sorted(_ALLOWED_MUTATIONS)}")
    if not isinstance(payload, dict):
        raise ValueError("Mutation payload must be an object.")
    ws_base = Path(workspace_root).resolve() if (workspace_root is not None and str(workspace_root).strip()) else Path.cwd().resolve()
    dr_root = ws_base / ".dirtyroom"
    if dr_root.is_symlink():
        raise ValueError("Refusing to mutate symlinked .dirtyroom directory.")
    _, existing_db = _find_dirtyroom_db(ws_base)
    db_path = existing_db if existing_db is not None else (dr_root / "symbols" / "dirtyroom.db")
    if db_path.is_symlink() or not db_path.resolve().is_relative_to(dr_root.resolve()):
        raise ValueError(f"Database path escapes .dirtyroom boundary or is symlink: {db_path}")

    resolved_db = db_path.resolve()
    binary_name = str(payload.get("binary_name") or "default").strip() or "default"
    ev_ref = str(payload["evidence_ref"]).strip() if payload.get("evidence_ref") is not None else None
    conn = get_db_connection(resolved_db, timeout=2.0, row_factory=False)
    try:
        if action == "upsert_annotation":
            confidence = str(payload.get("confidence") or "inferred").strip()
            if confidence not in VALID_CONFIDENCES:
                raise ValueError(f"Invalid confidence {confidence!r}")
            record = upsert_annotation(
                conn, binary_name, _parse_va_int(payload.get("va")),
                symbol_name=str(payload["symbol_name"]).strip() if payload.get("symbol_name") is not None else None,
                signature=str(payload["signature"]).strip() if payload.get("signature") is not None else None,
                summary=str(payload["summary"]).strip() if payload.get("summary") is not None else None,
                confidence=confidence, evidence_ref=ev_ref,
            )
        elif action == "add_unknown":
            question = str(payload.get("question") or "").strip()
            if not question:
                raise ValueError("Missing required field: question")
            va_int = _parse_va_int(payload["va"]) if payload.get("va") not in (None, "") else None
            record = add_unknown(conn, binary_name, question, va=va_int, evidence_ref=ev_ref)
        else:
            raw_uid = str(payload.get("unknown_id") or "").strip()
            resolution = str(payload.get("resolution") or "").strip()
            status = str(payload.get("status") or "resolved").strip()
            if not raw_uid or not resolution:
                raise ValueError("Missing required field: unknown_id or resolution")
            if status not in VALID_UNKNOWN_STATUSES:
                raise ValueError(f"Invalid status {status!r}")
            resolved = resolve_unknown(conn, raw_uid, resolution, status=status, evidence_ref=ev_ref)
            if resolved is None:
                raise ValueError(f"Unknown id not found: {raw_uid!r}")
            record = resolved
        return {"ok": True, "action": action, "db_path": str(resolved_db), "record": record}
    finally:
        try:
            conn.close()
        except sqlite3.Error:
            pass


def load_mcp_pruning_telemetry(state_dir: Optional[Union[str, Path]] = None, cid: Optional[str] = None) -> Dict[str, Any]:
    """Aggregates `mcp_pruner_metrics.jsonl` (and `.jsonl.1`) with empirical quota pricing refs."""
    cand_dirs = _candidate_metrics_dirs(state_dir)
    metrics_path = cand_dirs[0] / _METRICS_FILENAME
    cid_filter = (cid or "").strip() or None
    records: List[Dict[str, Any]] = []
    seen_rows: set[Tuple[str, ...]] = set()
    any_file = False
    for cand_dir in cand_dirs:
        for fname, max_b in ((f"{_METRICS_FILENAME}.1", MAX_METRICS_READ_BYTES // 2), (_METRICS_FILENAME, MAX_METRICS_READ_BYTES)):
            fpath = cand_dir / fname
            if not fpath.is_file():
                continue
            any_file = True
            if not metrics_path.is_file():
                metrics_path = fpath
            for rec in _read_tail_jsonl(fpath, max_b):
                row_key = (
                    str(rec.get("ts") or ""),
                    str(rec.get("cid") or ""),
                    str(rec.get("step") if rec.get("step") is not None else 0),
                    str(rec.get("server") or ""),
                    str(rec.get("tool") or ""),
                    str(rec.get("orig_chars") if rec.get("orig_chars") is not None else 0),
                    str(rec.get("pruned_chars") if rec.get("pruned_chars") is not None else 0),
                )
                if row_key not in seen_rows:
                    seen_rows.add(row_key)
                    records.append(rec)

    total_calls = pruned_calls = raw_bytes = pruned_bytes = saved_bytes = est_tokens_saved = spills_prevented = 0
    by_tool_map: Dict[str, Dict[str, Any]] = {}
    for rec in records:
        if cid_filter and str(rec.get("cid") or "").strip() != cid_filter:
            continue
        total_calls += 1
        orig_c, pruned_c, saved_c = max(0, int(rec.get("orig_chars") or 0)), max(0, int(rec.get("pruned_chars") or 0)), max(0, int(rec.get("saved_chars") or 0))
        spilled = bool(rec.get("spill_avoided"))
        pruned_calls += 1 if saved_c > 0 else 0
        spills_prevented += 1 if spilled else 0
        raw_bytes, pruned_bytes, saved_bytes = raw_bytes + orig_c, pruned_bytes + pruned_c, saved_bytes + saved_c
        est_tokens_saved += max(0, int(rec.get("est_tokens_saved") or 0))
        srv, tool = str(rec.get("server") or "mcp").strip() or "mcp", str(rec.get("tool") or "unknown").strip() or "unknown"
        bucket = by_tool_map.setdefault(f"{srv}:{tool}", {"server": srv, "tool": tool, "calls": 0, "raw_bytes": 0, "saved_bytes": 0, "spills_prevented": 0})
        bucket["calls"] += 1
        bucket["raw_bytes"] += orig_c
        bucket["saved_bytes"] += saved_c
        bucket["spills_prevented"] += 1 if spilled else 0

    by_tool = sorted(by_tool_map.values(), key=lambda x: (x["saved_bytes"], x["calls"]), reverse=True)[:25]
    for item in by_tool:
        item["saved_pct"] = round((item["saved_bytes"] / item["raw_bytes"]) * 100.0, 1) if item["raw_bytes"] > 0 else 0.0
    models = [resolve_model_pricing(m) for m in ("gemini-helium", "gemini-4-neon", "gemini-4-carbon")]
    return {
        "available": total_calls > 0 or any_file, "metrics_path": str(metrics_path), "cid": cid_filter,
        "total_calls": total_calls, "pruned_calls": pruned_calls, "raw_bytes": raw_bytes, "pruned_bytes": pruned_bytes,
        "saved_bytes": saved_bytes, "saved_pct": round((saved_bytes / raw_bytes) * 100.0, 1) if raw_bytes > 0 else 0.0,
        "est_tokens_saved": est_tokens_saved, "spills_prevented": spills_prevented, "by_tool": by_tool,
        "pricing_ref": {
            "paid_pro_gemini_5h_usd": PAID_PRO_GEMINI_5H_USD, "paid_pro_3p_5h_usd": PAID_PRO_3P_5H_USD,
            "carbon_surcharge_flag": CARBON_SURCHARGE_FLAG,
            "models": [{"family": m.family, "input_per_m": m.input_per_m, "output_per_m": m.output_per_m, "surcharge_flag": m.surcharge_flag} for m in models],
        },
    }


def _infer_subagent_role_status(eff_brain: Path, conv: Dict[str, Any], now_ts: float) -> Tuple[str, str]:
    """Prefers canonical `agent_name`, then `role_state_<cid>.json`, else `kind`/summary and mtime status."""
    conv_id = str(conv.get("id") or "")
    role = str(conv.get("agent_name") or "").strip()
    if not role and conv_id and "/" not in conv_id and "\\" not in conv_id and ".." not in conv_id:
        role_file = eff_brain / conv_id / ".agyis" / f"role_state_{conv_id}.json"
        if role_file.is_file() and not role_file.is_symlink():
            try:
                rdata = json.loads(role_file.read_text(encoding="utf-8"))
                if isinstance(rdata, dict):
                    raw_role = rdata.get("pinned_role") or rdata.get("role")
                    if isinstance(raw_role, str) and raw_role.strip():
                        role = raw_role.strip()
            except (OSError, json.JSONDecodeError, ValueError):
                pass
    if not role:
        kind = str(conv.get("kind") or "").strip()
        is_sub = bool(conv.get("parent_id"))
        summ_low = str(conv.get("summary") or "").lower()
        if kind == "swarm":
            role = "swarm"
        elif kind == "subagent" or is_sub:
            role = "subagent"
        elif any(tok in summ_low for tok in ("coordinator", "swarm", "orchestrat")):
            role = "coordinator"
        else:
            role = "session"
    mtime = conv.get("mtime")
    if isinstance(mtime, (int, float)):
        age = max(0.0, now_ts - float(mtime))
        status = "active" if age <= 900.0 else ("idle" if age <= 3600.0 else "done")
    else:
        status = "idle"
    return role, status


def load_fleet_and_dag_snapshot(
    workspace_root: Optional[Union[str, Path]] = None,
    brain_dir: Optional[Union[str, Path]] = None,
    cid: Optional[str] = None,
) -> Dict[str, Any]:
    """Loads Wave 5 `.agents/teamwork/manifest.json` barrier DAG plus recent conversations/subagents."""
    ws_base = Path(workspace_root) if (workspace_root is not None and str(workspace_root).strip()) else Path.cwd()
    m_path = ws_base / MANIFEST_REL_PATH
    dag: Dict[str, Any] = {"available": False, "workflow_id": "", "template": "", "status": "idle", "phases": [], "nodes": [], "edges": [], "barriers": []}
    if m_path.is_file() and not m_path.is_symlink():
        try:
            raw = json.loads(m_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                phases = raw.get("phases") if isinstance(raw.get("phases"), list) else []
                nodes: List[Dict[str, Any]] = []
                edges: List[Dict[str, str]] = []
                barriers: List[Dict[str, Any]] = []
                for phase in [p for p in phases if isinstance(p, dict)]:
                    pname, tasks = str(phase.get("name") or ""), [t for t in (phase.get("tasks") or []) if isinstance(t, dict)]
                    barriers.append({"phase": pname, "barrier": str(phase.get("barrier") or "all_pass"), "state": evaluate_barrier(phase), "task_count": len(tasks)})
                    for task in tasks:
                        tid, deps = str(task.get("task_id") or ""), [str(d) for d in (task.get("depends_on") or []) if isinstance(d, str)]
                        nodes.append({"id": tid, "phase": pname, "role": str(task.get("role") or ""), "status": str(task.get("status") or "pending"), "conversation_id": task.get("conversation_id"), "depends_on": deps, "barrier_group": pname})
                        edges.extend({"from": dep, "to": tid} for dep in deps)
                dag = {
                    "available": True, "workflow_id": str(raw.get("workflow_id") or ""), "template": str(raw.get("template") or ""),
                    "status": str(raw.get("status") or "pending"), "phases": [str(p.get("name") or "") for p in phases if isinstance(p, dict)],
                    "nodes": nodes[:100], "edges": edges[:200], "barriers": barriers[:25],
                }
        except (OSError, json.JSONDecodeError, ValueError):
            pass
    subagents: List[Dict[str, Any]] = []
    try:
        eff_brain = get_active_brain_dir(Path(brain_dir) if brain_dir is not None else None)
        now_ts = time.time()
        for c in get_recent_conversations(brain_dir=eff_brain, limit=30):
            if not isinstance(c, dict):
                continue
            if cid and str(c.get("id") or "") != cid and str(c.get("parent_id") or "") != cid:
                continue
            role, status = _infer_subagent_role_status(eff_brain, c, now_ts)
            disp_title = str(c.get("display_title") or c.get("summary") or "")
            subagents.append({
                "id": str(c.get("id") or ""),
                "title": str(c.get("title") or ""),
                "display_title": disp_title,
                "summary": disp_title,
                "kind": str(c.get("kind") or ("subagent" if c.get("parent_id") else "root")),
                "agent_name": str(c.get("agent_name") or ""),
                "parent_id": c.get("parent_id"), "step_count": int(c.get("step_count") or 0),
                "is_subagent": bool(c.get("parent_id")), "role": role, "status": status,
            })
    except (OSError, ValueError):
        pass
    return {"available": dag["available"] or bool(subagents), "manifest_path": str(m_path), "dag": dag, "subagents": subagents[:30], "active_count": len(subagents)}


def load_obligation_coverage(workspace_root: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """Reads `.agents/ledger/obligation_ledger.json` (REA 6.9.0 schema) and computes 4-vector coverage."""
    ws_base = Path(workspace_root) if (workspace_root is not None and str(workspace_root).strip()) else Path.cwd()
    ledger_path = ws_base / ".agents" / "ledger" / "obligation_ledger.json"
    empty: Dict[str, Any] = {
        "available": False, "ledger_path": str(ledger_path), "total_obligations": 0, "verified": 0, "partial": 0, "open": 0,
        "coverage_pct": 0.0, "vectors": {"v1_static": 0, "v2_golden": 0, "v3_runtime": 0, "v4_cleanroom": 0}, "items": [],
    }
    if not ledger_path.is_file() or ledger_path.is_symlink():
        return empty
    try:
        data = json.loads(ledger_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return empty
    if not isinstance(data, dict):
        return empty
    obligations = [o for o in (data.get("reviewed_obligations") or []) if isinstance(o, dict)]
    manifest = data.get("manifest") if isinstance(data.get("manifest"), dict) else {}
    binding_map = {str(b.get("obligation_id") or ""): b for b in (manifest.get("bindings") or []) if isinstance(b, dict)}
    verified = partial = open_cnt = v1 = v2 = v3 = v4 = 0
    items: List[Dict[str, Any]] = []
    for ob in obligations:
        ob_id = str(ob.get("obligation_id") or "")
        binding = binding_map.get(ob_id)
        verifier = binding.get("verifier") if isinstance(binding, dict) and isinstance(binding.get("verifier"), dict) else {}
        status = str(verifier.get("status") or "")
        state = "verified" if status == "pass" else ("partial" if binding is not None else "open")
        verified += 1 if state == "verified" else 0
        partial += 1 if state == "partial" else 0
        open_cnt += 1 if state == "open" else 0
        v1 += 1 if (ob.get("required_original_authority") == "static" or (isinstance(binding, dict) and binding.get("original_cases"))) else 0
        v2 += 1 if (isinstance(binding, dict) and binding.get("fixtures")) else 0
        v3 += 1 if verifier.get("authority") in ("integration", "protocol", "renderer", "packaged-process", "native-abi", "live-observation") else 0
        v4 += 1 if (ob.get("family") == "cleanroom" and state == "verified") else 0
        if len(items) < MAX_OBLIGATION_ITEMS:
            tgt = ob.get("target") if isinstance(ob.get("target"), dict) else {}
            items.append({"obligation_id": ob_id, "title": str(ob.get("title") or ob_id), "layer": str(ob.get("application_layer") or ""), "location": str(tgt.get("location") or ""), "status": state, "verifier_status": status or "missing"})
    total = len(obligations)
    return {
        "available": True, "ledger_path": str(ledger_path), "total_obligations": total, "verified": verified, "partial": partial, "open": open_cnt,
        "coverage_pct": round((verified / total) * 100.0, 1) if total > 0 else 0.0,
        "vectors": {"v1_static": v1, "v2_golden": v2, "v3_runtime": v3, "v4_cleanroom": v4}, "items": items,
    }


def load_policy_and_automations(
    workspace_root: Optional[Union[str, Path]] = None,
    plugin_root: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Parses `.agyis/policy.toml` via tomllib and enumerates `sidecars/*/sidecar.json` templates."""
    ws_base = Path(workspace_root) if (workspace_root is not None and str(workspace_root).strip()) else Path.cwd()
    policy_path = ws_base / ".agyis" / "policy.toml"
    policy_available, policy_data = False, {}
    if policy_path.is_file() and not policy_path.is_symlink():
        try:
            parsed = tomllib.loads(policy_path.read_text(encoding="utf-8"))
            if isinstance(parsed, dict):
                policy_available, policy_data = True, parsed
        except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
            pass
    scan_roots: List[Tuple[str, Path]] = [("workspace", ws_base / "sidecars")]
    if plugin_root is not None and str(plugin_root).strip():
        scan_roots.append(("plugin", Path(plugin_root) / "sidecars"))
    env_cfg = (os.environ.get("AGYIS_CONFIG_DIR") or "").strip()
    if env_cfg:
        scan_roots.append(("config", Path(env_cfg) / "sidecars"))
    elif plugin_root is None and workspace_root is None:
        scan_roots.append(("config", Path.home() / ".gemini" / "config" / "sidecars"))
    seen: set[Path] = set()
    automations: List[Dict[str, Any]] = []
    for source, sc_dir in scan_roots:
        if not sc_dir.is_dir():
            continue
        for sc_file in sorted(sc_dir.glob("*/sidecar.json")):
            try:
                if sc_file.is_symlink() or sc_file.resolve() in seen:
                    continue
                seen.add(sc_file.resolve())
                cfg = json.loads(sc_file.read_text(encoding="utf-8"))
                if isinstance(cfg, dict):
                    args = cfg.get("args") if isinstance(cfg.get("args"), list) else []
                    automations.append({"id": sc_file.parent.name, "title": str(cfg.get("display_name") or sc_file.parent.name), "schedule": str(args[0]) if args else "", "disabled": bool(cfg.get("disabled", True)), "source": source})
            except (OSError, json.JSONDecodeError):
                continue
    return {"policy_available": policy_available, "policy_path": str(policy_path), "policy": policy_data, "automations": automations[:50]}


def parse_re_artifact_file(
    file_path: Union[str, Path],
    workspace_root: Optional[Union[str, Path]] = None,
    max_bytes: int = MAX_RE_ARTIFACT_BYTES,
) -> Dict[str, Any]:
    """Safely parses a `.rekb` or `.ghidramap` file (strictly rejects `.json`, symlinks, escapes, and >512 KiB)."""
    raw_str = str(file_path or "").strip()
    raw_str = raw_str[len("file://") :] if raw_str.startswith("file://") else raw_str
    if not raw_str:
        raise ValueError("Missing RE artifact file path.")
    target = Path(raw_str)
    suffix = target.suffix.lower()
    if suffix not in _ALLOWED_ARTIFACT_EXTS:
        raise ValueError(f"Unsupported RE artifact extension {suffix!r}. Allowed: .rekb, .ghidramap")
    if target.is_symlink():
        raise ValueError(f"Refusing to read symlinked RE artifact: {target}")
    resolved = target.resolve()
    if workspace_root is not None and str(workspace_root).strip() and not resolved.is_relative_to(Path(workspace_root).resolve()):
        raise ValueError(f"RE artifact path escapes workspace root: {target}")
    if not resolved.is_file():
        raise FileNotFoundError(f"RE artifact not found: {target}")
    if resolved.stat().st_size > max_bytes:
        raise ValueError(f"RE artifact exceeds size limit ({resolved.stat().st_size} > {max_bytes} bytes).")

    text = resolved.read_text(encoding="utf-8", errors="replace")
    symbols: List[Dict[str, Any]] = []
    structs: List[Dict[str, Any]] = []
    unknowns: List[Dict[str, Any]] = []
    if suffix == ".rekb":
        data = json.loads(text)
        if not isinstance(data, dict):
            raise ValueError("Invalid .rekb file: expected JSON object.")
        symbols = [s for s in (data.get("symbols") or data.get("annotations") or []) if isinstance(s, dict)][:MAX_RE_ARTIFACT_ENTRIES]
        structs = [s for s in (data.get("structs") or []) if isinstance(s, dict)][:MAX_RE_ARTIFACT_ENTRIES]
        unknowns = [u for u in (data.get("unknowns") or []) if isinstance(u, dict)][:MAX_RE_ARTIFACT_ENTRIES]
        fmt = "rekb"
    else:
        fmt = "ghidramap"
        if text.lstrip().startswith(("{", "[")):
            parsed = json.loads(text)
            raw_list = parsed.get("symbols", []) if isinstance(parsed, dict) else (parsed if isinstance(parsed, list) else [])
            symbols = [s for s in raw_list if isinstance(s, dict)][:MAX_RE_ARTIFACT_ENTRIES]
        else:
            for ln in (line.strip() for line in text.splitlines()):
                if not ln or ln.startswith("#"):
                    continue
                parts = ln.split("\t") if "\t" in ln else ln.split(None, 2)
                if len(parts) >= 2:
                    symbols.append({"va": parts[0].strip(), "symbol_name": parts[1].strip(), "summary": parts[2].strip() if len(parts) > 2 else ""})
                    if len(symbols) >= MAX_RE_ARTIFACT_ENTRIES:
                        break
    return {"path": str(resolved), "format": fmt, "symbol_count": len(symbols), "symbols": symbols, "structs": structs, "unknowns": unknowns}


def load_cockpit_prefs(state_dir: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """Loads whitelisted Regent Cockpit UI preferences from `<state_dir>/cockpit_ui_prefs.json`."""
    prefs_path = _resolve_state_dir(state_dir) / _PREFS_FILENAME
    defaults: Dict[str, Any] = {"active_tab": "trajectory", "filter_mode": "all", "compact_cards": False, "selected_cid": ""}
    if not prefs_path.is_file() or prefs_path.is_symlink():
        return defaults
    try:
        raw = json.loads(prefs_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return defaults
        out = {**defaults, **{k: raw[k] for k in _ALLOWED_PREF_KEYS if k in raw}}
        out["active_tab"] = out["active_tab"] if out.get("active_tab") in _ALLOWED_TABS else "trajectory"
        return out
    except (OSError, json.JSONDecodeError):
        return defaults


def save_cockpit_prefs(state_dir: Optional[Union[str, Path]], prefs: Dict[str, Any]) -> Dict[str, Any]:
    """Atomically persists whitelisted Regent Cockpit UI preferences (<=8 KiB)."""
    if not isinstance(prefs, dict):
        raise ValueError("Preferences must be a dict.")
    current = load_cockpit_prefs(state_dir)
    for key in _ALLOWED_PREF_KEYS:
        if key not in prefs:
            continue
        val = prefs[key]
        if key == "active_tab":
            if str(val) not in _ALLOWED_TABS:
                raise ValueError(f"Invalid active_tab: {val!r}")
            current[key] = str(val)
        elif key == "compact_cards":
            current[key] = bool(val)
        else:
            current[key] = str(val)[:256]
    if len(json.dumps(current, ensure_ascii=False).encode("utf-8")) > MAX_PREFS_BYTES:
        raise ValueError(f"Cockpit preferences exceed {MAX_PREFS_BYTES} bytes.")
    atomic_write_json(_resolve_state_dir(state_dir) / _PREFS_FILENAME, current, indent=2, trailing_newline=True, reject_symlink=True)
    return current


__all__ = [
    "MAX_PREFS_BYTES", "MAX_RE_ARTIFACT_BYTES", "load_cockpit_prefs", "load_fleet_and_dag_snapshot",
    "load_mcp_pruning_telemetry", "load_obligation_coverage", "load_policy_and_automations",
    "load_re_overlay_snapshot", "mutate_re_overlay", "parse_re_artifact_file", "save_cockpit_prefs",
]

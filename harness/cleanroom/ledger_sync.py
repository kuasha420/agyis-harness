# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Declarative cleanroom ledger promotion (`agyis verify --sync`).

Scans declarative specs in ``docs/specs/**``, optional golden fixtures, and
optional resolved ``dirtyroom.db`` unknowns; enforces pre-write cleanroom leak
gates; and emits a REA 6.9.0 strictObject ``obligation_ledger.json``.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import sqlite3
import tempfile
from typing import Any, Dict, List, Optional, Set, Tuple

from harness import __version__
from harness.cleanroom.obligation import validate_obligation_ledger
from harness.utils.sqlite import open_readonly_sqlite
from harness.utils.state import atomic_write_json

_CODE_EXTS = frozenset({".py", ".ts", ".js", ".rs", ".go", ".sh", ".c", ".cpp"})

_CLEANROOM_LEAK_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("dirtyroom_path", re.compile(r"(?:^|[\s\"'/(])\.?dirtyroom(?:/|\\|\b)", re.IGNORECASE)),
    ("abs_home_path", re.compile(r"(?:/home/[A-Za-z0-9_.-]+/|/Users/[A-Za-z0-9_.-]+/|[A-Za-z]:\\Users\\)")),
    ("binary_ext_ref", re.compile(r"\b[A-Za-z0-9_.-]+\.(?:exe|dll|pdb|dmp|gpr)\b", re.IGNORECASE)),
)

_SCRUB_DIRTYROOM_RE = re.compile(r"\.?dirtyroom(?:[/\\][^\s\"',;)]*)?", re.IGNORECASE)
_SCRUB_HOME_RE = re.compile(r"(?:/home/[A-Za-z0-9_.-]+/|/Users/[A-Za-z0-9_.-]+/|[A-Za-z]:\\Users\\[^\s\"',;)]*)")
_SCRUB_BINARY_EXT_RE = re.compile(r"\b[A-Za-z0-9_.-]+\.(?:exe|dll|pdb|dmp|gpr)\b", re.IGNORECASE)
_SCRUB_RAW_VA_RE = re.compile(r"\b0x[0-9a-fA-F]{4,}\b")

_OBLIGATION_ID_LINE_RE = re.compile(
    r"^\s*(?:[-*]\s*)?obligation_id\s*:\s*([A-Za-z][A-Za-z0-9._:/-]*)\s*$",
    re.MULTILINE | re.IGNORECASE,
)
_HEADING_RE = re.compile(r"^\s*#\s+(.+?)\s*$", re.MULTILINE)
_SANITIZE_ID_RE = re.compile(r"[^A-Za-z0-9._:/-]+")

_FORMAT_BY_SUFFIX: Dict[str, str] = {
    ".md": "markdown", ".markdown": "markdown", ".json": "json", ".yaml": "yaml", ".yml": "yaml",
    ".toml": "toml", ".txt": "text", ".rst": "rst", ".csv": "csv", ".xml": "xml",
}


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_text(text: str) -> str:
    return _sha256_bytes(text.encode("utf-8"))


def _format_for_path(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in _FORMAT_BY_SUFFIX:
        return _FORMAT_BY_SUFFIX[suffix]
    return suffix.lstrip(".") or "text"


def _sanitize_slug(raw: str, prefix: str = "spec") -> str:
    cleaned = _SANITIZE_ID_RE.sub("_", raw).strip("._:/-")
    if not cleaned:
        cleaned = "item"
    if not cleaned[0].isalpha():
        cleaned = f"{prefix}.{cleaned}"
    return cleaned


def _scrub_cleanroom_text(text: Optional[str], default: str) -> str:
    if not text:
        return default
    cleaned = _SCRUB_DIRTYROOM_RE.sub("cleanroom-ref", text)
    cleaned = _SCRUB_HOME_RE.sub("<home>/", cleaned)
    cleaned = _SCRUB_BINARY_EXT_RE.sub("cleanroom-subject", cleaned)
    cleaned = _SCRUB_RAW_VA_RE.sub("<addr>", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned or default


def _scan_text_for_leaks(text: str, source_label: str) -> List[Dict[str, str]]:
    violations: List[Dict[str, str]] = []
    for rule_name, pattern in _CLEANROOM_LEAK_PATTERNS:
        match = pattern.search(text)
        if match:
            violations.append({"rule": rule_name, "source": source_label, "match": match.group(0).strip()})
    return violations


def _collect_specs(workspace: Path) -> Tuple[List[Dict[str, Any]], List[Dict[str, str]], Optional[str]]:
    specs_dir = workspace / "docs" / "specs"
    if not specs_dir.is_dir():
        return [], [], "Missing docs/specs/ directory."

    all_files = sorted(p for p in specs_dir.rglob("*") if p.is_file())
    if not all_files:
        return [], [], "No declarative spec files found in docs/specs/."

    code_files = [p.relative_to(workspace).as_posix() for p in all_files if p.suffix.lower() in _CODE_EXTS]
    if code_files:
        return (
            [],
            [{"rule": "code_file_in_specs", "source": rel, "match": Path(rel).suffix} for rel in code_files],
            f"Executable code files detected inside docs/specs/: {code_files}",
        )

    specs: List[Dict[str, Any]] = []
    violations: List[Dict[str, str]] = []
    for path in all_files:
        rel_path = path.relative_to(workspace).as_posix()
        raw_bytes = path.read_bytes()
        text = raw_bytes.decode("utf-8", errors="replace")
        violations.extend(_scan_text_for_leaks(rel_path, rel_path))
        violations.extend(_scan_text_for_leaks(text, rel_path))
        digest = _sha256_bytes(raw_bytes)
        specs.append({
            "rel_path": rel_path, "name": path.stem, "format": _format_for_path(path),
            "sha256": digest, "text": text, "evidence_id": f"ev_{_sha256_text(f'spec:{rel_path}:{digest}')}",
        })

    return specs, violations, None


def _collect_fixtures(workspace: Path, fixtures_dir: Optional[Path]) -> List[Dict[str, Any]]:
    target_dir = fixtures_dir.resolve() if fixtures_dir is not None else (workspace / "tests" / "fixtures")
    if not target_dir.is_dir():
        return []

    fixtures: List[Dict[str, Any]] = []
    for path in sorted(p for p in target_dir.rglob("*") if p.is_file()):
        try:
            rel_path = path.relative_to(workspace).as_posix()
        except ValueError:
            rel_path = f"fixtures/{path.relative_to(target_dir).as_posix()}"
        raw_bytes = path.read_bytes()
        digest = _sha256_bytes(raw_bytes)
        fixtures.append({
            "rel_path": rel_path, "name": path.stem, "format": _format_for_path(path),
            "sha256": digest, "evidence_id": f"ev_{_sha256_text(f'fixture:{rel_path}:{digest}')}",
        })
    return fixtures


def _load_resolved_overlay_unknowns(workspace: Path, verifier_ev_id: str) -> List[Dict[str, Any]]:
    db_path = workspace / ".dirtyroom" / "symbols" / "dirtyroom.db"
    if not db_path.is_file():
        return []

    entries: List[Dict[str, Any]] = []
    seen_ids: Set[str] = set()
    try:
        conn = open_readonly_sqlite(db_path, timeout=0.5, row_factory=True)
    except (sqlite3.Error, OSError):
        return []

    try:
        cols_info = conn.execute("PRAGMA table_info(unknowns)").fetchall()
        cols = {str(r[1]) for r in cols_info}
        if not cols or "status" not in cols or "question" not in cols:
            return []
        id_expr = "id" if "id" in cols else "rowid"
        res_expr = "resolution" if "resolution" in cols else "NULL"
        rows = conn.execute(
            f"SELECT {id_expr} AS unk_key, question, {res_expr} AS resolution "
            "FROM unknowns WHERE status = 'resolved' ORDER BY unk_key ASC"
        ).fetchall()
    except sqlite3.Error:
        return []
    finally:
        conn.close()

    for row in rows:
        raw_key = str(row["unk_key"] if row["unk_key"] is not None else len(entries))
        question = _scrub_cleanroom_text(str(row["question"] or ""), "Resolved cleanroom analysis question.")
        rationale = _scrub_cleanroom_text(str(row["resolution"] or ""), "Resolved in cleanroom analysis overlay.")
        unk_id = f"unk_{_sha256_text(f'{raw_key}:{question}')}"
        if unk_id in seen_ids:
            continue
        seen_ids.add(unk_id)
        rev_payload = json.dumps(
            {"unknown_id": unk_id, "revision": 1, "question": question, "resolution": rationale},
            sort_keys=True,
        )
        entries.append({
            "unknown_id": unk_id, "revision": 1, "previous_revision_digest": None,
            "revision_digest": _sha256_text(rev_payload), "scope_digest": None,
            "question": question, "domain": "cleanroom", "severity": "medium", "status": "resolved",
            "supporting_evidence_ids": [verifier_ev_id], "contradicting_evidence_ids": [],
            "mutation_evidence_ids": [verifier_ev_id],
            "resolution": {"disposition": "verified", "rationale": rationale, "evidence_ids": [verifier_ev_id]},
        })
    return entries


def _build_evidence_record(
    item: Dict[str, Any],
    provider: Dict[str, Any],
    *,
    predicate_type: str,
    operation: str,
    authority: str,
) -> Dict[str, Any]:
    return {
        "evidence_id": item["evidence_id"],
        "provider": dict(provider),
        "subject": {
            "name": item["name"],
            "digest": {"sha256": item["sha256"]},
            "format": item["format"],
            "local_path": item["rel_path"],
            "architecture": None,
        },
        "predicate_type": predicate_type,
        "operation": operation,
        "confidence": "observed",
        "authority": authority,
    }


def _derive_obligation_meta(spec: Dict[str, Any], used_ob_ids: Set[str]) -> Tuple[str, str, str]:
    text = spec["text"]
    ob_match = _OBLIGATION_ID_LINE_RE.search(text)
    if ob_match and ob_match.group(1) not in used_ob_ids:
        ob_id = ob_match.group(1)
    else:
        base_id = f"spec.{_sanitize_slug(spec['name'])}"
        ob_id = base_id
        if ob_id in used_ob_ids:
            ob_id = f"{base_id}.{spec['sha256'][:8]}"
    used_ob_ids.add(ob_id)

    heading_match = _HEADING_RE.search(text)
    title = heading_match.group(1).strip() if heading_match else spec["name"].replace("_", " ").replace("-", " ").strip()
    if not title:
        title = ob_id

    rel_lower = spec["rel_path"].lower()
    layer = "protocol" if any(tok in rel_lower for tok in ("protocol", "wire", "packet")) else "application"
    return ob_id, title, layer


def _match_fixtures_for_spec(
    spec: Dict[str, Any],
    fixtures: List[Dict[str, Any]],
    slug: str,
) -> List[Dict[str, Any]]:
    spec_stem = spec["name"].lower()
    matched = [
        fx for fx in fixtures
        if spec_stem and (spec_stem in fx["name"].lower() or fx["name"].lower() in spec_stem)
    ]
    if not matched:
        return [{"fixture_id": f"fix.{slug}", "case_kind": "positive", "authority": "unit", "evidence_ids": [spec["evidence_id"]]}]
    out: List[Dict[str, Any]] = []
    seen_fix_ids: Set[str] = set()
    for fx in matched:
        fix_id = f"fix.{_sanitize_slug(fx['name'], prefix='fx')}"
        if fix_id in seen_fix_ids:
            fix_id = f"{fix_id}.{fx['sha256'][:8]}"
        seen_fix_ids.add(fix_id)
        out.append({"fixture_id": fix_id, "case_kind": "positive", "authority": "unit", "evidence_ids": [fx["evidence_id"]]})
    return out


def _build_ledger_payload(
    specs: List[Dict[str, Any]],
    fixtures: List[Dict[str, Any]],
    unknowns: List[Dict[str, Any]],
    verifier_ev_id: str,
    provider: Dict[str, Any],
) -> Dict[str, Any]:
    artifacts = [
        {"digest": {"sha256": item["sha256"]}, "format": item["format"], "architecture": None}
        for item in (*specs, *fixtures)
    ]
    records = [
        _build_evidence_record(
            sp, provider, predicate_type="cleanroom-specification", operation="spec-sync", authority="shipped-artifact"
        )
        for sp in specs
    ]
    records.extend(
        _build_evidence_record(
            fx, provider, predicate_type="golden-fixture", operation="fixture-sync", authority="controlled-replay"
        )
        for fx in fixtures
    )
    records.append({
        "evidence_id": verifier_ev_id, "provider": dict(provider), "subject": None,
        "predicate_type": "cleanroom-verification", "operation": "agyis-verify-sync",
        "confidence": "derived", "authority": "controlled-replay",
    })

    reviewed_obligations: List[Dict[str, Any]] = []
    bindings: List[Dict[str, Any]] = []
    used_ob_ids: Set[str] = set()

    for sp in specs:
        ob_id, title, layer = _derive_obligation_meta(sp, used_ob_ids)
        slug = _sanitize_slug(ob_id, prefix="spec")
        reviewed_obligations.append({
            "obligation_id": ob_id, "obligation_version": 1, "title": title,
            "application_layer": layer, "family": "cleanroom",
            "target": {"artifact_sha256": sp["sha256"], "application_node_id": None, "semantic_node_id": None, "location": sp["rel_path"]},
            "required": True, "required_case_kinds": ["positive"],
            "required_original_authority": "static", "required_fixture_authority": "unit", "required_verifier_authority": "unit",
            "requires_parser_type": False, "dependency_obligation_ids": [], "residual_unknown_ids": [],
            "unavailable_authority": [], "required_next_evidence": [], "disposition": "active",
            "review_evidence_ids": [sp["evidence_id"]],
        })
        bindings.append({
            "obligation_id": ob_id,
            "owner": {"module_path": sp["rel_path"], "symbol": slug, "owner_sha256": sp["sha256"]},
            "parser_type": None,
            "original_cases": [{"kind": "positive", "evidence_id": sp["evidence_id"], "location": sp["rel_path"]}],
            "fixtures": _match_fixtures_for_spec(sp, fixtures, slug),
            "verifier": {
                "verifier_id": f"ver.{slug}", "claim_id": f"claim.{slug}", "command": "agyis verify --spec",
                "authority": "unit", "status": "pass", "result_evidence_id": verifier_ev_id,
                "enumerated_obligation_ids": [ob_id],
                "nondeterminism": {"mode": "total-order", "specification": "deterministic-spec-sync"},
            },
        })

    return {
        "evidence_bundle": {
            "artifacts": artifacts, "captures": [], "environments": [],
            "providers": [dict(provider)], "records": records, "scenarios": [], "unknowns": unknowns,
        },
        "manifest": {"bindings": bindings, "contradictions": []},
        "reviewed_obligations": reviewed_obligations,
    }


def _failure_result(
    workspace: Path,
    target_out: Path,
    dry_run: bool,
    reason: str,
    *,
    violations: Optional[List[Dict[str, str]]] = None,
    errors: Optional[List[str]] = None,
) -> Dict[str, Any]:
    return {
        "success": False,
        "status": "failed",
        "workspace": str(workspace),
        "out_path": str(target_out),
        "dry_run": dry_run,
        "written": False,
        "reason": reason,
        "violations": violations or [],
        "errors": errors or [],
    }


def sync_obligation_ledger(
    workspace: Path,
    *,
    fixtures_dir: Optional[Path] = None,
    out_path: Optional[Path] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """
    Promotes declarative cleanroom specs, optional golden fixtures, and resolved
    overlay unknowns into a validated REA 6.9.0 strictObject obligation ledger.
    """
    ws = Path(workspace).resolve()
    target_out = Path(out_path).resolve() if out_path is not None else (ws / ".agents" / "ledger" / "obligation_ledger.json")

    specs, spec_violations, spec_err = _collect_specs(ws)
    if spec_err:
        return _failure_result(ws, target_out, dry_run, spec_err, violations=spec_violations)
    if spec_violations:
        return _failure_result(
            ws,
            target_out,
            dry_run,
            f"Cleanroom leak gate rejected docs/specs/ ({len(spec_violations)} violation(s)).",
            violations=spec_violations,
        )

    fixtures = _collect_fixtures(ws, fixtures_dir)
    combined_digest = ":".join(sp["sha256"] for sp in specs)
    verifier_ev_id = f"ev_{_sha256_text(f'verifier:{combined_digest}')}"
    provider: Dict[str, Any] = {
        "id": "agyis-cleanroom-sync",
        "name": "agyis-ledger-sync",
        "version": __version__,
    }
    unknowns = _load_resolved_overlay_unknowns(ws, verifier_ev_id)
    ledger = _build_ledger_payload(specs, fixtures, unknowns, verifier_ev_id, provider)

    serialized = json.dumps(ledger, indent=2) + "\n"
    json_violations = _scan_text_for_leaks(serialized, target_out.name)
    if json_violations:
        return _failure_result(
            ws,
            target_out,
            dry_run,
            f"Cleanroom leak gate rejected serialized ledger ({len(json_violations)} violation(s)).",
            violations=json_violations,
        )

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_ledger = Path(tmp_dir) / "obligation_ledger.json"
        tmp_ledger.write_text(serialized, encoding="utf-8")
        is_valid, val_errors = validate_obligation_ledger(tmp_ledger)

    if not is_valid:
        return _failure_result(
            ws,
            target_out,
            dry_run,
            "Synthesized ledger failed REA 6.9.0 strictObject validation.",
            errors=val_errors,
        )

    if not dry_run:
        atomic_write_json(target_out, ledger, indent=2, trailing_newline=True)

    return {
        "success": True,
        "status": "dry_run" if dry_run else "synced",
        "workspace": str(ws),
        "out_path": str(target_out),
        "dry_run": dry_run,
        "written": not dry_run,
        "specs_count": len(specs),
        "fixtures_count": len(fixtures),
        "resolved_unknowns_count": len(unknowns),
        "obligations_count": len(ledger["reviewed_obligations"]),
        "records_count": len(ledger["evidence_bundle"]["records"]),
        "violations": [],
        "errors": [],
    }

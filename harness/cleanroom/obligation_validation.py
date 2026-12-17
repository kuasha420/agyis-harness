# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Binding and strictObject validation helpers for Cleanroom Obligation Ledgers (REA 6.9.0).
Leaf module imported by ``harness.cleanroom.obligation``.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Set

_SHA256_RE = re.compile(r"^[a-f0-9]{64}$")
_EVIDENCE_ID_RE = re.compile(r"^ev_[a-f0-9]{64}$")
_STABLE_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9._:/-]*$")

_VALID_CASE_KINDS = frozenset({"positive", "negative", "malformed", "cancellation", "teardown"})
_VALID_PROOF_AUTHORITIES = frozenset({
    "unit", "integration", "protocol", "renderer", "packaged-process", "native-abi", "live-observation", "external",
})
_VALID_VERIFIER_STATUSES = frozenset({"pass", "fail", "unknown", "unsupported", "skipped"})
_VALID_NONDETERMINISM_MODES = frozenset({"total-order", "partial-order", "finite-traces"})
_BINDING_KEYS = frozenset({"obligation_id", "owner", "parser_type", "original_cases", "fixtures", "verifier"})


def is_non_empty_text(val: Any) -> bool:
    """Returns True if val is a non-empty string without NUL bytes."""
    return isinstance(val, str) and bool(val.strip()) and "\x00" not in val


def validate_strict_keys(
    obj: Dict[str, Any],
    expected_keys: Set[str] | frozenset[str],
    label: str,
    errors: List[str],
) -> bool:
    """Validates exact strictObject key membership and appends errors for missing/extra keys."""
    keys = set(obj.keys())
    missing = sorted(expected_keys - keys)
    extra = sorted(keys - expected_keys)
    if missing:
        errors.append(f"{label} is missing required keys: {', '.join(missing)}.")
    if extra:
        errors.append(f"{label} contains unrecognized strictObject keys: {', '.join(extra)}.")
    return not missing and not extra


def _validate_binding_id(
    binding: Dict[str, Any],
    label: str,
    reviewed_by_id: Dict[str, Dict[str, Any]],
    bound_ids: Set[str],
    errors: List[str],
) -> Any:
    ob_id = binding.get("obligation_id")
    if not isinstance(ob_id, str) or not _STABLE_ID_RE.match(ob_id):
        errors.append(f"{label}.obligation_id must be a valid stable identifier.")
    elif ob_id in bound_ids:
        errors.append(f"Duplicate manifest binding for obligation '{ob_id}'.")
    else:
        bound_ids.add(ob_id)
        if reviewed_by_id and ob_id not in reviewed_by_id:
            errors.append(f"{label}.obligation_id '{ob_id}' is not present in reviewed_obligations.")
    return ob_id


def _validate_binding_owner(owner: Any, label: str, errors: List[str]) -> None:
    if not isinstance(owner, dict):
        errors.append(f"{label}.owner must be an object.")
        return
    validate_strict_keys(owner, {"module_path", "symbol", "owner_sha256"}, f"{label}.owner", errors)
    if not is_non_empty_text(owner.get("module_path")):
        errors.append(f"{label}.owner.module_path must be a non-empty string.")
    if not is_non_empty_text(owner.get("symbol")):
        errors.append(f"{label}.owner.symbol must be a non-empty string.")
    if not isinstance(owner.get("owner_sha256"), str) or not _SHA256_RE.match(owner["owner_sha256"]):
        errors.append(f"{label}.owner.owner_sha256 must be a valid 64-hex SHA-256 digest.")


def _validate_binding_parser_type(parser_type: Any, label: str, errors: List[str]) -> None:
    if parser_type is None:
        return
    if not isinstance(parser_type, dict):
        errors.append(f"{label}.parser_type must be null or an object.")
        return
    validate_strict_keys(parser_type, {"parser", "schema", "domain_type"}, f"{label}.parser_type", errors)
    for pf in ("parser", "schema", "domain_type"):
        if not is_non_empty_text(parser_type.get(pf)):
            errors.append(f"{label}.parser_type.{pf} must be a non-empty string.")


def _validate_binding_original_cases(
    orig_cases: Any,
    label: str,
    retained_ids: Set[str],
    errors: List[str],
) -> None:
    if not isinstance(orig_cases, list):
        errors.append(f"{label}.original_cases must be a list.")
        return
    for c_idx, case in enumerate(orig_cases):
        c_lbl = f"{label}.original_cases[{c_idx}]"
        if not isinstance(case, dict):
            errors.append(f"{c_lbl} must be an object.")
            continue
        validate_strict_keys(case, {"kind", "evidence_id", "location"}, c_lbl, errors)
        if case.get("kind") not in _VALID_CASE_KINDS:
            errors.append(f"{c_lbl}.kind must be one of {sorted(_VALID_CASE_KINDS)}.")
        ev_id = case.get("evidence_id")
        if not isinstance(ev_id, str) or not _EVIDENCE_ID_RE.match(ev_id) or ev_id not in retained_ids:
            errors.append(f"{c_lbl}.evidence_id '{ev_id}' must reference a retained record.")
        if not is_non_empty_text(case.get("location")):
            errors.append(f"{c_lbl}.location must be a non-empty string.")


def _validate_binding_fixtures(
    fixtures: Any,
    label: str,
    retained_ids: Set[str],
    errors: List[str],
) -> Set[str]:
    fixture_case_kinds: Set[str] = set()
    if not isinstance(fixtures, list):
        errors.append(f"{label}.fixtures must be a list.")
        return fixture_case_kinds
    for f_idx, fix in enumerate(fixtures):
        f_lbl = f"{label}.fixtures[{f_idx}]"
        if not isinstance(fix, dict):
            errors.append(f"{f_lbl} must be an object.")
            continue
        validate_strict_keys(fix, {"fixture_id", "case_kind", "authority", "evidence_ids"}, f_lbl, errors)
        if not isinstance(fix.get("fixture_id"), str) or not _STABLE_ID_RE.match(fix["fixture_id"]):
            errors.append(f"{f_lbl}.fixture_id must be a valid stable identifier.")
        ck = fix.get("case_kind")
        if ck not in _VALID_CASE_KINDS:
            errors.append(f"{f_lbl}.case_kind must be one of {sorted(_VALID_CASE_KINDS)}.")
        else:
            fixture_case_kinds.add(ck)
        if fix.get("authority") not in _VALID_PROOF_AUTHORITIES:
            errors.append(f"{f_lbl}.authority must be one of {sorted(_VALID_PROOF_AUTHORITIES)}.")
        ev_ids = fix.get("evidence_ids")
        if not isinstance(ev_ids, list) or len(ev_ids) == 0:
            errors.append(f"{f_lbl}.evidence_ids must be a non-empty list.")
        else:
            for ev_id in ev_ids:
                if not isinstance(ev_id, str) or not _EVIDENCE_ID_RE.match(ev_id) or ev_id not in retained_ids:
                    errors.append(f"{f_lbl}.evidence_ids references missing retained evidence '{ev_id}'.")
    return fixture_case_kinds


def _validate_binding_verifier(
    verifier: Any,
    label: str,
    ob_id: Any,
    retained_ids: Set[str],
    errors: List[str],
) -> None:
    if verifier is None:
        return
    v_lbl = f"{label}.verifier"
    if not isinstance(verifier, dict):
        errors.append(f"{v_lbl} must be null or an object.")
        return
    validate_strict_keys(
        verifier,
        {
            "verifier_id", "claim_id", "command", "authority",
            "status", "result_evidence_id", "enumerated_obligation_ids", "nondeterminism",
        },
        v_lbl,
        errors,
    )
    for id_f in ("verifier_id", "claim_id"):
        if not isinstance(verifier.get(id_f), str) or not _STABLE_ID_RE.match(verifier[id_f]):
            errors.append(f"{v_lbl}.{id_f} must be a valid stable identifier.")
    if not is_non_empty_text(verifier.get("command")):
        errors.append(f"{v_lbl}.command must be a non-empty string.")
    if verifier.get("authority") not in _VALID_PROOF_AUTHORITIES:
        errors.append(f"{v_lbl}.authority must be one of {sorted(_VALID_PROOF_AUTHORITIES)}.")
    if verifier.get("status") not in _VALID_VERIFIER_STATUSES:
        errors.append(f"{v_lbl}.status must be one of {sorted(_VALID_VERIFIER_STATUSES)}.")
    res_ev = verifier.get("result_evidence_id")
    if not isinstance(res_ev, str) or not _EVIDENCE_ID_RE.match(res_ev) or res_ev not in retained_ids:
        errors.append(f"{v_lbl}.result_evidence_id '{res_ev}' must reference a retained record.")
    enum_ids = verifier.get("enumerated_obligation_ids")
    if not isinstance(enum_ids, list) or len(enum_ids) == 0 or any(not isinstance(e, str) or not _STABLE_ID_RE.match(e) for e in enum_ids):
        errors.append(f"{v_lbl}.enumerated_obligation_ids must be a non-empty list of stable IDs.")
    elif isinstance(ob_id, str) and ob_id not in enum_ids:
        errors.append(f"{v_lbl} does not enumerate obligation '{ob_id}'.")
    nd = verifier.get("nondeterminism")
    if not isinstance(nd, dict):
        errors.append(f"{v_lbl}.nondeterminism must be an object.")
        return
    validate_strict_keys(nd, {"mode", "specification"}, f"{v_lbl}.nondeterminism", errors)
    if nd.get("mode") not in _VALID_NONDETERMINISM_MODES:
        errors.append(f"{v_lbl}.nondeterminism.mode must be one of {sorted(_VALID_NONDETERMINISM_MODES)}.")
    if not is_non_empty_text(nd.get("specification")):
        errors.append(f"{v_lbl}.nondeterminism.specification must be a non-empty string.")


def _validate_active_obligation_binding(
    ob: Dict[str, Any],
    ob_id: str,
    parser_type: Any,
    fixture_case_kinds: Set[str],
    verifier: Any,
    errors: List[str],
) -> None:
    if ob.get("requires_parser_type") and parser_type is None:
        errors.append(f"Active obligation '{ob_id}' requires parser_type binding.")
    req_kinds = ob.get("required_case_kinds")
    if isinstance(req_kinds, list):
        missing_kinds = [k for k in req_kinds if k not in fixture_case_kinds]
        if missing_kinds:
            errors.append(f"Active obligation '{ob_id}' is missing required fixture case kind(s): {', '.join(missing_kinds)}.")
    if verifier is None:
        errors.append(f"Active obligation '{ob_id}' is missing a verifier binding.")
    elif isinstance(verifier, dict) and verifier.get("status") != "pass":
        errors.append(f"Active obligation '{ob_id}' verifier status is '{verifier.get('status')}', expected 'pass'.")


def validate_binding_item(
    binding: Any,
    idx: int,
    retained_ids: Set[str],
    reviewed_by_id: Dict[str, Dict[str, Any]],
    bound_ids: Set[str],
    errors: List[str],
) -> None:
    """Validates a single manifest.bindings[] strictObject entry."""
    label = f"manifest.bindings[{idx}]"
    if not isinstance(binding, dict):
        errors.append(f"{label} must be an object.")
        return
    validate_strict_keys(binding, _BINDING_KEYS, label, errors)

    ob_id = _validate_binding_id(binding, label, reviewed_by_id, bound_ids, errors)
    _validate_binding_owner(binding.get("owner"), label, errors)

    parser_type = binding.get("parser_type")
    _validate_binding_parser_type(parser_type, label, errors)
    _validate_binding_original_cases(binding.get("original_cases"), label, retained_ids, errors)
    fixture_case_kinds = _validate_binding_fixtures(binding.get("fixtures"), label, retained_ids, errors)

    verifier = binding.get("verifier")
    _validate_binding_verifier(verifier, label, ob_id, retained_ids, errors)

    ob = reviewed_by_id.get(ob_id) if isinstance(ob_id, str) else None
    if ob and ob.get("disposition") == "active" and ob.get("required") is True:
        _validate_active_obligation_binding(ob, ob_id, parser_type, fixture_case_kinds, verifier, errors)

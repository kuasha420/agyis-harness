# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic unit tests for harness.cleanroom.obligation_validation.
"""

from __future__ import annotations

import unittest

from harness.cleanroom.obligation_validation import (
    _validate_binding_id,
    _validate_binding_owner,
    is_non_empty_text,
    validate_strict_keys,
)

import pytest

pytestmark = pytest.mark.unit


class TestObligationValidation(unittest.TestCase):
    def test_is_non_empty_text(self) -> None:
        self.assertIs(is_non_empty_text("abc"), True)
        self.assertIs(is_non_empty_text("  hello  "), True)
        self.assertIs(is_non_empty_text(""), False)
        self.assertIs(is_non_empty_text("   "), False)
        self.assertIs(is_non_empty_text("a\x00b"), False)
        self.assertIs(is_non_empty_text("\x00"), False)
        self.assertIs(is_non_empty_text(123), False)
        self.assertIs(is_non_empty_text(None), False)

    def test_validate_strict_keys(self) -> None:
        errors: list[str] = []
        ok = validate_strict_keys({"a": 1, "b": 2}, {"a", "b"}, "obj", errors)
        self.assertIs(ok, True)
        self.assertEqual(errors, [])

        missing_errs: list[str] = []
        ok_missing = validate_strict_keys({"a": 1}, {"a", "b"}, "obj", missing_errs)
        self.assertIs(ok_missing, False)
        self.assertEqual(len(missing_errs), 1)
        self.assertIn("missing required keys: b", missing_errs[0])

        extra_errs: list[str] = []
        ok_extra = validate_strict_keys({"a": 1, "b": 2, "c": 3}, {"a", "b"}, "obj", extra_errs)
        self.assertIs(ok_extra, False)
        self.assertEqual(len(extra_errs), 1)
        self.assertIn("unrecognized strictObject keys: c", extra_errs[0])

        both_errs: list[str] = []
        ok_both = validate_strict_keys({"a": 1, "c": 3}, {"a", "b"}, "obj", both_errs)
        self.assertIs(ok_both, False)
        self.assertEqual(len(both_errs), 2)
        self.assertIn("missing required keys: b", both_errs[0])
        self.assertIn("unrecognized strictObject keys: c", both_errs[1])

        empty_errs: list[str] = []
        self.assertIs(validate_strict_keys({}, set(), "empty", empty_errs), True)
        self.assertEqual(empty_errs, [])

    def test_validate_binding_id(self) -> None:
        reviewed = {"ob.alpha": {"id": "ob.alpha"}, "ob.beta": {"id": "ob.beta"}}
        bound: set[str] = set()
        errors: list[str] = []

        ret = _validate_binding_id({"obligation_id": "ob.alpha"}, "b[0]", reviewed, bound, errors)
        self.assertEqual(ret, "ob.alpha")
        self.assertEqual(errors, [])
        self.assertIn("ob.alpha", bound)

        # Duplicate binding
        _validate_binding_id({"obligation_id": "ob.alpha"}, "b[1]", reviewed, bound, errors)
        self.assertEqual(len(errors), 1)
        self.assertIn("Duplicate manifest binding", errors[0])

        # Non-string / invalid stable identifier
        bad_errs: list[str] = []
        _validate_binding_id({"obligation_id": 123}, "b[2]", reviewed, set(), bad_errs)
        _validate_binding_id({"obligation_id": "1invalid"}, "b[3]", reviewed, set(), bad_errs)
        _validate_binding_id({"obligation_id": ""}, "b[4]", reviewed, set(), bad_errs)
        self.assertEqual(len(bad_errs), 3)
        for msg in bad_errs:
            self.assertIn("must be a valid stable identifier", msg)

        # Valid syntax but missing from reviewed_obligations
        unreviewed_errs: list[str] = []
        _validate_binding_id({"obligation_id": "ob.gamma"}, "b[5]", reviewed, set(), unreviewed_errs)
        self.assertEqual(len(unreviewed_errs), 1)
        self.assertIn("not present in reviewed_obligations", unreviewed_errs[0])

    def test_validate_binding_owner(self) -> None:
        non_dict_errs: list[str] = []
        ret_bad = _validate_binding_owner("not-a-dict", "b[0]", non_dict_errs)
        self.assertIsNone(ret_bad)
        self.assertEqual(non_dict_errs, ["b[0].owner must be an object."])

        valid_owner = {
            "module_path": "harness/foo.py",
            "symbol": "bar",
            "owner_sha256": "a" * 64,
        }
        ok_errs: list[str] = []
        ret_ok = _validate_binding_owner(valid_owner, "b[0]", ok_errs)
        self.assertIsNone(ret_ok)
        self.assertEqual(ok_errs, [])

        bad_fields_errs: list[str] = []
        _validate_binding_owner(
            {"module_path": "", "symbol": " ", "owner_sha256": "not-hex"},
            "b[1]",
            bad_fields_errs,
        )
        self.assertEqual(len(bad_fields_errs), 3)


if __name__ == "__main__":
    unittest.main()

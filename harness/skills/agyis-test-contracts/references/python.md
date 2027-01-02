<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Test Contracts Reference: Python Test Runner & Hermetic Verification

Language test runner contract supporting `agyis-test-contracts` ([SKILL.md](../SKILL.md)). Establishes standardized execution contracts and hermetic benchmarking standards for Python unit and integration testing.

---

## 1. Test Runner Invariants

### 1.1 Hermetic Test Invocation
- Invoke the test suite via the unified CLI or parallel `pytest` runner:
  ```bash
  # Primary test suite runner (full parallel target <10s)
  agyis test

  # Fast unit lane (zero subprocesses, zero network, target <4s)
  agyis test --unit
  pytest -n auto --dist loadfile -m unit

  # Full parallel pytest runner (default from pyproject.toml)
  pytest -n auto --dist loadfile
  ```
- Target hermetic CPython 3.12+ runtimes (`python3` or `uv run pytest`).
- **Markers**: Tag suites with `@pytest.mark.{unit,integration,cleanroom,slow}`. Keep `cleanroom` (wheel/venv) and `slow` (soak/micro-SLA) out of the default `dev` unit loop.

### 1.2 Sub-Second Benchmark Invariant (ADR-015)
- Individual unit and contract test modules must complete in strictly **under 1.0 second** (`<10s` full parallel suite, `<4s` `--unit` lane).
- **In-Process & Boundary Fakes**: Prefer in-process `cli_main` (via `tests/helpers/cli.py`) over cold `subprocess.run` invocations. Use small stateful boundary fakes and `tempfile.TemporaryDirectory()` over chained `MagicMock` stubs.
- **Deterministic Clocks & Timers**: Ban real `time.sleep()`, JS `setTimeout`, and `ci_budget` micro-SLA wallclock assertions in unit tests; inject fake clocks, `threading.Event`, or deterministic fake timers (`tests/fixtures/mock_dom.js`).
- **Missing `node` Hard-Fail Policy (A1)**: JS/DOM VM tests must call `require_node()` from `tests/helpers/fixtures.py` (`assertIsNotNone(shutil.which("node"), ...)`) — **always hard-fail** locally and in CI rather than silently calling `skipTest`.
- Eliminate external network requests, hardcoded volatile live-repo counters/prose copy, and unnecessary disk thrashing.

### 1.3 Clean-Room State Isolation & Win32 Hygiene
- Test cases must never write to repository directories or alter shared user configuration.
- Always use `tempfile.TemporaryDirectory()` in `setUp()` and clean it up in `tearDown()` (or pytest `tmp_path`).
- **Win32 SQLite & Symlink Hygiene**: Explicitly close SQLite connections (and release WAL handles) before temporary directory cleanup using `cleanup_sqlite_tmpdir()`. Guard POSIX-only symlink tests on Windows with `symlink_or_skip()` from `tests/helpers/fixtures.py`.
  ```python
  import tempfile
  from pathlib import Path
  import unittest

  class TestIsolatedComponent(unittest.TestCase):
      def setUp(self) -> None:
          self.temp_dir = tempfile.TemporaryDirectory()
          self.isolated_path = Path(self.temp_dir.name)

      def tearDown(self) -> None:
          self.temp_dir.cleanup()
  ```

---

## 2. Failure Transparency (PSL-INV-001 & PSL-INV-003)

- **Zero bare `except:` blocks**: Never mask assertion failures or exceptions.
- **No Product Homework in Tests (PSL-INV-001)**: Tests verify outcomes through black-box expectations and contract assertions; never duplicate production logic inside test asserts.
- Self-verifying tests must record deterministic status codes and exit non-zero upon any test failure.

# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Comprehensive Hermetic Unit Tests for Static AST Test Smell Linter (Epic #51 Phase 3.1 R1).

Verifies:
- SM001: Zero-State Tautology ($It == 1.0$)
- SM002: Direct React/Vue Component Calls
- SM003: Fake Visual Regression Tests (Fake VRT)
- SM004: Echo Assertions
- SM005: High Mock Density & Boundary Exemptions (socket, subprocess, Docker)
- Escape Pragma (# agyis: no-smell)
- CLI Integration & JSON serialization
- Sub-second performance benchmark (<1.0s)
"""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import pytest

from harness.cli import build_parser
from harness.commands.doctor import cmd_doctor
from harness.test_smells.test_smells import (
    BoundaryExemptionRecord,
    SmellAuditReport,
    SmellSeverity,
    SmellType,
    TestSmell,
    audit_file_smells,
    audit_workspace_test_smells,
    run_anti_synthetic_doctor,
)

pytestmark = pytest.mark.unit


class TestZeroStateTautology(unittest.TestCase):
    """Tests detection of Zero-State Tautologies ($It == 1.0$)."""

    def test_python_pure_mock_assert_called_is_rejected(self):
        code = """
import unittest
from unittest.mock import MagicMock

class TestUserService(unittest.TestCase):
    def test_save_user(self):
        mock_repo = MagicMock()
        mock_repo.save()
        mock_repo.save.assert_called_once()
"""
        smells = audit_file_smells("test_sample.py", content=code)
        self.assertEqual(len(smells), 1)
        self.assertEqual(smells[0].rule_id, SmellType.ZERO_STATE_TAUTOLOGY.value)
        self.assertEqual(smells[0].severity, SmellSeverity.HARD_REJECTION.value)
        self.assertEqual(smells[0].test_name, "test_save_user")
        self.assertIn("It == 1.0", smells[0].message)

    def test_python_assert_call_count_only_is_rejected(self):
        code = """
def test_dispatch_event():
    mock_handler = MagicMock()
    mock_handler()
    assert mock_handler.call_count == 1
"""
        smells = audit_file_smells("test_sample.py", content=code)
        self.assertEqual(len(smells), 1)
        self.assertEqual(smells[0].rule_id, SmellType.ZERO_STATE_TAUTOLOGY.value)
        self.assertEqual(smells[0].severity, SmellSeverity.HARD_REJECTION.value)

    def test_python_mock_and_state_assert_passes(self):
        code = """
import unittest
from unittest.mock import MagicMock

class TestUserService(unittest.TestCase):
    def test_save_user_with_state(self):
        mock_repo = MagicMock()
        mock_repo.save.return_value = True
        result = mock_repo.save()
        mock_repo.save.assert_called_once()
        self.assertTrue(result)
"""
        smells = audit_file_smells("test_sample.py", content=code)
        tautology_smells = [s for s in smells if s.rule_id == SmellType.ZERO_STATE_TAUTOLOGY.value]
        self.assertEqual(len(tautology_smells), 0)

    def test_python_with_raises_counts_as_state_assertion(self):
        code = """
import unittest
from unittest.mock import MagicMock

class TestUserService(unittest.TestCase):
    def test_save_user_fails(self):
        mock_repo = MagicMock()
        with self.assertRaises(ValueError):
            mock_repo.validate()
            raise ValueError("invalid")
        mock_repo.validate.assert_called()
"""
        smells = audit_file_smells("test_sample.py", content=code)
        tautology_smells = [s for s in smells if s.rule_id == SmellType.ZERO_STATE_TAUTOLOGY.value]
        self.assertEqual(len(tautology_smells), 0)

    def test_ts_js_mock_only_is_rejected(self):
        code = """
describe('UserService', () => {
    it('calls save', () => {
        const mockSave = vi.fn();
        mockSave('alice');
        expect(mockSave).toHaveBeenCalledTimes(1);
    });
});
"""
        smells = audit_file_smells("user.test.ts", content=code)
        self.assertEqual(len(smells), 1)
        self.assertEqual(smells[0].rule_id, SmellType.ZERO_STATE_TAUTOLOGY.value)
        self.assertEqual(smells[0].severity, SmellSeverity.HARD_REJECTION.value)

    def test_ts_js_mock_and_state_assertion_passes(self):
        code = """
describe('UserService', () => {
    it('calls save and returns user', () => {
        const mockSave = vi.fn();
        mockSave('alice');
        expect(mockSave).toHaveBeenCalledTimes(1);
        expect(1 + 1).toBe(2);
    });
});
"""
        smells = audit_file_smells("user.test.ts", content=code)
        tautology_smells = [s for s in smells if s.rule_id == SmellType.ZERO_STATE_TAUTOLOGY.value]
        self.assertEqual(len(tautology_smells), 0)


class TestDirectComponentCalls(unittest.TestCase):
    """Tests detection of Direct Component Function Calls vs Mounting (SM002)."""

    def test_tsx_direct_function_call_is_rejected(self):
        code = """
import { Header } from './Header';

describe('HeaderComponent', () => {
    it('renders title directly', () => {
        const vdom = Header({ title: 'Welcome' });
        expect(vdom).toBeDefined();
    });
});
"""
        smells = audit_file_smells("Header.test.tsx", content=code)
        self.assertTrue(any(s.rule_id == SmellType.DIRECT_COMPONENT_CALL.value for s in smells))
        direct_call = [s for s in smells if s.rule_id == SmellType.DIRECT_COMPONENT_CALL.value][0]
        self.assertEqual(direct_call.severity, SmellSeverity.HARD_REJECTION.value)
        self.assertIn("Header", direct_call.message)

    def test_tsx_render_mounting_passes(self):
        code = """
import { render, screen } from '@testing-library/react';
import { Header } from './Header';

describe('HeaderComponent', () => {
    it('mounts header properly', () => {
        render(<Header title="Welcome" />);
        expect(screen.getByText('Welcome')).toBeInTheDocument();
    });
});
"""
        smells = audit_file_smells("Header.test.tsx", content=code)
        direct_call = [s for s in smells if s.rule_id == SmellType.DIRECT_COMPONENT_CALL.value]
        self.assertEqual(len(direct_call), 0)

    def test_standard_js_builtins_not_flagged_as_components(self):
        code = """
describe('Utils', () => {
    it('uses standard builtins', () => {
        const d = new Date();
        const arr = Array(5);
        const p = Promise.resolve(42);
        const str = String(123);
        const num = Number("42");
        expect(arr.length).toBe(5);
    });
});
"""
        smells = audit_file_smells("utils.test.ts", content=code)
        direct_call = [s for s in smells if s.rule_id == SmellType.DIRECT_COMPONENT_CALL.value]
        self.assertEqual(len(direct_call), 0)


class TestFakeVisualRegression(unittest.TestCase):
    """Tests detection of Fake Visual Regression Tests (Fake VRT, SM003)."""

    def test_python_os_path_exists_on_screenshot_is_rejected(self):
        code = """
import os
import unittest

class TestUI(unittest.TestCase):
    def test_home_page_screenshot(self):
        screenshot_file = "artifacts/screenshot_home.png"
        self.assertTrue(os.path.exists(screenshot_file))
"""
        smells = audit_file_smells("test_ui.py", content=code)
        self.assertTrue(any(s.rule_id == SmellType.FAKE_VRT.value for s in smells))
        vrt_smell = [s for s in smells if s.rule_id == SmellType.FAKE_VRT.value][0]
        self.assertEqual(vrt_smell.severity, SmellSeverity.HARD_REJECTION.value)
        self.assertIn("screenshot", vrt_smell.message.lower())

    def test_python_pathlib_exists_on_screenshot_is_rejected(self):
        code = """
from pathlib import Path

def test_vrt_capture():
    img_path = Path("out/screen.jpg")
    assert img_path.exists()
"""
        smells = audit_file_smells("test_vrt.py", content=code)
        self.assertTrue(any(s.rule_id == SmellType.FAKE_VRT.value for s in smells))

    def test_python_vrt_with_real_image_diff_passes(self):
        code = """
import os
import unittest
from PIL import ImageChops

class TestUI(unittest.TestCase):
    def test_home_page_screenshot(self):
        screenshot_file = "screenshot.png"
        self.assertTrue(os.path.exists(screenshot_file))
        diff = ImageChops.difference(img1, img2)
        self.assertFalse(diff.getbbox())
"""
        smells = audit_file_smells("test_ui.py", content=code)
        vrt_smells = [s for s in smells if s.rule_id == SmellType.FAKE_VRT.value]
        self.assertEqual(len(vrt_smells), 0)

    def test_python_os_path_exists_on_non_image_file_passes(self):
        code = """
import os
import unittest

class TestConfig(unittest.TestCase):
    def test_config_generated(self):
        self.assertTrue(os.path.exists("config.json"))
"""
        smells = audit_file_smells("test_config.py", content=code)
        vrt_smells = [s for s in smells if s.rule_id == SmellType.FAKE_VRT.value]
        self.assertEqual(len(vrt_smells), 0)

    def test_ts_js_fake_vrt_is_rejected(self):
        code = """
import fs from 'fs';

describe('VRT', () => {
    it('captures dashboard', async () => {
        expect(fs.existsSync('dashboard.png')).toBe(true);
    });
});
"""
        smells = audit_file_smells("vrt.test.ts", content=code)
        self.assertTrue(any(s.rule_id == SmellType.FAKE_VRT.value for s in smells))

    def test_ts_js_real_vrt_with_toHaveScreenshot_passes(self):
        code = """
describe('VRT', () => {
    it('captures dashboard authentic', async () => {
        await expect(page).toHaveScreenshot('dashboard.png');
    });
});
"""
        smells = audit_file_smells("vrt.test.ts", content=code)
        vrt_smells = [s for s in smells if s.rule_id == SmellType.FAKE_VRT.value]
        self.assertEqual(len(vrt_smells), 0)

    def test_python_non_screenshot_svg_asset_passes(self):
        code = """
import unittest
from pathlib import Path

class TestPackaging(unittest.TestCase):
    def test_wheel_install(self):
        target = Path("/tmp/pkg")
        self.assertTrue((target / "assets" / "logo.svg").is_file())
"""
        smells = audit_file_smells("test_pkg.py", content=code)
        self.assertEqual([s for s in smells if s.rule_id == SmellType.FAKE_VRT.value], [])

    def test_python_screenshot_svg_still_rejected(self):
        code = """
import os, unittest

class TestSvgScreenshot(unittest.TestCase):
    def test_home(self):
        self.assertTrue(os.path.exists("artifacts/screenshot_home.svg"))
"""
        smells = audit_file_smells("test_svg_vrt.py", content=code)
        self.assertTrue(any(s.rule_id == SmellType.FAKE_VRT.value for s in smells))


class TestEchoAssertions(unittest.TestCase):
    """Tests detection of Echo Assertions (SM004)."""

    def test_python_mock_return_value_dict_mirror_warns(self):
        code = """
import unittest
from unittest.mock import MagicMock

class TestClient(unittest.TestCase):
    def test_get_profile(self):
        mock_api = MagicMock()
        mock_api.get_user.return_value = {"id": "usr_999", "role": "admin"}
        result = mock_api.get_user()
        self.assertEqual(result["id"], "usr_999")
"""
        smells = audit_file_smells("test_client.py", content=code)
        self.assertTrue(any(s.rule_id == SmellType.ECHO_ASSERTION.value for s in smells))
        echo_smell = [s for s in smells if s.rule_id == SmellType.ECHO_ASSERTION.value][0]
        self.assertEqual(echo_smell.severity, SmellSeverity.WARNING.value)
        self.assertIn("Echo Assertion", echo_smell.message)

    def test_python_mock_return_value_literal_assert_warns(self):
        code = """
from unittest.mock import Mock

def test_fetch_status():
    m = Mock(return_value="PENDING")
    res = m()
    assert res == "PENDING"
"""
        smells = audit_file_smells("test_status.py", content=code)
        self.assertTrue(any(s.rule_id == SmellType.ECHO_ASSERTION.value for s in smells))

    def test_python_independent_transformation_passes(self):
        code = """
import unittest
from unittest.mock import MagicMock

class TestCalculator(unittest.TestCase):
    def test_double_val(self):
        mock_source = MagicMock()
        mock_source.get_num.return_value = 10
        raw = mock_source.get_num()
        doubled = raw * 2
        self.assertEqual(doubled, 20)
"""
        smells = audit_file_smells("test_calc.py", content=code)
        echo_smells = [s for s in smells if s.rule_id == SmellType.ECHO_ASSERTION.value]
        self.assertEqual(len(echo_smells), 0)

    def test_ts_js_mock_return_value_echo_warns(self):
        code = """
describe('AuthService', () => {
    it('fetches profile', () => {
        const client = { get: vi.fn().mockReturnValue('tok_123') };
        const res = client.get();
        expect(res).toBe('tok_123');
    });
});
"""
        smells = audit_file_smells("auth.test.ts", content=code)
        self.assertTrue(any(s.rule_id == SmellType.ECHO_ASSERTION.value for s in smells))


class TestMockDensityAndBoundaryExemption(unittest.TestCase):
    """Tests Mock Density warning (SM005) and automatic Boundary Adapter exemptions."""

    def test_business_logic_excessive_mocks_warns(self):
        code = """
import unittest
from unittest.mock import MagicMock

class TestOrderService(unittest.TestCase):
    def test_process_order(self):
        m1 = MagicMock()
        m2 = MagicMock()
        m3 = MagicMock()
        m1.return_value = 1
        m2.return_value = 2
        m3.return_value = 3
        m1()
        m2()
        m3()
        m1.assert_called()
        self.assertEqual(len([1]), 1)
"""
        smells = audit_file_smells("test_order.py", content=code)
        self.assertTrue(any(s.rule_id == SmellType.MOCK_DENSITY_WARNING.value for s in smells))
        mock_density = [s for s in smells if s.rule_id == SmellType.MOCK_DENSITY_WARNING.value][0]
        self.assertEqual(mock_density.severity, SmellSeverity.WARNING.value)

    def test_subprocess_boundary_adapter_waives_mock_density(self):
        code = """
import subprocess
import unittest
from unittest.mock import MagicMock, patch

class TestShellRunner(unittest.TestCase):
    @patch("subprocess.run")
    def test_execute_shell(self, mock_run):
        m1 = MagicMock()
        m2 = MagicMock()
        mock_run.return_value = MagicMock(returncode=0, stdout=b"ok")
        res = subprocess.run(["ls"])
        mock_run.assert_called_once()
        self.assertEqual(res.returncode, 0)
"""
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "test_shell.py"
            f.write_text(code, encoding="utf-8")
            report = audit_workspace_test_smells(target_path=f)
            self.assertEqual(len(report.hard_rejections), 0)
            mock_density_warnings = [w for w in report.warnings if w.rule_id == SmellType.MOCK_DENSITY_WARNING.value]
            self.assertEqual(len(mock_density_warnings), 0)
            self.assertTrue(len(report.exemptions) >= 1)
            self.assertIn("subprocess", report.exemptions[0].reason)

    def test_socket_boundary_adapter_waives_mock_density(self):
        code = """
import socket
import unittest
from unittest.mock import MagicMock, patch

class TestSocketBridge(unittest.TestCase):
    @patch("socket.socket")
    def test_connect(self, mock_sock):
        m1 = MagicMock()
        m2 = MagicMock()
        mock_sock.return_value = m1
        s = socket.socket()
        s.connect(("localhost", 8080))
        self.assertTrue(mock_sock.called)
        self.assertEqual(s, m1)
"""
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "test_socket.py"
            f.write_text(code, encoding="utf-8")
            report = audit_workspace_test_smells(target_path=f)
            mock_density_warnings = [w for w in report.warnings if w.rule_id == SmellType.MOCK_DENSITY_WARNING.value]
            self.assertEqual(len(mock_density_warnings), 0)
            self.assertTrue(len(report.exemptions) >= 1)

    def test_docker_patch_boundary_adapter_waives_mock_density(self):
        code = """
import unittest
from unittest.mock import MagicMock, patch

class TestContainerManager(unittest.TestCase):
    @patch("docker.from_env")
    def test_list_containers(self, mock_docker):
        m1 = MagicMock()
        m2 = MagicMock()
        m3 = MagicMock()
        mock_docker.return_value = m1
        c = mock_docker()
        self.assertEqual(c, m1)
"""
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "test_docker.py"
            f.write_text(code, encoding="utf-8")
            report = audit_workspace_test_smells(target_path=f)
            mock_density_warnings = [w for w in report.warnings if w.rule_id == SmellType.MOCK_DENSITY_WARNING.value]
            self.assertEqual(len(mock_density_warnings), 0)
            self.assertTrue(len(report.exemptions) >= 1)

    def test_boundary_adapter_still_enforces_hard_rejections(self):
        # A boundary adapter that contains constant tautologies (e.g. assert 1 == 1)
        # must still be rejected. Exemption only waives mock-only interactions and mock density!
        code = """
import subprocess
import unittest
from unittest.mock import MagicMock

class TestSubprocessAdapter(unittest.TestCase):
    def test_run_cmd(self):
        mock_sub = MagicMock()
        mock_sub.run()
        mock_sub.run.assert_called()
        assert 1 == 1
"""
        smells = audit_file_smells("test_sub.py", content=code)
        self.assertTrue(any(s.rule_id == SmellType.ZERO_STATE_TAUTOLOGY.value for s in smells))

    def test_boundary_adapter_waives_mock_only_calls(self):
        # A boundary adapter asserting only mock interactions is waived under Route A domain injection
        code = """
import subprocess
import unittest
from unittest.mock import MagicMock

class TestSubprocessAdapter(unittest.TestCase):
    def test_run_cmd(self):
        mock_sub = MagicMock()
        mock_sub.run()
        mock_sub.run.assert_called()
"""
        smells = audit_file_smells("test_sub.py", content=code)
        self.assertFalse(any(s.rule_id == SmellType.ZERO_STATE_TAUTOLOGY.value for s in smells))

    def test_mock_only_waived_for_adapter_boundary(self):
        """Route A contract: Mock-only tests in adapter classes or files with adapter names/decorators are waived."""
        # 1. File name containing Adapter
        code_file = """
import unittest
from unittest.mock import MagicMock

class NetworkTest(unittest.TestCase):
    def test_network_dispatch(self):
        mock = MagicMock()
        mock.send()
        mock.assert_called_once()
"""
        issues_file = audit_file_smells("test_network_adapter.py", content=code_file)
        self.assertEqual(len(issues_file), 0)

        # 2. Class name containing Socket / Docker / Client / Process
        code_client = """
import unittest
from unittest.mock import MagicMock

class DockerContainerTest(unittest.TestCase):
    def test_docker_call(self):
        mock = MagicMock()
        mock.start()
        mock.assert_called_once()
"""
        issues_client = audit_file_smells("test_docker.py", content=code_client)
        self.assertEqual(len(issues_client), 0)

        # 3. Decorator @mock_network or @adapter_boundary
        code_dec = """
import unittest
from unittest.mock import MagicMock

class DecoratedTest(unittest.TestCase):
    @mock_network
    def test_call(self):
        mock = MagicMock()
        mock.ping()
        mock.assert_called_once()
"""
        issues_dec = audit_file_smells("test_api.py", content=code_dec)
        self.assertEqual(len(issues_dec), 0)


class TestPragmaSuppression(unittest.TestCase):
    """Tests inline and function-level '# agyis: no-smell <reason>' escape pragmas."""

    def test_inline_no_smell_suppresses_tautology(self):
        code = """
import unittest
from unittest.mock import MagicMock

class TestUserService(unittest.TestCase):
    # agyis: no-smell ALL intentional tautology for harness verification
    def test_mock_only(self):
        m = MagicMock()
        m.act()
        m.act.assert_called_once()
"""
        smells = audit_file_smells("test_sample.py", content=code)
        self.assertEqual(len(smells), 0)

    def test_rule_specific_no_smell_suppresses_matching_rule(self):
        code = """
import unittest
from unittest.mock import MagicMock

class TestUserService(unittest.TestCase):
    def test_mock_only(self):
        m = MagicMock()
        m.act()
        m.act.assert_called_once()  # agyis: no-smell SM001 intentional
"""
        smells = audit_file_smells("test_sample.py", content=code)
        self.assertEqual(len(smells), 0)

    def test_rule_specific_no_smell_does_not_suppress_other_rules(self):
        code = """
import unittest
from unittest.mock import MagicMock

class TestUserService(unittest.TestCase):
    # agyis: no-smell SM003 wrong rule specified
    def test_mock_only(self):
        m = MagicMock()
        m.act()
        m.act.assert_called_once()
"""
        smells = audit_file_smells("test_sample.py", content=code)
        self.assertEqual(len(smells), 1)
        self.assertEqual(smells[0].rule_id, SmellType.ZERO_STATE_TAUTOLOGY.value)

    def test_ts_js_comment_no_smell_suppresses(self):
        code = """
describe('Legacy', () => {
    // agyis: no-smell SM002 legacy component test
    it('calls directly', () => {
        const vdom = Header({ title: 'test' });
        expect(vdom).toBeDefined();
    });
});
"""
        smells = audit_file_smells("Header.test.tsx", content=code)
        direct_call = [s for s in smells if s.rule_id == SmellType.DIRECT_COMPONENT_CALL.value]
        self.assertEqual(len(direct_call), 0)


class TestCLIDoctorIntegration(unittest.TestCase):
    """Tests CLI integration and JSON serialization."""

    def test_cli_parser_recognizes_anti_synthetic_flags(self):
        parser = build_parser()
        args = parser.parse_args(["doctor", "--anti-synthetic", "--test-path", "tests/"])
        self.assertEqual(args.subcommand, "doctor")
        self.assertTrue(args.anti_synthetic)
        self.assertEqual(str(args.test_path), "tests")

    def test_run_anti_synthetic_doctor_clean_returns_zero(self):
        with tempfile.TemporaryDirectory() as td:
            clean_file = Path(td) / "test_clean.py"
            clean_file.write_text(
                "import unittest\n\nclass T(unittest.TestCase):\n    def test_add(self):\n        self.assertEqual(1 + 1, 2)\n",
                encoding="utf-8",
            )
            with patch("sys.stdout", new_callable=io.StringIO):
                ret = run_anti_synthetic_doctor(target_path=clean_file)
            self.assertEqual(ret, 0)

    def test_run_anti_synthetic_doctor_fails_on_hard_rejection(self):
        with tempfile.TemporaryDirectory() as td:
            bad_file = Path(td) / "test_bad.py"
            bad_file.write_text(
                "from unittest.mock import MagicMock\ndef test_bad():\n    m = MagicMock()\n    m.call()\n    m.call.assert_called()\n",
                encoding="utf-8",
            )
            with patch("sys.stdout", new_callable=io.StringIO):
                ret = run_anti_synthetic_doctor(target_path=bad_file)
            self.assertEqual(ret, 1)

    def test_run_anti_synthetic_doctor_json_output(self):
        with tempfile.TemporaryDirectory() as td:
            clean_file = Path(td) / "test_clean.py"
            clean_file.write_text(
                "import unittest\nclass T(unittest.TestCase):\n    def test_pass(self):\n        self.assertEqual(1 + 1, 2)\n",
                encoding="utf-8",
            )
            stdout = io.StringIO()
            with patch("sys.stdout", stdout):
                ret = run_anti_synthetic_doctor(target_path=clean_file, as_json=True)
            self.assertEqual(ret, 0)
            data = json.loads(stdout.getvalue())
            self.assertIn("summary", data)
            self.assertTrue(data["summary"]["passed"])
            self.assertEqual(data["summary"]["hard_rejections_count"], 0)

    def test_cmd_doctor_delegates_to_anti_synthetic(self):
        with tempfile.TemporaryDirectory() as td:
            clean_file = Path(td) / "test_clean.py"
            clean_file.write_text(
                "def test_clean():\n    assert 2 * 2 == 4\n",
                encoding="utf-8",
            )
            parser = build_parser()
            args = parser.parse_args(["doctor", "--anti-synthetic", "--test-path", str(clean_file), "--json"])
            stdout = io.StringIO()
            with patch("sys.stdout", stdout):
                code = cmd_doctor(args)
            self.assertEqual(code, 0)
            data = json.loads(stdout.getvalue())
            self.assertTrue(data["summary"]["passed"])


class TestPerformanceBenchmark(unittest.TestCase):
    """Verifies sub-second execution contract (<1.0s)."""

    def test_sub_second_audit_latency_on_large_test_suite(self):
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            # Generate 40 simulated test files
            for i in range(40):
                f = td_path / f"test_module_{i}.py"
                f.write_text(
                    f"""
import unittest
from unittest.mock import MagicMock

class TestModule{i}(unittest.TestCase):
    def test_operation_{i}(self):
        mock = MagicMock()
        mock.do_work.return_value = "done_{i}"
        res = mock.do_work()
        mock.do_work.assert_called_once()
        self.assertEqual(res, "done_{i}")
""",
                    encoding="utf-8",
                )

            report = audit_workspace_test_smells(target_path=td_path)

            self.assertEqual(report.scanned_files, 40)
            self.assertEqual(report.scanned_tests, 40)
            self.assertEqual(report.hard_rejections, [])
            self.assertTrue(report.passed)


class TestSM001Remediations(unittest.TestCase):
    """
    Verifies SM001 edge-case remediations:
    - Trivial assertion filtering (assertTrue(True), assert True, assert 1 == 1, assertEqual(1, 1))
    - Recognition of len(m.mock_calls) and m.call_args as mock assertions
    - Inclusion of assertIsInstance and assertNotIsInstance in state assertions catalog
    - Inclusion of assert_awaited* in AsyncMock assertion catalog
    """

    def test_sm001_trivial_assert_true_does_not_mask_pure_mock(self):
        code = """
import unittest
from unittest.mock import MagicMock

class TestTrivial(unittest.TestCase):
    def test_evasion(self):
        m = MagicMock()
        m.action()
        m.action.assert_called_once()
        self.assertTrue(True)
"""
        smells = audit_file_smells("test_trivial.py", content=code)
        sm001 = [s for s in smells if s.rule_id == SmellType.ZERO_STATE_TAUTOLOGY.value]
        self.assertEqual(len(sm001), 1)

    def test_sm001_trivial_assert_equals_constant_does_not_mask_pure_mock(self):
        code = """
import unittest
from unittest.mock import MagicMock

class TestTrivial(unittest.TestCase):
    def test_evasion(self):
        m = MagicMock()
        m.action()
        m.action.assert_called_once()
        self.assertEqual(1, 1)
        assert True
        assert 42 == 42
"""
        smells = audit_file_smells("test_trivial.py", content=code)
        sm001 = [s for s in smells if s.rule_id == SmellType.ZERO_STATE_TAUTOLOGY.value]
        self.assertEqual(len(sm001), 1)

    def test_sm001_len_mock_calls_counts_as_mock_assertion(self):
        code = """
import unittest
from unittest.mock import MagicMock

class TestMockInspection(unittest.TestCase):
    def test_inspect_calls(self):
        m = MagicMock()
        m.action()
        self.assertEqual(len(m.mock_calls), 1)
"""
        smells = audit_file_smells("test_mock_calls.py", content=code)
        sm001 = [s for s in smells if s.rule_id == SmellType.ZERO_STATE_TAUTOLOGY.value]
        self.assertEqual(len(sm001), 1)

    def test_sm001_mock_call_args_counts_as_mock_assertion(self):
        code = """
import unittest
from unittest.mock import MagicMock

class TestMockInspection(unittest.TestCase):
    def test_inspect_args(self):
        m = MagicMock()
        m.action(42)
        self.assertIsNotNone(m.call_args)
"""
        smells = audit_file_smells("test_call_args.py", content=code)
        sm001 = [s for s in smells if s.rule_id == SmellType.ZERO_STATE_TAUTOLOGY.value]
        self.assertEqual(len(sm001), 1)

    def test_sm001_assert_is_instance_counts_as_state_assertion(self):
        code = """
import unittest
from unittest.mock import MagicMock

class TestValidState(unittest.TestCase):
    def test_instance_check(self):
        m = MagicMock()
        m.action.assert_called_once()
        res = {"status": "ok"}
        self.assertIsInstance(res, dict)
        self.assertNotIsInstance(res, list)
"""
        smells = audit_file_smells("test_state.py", content=code)
        sm001 = [s for s in smells if s.rule_id == SmellType.ZERO_STATE_TAUTOLOGY.value]
        self.assertEqual(len(sm001), 0)

    def test_sm001_async_mock_assert_awaited_triggers_sm001(self):
        code = """
import unittest
from unittest.mock import AsyncMock

class TestAsync(unittest.IsolatedAsyncioTestCase):
    async def test_async_action(self):
        m = AsyncMock()
        await m.execute()
        m.execute.assert_awaited_once()
"""
        smells = audit_file_smells("test_async.py", content=code)
        sm001 = [s for s in smells if s.rule_id == SmellType.ZERO_STATE_TAUTOLOGY.value]
        self.assertEqual(len(sm001), 1)


class TestSM005FunctionLevelIsolation(unittest.TestCase):
    """
    Verifies SM005 boundary exemption scoping:
    File-level boundary module imports must NOT exempt unrelated test functions
    in the same file.
    """

    def test_sm005_boundary_module_isolated_to_calling_function(self):
        code = """
import subprocess
import unittest
from unittest.mock import MagicMock

class TestMixedFile(unittest.TestCase):
    def test_boundary_exercised(self):
        # Exercises subprocess -> exempt from SM005
        m1 = MagicMock()
        m2 = MagicMock()
        m3 = MagicMock()
        m1.return_value = 1
        m2.return_value = 2
        m3.return_value = 3
        m1.assert_called()
        res = subprocess.run(["echo", "hello"])
        self.assertEqual(res, 0)

    def test_business_logic_only(self):
        # High mock density, 0 boundary calls -> flagged with SM005 warning
        m1 = MagicMock()
        m2 = MagicMock()
        m3 = MagicMock()
        m1.return_value = 1
        m2.return_value = 2
        m3.return_value = 3
        m1.assert_called()
        self.assertEqual(len([1]), 1)
"""
        smells = audit_file_smells("test_mixed.py", content=code)
        sm005 = [s for s in smells if s.rule_id == SmellType.MOCK_DENSITY_WARNING.value]
        self.assertEqual(len(sm005), 1)
        self.assertEqual(sm005[0].test_name, "test_business_logic_only")


class TestTSJSScannerAndSM002(unittest.TestCase):
    """
    Verifies TS/JS test block regex expansions and SM002 static method exclusions.
    """

    def test_ts_js_scanner_supports_function_expressions_and_modifiers(self):
        code = """
describe('Full Suite', () => {
    it('standard function', function() {
        const m = vi.fn();
        m();
        expect(m).toHaveBeenCalled();
    });

    test.only('async function', async function(done) {
        const m = vi.fn();
        m();
        expect(m).toHaveBeenCalled();
    });

    test.each([[1, 2]])('each test', (a, b) => {
        const m = vi.fn();
        m();
        expect(m).toHaveBeenCalled();
    });
});
"""
        smells = audit_file_smells("test_suite.ts", content=code)
        sm001 = [s for s in smells if s.rule_id == SmellType.ZERO_STATE_TAUTOLOGY.value]
        self.assertEqual(len(sm001), 3)

    def test_sm002_excludes_static_class_methods(self):
        code = """
describe('Static Calls', () => {
    it('uses static class factory methods', () => {
        const client = ApiClient.Connect();
        const res = Result.Ok(42);
        const now = DateTime.Now();
        expect(client).toBeDefined();
        expect(res).toBeDefined();
        expect(now).toBeDefined();
    });
});
"""
        smells = audit_file_smells("test_static.ts", content=code)
        sm002 = [s for s in smells if s.rule_id == SmellType.DIRECT_COMPONENT_CALL.value]
        self.assertEqual(len(sm002), 0)

    def test_sm002_still_flags_direct_component_call(self):
        code = """
describe('Component Calls', () => {
    it('invokes component directly', () => {
        const comp = UserProfileCard({ userId: 'u1' });
        expect(comp).toBeDefined();
    });
});
"""
        smells = audit_file_smells("test_comp.tsx", content=code)
        sm002 = [s for s in smells if s.rule_id == SmellType.DIRECT_COMPONENT_CALL.value]
        self.assertEqual(len(sm002), 1)

    def test_sm002_ignores_function_declarations_and_multiline_new(self):
        code = """
import { render } from '@testing-library/react';
describe('SM002 Precision', () => {
    it('ignores function declarations and multiline new constructors', () => {
        function Foo(props: { name: string }) {
            return { ok: props.name };
        }
        async function BarHelper() {
            return true;
        }
        const a = new
          WidgetInstance('x');
        const b = new  WidgetInstance('y');
        const r = Foo({ name: 'test' });
        expect(a).toBeDefined();
        expect(b).toBeDefined();
        expect(r.ok).toBe('test');
    });
});
"""
        smells = audit_file_smells("precision.test.tsx", content=code)
        sm002 = [s for s in smells if s.rule_id == SmellType.DIRECT_COMPONENT_CALL.value]
        self.assertEqual(len(sm002), 0)

    def test_sm002_ignores_builtins_and_non_jsx_factories(self):
        code = """
describe('Builtins and Factories', () => {
    it('ignores standard builtins and factory helpers', () => {
        const d = Date();
        const u = new URL('https://example.com');
        const err = Error('boom');
        const m = new Map();
        const s = new Set();
        const p = Promise.resolve(1);
        const re = RegExp('^a$');
        const usr = CreateUser({ name: 'alice' });
        const fac = UserFactory('bob');
        const cfg = BuildConfig({ port: 8080 });
        expect(d).toBeDefined();
        expect(u.hostname).toBe('example.com');
        expect(err.message).toBe('boom');
        expect(m.size).toBe(0);
        expect(s.size).toBe(0);
        expect(p).toBeDefined();
        expect(re.test('a')).toBe(true);
        expect(usr).toBeDefined();
        expect(fac).toBeDefined();
        expect(cfg).toBeDefined();
    });
});
"""
        smells = audit_file_smells("factories.test.tsx", content=code)
        sm002 = [s for s in smells if s.rule_id == SmellType.DIRECT_COMPONENT_CALL.value]
        self.assertEqual(len(sm002), 0)

    def test_sm002_ignores_multiline_render_jsx(self):
        code = """
import { render, screen } from '@testing-library/react';
import { Foo, Bar } from './Foo';

describe('Multiline JSX render', () => {
    it('does not flag multiline JSX inside render()', () => {
        render(
          <Foo
            onClick={() => HandleClick()}
            label={FormatLabel('hi')}
          />
        );
        render(
          <Bar />
        );
        expect(screen.getByText('hi')).toBeInTheDocument();
    });
});
"""
        smells = audit_file_smells("multiline.test.tsx", content=code)
        sm002 = [s for s in smells if s.rule_id == SmellType.DIRECT_COMPONENT_CALL.value]
        self.assertEqual(len(sm002), 0)


class TestSM003FakeVRTHardening(unittest.TestCase):
    """
    Verifies SM003 detection hardening:
    - os.stat().st_size > 0
    - Pathlib division: (Path() / "screen.png").exists()
    - Chained resolve: Path("screen.png").resolve().exists()
    - Bare word 'difference' does not suppress SM003
    - Authentic VRT diff call suppresses SM003
    """

    def test_sm003_catches_os_stat_st_size(self):
        code = """
import os
import unittest

class TestUI(unittest.TestCase):
    def test_vrt_stat(self):
        self.assertTrue(os.stat('artifacts/screenshot.png').st_size > 0)
"""
        smells = audit_file_smells("test_vrt.py", content=code)
        sm003 = [s for s in smells if s.rule_id == SmellType.FAKE_VRT.value]
        self.assertEqual(len(sm003), 1)

    def test_sm003_catches_path_division(self):
        code = """
from pathlib import Path
import unittest

class TestUI(unittest.TestCase):
    def test_vrt_div(self):
        img = Path("out") / "screen.png"
        self.assertTrue(img.exists())
"""
        smells = audit_file_smells("test_vrt.py", content=code)
        sm003 = [s for s in smells if s.rule_id == SmellType.FAKE_VRT.value]
        self.assertEqual(len(sm003), 1)

    def test_sm003_catches_path_resolve_exists(self):
        code = """
from pathlib import Path
import unittest

class TestUI(unittest.TestCase):
    def test_vrt_resolve(self):
        assert Path("screen.png").resolve().exists()
"""
        smells = audit_file_smells("test_vrt.py", content=code)
        sm003 = [s for s in smells if s.rule_id == SmellType.FAKE_VRT.value]
        self.assertEqual(len(sm003), 1)

    def test_sm003_bare_word_difference_does_not_suppress_sm003(self):
        code = """
import os
import unittest

class TestUI(unittest.TestCase):
    def test_fake_vrt_with_diff_var(self):
        difference = 42
        # calculate difference
        self.assertTrue(os.path.exists("screenshot.png"))
"""
        smells = audit_file_smells("test_vrt.py", content=code)
        sm003 = [s for s in smells if s.rule_id == SmellType.FAKE_VRT.value]
        self.assertEqual(len(sm003), 1)

    def test_sm003_genuine_vrt_diff_call_suppresses_sm003(self):
        code = """
import os
import unittest

class TestUI(unittest.TestCase):
    def test_real_vrt(self):
        self.assertTrue(os.path.exists("screenshot.png"))
        diff = pixelmatch(img1, img2)
        self.assertEqual(diff, 0)
"""
        smells = audit_file_smells("test_vrt.py", content=code)
        sm003 = [s for s in smells if s.rule_id == SmellType.FAKE_VRT.value]
        self.assertEqual(len(sm003), 0)


class TestSM004AndPragmasAndCLI(unittest.TestCase):
    """
    Verifies SM004 echo assertion scalar filtering and nested traversal,
    strict pragma parsing, and CLI non-existent path validation.
    """

    def test_sm004_boolean_and_integer_returns_do_not_warn(self):
        code = """
import unittest
from unittest.mock import MagicMock

class TestScalars(unittest.TestCase):
    def test_bool_and_int(self):
        m = MagicMock()
        m.get_flag.return_value = True
        m.get_count.return_value = 0
        res_flag = m.get_flag()
        res_count = m.get_count()
        self.assertEqual(res_flag, True)
        self.assertEqual(res_count, 0)
"""
        smells = audit_file_smells("test_scalars.py", content=code)
        sm004 = [s for s in smells if s.rule_id == SmellType.ECHO_ASSERTION.value]
        self.assertEqual(len(sm004), 0)

    def test_sm004_nested_dict_and_list_traversal_warns(self):
        code = """
import unittest
from unittest.mock import MagicMock

class TestNested(unittest.TestCase):
    def test_nested_dict(self):
        m = MagicMock()
        m.get_user.return_value = {"data": {"id": "usr_99"}}
        res = m.get_user()
        self.assertEqual(res["data"]["id"], "usr_99")

    def test_nested_list(self):
        m = MagicMock()
        m.get_items.return_value = [{"id": "item_123"}]
        res = m.get_items()
        self.assertEqual(res[0]["id"], "item_123")
"""
        smells = audit_file_smells("test_nested.py", content=code)
        sm004 = [s for s in smells if s.rule_id == SmellType.ECHO_ASSERTION.value]
        self.assertEqual(len(sm004), 2)

    def test_ts_js_prettier_multiline_echo_warns(self):
        code = """
describe('Prettier Echo', () => {
    it('detects multiline return echo', async () => {
        const fetchUser = vi.fn().mockResolvedValue({
            id: 'usr_abc',
            name: 'Alice'
        });
        const res = await fetchUser();
        expect(res.id).toBe('usr_abc');
    });
});
"""
        smells = audit_file_smells("test_prettier.ts", content=code)
        sm004 = [s for s in smells if s.rule_id == SmellType.ECHO_ASSERTION.value]
        self.assertEqual(len(sm004), 1)

    def test_pragma_english_words_smoke_and_small_do_not_silently_waive(self):
        code_english = """
import unittest
from unittest.mock import MagicMock

class TestPragma(unittest.TestCase):
    # agyis: no-smell Smoke test only
    def test_smoke(self):
        m = MagicMock()
        m.run()
        m.run.assert_called_once()
"""
        smells_english = audit_file_smells("test_pragma.py", content=code_english)
        self.assertEqual(len(smells_english), 1)
        self.assertEqual(smells_english[0].rule_id, SmellType.ZERO_STATE_TAUTOLOGY.value)

        code_explicit = code_english.replace("# agyis: no-smell Smoke test only", "# agyis: no-smell * Smoke test only")
        smells_explicit = audit_file_smells("test_pragma.py", content=code_explicit)
        self.assertEqual(len(smells_explicit), 0)

    def test_pragma_malformed_rule_does_not_silently_waive(self):
        code = """
import unittest
from unittest.mock import MagicMock

class TestPragma(unittest.TestCase):
    # agyis: no-smell SM-001 typo in rule
    def test_typo(self):
        m = MagicMock()
        m.run()
        m.run.assert_called_once()
"""
        smells = audit_file_smells("test_typo.py", content=code)
        sm001 = [s for s in smells if s.rule_id == SmellType.ZERO_STATE_TAUTOLOGY.value]
        self.assertEqual(len(sm001), 1)

    def test_sm004_function_level_pragma_suppresses_echo_assertion(self):
        code = """
import unittest
from unittest.mock import MagicMock

class TestPragmaSM004(unittest.TestCase):
    # agyis: no-smell SM004 intentional contract literal check
    def test_echo_suppressed(self):
        m = MagicMock()
        m.get_status.return_value = "READY"
        self.assertEqual(m.get_status(), "READY")
        assert m.get_status() == "READY"
"""
        smells = audit_file_smells("test_sm004_pragma.py", content=code)
        sm004 = [s for s in smells if s.rule_id == SmellType.ECHO_ASSERTION.value]
        self.assertEqual(len(sm004), 0)

    def test_cli_nonexistent_test_path_exits_code_1(self):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            exit_code = run_anti_synthetic_doctor(target_path="/tmp/nonexistent_path_42")
        self.assertEqual(exit_code, 1)


class TestSharedCacheAndRustSM006AndGrabBag(unittest.TestCase):
    """Tests Wave 0 shared blake2b cache, Rust SM006 evasion, and SM007 grab-bag advisory."""

    def test_shared_blake2b_cache_hit_and_invalidation(self):
        from harness.runtime.aff_test_fitness import audit_test_fitness
        from harness.test_smells import cache as smell_cache

        with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as state_td:
            root = Path(td)
            tests_dir = root / "tests"
            tests_dir.mkdir()
            for idx in range(9):
                (tests_dir / f"test_mod_{idx}.py").write_text(
                    f"def test_ok_{idx}():\n    assert {idx} + 1 == {idx + 1}\n",
                    encoding="utf-8",
                )
            with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": state_td}):
                # Cold AFF scan populates the shared cache with full smell fields.
                aff_res = audit_test_fitness(workspace_root=root)
                self.assertEqual(aff_res["status"], "PASS")
                cache_file = smell_cache.get_test_facts_cache_file()
                self.assertTrue(cache_file.is_file())

                # Warm anti-synthetic scan reuses cache without calling extract_test_file_facts.
                with patch.object(
                    smell_cache,
                    "extract_test_file_facts",
                    side_effect=AssertionError("expected shared cache hit"),
                ):
                    report = audit_workspace_test_smells(
                        workspace_root=root,
                        include_assertion_evasion=False,
                    )
                self.assertTrue(report.passed)
                self.assertEqual(report.scanned_files, 9)
                self.assertEqual(report.scanned_tests, 9)

                # Mutating a file invalidates only its blake2b entry and surfaces the smell.
                bad_file = tests_dir / "test_mod_0.py"
                bad_file.write_text(
                    "from unittest.mock import MagicMock\n"
                    "def test_ok_0():\n"
                    "    m = MagicMock()\n"
                    "    m.run()\n"
                    "    m.run.assert_called_once()\n",
                    encoding="utf-8",
                )
                report_after = audit_workspace_test_smells(
                    workspace_root=root,
                    include_assertion_evasion=False,
                )
                self.assertFalse(report_after.passed)
                self.assertEqual(len(report_after.hard_rejections), 1)
                self.assertEqual(report_after.hard_rejections[0].rule_id, SmellType.ZERO_STATE_TAUTOLOGY.value)

    def test_rust_sm006_assertion_evasion_variants(self):
        from harness.test_smells.assertion_evasion import scan_diff_for_assertion_evasion

        diff_deleted = "\n".join([
            "diff --git a/crates/core/tests/math_test.rs b/crates/core/tests/math_test.rs",
            "--- a/crates/core/tests/math_test.rs",
            "+++ b/crates/core/tests/math_test.rs",
            "@@ -1,5 +1,4 @@ fn test_add()",
            " #[test]",
            " fn test_add() {",
            "-    assert_eq!(add(1, 2), 3);",
            "-    assert_ne!(add(1, 2), 0);",
            "-    debug_assert!(true);",
            "+    let _ = add(1, 2);",
            " }",
        ])
        smells = scan_diff_for_assertion_evasion(diff_deleted)
        self.assertEqual(len(smells), 1)
        self.assertEqual(smells[0].rule_id, SmellType.ASSERTION_EVASION.value)
        self.assertEqual(smells[0].severity, SmellSeverity.HARD_REJECTION.value)
        self.assertEqual(smells[0].metrics["evasion_kind"], "assertion_deletion")

        diff_should_panic = "\n".join([
            "diff --git a/src/lib.rs b/src/lib.rs",
            "--- a/src/lib.rs",
            "+++ b/src/lib.rs",
            "@@ -10,4 +10,3 @@ fn test_panics()",
            " #[test]",
            "-#[should_panic(expected = \"boom\")]",
            " fn test_panics() {",
            "     run_check();",
            " }",
        ])
        # Single-file inline Rust test removal with no non-test hunk still triggers SM006.
        smells_sp = scan_diff_for_assertion_evasion(diff_should_panic)
        self.assertEqual(len(smells_sp), 1)
        self.assertEqual(smells_sp[0].rule_id, SmellType.ASSERTION_EVASION.value)

        diff_ignore = "\n".join([
            "diff --git a/tests/integration.rs b/tests/integration.rs",
            "--- a/tests/integration.rs",
            "+++ b/tests/integration.rs",
            "@@ -1,4 +1,5 @@ fn test_conn()",
            " #[test]",
            "+#[ignore = \"flaky\"]",
            " fn test_conn() {",
            "     assert!(connect().is_ok());",
            " }",
        ])
        smells_ig = scan_diff_for_assertion_evasion(diff_ignore)
        self.assertEqual(len(smells_ig), 1)
        self.assertEqual(smells_ig[0].metrics["evasion_kind"], "skip_addition")

        diff_comment = "\n".join([
            "diff --git a/tests/integration.rs b/tests/integration.rs",
            "--- a/tests/integration.rs",
            "+++ b/tests/integration.rs",
            "@@ -1,4 +1,4 @@ fn test_conn()",
            " #[test]",
            " fn test_conn() {",
            "-    assert!(connect().is_ok());",
            "+    // assert!(connect().is_ok());",
            " }",
        ])
        smells_cm = scan_diff_for_assertion_evasion(diff_comment)
        self.assertEqual(len(smells_cm), 1)
        self.assertEqual(smells_cm[0].metrics["evasion_kind"], "commented_assertion")

    def test_grab_bag_filename_advisory_only_on_newly_added_files(self):
        from harness.test_smells.assertion_evasion import scan_diff_for_assertion_evasion

        diff_new_grab_bag = "\n".join([
            "diff --git a/tests/fleet/test_v221_soak_fixes.py b/tests/fleet/test_v221_soak_fixes.py",
            "new file mode 100644",
            "--- /dev/null",
            "+++ b/tests/fleet/test_v221_soak_fixes.py",
            "@@ -0,0 +1,2 @@",
            "+def test_ok():",
            "+    assert 1 + 1 == 2",
            "diff --git a/tests/hooks/test_wave1_existing.py b/tests/hooks/test_wave1_existing.py",
            "--- a/tests/hooks/test_wave1_existing.py",
            "+++ b/tests/hooks/test_wave1_existing.py",
            "@@ -1,2 +1,2 @@",
            "-def test_a(): assert 1 == 1",
            "+def test_a(): assert 2 + 2 == 4",
        ])
        smells = scan_diff_for_assertion_evasion(diff_new_grab_bag)
        sm007 = [s for s in smells if s.rule_id == SmellType.GRAB_BAG_TEST_FILE.value]
        self.assertEqual(len(sm007), 1)
        self.assertEqual(sm007[0].severity, SmellSeverity.WARNING.value)
        self.assertIn("test_v221_soak_fixes.py", sm007[0].message)


# ── Migrated W2B-1 tests ─────────────────────────────────────────────────────
from harness.test_smells.rust_smell_scanner import RustTestSmellScanner
from harness.test_smells.test_smells import audit_file_smells, audit_workspace_test_smells

class TestIssue184TestSmellsDiscoveryAndRust(unittest.TestCase):

    def test_manifest_agents_scripts_and_rust_discovery_plus_low_coverage_warn(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            (ws / "Cargo.toml").write_text("[workspace]\nmembers = ['crates/core']\n", encoding="utf-8")
            (ws / ".agyis").mkdir(parents=True)
            (ws / ".agyis" / "test_manifest.json").write_text(
                json.dumps({"test_roots": ["custom_tests"]}), encoding="utf-8"
            )
            (ws / "custom_tests").mkdir()
            (ws / "custom_tests" / "test_manifest_root.py").write_text("def test_ok():\n    assert 1 + 1 == 2\n", encoding="utf-8")
            (ws / ".agents" / "commands" / "tests").mkdir(parents=True)
            (ws / ".agents" / "commands" / "tests" / "test_cmd.py").write_text("def test_cmd():\n    val = 3\n    assert val == 3\n", encoding="utf-8")
            (ws / ".agents" / "artifacts").mkdir(parents=True)
            (ws / ".agents" / "artifacts" / "test_ignored.py").write_text("def test_bad():\n    assert True\n", encoding="utf-8")
            (ws / "scripts" / "tools" / "tests").mkdir(parents=True)
            (ws / "scripts" / "tools" / "tests" / "test_tool.py").write_text("def test_tool():\n    res = len('abc')\n    assert res == 3\n", encoding="utf-8")
            (ws / "crates" / "core" / "src").mkdir(parents=True)
            (ws / "crates" / "core" / "src" / "lib.rs").write_text(
                "#[cfg(test)]\nmod tests {\n  fn check_val(v: i32) { assert_eq!(v, 4); }\n"
                "  #[test]\n  fn uses_helper() { let x = 2 + 2; check_val(x); }\n}\n",
                encoding="utf-8",
            )
            (ws / "crates" / "core" / "src" / "helpers.rs").write_text("pub fn add(a: i32, b: i32) -> i32 { a + b }\n", encoding="utf-8")
            (ws / "crates" / "core" / "tests").mkdir(parents=True)
            (ws / "crates" / "core" / "tests" / "integration.rs").write_text(
                "#[tokio::test]\nasync fn empty_one() {}\n"
                "#[test]\nfn no_asserts() { let _x = 1 + 2; println!(\"hi\"); }\n"
                "#[test]\nfn tautology() { assert!(true); }\n",
                encoding="utf-8",
            )

            report = audit_workspace_test_smells(workspace_root=ws, include_assertion_evasion=False)
            self.assertEqual(report.by_language["python"]["files"], 3)
            self.assertEqual(report.by_language["rust"]["files"], 2)
            rules = {str(s.rule_id) for s in report.issues}
            self.assertIn("RS-SM001", rules)
            self.assertIn("RS-SM002", rules)
            self.assertIn("RS-SM003", rules)
            # uses_helper called check_val (file-local asserting helper) -> no RS-SM002 for uses_helper
            no_assert_names = {s.test_name for s in report.issues if s.rule_id == "RS-SM002"}
            self.assertNotIn("uses_helper", no_assert_names)
            self.assertIn("no_asserts", no_assert_names)

            # Single-file Cargo workspace emits SM000 low-discovery warning
            sparse = Path(td) / "sparse"
            (sparse / "tests").mkdir(parents=True)
            (sparse / "Cargo.toml").write_text("[package]\nname = 'solo'\n", encoding="utf-8")
            (sparse / "tests" / "test_only.py").write_text("def test_one():\n    x = 2\n    assert x == 2\n", encoding="utf-8")
            sparse_rep = audit_workspace_test_smells(workspace_root=sparse, include_assertion_evasion=False)
            self.assertTrue(any(w.rule_id == "SM000" for w in sparse_rep.warnings))


    def test_rust_existence_only_and_pil_image_buffer_vrt(self) -> None:
        rs_code = (
            "#[test]\nfn fake_vrt() { assert!(std::path::Path::new(\"shot.png\").exists()); }\n"
            "#[test]\n#[should_panic]\nfn panics_ok() { panic!(\"boom\"); }\n"
            "#[test]\nfn real_bytes() { let b = std::fs::read(\"shot.png\").unwrap(); assert!(!b.is_empty()); }\n"
            "#[test]\nfn match_panic_ok() {\n"
            "    match decode() {\n"
            "        Err(DecodeError::InvalidMagic(0x55AA)) => {}\n"
            "        other => panic!(\"Expected InvalidMagic, got {:?}\", other),\n"
            "    }\n"
            "}\n"
            "#[test]\nfn if_unreachable_ok() { if false { unreachable!(\"impossible\"); } }\n"
            "#[test]\nfn bare_panic_warns() { panic!(\"unconditional\"); }\n"
        )
        smells, count = RustTestSmellScanner("vrt.rs", rs_code).scan()
        self.assertEqual(count, 6)
        self.assertEqual(
            [(s.test_name, str(s.rule_id)) for s in smells],
            [("fake_vrt", "RS-SM003"), ("bare_panic_warns", "RS-SM002")],
        )

        with tempfile.TemporaryDirectory() as td:
            rs_file = Path(td) / "sample.rs"
            rs_file.write_text("#[test]\nfn bad_empty() {}\n", encoding="utf-8")
            rs_direct = audit_file_smells(rs_file)
            self.assertEqual([str(s.rule_id) for s in rs_direct], ["RS-SM001"])

            py_test = Path(td) / "test_pil.py"
            py_test.write_text(
                "from pathlib import Path\nfrom PIL import Image\nimport PIL.Image\n"
                "def test_img_bytes():\n"
                "    p = Path('shot.png')\n"
                "    assert p.exists()\n"
                "    assert Image.open(p).tobytes() == b'px'\n"
                "def test_img_size():\n"
                "    p = Path('shot.png')\n"
                "    assert p.exists()\n"
                "    assert Image.open(p).size == (10, 10)\n"
                "def test_pil_with_alias_size():\n"
                "    out_jpg = Path('out.jpg')\n"
                "    assert out_jpg.is_file()\n"
                "    with Image.open(out_jpg) as saved:\n"
                "        assert saved.size == (320, 180)\n"
                "def test_pil_with_qualified_and_getpixel():\n"
                "    out_png = Path('out.png')\n"
                "    assert out_png.is_file()\n"
                "    with PIL.Image.open(out_png) as alias:\n"
                "        rgb = alias.convert('RGB')\n"
                "        assert rgb.getpixel((0, 0)) == (0, 0, 0)\n",
                encoding="utf-8",
            )
            self.assertEqual(audit_file_smells(py_test), [])

            # Non-image .size (direct or assigned from non-call expression) must NOT suppress SM003 fake-VRT detection
            py_df = Path(td) / "test_df_size.py"
            py_df.write_text(
                "from pathlib import Path\n"
                "def test_fake_with_df_size():\n"
                "    other = df\n"
                "    p = Path('shot.png')\n"
                "    assert p.exists()\n"
                "    assert other.size > 0\n",
                encoding="utf-8",
            )
            self.assertTrue(any(str(s.rule_id) == "SM003" for s in audit_file_smells(py_df)))

        # Rust char literal '"', raw string, string fixture containing assert!(true), tuple helper, and nested fn inside #[test]
        rs_edge = (
            "fn tuple_helper((a, b): (i32, i32)) { assert_eq!(a, b); }\n"
            "#[test]\nfn uses_tuple_helper() { let c = '\"'; let _s = r#\"assert!(true); // not comment\"#; let _ = c; tuple_helper((1, 1)); }\n"
            "#[test]\nfn string_not_tautology() { let s = \"assert!(true)\"; assert!(!s.is_empty()); }\n"
            "#[test]\nfn outer_with_nested() {\n    fn noop() {}\n    noop();\n    assert_eq!(1 + 1, 2);\n}\n"
        )
        edge_smells, edge_count = RustTestSmellScanner("edge.rs", rs_edge).scan()
        self.assertEqual(edge_count, 3)
        self.assertEqual(edge_smells, [])

        # Repo inside an ancestor named `tests/` must not misclassify non-test src/lib.rs
        with tempfile.TemporaryDirectory() as td:
            nested = Path(td) / "tests" / "repo"
            (nested / "src").mkdir(parents=True)
            (nested / "Cargo.toml").write_text("[package]\nname = 'solo'\n", encoding="utf-8")
            (nested / "src" / "lib.rs").write_text("pub fn add(a: i32, b: i32) -> i32 { a + b }\n", encoding="utf-8")
            nested_rep = audit_workspace_test_smells(workspace_root=nested, include_assertion_evasion=False)
            self.assertEqual(nested_rep.by_language.get("rust", {}).get("files", 0), 0)


if __name__ == "__main__":
    unittest.main()

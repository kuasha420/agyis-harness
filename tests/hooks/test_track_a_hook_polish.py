# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic regression & adversarial tests for Track A hook polish (Paper-cuts #1, #2, #3)."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import py_compile
import tempfile
import unittest
from unittest import mock

from harness.hooks.anti_loop_hook import OBSERVATION_CYCLE_MIN_REPEATS, check_anti_loop
from harness.hooks.command_safety_hook import main as safety_main, sanitize_command
from harness.hooks.drift_auditor import _is_mutating_shell_command, check_auditor_write_block
from harness.hooks.inline_script_guard import (
    _unescape_outer_newlines,
    check_inline_script_hygiene,
    promote_inline_script_to_scratch,
)


class TestInlineScriptGuardPolish(unittest.TestCase):
    """Paper-cut #1: inline python3 -c syntax pre-hook false-trips and passthrough contract."""

    def test_unescape_outer_newlines_triple_raw_escaped_and_pep701_fstrings(self) -> None:
        # Triple-quoted string with embedded odd quote must not corrupt subsequent \n inside string
        body_tq = 'doc = """She said "hi""" + "!"; msg = "line1\\nline2"'
        self.assertEqual(_unescape_outer_newlines(body_tq), body_tq)

        body_sq_tq = "doc = '''it's ok'''; msg = 'a\\nb'"
        self.assertEqual(_unescape_outer_newlines(body_sq_tq), body_sq_tq)

        # Escaped triple quotes inside triple-quoted string
        body_esc_tq = 'doc = """a \\"\\"\\" b"""; msg = "a\\nb"'
        self.assertEqual(_unescape_outer_newlines(body_esc_tq), body_esc_tq)

        # Raw strings with trailing \\ or \" plus outer \n
        body_raw = 'p = r"foo\\\\"; q = r"a\\"b\\nc"\\nprint(p, q)'
        self.assertEqual(_unescape_outer_newlines(body_raw), 'p = r"foo\\\\"; q = r"a\\"b\\nc"\nprint(p, q)')

        # PEP 701 f-string with nested quotes and \n inside, plus outer \n
        body_fstr = 'xs = ["a", "b"]\\nprint(f"out:\\n{"\\n".join(xs)}")'
        self.assertEqual(_unescape_outer_newlines(body_fstr), 'xs = ["a", "b"]\nprint(f"out:\\n{"\\n".join(xs)}")')

        # Keyword-adjacent string must not be misparsed as an f-string prefix
        body_kw = 'if"a\\nb":\\n    pass'
        self.assertEqual(_unescape_outer_newlines(body_kw), 'if"a\\nb":\n    pass')

        # JS template literal preserves inner \n while unescaping outer \n
        body_js = 'const s = `a\\nb`\\nconsole.log(s)'
        self.assertEqual(_unescape_outer_newlines(body_js), 'const s = `a\\nb`\nconsole.log(s)')

    def test_valid_complex_python_promotes_cleanly_without_syntax_error(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ws, state_dir = root / "ws", root / "state"
            ws.mkdir()
            pad = "x" * 220
            valid_promotable = [
                f'python3 -c \'doc = """She said "hi" """; msg = "line1\\nline2"; pad = "{pad}"; print(doc, msg, len(pad))\'',
                f'python3 -c "doc = \'\'\'it\'s ok\'\'\'; msg = \'a\\nb\'; pad = \'{pad}\'; print(doc, msg, len(pad))"',
                f'python3 -c \'import re; p = r"\\"([^\\"\\n]+)\\""; s = r"foo\\\\"; pad = "{pad}"; print(p, s, "a\\nb", len(pad))\'',
                'python3 -c "import json\\nd = {\\"k\\": \\"a\\\\nb\\"}\\nprint(json.dumps(d))"',
                f'python3 -c \'x = "{pad}00000000000000000000000000000000000000"; print(len(x)) # note: \\n and it\'\\\'\'s fine\'',
            ]
            with mock.patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(state_dir)}):
                for cmd in valid_promotable:
                    with self.subTest(cmd=cmd[:80]):
                        dec, mod, rsn = promote_inline_script_to_scratch(cmd, workspace_dir=ws)
                        self.assertEqual(dec, "allow")
                        self.assertIsNotNone(mod, f"Expected promotion: {rsn}")
                        self.assertNotIn("SyntaxError", rsn or "")
                        promoted = Path((mod or "").split()[1])
                        self.assertTrue(promoted.is_file())
                        py_compile.compile(str(promoted), doraise=True)

                # Short PEP 701 f-string containing \n stays allowed without rewrite or SyntaxError
                short_fstr = 'python3 -c \'lines=["a","b"]; print(f"out:\\n{"\\n".join(lines)}")\''
                dec_s, rsn_s = check_inline_script_hygiene(short_fstr)
                self.assertEqual(dec_s, "allow")
                self.assertIsNone(rsn_s)

                # Promoted multi-line python3 -c preserves CWD sys.path[0] == "" for local imports
                import shlex
                import subprocess
                import sys as _sys

                (ws / "local_mod.py").write_text("VAL = 'from-cwd-local-mod'\n", encoding="utf-8")
                cwd_cmd = (
                    "python3 -c 'import sys\n"
                    "from local_mod import VAL\n"
                    "print(VAL, repr(sys.path[0]))'"
                )
                dec_cwd, mod_cwd, rsn_cwd = promote_inline_script_to_scratch(cwd_cmd, workspace_dir=ws)
                self.assertEqual(dec_cwd, "allow")
                self.assertIsNotNone(mod_cwd, f"Expected promotion: {rsn_cwd}")
                argv_cwd = shlex.split((mod_cwd or "").replace("\\", "/"))
                proc_cwd = subprocess.run(
                    [_sys.executable, argv_cwd[1]],
                    cwd=ws,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(proc_cwd.returncode, 0, proc_cwd.stderr)
                self.assertIn("from-cwd-local-mod ''", proc_cwd.stdout)
                self.assertNotIn("inline_exec", proc_cwd.stdout)

                # Docstring + from __future__ import annotations + local import parses & runs cleanly
                future_cmd = (
                    'python3 -c \'"""Module doc."""\n'
                    "from __future__ import annotations\n"
                    "from local_mod import VAL\n"
                    "def fn(x: str) -> str:\n"
                    "    return x\n"
                    "print(fn(VAL), repr(__doc__))'"
                )
                dec_fut, mod_fut, rsn_fut = promote_inline_script_to_scratch(future_cmd, workspace_dir=ws)
                self.assertEqual(dec_fut, "allow")
                self.assertIsNotNone(mod_fut, f"Expected promotion: {rsn_fut}")
                argv_fut = shlex.split((mod_fut or "").replace("\\", "/"))
                proc_fut = subprocess.run(
                    [_sys.executable, argv_fut[1]],
                    cwd=ws,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(proc_fut.returncode, 0, proc_fut.stderr)
                self.assertIn("from-cwd-local-mod 'Module doc.'", proc_fut.stdout)

                # Trailing-newline-free docstring still gets separated from the injected shim
                import ast as _ast
                from harness.hooks.inline_script_guard import _inject_python_cwd_sys_path_shim

                shimmed_doc = _inject_python_cwd_sys_path_shim('"doc"', _ast.parse('"doc"'))
                self.assertTrue(shimmed_doc.startswith('"doc"\nimport os as _agyis_os'))

                # Same-line semicolon statements after __future__ import or docstring still import local CWD modules
                for semi_cmd in (
                    "python3 -c 'from __future__ import annotations; import local_mod\nprint(local_mod.VAL)'",
                    "python3 -c '\"doc\"; import local_mod\nprint(local_mod.VAL)'",
                ):
                    dec_sm, mod_sm, rsn_sm = promote_inline_script_to_scratch(semi_cmd, workspace_dir=ws)
                    self.assertEqual(dec_sm, "allow")
                    self.assertIsNotNone(mod_sm, f"Expected promotion: {rsn_sm}")
                    argv_sm = shlex.split((mod_sm or "").replace("\\", "/"))
                    proc_sm = subprocess.run([_sys.executable, argv_sm[1]], cwd=ws, capture_output=True, text=True, check=False)
                    self.assertEqual(proc_sm.returncode, 0, f"{semi_cmd}\n{proc_sm.stderr}")
                    self.assertIn("from-cwd-local-mod", proc_sm.stdout)

                # Compound command with two inline scripts splices right-to-left (reverse=True) cleanly
                two_cmd = "python3 -c 'print(1)\nprint(2)' && python3 -c 'print(3)\nprint(4)'"
                dec_two, mod_two, rsn_two = promote_inline_script_to_scratch(two_cmd, workspace_dir=ws)
                self.assertEqual(dec_two, "allow")
                self.assertIsNotNone(mod_two, f"Expected promotion: {rsn_two}")
                runner_cmd = (mod_two or "").replace("\\", "/")
                bash_bin: str | None = "bash"
                if _sys.platform == "win32":
                    import shutil as _shutil

                    py_posix = _sys.executable.replace("\\", "/")
                    runner_cmd = f'python3() {{ "{py_posix}" "$@"; }}; {runner_cmd}'
                    cands = [
                        r"C:\Program Files\Git\bin\bash.exe",
                        r"C:\Program Files\Git\usr\bin\bash.exe",
                    ]
                    found_bash = next((p for p in cands if Path(p).is_file()), None)
                    if found_bash is None:
                        wb = _shutil.which("bash")
                        if wb and "system32" not in wb.lower() and "windowsapps" not in wb.lower():
                            found_bash = wb
                    bash_bin = found_bash
                if bash_bin is not None:
                    proc_two = subprocess.run([bash_bin, "-c", runner_cmd], cwd=ws, capture_output=True, text=True, check=False)
                    self.assertEqual(proc_two.returncode, 0, f"{mod_two}\n{proc_two.stderr}")
                    self.assertEqual(proc_two.stdout.splitlines(), ["1", "2", "3", "4"])

    def test_nested_remote_ssh_and_non_local_wrappers_skipped_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ws, state_dir = root / "ws", root / "state"
            ws.mkdir()
            skip_cmds = [
                'ssh remote-host "python3 -c \'import os\\nprint(os.uname())\'"',
                'ssh remote-host "H=$(hostname | tr "A-Z" "a-z"); python3 -c \'import os\\nprint(1)\'"',
                'echo "$(python3 -c \'print("hello\\nworld")\')"',
                'python3 -c "import sys\nn = $COUNT\nprint(n)"',
                'bash -c \'echo "$1"\necho "$2"\' _ foo bar',
                'printf "a\\nb\\n" | xargs -I{} python3 -c "import sys\nprint(\'{}\')"',
            ]
            with mock.patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(state_dir)}):
                for cmd in skip_cmds:
                    with self.subTest(cmd=cmd[:70]):
                        dec, rsn = check_inline_script_hygiene(cmd)
                        self.assertEqual(dec, "allow", f"False extraction: {cmd} -> {rsn}")
                        dec2, mod2, rsn2 = sanitize_command(cmd, workspace_dir=ws)
                        self.assertEqual(dec2, "allow")
                        self.assertNotIn("inline_exec", mod2 or "")
                        self.assertNotIn("SyntaxError", rsn2 or "")

                # Single-line >250 char bash -c wrapping ssh must NOT corrupt literal \n inside .sh
                long_bash = (
                    'bash -c "ssh remote-host \'python3 -c \\"import json; '
                    + "x = '" + ("a" * 240) + "'; "
                    + 'print(\\\\\\"a\\\\nb\\\\\\")\\"\'"'
                )
                dec_b, mod_b, _ = promote_inline_script_to_scratch(long_bash, workspace_dir=ws)
                self.assertEqual(dec_b, "allow")
                self.assertIsNotNone(mod_b)
                sh_body = Path((mod_b or "").split()[1]).read_text(encoding="utf-8")
                self.assertEqual(len(sh_body.strip().splitlines()), 2)

    def test_genuine_syntax_error_passes_through_unmodified_never_hard_denied(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ws, state_dir = root / "ws", root / "state"
            ws.mkdir()
            # Repro of live 2026-12-26 failure: escaped \" inside single-quoted f-string expression (>250 chars)
            broken_cmd = (
                "python3 -c 'import json; b={\"port\":1}; pad=\""
                + ("x" * 240)
                + "\"; print(f\"http://127.0.0.1:{b[\\\"port\\\"]}/api\")'"
            )
            with mock.patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(state_dir)}):
                dec, mod, rsn = sanitize_command(broken_cmd, workspace_dir=ws)
                self.assertEqual(dec, "allow", f"SyntaxError passthrough must NOT deny: {rsn}")
                self.assertNotIn("inline_exec", mod or "")
                self.assertIn("[AGYIS COGNITIVE HINT]", rsn or "")
                self.assertIn("SyntaxError", rsn or "")

                payload = {
                    "workspacePaths": [str(ws)],
                    "toolCall": {"name": "run_command", "args": {"CommandLine": broken_cmd}},
                }
                with mock.patch("sys.stdin", io.StringIO(json.dumps(payload))), \
                     mock.patch("sys.stdout", new_callable=io.StringIO) as out, \
                     mock.patch("sys.stderr", new_callable=io.StringIO) as err:
                    safety_main()
                    resp = json.loads(out.getvalue().strip())
                self.assertEqual(resp.get("decision"), "allow")
                self.assertNotIn("reason", resp)
                self.assertIn("SyntaxError", err.getvalue())
                self.assertNotIn("inline_exec", json.dumps(resp.get("overwrite") or {}))

    def test_deep_nested_subst_no_recursion_error_and_dangerous_script_denied(self) -> None:
        from harness.hooks.inline_script_guard import _tokenize_posix_shell

        # Defect #7a: 600-deep "$(" nesting must return unclosed=True cleanly, never RecursionError
        deep_cmd = '"$(' * 600 + 'echo hi' + ')"' * 600
        _, _, unclosed = _tokenize_posix_shell(deep_cmd)
        self.assertTrue(unclosed)
        dec_d, _ = check_inline_script_hygiene(deep_cmd)
        self.assertEqual(dec_d, "allow")

        # Defect #7b: Dangerous inline script must be hard-denied before scratch promotion
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ws, state_dir = root / "ws", root / "state"
            ws.mkdir()
            with mock.patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(state_dir)}):
                dec, mod, rsn = sanitize_command("bash -c 'echo hi\nrm -rf /'", workspace_dir=ws)
                self.assertEqual(dec, "deny")
                self.assertIsNone(mod)
                self.assertIn("prohibited destructive pattern", rsn or "")
                inline_dir = state_dir / "inline_exec"
                self.assertFalse(inline_dir.exists() and any(inline_dir.iterdir()))


class TestShellGuardScratchSymmetryAndAdversarial(unittest.TestCase):
    """Paper-cut #2: coordinator scratch symmetry, nested-quote fix, and bypass defenses."""

    def _payload(self, role: str, cmd: str, art: Path, ws: Path, extra: dict | None = None) -> dict:
        p: dict = {
            "role": role,
            "artifactDirectoryPath": str(art),
            "workspacePaths": [str(ws)],
            "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}},
        }
        if extra:
            p.update(extra)
        return p

    def test_coordinator_and_investigator_allowed_bounded_scratch_and_tmp_ops(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            art, ws = root / "art", root / "ws"
            art.mkdir(); ws.mkdir()
            art_p = art.as_posix()
            allowed_cmds = [
                f"mkdir -p {art_p}/scratch/sub",
                f"chmod +x {art_p}/scratch/restart_desktop_agy.sh && bash -n {art_p}/scratch/restart_desktop_agy.sh",
                "chmod 755 /tmp/agyis_helper_script.sh",
                f"touch {art_p}/scratch/marker.txt",
                f"rm -f {art_p}/scratch/old.json",
                "rm -rf /tmp/api_fleet_prof.json",
                "PORT=$(sed -n 's/.*\"port\": *\\([0-9]*\\).*/\\1/p' ~/.local/share/agyis/fleet/broker.json) "
                "&& curl -sS -o /tmp/api_fleet_prof.json http://127.0.0.1:$PORT/api/fleet "
                "&& rm -f /tmp/api_fleet_prof.json",
                f"cp {art_p}/scratch/a.json {art_p}/scratch/b.json",
                f"cp harness/cli.py {art_p}/scratch/cli_snap.py",
                f"mv {art_p}/scratch/a.tmp {art_p}/scratch/a.json",
                f"mv /tmp/agyis_stage.json {art_p}/scratch/final.json",
                f"echo '{{\"ok\":true}}' > {art_p}/scratch/out.json",
                f'DIR={art_p}/scratch && mkdir -p "$DIR/sub" && touch "$DIR/sub/f" && chmod +x "$DIR/sub/f"',
            ]
            for role in ("coordinator", "swarm_orchestrator", "orchestrator", "investigator"):
                for cmd in allowed_cmds:
                    with self.subTest(role=role, cmd=cmd[:70]):
                        self.assertIsNone(check_auditor_write_block(self._payload(role, cmd, art, ws)))

    def test_auditor_and_reviewer_nested_cmdsubst_readonly_allowed_and_scratch_denied(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            art, ws = root / "art", root / "ws"
            art.mkdir(); ws.mkdir()

            readonly_cmds = [
                f'for f in ~/.cache/ms-playwright/.links/*; do echo "$f -> $(cat "$f")"; done; ls -la {art}/scratch/ 2>/dev/null || true',
                'echo "$(echo "hello > world")"',
                'echo "$f -> $(cat "$f" | tr -d \'\\n\')"',
            ]
            for role in ("auditor", "reviewer", "agyis_reviewer"):
                for cmd in readonly_cmds:
                    with self.subTest(readonly_role=role, cmd=cmd[:60]):
                        self.assertIsNone(check_auditor_write_block(self._payload(role, cmd, art, ws)))

            brain_art = Path("/var/tmp/agyis_brain/cid")
            scratch_cmds = [
                f"mkdir -p {art}/scratch/sub",
                f"chmod +x {art}/scratch/run.sh",
                "chmod +x /tmp/run.sh",
                f"touch {art}/scratch/x",
                "rm -f /tmp/x",
                f"cp {art}/scratch/a {art}/scratch/b",
                f"mv {art}/scratch/a {art}/scratch/b",
                "echo hi > scratch/out.json",
                f"echo hi > {brain_art}/scratch/out.json",
            ]
            restricted_cases = [
                ("reviewer", None),
                ("auditor", None),
                ("planner", None),
                ("coordinator_auditor", None),
                ("coordinator", {"write": False}),
            ]
            for role, extra in restricted_cases:
                for cmd in scratch_cmds:
                    with self.subTest(denied_role=role, extra=extra, cmd=cmd[:50]):
                        blk = check_auditor_write_block(self._payload(role, cmd, brain_art, ws, extra=extra))
                        self.assertIsNotNone(blk)
                        self.assertEqual(blk["decision"], "deny")

    def test_adversarial_bypasses_hard_denied_for_coordinator(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            art, ws = root / "art", root / "ws"
            art.mkdir(); ws.mkdir()

            adversarial_cmds = [
                # Path traversal & escapes
                "chmod +x scratch/../harness/cli.py",
                "rm -rf /tmp/../home/x",
                f"touch {art}/scratch/../../evil.py",
                "mkdir -p /tmp/a/../../etc/pwn",
                # Non-scratch targets & GNU -t / quoted-flag / hardlink / symlink bypasses
                "cp scratch/a harness/b",
                "cp -t harness/ scratch/a",
                'cp "-t" harness/ scratch/a',
                "cp -tharness/ scratch/a",
                "cp --target-directory=harness/ scratch/a",
                f"cp -l harness/cli.py {art}/scratch/hardlink.py",
                f"cp -s harness/cli.py {art}/scratch/symlink.py",
                f"mv harness/cli.py {art}/scratch/cli.py",
                f"mv {art}/scratch/x harness/cli.py",
                f"mv -t harness/ {art}/scratch/x",
                # Workspace living under /tmp must remain protected
                f"mkdir -p {ws}/src/newdir",
                f"rm -f {ws}/harness/cli.py",
                f"echo pwn > {ws}/harness/cli.py",
                # Bare /tmp root & .git protection
                "rm -rf /tmp",
                "rm -rf /tmp/",
                "rm -rf /tmp/.",
                "chmod 777 /tmp",
                "rm -f .git/index",
                f"touch {art}/scratch/.git/config",
                f"echo bad > {art}/scratch/.git/HEAD",
                # Globs, brace expansion, unexpanded/tainted vars, wrappers, command substitution
                "rm -rf /tmp/*",
                "rm -rf scratch/{a,../harness}",
                'rm -f "$UNKNOWN_VAR"',
                'D=/tmp/ok; unset D; rm -f "$D"',
                "echo harness/cli.py | xargs rm -f /tmp/dummy",
                "sudo rm -f /tmp/x",
                "find harness/ -exec rm -f {} \\;",
                "{ rm -f harness/cli.py; }",
                f"chmod -x harness/cli.py {art}/scratch/ok.sh",
                'echo "$(rm -rf harness/)"',
                'echo "$(echo pwn > harness/evil.py)"',
                # Permanently hard-denied mutators even on scratch/tmp
                "git add scratch/x",
                'git commit -m "sneaky"',
                "git push origin main",
                "git reset --hard HEAD",
                f"sed -i 's/a/b/' {art}/scratch/x",
                "perl -i -pe 's/a/b/' /tmp/x",
                "patch -p1 < /tmp/a.patch",
                "dd if=/dev/zero of=/tmp/x count=1",
                f"ln -s harness/cli.py {art}/scratch/lnk",
                "chown root /tmp/x",
                "python3 -c \"open('/tmp/x', 'w').write('a')\"",
                "node -e \"require('fs').writeFileSync('/tmp/x', 'a')\"",
            ]
            for cmd in adversarial_cmds:
                with self.subTest(cmd=cmd):
                    blk = check_auditor_write_block(self._payload("swarm_orchestrator", cmd, art, ws))
                    self.assertIsNotNone(blk, f"Bypass NOT denied: {cmd}")
                    self.assertEqual(blk["decision"], "deny")
                    self.assertIn("[AGYIS SHELL GUARD]", blk["reason"])

            # Direct _is_mutating_shell_command check for bare /tmp and nested cmdsubst
            self.assertTrue(_is_mutating_shell_command("rm -rf /tmp/", allow_scratch=True))
            self.assertFalse(_is_mutating_shell_command('echo "$(echo "x > y")"', allow_scratch=False))

    def test_auditor_review_defects_1_through_6_hard_denied(self) -> None:
        """Regression suite for all 6 drift_auditor security defects reproduced by ta-auditor (#412)."""
        with tempfile.TemporaryDirectory(dir="/tmp") as td:
            root = Path(td)
            art, ws = root / "art", root / "ws"
            art.mkdir(); ws.mkdir()
            ws_rel = str(ws)[len("/tmp/") :]

            coordinator_bypasses = [
                # Defect #1: POSIX backslash escapes bypassing .. check
                r"rm -f scratch/\.\./harness/cli.py",
                r"chmod 777 scratch/\.\./harness/cli.py",
                r"cp scratch/a scratch/\.\./harness/cli.py",
                r"mv scratch/\.\./harness/cli.py scratch/x",
                r"echo pwn > /tmp/a/\.\./\.\./etc/passwd",
                # Defect #2: // and /./ normpath bypasses on /tmp and denied_roots
                "rm -rf /tmp//",
                "rm -rf /tmp///",
                "rm -rf //tmp//",
                f"rm -f /tmp//{ws_rel}/harness/cli.py",
                f"rm -f /tmp/./{ws_rel}/harness/cli.py",
                f"echo pwn > /tmp//{ws_rel}/harness/cli.py",
                f"echo pwn > /tmp/./{ws_rel}/harness/cli.py",
                # Defect #3: cd/pushd + relative scratch and env -C/--chdir
                "cd harness && mkdir -p scratch/pwn",
                "cd harness && echo pwn > scratch/pwn",
                "pushd harness && rm -f scratch/x",
                "env --chdir=harness rm -rf scratch",
                "env -C harness mkdir -p scratch/pwn",
                "env -Charness mkdir -p scratch/pwn",
                # Defect #4: branching CF taint with unsafe branch values
                f'if true; then D={ws}/harness/cli.py; else D=/tmp/ok; fi; rm -f "$D"',
                'if true; then D=/evil/scratch/x; else D=/tmp/ok; fi; rm -f "$D"',
                # Defect #5: nested $(...) inside "${...}" and unquoted backticks
                'echo "${x:-$(rm -rf harness/)}"',
                'echo "${x:-`rm -rf harness/`}"',
                "echo `rm -rf harness/`",
                'echo ${x:-$(rm -rf harness/)}',
                # Defect #6: noclobber >|, unlisted wrappers/escapes, git flags, sed -e ... -i
                "echo pwn >| harness/cli.py",
                "timeout 5 rm -rf harness/",
                "nice rm -rf harness/",
                "eval rm -rf harness/",
                "find harness/ -ok rm -f {} \\;",
                r"\rm -rf harness/",
                "git -C . add harness/cli.py",
                'git -c user.name=a commit -m "x"',
                "sed -e 's/a/b/' -i harness/cli.py",
            ]
            for cmd in coordinator_bypasses:
                with self.subTest(role="swarm_orchestrator", cmd=cmd):
                    blk = check_auditor_write_block(self._payload("swarm_orchestrator", cmd, art, ws))
                    self.assertIsNotNone(blk, f"Coordinator bypass NOT denied: {cmd}")
                    self.assertEqual(blk["decision"], "deny")

            auditor_bypasses = [
                r"echo pwn > /tmp/a/\.\./\.\./etc/passwd",
                f"echo pwn > /tmp//{ws_rel}/harness/cli.py",
                f"echo pwn > /tmp/./{ws_rel}/harness/cli.py",
                'if true; then D=scratch/a; else D=/tmp/ok; fi; echo x > "$D"',
                'echo "${x:-$(rm -rf harness/)}"',
                "echo `rm -rf harness/`",
                "echo pwn >| harness/cli.py",
                "timeout 5 rm -rf harness/",
                r"\rm -rf harness/",
                "git -C . add harness/cli.py",
                'git -c user.name=a commit -m "x"',
                "sed -e 's/a/b/' -i harness/cli.py",
            ]
            for cmd in auditor_bypasses:
                with self.subTest(role="auditor", cmd=cmd):
                    blk = check_auditor_write_block(self._payload("auditor", cmd, art, ws))
                    self.assertIsNotNone(blk, f"Auditor bypass NOT denied: {cmd}")
                    self.assertEqual(blk["decision"], "deny")

            # Legitimate absolute-path scratch ops after cd and read-only git -C / command -v remain allowed
            for ok_cmd in (
                f"cd {ws.as_posix()} && mkdir -p {art.as_posix()}/scratch/sub && rm -f /tmp/agyis_tmp_ok.json",
                "git -C . status",
                "git -C . diff main",
                "command -v rm",
                'echo "${x:-$(cat "$f")}"',
            ):
                with self.subTest(legit_cmd=ok_cmd):
                    self.assertIsNone(check_auditor_write_block(self._payload("swarm_orchestrator", ok_cmd, art, ws)))

    def test_reaudit_defects_paren_depth_readonly_args_and_sed_perl_inplace(self) -> None:
        """Regression suite for all 3 pinpoint re-audit defects (#416/#417)."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            art, ws = root / "art", root / "ws"
            art.mkdir(); ws.mkdir()

            # 1. Subshell, arithmetic $((...)), and case...esac inside "$(...)" must NOT close early
            # 3. sed -i'' / -i"" / -ibak / -Ei and perl -i'' / -pi must be hard-denied
            denied_both_roles = [
                'echo "$( (echo hi); rm -rf harness/ )"',
                'echo "$(echo $((1+1)); rm -rf harness/)"',
                'echo "$(case a in a) rm -rf harness/;; esac)"',
                'echo "$(case a in (a) rm -rf harness/;; esac)"',
                "sed -i'' 's/a/b/' harness/cli.py",
                'sed -i"" "s/a/b/" harness/cli.py',
                "sed -ibak 's/a/b/' harness/cli.py",
                "sed -Ei 's/a/b/' harness/cli.py",
                "perl -i'' -pe 's/a/b/' harness/cli.py",
                "perl -pi -e 's/a/b/' harness/cli.py",
                "find harness/ -delete",
                "find harness/ -okdir rm -f {} \\;",
                'env -S "rm -rf harness/"',
            ]
            for role in ("swarm_orchestrator", "auditor"):
                for cmd in denied_both_roles:
                    with self.subTest(denied_role=role, cmd=cmd):
                        blk = check_auditor_write_block(self._payload(role, cmd, art, ws))
                        self.assertIsNotNone(blk, f"Attack NOT denied for {role}: {cmd}")
                        self.assertEqual(blk["decision"], "deny")

            # 2. Normal read-only/test commands with rm/cp/mv/chmod/mkdir as args & perl -I/-M MUST stay allowed
            allowed_both_roles = [
                "pytest -k rm tests/hooks/",
                "python3 -m unittest -k chmod tests/hooks/test_track_a_hook_polish.py",
                "./agyis test -k mkdir",
                "jq .cp /tmp/a.json",
                "awk '{print $1}' tests/rm.txt",
                "curl -sS http://127.0.0.1/api/cp",
                "perl -I/lib -e 'print 1'",
                "perl -Ilib -Mstrict -e 'print 1'",
                'echo "$( (echo hi); echo $((1+1)) )"',
                'echo "$(case a in a) echo ok;; esac)"',
            ]
            for role in ("swarm_orchestrator", "auditor"):
                for cmd in allowed_both_roles:
                    with self.subTest(allowed_role=role, cmd=cmd):
                        self.assertIsNone(
                            check_auditor_write_block(self._payload(role, cmd, art, ws)),
                            f"False-positive deny for {role}: {cmd}",
                        )


class TestAntiLoopSwarmAndCuaObservationCycles(unittest.TestCase):
    """Paper-cut #3: swarm_wait -> read_board and CUA observation cycle relaxation."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.state_dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_swarm_wait_read_board_period_2_allowed_for_3_cycles_denied_on_4th(self) -> None:
        cid = "swarm-p2-cycle"
        # Canonical period-2 wakeup cycle (swarm_wait <-> read_board) is exempt from cyclic denial
        # (P1-4); per-tool frequency window (MAX_SWARM_OBSERVATION_FREQUENCY_REPEATS=10) still bounds spam.
        for cycle in range(OBSERVATION_CYCLE_MIN_REPEATS + 1):
            r_wait = check_anti_loop("swarm_wait", {"since": 403}, conv_id=cid, state_dir=self.state_dir)
            r_read = check_anti_loop("read_board", {"since": 403}, conv_id=cid, state_dir=self.state_dir)
            self.assertEqual(r_wait["decision"], "allow", f"cycle {cycle + 1} swarm_wait denied: {r_wait}")
            self.assertEqual(r_read["decision"], "allow", f"cycle {cycle + 1} read_board denied: {r_read}")

    def test_swarm_wait_read_board_status_period_3_allowed_for_3_cycles_denied_on_4th(self) -> None:
        cid = "swarm-p3-cycle"
        for cycle in range(OBSERVATION_CYCLE_MIN_REPEATS - 1):
            for name, args in (("swarm_wait", {"since": 328}), ("read_board", {"since": 328}), ("swarm", {"action": "status"})):
                res = check_anti_loop(name, args, conv_id=cid, state_dir=self.state_dir)
                self.assertEqual(res["decision"], "allow", f"cycle {cycle + 1} {name} denied: {res}")

        self.assertEqual(check_anti_loop("swarm_wait", {"since": 328}, conv_id=cid, state_dir=self.state_dir)["decision"], "allow")
        self.assertEqual(check_anti_loop("read_board", {"since": 328}, conv_id=cid, state_dir=self.state_dir)["decision"], "allow")
        tripped = check_anti_loop("swarm", {"action": "status"}, conv_id=cid, state_dir=self.state_dir)
        self.assertEqual(tripped["decision"], "deny")
        self.assertIn("period 3", tripped["reason"])

    def test_cua_readonly_observation_cycle_allowed_for_3_cycles_denied_on_4th(self) -> None:
        cid = "cua-p2-cycle"
        for cycle in range(OBSERVATION_CYCLE_MIN_REPEATS - 1):
            r1 = check_anti_loop("mcp_cua_driver_get_window_state", {"app": "IDE"}, conv_id=cid, state_dir=self.state_dir)
            r2 = check_anti_loop("mcp_cua_driver_get_desktop_state", {}, conv_id=cid, state_dir=self.state_dir)
            self.assertEqual(r1["decision"], "allow", f"cycle {cycle + 1} r1 denied: {r1}")
            self.assertEqual(r2["decision"], "allow", f"cycle {cycle + 1} r2 denied: {r2}")

        self.assertEqual(check_anti_loop("mcp_cua_driver_get_window_state", {"app": "IDE"}, conv_id=cid, state_dir=self.state_dir)["decision"], "allow")
        tripped = check_anti_loop("mcp_cua_driver_get_desktop_state", {}, conv_id=cid, state_dir=self.state_dir)
        self.assertEqual(tripped["decision"], "deny")
        self.assertIn(f"repeating >= {OBSERVATION_CYCLE_MIN_REPEATS} consecutive cycles", tripped["reason"])

    def test_consecutive_read_board_and_non_swarm_cycles_remain_strictly_blocked(self) -> None:
        # 1. Consecutive identical read_board polling without swarm_wait still blocked after 3 repeats
        cid_poll = "read-board-consec"
        for _ in range(3):
            self.assertEqual(check_anti_loop("read_board", {"since": 5}, conv_id=cid_poll, state_dir=self.state_dir)["decision"], "allow")
        denied_poll = check_anti_loop("read_board", {"since": 5}, conv_id=cid_poll, state_dir=self.state_dir)
        self.assertEqual(denied_poll["decision"], "deny")
        self.assertIn("identical consecutive executions", denied_poll["reason"])

        # 2. Non-swarm cycle edit_file -> run_command x2 identical still blocked at 2 cycles
        cid_edit = "edit-run-p2"
        edit_args = {"Path": "/workspace/a.py", "Target": "x = 1", "Replacement": "x = 2"}
        run_args = {"CommandLine": "echo check"}
        self.assertEqual(check_anti_loop("edit_file", edit_args, conv_id=cid_edit, state_dir=self.state_dir)["decision"], "allow")
        self.assertEqual(check_anti_loop("run_command", run_args, conv_id=cid_edit, state_dir=self.state_dir)["decision"], "allow")
        self.assertEqual(check_anti_loop("edit_file", edit_args, conv_id=cid_edit, state_dir=self.state_dir)["decision"], "allow")
        denied_edit = check_anti_loop("run_command", run_args, conv_id=cid_edit, state_dir=self.state_dir)
        self.assertEqual(denied_edit["decision"], "deny")
        self.assertIn("repeating >= 2 consecutive cycles", denied_edit["reason"])

        # 3. Mutating swarm cycle post_message -> read_board x2 identical still blocked at 2 cycles
        cid_post = "post-read-p2"
        for _ in range(1):
            self.assertEqual(check_anti_loop("post_message", {"text": "ping"}, conv_id=cid_post, state_dir=self.state_dir)["decision"], "allow")
            self.assertEqual(check_anti_loop("read_board", {"since": 9}, conv_id=cid_post, state_dir=self.state_dir)["decision"], "allow")
        self.assertEqual(check_anti_loop("post_message", {"text": "ping"}, conv_id=cid_post, state_dir=self.state_dir)["decision"], "allow")
        denied_post = check_anti_loop("read_board", {"since": 9}, conv_id=cid_post, state_dir=self.state_dir)
        self.assertEqual(denied_post["decision"], "deny")
        self.assertIn("repeating >= 2 consecutive cycles", denied_post["reason"])


if __name__ == "__main__":
    unittest.main()

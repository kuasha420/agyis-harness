# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Pure-stdlib Windows Task Scheduler (`schtasks.exe`) service management."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Any, Dict, List, Optional, Sequence, Tuple
from xml.sax.saxutils import escape as xml_escape

from harness.utils import theme

TASK_FOLDER = r"\Agyis"
SYNC_TASK_NAME = r"\Agyis\TelemetrySync"
UPGRADE_TASK_NAME = r"\Agyis\AutoUpgrade"
WATCHTOWER_TASK_NAME = r"\Agyis\Watchtower"

VALID_SCHEDULES = frozenset({"ONLOGON", "MINUTE", "HOURLY", "DAILY", "WEEKLY"})

_STATUS_RE = re.compile(r"^\s*Status:\s*(.+?)\s*$", re.IGNORECASE | re.MULTILINE)
_LAST_RESULT_RE = re.compile(r"^\s*Last Result:\s*(-?\d+)\s*$", re.IGNORECASE | re.MULTILINE)
_NEXT_RUN_RE = re.compile(r"^\s*Next Run Time:\s*(.+?)\s*$", re.IGNORECASE | re.MULTILINE)


def is_schtasks_available() -> bool:
    """Return True when running on Windows with `schtasks.exe` available."""
    return sys.platform == "win32" and bool(shutil.which("schtasks"))


def quote_schtasks_token(value: str) -> str:
    """Quote a Windows command token when it contains whitespace or double quotes."""
    if not value:
        return '""'
    if any(ch.isspace() or ch == '"' for ch in value):
        out: List[str] = []
        backslashes = 0
        for ch in value:
            if ch == "\\":
                backslashes += 1
            elif ch == '"':
                out.append("\\" * (backslashes * 2 + 1))
                out.append('"')
                backslashes = 0
            else:
                out.append("\\" * backslashes)
                out.append(ch)
                backslashes = 0
        # Double trailing backslashes so they never escape the closing quote.
        out.append("\\" * (backslashes * 2))
        return f'"{"".join(out)}"'
    return value


def _split_leading_executable(action_cmd: str) -> Tuple[str, str]:
    """Split a `/TR` command string into `(command, arguments)`."""
    text = (action_cmd or "").strip()
    if not text:
        return "", ""
    if text[0] == '"':
        idx = 1
        while idx < len(text):
            if text[idx] == '"' and (idx == 0 or text[idx - 1] != "\\"):
                return text[1:idx], text[idx + 1 :].strip()
            idx += 1
        return text[1:], ""
    parts = text.split(None, 1)
    if len(parts) == 1:
        return parts[0], ""
    return parts[0], parts[1].strip()


def _resolve_current_user_id() -> str:
    """Return `DOMAIN\\Username` (or `Username`) from environment variables."""
    username = os.environ.get("USERNAME") or os.environ.get("USER") or ""
    domain = os.environ.get("USERDOMAIN") or ""
    if username and domain:
        return f"{domain}\\{username}"
    return username


def build_onlogon_task_xml(
    task_name: str,
    action_cmd: str,
    *,
    user_id: Optional[str] = None,
    working_dir: Optional[str] = None,
) -> str:
    """Build a least-privilege user-scoped Task Scheduler XML for `ONLOGON` tasks.

    Windows 10/11 blocks unprivileged `schtasks /Create /SC ONLOGON` calls with
    Access Denied; registering via `/XML` with `<RunLevel>LeastPrivilege</RunLevel>`
    and a user-scoped `<LogonTrigger><UserId>...</UserId>` succeeds without elevation.
    """
    command, arguments = _split_leading_executable(action_cmd)
    resolved_user = user_id if user_id is not None else _resolve_current_user_id()
    user_block = f"      <UserId>{xml_escape(resolved_user)}</UserId>\n" if resolved_user else ""
    args_block = f"      <Arguments>{xml_escape(arguments)}</Arguments>\n" if arguments else ""
    cwd_block = f"      <WorkingDirectory>{xml_escape(str(working_dir))}</WorkingDirectory>\n" if working_dir else ""
    uri_esc = xml_escape(str(task_name))
    cmd_esc = xml_escape(command)
    return (
        '<?xml version="1.0" encoding="UTF-16"?>\n'
        '<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">\n'
        '  <RegistrationInfo>\n'
        f'    <URI>{uri_esc}</URI>\n'
        '  </RegistrationInfo>\n'
        '  <Triggers>\n'
        '    <LogonTrigger>\n'
        f'{user_block}'
        '      <Enabled>true</Enabled>\n'
        '    </LogonTrigger>\n'
        '  </Triggers>\n'
        '  <Principals>\n'
        '    <Principal id="Author">\n'
        f'{user_block}'
        '      <LogonType>InteractiveToken</LogonType>\n'
        '      <RunLevel>LeastPrivilege</RunLevel>\n'
        '    </Principal>\n'
        '  </Principals>\n'
        '  <Settings>\n'
        '    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>\n'
        '    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>\n'
        '    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>\n'
        '    <StartWhenAvailable>true</StartWhenAvailable>\n'
        '    <Enabled>true</Enabled>\n'
        '  </Settings>\n'
        '  <Actions Context="Author">\n'
        '    <Exec>\n'
        f'      <Command>{cmd_esc}</Command>\n'
        f'{args_block}'
        f'{cwd_block}'
        '    </Exec>\n'
        '  </Actions>\n'
        '</Task>\n'
    )


def format_task_action(executable: str, args: Sequence[str] = ()) -> str:
    """Build a safely quoted Task Scheduler `/TR` command string."""
    parts = [quote_schtasks_token(str(executable))]
    parts.extend(quote_schtasks_token(str(arg)) for arg in args)
    return " ".join(parts)


def resolve_agyis_command(
    sub_args: Sequence[str],
    *,
    python_bin: Optional[str] = None,
    agyis_bin: Optional[str] = None,
) -> Tuple[str, str]:
    """Return `(task_action_cmd, executable)` for an Agyis scheduled task."""
    if python_bin:
        return format_task_action(python_bin, ["-m", "harness.cli", *sub_args]), python_bin
    if agyis_bin:
        return format_task_action(agyis_bin, list(sub_args)), agyis_bin
    discovered = shutil.which("agyis")
    if discovered:
        return format_task_action(discovered, list(sub_args)), discovered
    py_path = sys.executable or "python.exe"
    return format_task_action(py_path, ["-m", "harness.cli", *sub_args]), py_path


def build_create_cmd(
    task_name: str,
    action_cmd: str,
    *,
    schedule: str = "ONLOGON",
    start_time: Optional[str] = None,
    modifier: Optional[int] = None,
    xml_path: Optional[str] = None,
    force: bool = True,
) -> List[str]:
    """Build a `schtasks /Create` argv list."""
    if xml_path is not None:
        cmd = ["schtasks", "/Create", "/TN", str(task_name), "/XML", str(xml_path)]
        if force:
            cmd.append("/F")
        return cmd
    sched = schedule.strip().upper()
    if sched not in VALID_SCHEDULES:
        raise ValueError(f"Unsupported schtasks schedule '{schedule}'. Expected one of: {sorted(VALID_SCHEDULES)}")
    cmd = ["schtasks", "/Create", "/TN", str(task_name), "/TR", str(action_cmd), "/SC", sched]
    if modifier is not None:
        cmd.extend(["/MO", str(int(modifier))])
    if start_time is not None:
        cmd.extend(["/ST", str(start_time)])
    if force:
        cmd.append("/F")
    return cmd


def build_delete_cmd(task_name: str, *, force: bool = True) -> List[str]:
    """Build a `schtasks /Delete` argv list."""
    cmd = ["schtasks", "/Delete", "/TN", str(task_name)]
    if force:
        cmd.append("/F")
    return cmd


def build_query_cmd(task_name: str, *, verbose: bool = True) -> List[str]:
    """Build a `schtasks /Query` argv list."""
    cmd = ["schtasks", "/Query", "/TN", str(task_name), "/FO", "LIST"]
    if verbose:
        cmd.append("/V")
    return cmd


def build_run_cmd(task_name: str) -> List[str]:
    """Build a `schtasks /Run` argv list."""
    return ["schtasks", "/Run", "/TN", str(task_name)]


def build_end_cmd(task_name: str) -> List[str]:
    """Build a `schtasks /End` argv list."""
    return ["schtasks", "/End", "/TN", str(task_name)]


def _is_task_missing_err(text: str) -> bool:
    low = (text or "").lower()
    return any(
        tok in low
        for tok in (
            "cannot find the file specified",
            "cannot find the path specified",
            "does not exist",
            "task not found",
            "cannot find",
        )
    )


def run_schtasks(
    args: Sequence[str],
    *,
    timeout: float = 15.0,
    dry_run: bool = False,
) -> subprocess.CompletedProcess[str]:
    """Invoke `schtasks.exe` with `stdin=DEVNULL` and bounded timeout."""
    argv = list(args)
    if not argv or argv[0].lower() not in ("schtasks", "schtasks.exe"):
        argv = ["schtasks", *argv]
    if dry_run:
        return subprocess.CompletedProcess(
            args=argv,
            returncode=0,
            stdout=f"DRY-RUN: {subprocess.list2cmdline(argv)}\n",
            stderr="",
        )
    exe = shutil.which("schtasks")
    if not exe:
        raise FileNotFoundError("schtasks executable not found in PATH")
    argv[0] = exe
    return subprocess.run(
        argv,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def schtasks_install_task(
    task_name: str,
    action_cmd: str,
    *,
    schedule: str = "ONLOGON",
    start_time: Optional[str] = None,
    modifier: Optional[int] = None,
    start_now: bool = False,
    timeout: float = 15.0,
    dry_run: bool = False,
) -> Tuple[bool, str]:
    """Create (or update) a scheduled task and optionally run it immediately."""
    sched = schedule.strip().upper()
    if sched not in VALID_SCHEDULES:
        return False, f"Unsupported schtasks schedule '{schedule}'. Expected one of: {sorted(VALID_SCHEDULES)}"

    tmp_xml: Optional[Path] = None
    try:
        if sched == "ONLOGON":
            if dry_run:
                create_argv = build_create_cmd(task_name, action_cmd, schedule=sched, xml_path="<onlogon-task.xml>", force=True)
            else:
                xml_body = build_onlogon_task_xml(task_name, action_cmd)
                with tempfile.NamedTemporaryFile(mode="w", encoding="utf-16", suffix=".xml", delete=False) as fh:
                    fh.write(xml_body)
                    tmp_xml = Path(fh.name)
                create_argv = build_create_cmd(task_name, action_cmd, schedule=sched, xml_path=str(tmp_xml), force=True)
        else:
            create_argv = build_create_cmd(
                task_name,
                action_cmd,
                schedule=sched,
                start_time=start_time,
                modifier=modifier,
                force=True,
            )
        res = run_schtasks(create_argv, timeout=timeout, dry_run=dry_run)
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError, ValueError) as exc:
        return False, str(exc)
    finally:
        if tmp_xml is not None:
            try:
                tmp_xml.unlink(missing_ok=True)
            except OSError:
                pass
    if res.returncode != 0:
        err = (res.stderr or res.stdout or f"schtasks /Create exited {res.returncode}").strip()
        return False, err
    if start_now:
        ok, run_msg = schtasks_run_task(task_name, timeout=timeout, dry_run=dry_run)
        if not ok:
            return False, run_msg
        return True, f"Installed and started {task_name}"
    if dry_run:
        return True, f"Dry-run: would install {task_name}"
    return True, f"Installed scheduled task {task_name}"


def schtasks_uninstall_task(
    task_name: str,
    *,
    timeout: float = 15.0,
    dry_run: bool = False,
) -> Tuple[bool, str]:
    """Delete a scheduled task (treating an already-absent task as success)."""
    try:
        res = run_schtasks(build_delete_cmd(task_name, force=True), timeout=timeout, dry_run=dry_run)
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError) as exc:
        return False, str(exc)
    if res.returncode != 0:
        err = (res.stderr or res.stdout or "").strip()
        if _is_task_missing_err(err):
            return True, f"Scheduled task {task_name} is already absent"
        return False, err or f"schtasks /Delete exited {res.returncode}"
    if dry_run:
        return True, f"Dry-run: would uninstall {task_name}"
    return True, f"Uninstalled scheduled task {task_name}"


def schtasks_run_task(
    task_name: str,
    *,
    timeout: float = 15.0,
    dry_run: bool = False,
) -> Tuple[bool, str]:
    """Trigger immediate execution of a scheduled task via `schtasks /Run`."""
    try:
        res = run_schtasks(build_run_cmd(task_name), timeout=timeout, dry_run=dry_run)
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError) as exc:
        return False, str(exc)
    if res.returncode != 0:
        err = (res.stderr or res.stdout or f"schtasks /Run exited {res.returncode}").strip()
        return False, err
    if dry_run:
        return True, f"Dry-run: would start {task_name}"
    return True, f"Started scheduled task {task_name}"


def schtasks_end_task(
    task_name: str,
    *,
    timeout: float = 15.0,
    dry_run: bool = False,
) -> Tuple[bool, str]:
    """Stop a currently running scheduled task via `schtasks /End`."""
    try:
        res = run_schtasks(build_end_cmd(task_name), timeout=timeout, dry_run=dry_run)
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError) as exc:
        return False, str(exc)
    if res.returncode != 0:
        err = (res.stderr or res.stdout or f"schtasks /End exited {res.returncode}").strip()
        return False, err
    if dry_run:
        return True, f"Dry-run: would stop {task_name}"
    return True, f"Stopped scheduled task {task_name}"


def schtasks_restart_task(
    task_name: str,
    *,
    only_if_running: bool = False,
    timeout: float = 15.0,
    dry_run: bool = False,
) -> Tuple[bool, str]:
    """Restart a scheduled task by stopping (if running) and triggering `/Run`."""
    if not dry_run:
        st = schtasks_task_status(task_name, timeout=min(timeout, 5.0))
        if not st.get("installed"):
            return False, "not_installed"
        if only_if_running and not st.get("active"):
            return False, "not_running"
        if st.get("active"):
            end_ok, end_msg = schtasks_end_task(task_name, timeout=timeout, dry_run=False)
            if not end_ok:
                return False, end_msg
    return schtasks_run_task(task_name, timeout=timeout, dry_run=dry_run)


def schtasks_task_status(task_name: str, *, timeout: float = 5.0) -> Dict[str, Any]:
    """Query a scheduled task via `schtasks /Query /FO LIST /V`."""
    try:
        res = run_schtasks(build_query_cmd(task_name, verbose=True), timeout=timeout)
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError) as exc:
        return {
            "service": task_name,
            "installed": False,
            "loaded": False,
            "active": False,
            "state": "unknown",
            "last_exit_code": None,
            "next_run": None,
            "path": task_name,
            "output": str(exc),
        }
    raw = (res.stdout or res.stderr or "").strip()
    if res.returncode != 0:
        if _is_task_missing_err(raw):
            return {
                "service": task_name,
                "installed": False,
                "loaded": False,
                "active": False,
                "state": "not_installed",
                "last_exit_code": None,
                "next_run": None,
                "path": task_name,
                "output": raw,
            }
        return {
            "service": task_name,
            "installed": False,
            "loaded": False,
            "active": False,
            "state": "unknown",
            "last_exit_code": None,
            "next_run": None,
            "path": task_name,
            "output": raw,
        }
    m_status = _STATUS_RE.search(raw)
    m_last = _LAST_RESULT_RE.search(raw)
    m_next = _NEXT_RUN_RE.search(raw)
    raw_status = (m_status.group(1).strip().lower() if m_status else "")
    last_exit = int(m_last.group(1)) if m_last else None
    next_run = m_next.group(1).strip() if m_next else None
    active = raw_status == "running"
    if active:
        norm_state = "active"
    elif "disabled" in raw_status:
        norm_state = "disabled"
    else:
        norm_state = "ready"
    return {
        "service": task_name,
        "installed": True,
        "loaded": True,
        "active": active,
        "state": norm_state,
        "last_exit_code": last_exit,
        "next_run": next_run,
        "path": task_name,
        "output": raw,
    }


def _emit_cli(ok: bool, payload: Dict[str, Any], message: str, *, json_output: bool) -> int:
    if json_output:
        print(json.dumps(payload, indent=2))
    else:
        stream = sys.stdout if ok else sys.stderr
        print(theme.badge("PASS" if ok else "FAIL", message, stream=stream), file=stream)
    return 0 if ok else 1


def manage_sync_schtasks_service(
    action: str,
    *,
    interval: float = 5.0,
    pull_self: bool = True,
    pull_interval: float = 60.0,
    json_output: bool = False,
    start_now: bool = True,
    dry_run: bool = False,
) -> int:
    """Manage `\\Agyis\\TelemetrySync` scheduled task on Windows."""
    if action == "install":
        sub_args = ["sync", "--watch", "--interval", str(interval)]
        if pull_self:
            sub_args.extend(["--pull-self", "--pull-interval", str(pull_interval)])
        else:
            sub_args.append("--no-pull")
        action_cmd, _ = resolve_agyis_command(sub_args)
        ok, msg = schtasks_install_task(
            SYNC_TASK_NAME, action_cmd, schedule="ONLOGON", start_now=start_now, dry_run=dry_run
        )
        return _emit_cli(
            ok,
            {
                "service": SYNC_TASK_NAME,
                "backend": "schtasks",
                "action": "install",
                "installed": ok,
                "started": bool(ok and start_now),
                "path": SYNC_TASK_NAME,
                "dry_run": dry_run,
                **({"error": msg} if not ok else {}),
            },
            msg,
            json_output=json_output,
        )
    if action == "status":
        st = schtasks_task_status(SYNC_TASK_NAME)
        st["backend"] = "schtasks"
        if not st["installed"]:
            if st["state"] == "unknown":
                return _emit_cli(False, st, st["output"] or f"Failed to query {SYNC_TASK_NAME}.", json_output=json_output)
            return _emit_cli(
                False,
                st,
                f"Scheduled task '{SYNC_TASK_NAME}' is not installed. Run 'agyis sync --service install'.",
                json_output=json_output,
            )
        return _emit_cli(True, st, f"{SYNC_TASK_NAME}: {st['state']}", json_output=json_output)
    if action == "start":
        ok, msg = schtasks_run_task(SYNC_TASK_NAME, dry_run=dry_run)
        return _emit_cli(ok, {"service": SYNC_TASK_NAME, "backend": "schtasks", "action": "start", "success": ok, "dry_run": dry_run}, msg, json_output=json_output)
    if action == "stop":
        ok, msg = schtasks_end_task(SYNC_TASK_NAME, dry_run=dry_run)
        return _emit_cli(ok, {"service": SYNC_TASK_NAME, "backend": "schtasks", "action": "stop", "success": ok, "dry_run": dry_run}, msg, json_output=json_output)
    if action == "restart":
        ok, msg = schtasks_restart_task(SYNC_TASK_NAME, only_if_running=False, dry_run=dry_run)
        return _emit_cli(ok, {"service": SYNC_TASK_NAME, "backend": "schtasks", "action": "restart", "success": ok, "dry_run": dry_run}, msg, json_output=json_output)
    if action == "uninstall":
        ok, msg = schtasks_uninstall_task(SYNC_TASK_NAME, dry_run=dry_run)
        return _emit_cli(ok, {"service": SYNC_TASK_NAME, "backend": "schtasks", "action": "uninstall", "success": ok, "dry_run": dry_run}, msg, json_output=json_output)
    sys.stderr.write(theme.badge("FAIL", f"Unknown service action '{action}'.", stream=sys.stderr) + "\n")
    return 2


def try_restart_sync_schtasks_service(*, dry_run: bool = False) -> Dict[str, Any]:
    """Safely restart `\\Agyis\\TelemetrySync` only if installed and currently running."""
    if not is_schtasks_available() and not dry_run:
        return {"service": SYNC_TASK_NAME, "attempted": False, "restarted": False, "reason": "schtasks_not_found"}
    ok, msg = schtasks_restart_task(SYNC_TASK_NAME, only_if_running=True, dry_run=dry_run)
    if not ok and msg in ("not_installed", "not_running"):
        return {"service": SYNC_TASK_NAME, "backend": "schtasks", "attempted": False, "restarted": False, "reason": msg}
    return {
        "service": SYNC_TASK_NAME,
        "backend": "schtasks",
        "attempted": True,
        "restarted": ok,
        "reason": "ok" if ok else msg,
    }


def manage_upgrade_schtasks_service(
    action: str,
    *,
    json_output: bool = False,
    agyis_bin: Optional[str] = None,
    start_time: str = "03:17",
    dry_run: bool = False,
) -> int:
    """Manage daily `\\Agyis\\AutoUpgrade` scheduled task on Windows."""
    if action == "install":
        action_cmd, _ = resolve_agyis_command(["upgrade", "--auto", "--plugins"], agyis_bin=agyis_bin)
        ok, msg = schtasks_install_task(
            UPGRADE_TASK_NAME,
            action_cmd,
            schedule="DAILY",
            start_time=start_time,
            start_now=False,
            dry_run=dry_run,
        )
        return _emit_cli(
            ok,
            {
                "success": ok,
                "backend": "schtasks",
                "action": "install",
                "service": UPGRADE_TASK_NAME,
                "path": UPGRADE_TASK_NAME,
                "dry_run": dry_run,
                **({"error": msg} if not ok else {}),
            },
            msg,
            json_output=json_output,
        )
    if action == "status":
        st = schtasks_task_status(UPGRADE_TASK_NAME)
        st["backend"] = "schtasks"
        if not st["installed"]:
            return _emit_cli(False, st, f"Scheduled task '{UPGRADE_TASK_NAME}' is not installed.", json_output=json_output)
        return _emit_cli(True, st, f"{UPGRADE_TASK_NAME}: {st['state']}", json_output=json_output)
    if action in ("start", "stop", "restart", "uninstall"):
        if action == "start":
            ok, msg = schtasks_run_task(UPGRADE_TASK_NAME, dry_run=dry_run)
        elif action == "stop":
            ok, msg = schtasks_end_task(UPGRADE_TASK_NAME, dry_run=dry_run)
        elif action == "restart":
            ok, msg = schtasks_restart_task(UPGRADE_TASK_NAME, only_if_running=False, dry_run=dry_run)
        else:
            ok, msg = schtasks_uninstall_task(UPGRADE_TASK_NAME, dry_run=dry_run)
        return _emit_cli(
            ok,
            {
                "success": ok,
                "backend": "schtasks",
                "action": action,
                "service": UPGRADE_TASK_NAME,
                "path": UPGRADE_TASK_NAME,
                "dry_run": dry_run,
                **({"error": msg} if not ok else {}),
            },
            msg,
            json_output=json_output,
        )
    sys.stderr.write(theme.badge("FAIL", f"Unknown service action '{action}'.", stream=sys.stderr) + "\n")
    return 2


def manage_watchtower_schtasks_service(
    action: str,
    *,
    port: int = 40624,
    enable: bool = True,
    start_now: bool = False,
    state_dir: Optional[str | Path] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Manage `\\Agyis\\Watchtower` scheduled task on Windows."""
    del state_dir  # Task Scheduler /TR does not embed arbitrary env vars directly.
    norm = str(action or "").strip().lower()
    if norm == "install":
        action_cmd, _ = resolve_agyis_command(["gui", "--server", "--server-port", str(int(port))])
        ok, msg = schtasks_install_task(
            WATCHTOWER_TASK_NAME,
            action_cmd,
            schedule="ONLOGON",
            start_now=bool(enable and start_now),
            dry_run=dry_run,
        )
        return {
            "success": ok,
            "service": WATCHTOWER_TASK_NAME,
            "backend": "schtasks",
            "action": "install",
            "installed": ok,
            "enabled": bool(enable),
            "started": bool(ok and enable and start_now),
            "port": int(port),
            "path": WATCHTOWER_TASK_NAME,
            "error": None if ok else msg,
            "exit_code": 0 if ok else 1,
        }
    if norm in ("remove", "uninstall"):
        ok, msg = schtasks_uninstall_task(WATCHTOWER_TASK_NAME, dry_run=dry_run)
        return {
            "success": ok,
            "service": WATCHTOWER_TASK_NAME,
            "backend": "schtasks",
            "action": "remove",
            "installed": False,
            "removed": ok,
            "path": WATCHTOWER_TASK_NAME,
            "error": None if ok else msg,
            "exit_code": 0 if ok else 1,
        }
    if norm == "status":
        st = schtasks_task_status(WATCHTOWER_TASK_NAME)
        return {
            "success": st["state"] != "unknown",
            "service": WATCHTOWER_TASK_NAME,
            "backend": "schtasks",
            "action": "status",
            "installed": st["installed"],
            "active": st["active"],
            "status": st["state"],
            "path": WATCHTOWER_TASK_NAME,
            "output": st.get("output", ""),
            "error": st.get("output") if st["state"] == "unknown" else None,
            "exit_code": 0 if st["state"] != "unknown" else 1,
        }
    if norm in ("start", "stop", "restart"):
        if norm == "start":
            ok, msg = schtasks_run_task(WATCHTOWER_TASK_NAME, dry_run=dry_run)
        elif norm == "stop":
            ok, msg = schtasks_end_task(WATCHTOWER_TASK_NAME, dry_run=dry_run)
        else:
            ok, msg = schtasks_restart_task(WATCHTOWER_TASK_NAME, only_if_running=False, dry_run=dry_run)
        return {
            "success": ok,
            "service": WATCHTOWER_TASK_NAME,
            "backend": "schtasks",
            "action": norm,
            "path": WATCHTOWER_TASK_NAME,
            "error": None if ok else msg,
            "exit_code": 0 if ok else 1,
        }
    return {
        "success": False,
        "service": WATCHTOWER_TASK_NAME,
        "backend": "schtasks",
        "action": norm or "unknown",
        "path": WATCHTOWER_TASK_NAME,
        "error": f"Unknown watchtower service action '{action}'.",
        "exit_code": 2,
    }


__all__ = [
    "SYNC_TASK_NAME",
    "TASK_FOLDER",
    "UPGRADE_TASK_NAME",
    "WATCHTOWER_TASK_NAME",
    "build_create_cmd",
    "build_delete_cmd",
    "build_end_cmd",
    "build_onlogon_task_xml",
    "build_query_cmd",
    "build_run_cmd",
    "format_task_action",
    "is_schtasks_available",
    "manage_sync_schtasks_service",
    "manage_upgrade_schtasks_service",
    "manage_watchtower_schtasks_service",
    "quote_schtasks_token",
    "resolve_agyis_command",
    "run_schtasks",
    "schtasks_end_task",
    "schtasks_install_task",
    "schtasks_restart_task",
    "schtasks_run_task",
    "schtasks_task_status",
    "schtasks_uninstall_task",
    "try_restart_sync_schtasks_service",
]

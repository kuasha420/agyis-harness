# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Pure-stdlib Windows Task Scheduler (`schtasks.exe`) service management."""

from __future__ import annotations

import getpass
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Any, Dict, List, Optional, Sequence, Tuple
import xml.etree.ElementTree as ET

TASK_FOLDER = r"\Agyis"
SYNC_TASK_NAME = r"\Agyis\TelemetrySync"
UPGRADE_TASK_NAME = r"\Agyis\AutoUpgrade"
WATCHTOWER_TASK_NAME = r"\Agyis\Watchtower"

VALID_SCHEDULES = frozenset({"ONLOGON", "MINUTE", "HOURLY", "DAILY", "WEEKLY"})

_TASK_XML_NS = "http://schemas.microsoft.com/windows/2004/02/mit/task"
_XML_ILLEGAL_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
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
        backslashes = 0
        while idx < len(text):
            ch = text[idx]
            if ch == "\\":
                backslashes += 1
            elif ch == '"':
                if backslashes % 2 == 0:
                    return text[1:idx], text[idx + 1 :].strip()
                backslashes = 0
            else:
                backslashes = 0
            idx += 1
        return text[1:], ""
    parts = text.split(None, 1)
    if len(parts) == 1:
        return parts[0], ""
    return parts[0], parts[1].strip()


def _resolve_current_user_id() -> str:
    """Return `DOMAIN\\Username` (or `Username`) from environment variables or getpass."""
    username = os.environ.get("USERNAME") or os.environ.get("USER") or ""
    if not username:
        try:
            username = getpass.getuser() or ""
        except (OSError, KeyError, ImportError):
            username = ""
    domain = os.environ.get("USERDOMAIN") or ""
    if domain.strip().upper() == "WORKGROUP":
        domain = (os.environ.get("COMPUTERNAME") or "").strip()
    if username and domain:
        return f"{domain}\\{username}"
    return username


def _validate_xml_text(value: str, field_name: str) -> str:
    """Reject XML 1.0 illegal control characters before building task XML."""
    if _XML_ILLEGAL_CTRL_RE.search(value):
        raise ValueError(f"Illegal XML control character in {field_name}")
    return value


def build_onlogon_task_xml(
    task_name: str,
    action_cmd: str,
    *,
    user_id: Optional[str] = None,
    working_dir: Optional[str] = None,
    enabled: bool = True,
) -> str:
    """Build a least-privilege user-scoped Task Scheduler XML for `ONLOGON` tasks.

    Windows 10/11 blocks unprivileged `schtasks /Create /SC ONLOGON` calls with
    Access Denied; registering via `/XML` with `<RunLevel>LeastPrivilege</RunLevel>`
    and a user-scoped `<LogonTrigger><UserId>...</UserId>` succeeds without elevation.
    """
    _validate_xml_text(str(action_cmd), "action_cmd")
    command, arguments = _split_leading_executable(action_cmd)
    resolved_user = (user_id if user_id is not None else _resolve_current_user_id()).strip()
    if not resolved_user:
        raise ValueError("Cannot build ONLOGON task XML without a non-empty user_id")

    uri_text = _validate_xml_text(str(task_name), "task_name")
    cmd_text = _validate_xml_text(command, "command")
    args_text = _validate_xml_text(arguments, "arguments") if arguments else ""
    user_text = _validate_xml_text(resolved_user, "user_id")
    cwd_text = _validate_xml_text(str(working_dir), "working_dir") if working_dir else ""
    enabled_str = "true" if enabled else "false"

    root = ET.Element("Task", {"version": "1.2", "xmlns": _TASK_XML_NS})

    reg_info = ET.SubElement(root, "RegistrationInfo")
    ET.SubElement(reg_info, "URI").text = uri_text

    triggers = ET.SubElement(root, "Triggers")
    logon_trigger = ET.SubElement(triggers, "LogonTrigger")
    ET.SubElement(logon_trigger, "UserId").text = user_text
    ET.SubElement(logon_trigger, "Enabled").text = enabled_str

    principals = ET.SubElement(root, "Principals")
    principal = ET.SubElement(principals, "Principal", {"id": "Author"})
    ET.SubElement(principal, "UserId").text = user_text
    ET.SubElement(principal, "LogonType").text = "InteractiveToken"
    ET.SubElement(principal, "RunLevel").text = "LeastPrivilege"

    settings = ET.SubElement(root, "Settings")
    ET.SubElement(settings, "MultipleInstancesPolicy").text = "IgnoreNew"
    ET.SubElement(settings, "DisallowStartIfOnBatteries").text = "false"
    ET.SubElement(settings, "StopIfGoingOnBatteries").text = "false"
    ET.SubElement(settings, "StartWhenAvailable").text = "true"
    ET.SubElement(settings, "ExecutionTimeLimit").text = "PT0S"
    restart = ET.SubElement(settings, "RestartOnFailure")
    ET.SubElement(restart, "Interval").text = "PT1M"
    ET.SubElement(restart, "Count").text = "999"
    ET.SubElement(settings, "Enabled").text = enabled_str

    actions = ET.SubElement(root, "Actions", {"Context": "Author"})
    exec_elem = ET.SubElement(actions, "Exec")
    ET.SubElement(exec_elem, "Command").text = cmd_text
    if args_text:
        ET.SubElement(exec_elem, "Arguments").text = args_text
    if cwd_text:
        ET.SubElement(exec_elem, "WorkingDirectory").text = cwd_text

    ET.indent(root, space="  ")
    return '<?xml version="1.0" encoding="UTF-16"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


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
    prefer_python_for_wrappers: bool = False,
) -> Tuple[str, str]:
    """Return `(task_action_cmd, executable)` for an Agyis scheduled task."""
    if python_bin:
        return format_task_action(python_bin, ["-m", "harness.cli", *sub_args]), python_bin
    if agyis_bin:
        return format_task_action(agyis_bin, list(sub_args)), agyis_bin
    discovered = shutil.which("agyis")
    if discovered and not (
        prefer_python_for_wrappers and discovered.lower().endswith((".cmd", ".bat"))
    ):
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
    enabled: bool = True,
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
                xml_body = build_onlogon_task_xml(task_name, action_cmd, enabled=enabled)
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


__all__ = [
    "SYNC_TASK_NAME",
    "TASK_FOLDER",
    "UPGRADE_TASK_NAME",
    "VALID_SCHEDULES",
    "WATCHTOWER_TASK_NAME",
    "build_create_cmd",
    "build_delete_cmd",
    "build_end_cmd",
    "build_onlogon_task_xml",
    "build_query_cmd",
    "build_run_cmd",
    "format_task_action",
    "is_schtasks_available",
    "quote_schtasks_token",
    "resolve_agyis_command",
    "run_schtasks",
    "schtasks_end_task",
    "schtasks_install_task",
    "schtasks_restart_task",
    "schtasks_run_task",
    "schtasks_task_status",
    "schtasks_uninstall_task",
]

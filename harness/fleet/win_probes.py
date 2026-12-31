# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Windows PowerShell SSH probe, command-encoding, and path helpers for Ring 3 Fleet."""

from __future__ import annotations

import ast
import base64
import importlib.resources
import re
import subprocess
import sys
from typing import List, Optional, Sequence, TYPE_CHECKING
import zlib

if TYPE_CHECKING:
    from harness.fleet.manifest import FleetNode

WINDOWS_NODE_TAGS = frozenset({"windows", "win11", "win10", "win32", "powershell"})
_POSIX_NODE_TAGS = frozenset({"macos", "darwin", "linux", "posix", "ubuntu", "arch", "debian", "fedora", "steamos"})
ENCODED_PS_PREFIX = "powershell -NoProfile -NonInteractive -EncodedCommand "
COMPACT_PS_PREFIX = "powershell -NoProfile -NonInteractive -Command "
MAX_WIN_PROBED_REPO_ROOTS = 5
_WIN_DRIVE_RE = re.compile(r"^[A-Za-z]:(?:[\\/]|$)")
_WIN_SHELL_ERROR_MARKERS = (
    "parsererror",
    "at line:",
    "'<' operator is reserved",
    "is not recognized as",
    "unexpected token",
    "the term 'set' is not recognized",
    "missing statement block",
    "the syntax of the command is incorrect",
    "the system cannot find the path specified",
    "the system cannot find the file specified",
    "was unexpected at this time",
)
_PY_LOCATOR_PS = (
    "$pe='';$pb=@();"
    "$vpy=Join-Path (Get-Location).Path '.venv\\Scripts\\python.exe';"
    "if(Test-Path -LiteralPath $vpy -PathType Leaf){$pe=$vpy};"
    "if(!$pe){foreach($c in 'python','python3','py'){"
    "$g=gcm $c -All -CommandType Application -ErrorAction SilentlyContinue|"
    "?{$_.Source -and $_.Source -notmatch 'windowsapps'}|select -First 1;"
    "if($g){$pe=$g.Source;if($c -eq 'py'){$pb=@('-3')};break}}};"
    "if(!$pe){foreach($d in @((Join-Path $env:APPDATA 'uv\\python'),(Join-Path $env:LOCALAPPDATA 'uv\\python'),(Join-Path $env:LOCALAPPDATA 'Programs\\Python'))){"
    "if($d -and (Test-Path -LiteralPath $d)){"
    "$f=dir -LiteralPath $d -Filter python.exe -Recurse|select -First 1;"
    "if($f){$pe=$f.FullName;break}}}};"
    "if(!$pe){[Console]::Error.WriteLine('PYTHON_NOT_FOUND');exit 127};"
    "$pd=Split-Path -Parent $pe;"
    "$pp=@($pd,(Join-Path $pd 'Scripts'),(Join-Path (Get-Location).Path '.venv\\Scripts'))|?{$_ -and (Test-Path -LiteralPath $_)};"
    "if($pp){$env:PATH=(($pp -join ';')+';'+$env:PATH)};"
)
_AGY_LOCATOR_PS = (
    "$agyExe='';"
    "$g=Get-Command 'agy' -CommandType Application -ErrorAction SilentlyContinue|Select-Object -First 1;"
    "if($g -and $g.Source){$agyExe=[string]$g.Source};"
    "if(-not $agyExe){$cands=@();if($env:USERPROFILE){"
    "$cands+=@((Join-Path $env:USERPROFILE '.gemini\\antigravity\\bin\\agy.exe'),"
    "(Join-Path $env:USERPROFILE '.gemini\\antigravity\\bin\\agy.cmd'),"
    "(Join-Path $env:USERPROFILE '.gemini\\antigravity-cli\\bin\\agy.exe'),"
    "(Join-Path $env:USERPROFILE '.local\\bin\\agy.exe'),"
    "(Join-Path $env:USERPROFILE '.local\\bin\\agy.cmd'))};"
    "if($env:LOCALAPPDATA){$cands+=@((Join-Path $env:LOCALAPPDATA 'Programs\\antigravity\\agy.exe'),"
    "(Join-Path $env:LOCALAPPDATA 'agy\\agy.exe'))};"
    "foreach($p in $cands){if(Test-Path -LiteralPath $p -PathType Leaf){$agyExe=$p;break}}};"
    "if(-not $agyExe){[Console]::Error.WriteLine('AGY_NOT_FOUND'); exit 127};"
)


def is_windows_node(node: "FleetNode") -> bool:
    """Return True when ``node`` targets Windows (explicit OS tags beat local platform fallback)."""
    tags = {str(tag).strip().lower() for tag in (node.hardware_tags or ()) if str(tag).strip()}
    if tags & WINDOWS_NODE_TAGS:
        return True
    if tags & _POSIX_NODE_TAGS:
        return False
    return bool(node.is_local and sys.platform == "win32")


def is_windows_style_path(raw_path: str) -> bool:
    """Return True when ``raw_path`` uses a Windows drive letter, UNC prefix, or backslashes."""
    cleaned = (raw_path or "").strip()
    if not cleaned:
        return False
    return bool(_WIN_DRIVE_RE.match(cleaned)) or cleaned.startswith("\\\\") or "\\" in cleaned


def is_windows_drive_path(raw_path: str) -> bool:
    """Return True when ``raw_path`` starts with a Windows drive prefix (e.g. ``C:\\`` or ``Z:/``)."""
    return bool(_WIN_DRIVE_RE.match((raw_path or "").strip()))


def looks_like_windows_shell_error(stderr: str, stdout: str = "") -> bool:
    """Detect PowerShell or cmd.exe parse errors returned when POSIX sh commands hit Windows."""
    combined = f"{stderr or ''}\n{stdout or ''}".lower()
    return any(marker in combined for marker in _WIN_SHELL_ERROR_MARKERS)


def ps_single_quote(value: str) -> str:
    """Return a single-quoted PowerShell string literal (doubling embedded single quotes)."""
    return "'" + str(value).replace("'", "''") + "'"


def encode_powershell_command(script: str) -> str:
    """Encode a PowerShell script as UTF-16LE Base64 ``-EncodedCommand`` invocation."""
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    return f"{ENCODED_PS_PREFIX}{encoded}"


def encode_compact_powershell_command(script: str) -> str:
    """Deflate-compress a PowerShell script into a shell-safe ``-Command`` (zero ``$``/``%``/``!``/inner ``"``)."""
    deflated = zlib.compress(script.encode("utf-8"), 9)[2:-4]
    b64 = base64.b64encode(deflated).decode("ascii")
    return (
        f'{COMPACT_PS_PREFIX}"&([scriptblock]::Create([IO.StreamReader]::new('
        f"[IO.Compression.DeflateStream]::new([IO.MemoryStream]::new("
        f"[Convert]::FromBase64String('{b64}')),[IO.Compression.CompressionMode]0)).ReadToEnd()))\""
    )


def load_win_node_probe_script() -> str:
    """Load the externalized ``win_node_probe.ps1`` script via ``importlib.resources``."""
    return (
        importlib.resources.files("harness.fleet.assets")
        .joinpath("win_node_probe.ps1")
        .read_text(encoding="utf-8")
    )


def run_local_shell(
    cmd: str,
    *,
    is_windows: bool = False,
    input_text: Optional[str] = None,
    timeout: float = 15.0,
    login_shell: bool = False,
) -> subprocess.CompletedProcess[str]:
    """Run a local shell command using PowerShell on Windows (no double-wrap) or sh/bash on POSIX."""
    if is_windows:
        if cmd.startswith(ENCODED_PS_PREFIX):
            b64_payload = cmd[len(ENCODED_PS_PREFIX):].strip()
            argv = ["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", b64_payload]
        elif cmd.startswith(COMPACT_PS_PREFIX):
            inner = cmd[len(COMPACT_PS_PREFIX):].strip()
            if len(inner) >= 2 and inner[0] == inner[-1] == '"':
                inner = inner[1:-1]
            argv = ["powershell", "-NoProfile", "-NonInteractive", "-Command", inner]
        else:
            b64_payload = base64.b64encode(cmd.encode("utf-16le")).decode("ascii")
            argv = ["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", b64_payload]
    else:
        argv = ["bash", "-l", "-c", cmd] if login_shell else ["sh", "-c", cmd]
    return subprocess.run(
        argv,
        input=input_text,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _ps_checked_cd(raw_path: str) -> str:
    """Build a strict PowerShell workspace cd snippet (expands ``~``, fails fast if missing)."""
    ws = raw_path.strip()
    if not ws:
        return ""
    return (
        f"$ws={ps_single_quote(ws)};"
        "if($ws -eq '~' -and $env:USERPROFILE){$ws=$env:USERPROFILE}"
        "elseif($ws -match '^~[\\\\/]' -and $env:USERPROFILE){$ws=Join-Path $env:USERPROFILE ($ws.Substring(2).Replace('/','\\'))};"
        "if($ws -match '^[A-Za-z]:[\\\\/]+$'){$ws=$ws.Substring(0,2)+'/'}"
        "else{$ws=$ws -replace '[\\\\/]+$',''};"
        "if(-not (Test-Path -LiteralPath $ws -PathType Container)){"
        "[Console]::Error.WriteLine('WORKSPACE_NOT_FOUND:'+$ws);exit 1};"
        "Set-Location -LiteralPath $ws -ErrorAction Stop;"
    )


def build_win_node_probe_command(repo_roots: Sequence[str] = ()) -> str:
    """Inject ``$RepoRoots`` ahead of compact deflated ``win_node_probe.ps1`` (strictly ``< 8,191`` chars)."""
    roots = [str(r) for r in list(repo_roots)[:MAX_WIN_PROBED_REPO_ROOTS] if str(r).strip()]
    items = ",".join(ps_single_quote(r) for r in roots)
    compact = "\n".join(
        s for s in (ln.strip() for ln in load_win_node_probe_script().splitlines()) if s and not s.startswith("#")
    )
    return encode_compact_powershell_command(f"$RepoRoots=@({items});\n{compact}")


def build_win_capability_probe_command() -> str:
    """Build a fast encoded PowerShell probe emitting ``AGY_CLI=``, ``AGENTAPI=``, ``LS_COUNT=``."""
    script = (
        "$ErrorActionPreference='SilentlyContinue';"
        "$u=[string]$env:USERPROFILE;$l=[string]$env:LOCALAPPDATA;"
        "$ac=@();$pc=@();"
        "if($u){$ac+=@((Join-Path $u '.gemini\\antigravity\\bin\\agy.exe'),"
        "(Join-Path $u '.gemini\\antigravity\\bin\\agy.cmd'),"
        "(Join-Path $u '.gemini\\antigravity-cli\\bin\\agy.exe'),"
        "(Join-Path $u '.local\\bin\\agy.exe'),(Join-Path $u '.local\\bin\\agy.cmd'));"
        "$pc+=@((Join-Path $u '.gemini\\antigravity\\bin\\agentapi.exe'),"
        "(Join-Path $u '.local\\bin\\agentapi.exe'),(Join-Path $u '.local\\bin\\agentapi.cmd'))};"
        "if($l){$ac+=@((Join-Path $l 'Programs\\antigravity\\agy.exe'),(Join-Path $l 'agy\\agy.exe'));"
        "$pc+=@((Join-Path $l 'Programs\\antigravity\\agentapi.exe'))};"
        "$ab='';$g=Get-Command agy -CommandType Application -ErrorAction SilentlyContinue|Select-Object -First 1;"
        "if($g -and $g.Source){$ab=[string]$g.Source}else{foreach($p in $ac){if(Test-Path -LiteralPath $p -PathType Leaf){$ab=$p;break}}};"
        "if($ab){$v=(& $ab --version 2>&1|Select-Object -First 1);$vs=([string]$v).Trim();"
        "if($vs.Length -gt 80){$vs=$vs.Substring(0,80)};$avOut=if($vs){$vs}else{'available'};"
        "Write-Output ('AGY_CLI='+$avOut)}else{Write-Output 'AGY_CLI=missing'};"
        "$aa='';$eo=[string]$env:ANTIGRAVITY_AGENTAPI_EXE;"
        "if($eo -and (Test-Path -LiteralPath $eo -PathType Leaf)){$aa=$eo}"
        "else{$g2=Get-Command agentapi -CommandType Application -ErrorAction SilentlyContinue|Select-Object -First 1;"
        "if($g2 -and $g2.Source){$aa=[string]$g2.Source}else{foreach($p in $pc){if(Test-Path -LiteralPath $p -PathType Leaf){$aa=$p;break}}}};"
        "$aaOut=if($aa){'available'}else{'missing'};Write-Output ('AGENTAPI='+$aaOut);"
        "$ls=@(Get-Process -ErrorAction SilentlyContinue|Where-Object{([string]$_.ProcessName).ToLowerInvariant().Contains('language_server')}).Count;"
        "Write-Output ('LS_COUNT='+$ls)"
    )
    return encode_powershell_command(script)


def build_win_echo_pong_command() -> str:
    """Build encoded PowerShell Stage-1 reachability probe emitting ``PONG``."""
    return encode_powershell_command("Write-Output 'PONG'")


def build_win_keepawake_command(minutes: int) -> str:
    """Build encoded PowerShell command spawning a detached ``SetThreadExecutionState`` keepawake."""
    seconds = int(minutes) * 60
    inner = (
        "$sig='[DllImport(\"kernel32.dll\")] public static extern uint SetThreadExecutionState(uint f);';"
        "$t=Add-Type -MemberDefinition $sig -Name 'AgyisKeepAwake' -Namespace 'Win32' -PassThru;"
        "[void]$t::SetThreadExecutionState([uint32]2147483649);"
        f"try{{Start-Sleep -Seconds {seconds}}}finally{{[void]$t::SetThreadExecutionState([uint32]2147483648)}}"
    )
    inner_b64 = base64.b64encode(inner.encode("utf-16le")).decode("ascii")
    outer = (
        "$ErrorActionPreference='Stop';"
        f"$p=Start-Process -FilePath 'powershell' -WindowStyle Hidden -PassThru "
        f"-ArgumentList @('-NoProfile','-NonInteractive','-EncodedCommand','{inner_b64}');"
        "Write-Output $p.Id"
    )
    return encode_powershell_command(outer)


def build_win_host_health_command() -> str:
    """Build encoded PowerShell Stage-2 host health command (uptime, MEM, DISK)."""
    script = (
        "$ErrorActionPreference='SilentlyContinue';"
        "$os=Get-CimInstance Win32_OperatingSystem;"
        "if($os){"
        "$up=([DateTime]::Now - $os.LastBootUpTime);"
        "Write-Output ('UP=' + [int]$up.TotalHours + 'h' + $up.Minutes + 'm');"
        "$tot=[int][Math]::Round([double]$os.TotalVisibleMemorySize/1024);"
        "$used=[int][Math]::Max(0,[Math]::Round(([double]$os.TotalVisibleMemorySize-[double]$os.FreePhysicalMemory)/1024));"
        "Write-Output ('MEM=' + $used + '/' + $tot)};"
        "$drv=if($env:SystemDrive){$env:SystemDrive}else{'C:'};"
        "$d=Get-CimInstance Win32_LogicalDisk -Filter ('DeviceID=''' + $drv.Replace('''','''''') + '''');"
        "if($d -and [double]$d.Size -gt 0){"
        "$pct=[int][Math]::Round((([double]$d.Size-[double]$d.FreeSpace)/[double]$d.Size)*100);"
        "Write-Output ('DISK=' + $pct + '%')}"
    )
    return encode_powershell_command(script)


def build_win_daemon_check_command() -> str:
    """Build encoded PowerShell Stage-4 daemon check emitting ``DAEMON=`` and ``LS=``."""
    script = (
        "$ErrorActionPreference='SilentlyContinue';"
        "$daemon='inactive';$ls=0;"
        "$wps=@(Get-CimInstance Win32_Process);"
        "foreach($wp in $wps){"
        "$nm=([string]$wp.Name).ToLowerInvariant();"
        "$cl=([string]$wp.CommandLine).ToLowerInvariant();"
        "if($nm.Contains('language_server')){$ls+=1};"
        "if($cl.Contains('agy remote-control') -or $cl.Contains('antigravity-cli-daemon')){$daemon='active'}};"
        "Write-Output ('DAEMON='+$daemon);Write-Output ('LS='+$ls)"
    )
    return encode_powershell_command(script)


def build_win_repo_discovery_command(max_repos: int = 5) -> str:
    """Build encoded PowerShell command discovering git repos under common Windows workspace roots."""
    cap = max(1, int(max_repos))
    script = (
        "$ErrorActionPreference='SilentlyContinue';"
        "$u=[string]$env:USERPROFILE;$roots=@();"
        "if($u){$roots+=@((Join-Path $u 'Dev'),(Join-Path $u 'Projects'),(Join-Path $u 'src'),(Join-Path $u 'Code'))};"
        "$roots+='C:\\Dev';"
        "$seen=@{};$found=0;"
        "foreach($r in $roots){"
        "if(-not (Test-Path -LiteralPath $r -PathType Container)){continue};"
        "$dirs=@(Get-ChildItem -LiteralPath $r -Directory -ErrorAction SilentlyContinue);"
        "foreach($d in $dirs){"
        "$p=$d.FullName;"
        "if((Test-Path -LiteralPath (Join-Path $p '.git')) -and -not $seen.ContainsKey($p.ToLowerInvariant())){"
        "$seen[$p.ToLowerInvariant()]=$true;Write-Output $p;$found+=1;"
        f"if($found -ge {cap}){{exit 0}}}}"
        "foreach($d in $dirs){"
        "$subs=@(Get-ChildItem -LiteralPath $d.FullName -Directory -ErrorAction SilentlyContinue);"
        "foreach($s in $subs){"
        "$p=$s.FullName;"
        "if((Test-Path -LiteralPath (Join-Path $p '.git')) -and -not $seen.ContainsKey($p.ToLowerInvariant())){"
        "$seen[$p.ToLowerInvariant()]=$true;Write-Output $p;$found+=1;"
        f"if($found -ge {cap}){{exit 0}}}}}}"
    )
    return encode_powershell_command(script)


def _strip_py_docstrings(script_source: str) -> str:
    """Strip Python comments and docstrings cleanly via AST to keep Windows SSH commands compact."""
    try:
        tree = ast.parse(script_source)
    except SyntaxError:
        return script_source
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if (
                node.body
                and isinstance(node.body[0], ast.Expr)
                and isinstance(node.body[0].value, ast.Constant)
                and isinstance(node.body[0].value.value, str)
            ):
                node.body = node.body[1:] or [ast.Pass()]
    return ast.unparse(tree)


def _python_bootstrap_expr(script_source: str, *, script_name: str = "<bridge>") -> str:
    raw = script_source.encode("utf-8")
    if len(raw) <= 1500:
        b64 = base64.b64encode(raw).decode("ascii")
        return f"import base64; exec(compile(base64.b64decode('{b64}'),'{script_name}','exec'))"
    compact_raw = _strip_py_docstrings(script_source).encode("utf-8")
    zb64 = base64.b64encode(zlib.compress(compact_raw, 9)).decode("ascii")
    return f"import base64,zlib; exec(compile(zlib.decompress(base64.b64decode('{zb64}')),'{script_name}','exec'))"


def build_win_python_stdin_runner_command(
    script_source: str,
    *,
    script_name: str = "<bridge>",
    extra_argv: Sequence[str] = (),
) -> str:
    """Build compact UTF-8 PowerShell runner invoking Python ``-X utf8 -s -c`` on SSH stdin."""
    py_expr = _python_bootstrap_expr(script_source, script_name=script_name)
    extra_ps = ", ".join(ps_single_quote(str(a)) for a in extra_argv)
    extra_assign = f"$extra=@({extra_ps});" if extra_argv else "$extra=@();"
    script = (
        "$ErrorActionPreference='SilentlyContinue';$env:PYTHONUTF8='1';"
        + _PY_LOCATOR_PS
        + extra_assign
        + f"$pa=@($pb+@('-X','utf8','-s','-c',{ps_single_quote(py_expr)})+$extra);"
        + "& $pe @pa;exit $LASTEXITCODE"
    )
    return encode_compact_powershell_command(script)


def build_win_headless_dispatch_command(
    *,
    model: Optional[str] = None,
    effort: Optional[str] = None,
    json_schema: Optional[str] = None,
    repo_root: Optional[str] = None,
) -> str:
    """Build encoded UTF-8 PowerShell command running ``agy -p --output-format stream-json`` on stdin."""
    args: List[str] = ["-p", "--output-format", "stream-json"]
    if model and model.strip():
        args.extend(["--model", model.strip()])
    if effort and effort.strip():
        args.extend(["--effort", effort.strip()])
    if json_schema and json_schema.strip():
        args.extend(["--json-schema", json_schema.strip()])
    cd_part = _ps_checked_cd(repo_root) if (repo_root and repo_root.strip()) else ""
    args_ps = ", ".join(ps_single_quote(a) for a in args)
    script = (
        "$ErrorActionPreference='SilentlyContinue';$env:PYTHONUTF8='1';"
        + cd_part
        + _AGY_LOCATOR_PS
        + f"$agyArgs=@({args_ps});"
        + "& $agyExe @agyArgs; exit $LASTEXITCODE"
    )
    return encode_powershell_command(script)


def build_win_stream_worker_command(
    agy_argv: Sequence[str],
    *,
    workspace_path: str = "",
    bootstrap_script: Optional[str] = None,
) -> str:
    """Build compact UTF-8 PowerShell command for persistent multi-turn stream-json SSH workers."""
    ws = workspace_path.strip()
    cd_part = _ps_checked_cd(ws) if ws else ""
    if bootstrap_script:
        py_expr = _python_bootstrap_expr(bootstrap_script, script_name="<bootstrap>")
        extra_ps = ", ".join(ps_single_quote(str(a)) for a in agy_argv)
        extra_assign = f"$extra=@({extra_ps});" if agy_argv else "$extra=@();"
        script = (
            "$ErrorActionPreference='SilentlyContinue';$env:PYTHONUTF8='1';"
            + cd_part
            + _PY_LOCATOR_PS
            + extra_assign
            + f"$pa=@($pb+@('-X','utf8','-s','-c',{ps_single_quote(py_expr)})+$extra);"
            + "& $pe @pa;exit $LASTEXITCODE"
        )
        return encode_compact_powershell_command(script)
    tail_ps = ", ".join(ps_single_quote(str(a)) for a in agy_argv[1:])
    script = (
        "$ErrorActionPreference='SilentlyContinue';$env:PYTHONUTF8='1';"
        + cd_part
        + _AGY_LOCATOR_PS
        + f"$agyArgs=@({tail_ps});"
        + "& $agyExe @agyArgs; exit $LASTEXITCODE"
    )
    return encode_compact_powershell_command(script)


__all__ = [
    "COMPACT_PS_PREFIX",
    "ENCODED_PS_PREFIX",
    "MAX_WIN_PROBED_REPO_ROOTS",
    "WINDOWS_NODE_TAGS",
    "build_win_capability_probe_command",
    "build_win_daemon_check_command",
    "build_win_echo_pong_command",
    "build_win_headless_dispatch_command",
    "build_win_host_health_command",
    "build_win_keepawake_command",
    "build_win_node_probe_command",
    "build_win_python_stdin_runner_command",
    "build_win_repo_discovery_command",
    "build_win_stream_worker_command",
    "encode_compact_powershell_command",
    "encode_powershell_command",
    "is_windows_drive_path",
    "is_windows_node",
    "is_windows_style_path",
    "load_win_node_probe_script",
    "looks_like_windows_shell_error",
    "ps_single_quote",
    "run_local_shell",
]

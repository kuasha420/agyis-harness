# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

# Windows PowerShell 5.1+ / 7+ node status and capability probe.
# Consumes optional injected $RepoRoots = @(...) and emits KEY=VALUE telemetry lines.

Set-StrictMode -Version Latest
$ErrorActionPreference = 'SilentlyContinue'

if (-not (Test-Path -Path 'variable:RepoRoots')) {
    $RepoRoots = @()
}

function Invoke-BoundedProcess {
    param(
        [string]$FilePath,
        [string]$Arguments = '',
        [int]$TimeoutMs = 1500
    )
    if (-not $FilePath) {
        return $null
    }
    $proc = $null
    try {
        $psi = New-Object System.Diagnostics.ProcessStartInfo
        $ext = [System.IO.Path]::GetExtension($FilePath).ToLowerInvariant()
        if ($ext -eq '.cmd' -or $ext -eq '.bat') {
            $psi.FileName = 'cmd.exe'
            $quotedPath = '"' + $FilePath.Replace('"', '') + '"'
            if ($Arguments) {
                $psi.Arguments = '/c "' + $quotedPath + ' ' + $Arguments + '"'
            } else {
                $psi.Arguments = '/c ' + $quotedPath
            }
        } else {
            $psi.FileName = $FilePath
            $psi.Arguments = $Arguments
        }
        $psi.UseShellExecute = $false
        $psi.RedirectStandardOutput = $true
        $psi.RedirectStandardError = $true
        $psi.CreateNoWindow = $true
        $proc = [System.Diagnostics.Process]::Start($psi)
        if ($null -eq $proc) {
            return $null
        }
        $outTask = $proc.StandardOutput.ReadToEndAsync()
        $errTask = $proc.StandardError.ReadToEndAsync()
        if (-not $proc.WaitForExit($TimeoutMs)) {
            try { $proc.Kill() } catch {}
            return $null
        }
        $proc.WaitForExit()
        $outText = ''
        $errText = ''
        if ($outTask.Wait(200)) { $outText = [string]$outTask.Result }
        if ($errTask.Wait(200)) { $errText = [string]$errTask.Result }
        return @{
            ExitCode = [int]$proc.ExitCode
            StdOut = $outText
            StdErr = $errText
        }
    } catch {
        return $null
    } finally {
        if ($null -ne $proc) {
            try { $proc.Dispose() } catch {}
        }
    }
}

function Find-CliBinary {
    param(
        [string[]]$Names,
        [string[]]$Candidates,
        [string]$EnvOverride = ''
    )
    if ($EnvOverride -and (Test-Path -LiteralPath $EnvOverride -PathType Leaf)) {
        return $EnvOverride
    }
    foreach ($name in $Names) {
        $cmd = Get-Command -Name $name -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($null -ne $cmd -and $cmd.Source) {
            return [string]$cmd.Source
        }
    }
    foreach ($cand in $Candidates) {
        if ($cand -and (Test-Path -LiteralPath $cand -PathType Leaf)) {
            return $cand
        }
    }
    return ''
}

function Get-FirstLineClean {
    param(
        [string]$Text,
        [int]$MaxLen = 80
    )
    if (-not $Text) {
        return ''
    }
    $lines = $Text -split "[\r\n]+"
    foreach ($ln in $lines) {
        $clean = ([string]$ln).Trim()
        if ($clean) {
            if ($clean.Length -gt $MaxLen) {
                return $clean.Substring(0, $MaxLen)
            }
            return $clean
        }
    }
    return ''
}

function Expand-UserPath {
    param([string]$RawPath)
    if (-not $RawPath) {
        return ''
    }
    $userHome = [string]$env:USERPROFILE
    if ($RawPath -eq '~') {
        return $userHome
    }
    if (($RawPath.StartsWith('~/') -or $RawPath.StartsWith('~\')) -and $userHome) {
        $rest = $RawPath.Substring(2).Replace('/', '\')
        return (Join-Path -Path $userHome -ChildPath $rest)
    }
    return $RawPath
}

# HOST
$hostName = [string]$env:COMPUTERNAME
if (-not $hostName) {
    try { $hostName = [System.Net.Dns]::GetHostName() } catch { $hostName = 'unknown' }
}
Write-Output ("HOST=" + $hostName)
Write-Output "OS=windows"

# ARCH
$rawArch = ([string]$env:PROCESSOR_ARCHITECTURE).Trim().ToLowerInvariant()
if ($rawArch -eq 'amd64' -or $rawArch -eq 'x64' -or $rawArch -eq 'x86_64') {
    $arch = 'x86_64'
} elseif ($rawArch -eq 'arm64' -or $rawArch -eq 'aarch64') {
    $arch = 'arm64'
} elseif ($rawArch) {
    $arch = $rawArch
} else {
    $arch = 'unknown'
}
Write-Output ("ARCH=" + $arch)

# CPU_CORES
$cpuCores = 0
try { $cpuCores = [int][Environment]::ProcessorCount } catch { $cpuCores = 0 }
Write-Output ("CPU_CORES=" + $cpuCores)

# LOADAVG (normalized from CPU LoadPercentage to core-scaled load average)
$loadStr = '0.00'
try {
    $procs = @(Get-CimInstance -ClassName Win32_Processor -ErrorAction Stop)
    if ($procs.Count -gt 0) {
        $sumLoad = 0.0
        $cntLoad = 0
        foreach ($p in $procs) {
            if ($null -ne $p.LoadPercentage) {
                $sumLoad += [double]$p.LoadPercentage
                $cntLoad += 1
            }
        }
        if ($cntLoad -gt 0) {
            $avgPct = $sumLoad / $cntLoad
            $effCores = if ($cpuCores -gt 0) { [double]$cpuCores } else { 1.0 }
            $scaled = ($avgPct / 100.0) * $effCores
            $loadStr = [string]::Format([System.Globalization.CultureInfo]::InvariantCulture, '{0:F2}', $scaled)
        }
    }
} catch {}
Write-Output ("LOADAVG=" + $loadStr)

# MEM=<used_mb>/<total_mb>
$memOut = 'unknown'
try {
    $osInfo = Get-CimInstance -ClassName Win32_OperatingSystem -ErrorAction Stop
    if ($null -ne $osInfo -and $null -ne $osInfo.TotalVisibleMemorySize -and $null -ne $osInfo.FreePhysicalMemory) {
        $totalKb = [double]$osInfo.TotalVisibleMemorySize
        $freeKb = [double]$osInfo.FreePhysicalMemory
        if ($totalKb -gt 0) {
            $totalMb = [int][Math]::Round($totalKb / 1024.0)
            $usedMb = [int][Math]::Max(0, [Math]::Round(($totalKb - $freeKb) / 1024.0))
            $memOut = "$usedMb/$totalMb"
        }
    }
} catch {}
Write-Output ("MEM=" + $memOut)

# DISK=<used>G/<total>G (<pct>%)
$diskOut = 'unknown'
try {
    $sysDrive = [string]$env:SystemDrive
    if (-not $sysDrive) { $sysDrive = 'C:' }
    $disk = Get-CimInstance -ClassName Win32_LogicalDisk -Filter ("DeviceID='" + $sysDrive.Replace("'", "''") + "'") -ErrorAction Stop
    if ($null -ne $disk -and $null -ne $disk.Size -and [double]$disk.Size -gt 0) {
        $totalBytes = [double]$disk.Size
        $freeBytes = [double]$disk.FreeSpace
        $usedBytes = [Math]::Max(0.0, $totalBytes - $freeBytes)
        $usedG = [int][Math]::Round($usedBytes / 1GB)
        $totalG = [int][Math]::Round($totalBytes / 1GB)
        $pct = [int][Math]::Round(($usedBytes / $totalBytes) * 100.0)
        $diskOut = "${usedG}G/${totalG}G (${pct}%)"
    }
} catch {}
Write-Output ("DISK=" + $diskOut)

# GPU (bounded nvidia-smi -> Win32_VideoController skipping Microsoft Basic Display Adapter)
$gpuOut = ''
try {
    $nvSmi = Find-CliBinary -Names @('nvidia-smi') -Candidates @(
        'C:\Windows\System32\nvidia-smi.exe',
        'C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe'
    )
    if ($nvSmi) {
        $nvRes = Invoke-BoundedProcess -FilePath $nvSmi -Arguments '--query-gpu=name,memory.used,memory.total --format=csv,noheader' -TimeoutMs 600
        if ($null -ne $nvRes -and $nvRes.ExitCode -eq 0 -and $nvRes.StdOut) {
            $gpuOut = Get-FirstLineClean -Text $nvRes.StdOut -MaxLen 120
        }
    }
} catch {}
if (-not $gpuOut) {
    try {
        $adapters = @(Get-CimInstance -ClassName Win32_VideoController -ErrorAction Stop)
        $names = @()
        foreach ($ad in $adapters) {
            $nm = ([string]$ad.Name).Trim()
            if (-not $nm) { continue }
            $low = $nm.ToLowerInvariant()
            if ($low.Contains('microsoft basic display') -or $low.Contains('microsoft remote display')) {
                continue
            }
            $names += $nm
            if ($names.Count -ge 2) { break }
        }
        if ($names.Count -gt 0) {
            $joined = ($names -join ' + ') -replace '[\r\n\t ]+', ' '
            $joined = $joined.Trim()
            if ($joined.Length -gt 120) { $joined = $joined.Substring(0, 120) }
            $gpuOut = $joined
        }
    } catch {}
}
if (-not $gpuOut) { $gpuOut = 'none' }
Write-Output ("GPU=" + $gpuOut)

# RC_DAEMON & LS_COUNT
$rcDaemon = 'inactive'
$lsCount = 0
try {
    $wprocs = @(Get-CimInstance -ClassName Win32_Process -ErrorAction Stop)
    foreach ($wp in $wprocs) {
        $pName = ([string]$wp.Name).ToLowerInvariant()
        $cmdLine = ([string]$wp.CommandLine).ToLowerInvariant()
        if ($pName.Contains('language_server')) {
            $lsCount += 1
        }
        if ($cmdLine.Contains('agy remote-control') -or $cmdLine.Contains('antigravity-cli-daemon')) {
            $rcDaemon = 'active'
        }
    }
} catch {
    try {
        $lsCount = @(Get-Process -ErrorAction SilentlyContinue | Where-Object { ([string]$_.ProcessName).ToLowerInvariant().Contains('language_server') }).Count
    } catch {
        $lsCount = 0
    }
}
Write-Output ("RC_DAEMON=" + $rcDaemon)
Write-Output ("LS_COUNT=" + $lsCount)

# CLI discovery paths
$userProfile = [string]$env:USERPROFILE
$localApp = [string]$env:LOCALAPPDATA

$agyCandidates = @()
$aaCandidates = @()
$agyisCandidates = @()
if ($userProfile) {
    $agyCandidates += (Join-Path $userProfile '.gemini\antigravity\bin\agy.exe')
    $agyCandidates += (Join-Path $userProfile '.gemini\antigravity\bin\agy.cmd')
    $agyCandidates += (Join-Path $userProfile '.gemini\antigravity-cli\bin\agy.exe')
    $agyCandidates += (Join-Path $userProfile '.gemini\antigravity-cli\bin\agy.cmd')
    $agyCandidates += (Join-Path $userProfile '.local\bin\agy.exe')
    $agyCandidates += (Join-Path $userProfile '.local\bin\agy.cmd')
    $agyCandidates += (Join-Path $userProfile '.cargo\bin\agy.exe')
    $aaCandidates += (Join-Path $userProfile '.gemini\antigravity\bin\agentapi.exe')
    $aaCandidates += (Join-Path $userProfile '.gemini\antigravity\bin\agentapi.cmd')
    $aaCandidates += (Join-Path $userProfile '.local\bin\agentapi.exe')
    $aaCandidates += (Join-Path $userProfile '.local\bin\agentapi.cmd')
    $agyisCandidates += (Join-Path $userProfile '.local\bin\agyis.exe')
    $agyisCandidates += (Join-Path $userProfile '.local\bin\agyis.cmd')
}
if ($localApp) {
    $agyCandidates += (Join-Path $localApp 'Programs\antigravity\agy.exe')
    $agyCandidates += (Join-Path $localApp 'agy\agy.exe')
    $aaCandidates += (Join-Path $localApp 'Programs\antigravity\agentapi.exe')
    $agyisCandidates += (Join-Path $localApp 'Programs\agyis\agyis.exe')
    $agyisCandidates += (Join-Path $localApp 'uv\bin\agyis.exe')
}

# AGY_CLI
$agyBin = Find-CliBinary -Names @('agy', 'agy.exe', 'agy.cmd') -Candidates $agyCandidates
if ($agyBin) {
    $agyVerRes = Invoke-BoundedProcess -FilePath $agyBin -Arguments '--version' -TimeoutMs 2000
    $agyVer = ''
    if ($null -ne $agyVerRes) {
        $agyVer = Get-FirstLineClean -Text ([string]$agyVerRes.StdOut + "`n" + [string]$agyVerRes.StdErr) -MaxLen 80
    }
    if (-not $agyVer) { $agyVer = 'available' }
    Write-Output ("AGY_CLI=" + $agyVer)
} else {
    Write-Output "AGY_CLI=missing"
}

# AGENTAPI
$aaBin = Find-CliBinary -Names @('agentapi', 'agentapi.exe', 'agentapi.cmd') -Candidates $aaCandidates -EnvOverride ([string]$env:ANTIGRAVITY_AGENTAPI_EXE)
if ($aaBin) {
    Write-Output "AGENTAPI=available"
} else {
    Write-Output "AGENTAPI=missing"
}

# AGYIS_CLI
$agyisBin = Find-CliBinary -Names @('agyis', 'agyis.exe', 'agyis.cmd') -Candidates $agyisCandidates
if ($agyisBin) {
    $agyisVerRes = Invoke-BoundedProcess -FilePath $agyisBin -Arguments '--version' -TimeoutMs 2000
    $agyisVer = ''
    if ($null -ne $agyisVerRes) {
        $agyisVer = Get-FirstLineClean -Text ([string]$agyisVerRes.StdOut + "`n" + [string]$agyisVerRes.StdErr) -MaxLen 80
    }
    if (-not $agyisVer) { $agyisVer = 'available' }
    Write-Output ("AGYIS_CLI=" + $agyisVer)
} else {
    Write-Output "AGYIS_CLI=missing"
}

# GIT=<path>|<branch>|<head>|<dirty_count>
$gitBin = Find-CliBinary -Names @('git', 'git.exe') -Candidates @(
    'C:\Program Files\Git\cmd\git.exe',
    'C:\Program Files\Git\bin\git.exe'
)
foreach ($rawRoot in @($RepoRoots)) {
    $rootStr = ([string]$rawRoot).Trim()
    if (-not $rootStr) { continue }
    $expRoot = Expand-UserPath -RawPath $rootStr
    $dotGit = ''
    try {
        if ($expRoot -and (Test-Path -LiteralPath $expRoot -PathType Container)) {
            $dotGit = Join-Path -Path $expRoot -ChildPath '.git'
        }
    } catch {
        $dotGit = ''
    }
    if (-not $gitBin -or -not $dotGit -or -not (Test-Path -LiteralPath $dotGit)) {
        Write-Output ("GIT=" + $rootStr + "|missing|none|0")
        continue
    }
    $br = 'detached'
    $hd = 'none'
    $dr = 0
    try {
        $brOut = & $gitBin -C $expRoot rev-parse --abbrev-ref HEAD 2>$null
        if ($LASTEXITCODE -eq 0 -and $brOut) {
            $brClean = Get-FirstLineClean -Text ([string]($brOut -join "`n")) -MaxLen 120
            if ($brClean) { $br = $brClean }
        }
        $hdOut = & $gitBin -C $expRoot rev-parse --short HEAD 2>$null
        if ($LASTEXITCODE -eq 0 -and $hdOut) {
            $hdClean = Get-FirstLineClean -Text ([string]($hdOut -join "`n")) -MaxLen 40
            if ($hdClean) { $hd = $hdClean }
        }
        $stOut = @(& $gitBin -C $expRoot status --porcelain 2>$null)
        if ($LASTEXITCODE -eq 0) {
            $dr = @($stOut | Where-Object { ([string]$_).Trim().Length -gt 0 }).Count
        }
    } catch {}
    Write-Output ("GIT=" + $rootStr + "|" + $br + "|" + $hd + "|" + $dr)
}

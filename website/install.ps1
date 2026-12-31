# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)
#
# Fail-closed Windows PowerShell installer for Agyis Harness (`agyis-harness`).
# Served at: https://kuasha420.github.io/agyis-harness/install.ps1
# Compatible with Windows PowerShell 5.1+ and PowerShell 7+.
# Never edits Antigravity `config.json` directly and never requires admin rights.

[CmdletBinding()]
param(
    [Alias('h')]
    [switch]$Help,
    [switch]$DryRun,
    [switch]$Dev,
    [switch]$Copy,
    [switch]$Symlink,
    [switch]$AllSurfaces,
    [ValidateSet('stable', 'rc', 'dev')]
    [string]$Channel = 'stable',
    [string]$Version = '',
    [string]$Repo = 'kuasha420/agyis-harness',
    [switch]$SkipPath,
    [switch]$NoDoctor,
    [Alias('y')]
    [switch]$Yes
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$Script:PinnedPython = '3.14'
$Script:MinPythonSpec = '>=3.12'
$Script:UserHome = [Environment]::GetEnvironmentVariable('USERPROFILE')
if (-not $Script:UserHome) {
    $Script:UserHome = $HOME
}
$Script:LocalBinDir = Join-Path $Script:UserHome '.local\bin'
$Script:LastNativeExitCode = 0

function Write-Info {
    param([string]$Message)
    Write-Host $Message
}

function Write-WarnLine {
    param([string]$Message)
    Write-Host ("WARNING: " + $Message) -ForegroundColor Yellow
}

function Stop-Install {
    param([string]$Message)
    Write-Host ("ERROR: " + $Message) -ForegroundColor Red
    exit 1
}

function Show-Usage {
    @'
Usage: install.ps1 [options]

Install Agyis Harness (`agyis`) on Windows using uv with fail-closed SHA-256 verification.
Compatible with Windows PowerShell 5.1+ and PowerShell 7+. Zero admin rights required.

Options:
  -Help, -h              Show this help message and exit
  -DryRun                Print planned actions without modifying the system or hitting network
  -Dev                   Install editable package from a local agyis-harness checkout
  -Copy                  Install global plugin in copy mode (default on Windows)
  -Symlink               Install global plugin in symlink mode (requires Developer Mode on Windows)
  -AllSurfaces           Sync all Antigravity surfaces (enabled by default; pass -AllSurfaces:$false to skip)
  -Channel <name>        Release channel: stable, rc, or dev (default: stable)
  -Version <tag>         Pin an exact GitHub release tag (e.g. v2.2.0 or 2.2.0)
  -Repo <owner/repo>     GitHub repository (default: kuasha420/agyis-harness)
  -SkipPath              Do not add %USERPROFILE%\.local\bin to the User PATH
  -NoDoctor              Skip `agyis doctor` post-install audit
  -Yes, -y               Auto-confirm bootstrapping `uv` if missing
'@ | Write-Host
}

function Enable-Tls12 {
    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    } catch {
        # Best-effort on older runtimes; PowerShell 7+ defaults to TLS 1.2+.
    }
}

function Assert-HttpsUrl {
    param([string]$Url)
    if (-not $Url -or -not $Url.StartsWith('https://', [System.StringComparison]::OrdinalIgnoreCase)) {
        Stop-Install ("Refusing non-HTTPS URL: " + $Url)
    }
}

function Test-SafeRepo {
    param([string]$RepoSlug)
    return ($RepoSlug -match '^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$')
}

function Test-SafeVersion {
    param([string]$Tag)
    return ($Tag -match '^[A-Za-z0-9._+-]+$')
}

function Find-UvBinary {
    $cmd = Get-Command uv -ErrorAction SilentlyContinue
    if ($cmd) {
        return $cmd.Source
    }
    $candidates = @(
        (Join-Path $Script:LocalBinDir 'uv.exe'),
        (Join-Path $Script:UserHome 'scoop\shims\uv.exe'),
        (Join-Path $Script:UserHome '.cargo\bin\uv.exe')
    )
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path -LiteralPath $candidate -PathType Leaf)) {
            return $candidate
        }
    }
    return $null
}

function Test-DirOnPathString {
    param(
        [string]$PathValue,
        [string]$TargetDir
    )
    if (-not $PathValue) {
        return $false
    }
    $normTarget = $TargetDir.TrimEnd('\', '/').ToLowerInvariant()
    foreach ($entry in ($PathValue -split ';')) {
        $trimmed = $entry.Trim().TrimEnd('\', '/').ToLowerInvariant()
        if ($trimmed -and ($trimmed -eq $normTarget)) {
            return $true
        }
    }
    return $false
}

function Add-LocalBinToUserPath {
    param(
        [switch]$DryRunMode,
        [switch]$Skip
    )
    if ($Skip) {
        if ($DryRunMode) {
            Write-Info "[dry-run] Skipping User PATH update (-SkipPath)."
        }
        return
    }
    $currentUserPath = [Environment]::GetEnvironmentVariable('Path', 'User')
    $alreadyInUser = Test-DirOnPathString -PathValue $currentUserPath -TargetDir $Script:LocalBinDir
    if ($alreadyInUser) {
        Write-Info ("User PATH already contains " + $Script:LocalBinDir)
    } elseif ($DryRunMode) {
        Write-Info ("[dry-run] Would append " + $Script:LocalBinDir + " to User PATH (never touches Machine/HKLM).")
    } else {
        if ($currentUserPath -and -not $currentUserPath.EndsWith(';')) {
            $newUserPath = $currentUserPath + ';' + $Script:LocalBinDir
        } elseif ($currentUserPath) {
            $newUserPath = $currentUserPath + $Script:LocalBinDir
        } else {
            $newUserPath = $Script:LocalBinDir
        }
        [Environment]::SetEnvironmentVariable('Path', $newUserPath, 'User')
        Write-Info ("Added " + $Script:LocalBinDir + " to User PATH.")
    }

    if (-not $DryRunMode) {
        if (-not (Test-DirOnPathString -PathValue $env:PATH -TargetDir $Script:LocalBinDir)) {
            $env:PATH = $Script:LocalBinDir + ';' + $env:PATH
        }
    }
}

function Invoke-NativeCommand {
    param(
        [Parameter(Mandatory = $true)][string]$FilePath,
        [string[]]$Arguments = @(),
        [string]$ErrorMessage = '',
        [switch]$AllowFailure
    )
    $prevPref = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    $Script:LastNativeExitCode = 0
    try {
        & $FilePath @Arguments
        $Script:LastNativeExitCode = if (Test-Path Variable:global:LASTEXITCODE) { [int]$global:LASTEXITCODE } else { 0 }
    } finally {
        $ErrorActionPreference = $prevPref
    }
    if (-not $AllowFailure -and $Script:LastNativeExitCode -ne 0) {
        if ($ErrorMessage) {
            Stop-Install ($ErrorMessage + " (exit " + $Script:LastNativeExitCode + ")")
        }
        Stop-Install ("Command failed (exit " + $Script:LastNativeExitCode + "): " + $FilePath + " " + ($Arguments -join ' '))
    }
}

function Install-UvIfMissing {
    param(
        [switch]$DryRunMode,
        [switch]$AssumeYes
    )
    $existing = Find-UvBinary
    if ($existing) {
        Write-Info ("Found uv: " + $existing)
        return $existing
    }

    if ($DryRunMode) {
        Write-Info "[dry-run] uv not found on PATH; would bootstrap uv from https://astral.sh/uv/install.ps1 (or install via Scoop: 'scoop install uv' / winget: 'winget install --id=astral-sh.uv -e')."
        return 'uv'
    }

    Write-WarnLine "uv is required but was not found."
    Write-Info "  Alternative package manager installs:"
    Write-Info "    scoop install uv"
    Write-Info "    winget install --id=astral-sh.uv -e"

    if (-not $AssumeYes) {
        try {
            $answer = Read-Host "Bootstrap uv now from https://astral.sh/uv/install.ps1? [y/N]"
        } catch {
            Stop-Install "uv is required. Re-run with -Yes or install via Scoop/winget."
        }
        if ($answer -notin @('y', 'Y', 'yes', 'YES')) {
            Stop-Install "Aborted: uv is required. Install uv manually and re-run."
        }
    }

    Enable-Tls12
    $uvUrl = 'https://astral.sh/uv/install.ps1'
    Assert-HttpsUrl -Url $uvUrl
    $tmpScript = Join-Path ([System.IO.Path]::GetTempPath()) ("uv-install-" + [Guid]::NewGuid().ToString('N') + ".ps1")
    try {
        Write-Info ("Bootstrapping uv from " + $uvUrl + " ...")
        Invoke-WebRequest -UseBasicParsing -Uri $uvUrl -OutFile $tmpScript
        Invoke-NativeCommand -FilePath 'powershell' -Arguments @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $tmpScript) -ErrorMessage 'uv bootstrap script failed'
    } finally {
        if (Test-Path -LiteralPath $tmpScript) {
            Remove-Item -LiteralPath $tmpScript -Force -ErrorAction SilentlyContinue
        }
    }

    $installed = Find-UvBinary
    if (-not $installed) {
        Stop-Install ("uv installation finished, but uv.exe was not found in " + $Script:LocalBinDir + " or PATH.")
    }
    return $installed
}

function Test-FileSha256 {
    param(
        [string]$FilePath,
        [string]$ChecksumsPath
    )
    if (-not (Test-Path -LiteralPath $FilePath -PathType Leaf)) {
        Stop-Install ("Wheel file not found: " + $FilePath)
    }
    if (-not (Test-Path -LiteralPath $ChecksumsPath -PathType Leaf)) {
        Stop-Install ("Checksums file not found: " + $ChecksumsPath)
    }

    $targetName = [System.IO.Path]::GetFileName($FilePath)
    $expected = ''
    foreach ($line in (Get-Content -LiteralPath $ChecksumsPath -Encoding UTF8)) {
        if ($line -match '^\s*([0-9a-fA-F]{64})\s+\*?(.+?)\s*$') {
            $hash = $Matches[1].ToLowerInvariant()
            $entryName = [System.IO.Path]::GetFileName(($Matches[2] -replace '\\', '/'))
            if ($entryName -eq $targetName) {
                $expected = $hash
                break
            }
        }
    }

    if (-not $expected) {
        Stop-Install ("Missing SHA-256 entry for '" + $targetName + "' in " + $ChecksumsPath + "; refusing unverified install.")
    }

    $actual = (Get-FileHash -LiteralPath $FilePath -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actual -ne $expected) {
        Stop-Install ("SHA-256 mismatch for '" + $targetName + "': expected " + $expected + ", got " + $actual)
    }
    Write-Info ("Verified SHA-256 for " + $targetName + " (" + $actual + ").")
}

function Resolve-DevCheckout {
    $candidates = @()
    if ($PSScriptRoot) {
        $candidates += $PSScriptRoot
    }
    $candidates += (Get-Location).Path

    foreach ($dir in $candidates) {
        $pyproject = Join-Path $dir 'pyproject.toml'
        if (Test-Path -LiteralPath $pyproject -PathType Leaf) {
            return (Resolve-Path -LiteralPath $dir).Path
        }
    }
    return $null
}

function Expand-ReleaseList {
    param([object]$Payload)
    $result = @()
    if ($null -eq $Payload) {
        return ,$result
    }
    if ($Payload -is [System.Array] -or ($Payload -is [System.Collections.IEnumerable] -and -not ($Payload -is [string]))) {
        foreach ($item in $Payload) {
            if ($null -eq $item) {
                continue
            }
            if ($item -is [System.Array] -or ($item -is [System.Collections.IEnumerable] -and -not ($item -is [string]))) {
                foreach ($nested in $item) {
                    if ($null -ne $nested) {
                        $result += $nested
                    }
                }
            } else {
                $result += $item
            }
        }
    } else {
        $result += $Payload
    }
    return ,$result
}

function Resolve-InstalledAgyisBinary {
    param(
        [string]$LocalBinDir = $Script:LocalBinDir,
        [string]$UvToolBinDir = $env:UV_TOOL_BIN_DIR
    )
    $invalidChars = [System.IO.Path]::GetInvalidPathChars()
    $candidates = @()
    foreach ($dir in @($UvToolBinDir, $LocalBinDir)) {
        if ([string]::IsNullOrWhiteSpace($dir)) {
            continue
        }
        if ($dir.IndexOfAny($invalidChars) -ge 0) {
            continue
        }
        $candidates += (Join-Path $dir 'agyis.exe')
    }
    foreach ($candidate in $candidates) {
        if (-not [string]::IsNullOrWhiteSpace($candidate) -and (Test-Path -LiteralPath $candidate -PathType Leaf)) {
            return $candidate
        }
    }
    $agyisCmd = Get-Command agyis -CommandType Application -TotalCount 1 -ErrorAction SilentlyContinue
    if ($agyisCmd -and $agyisCmd.Source) {
        return $agyisCmd.Source
    }
    return $null
}

function Select-VerifiedWheelAssets {
    param(
        [Parameter(Mandatory = $true)][object]$Release
    )
    if ($null -eq $Release.PSObject.Properties['assets'] -or -not $Release.assets) {
        return $null
    }
    $wheelUrl = ''
    $wheelName = ''
    $sumsUrl = ''
    foreach ($asset in $Release.assets) {
        $name = [string]$asset.name
        $url = [string]$asset.browser_download_url
        if ($name -eq 'SHA256SUMS.txt' -and $url) {
            $sumsUrl = $url
        } elseif ($name.EndsWith('.whl') -and $url) {
            if (-not $wheelUrl -or $name.StartsWith('agyis_harness-')) {
                $wheelUrl = $url
                $wheelName = $name
            }
        }
    }
    if (-not $wheelUrl -or -not $wheelName -or -not $sumsUrl) {
        return $null
    }
    if ($wheelName -notmatch '^[A-Za-z0-9._-]+\.whl$' -or $wheelName.Contains('..')) {
        Stop-Install ("Unsafe wheel filename in release metadata: " + $wheelName)
    }
    Assert-HttpsUrl -Url $wheelUrl
    Assert-HttpsUrl -Url $sumsUrl
    return @{
        Tag       = [string]$Release.tag_name
        WheelName = $wheelName
        WheelUrl  = $wheelUrl
        SumsUrl   = $sumsUrl
    }
}

function Get-ReleaseAssets {
    param(
        [string]$RepoSlug,
        [string]$ReleaseVersion,
        [string]$ReleaseChannel = 'stable'
    )
    Enable-Tls12
    $headers = @{ 'User-Agent' = 'agyis-harness-installer-ps1' }
    if ($ReleaseVersion) {
        if ($ReleaseVersion.StartsWith('v')) {
            $apiTag = $ReleaseVersion
        } else {
            $apiTag = 'v' + $ReleaseVersion
        }
        $apiUrl = 'https://api.github.com/repos/' + $RepoSlug + '/releases/tags/' + $apiTag
        Assert-HttpsUrl -Url $apiUrl
        Write-Info ("Querying GitHub releases: " + $apiUrl)
        $release = Invoke-RestMethod -UseBasicParsing -Uri $apiUrl -Headers $headers
        $selected = Select-VerifiedWheelAssets -Release $release
        if (-not $selected) {
            Stop-Install ("Release " + $release.tag_name + " is missing a downloadable .whl asset or SHA256SUMS.txt; refusing unverified install.")
        }
        return $selected
    }

    if ($ReleaseChannel -eq 'rc') {
        $apiUrl = 'https://api.github.com/repos/' + $RepoSlug + '/releases?per_page=30'
        Assert-HttpsUrl -Url $apiUrl
        Write-Info ("Querying GitHub releases (channel=rc): " + $apiUrl)
        $rawReleases = Invoke-RestMethod -UseBasicParsing -Uri $apiUrl -Headers $headers
        $releases = Expand-ReleaseList -Payload $rawReleases
        foreach ($rel in $releases) {
            if ($null -eq $rel) {
                continue
            }
            if ($null -ne $rel.PSObject.Properties['draft'] -and [bool]$rel.draft) {
                continue
            }
            $selected = Select-VerifiedWheelAssets -Release $rel
            if ($selected) {
                return $selected
            }
        }
        Stop-Install ("No non-draft release with both a .whl asset and SHA256SUMS.txt found for channel 'rc' in " + $RepoSlug + ".")
    }

    $apiUrl = 'https://api.github.com/repos/' + $RepoSlug + '/releases/latest'
    Assert-HttpsUrl -Url $apiUrl
    Write-Info ("Querying GitHub releases: " + $apiUrl)
    $release = Invoke-RestMethod -UseBasicParsing -Uri $apiUrl -Headers $headers
    $selected = Select-VerifiedWheelAssets -Release $release
    if (-not $selected) {
        Stop-Install ("Release " + $release.tag_name + " is missing a downloadable .whl asset or SHA256SUMS.txt; refusing unverified install.")
    }
    return $selected
}

# --- Main ---

if ($Help) {
    Show-Usage
    exit 0
}

if ($Copy -and $Symlink) {
    Stop-Install "Cannot specify both -Copy and -Symlink."
}

if (-not (Test-SafeRepo -RepoSlug $Repo)) {
    Stop-Install ("Invalid -Repo '" + $Repo + "'. Expected owner/repo.")
}

if ($Version -and -not (Test-SafeVersion -Tag $Version)) {
    Stop-Install ("Invalid characters in -Version '" + $Version + "'.")
}

if ($Symlink) {
    $linkModeFlag = '--symlink'
    $linkModeLabel = 'symlink'
} else {
    $linkModeFlag = '--copy'
    $linkModeLabel = 'copy'
}

if ($PSBoundParameters.ContainsKey('AllSurfaces')) {
    $useAllSurfaces = $AllSurfaces.IsPresent
} else {
    $useAllSurfaces = $true
}

$pluginArgs = @('install', '--global', $linkModeFlag)
if ($useAllSurfaces) {
    $pluginArgs += '--all-surfaces'
}

Write-Info ("Agyis Harness Windows installer — mode: " + $linkModeLabel + ", channel: " + $Channel + ", repo: " + $Repo)

if ($env:AGYIS_SKIP_CONFIG_JSON_WRITE) {
    Write-Info ("Respecting AGYIS_SKIP_CONFIG_JSON_WRITE=" + $env:AGYIS_SKIP_CONFIG_JSON_WRITE + " (Antigravity config.json will not be modified).")
}

if ($DryRun) {
    $null = Install-UvIfMissing -DryRunMode -AssumeYes:$Yes
    Write-Info ("[dry-run] Would ensure CPython " + $Script:PinnedPython + " (" + $Script:MinPythonSpec + ") via: uv python install " + $Script:PinnedPython)
    if ($Dev) {
        $checkout = Resolve-DevCheckout
        if ($checkout) {
            Write-Info ("[dry-run] Would install editable checkout via: uv tool install --force --editable --python " + $Script:PinnedPython + " `"$checkout`"")
        } else {
            Write-Info ("[dry-run] Would install editable checkout via: uv tool install --force --editable --python " + $Script:PinnedPython + " <local-checkout>")
        }
    } elseif (-not $Version -and $Channel -eq 'dev') {
        $devTarget = 'git+https://github.com/' + $Repo + '.git@develop'
        Write-Info ("[dry-run] Would install from dev branch (channel=dev): " + $devTarget)
        Write-Info ("[dry-run] Would run: uv tool install --force --python `"" + $Script:MinPythonSpec + "`" " + $devTarget)
    } else {
        if ($Version) {
            Write-Info ("[dry-run] Would fetch release '" + $Version + "' from " + $Repo + ", verify SHA256SUMS.txt, and install wheel.")
        } else {
            Write-Info ("[dry-run] Would fetch latest '" + $Channel + "' release from " + $Repo + ", verify SHA256SUMS.txt, and install wheel.")
        }
        Write-Info ("[dry-run] Would run: uv tool install --force --python " + $Script:PinnedPython + " <verified-release-wheel>")
    }
    Write-Info ("[dry-run] Would run: agyis " + ($pluginArgs -join ' '))
    Add-LocalBinToUserPath -DryRunMode -Skip:$SkipPath
    if (-not $NoDoctor) {
        Write-Info "[dry-run] Would run: agyis doctor"
    }
    Write-Info "[dry-run] Done (no changes made)."
    exit 0
}

$uvBin = Install-UvIfMissing -AssumeYes:$Yes

Write-Info ("Ensuring CPython " + $Script:PinnedPython + " (" + $Script:MinPythonSpec + ") via uv ...")
Invoke-NativeCommand -FilePath $uvBin -Arguments @('python', 'install', $Script:PinnedPython) -ErrorMessage ("Failed to install CPython " + $Script:PinnedPython + " via uv")

$tmpDir = $null
try {
    if ($Dev) {
        $checkout = Resolve-DevCheckout
        if (-not $checkout) {
            Stop-Install "Could not locate a local agyis-harness checkout containing pyproject.toml for -Dev."
        }
        Write-Info ("Installing editable checkout via uv: " + $checkout)
        Invoke-NativeCommand -FilePath $uvBin -Arguments @('tool', 'install', '--force', '--editable', '--python', $Script:PinnedPython, $checkout) -ErrorMessage 'uv tool install --editable failed'
    } elseif (-not $Version -and $Channel -eq 'dev') {
        $devTarget = 'git+https://github.com/' + $Repo + '.git@develop'
        Write-WarnLine ("Installing unverified source from " + $devTarget + " (channel=dev).")
        Invoke-NativeCommand -FilePath $uvBin -Arguments @('tool', 'install', '--force', '--python', $Script:MinPythonSpec, $devTarget) -ErrorMessage 'uv tool install (channel=dev) failed'
    } else {
        $assets = Get-ReleaseAssets -RepoSlug $Repo -ReleaseVersion $Version -ReleaseChannel $Channel
        $tmpDir = Join-Path ([System.IO.Path]::GetTempPath()) ("agyis-install-" + [Guid]::NewGuid().ToString('N'))
        New-Item -ItemType Directory -Path $tmpDir -Force | Out-Null

        $sumsFile = Join-Path $tmpDir 'SHA256SUMS.txt'
        $wheelFile = Join-Path $tmpDir $assets.WheelName

        Write-Info ("Downloading " + $assets.Tag + ": SHA256SUMS.txt and " + $assets.WheelName + " ...")
        Invoke-WebRequest -UseBasicParsing -Uri $assets.SumsUrl -OutFile $sumsFile
        Invoke-WebRequest -UseBasicParsing -Uri $assets.WheelUrl -OutFile $wheelFile

        Test-FileSha256 -FilePath $wheelFile -ChecksumsPath $sumsFile

        Write-Info ("Installing CLI via uv: " + $assets.WheelName)
        Invoke-NativeCommand -FilePath $uvBin -Arguments @('tool', 'install', '--force', '--python', $Script:PinnedPython, $wheelFile) -ErrorMessage 'uv tool install failed'
    }
} finally {
    if ($tmpDir -and (Test-Path -LiteralPath $tmpDir)) {
        Remove-Item -LiteralPath $tmpDir -Recurse -Force -ErrorAction SilentlyContinue
    }
}

Add-LocalBinToUserPath -Skip:$SkipPath

$agyisBin = Resolve-InstalledAgyisBinary
if (-not $agyisBin) {
    $checkedLocations = @()
    if (-not [string]::IsNullOrWhiteSpace($env:UV_TOOL_BIN_DIR)) {
        $checkedLocations += ("UV_TOOL_BIN_DIR (" + $env:UV_TOOL_BIN_DIR + ")")
    }
    $checkedLocations += (Join-Path $Script:LocalBinDir 'agyis.exe')
    $checkedLocations += 'PATH'
    Stop-Install ("agyis executable not found after uv tool install (checked " + ($checkedLocations -join ', ') + ").")
}

$hadPythonUtf8 = Test-Path Env:PYTHONUTF8
$prevPythonUtf8 = if ($hadPythonUtf8) { $env:PYTHONUTF8 } else { $null }
try {
    $env:PYTHONUTF8 = '1'
    Write-Info ("Registering global Antigravity plugin: agyis " + ($pluginArgs -join ' '))
    Invoke-NativeCommand -FilePath $agyisBin -Arguments $pluginArgs -ErrorMessage ("agyis " + ($pluginArgs -join ' ') + " failed")

    if (-not $NoDoctor) {
        Write-Info "Running health audit: agyis doctor"
        Invoke-NativeCommand -FilePath $agyisBin -Arguments @('doctor') -AllowFailure
        if ($Script:LastNativeExitCode -ne 0) {
            Write-WarnLine "agyis doctor reported issues above. Review them or run 'agyis doctor --heal'."
        }
    }
} finally {
    if ($hadPythonUtf8) {
        $env:PYTHONUTF8 = $prevPythonUtf8
    } else {
        Remove-Item Env:PYTHONUTF8 -ErrorAction SilentlyContinue
    }
}

Write-Info ""
Write-Info "================================================================="
Write-Info "  Agyis Harness installed successfully!"
Write-Info "================================================================="
Write-Info "  Next steps:"
Write-Info "    1. Reload Antigravity Desktop (Ctrl+Shift+P -> Reload Window)"
Write-Info "       so hooks, skills, themes, sidecar, and MCP tools load."
Write-Info "    2. Inside any project repository, run:"
Write-Info "         agyis onboard ."
Write-Info "    3. Check live readiness with:"
Write-Info "         agyis status; agyis cockpit status"
if ($Symlink) {
    Write-Info ""
    Write-Info "  NOTE: -Symlink requires Windows Developer Mode enabled."
    Write-Info "        Re-run without -Symlink to use default copy mode."
}
Write-Info "================================================================="

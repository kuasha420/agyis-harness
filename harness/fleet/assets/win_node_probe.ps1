# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

# Windows PowerShell 5.1+ / 7+ node status and capability probe.
# Consumes optional injected $RepoRoots = @(...) and emits KEY=VALUE lines.

Set-StrictMode -Version Latest
$ErrorActionPreference='SilentlyContinue'
if(!(Test-Path -LiteralPath 'variable:RepoRoots')){$RepoRoots=@()}
function _T($p,$k){if($k){Test-Path -LiteralPath $p -PathType $k}else{Test-Path -LiteralPath $p}}
function _D($v,$f){if($v){$v}else{$f}}
function _L($t,$m){$s="$t" -split "[\r\n]+"|%{"$_".Trim()}|?{$_}|select -First 1;if(!$s){''}elseif($s.Length -gt $m){$s.Substring(0,$m)}else{$s}}
function _R($f,$a,$ms){
$p=$null;try{
$i=[Diagnostics.ProcessStartInfo]::new($f,$a)
if($f -match '\.(cmd|bat)$'){$i.FileName='cmd.exe';$i.Arguments="/c `"`"$($f.Replace('"',''))`" $a`""}
$i.UseShellExecute=0;$i.RedirectStandardOutput=1;$i.RedirectStandardError=1;$i.CreateNoWindow=1
$p=[Diagnostics.Process]::Start($i);$o=$p.StandardOutput.ReadToEndAsync();$e=$p.StandardError.ReadToEndAsync()
if(!$p.WaitForExit($ms)){$p.Kill();return ''};$p.WaitForExit()
if(!$p.ExitCode -or $a -match 'ver'){return _L ($o.Result+$e.Result) 120}
}catch{}finally{if($p){$p.Dispose()}}
''}
function _F($n,$ds,$ov){
if($ov -and(_T $ov Leaf)){return $ov}
$g=gcm $n -CommandType Application|select -First 1;if($g){return $g.Source}
foreach($d in $ds){foreach($x in '','.exe','.cmd'){$c="$d\$n$x";if(_T $c Leaf){return $c}}}
''}
function _V($b){if(!$b){'missing'}else{_D (_L (_R $b '--version' 2000) 80) 'available'}}
function _E($r){
$x=if($r -eq '~'){$env:USERPROFILE}elseif($r -match '^~[\\/]'){Join-Path $env:USERPROFILE $r.Substring(2)}else{$r}
if($x -match '^[A-Z]:[\\/]+$'){$x.Substring(0,2)+'/'}else{$x -replace '[\\/]+$',''}
}
$u=$env:USERPROFILE;$l=$env:LOCALAPPDATA
$ds=@("$u\.gemini\antigravity\bin","$u\.gemini\antigravity-cli\bin","$u\.local\bin","$u\.cargo\bin","$l\Programs\antigravity","$l\agy","$l\Programs\agyis","$l\uv\bin")
"HOST=$(_D (_D $env:COMPUTERNAME ([Net.Dns]::GetHostName())) 'unknown')"
'OS=windows'
$ra="$env:PROCESSOR_ARCHITECTURE".ToLower()
"ARCH=$(if($ra -match 'arm64|aarch64'){'arm64'}elseif($ra -match 'amd64|x64|x86_64'){'x86_64'}else{_D $ra 'unknown'})"
$cc=[Environment]::ProcessorCount;"CPU_CORES=$cc"
$cp=@(gcim Win32_Processor|?{$null -ne $_.LoadPercentage})
"LOADAVG=$(if($cp.Count){(($cp|measure LoadPercentage -Average).Average/100*$cc).ToString('F2',[cultureinfo]::InvariantCulture)}else{'0.00'})"
$o=gcim Win32_OperatingSystem;"MEM=$(if($o){$m=$o.TotalVisibleMemorySize;'{0}/{1}' -f [int](($m-$o.FreePhysicalMemory)/1024),[int]($m/1024)}else{'unknown'})"
$d=gcim Win32_LogicalDisk|?{$_.DeviceID -eq (_D $env:SystemDrive 'C:')}|select -First 1
"DISK=$(if($d -and $d.Size){$z=$d.Size-$d.FreeSpace;'{0}G/{1}G ({2}%)' -f [int]($z/1GB),[int]($d.Size/1GB),[int]($z/$d.Size*100)}else{'unknown'})"
$nv=_F 'nvidia-smi' @('C:\Program Files\NVIDIA Corporation\NVSMI') ''
$gp=if($nv){_R $nv '--query-gpu=name,memory.used,memory.total --format=csv,noheader' 600}else{''}
if(!$gp){$gp=_L ((@(gcim Win32_VideoController|%{"$($_.Name)".Trim()}|?{$_ -and $_ -notmatch 'microsoft (basic|remote) display'}|select -First 2) -join ' + ') -replace '\s+',' ') 120}
"GPU=$(_D $gp 'none')"
$rc='inactive';$ls=0;foreach($w in @(gcim Win32_Process)){if($w.Name -match 'language_server'){$ls++};if($w.CommandLine -match 'agy remote-control|antigravity-cli-daemon'){$rc='active'}}
"RC_DAEMON=$rc"
"LS_COUNT=$ls"
"AGY_CLI=$(_V (_F 'agy' $ds ''))"
"AGENTAPI=$(if(_F 'agentapi' $ds $env:ANTIGRAVITY_AGENTAPI_EXE){'available'}else{'missing'})"
"AGYIS_CLI=$(_V (_F 'agyis' $ds ''))"
$gb=_F 'git' @('C:\Program Files\Git\cmd','C:\Program Files\Git\bin') ''
foreach($rr in @($RepoRoots)){$rs="$rr".Trim();if(!$rs){continue};$er=_E $rs
if(!$gb -or !(_T $er Container) -or !(_T "$er\.git" '')){ "GIT=$rs|missing|none|0";continue }
$br='detached';$hd='none';$dr=0
$bo=& $gb -C $er rev-parse --abbrev-ref HEAD 2>$null;if(!$LASTEXITCODE -and $bo){$br=_D (_L ($bo -join "`n") 120) $br}
$ho=& $gb -C $er rev-parse --short HEAD 2>$null;if(!$LASTEXITCODE -and $ho){$hd=_D (_L ($ho -join "`n") 40) $hd}
$so=@(& $gb -C $er status --porcelain 2>$null);if(!$LASTEXITCODE){$dr=@($so|?{"$_".Trim()}).Count}
"GIT=$rs|$br|$hd|$dr"}

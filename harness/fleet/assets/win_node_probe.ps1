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
function _S($f,$a,$ms){
$p=$null;try{
$i=[Diagnostics.ProcessStartInfo]::new($f,$a)
if($f -match '\.(cmd|bat)$'){$i.FileName='cmd.exe';$i.Arguments="/c `"`"$($f.Replace('"',''))`" $a`""}
$i.UseShellExecute=0;$i.RedirectStandardOutput=1;$i.RedirectStandardError=1;$i.CreateNoWindow=1
$p=[Diagnostics.Process]::Start($i);$o=$p.StandardOutput.ReadToEndAsync();$null=$p.StandardError.ReadToEndAsync()
return @{p=$p;o=$o;d=[Diagnostics.Stopwatch]::GetTimestamp()+[int64]($ms*[Diagnostics.Stopwatch]::Frequency/1000)}
}catch{if($p){$p.Dispose()};return $null}}
function _W($h){
if(!$h){return $null};$p=$h.p;$o=$h.o;try{
$rem=[int](($h.d-[Diagnostics.Stopwatch]::GetTimestamp())*1000/[Diagnostics.Stopwatch]::Frequency)
if($rem -lt 0){$rem=0}
if(!$p.WaitForExit($rem)){$p.Kill();return $null};$p.WaitForExit()
if(!$p.ExitCode){return _L $o.Result 120}
}catch{}finally{if($p){$p.Dispose()}}
$null}
function _F($n,$ds,$ov){
if($ov -and(_T $ov Leaf)){return $ov}
$g=gcm $n -CommandType Application|select -First 1;if($g){return $g.Source}
foreach($d in $ds){foreach($x in '','.exe','.cmd'){$c="$d\$n$x";if(_T $c Leaf){return $c}}}
''}
function _V($h){if(!$h){'missing'}else{$v=_W $h;if($null -eq $v){'missing'}else{_D (_L $v 80) 'available'}}}
function _E($r){
$x=if($r -eq '~'){$u}elseif($r -match '^~[\\/]'){Join-Path $u $r.Substring(2)}else{$r}
if($x -match '^[A-Z]:[\\/]+$'){$x.Substring(0,2)+'/'}else{$x -replace '[\\/]+$',''}
}
$u=$env:USERPROFILE;$l=$env:LOCALAPPDATA
$ds=@("$u\.gemini\antigravity\bin","$u\.gemini\antigravity-cli\bin","$u\.local\bin","$u\.cargo\bin","$l\Programs\antigravity","$l\agy","$l\Programs\agyis","$l\uv\bin")
$nv=_F 'nvidia-smi' @('C:\Program Files\NVIDIA Corporation\NVSMI') ''
$ab=_F 'agy' $ds ''
$ib=_F 'agyis' $ds ''
$pn=if($nv){_S $nv '--query-gpu=name,memory.used,memory.total --format=csv,noheader' 1200}else{$null}
$pa=if($ab){_S $ab '--version' 2000}else{$null}
$pi=if($ib){_S $ib '--version' 2000}else{$null}
"HOST=$(_D $env:COMPUTERNAME 'unknown')"
'OS=windows'
$ra="$env:PROCESSOR_ARCHITECTURE".ToLower()
"ARCH=$(if($ra -match 'arm64'){'arm64'}elseif($ra -match 'amd64|x64|x86_64'){'x86_64'}else{_D $ra 'unknown'})"
$cc=[int](_D $env:NUMBER_OF_PROCESSORS 0);"CPU_CORES=$cc"
"LOADAVG=0.00"
$o=gcim Win32_OperatingSystem;"MEM=$(if($o){$m=$o.TotalVisibleMemorySize;'{0}/{1}' -f [int](($m-$o.FreePhysicalMemory)/1KB),[int]($m/1KB)}else{'unknown'})"
$sd=_D $env:SystemDrive 'C:'
$di=$null;try{$di=[IO.DriveInfo]::new($sd)}catch{}
"DISK=$(if($di -and $di.IsReady -and $di.TotalSize){$z=$di.TotalSize-$di.AvailableFreeSpace;'{0}G/{1}G ({2}%)' -f [int]($z/1GB),[int]($di.TotalSize/1GB),[int]($z/$di.TotalSize*100)}else{'unknown'})"
$gp=if($pn){_W $pn}else{''}
if(!$gp){$gp=_L ((@(gcim Win32_VideoController|%{"$($_.Name)".Trim()}|?{$_ -and $_ -notmatch 'microsoft (basic|remote) display'}|select -First 2) -join ' + ') -replace '\s+',' ') 120}
"GPU=$(_D $gp 'none')"
$ls=0;foreach($q in [Diagnostics.Process]::GetProcesses()){try{if($q.ProcessName -match 'language_server'){$ls++}}catch{}finally{$q.Dispose()}}
$rc='inactive';foreach($w in @(gcim Win32_Process -Filter "Name='agy.exe' OR Name='node.exe'")){if($w -and $w.CommandLine -match 'agy remote-control|antigravity-cli-daemon'){$rc='active';break}}
"RC_DAEMON=$rc";"LS_COUNT=$ls"
"AGY_CLI=$(_V $pa)"
"AGENTAPI=$(if(_F 'agentapi' $ds $env:ANTIGRAVITY_AGENTAPI_EXE){'available'}else{'missing'})"
"AGYIS_CLI=$(_V $pi)"
$gb=_F 'git' @('C:\Program Files\Git\cmd','C:\Program Files\Git\bin') ''
foreach($rr in @($RepoRoots)){$rs="$rr".Trim();if(!$rs){continue};$er=_E $rs
if(!$gb -or !(_T $er Container) -or !(_T "$er\.git" '')){ "GIT=$rs|missing|none|0";continue }
$br='detached';$hd='none';$dr=0
$bo=& $gb -C $er rev-parse --abbrev-ref HEAD 2>$null;if(!$LASTEXITCODE -and $bo){$br=_D (_L ($bo -join "`n") 120) $br}
$ho=& $gb -C $er rev-parse --short HEAD 2>$null;if(!$LASTEXITCODE -and $ho){$hd=_D (_L ($ho -join "`n") 40) $hd}
$so=@(& $gb -C $er status --porcelain 2>$null);if(!$LASTEXITCODE){$dr=@($so|?{"$_".Trim()}).Count}
"GIT=$rs|$br|$hd|$dr"}

<#
.SYNOPSIS
  L2 Sudamerica on Windows: DXVK, calibrated Option.ini and dxvk.conf, and a launcher that re-applies them.

.DESCRIPTION
  Install mode (default):
    1. Downloads DXVK 3.2.1 (SHA-256 checked) and puts the 32-bit d3d9.dll in <client>\system
       (an existing different d3d9.dll, e.g. ReShade, is kept as d3d9.dll.bak).
    2. Backs up Option.ini once (Option.ini.bak), installs the profile template, the screen size and
       dxvk.conf (frame cap = refresh rate).
    3. Applies the crash-guards and the profile's option_overrides from config\servers.json.
    4. Creates a desktop shortcut that runs this script with -Run.
  -Run: re-applies crash-guards and option_overrides (the client rewrites Option.ini while playing) and starts L2.exe.

  Ban-safe: never touches L2.exe, l2.ini, CliExt.dll or .utx files.

.EXAMPLE
  .\setup_windows.ps1 -ClientDir 'C:\L2Sudamerica' -Perfil optimizado -Width 2560 -Height 1440 -RefreshRate 144
#>
[CmdletBinding()]
param(
    [string]$ClientDir = '',
    [ValidateSet('optimizado', 'asedio')]
    [string]$Perfil = 'optimizado',
    [int]$Width = 0,
    [int]$Height = 0,
    [int]$RefreshRate = 0,
    [switch]$NoDxvk,
    [switch]$NoShortcut,
    [switch]$NonInteractive,
    [switch]$Run,
    [string]$DownloadDir = ''
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'  # Windows PowerShell 5.1 downloads are very slow with the progress bar

$DxvkVersion = '3.2.1'
$DxvkSha256 = '18798917339c189a6b310f7f72a52fb85bbffc3b2c947b7934b5d271e522405c'
$DxvkUrl = "https://github.com/doitsujin/dxvk/releases/download/v$DxvkVersion/dxvk-$DxvkVersion.tar.gz"

# Same as CRASH_GUARDS in scripts/patch_option_ini.py (tests keep both lists equal).
$CrashGuards = [ordered]@{ UseAGP = 'False'; GPUAnimation = 'False'; PostProc = '0'; StartupFullScreen = 'False' }

$Profiles = @{
    optimizado = @{ Id = 'l2suda-optimizado'; Mode = ''; Option = 'Option.optimized.ini.template'; Dxvk = 'dxvk.conf.template'; Label = 'L2 Sudamerica (optimizado)' }
    asedio     = @{ Id = 'l2suda-optimizado'; Mode = 'asedio'; Option = 'Option.siege.ini.template'; Dxvk = 'dxvk.siege.conf.template'; Label = 'L2 Sudamerica (asedio)' }
}

$RepoDir = $PSScriptRoot
$ConfigDir = Join-Path $RepoDir 'config'
$Latin1 = [Text.Encoding]::GetEncoding(28591)  # byte-preserving round trip for the client's ANSI ini files

function Write-Step([string]$Msg) { Write-Host "[L2] $Msg" }

function Fail([string]$Msg) {
    Write-Host "[ERROR] $Msg" -ForegroundColor Red
    exit 1
}

function Get-Sha256([string]$Path) {
    # .NET directly: Get-FileHash lives in a module that is missing when 5.1 inherits a PowerShell 7 PSModulePath
    $sha = [Security.Cryptography.SHA256]::Create()
    $fs = [IO.File]::OpenRead($Path)
    try { return ([BitConverter]::ToString($sha.ComputeHash($fs)) -replace '-', '').ToLowerInvariant() }
    finally { $fs.Dispose(); $sha.Dispose() }
}

function Read-Text([string]$Path) { return $Latin1.GetString([IO.File]::ReadAllBytes($Path)) }

function Write-TextAtomic([string]$Path, [string]$Text) {
    $tmp = "$Path.tmp"
    [IO.File]::WriteAllBytes($tmp, $Latin1.GetBytes($Text))
    if (Test-Path -LiteralPath $Path) { [IO.File]::Replace($tmp, $Path, [NullString]::Value) } else { [IO.File]::Move($tmp, $Path) }
}

function Get-OptionPlan([string]$ProfileId, [string]$Mode) {
    # Section -> ordered key/value plan: option_overrides of the launch mode if it declares them (servers.json
    # "modes", as patch_option_ini.py --mode), else of the profile; then crash-guards (always win).
    $plan = [ordered]@{}
    $data = Get-Content -Raw -LiteralPath (Join-Path $ConfigDir 'servers.json') | ConvertFrom-Json
    $source = $null
    $entry = $data.servers.PSObject.Properties[$ProfileId]
    if ($null -ne $entry) { $source = $entry.Value }
    if ($Mode -ne '') {
        $m = $data.modes.PSObject.Properties[$Mode]
        if ($null -eq $m) { Fail "Modo desconocido en servers.json: $Mode" }
        if ($null -ne $m.Value.PSObject.Properties['option_overrides']) { $source = $m.Value }
    }
    if ($null -ne $source -and $null -ne $source.PSObject.Properties['option_overrides'] -and $null -ne $source.option_overrides) {
        foreach ($sec in $source.option_overrides.PSObject.Properties) {
            $keys = [ordered]@{}
            foreach ($kv in $sec.Value.PSObject.Properties) {
                if ($sec.Name -eq 'Video' -and $CrashGuards.Contains($kv.Name)) {
                    Fail "option_overrides cannot modify crash-guard [Video] $($kv.Name)"
                }
                $keys[$kv.Name] = [string]$kv.Value
            }
            $plan[$sec.Name] = $keys
        }
    }
    if (-not $plan.Contains('Video')) { $plan['Video'] = [ordered]@{} }
    foreach ($k in $CrashGuards.Keys) { $plan['Video'][$k] = $CrashGuards[$k] }
    return $plan
}

function Set-IniValues([string]$Path, $Plan) {
    # Upsert Section/Key=Value pairs (case-insensitive), keeping line endings, order and every other line.
    $text = Read-Text $Path
    $eol = if ($text.Contains("`r`n")) { "`r`n" } else { "`n" }
    $lines = New-Object System.Collections.Generic.List[string]
    foreach ($l in ($text -split "\r?\n")) { $lines.Add($l) }
    $hadTrailing = $text.EndsWith("`n")
    if ($hadTrailing) { $lines.RemoveAt($lines.Count - 1) }

    $want = @{}
    foreach ($sec in $Plan.Keys) {
        $m = @{}
        foreach ($k in $Plan[$sec].Keys) { $m[$k.ToLowerInvariant()] = @($k, $Plan[$sec][$k]) }
        $want[$sec.ToLowerInvariant()] = @{ Name = $sec; Keys = $m; Found = @{}; End = -1 }
    }

    $out = New-Object System.Collections.Generic.List[string]
    $cur = $null
    foreach ($line in $lines) {
        if ($line -match '^\s*\[([^\]]+)\]\s*$') {
            $cur = $Matches[1].Trim().ToLowerInvariant()
            $out.Add($line)
            if ($want.ContainsKey($cur) -and $want[$cur].End -lt 0) { $want[$cur].End = $out.Count }
            continue
        }
        if ($null -ne $cur -and $want.ContainsKey($cur) -and $line -match '^\s*([A-Za-z0-9_]+)\s*=') {
            $kl = $Matches[1].ToLowerInvariant()
            $w = $want[$cur]
            if ($w.Keys.ContainsKey($kl)) {
                $out.Add("$($w.Keys[$kl][0])=$($w.Keys[$kl][1])")
                $w.Found[$kl] = $true
                $w.End = $out.Count
                continue
            }
        }
        $out.Add($line)
        if ($null -ne $cur -and $want.ContainsKey($cur) -and $line.Trim() -ne '') { $want[$cur].End = $out.Count }
    }

    $inserts = New-Object System.Collections.Generic.List[object]
    $appended = New-Object System.Collections.Generic.List[string]
    foreach ($sec in $Plan.Keys) {
        $w = $want[$sec.ToLowerInvariant()]
        $missing = @(foreach ($k in $Plan[$sec].Keys) { if (-not $w.Found.ContainsKey($k.ToLowerInvariant())) { "$k=$($Plan[$sec][$k])" } })
        if ($missing.Count -eq 0) { continue }
        if ($w.End -ge 0) { $inserts.Add([pscustomobject]@{ At = $w.End; Lines = [string[]]$missing }) }
        else { $appended.Add("[$($w.Name)]"); foreach ($m in $missing) { $appended.Add($m) } }
    }
    foreach ($ins in ($inserts | Sort-Object At -Descending)) { $out.InsertRange($ins.At, $ins.Lines) }
    if ($appended.Count -gt 0) {
        if ($out.Count -gt 0 -and $out[$out.Count - 1] -ne '') { $out.Add('') }
        $out.AddRange($appended)
    }

    $new = [string]::Join($eol, $out)
    if ($hadTrailing -or $appended.Count -gt 0) { $new += $eol }
    if ($new -ne $text) { Write-TextAtomic $Path $new; return $true }
    return $false
}

function Find-ClientDir {
    if ($ClientDir -ne '') { return $ClientDir.Trim('"').TrimEnd('\', '/') }
    foreach ($c in @((Get-Location).Path, (Split-Path $RepoDir -Parent))) {
        if (Test-Path -LiteralPath (Join-Path (Join-Path $c 'system') 'L2.exe')) { return $c }
    }
    if ($NonInteractive) { Fail 'Falta -ClientDir (carpeta del juego, la que contiene system\L2.exe).' }
    return (Read-Host 'Carpeta del juego (la que contiene system\L2.exe), ej. C:\L2Sudamerica').Trim('"').TrimEnd('\', '/')
}

function Install-Dxvk([string]$SystemDir) {
    $dl = if ($DownloadDir -ne '') { $DownloadDir } else { Join-Path $RepoDir 'downloads' }
    New-Item -ItemType Directory -Force -Path $dl | Out-Null
    $archive = Join-Path $dl "dxvk-$DxvkVersion.tar.gz"
    $ok = (Test-Path -LiteralPath $archive) -and ((Get-Sha256 $archive) -eq $DxvkSha256)
    if (-not $ok) {
        Write-Step "Descargando DXVK $DxvkVersion..."
        [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest -UseBasicParsing -Uri $DxvkUrl -OutFile $archive
        $hash = Get-Sha256 $archive
        if ($hash -ne $DxvkSha256) {
            Remove-Item -LiteralPath $archive -Force
            Fail "DXVK descargado con SHA-256 inesperado ($hash); no se instala."
        }
    }
    if ($null -eq (Get-Command tar -ErrorAction SilentlyContinue)) { Fail 'Falta tar.exe (incluido en Windows 10 1803 o posterior).' }
    $tmp = Join-Path ([IO.Path]::GetTempPath()) ("l2dxvk-" + [Guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $tmp | Out-Null
    try {
        & tar -xzf $archive -C $tmp "dxvk-$DxvkVersion/x32/d3d9.dll"
        if ($LASTEXITCODE -ne 0) { Fail 'No se pudo extraer DXVK.' }
        $src = Join-Path (Join-Path (Join-Path $tmp "dxvk-$DxvkVersion") 'x32') 'd3d9.dll'
        $dst = Join-Path $SystemDir 'd3d9.dll'
        if (Test-Path -LiteralPath $dst) {
            $same = (Get-Sha256 $dst) -eq (Get-Sha256 $src)
            $bak = Join-Path $SystemDir 'd3d9.dll.bak'
            if (-not $same -and -not (Test-Path -LiteralPath $bak)) {
                Copy-Item -LiteralPath $dst -Destination $bak
                Write-Step 'd3d9.dll anterior guardado como d3d9.dll.bak (si era ReShade, instalalo en modo Vulkan).'
            }
        }
        Copy-Item -LiteralPath $src -Destination $dst -Force
        Write-Step "DXVK $DxvkVersion instalado (system\d3d9.dll, 32 bits)."
    }
    finally { Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue }
}

function Read-Resolution {
    if ($Width -gt 0 -and $Height -gt 0) { return }
    if ($NonInteractive) { return }
    Write-Host ''
    Write-Host 'Pantalla:  1) 1920x1080 @ 60 Hz (por defecto)   2) 2560x1440 @ 144 Hz   3) 1280x800 @ 60 Hz   4) otra'
    $c = Read-Host 'Opcion (Enter = 1)'
    switch ($c) {
        '2' { $script:Width = 2560; $script:Height = 1440; $script:RefreshRate = 144 }
        '3' { $script:Width = 1280; $script:Height = 800; $script:RefreshRate = 60 }
        '4' {
            $script:Width = [int](Read-Host 'Ancho en pixeles')
            $script:Height = [int](Read-Host 'Alto en pixeles')
            $script:RefreshRate = [int](Read-Host 'Hz del monitor')
        }
    }
}

function New-Launcher([string]$Client) {
    if ($env:OS -ne 'Windows_NT') { Write-Step 'Acceso directo omitido (no es Windows).'; return }
    $p = $Profiles[$Perfil]
    $lnk = Join-Path ([Environment]::GetFolderPath('Desktop')) ($p.Label + '.lnk')
    $sh = New-Object -ComObject WScript.Shell
    $s = $sh.CreateShortcut($lnk)
    $s.TargetPath = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    $s.Arguments = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$PSCommandPath`" -Run -NonInteractive -Perfil $Perfil -ClientDir `"$Client`""
    $s.WorkingDirectory = Join-Path $Client 'system'
    $s.IconLocation = (Join-Path (Join-Path $Client 'system') 'L2.exe') + ',0'
    $s.Save()
    Write-Step "Acceso directo creado en el escritorio: $($p.Label)"
}

# ---------------------------------------------------------------------------------------------------------------
$client = Find-ClientDir
$system = Join-Path $client 'system'
$exe = Join-Path $system 'L2.exe'
if (-not (Test-Path -LiteralPath $exe)) { Fail "No se encontro system\L2.exe en: $client" }
$client = (Resolve-Path -LiteralPath $client).ProviderPath  # .NET file calls resolve relative paths elsewhere
$system = Join-Path $client 'system'
$exe = Join-Path $system 'L2.exe'
$p = $Profiles[$Perfil]
$optionIni = Join-Path $system 'Option.ini'

if ($Run) {
    if (Test-Path -LiteralPath $optionIni) { [void](Set-IniValues $optionIni (Get-OptionPlan $p.Id $p.Mode)) }
    Start-Process -FilePath $exe -WorkingDirectory $system
    exit 0
}

Write-Step "Perfil: $Perfil   Cliente: $client"
Read-Resolution

if (-not $NoDxvk) { Install-Dxvk $system }

$bak = Join-Path $system 'Option.ini.bak'
if ((Test-Path -LiteralPath $optionIni) -and -not (Test-Path -LiteralPath $bak)) {
    Copy-Item -LiteralPath $optionIni -Destination $bak
    Write-Step 'Copia de seguridad: system\Option.ini.bak'
}
Copy-Item -LiteralPath (Join-Path $ConfigDir $p.Option) -Destination $optionIni -Force
$dxvkConf = Join-Path $system 'dxvk.conf'
Copy-Item -LiteralPath (Join-Path $ConfigDir $p.Dxvk) -Destination $dxvkConf -Force

if ($Width -gt 0 -and $Height -gt 0) {
    $hz = if ($RefreshRate -gt 0) { $RefreshRate } else { 60 }
    $vpH = if ($Height -gt 800) { $Height - 72 } else { $Height }  # windowed: leave room for title bar and taskbar
    $res = [ordered]@{ Video = [ordered]@{ GamePlayViewportX = "$Width"; GamePlayViewportY = "$vpH"; RefreshRate = "$hz" } }
    [void](Set-IniValues $optionIni $res)
    $d = Read-Text $dxvkConf
    Write-TextAtomic $dxvkConf ([regex]::Replace($d, '(?m)^d3d9\.maxFrameRate\s*=.*$', "d3d9.maxFrameRate = $hz"))
    Write-Step "Pantalla: ${Width}x$Height @ $hz Hz"
}

[void](Set-IniValues $optionIni (Get-OptionPlan $p.Id $p.Mode))
Write-Step 'Option.ini y dxvk.conf aplicados.'

if (-not $NoShortcut) { New-Launcher $client }

Write-Host ''
Write-Step 'Listo. Juega desde el acceso directo: re-aplica la configuracion que el cliente cambia al jugar.'
exit 0

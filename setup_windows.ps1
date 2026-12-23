<#
.SYNOPSIS
  L2 Sudamerica on Windows: DXVK, calibrated Option.ini and dxvk.conf per mode, and a launcher that re-applies them.

.DESCRIPTION
  Install mode (default):
    1. Downloads DXVK 3.2.1 (SHA-256 checked) and puts the 32-bit d3d9.dll in <client>\system
       (an existing different d3d9.dll, e.g. ReShade, is kept as d3d9.dll.bak, later ones as d3d9.dll.bak-<date>).
    2. First install: backs up Option.ini once (Option.ini.bak) and installs the daily and siege templates.
       A re-run keeps the player's settings and only re-applies screen size, crash-guards and overrides.
    3. Each mode has its own settings, as on Linux: Option.ini is the active mode's, the other one waits as
       Option.<mode>.ini (marker system\.l2_option_mode); dxvk.conf is the daily one, dxvk.asedio.conf the siege one.
    4. Copies itself and its config to %LOCALAPPDATA%\L2Sudamerica and creates a desktop shortcut that runs that
       copy with -Run (the download folder can be deleted).
  -Run: switches Option.ini to the profile's mode, re-applies crash-guards and option_overrides (the client rewrites
        Option.ini while playing) and starts L2.exe with that mode's dxvk.conf. Errors go to
        %LOCALAPPDATA%\L2Sudamerica\run.log, and with -ErrorBox (the shortcut, whose window is hidden) to a message box.
  -RemoveDxvk: deletes system\d3d9.dll if it is DXVK's and puts the previous one back.

  Ban-safe: never touches L2.exe, l2.ini, CliExt.dll or .utx files.

.EXAMPLE
  setup_windows.cmd -ClientDir 'C:\L2Sudamerica' -Perfil optimizado -Width 2560 -Height 1440 -RefreshRate 144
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
    [switch]$RemoveDxvk,
    [switch]$ErrorBox,
    [string]$DownloadDir = ''
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'  # Windows PowerShell 5.1 downloads are very slow with the progress bar

$DxvkVersion = '3.2.1'
$DxvkSha256 = '18798917339c189a6b310f7f72a52fb85bbffc3b2c947b7934b5d271e522405c'
$DxvkD3d9Sha256 = 'a55b3977be2d0772acdecab9c8dd77737ca796482cc9153ebd98e4a915bcfa99'  # x32\d3d9.dll in that archive
$DxvkUrl = "https://github.com/doitsujin/dxvk/releases/download/v$DxvkVersion/dxvk-$DxvkVersion.tar.gz"

# Same as CRASH_GUARDS in scripts/patch_option_ini.py (tests keep both lists equal).
$CrashGuards = [ordered]@{ UseAGP = 'False'; GPUAnimation = 'False'; PostProc = '0'; StartupFullScreen = 'False' }

# Slot and file names are the Linux launcher's (scripts/run_modes.py, l2_ctl.sh): both platforms read the same client.
$Profiles = [ordered]@{
    optimizado = @{ Id = 'l2suda-optimizado'; Mode = ''; Option = 'Option.optimized.ini.template'; Dxvk = 'dxvk.conf.template'; Slot = 'diario'; DxvkFile = 'dxvk.conf'; Label = 'L2 Sudamerica (optimizado)' }
    asedio     = @{ Id = 'l2suda-optimizado'; Mode = 'asedio'; Option = 'Option.siege.ini.template'; Dxvk = 'dxvk.siege.conf.template'; Slot = 'asedio'; DxvkFile = 'dxvk.asedio.conf'; Label = 'L2 Sudamerica (asedio)' }
}
$SlotMarker = '.l2_option_mode'
# Program Files roots (a variable, not read inside the check: Windows re-sets these per process, so tests that need
# other roots set this one after dot-sourcing)
$ProgramFilesRoots = @($env:ProgramFiles, ${env:ProgramFiles(x86)}, $env:ProgramW6432)
$SetupStamp = '.l2_windows_setup'

$RepoDir = $PSScriptRoot
$ConfigDir = Join-Path $RepoDir 'config'
$Latin1 = [Text.Encoding]::GetEncoding(28591)  # byte-preserving round trip for the client's ANSI ini files

# --- output and errors -------------------------------------------------------------------------------------------
function Write-Step([string]$Msg) { Write-Host "[L2] $Msg" }

function Fail([string]$Msg) { throw $Msg }  # the main block reports it (console, run.log, message box)

function Get-AppDir {
    if ([string]::IsNullOrEmpty($env:LOCALAPPDATA)) { return $null }
    return Join-Path $env:LOCALAPPDATA 'L2Sudamerica'
}

function Write-RunLog([string]$Msg) {
    $dir = Get-AppDir
    if ($null -eq $dir) { $dir = [IO.Path]::GetTempPath() }
    try {
        New-Item -ItemType Directory -Force -Path $dir | Out-Null
        $line = '{0} {1}{2}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Msg, [Environment]::NewLine
        [IO.File]::AppendAllText((Join-Path $dir 'run.log'), $line, [Text.Encoding]::UTF8)
    }
    catch { Write-Host "[L2] No se pudo escribir run.log: $($_.Exception.Message)" }
}

function Show-ErrorBox([string]$Msg) {
    if (-not $ErrorBox -or $env:OS -ne 'Windows_NT') { return }
    try {
        Add-Type -AssemblyName System.Windows.Forms
        [void][System.Windows.Forms.MessageBox]::Show($Msg, 'L2 Sudamerica', 'OK', 'Error')
    }
    catch { }
}

# --- files -------------------------------------------------------------------------------------------------------
function Get-Sha256([string]$Path) {
    # .NET directly: Get-FileHash lives in a module that is missing when 5.1 inherits a PowerShell 7 PSModulePath
    $sha = [Security.Cryptography.SHA256]::Create()
    $fs = [IO.File]::OpenRead($Path)
    try { return ([BitConverter]::ToString($sha.ComputeHash($fs)) -replace '-', '').ToLowerInvariant() }
    finally { $fs.Dispose(); $sha.Dispose() }
}

function Read-Text([string]$Path) { return $Latin1.GetString([IO.File]::ReadAllBytes($Path)) }

function Move-FileReplace([string]$Source, [string]$Destination) {
    if (Test-Path -LiteralPath $Destination) { [IO.File]::Replace($Source, $Destination, [NullString]::Value) }
    else { [IO.File]::Move($Source, $Destination) }
}

function Write-BytesAtomic([string]$Path, [byte[]]$Bytes) {
    $tmp = "$Path.$([guid]::NewGuid().ToString('N')).tmp"  # own name: two writers of one file never share it
    try {
        [IO.File]::WriteAllBytes($tmp, $Bytes)
        Move-FileReplace $tmp $Path
    }
    finally { if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue } }
}

function Write-TextAtomic([string]$Path, [string]$Text) { Write-BytesAtomic $Path $Latin1.GetBytes($Text) }

function Copy-FileAtomic([string]$Source, [string]$Destination) {
    Write-BytesAtomic $Destination ([IO.File]::ReadAllBytes($Source))
}

# --- Option.ini slots per mode (same contract as scripts/run_modes.py select_option_ini) --------------------------
function Get-ActiveSlot([string]$SystemDir) {
    $marker = Join-Path $SystemDir $SlotMarker
    if (-not (Test-Path -LiteralPath $marker)) { return 'diario' }
    $name = [Text.Encoding]::ASCII.GetString([IO.File]::ReadAllBytes($marker)).Trim()
    if ($name -cmatch '^[a-z0-9_-]{1,32}$') { return $name }
    return 'diario'
}

function Select-OptionSlot([string]$SystemDir, [string]$Slot, [string]$Template) {
    # Makes Option.ini the one of $Slot; returns switched | unchanged | recovered | seeded.
    # Never deletes a settings file, and a crash at any step leaves a state the next call repairs: (1) the active
    # Option.ini goes to Option.<active>.ini, (2) the marker names the new slot, (3) Option.<slot>.ini (or the
    # template) becomes Option.ini. Whatever step was lost, Option.ini is missing and Option.<marker>.ini has it.
    if ($Slot -cnotmatch '^[a-z0-9_-]{1,32}$') { Fail "Slot de Option.ini invalido: $Slot" }
    $ini = Join-Path $SystemDir 'Option.ini'
    $active = Get-ActiveSlot $SystemDir
    $storedActive = Join-Path $SystemDir "Option.$active.ini"
    $hasTemplate = (-not [string]::IsNullOrEmpty($Template)) -and (Test-Path -LiteralPath $Template -PathType Leaf)

    $result = 'unchanged'
    if (-not (Test-Path -LiteralPath $ini) -and (Test-Path -LiteralPath $storedActive -PathType Leaf)) {
        Move-FileReplace $storedActive $ini  # a previous switch stopped half-way
        $result = 'recovered'
    }
    if ($active -ceq $Slot) {
        if (-not (Test-Path -LiteralPath $ini) -and $hasTemplate) {
            Copy-FileAtomic $Template $ini
            $result = 'seeded'
        }
        return $result
    }

    $target = Join-Path $SystemDir "Option.$Slot.ini"
    if (Test-Path -LiteralPath $ini) {
        if ((Test-Path -LiteralPath $target -PathType Leaf) -or $hasTemplate) { Move-FileReplace $ini $storedActive }
        else { Copy-FileAtomic $ini $storedActive }  # nothing to bring in: keep playing with the current settings
    }
    Write-BytesAtomic (Join-Path $SystemDir $SlotMarker) ([Text.Encoding]::ASCII.GetBytes("$Slot`n"))
    if (Test-Path -LiteralPath $target -PathType Leaf) { Move-FileReplace $target $ini }
    elseif (-not (Test-Path -LiteralPath $ini) -and $hasTemplate) { Copy-FileAtomic $Template $ini }
    return 'switched'
}

# --- Option.ini values -------------------------------------------------------------------------------------------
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

function Get-ConfValue([string]$Path, [string]$Key) {
    if (-not (Test-Path -LiteralPath $Path)) { return $null }
    $m = [regex]::Match((Read-Text $Path), '(?m)^\s*' + [regex]::Escape($Key) + '\s*=\s*(\S+)\s*$')
    if ($m.Success) { return $m.Groups[1].Value }
    return $null
}

function Set-ConfValue([string]$Path, [string]$Key, [string]$Value) {
    $text = Read-Text $Path
    $pattern = '(?m)^\s*' + [regex]::Escape($Key) + '\s*=.*$'
    if ([regex]::IsMatch($text, $pattern)) { $text = [regex]::Replace($text, $pattern, "$Key = $Value") }
    else {
        $eol = if ($text.Contains("`r`n")) { "`r`n" } else { "`n" }
        if ($text.Length -gt 0 -and -not $text.EndsWith("`n")) { $text += $eol }
        $text += "$Key = $Value$eol"
    }
    Write-TextAtomic $Path $text
}

# --- client location ---------------------------------------------------------------------------------------------
function ConvertTo-DirArg([string]$Dir) {
    # Quotes and trailing separators off, but a drive root keeps its backslash ("D:" is the current folder on D:)
    $d = $Dir.Trim().Trim('"')
    if ($d -match '^[A-Za-z]:[\\/]*$') { return $d.Substring(0, 2) + '\' }
    return $d.TrimEnd('\', '/')
}

function ConvertTo-QuotedArg([string]$Value) {
    # Command-line quoting: backslashes right before the closing quote are doubled, or "D:\" would escape it
    return '"' + ($Value -replace '(\\+)$', '$1$1') + '"'
}

function Find-ClientDir {
    if ($ClientDir -ne '') { return ConvertTo-DirArg $ClientDir }
    foreach ($c in @((Get-Location).Path, (Split-Path $RepoDir -Parent))) {
        if (Test-Path -LiteralPath (Join-Path (Join-Path $c 'system') 'L2.exe')) { return $c }
    }
    if ($NonInteractive) { Fail 'Falta -ClientDir (carpeta del juego, la que contiene system\L2.exe).' }
    return ConvertTo-DirArg (Read-Host 'Carpeta del juego (la que contiene system\L2.exe), ej. C:\L2Sudamerica')
}

function Test-UnderProgramFiles([string]$Path) {
    foreach ($pf in $ProgramFilesRoots) {
        if ([string]::IsNullOrEmpty($pf)) { continue }
        $root = $pf.TrimEnd('\', '/') + [IO.Path]::DirectorySeparatorChar
        if ($Path.StartsWith($root, [StringComparison]::OrdinalIgnoreCase)) { return $true }
    }
    return $false
}

function Get-OptionDir([string]$SystemDir) {
    # Under Program Files a legacy 32-bit L2.exe without a manifest has its writes virtualised: once a copy of
    # Option.ini exists in %LOCALAPPDATA%\VirtualStore, that copy is the one the game reads and writes.
    if (-not (Test-UnderProgramFiles $SystemDir) -or [string]::IsNullOrEmpty($env:LOCALAPPDATA)) { return $SystemDir }
    $rest = $SystemDir.Substring([IO.Path]::GetPathRoot($SystemDir).Length)
    $vs = Join-Path (Join-Path $env:LOCALAPPDATA 'VirtualStore') $rest
    if (Test-Path -LiteralPath (Join-Path $vs 'Option.ini')) {
        Write-Step "El juego usa la copia de VirtualStore de Option.ini (instalado en Program Files): $vs"
        return $vs
    }
    return $SystemDir
}

function Assert-Writable([string]$SystemDir) {
    $probe = Join-Path $SystemDir ('.l2_write_test_' + [Guid]::NewGuid().ToString('N'))
    try { [IO.File]::WriteAllBytes($probe, [byte[]]@()); Remove-Item -LiteralPath $probe -Force }
    catch {
        if (Test-UnderProgramFiles $SystemDir) {
            Fail "Sin permiso de escritura en $SystemDir (el juego esta en Program Files). Mueve el juego fuera de Program Files (recomendado) o ejecuta setup_windows.cmd como administrador."
        }
        Fail "Sin permiso de escritura en $SystemDir : $($_.Exception.Message)"
    }
}

function Test-ClientRunning([string]$Exe) {
    try { return @(Get-Process -Name 'L2' -ErrorAction SilentlyContinue | Where-Object { $_.Path -and ($_.Path -ieq $Exe) }).Count -gt 0 }
    catch { return $false }
}

# --- DXVK --------------------------------------------------------------------------------------------------------
function Get-TarPath([string]$WindowsDir = $env:SystemRoot) {
    # Windows' own bsdtar first: a Git-for-Windows GNU tar earlier in PATH reads "C:\..." as a remote host
    if (-not [string]::IsNullOrEmpty($WindowsDir)) {
        $sys = Join-Path (Join-Path $WindowsDir 'System32') 'tar.exe'
        if (Test-Path -LiteralPath $sys) { return $sys }
    }
    $c = Get-Command tar -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($null -eq $c) { Fail 'Falta tar.exe (incluido en Windows 10 1803 o posterior).' }
    return $c.Source
}

function Backup-ForeignD3d9([string]$SystemDir, [string]$Dll) {
    # The first foreign d3d9.dll (the player's original, e.g. ReShade) is d3d9.dll.bak; later ones get a date
    $bak = Join-Path $SystemDir 'd3d9.dll.bak'
    if (-not (Test-Path -LiteralPath $bak)) {
        Copy-Item -LiteralPath $Dll -Destination $bak
        Write-Step 'd3d9.dll anterior guardado como d3d9.dll.bak (si era ReShade, instalalo en modo Vulkan).'
    }
    elseif ((Get-Sha256 $bak) -ne (Get-Sha256 $Dll)) {
        $dated = Join-Path $SystemDir ('d3d9.dll.bak-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
        Copy-Item -LiteralPath $Dll -Destination $dated
        Write-Step "d3d9.dll anterior guardado como $(Split-Path $dated -Leaf)."
    }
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
    $tar = Get-TarPath
    $tmp = Join-Path ([IO.Path]::GetTempPath()) ("l2dxvk-" + [Guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $tmp | Out-Null
    try {
        & $tar -xzf $archive -C $tmp "dxvk-$DxvkVersion/x32/d3d9.dll"
        if ($LASTEXITCODE -ne 0) { Fail 'No se pudo extraer DXVK.' }
        $src = Join-Path (Join-Path (Join-Path $tmp "dxvk-$DxvkVersion") 'x32') 'd3d9.dll'
        if ((Get-Sha256 $src) -ne $DxvkD3d9Sha256) { Fail 'El d3d9.dll extraido no es el de DXVK esperado; no se instala.' }
        $dst = Join-Path $SystemDir 'd3d9.dll'
        if ((Test-Path -LiteralPath $dst) -and (Get-Sha256 $dst) -ne $DxvkD3d9Sha256) { Backup-ForeignD3d9 $SystemDir $dst }
        Copy-Item -LiteralPath $src -Destination $dst -Force
        Write-Step "DXVK $DxvkVersion instalado (system\d3d9.dll, 32 bits)."
    }
    finally { Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue }
}

function Remove-Dxvk([string]$SystemDir) {
    $dst = Join-Path $SystemDir 'd3d9.dll'
    $bak = Join-Path $SystemDir 'd3d9.dll.bak'
    if (Test-Path -LiteralPath $dst) {
        if ((Get-Sha256 $dst) -ne $DxvkD3d9Sha256) { Fail 'system\d3d9.dll no es el de DXVK; no se toca.' }
        Remove-Item -LiteralPath $dst -Force
        Write-Step 'DXVK quitado (system\d3d9.dll).'
    }
    else { Write-Step 'No habia DXVK instalado.' }
    if (Test-Path -LiteralPath $bak) {
        Move-FileReplace $bak $dst
        Write-Step 'd3d9.dll anterior restaurado desde d3d9.dll.bak.'
    }
}

# --- screen ------------------------------------------------------------------------------------------------------
function ConvertTo-DisplayMode([int]$W, [int]$H, [int]$Hz) {
    # What a video driver reports, made usable: 0 and 1 Hz mean "hardware default" (seen on GitHub's Windows VMs);
    # a size outside the supported range is ignored rather than failing the install.
    if ($W -lt 640 -or $W -gt 7680 -or $H -lt 480 -or $H -gt 4320) { return $null }
    if ($Hz -lt 24 -or $Hz -gt 500) { $Hz = 60 }
    return @{ Width = $W; Height = $H; Hz = $Hz }
}

function Get-DetectedDisplay {
    try {
        $v = Get-CimInstance Win32_VideoController -ErrorAction Stop |
            Where-Object { $_.CurrentHorizontalResolution -gt 0 -and $_.CurrentVerticalResolution -gt 0 } | Select-Object -First 1
        if ($null -ne $v) {
            return ConvertTo-DisplayMode ([int]$v.CurrentHorizontalResolution) ([int]$v.CurrentVerticalResolution) ([int]$v.CurrentRefreshRate)
        }
    }
    catch { }
    return $null
}

function Assert-Resolution([int]$W, [int]$H, [int]$Hz) {
    if ($W -lt 640 -or $W -gt 7680 -or $H -lt 480 -or $H -gt 4320) {
        Fail "Resolucion fuera de rango: ${W}x$H (entre 640x480 y 7680x4320)."
    }
    if ($Hz -ne 0 -and ($Hz -lt 24 -or $Hz -gt 500)) { Fail "Frecuencia fuera de rango: $Hz Hz (entre 24 y 500)." }
}

function Resolve-Resolution([bool]$Fresh) {
    # Explicit values win; else the menu (interactive); else, on a first install only, the current screen mode (a
    # re-run keeps what the player has); else nothing.
    if ($Width -gt 0 -or $Height -gt 0) { Assert-Resolution $Width $Height $RefreshRate; return }
    if ($NonInteractive -and -not $Fresh) { return }
    $det = Get-DetectedDisplay
    if (-not $NonInteractive) {
        $first = if ($null -ne $det) { "$($det.Width)x$($det.Height) @ $($det.Hz) Hz (esta pantalla)" } else { '1920x1080 @ 60 Hz' }
        Write-Host ''
        Write-Host "Pantalla:  1) $first (por defecto)   2) 2560x1440 @ 144 Hz   3) 1280x800 @ 60 Hz   4) otra"
        $c = Read-Host 'Opcion (Enter = 1)'
        switch ($c) {
            '2' { $det = @{ Width = 2560; Height = 1440; Hz = 144 } }
            '3' { $det = @{ Width = 1280; Height = 800; Hz = 60 } }
            '4' {
                $n = 0
                $vals = foreach ($q in @('Ancho en pixeles', 'Alto en pixeles', 'Hz del monitor')) {
                    if (-not [int]::TryParse((Read-Host $q), [ref]$n)) { Fail "Valor no numerico para: $q" }
                    $n
                }
                $det = @{ Width = $vals[0]; Height = $vals[1]; Hz = $vals[2] }
            }
            default { if ($null -eq $det) { $det = @{ Width = 1920; Height = 1080; Hz = 60 } } }
        }
    }
    if ($null -eq $det) { return }
    $script:Width = $det.Width; $script:Height = $det.Height; $script:RefreshRate = $det.Hz
    Assert-Resolution $Width $Height $RefreshRate
}

# --- install steps -----------------------------------------------------------------------------------------------
function Test-FreshInstall([string]$OptionDir) {
    # Neither this installer's stamp nor the backup an older version left: nothing of the player's to keep
    return -not (Test-Path -LiteralPath (Join-Path $OptionDir $SetupStamp)) -and -not (Test-Path -LiteralPath (Join-Path $OptionDir 'Option.ini.bak'))
}

function Install-OptionFiles([string]$OptionDir, [bool]$Fresh) {
    # First install: the templates (original Option.ini kept once as Option.ini.bak). Re-run: the player's files
    # stay; only the slot goes back to the daily one, so the daily settings are the ones in Option.ini.
    $ini = Join-Path $OptionDir 'Option.ini'
    $bak = Join-Path $OptionDir 'Option.ini.bak'
    $fresh = $Fresh
    if ((Test-Path -LiteralPath $ini) -and -not (Test-Path -LiteralPath $bak)) {
        Copy-Item -LiteralPath $ini -Destination $bak
        Write-Step 'Copia de seguridad: system\Option.ini.bak'
    }
    foreach ($p in $Profiles.Values) {
        $file = if ($p.Slot -eq 'diario') { $ini } else { Join-Path $OptionDir "Option.$($p.Slot).ini" }
        if (-not $fresh -and $p.Slot -eq 'diario') {
            $r = Select-OptionSlot $OptionDir 'diario' (Join-Path $ConfigDir $p.Option)
            if ($r -ne 'unchanged') { Write-Step "Option.ini diario activo ($r)." }
        }
        if ($fresh -or -not (Test-Path -LiteralPath $file)) { Copy-FileAtomic (Join-Path $ConfigDir $p.Option) $file }
    }
    if ($fresh) { Write-BytesAtomic (Join-Path $OptionDir $SlotMarker) ([Text.Encoding]::ASCII.GetBytes("diario`n")) }
}

function Install-DxvkConfs([string]$SystemDir) {
    # dxvk.conf files are ours (no player settings): always the templates, with the frame cap of the screen
    $cap = if ($RefreshRate -gt 0) { "$RefreshRate" } else { Get-ConfValue (Join-Path $SystemDir 'dxvk.conf') 'd3d9.maxFrameRate' }
    foreach ($p in $Profiles.Values) {
        $dst = Join-Path $SystemDir $p.DxvkFile
        Copy-FileAtomic (Join-Path $ConfigDir $p.Dxvk) $dst
        if ($null -ne $cap) { Set-ConfValue $dst 'd3d9.maxFrameRate' $cap }
    }
}

function Set-Screen([string]$OptionDir) {
    if ($Width -le 0 -or $Height -le 0) { return }
    $hz = if ($RefreshRate -gt 0) { $RefreshRate } else { 60 }
    $vpH = if ($Height -gt 800) { $Height - 72 } else { $Height }  # windowed: leave room for title bar and taskbar
    # StartupResolution is the full screen, as adapt_display.py writes it on Linux
    $res = [ordered]@{ Video = [ordered]@{ GamePlayViewportX = "$Width"; GamePlayViewportY = "$vpH"
                                           StartupResolutionX = "$Width"; StartupResolutionY = "$Height"
                                           RefreshRate = "$hz" } }
    foreach ($p in $Profiles.Values) {
        $file = if ($p.Slot -eq 'diario') { 'Option.ini' } else { "Option.$($p.Slot).ini" }
        [void](Set-IniValues (Join-Path $OptionDir $file) $res)
    }
    Write-Step "Pantalla: ${Width}x$Height @ $hz Hz"
}

function Set-AllOverrides([string]$OptionDir) {
    foreach ($p in $Profiles.Values) {
        $file = if ($p.Slot -eq 'diario') { 'Option.ini' } else { "Option.$($p.Slot).ini" }
        [void](Set-IniValues (Join-Path $OptionDir $file) (Get-OptionPlan $p.Id $p.Mode))
    }
}

function Install-AppCopy {
    # The shortcut runs a copy in %LOCALAPPDATA%\L2Sudamerica, so the download folder can be moved or deleted
    $app = Get-AppDir
    if ($null -eq $app) { return $PSCommandPath }
    if ([IO.Path]::GetFullPath($app).TrimEnd('\', '/') -ieq [IO.Path]::GetFullPath($RepoDir).TrimEnd('\', '/')) { return $PSCommandPath }
    $cfg = Join-Path $app 'config'
    New-Item -ItemType Directory -Force -Path $cfg | Out-Null
    Copy-FileAtomic $PSCommandPath (Join-Path $app 'setup_windows.ps1')
    $names = @('servers.json') + @(foreach ($p in $Profiles.Values) { $p.Option; $p.Dxvk })
    foreach ($n in ($names | Select-Object -Unique)) { Copy-FileAtomic (Join-Path $ConfigDir $n) (Join-Path $cfg $n) }
    return (Join-Path $app 'setup_windows.ps1')
}

function New-Launcher([string]$Client, [string]$Script) {
    if ($env:OS -ne 'Windows_NT') { Write-Step 'Acceso directo omitido (no es Windows).'; return }
    $p = $Profiles[$Perfil]
    $lnk = Join-Path ([Environment]::GetFolderPath('Desktop')) ($p.Label + '.lnk')
    $sh = New-Object -ComObject WScript.Shell
    $s = $sh.CreateShortcut($lnk)
    $s.TargetPath = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    $s.Arguments = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File $(ConvertTo-QuotedArg $Script) -Run -ErrorBox -NonInteractive -Perfil $Perfil -ClientDir $(ConvertTo-QuotedArg $Client)"
    $s.WorkingDirectory = Join-Path $Client 'system'
    $s.IconLocation = (Join-Path (Join-Path $Client 'system') 'L2.exe') + ',0'
    $s.Save()
    Write-Step "Acceso directo creado en el escritorio: $($p.Label)"
}

# --- main --------------------------------------------------------------------------------------------------------
function Resolve-Client {
    $dir = Find-ClientDir
    if ([string]::IsNullOrEmpty($dir) -or -not (Test-Path -LiteralPath (Join-Path (Join-Path $dir 'system') 'L2.exe'))) {
        Fail "No se encontro system\L2.exe en: $dir"
    }
    return (Resolve-Path -LiteralPath $dir).ProviderPath  # .NET file calls resolve relative paths elsewhere
}

# Two shortcuts clicked at once would interleave the slot switch and the patching of one Option.ini: -Run holds a
# named mutex per client for those steps (the role of launch.lock on Linux).
$RunLockTimeoutMs = 15000

function Get-RunMutexName([string]$SystemDir) {
    $full = [IO.Path]::GetFullPath($SystemDir).TrimEnd('\', '/').ToLowerInvariant()
    $sha = [Security.Cryptography.SHA256]::Create()
    try { $digest = $sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($full)) }
    finally { $sha.Dispose() }
    return 'Local\L2Sudamerica-run-' + (-join ($digest[0..7] | ForEach-Object { $_.ToString('x2') }))
}

function Invoke-Run([string]$Client) {
    $system = Join-Path $Client 'system'
    $exe = Join-Path $system 'L2.exe'
    $p = $Profiles[$Perfil]
    $mutex = New-Object Threading.Mutex($false, (Get-RunMutexName $system))
    $owned = $false
    try {
        try { $owned = $mutex.WaitOne($RunLockTimeoutMs) }
        catch [Threading.AbandonedMutexException] { $owned = $true }  # its owner died: the mutex is ours now
        if (-not $owned) { Fail 'Hay otra apertura de este cliente en curso; espera unos segundos y vuelve a intentarlo.' }
        $optDir = Get-OptionDir $system
        if ((Get-ActiveSlot $optDir) -ne $p.Slot -and (Test-ClientRunning $exe)) {
            Fail "Este cliente ya esta abierto en otro modo; cierralo antes de abrir el modo $Perfil (cada modo tiene su Option.ini)."
        }
        [void](Select-OptionSlot $optDir $p.Slot (Join-Path $ConfigDir $p.Option))
        $ini = Join-Path $optDir 'Option.ini'
        if (Test-Path -LiteralPath $ini) { [void](Set-IniValues $ini (Get-OptionPlan $p.Id $p.Mode)) }
        $dxvkConf = Join-Path $system $p.DxvkFile
        if (Test-Path -LiteralPath $dxvkConf) { $env:DXVK_CONFIG_FILE = $dxvkConf }  # inherited by L2.exe
        Start-Process -FilePath $exe -WorkingDirectory $system
        Write-RunLog "OK: $Perfil ($($p.Slot)) $exe"
    }
    finally {
        if ($owned) { $mutex.ReleaseMutex() }
        $mutex.Dispose()
    }
}

function Invoke-Install([string]$Client) {
    $system = Join-Path $Client 'system'
    Write-Step "Perfil: $Perfil   Cliente: $Client"
    if (Test-ClientRunning (Join-Path $system 'L2.exe')) { Fail 'Cierra el juego antes de instalar (reescribe su Option.ini).' }
    Assert-Writable $system
    $optDir = Get-OptionDir $system
    $fresh = Test-FreshInstall $optDir
    Resolve-Resolution $fresh
    if (-not $NoDxvk) { Install-Dxvk $system }
    Install-OptionFiles $optDir $fresh
    Install-DxvkConfs $system
    Set-Screen $optDir
    Set-AllOverrides $optDir
    Write-BytesAtomic (Join-Path $optDir $SetupStamp) ([Text.Encoding]::ASCII.GetBytes("$DxvkVersion`n"))
    Write-Step 'Option.ini (diario y asedio) y dxvk.conf aplicados.'
    $script = Install-AppCopy
    if (-not $NoShortcut) { New-Launcher $Client $script }
    Write-Host ''
    Write-Step 'Listo. Juega desde el acceso directo: re-aplica la configuracion que el cliente cambia al jugar.'
}

if ($MyInvocation.InvocationName -eq '.') { return }  # dot-sourced (tests): functions only

try {
    $client = Resolve-Client
    if ($Run) { Invoke-Run $client }
    elseif ($RemoveDxvk) { Remove-Dxvk (Join-Path $client 'system') }
    else { Invoke-Install $client }
    exit 0
}
catch {
    $msg = $_.Exception.Message
    Write-Host "[ERROR] $msg" -ForegroundColor Red
    if ($Run) {
        Write-RunLog "ERROR: $msg"
        Show-ErrorBox "No se pudo abrir Lineage 2:`n$msg`n`nDetalles: %LOCALAPPDATA%\L2Sudamerica\run.log"
    }
    exit 1
}

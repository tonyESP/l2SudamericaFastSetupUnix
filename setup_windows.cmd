@echo off
setlocal enabledelayedexpansion
title Lineage 2 Sudamerica - Optimizador Windows

echo ==============================================================================
echo       LINEAGE 2 SUDAMERICA - OPTIMIZADOR REMASTER / ASEDIO (WINDOWS)
echo ==============================================================================
echo.
echo Este script aplica las configuraciones calibradas de Option.ini y DXVK.
echo.

set /p CLIENT_DIR="Introduce la ruta a la carpeta del juego (ej: C:\L2Sudamerica) o presiona Enter para usar la carpeta actual: "
if "!CLIENT_DIR!"=="" set "CLIENT_DIR=%CD%"
set "CLIENT_DIR=!CLIENT_DIR:"=!"
if "!CLIENT_DIR:~-1!"=="\" set "CLIENT_DIR=!CLIENT_DIR:~0,-1!"

if not exist "!CLIENT_DIR!\system\L2.exe" (
    if not exist "!CLIENT_DIR!\system\l2.exe" (
        echo [ERROR] No se encontro system\L2.exe en: !CLIENT_DIR!
        echo Verifica la ruta y vuelve a ejecutar este script.
        pause
        exit /b 1
    )
)

echo.
echo Selecciona el perfil a aplicar:
echo   1. Perfil Diario Remaster (Vision ampliada Pawn=6.0, StaticMesh=8.0, Agua alta, Maxima calidad)
echo   2. Perfil Asedios / Mass PvP (Ultra-FPS, sombras desactivadas, ModelDetail=1, 0 bajones)
echo.
set /p PROFILE_CHOICE="Opcion (1 o 2): "

if "!PROFILE_CHOICE!"=="1" (
    set "OPT_TPL=%~dp0config\Option.optimized.ini.template"
    set "DXVK_TPL=%~dp0config\dxvk.conf.template"
    set "PROFILE_NAME=Remaster Extreme"
) else if "!PROFILE_CHOICE!"=="2" (
    set "OPT_TPL=%~dp0config\Option.siege.ini.template"
    set "DXVK_TPL=%~dp0config\dxvk.siege.conf.template"
    set "PROFILE_NAME=Asedios Ultra-FPS"
) else (
    echo [ERROR] Opcion invalida: '!PROFILE_CHOICE!'. Debes introducir 1 o 2.
    pause
    exit /b 1
)

if not exist "!OPT_TPL!" (
    echo [ERROR] Falta plantilla: !OPT_TPL!
    pause
    exit /b 1
)
if not exist "!DXVK_TPL!" (
    echo [ERROR] Falta plantilla: !DXVK_TPL!
    pause
    exit /b 1
)

echo.
echo Resolucion y tasa de refresco de tu monitor:
echo   1. 1920x1080 @ 60Hz (plantilla por defecto)
echo   2. 2560x1440 @ 144Hz
echo   3. 1280x800  @ 60Hz (portatil / Steam Deck Windows)
echo   4. Personalizar
echo.
set /p RES_CHOICE="Opcion (1-4, Enter=1): "
if "!RES_CHOICE!"=="" set "RES_CHOICE=1"

set "APPLY_RES=0"
set "TARGET_W=1920"
set "TARGET_H=1080"
set "TARGET_VP_H=1008"
set "TARGET_HZ=60"
if "!RES_CHOICE!"=="2" (
    set "APPLY_RES=1"
    set "TARGET_W=2560"
    set "TARGET_H=1440"
    set "TARGET_VP_H=1368"
    set "TARGET_HZ=144"
) else if "!RES_CHOICE!"=="3" (
    set "APPLY_RES=1"
    set "TARGET_W=1280"
    set "TARGET_H=800"
    set "TARGET_VP_H=800"
    set "TARGET_HZ=60"
) else if "!RES_CHOICE!"=="4" (
    set "APPLY_RES=1"
    set /p TARGET_W="Ancho en pixeles (ej: 1920): "
    set /p TARGET_H="Alto en pixeles (ej: 1080): "
    set /p TARGET_HZ="Hz del monitor (ej: 60 o 144): "
    set /a TARGET_VP_H=TARGET_H-72
) else if not "!RES_CHOICE!"=="1" (
    echo [AVISO] Opcion no valida, se mantiene plantilla 1920x1080 @ 60Hz.
)

if not exist "!CLIENT_DIR!\system\Option.ini.bak" (
    if exist "!CLIENT_DIR!\system\Option.ini" (
        copy /y "!CLIENT_DIR!\system\Option.ini" "!CLIENT_DIR!\system\Option.ini.bak" >nul
        if errorlevel 1 (
            echo [ERROR] No se pudo crear respaldo Option.ini.bak
            pause
            exit /b 1
        )
        echo [INFO] Respaldo creado en: !CLIENT_DIR!\system\Option.ini.bak
    )
)

copy /y "!OPT_TPL!" "!CLIENT_DIR!\system\Option.ini" >nul
if errorlevel 1 (
    echo [ERROR] Fallo al copiar Option.ini en !CLIENT_DIR!\system\
    pause
    exit /b 1
)

copy /y "!DXVK_TPL!" "!CLIENT_DIR!\system\dxvk.conf" >nul
if errorlevel 1 (
    echo [ERROR] Fallo al copiar dxvk.conf en !CLIENT_DIR!\system\
    pause
    exit /b 1
)

if "!APPLY_RES!"=="1" (
    powershell -NoProfile -Command ^
      "$opt = '!CLIENT_DIR!\system\Option.ini'; $c = Get-Content -Raw $opt; " ^
      "$c = $c -replace '(?m)^GamePlayViewportX=.*$', 'GamePlayViewportX=!TARGET_W!'; " ^
      "$c = $c -replace '(?m)^GamePlayViewportY=.*$', 'GamePlayViewportY=!TARGET_VP_H!'; " ^
      "$c = $c -replace '(?m)^StartupResolutionX=.*$', 'StartupResolutionX=!TARGET_W!'; " ^
      "$c = $c -replace '(?m)^StartupResolutionY=.*$', 'StartupResolutionY=!TARGET_H!'; " ^
      "$c = $c -replace '(?m)^RefreshRate=.*$', 'RefreshRate=!TARGET_HZ!'; " ^
      "Set-Content -NoNewline -Path $opt -Value $c; " ^
      "$dx = '!CLIENT_DIR!\system\dxvk.conf'; $d = Get-Content -Raw $dx; " ^
      "$d = $d -replace '(?m)^d3d9\.maxFrameRate\s*=.*$', 'd3d9.maxFrameRate = !TARGET_HZ!'; " ^
      "Set-Content -NoNewline -Path $dx -Value $d"
    if errorlevel 1 (
        echo [AVISO] No se pudo ajustar la resolucion con PowerShell; revisa Option.ini manualmente.
    ) else (
        echo [OK] Resolucion adaptada a !TARGET_W!x!TARGET_H! @ !TARGET_HZ!Hz.
    )
)

echo [OK] Perfil !PROFILE_NAME! inyectado en system\Option.ini y system\dxvk.conf
echo.
echo [ADD-ONS GRATUITOS]
echo   - DXVK (x32 d3d9.dll + dxgi.dll): mejora frame-pacing en UE2.5.
echo   - ReShade (modo VULKAN si usas DXVK, o Direct3D 9 si NO usas DXVK) para evitar
echo     colision de d3d9.dll en system\.
echo [ADD-ON DE PAGO OPCIONAL]
echo   - Lossless Scaling (Steam, ~7 EUR): opcional para duplicar fluidez visual en zonas densas.
echo.
echo ==============================================================================
echo Optimizacion completada con exito. Ya puedes abrir Lineage 2 normalmente.
echo ==============================================================================
pause

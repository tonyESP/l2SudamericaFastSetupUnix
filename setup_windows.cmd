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

echo [OK] Perfil !PROFILE_NAME! inyectado en system\Option.ini y system\dxvk.conf
echo.
echo [AVISO] Si usas ReShade junto con DXVK (d3d9.dll), instala ReShade en modo
echo         VULKAN (no Direct3D 9) para evitar colision de d3d9.dll en system\.
echo.
echo ==============================================================================
echo Optimizacion completada con exito. Ya puedes abrir Lineage 2 normalmente.
echo ==============================================================================
pause

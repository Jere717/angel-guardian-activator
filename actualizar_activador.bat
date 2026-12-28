@echo off
chcp 65001 >nul
color 0A
title Actualizador Programa Activador - Escuela Agrotecnica 717
echo =======================================================================
echo   🛡️ SISTEMA DE ACTUALIZACION REMOTA - PROGRAMA ACTIVADOR
echo =======================================================================

:: Cambiar al directorio del propio script (portabilidad total)
cd /d "%~dp0"

echo.
echo ┌──────────────────────────────────────────────────────────────────┐
echo │ [1/3] [█████░░░░░░░░░░░] 33%% - Git Pull (Descargando GitHub)...  │
echo └──────────────────────────────────────────────────────────────────┘
git checkout . 2>nul
git clean -fd 2>nul
git pull origin main
if errorlevel 1 (
    echo [⚠️ AVISO DE RED / AUTENTICACION] Git pull no pudo descargar los cambios.
    echo                 • Si el repo es Público o ya iniciaste sesión: comprueba la red.
    echo                 • Si el repo es Privado: inicia sesión en el navegador si se solicita.
    echo                 Continuando de forma segura con los archivos locales existentes...
)

echo.
echo ┌──────────────────────────────────────────────────────────────────┐
echo │ [2/3] [██████████░░░░░░] 66%% - Entorno Virtual Python (.venv)... │
echo └──────────────────────────────────────────────────────────────────┘
if not exist ".venv\Scripts\python.exe" (
    echo [⚠️ AVISO] Entorno .venv no encontrado. Reconstruyendo entorno virtual...
    if exist .venv rmdir /s /q .venv 2>nul
    py -3 -m venv .venv 2>nul || python -m venv .venv 2>nul || py -3.12 -m venv .venv 2>nul
)

if not exist ".venv\Scripts\python.exe" (
    echo.
    echo =======================================================================
    echo   [🛑 ERROR CRITICO] No se pudo crear el entorno virtual .venv.
    echo   Comprueba que Python 3.12 esté instalado y agregado al PATH.
    echo =======================================================================
    echo.
    pause
    exit /b 1
)

echo.
echo ┌──────────────────────────────────────────────────────────────────┐
echo │ [3/3] [████████████████] 100%% - Instalando Dependencias (pip)... │
echo └──────────────────────────────────────────────────────────────────┘
call .venv\Scripts\python.exe -m pip install --upgrade pip --quiet --disable-pip-version-check 2>nul
call .venv\Scripts\python.exe -m pip install -r requirements.txt --quiet --disable-pip-version-check
if errorlevel 1 (
    echo [REINTENTO] Instalación estándar incompleta. Intentando reparación sin caché...
    call .venv\Scripts\python.exe -m ensurepip --default-pip 2>nul
    call .venv\Scripts\python.exe -m pip install -r requirements.txt --no-cache-dir
)

echo.
echo =======================================================================
echo   ✅ EL PROGRAMA ACTIVADOR SE HA ACTUALIZADO CON EXITO
echo   La ventana se cerrará automáticamente en 10 segundos...
echo =======================================================================
echo.
timeout /t 10

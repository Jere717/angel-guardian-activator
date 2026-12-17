@echo off
title Actualizador Programa Activador - Escuela Agrotecnica 717
echo =======================================================================
echo   SISTEMA DE ACTUALIZACION REMOTA - PROGRAMA ACTIVADOR
echo =======================================================================

:: Cambiar al directorio del propio script (portabilidad total)
cd /d "%~dp0"

echo.
echo [1/3] Limpiando cambios locales y descargando ultimos cambios desde GitHub...
git checkout . 2>nul
git clean -fd 2>nul
git pull origin main
if errorlevel 1 (
    echo [AVISO] Git pull presento advertencias o fallo de red. Continuando con archivos locales...
)

echo.
echo [2/3] Verificando y autorreparando entorno virtual Python...
if not exist ".venv\Scripts\python.exe" (
    echo [AVISO] Entorno .venv no encontrado o corrupto. Reconstruyendo entorno virtual...
    if exist .venv rmdir /s /q .venv 2>nul
    py -3 -m venv .venv 2>nul || python -m venv .venv 2>nul || py -3.12 -m venv .venv 2>nul
)

if not exist ".venv\Scripts\python.exe" (
    echo [ERROR CRITICO] No se pudo crear el entorno virtual .venv. Comprueba que Python este instalado.
    pause
    exit /b 1
)

echo.
echo [3/3] Instalando dependencias con Python Module Launcher...
call .venv\Scripts\python.exe -m pip install --upgrade pip --quiet --disable-pip-version-check 2>nul
call .venv\Scripts\python.exe -m pip install -r requirements.txt --quiet --disable-pip-version-check
if errorlevel 1 (
    echo [REINTENTO] Fallo la instalacion estandar. Intentando reparacion de pip y reintento sin cache...
    call .venv\Scripts\python.exe -m ensurepip --default-pip 2>nul
    call .venv\Scripts\python.exe -m pip install -r requirements.txt --no-cache-dir
)

echo.
echo =======================================================================
echo   EL PROGRAMA ACTIVADOR SE HA ACTUALIZADO CON EXITO
echo   La ventana se cerrara automaticamente en 10 segundos...
echo =======================================================================
echo.
timeout /t 10

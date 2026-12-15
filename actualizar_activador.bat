@echo off
title Actualizador Programa Activador - Escuela Agrotecnica 717
echo =======================================================================
echo   SISTEMA DE ACTUALIZACION REMOTA - PROGRAMA ACTIVADOR
echo =======================================================================
cd /d "C:\AngelGuardian\ActivationPrograma"

echo [1/3] Limpiando cambios locales y descargando ultimos cambios desde GitHub...
git checkout . 2>nul
git clean -fd 2>nul
git pull origin main

echo [2/3] Verificando entorno Python...
if not exist .venv (
    py -3.12 -m venv .venv 2>nul || python -m venv .venv
)

echo [3/3] Instalando dependencias con Python Module Launcher...
call .venv\Scripts\python.exe -m pip install --upgrade pip --quiet --disable-pip-version-check 2>nul
call .venv\Scripts\python.exe -m pip install -r requirements.txt --quiet --disable-pip-version-check

echo.
echo =======================================================================
echo   EL PROGRAMA ACTIVADOR SE HA ACTUALIZADO CON EXITO
echo =======================================================================
pause

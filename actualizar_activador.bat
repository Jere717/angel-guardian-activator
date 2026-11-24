@echo off
title Actualizador Programa Activador - Escuela Agrotecnica 717
cd /d "C:\AngelGuardian\ActivationPrograma"

echo Descargando mejoras del Activador desde GitHub...
git pull origin main
call .venv\Scripts\activate.bat
pip install -r requirements.txt --quiet

echo Programa Activador actualizado con exito.
pause

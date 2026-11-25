@echo off
cd /d C:\AngelGuardian\ActivationPrograma
call .venv\Scripts\activate.bat
start .venv\Scripts\pythonw.exe main.py --minimized

@echo off
cd /d "%~dp0"
if exist .venv\Scripts\activate.bat call .venv\Scripts\activate.bat
if exist .venv\Scripts\pythonw.exe (
    start .venv\Scripts\pythonw.exe main.py
) else (
    start pythonw.exe main.py 2>nul || start python main.py
)

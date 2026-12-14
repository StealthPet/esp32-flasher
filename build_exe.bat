@echo off
rem Builds a standalone ESP32 Flasher in dist\ (no Python needed on the target PC).
cd /d "%~dp0"
python -m pip install -r requirements.txt pyinstaller || (pause & exit /b 1)
python build.py || (pause & exit /b 1)
pause

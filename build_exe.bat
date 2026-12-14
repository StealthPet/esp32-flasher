@echo off
rem Builds a standalone "ESP32 Flasher.exe" in dist\ (no Python needed on the target PC).
cd /d "%~dp0"
python -m pip install -r requirements.txt pyinstaller || exit /b 1
python -m PyInstaller --noconfirm --onedir --windowed --name "ESP32 Flasher" ^
  --collect-all esptool --hidden-import serial.tools.list_ports ^
  --add-data "ui;ui" --add-data "catalog.json;." --add-data "library;library" ^
  app.py || exit /b 1
echo.
echo Done: dist\ESP32 Flasher\ESP32 Flasher.exe
pause

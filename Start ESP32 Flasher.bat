@echo off
cd /d "%~dp0"
where python >nul 2>nul || (echo Python 3 is required: https://www.python.org/downloads/ & pause & exit /b 1)
python -c "import esptool, serial, webview, mpremote" 2>nul || (
  echo Installing esptool, pyserial, pywebview and mpremote...
  python -m pip install -r requirements.txt || (pause & exit /b 1)
)
start "" pythonw app.py

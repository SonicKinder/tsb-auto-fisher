@echo off
rem Build a single-file windowed executable: dist\TSBAutoFisher.exe
rem Requires: pip install pyinstaller
setlocal
cd /d "%~dp0"
pyinstaller --noconfirm --clean --onefile --windowed --name TSBAutoFisher tsb_auto_fish_gui.py
if errorlevel 1 (
  echo Build failed. Did you run: pip install pyinstaller
  pause
  exit /b 1
)
echo.
echo Done: dist\TSBAutoFisher.exe
echo Config and logs are stored next to the exe.
pause

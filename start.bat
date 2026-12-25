@echo off
rem ===========================================================================
rem  TSB Auto Fisher - Windows launcher
rem
rem    start.bat                    open the dashboard (GUI, no console window)
rem    start.bat --page settings    open the dashboard on a given page
rem    start.bat --demo             demo mode with sample data
rem    start.bat cli [args]         run the headless CLI instead of the GUI
rem                                 (e.g.  start.bat cli --monitor --seconds 15
rem                                        start.bat cli --max-catches 20)
rem
rem  Finds Python 3.10+ (.venv / venv / py launcher / PATH), installs the
rem  requirements if they are missing, then starts the app.
rem ===========================================================================
setlocal EnableExtensions
title TSB Auto Fisher
cd /d "%~dp0"

rem --- locate an interpreter: project venv first, then the py launcher / PATH ---
set "PY="
for %%V in (".venv\Scripts\python.exe" "venv\Scripts\python.exe" "env\Scripts\python.exe") do (
    if not defined PY if exist "%%~V" set "PY=%%~fV"
)
if not defined PY for /f "delims=" %%P in ('py -3 -c "import sys; print(sys.executable)" 2^>nul') do if not defined PY set "PY=%%P"
if not defined PY for /f "delims=" %%P in ('python -c "import sys; print(sys.executable)" 2^>nul') do if not defined PY set "PY=%%P"
if not defined PY for /f "delims=" %%P in ('python3 -c "import sys; print(sys.executable)" 2^>nul') do if not defined PY set "PY=%%P"
if not defined PY (
    echo.
    echo   Python 3.10 or newer was not found.
    echo   Install it from https://www.python.org/downloads/ and tick
    echo   "Add python.exe to PATH", then run this launcher again.
    echo.
    pause
    exit /b 1
)

rem --- version check -----------------------------------------------------------
"%PY%" -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
if errorlevel 1 (
    echo.
    echo   Python 3.10 or newer is required, but this interpreter is:
    "%PY%" --version
    echo   Interpreter: "%PY%"
    echo.
    pause
    exit /b 1
)

rem --- dependencies (pillow, numpy, windows-capture -> OpenCV) ------------------
"%PY%" -c "import PIL, numpy, cv2, tkinter" >nul 2>nul
if errorlevel 1 (
    echo.
    echo   Installing missing dependencies from requirements.txt ...
    "%PY%" -m pip install -r requirements.txt
    if errorlevel 1 (
        echo.
        echo   Dependency install failed. Run this by hand and try again:
        echo     "%PY%" -m pip install -r requirements.txt
        echo.
        pause
        exit /b 1
    )
)

rem --- headless CLI mode:  start.bat cli [tsb_auto_fish.py args] ----------------
if /i "%~1"=="cli" goto cli

rem --- GUI mode: windowless interpreter, detached from this console ------------
set "PYW=%PY:python.exe=pythonw.exe%"
if not exist "%PYW%" set "PYW=%PY%"
start "" "%PYW%" "%~dp0tsb_auto_fish_gui.py" %*
exit /b 0

:cli
shift
set "CLI_ARGS="
:cli_args
if "%~1"=="" goto cli_run
set "CLI_ARGS=%CLI_ARGS% %1"
shift
goto cli_args

:cli_run
"%PY%" "%~dp0tsb_auto_fish.py" %CLI_ARGS%
set "RC=%ERRORLEVEL%"
echo.
echo   TSB Auto Fisher CLI exited with code %RC%.
pause
exit /b %RC%

@echo off
setlocal
cd /d "%~dp0"
set "PY="
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)" >nul 2>&1
if not errorlevel 1 set "PY=py -3"
if not defined PY (
    python -c "import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)" >nul 2>&1
    if not errorlevel 1 set "PY=python"
)
if not defined PY (
    echo Python 3.10 or newer is required. Check Python and PATH.
    pause
    exit /b 1
)
%PY% -c "import tkinter" >nul 2>&1
if errorlevel 1 (
    echo Tkinter is missing. Enable Tcl/Tk in your Python installation.
    pause
    exit /b 1
)
call :check_pillow
if errorlevel 1 (
    echo Installing Pillow. Internet access may be required.
    %PY% -m pip install -r requirements.txt
    if errorlevel 1 goto install_failed
    call :check_pillow
    if errorlevel 1 goto install_failed
)
%PY% app.py
if errorlevel 1 (
    echo Application exited with an error.
    pause
    exit /b 1
)
endlocal
exit /b 0

:check_pillow
%PY% -c "import sys, PIL; from PIL import Image, ImageTk; sys.exit(not 10 <= int(PIL.__version__.split('.')[0]) < 14)" >nul 2>&1
exit /b %errorlevel%

:install_failed
echo Pillow installation failed. Python executable:
%PY% -c "import sys; print(sys.executable)"
echo To repair Pillow, run:
echo %PY% -m pip install --force-reinstall -r "%~dp0requirements.txt"
pause
exit /b 1

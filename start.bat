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
%PY% -c "from PIL import Image, ImageTk; assert hasattr(Image, 'Resampling')" >nul 2>&1
if errorlevel 1 (
    echo Installing Pillow. Internet access may be required.
    %PY% -m pip install -r requirements.txt
    if errorlevel 1 (
        echo Pillow installation failed.
        pause
        exit /b 1
    )
)
%PY% app.py
if errorlevel 1 (
    echo Application exited with an error.
    pause
    exit /b 1
)
endlocal

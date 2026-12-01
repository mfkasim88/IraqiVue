@echo off
REM Quick test without building the exe
cd /d "%~dp0"
set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY ( where python >nul 2>nul && set "PY=python" )
if not defined PY (
  echo.
  echo Python was not found on this PC.
  echo 1. Download Python 3.12 ^(64-bit^) from https://www.python.org/downloads/windows/
  echo 2. In the installer TICK "Add python.exe to PATH" ^(and keep "py launcher" ticked^), then Install.
  echo 3. Close this window and run this file again.
  pause
  exit /b 1
)
%PY% -c "import sys; sys.exit(0 if (3,10)<=sys.version_info[:2]<=(3,12) else 1)" || (
  echo.
  echo WARNING: Python 3.10-3.12 is recommended. If the build fails with package errors, install Python 3.12.
  %PY% --version
  echo.
)
if not exist .venv (%PY% -m venv .venv && call .venv\Scripts\activate.bat && pip install -r requirements.txt) else call .venv\Scripts\activate.bat
python dicom_viewer.py %*
pause

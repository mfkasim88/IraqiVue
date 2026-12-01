@echo off
REM One-click build: creates dist\IraqiVue.exe
REM Needs Python 3.10-3.12 (64-bit) from python.org (tick "Add python.exe to PATH") and internet access for pip.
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
  if not defined CI pause
  exit /b 1
)
%PY% -c "import sys; sys.exit(0 if (3,10)<=sys.version_info[:2]<=(3,12) else 1)" || (
  echo.
  echo WARNING: Python 3.10-3.12 is recommended. If the build fails with package errors, install Python 3.12.
  %PY% --version
  echo.
)
%PY% -m venv .venv || goto :err
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip || goto :err
pip install -r requirements.txt pyinstaller || goto :err
set "EXTRA="
pip install py7zr >nul 2>nul && set "EXTRA=--collect-all py7zr"
if not defined EXTRA echo NOTE: py7zr could not be installed - 7z files will need 7-Zip installed. Continuing.
python test_imaging.py || goto :err
python test_render3d.py || goto :err
python test_verify_print.py || goto :err
python test_mpr.py || goto :err
python test_wb.py || goto :err
python test_mar.py || goto :err
python test_discs.py || goto :err
python test_archives.py || echo NOTE: archive self-test reported a problem - continuing the build.
pyinstaller --noconfirm --onefile --windowed --name IraqiVue ^
  --collect-submodules pydicom ^
  --collect-all pylibjpeg --collect-all libjpeg --collect-all openjpeg ^
  --collect-all imageio_ffmpeg ^
  --collect-all pynetdicom %EXTRA% ^
  --icon icon.ico --add-data "icon.png;." ^
  dicom_viewer.py || goto :err
echo.
echo Done. Your program is at: %~dp0dist\IraqiVue.exe
echo (The exe is large - about 100-200 MB - because it contains Qt and the video encoder.)
if not defined CI pause
exit /b 0
:err
echo.
echo Build failed - see the messages above.
if not defined CI pause
exit /b 1

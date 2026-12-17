@echo off
rem Builds Litematicalizer.exe: one file you can run (or copy to another PC) without Python.
rem Needs Python only for the build itself. Takes a few minutes the first time.
setlocal
cd /d "%~dp0"
title Building Litematicalizer.exe

call :find_python
if not defined PY (
  echo Python 3.10 or newer was not found. Run run-gui.bat once first: it can install it.
  if /i not "%~1"=="--no-pause" pause
  exit /b 1
)
echo Using Python: %PY%

if not exist ".venv-build\Scripts\python.exe" (
  %PY% -m venv .venv-build
  if errorlevel 1 goto failed
)
".venv-build\Scripts\python.exe" -m pip install --upgrade pip
".venv-build\Scripts\python.exe" -m pip install . pyinstaller pywebview
if errorlevel 1 goto failed

".venv-build\Scripts\python.exe" -m PyInstaller --noconfirm --clean --distpath dist --workpath build packaging\litematicalizer.spec
if errorlevel 1 goto failed
copy /y "dist\Litematicalizer.exe" "Litematicalizer.exe" >nul
if errorlevel 1 goto failed

echo.
echo Done: %CD%\Litematicalizer.exe
echo Double-click it to open the app in its own window. You can copy it anywhere, also to another PC.
if /i not "%~1"=="--no-pause" pause
exit /b 0

:failed
echo.
echo The build failed (see the messages above). Send a screenshot of this window.
if /i not "%~1"=="--no-pause" pause
exit /b 1

rem ---- Sets PY to a working Python 3.10+ command, or leaves it empty. ----
:find_python
set "PY="
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe" && exit /b 0
py -3 -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>nul && set "PY=py -3" && exit /b 0
python -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>nul && set "PY=python" && exit /b 0
for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do (
  if exist "%%D\python.exe" "%%D\python.exe" -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>nul && set PY="%%D\python.exe"
)
exit /b 0

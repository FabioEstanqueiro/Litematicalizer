@echo off
rem Litematicalizer launcher. Double-click to open the app in your browser.
rem First run: finds (or offers to install) Python, creates .venv and installs the app.
setlocal
cd /d "%~dp0"
title Litematicalizer

set "STAMP=.venv\.installed-0.7.0"
if exist "%STAMP%" if exist ".venv\Scripts\python.exe" goto launch
if exist ".venv\Scripts\python.exe" goto update

echo Setting up Litematicalizer (first run only)...
echo.
call :find_python
if defined PY goto have_python

echo Python 3.10 or newer was not found on this PC.
echo (The "python" command that opens the Microsoft Store does not count.)
echo.
where winget >nul 2>nul
if errorlevel 1 goto manual_install
choice /C YN /M "Install Python 3.12 now from python.org using winget"
if errorlevel 2 goto manual_install
winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements
call :find_python
if defined PY goto have_python
echo.
echo Python was installed, but this window can't see it yet.
echo Close this window and double-click run-gui.bat again.
pause
exit /b 1

:manual_install
echo.
echo Please install Python yourself:
echo   1. Go to https://www.python.org/downloads/windows/ and download Python 3.12 or newer.
echo   2. Run the installer and tick "Add python.exe to PATH".
echo   3. Double-click run-gui.bat again.
start "" "https://www.python.org/downloads/windows/"
pause
exit /b 1

:have_python
echo Using Python: %PY%
if exist ".venv" rmdir /s /q ".venv"
%PY% -m venv .venv
if errorlevel 1 goto setup_failed
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -e .
if errorlevel 1 goto setup_failed
".venv\Scripts\python.exe" -c "import litematicalizer.web.server"
if errorlevel 1 goto setup_failed
del /q ".venv\.installed*" 2>nul
echo ok> "%STAMP%"

:launch
".venv\Scripts\python.exe" -m litematicalizer.web.server
if errorlevel 1 pause
exit /b 0

:update
echo Updating Litematicalizer...
".venv\Scripts\python.exe" -m pip install -e .
if errorlevel 1 goto setup_failed
del /q ".venv\.installed*" 2>nul
echo ok> "%STAMP%"
goto launch

:setup_failed
echo.
echo Setup failed (see the messages above). Fix the problem and run run-gui.bat again,
echo or send a screenshot of this window.
pause
exit /b 1

rem ---- Sets PY to a working Python 3.10+ command, or leaves it empty. ----
:find_python
set "PY="
py -3 -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>nul && set "PY=py -3" && exit /b 0
python -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>nul && set "PY=python" && exit /b 0
for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do (
  if exist "%%D\python.exe" "%%D\python.exe" -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>nul && set PY="%%D\python.exe"
)
exit /b 0

@echo off
rem Builds the installer to share Litematicalizer: installer\Litematicalizer-Setup-<version>.exe
rem Steps: builds Litematicalizer.exe (build-exe.bat), then packs it with Inno Setup.
setlocal
cd /d "%~dp0"
title Building the Litematicalizer installer

set "ISCC="
for %%P in ("%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" "%ProgramFiles%\Inno Setup 6\ISCC.exe") do if exist %%P set "ISCC=%%~P"
if not defined ISCC (
  echo Inno Setup 6 is needed to make the installer.
  where winget >nul 2>nul
  if errorlevel 1 (
    echo Get it from https://jrsoftware.org/isdl.php and run this again.
    start "" "https://jrsoftware.org/isdl.php"
    pause
    exit /b 1
  )
  winget install -e --id JRSoftware.InnoSetup --scope user --accept-package-agreements --accept-source-agreements
  for %%P in ("%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" "%ProgramFiles%\Inno Setup 6\ISCC.exe") do if exist %%P set "ISCC=%%~P"
)
if not defined ISCC (
  echo Inno Setup was not found after installing. Close this window and run build-installer.bat again.
  pause
  exit /b 1
)

if /i not "%~1"=="--skip-exe" (
  call "%~dp0build-exe.bat" --no-pause
  if errorlevel 1 exit /b 1
)
if not exist "Litematicalizer.exe" (
  echo Litematicalizer.exe is missing: run build-exe.bat first.
  pause
  exit /b 1
)

for /f "usebackq delims=" %%V in (`call ".venv-build\Scripts\python.exe" -c "import litematicalizer; print(litematicalizer.__version__)"`) do set "VER=%%V"
if not defined VER set "VER=0.0.0"

"%ISCC%" /DAppVersion=%VER% packaging\installer.iss
if errorlevel 1 (
  echo The installer build failed, see above.
  pause
  exit /b 1
)
echo.
echo Done: %CD%\installer\Litematicalizer-Setup-%VER%.exe
echo Send that one file to people. They double-click it to install.
if /i not "%~1"=="--no-pause" pause
exit /b 0

@echo off
setlocal
cd /d "%~dp0.." || exit /b 1
if exist ".venv\Scripts\python.exe" goto install
set "RUNTIME=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if not exist "%RUNTIME%" goto create
"%RUNTIME%" -c "import sys,PIL,pypdf,jwt,cryptography,keyring,jsonschema; assert sys.version_info >= (3,12)" 2>nul
if not errorlevel 1 goto ready
:create
if exist ".venv" (
  echo Use a separate source folder for each OS. Existing .venv is not a Windows environment.
  exit /b 1
)
python -c "import sys; assert sys.version_info >= (3,12)" 2>nul
if errorlevel 1 (
  echo Install Python 3.12 or newer and add python.exe to PATH.
  exit /b 1
)
python -m venv .venv
if errorlevel 1 exit /b 1
:install
".venv\Scripts\python.exe" -m pip install -r app\requirements.txt
if errorlevel 1 exit /b 1
:ready
echo Ready. Run scripts\DeepYomi.cmd and select an AI connection in settings.

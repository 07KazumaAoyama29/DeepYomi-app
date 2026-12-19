@echo off
setlocal
cd /d "%~dp0.." || exit /b 1
set "PY=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if exist ".venv\Scripts\python.exe" set "PY=%~dp0..\.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python.exe"
"%PY%" -X utf8 -c "import sys,PIL,pypdf,jwt,cryptography,keyring,jsonschema; assert sys.version_info >= (3,12)" 2>nul
if errorlevel 1 (
  call scripts\Setup.cmd
  if errorlevel 1 exit /b 1
  if exist ".venv\Scripts\python.exe" set "PY=%~dp0..\.venv\Scripts\python.exe"
)
if /I "%~1"=="test" goto test
"%PY%" -X utf8 app\server.py %*
exit /b %errorlevel%
:test
set "PYTHONPATH=%CD%\app;%CD%\scripts"
"%PY%" -X utf8 -m unittest discover -s tests -v
if errorlevel 1 exit /b 1
node tests\test_render.mjs
if errorlevel 1 exit /b 1
node tests\test_preview.mjs
if errorlevel 1 exit /b 1
node tests\test_ui.mjs
exit /b %errorlevel%

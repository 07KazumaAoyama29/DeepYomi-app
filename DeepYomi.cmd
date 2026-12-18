@echo off
setlocal
cd /d "%~dp0"
set "PY=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if exist ".venv\Scripts\python.exe" set "PY=%~dp0.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python.exe"
"%PY%" -X utf8 -c "import sys, PIL, pypdf; assert sys.version_info >= (3,12)"
if errorlevel 1 (
  echo Please see README.md for Python 3.12, Pillow and pypdf.
  exit /b 1
)
if /I "%~1"=="verify" goto verify
if /I "%~1"=="chat" goto chat
if /I "%~1"=="test" goto test
"%PY%" -X utf8 server.py
exit /b %errorlevel%
:verify
"%PY%" -X utf8 verify_cli.py
exit /b %errorlevel%
:chat
"%PY%" -X utf8 verify_cli.py --basic
exit /b %errorlevel%
:test
"%PY%" -X utf8 -m unittest discover -s tests -v
if errorlevel 1 exit /b 1
node tests\test_render.mjs
if errorlevel 1 exit /b 1
node tests\test_preview.mjs
if errorlevel 1 exit /b 1
node tests\test_ui.mjs
exit /b %errorlevel%

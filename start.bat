@echo off
setlocal
cd /d "%~dp0"
title AI Atelier

if exist ".venv\Scripts\python.exe" goto run

echo.
echo  Setting up AI Atelier (first run only, needs internet)...
echo.
set "PY=python"
where py >nul 2>nul && set "PY=py -3"
%PY% -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>nul
if errorlevel 1 goto nopython
%PY% -m venv .venv
if errorlevel 1 goto fail
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r requirements.txt
if errorlevel 1 goto fail

:run
".venv\Scripts\python.exe" -m atelier %*
if errorlevel 1 pause
exit /b

:nopython
echo  Python 3.9 or newer was not found.
echo  Install it from https://www.python.org/downloads/
echo  and tick "Add python.exe to PATH" during installation, then run start.bat again.
pause
exit /b 1

:fail
echo  Setup failed. Delete the .venv folder and try again.
pause
exit /b 1

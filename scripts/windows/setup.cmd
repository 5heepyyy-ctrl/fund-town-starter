@echo off
rem First-time setup on Windows: makes the Python environment and installs the packages. Double-click it.
rem It installs no background jobs. Those are optional: scripts\windows\jobs.py
setlocal
cd /d "%~dp0..\.."

if exist ".venv\Scripts\python.exe" goto packages
echo Creating the Python environment ^(.venv^)...
py -3.13 -m venv .venv >nul 2>&1
if not exist ".venv\Scripts\python.exe" python -m venv .venv
if not exist ".venv\Scripts\python.exe" (
  echo.
  echo Python 3.13 was not found. Install it from https://www.python.org/downloads/windows/
  echo and tick "Add python.exe to PATH" in the installer. Then run this again.
  goto fail
)

:packages
echo Installing Python packages ^(a few minutes the first time^)...
".venv\Scripts\python.exe" -m pip install -r requirements.txt --quiet --disable-pip-version-check
if errorlevel 1 goto fail
if not exist ".venv\bin" mkdir ".venv\bin"
copy /b /y "scripts\windows\python-shim.sh" ".venv\bin\python" >nul
if errorlevel 1 goto fail
echo.
echo READY. Start the town with:  .venv\Scripts\python -m fund.start
where git >nul 2>&1 || echo Also install Git for Windows ^(https://git-scm.com/download/win^): the daily runs need it.
pause
exit /b 0

:fail
echo.
echo Setup did NOT finish ^(see above^).
pause
exit /b 1

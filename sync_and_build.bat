@echo off
chcp 65001 >nul
setlocal
set "ROOT=%~dp0"
set "DATA_DIR=%ROOT%data"
set PY_CMD=
where py >nul 2>&1
if %errorlevel%==0 set PY_CMD=py -3
if defined PY_CMD goto :run_sync
where python >nul 2>&1
if %errorlevel%==0 set PY_CMD=python
if defined PY_CMD goto :run_sync
echo [ERROR] Python 3 not found in PATH.
pause
exit /b 1
:run_sync
echo [1/2] Syncing Stellaris game data...
%PY_CMD% "%ROOT%sync_paradox_data.py" --game stellaris --target-dir "%DATA_DIR%"
if errorlevel 1 goto :fail
echo.
echo [2/2] Building Stellaris Tech Tree (with icons)...
%PY_CMD% "%ROOT%build_stellaris.py" --icon-mode copy
if errorlevel 1 goto :fail
echo.
echo [OK] Done! Open docs\index.html to view.
pause
exit /b 0
:fail
echo.
echo [ERROR] Build failed.
pause
exit /b 1

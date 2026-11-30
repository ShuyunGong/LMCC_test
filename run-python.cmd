@echo off
setlocal
set "PYTHONDONTWRITEBYTECODE=1"
if defined LMCC_PYTHON goto configured
if exist "%~dp0.venv\Scripts\python.exe" goto venv
where py >nul 2>nul
if not errorlevel 1 goto launcher
python %*
exit /b %errorlevel%
:configured
"%LMCC_PYTHON%" %*
exit /b %errorlevel%
:venv
"%~dp0.venv\Scripts\python.exe" %*
exit /b %errorlevel%
:launcher
py -3.12 %*
exit /b %errorlevel%

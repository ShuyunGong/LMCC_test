@echo off
setlocal
set "PYTHONDONTWRITEBYTECODE=1"
pushd "%~dp0"
call "%~dp0run-python.cmd" -B -X utf8 "%~dp0app.py" --page /q3 %*
if errorlevel 1 pause
popd
endlocal

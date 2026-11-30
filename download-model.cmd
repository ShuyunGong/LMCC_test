@echo off
setlocal
set "PYTHONDONTWRITEBYTECODE=1"
pushd "%~dp0"
call "%~dp0run-python.cmd" -B -X utf8 "%~dp0model_setup.py"
pause
popd
endlocal

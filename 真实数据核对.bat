@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "CONSOLE_LIVE="
set "PYTHONUTF8=1"
set "PY=%~dp0.venv\Scripts\python.exe"
if not exist "%PY%" for /d %%D in ("%~dp0..\..\*") do if exist "%%D\.venv\Scripts\python.exe" set "PY=%%D\.venv\Scripts\python.exe"
if not exist "%PY%" goto nopy
"%PY%" -B "%~dp0tools\real_check.py" %*
pause
endlocal
exit /b 0

:nopy
echo 没有找到主目录的 .venv，请联系维护的人。
pause
exit /b 1

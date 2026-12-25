@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "PY="
call :try .venv\Scripts\python.exe
call :try py -3
call :try python
if not defined PY goto nopy
%PY% "%~dp0service_install.py" uninstall
pause
endlocal
exit /b 0

:try
if defined PY exit /b 0
%* -c "import sys; assert sys.version_info >= (3, 10)" >nul 2>&1 && set "PY=%*"
exit /b 0

:nopy
echo 没有找到可用的 Python。请先安装 Python 3.10 或以上版本，再重新运行。
pause
exit /b 1

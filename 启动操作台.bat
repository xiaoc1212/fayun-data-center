@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "CONSOLE_LIVE="
set "OPEN_BROWSER=1"
set "PY="
call :try .venv\Scripts\python.exe
call :try py -3
call :try python
if not defined PY goto nopy
echo 发运数据操作台（测试模式 · 已开启代码热重载，改代码后自动重启，浏览器按 F5 即可）
echo 不会向企业微信发送内容；关闭这个窗口即停止。
%PY% -B "%~dp0dev_reload.py"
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

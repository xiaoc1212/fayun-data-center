@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "CONSOLE_LIVE="
set "OPEN_BROWSER=1"
echo 发运数据操作台（测试模式，不会向企业微信发送内容）
echo 关闭这个窗口即停止。
python "%~dp0server.py"
pause
endlocal

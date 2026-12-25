@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
echo 正在打包跨电脑账本迁移包（仅含发送历史与仓库简称规则，不含密码/Cookie/企微密钥）...
"%PY%" ledger_migration.py export
pause
endlocal

@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo ========================================================
echo   发运操作台 · 跨电脑一键环境初始化
echo ========================================================
set "PY="
call :try py -3
call :try python
if not defined PY (
  echo [错误] 未检测到 Python 3.10 及以上版本，请先安装 Python 3.10+ 后重试。
  pause
  exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
  echo [1/3] 正在创建独立虚拟环境 .venv ...
  %PY% -m venv .venv
  if errorlevel 1 (
    echo [错误] 创建虚拟环境失败。
    pause
    exit /b 1
  )
) else (
  echo [1/3] 检测到已有 .venv，直接校验依赖...
)

echo [2/3] 正在安装依赖 requirements.txt ...
".venv\Scripts\python.exe" -m pip install --upgrade pip >nul 2>&1
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
  echo [错误] 依赖安装失败，请检查网络连接。
  pause
  exit /b 1
)

echo [3/3] 正在运行安全与核心测试确认环境就绪...
".venv\Scripts\python.exe" -m unittest tests\test_safety.py tests\test_workbench_safety.py -v
if errorlevel 1 (
  echo [警告] 部分校验未通过，请查看上方输出。
  pause
  exit /b 1
)

echo.
echo [完成] 环境初始化成功！双击「启动操作台.bat」即可运行。
echo 提示：如需把数据目录与程序目录分开，启动前设置环境变量 CONSOLE_DATA_DIR 即可。
pause
endlocal
exit /b 0

:try
if defined PY exit /b 0
%* -c "import sys; assert sys.version_info >= (3, 10)" >nul 2>&1 && set "PY=%*"
exit /b 0

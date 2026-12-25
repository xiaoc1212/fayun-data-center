@echo off
chcp 65001 >nul
cd /d "%~dp0"
python "%~dp0service_install.py" uninstall
pause

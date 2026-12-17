@echo off
chcp 65001 >nul
cd /d "%~dp0"
python -I -X utf8 server.py
pause

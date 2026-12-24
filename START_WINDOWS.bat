@echo off
cd /d "%~dp0"
echo DIPOWER CRM - Open http://127.0.0.1:8765 after starting.
py -3 server.py
if errorlevel 1 pause

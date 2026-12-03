@echo off
cd /d "%~dp0"
echo Starting Otaniemi Lunch Buffet & Menu Board on http://127.0.0.1:8765 ...
start "" http://127.0.0.1:8765
"C:\Users\gharibm1\.local\bin\python3.14.exe" server.py
pause

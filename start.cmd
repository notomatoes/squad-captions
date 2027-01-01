@echo off
setlocal
cd /d "%~dp0"
title Squad Captions
echo Squad Captions - http://127.0.0.1:17846/
echo Keep this window open while streaming. Press Ctrl+C to quit.
".venv\Scripts\python.exe" -X utf8 app.py %*
if errorlevel 1 pause

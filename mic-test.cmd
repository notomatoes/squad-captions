@echo off
setlocal
cd /d "%~dp0"
title Mic Test
echo Mic Test - http://127.0.0.1:17847/
echo Keep this window open. Press Ctrl+C to quit.
".venv\Scripts\python.exe" -X utf8 mic_test.py %*
if errorlevel 1 pause

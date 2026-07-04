@echo off
title ADU Server
cd /d "%~dp0"

:: Read GEMINI_API_KEY from Windows registry (set by setx)
for /f "tokens=2,*" %%a in ('reg query HKCU\Environment /v GEMINI_API_KEY 2^>nul') do set GEMINI_API_KEY=%%b

if "%GEMINI_API_KEY%"=="" (
    echo.
    echo  [!] GEMINI_API_KEY not found.
    echo      Run this in a terminal first:
    echo      setx GEMINI_API_KEY "AIza..."
    echo.
    pause
    exit /b
)

echo.
echo  Starting ADU...
echo  Keep this window open while using ADU.
echo  Close it to shut ADU down.
echo.

.venv\Scripts\python.exe server.py
pause
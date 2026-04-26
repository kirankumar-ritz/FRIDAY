@echo off
title Friday Engine - Stop
cd /d "%~dp0"

echo.
echo  ==========================================
echo   Friday Engine - Stopping...
echo  ==========================================
echo.

REM Kill any python process running main.py
taskkill /FI "WINDOWTITLE eq Friday Engine" /F >nul 2>&1
taskkill /FI "IMAGENAME eq python.exe" /FI "WINDOWTITLE eq Friday Engine*" /F >nul 2>&1

REM Fallback: find and kill by script name
for /f "tokens=2" %%i in ('tasklist /FI "IMAGENAME eq python.exe" /FO TABLE /NH 2^>nul') do (
    wmic process where "ProcessId=%%i" get CommandLine 2>nul | find "main.py" >nul
    if not errorlevel 1 (
        taskkill /PID %%i /F >nul 2>&1
        echo  [OK] Friday process stopped (PID %%i)
    )
)

echo  Done. Friday engine has been stopped.
echo.
timeout /t 2 >nul

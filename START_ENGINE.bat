@echo off
title FRIDAY Engine
cd /d "%~dp0"

echo.
echo  ==========================================
echo   FRIDAY v7.0 - Starting...
echo  ==========================================
echo.
echo  Working directory: %CD%
echo.

REM ── Check Python ────────────────────────────────────────────────────
python --version >nul 2>&1
if errorlevel 1 (
    echo  [ERROR] Python not found. Install from https://python.org and tick "Add to PATH".
    pause
    exit /b 1
)

for /f "tokens=2 delims= " %%v in ('python --version 2^>^&1') do set PYVER=%%v
echo  [OK] Python %PYVER% detected

REM ── Fix .env.txt -> .env ────────────────────────────────────────────
if exist ".env.txt" (
    echo  [FIX] Renaming .env.txt to .env ...
    rename ".env.txt" ".env"
)

REM ── Check .env ───────────────────────────────────────────────────────
if not exist ".env" (
    echo  [WARN] .env not found — creating from .env.example
    if exist ".env.example" (
        copy ".env.example" ".env" >nul
    ) else (
        echo  [ERROR] .env.example is missing.
        echo         Create %CD%\.env manually with your API keys.
        pause
        exit /b 1
    )
    echo  [!] Open .env, add your API keys, then run this again.
    echo  File: %CD%\.env
    pause
    exit /b 1
)
echo  [OK] .env found

REM ── Upgrade pip first (avoids metadata errors) ───────────────────────
echo  [..] Upgrading pip...
python -m pip install --upgrade pip --quiet --disable-pip-version-check

REM ── Install numpy separately first with binary-only flag ─────────────
REM     This prevents pip from trying to compile numpy from source
REM     (compilation fails without Visual Studio / C compiler)
echo  [..] Installing numpy (binary only - no compile)...
python -m pip install "numpy>=2.0.0" --only-binary=:all: --quiet --disable-pip-version-check
if errorlevel 1 (
    echo  [ERROR] numpy install failed.
    echo         Make sure you have Python 3.9-3.13 and internet access.
    pause
    exit /b 1
)
echo  [OK] numpy ready

REM ── Install all other dependencies ───────────────────────────────────
echo  [..] Installing dependencies (first run: 3-5 min)...
python -m pip install -r requirements.txt --only-binary=:all: --quiet --disable-pip-version-check
if errorlevel 1 (
    echo  [WARN] Binary-only install failed for some packages, retrying with source allowed...
    python -m pip install -r requirements.txt --quiet --disable-pip-version-check
    if errorlevel 1 (
        echo  [ERROR] Dependency install failed. Check internet connection.
        echo         Run manually: pip install -r requirements.txt
        pause
        exit /b 1
    )
)
echo  [OK] Dependencies ready

REM ── Playwright browser ───────────────────────────────────────────────
python -m playwright install chromium --quiet >nul 2>&1
echo  [OK] Browser ready

REM ── Launch FRIDAY ─────────────────────────────────────────────────────
echo.
echo  [OK] Say "Hey Friday" to wake up
echo  ==========================================
echo.
python main.py

echo.
echo  FRIDAY has stopped.
pause

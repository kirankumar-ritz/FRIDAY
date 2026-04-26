@echo off
title Orion MCP Server
echo.
echo  ================================================
echo    ORION MCP SERVER — v7.0
echo    Exposes all Orion tools to Claude Desktop,
echo    Cursor, and any MCP-compatible client.
echo    Running on: http://127.0.0.1:8001/sse
echo  ================================================
echo.
cd /d "%~dp0"
call venv\Scripts\activate.bat 2>nul
python mcp_server.py
pause

@echo off
REM Quick setup script for claude-remote-files on Windows
echo === Claude Remote Files - Setup ===
echo.

where python >nul 2>&1
if errorlevel 1 (
    echo ERROR: Python not found. Install Python 3.10+ from python.org or:
    echo   winget install Python.Python.3.13
    exit /b 1
)

for /f "tokens=*" %%v in ('python -c "import sys; print(sys.version_info.minor)"') do set PYMINOR=%%v
if %PYMINOR% LSS 10 (
    echo ERROR: Python 3.10+ required. Found 3.%PYMINOR%
    exit /b 1
)

echo Using Python:
python --version

cd /d "%~dp0"

if not exist ".venv" (
    echo Creating virtual environment...
    python -m venv .venv
)

echo Installing dependencies...
call .venv\Scripts\activate.bat
pip install -e . --quiet

echo.
echo === Setup complete! ===
echo.
echo To start the server:
echo   .venv\Scripts\activate
echo   claude-remote-files
echo.
echo Then on your OTHER device, add the MCP to Claude Code:
echo   claude mcp add remote-%COMPUTERNAME% --transport sse --url http://^<THIS-IP^>:9827/sse --header "Authorization: Bearer ^<TOKEN^>"
echo.
echo Run 'claude-remote-files --show-token' to see your token.
pause

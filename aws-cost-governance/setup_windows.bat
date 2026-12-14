@echo off
setlocal
cd /d "%~dp0"
echo ============================================================
echo  AWS Cost Governance Dashboard - Windows setup
echo ============================================================

set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY ( where python >nul 2>nul && set "PY=python" )
if not defined PY (
  echo [ERROR] Python 3.10 or newer was not found. Install it from https://www.python.org/downloads/windows/
  echo         and tick "Add python.exe to PATH" during installation, then run this file again.
  pause & exit /b 1
)
%PY% -c "import sys; sys.exit(0 if sys.version_info>=(3,10) else 1)"
if errorlevel 1 (
  echo [ERROR] Python 3.10 or newer is required. Your version:
  %PY% --version
  pause & exit /b 1
)

if not exist venv (
  echo Creating virtual environment...
  %PY% -m venv venv || ( echo [ERROR] Could not create the virtual environment. & pause & exit /b 1 )
)
echo Installing Python packages (fastapi, uvicorn, streamlit, boto3, pandas, openpyxl)...
"venv\Scripts\python.exe" -m pip install --upgrade pip >nul
"venv\Scripts\python.exe" -m pip install -r requirements.txt || ( echo [ERROR] Package installation failed. & pause & exit /b 1 )

if not exist config.json copy /y config.example.json config.json >nul
if not exist logs mkdir logs
if not exist data mkdir data

echo.
echo Building the web dashboard (Node.js)...
where npm >nul 2>nul || if exist "%ProgramFiles%\nodejs\npm.cmd" set "PATH=%ProgramFiles%\nodejs;%PATH%"
where npm >nul 2>nul
if errorlevel 1 goto :nonode
pushd web
call npm ci || ( popd & echo [ERROR] npm ci failed - check your internet connection and run this file again. & pause & exit /b 1 )
call npm run build || ( popd & echo [ERROR] npm run build failed. & pause & exit /b 1 )
popd
goto :done

:nonode
echo [WARNING] Node.js was not found, so the web dashboard was NOT built.
echo           Install Node.js LTS (20 or newer) from https://nodejs.org/ , then run this file again.
echo           Until then you can use the classic Streamlit dashboard: run_streamlit.bat
echo           The AWS CLI is NOT needed from pip - use the system AWS CLI v2 (see README section 4).

:done
echo.
echo Setup complete.
echo   1. Start the dashboard:        run_dashboard.bat      (opens in demo mode)
echo   2. Connect AWS:                see README.md section 4
echo   3. Install scheduled jobs:     install_scheduled_tasks.bat   (after switching to Live mode)
echo.
pause

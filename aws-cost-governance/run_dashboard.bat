@echo off
setlocal
cd /d "%~dp0"
if not exist "venv\Scripts\python.exe" ( echo Run setup_windows.bat first. & pause & exit /b 1 )

rem Build the web dashboard once if web\dist is missing (needs Node.js 20+).
if not exist "web\dist\index.html" (
  where npm >nul 2>nul || if exist "%ProgramFiles%\nodejs\npm.cmd" set "PATH=%ProgramFiles%\nodejs;%PATH%"
  where npm >nul 2>nul || (
    echo [ERROR] The web dashboard is not built and Node.js was not found.
    echo         Install Node.js LTS from https://nodejs.org/ and run setup_windows.bat again.
    echo         The old Streamlit dashboard still works without Node: run_streamlit.bat
    pause & exit /b 1
  )
  echo Building the web dashboard - first run only...
  pushd web
  if not exist node_modules ( call npm ci || ( popd & echo [ERROR] npm ci failed. & pause & exit /b 1 ) )
  call npm run build || ( popd & echo [ERROR] npm run build failed. & pause & exit /b 1 )
  popd
)

echo Starting dashboard on http://localhost:8501  (close this window to stop it)
"venv\Scripts\python.exe" -m costgov.api
pause

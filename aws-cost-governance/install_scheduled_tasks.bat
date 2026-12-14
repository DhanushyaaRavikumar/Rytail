@echo off
cd /d "%~dp0"
if not exist "venv\Scripts\python.exe" ( echo Run setup_windows.bat first. & pause & exit /b 1 )
echo Creating Windows Task Scheduler jobs for %USERNAME% ...
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\install_tasks.ps1"
if errorlevel 1 ( echo [ERROR] Task creation failed. See README.md "Scheduler troubleshooting". & pause & exit /b 1 )
echo.
echo Done. Verify in Task Scheduler (taskschd.msc) or run:  schtasks /Query /TN "AWS Cost Governance - 6h Alerts"
pause

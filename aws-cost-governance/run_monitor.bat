@echo off
REM Used by Windows Task Scheduler:  run_monitor.bat alerts | report | collect | test-aws | test-email
cd /d "%~dp0"
if not exist logs mkdir logs
echo [%date% %time%] run_monitor %* >> "logs\task_output.log"
"%~dp0venv\Scripts\python.exe" run_monitor.py %* >> "logs\task_output.log" 2>&1
exit /b %ERRORLEVEL%

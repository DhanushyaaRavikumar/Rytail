@echo off
cd /d "%~dp0"
if not exist "venv\Scripts\python.exe" ( echo Run setup_windows.bat first. & pause & exit /b 1 )
echo Starting the classic Streamlit dashboard on http://localhost:8502  (close this window to stop it)
"venv\Scripts\python.exe" -m streamlit run app.py --server.address localhost --server.port 8502
pause

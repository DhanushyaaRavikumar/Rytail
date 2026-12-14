@echo off
cd /d "%~dp0"
if not exist "venv\Scripts\python.exe" ( echo Run setup_windows.bat first. & pause & exit /b 1 )
echo Starting the Rytail billing dashboard on http://localhost:8503  (close this window to stop it)
echo Demo data unless .streamlit\secrets.toml has an [aws] block - see .streamlit\secrets.toml.example
"venv\Scripts\python.exe" -m streamlit run billing_app.py --server.address localhost --server.port 8503
pause

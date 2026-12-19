@echo off
cd /d "%~dp0"
set "URL=http://localhost:8502"

netstat -ano | findstr ":8502" | findstr "LISTENING" >nul
if not errorlevel 1 (
  start "" "%URL%"
  exit /b 0
)

if exist ".venv\Scripts\python.exe" (
  start "" ".venv\Scripts\python.exe" -m streamlit run app.py --server.port 8502 --server.headless true
) else (
  start "" python -m streamlit run app.py --server.port 8502 --server.headless true
)
timeout /t 2 >nul
start "" "%URL%"
exit /b 0

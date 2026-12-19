@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo ===================================================
echo   Etien asistent - Spustam kompletnu synchronizaciu...
echo ===================================================

:: 1. Ulozi a odosle aktualne zmeny z PC na GitHub (ak nejake su)
git add -A
git diff --cached --quiet
if errorlevel 1 (
    git commit -m "Auto-update z PC: %DATE% %TIME%"
) else (
    echo Ziadne nove zmeny na commitnutie.
)

git push origin main
if errorlevel 1 (
    echo.
    echo [POZOR] Nepodarilo sa odoslat zmeny na GitHub. Skontroluj pripojenie alebo stav repozitara.
    pause
    exit /b 1
)

echo ===================================================
echo   Zmeny su na GitHube! Spustam lokalne prostredie...
echo ===================================================

:: 2. Spusti lokalny Streamlit cez Python (obchadza blokovanie streamlit.exe)
netstat -ano | findstr ":8502" | findstr "LISTENING" >nul
if not errorlevel 1 (
    echo Port 8502 je obsadeny. Dalsia instancia sa nespusta.
    exit /b 1
)
if exist ".venv\Scripts\python.exe" (
    start "" ".venv\Scripts\python.exe" -m streamlit run app.py --server.port 8502
) else (
    start "" python -m streamlit run app.py --server.port 8502
)

timeout /t 2 >nul
exit /b 0
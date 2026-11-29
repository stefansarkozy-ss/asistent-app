@echo off
chcp 65001 > nul
cd /d "%~dp0"

echo ========================================
echo Spustavam aktualizaciu a odoslanie na GitHub...
echo ========================================

git add -A
git diff --cached --quiet
if errorlevel 1 (
    git commit -m "Automaticka aktualizacia z terenu: %date% %time%"
) else (
    echo Ziadne nove zmeny na commitnutie.
)

git push origin main
if errorlevel 1 (
    echo.
    echo [POZOR] Odoslanie na GitHub zlyhalo. Skontroluj pripojenie alebo stav repozitara.
    pause
    exit /b 1
)

echo ========================================
echo Hotovo! Zmeny boli odoslane na GitHub.
echo ========================================
pause

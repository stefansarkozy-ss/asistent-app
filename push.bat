@echo off
chcp 65001 > nul
cd /d "%~dp0"

echo ========================================
echo Spustavam aktualizaciu a odoslanie na GitHub...
echo ========================================

git add -A
git diff --cached --quiet
if errorlevel 1 (
    echo.
    echo [COMMIT] Ukladam nove zmeny...
    git commit -m "Automaticka aktualizacia z terenu: %date% %time%"
) else (
    echo.
    echo [INFO] Ziadne nove zmeny na commitnutie.
)

echo.
echo [PUSH] Odosielam vetvu main na GitHub...
git push origin main
if errorlevel 1 (
    echo.
    echo ========================================
    echo [CHYBA] Odoslanie na GitHub zlyhalo!
    echo Skontroluj pripojenie, konflikty alebo stav repozitara nizsie.
    echo ========================================
    git status
    echo.
    pause
    exit /b 1
)

echo.
echo ========================================
echo [OK] Hotovo! Zmeny boli odoslane na GitHub.
echo ========================================
echo Posledny commit:
git log -1 --oneline
echo Stav repozitara:
git status -s
echo.
pause
exit /b 0
@echo off
chcp 65001 > nul
cd /d "%~dp0"

echo ========================================
echo NEAKTIVNY SKRIPT - NESPUSTAT
echo ========================================
echo.
echo push.bat je zablokovany.
echo Automaticky git add -A, commit ani push sa nespusti.
echo Commit a push robte len rucne a len na vyslovny pokyn.
echo.
pause
exit /b 1

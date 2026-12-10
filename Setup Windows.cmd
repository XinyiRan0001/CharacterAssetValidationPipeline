@echo off
setlocal
cd /d "%~dp0"
where npm.cmd >nul 2>&1 || (echo Install Node.js with npm, then run this setup again. & goto failed)
if not exist ".venv\Scripts\python.exe" (
    where py.exe >nul 2>&1
    if errorlevel 1 (
        python -m venv .venv || goto failed
    ) else (
        py -3 -m venv .venv || goto failed
    )
)
".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto failed
call npm.cmd install --prefix app/preview || goto failed
echo Setup complete. Double-click Launch Character Pipeline.vbs to open the app.
pause
exit /b 0

:failed
echo Setup did not finish. Review the error above.
pause
exit /b 1

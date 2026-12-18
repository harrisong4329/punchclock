@echo off
cd /d "%~dp0"
where pythonw >nul 2>nul && (start "" pythonw punchclock.pyw %*) || (start "" pyw punchclock.pyw %*)

@echo off
cd /d "%~dp0"
rem pyw / pythonw open the window without an extra black console.
where pyw >nul 2>nul
if not errorlevel 1 (
  start "" pyw zanime_gui.py %1
  goto end
)
where pythonw >nul 2>nul
if not errorlevel 1 (
  start "" pythonw zanime_gui.py %1
  goto end
)
where python >nul 2>nul
if not errorlevel 1 (
  python zanime_gui.py %1
  goto end
)
echo Python is not installed. Install it from the Microsoft Store: search "Python 3.13".
pause
:end

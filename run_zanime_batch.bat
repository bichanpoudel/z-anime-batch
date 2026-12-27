@echo off
title Z-Anime batch
cd /d "%~dp0"
rem The old version checked %errorlevel% inside ( ) blocks, where it is read before
rem "where py" runs, so the py fallback never worked. Use goto instead.
where py >nul 2>nul
if not errorlevel 1 (
  py zanime_batch.py %1
  goto end
)
where python >nul 2>nul
if not errorlevel 1 (
  python zanime_batch.py %1
  goto end
)
echo Python is not installed. Install it from the Microsoft Store: search "Python 3.13".
:end
pause

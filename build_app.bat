@echo off
rem Rebuilds "Z-Anime Batch.exe" from zanime_gui.py. Run again after changing the .py files.
cd /d "%~dp0"
python -m pip install --user --quiet pyinstaller pillow
python -m PyInstaller --noconfirm --onefile --windowed --name "Z-Anime Batch" --icon zanime.ico ^
  --distpath . --workpath "%TEMP%\zanime-build" --specpath "%TEMP%\zanime-build" zanime_gui.py
pause

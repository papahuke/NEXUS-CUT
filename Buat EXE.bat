@echo off
rem Membuat dist\NexusCut.exe di komputer ini (butuh Python).
cd /d "%~dp0"
python -m pip install -r requirements.txt pyinstaller || (pause & exit /b)
python -m PyInstaller --noconfirm --onefile --windowed --name NexusCut ^
  --icon icon.ico --add-data "icon.png;." --add-data "icon.ico;." ^
  --collect-data customtkinter lol_clipper.py
echo.
echo Selesai: dist\NexusCut.exe
pause

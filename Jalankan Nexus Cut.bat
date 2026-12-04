@echo off
cd /d "%~dp0"
where python >nul 2>nul || (
  echo Python belum terpasang. Install dari https://www.python.org/downloads/ ^(centang "Add python.exe to PATH"^)
  echo Atau pakai NexusCut.exe yang tidak butuh Python.
  pause & exit /b
)
if not exist .deps_ok5 (
  echo Memasang paket pendukung, tunggu sebentar...
  python -m pip install -r requirements.txt && echo ok> .deps_ok5
)
start "" pythonw lol_clipper.py

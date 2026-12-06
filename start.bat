@echo off
cd /d "%~dp0"
if not exist config.json (
  copy config.example.json config.json >nul
  echo Opening config.json - paste your Spotify Client ID, save, and close Notepad.
  notepad config.json
)
py karaoke_windows.py || python karaoke_windows.py
pause

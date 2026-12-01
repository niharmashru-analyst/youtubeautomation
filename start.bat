@echo off
title YT Auto Studio
cd /d "%~dp0"

where py >nul 2>nul
if errorlevel 1 (
  where python >nul 2>nul
  if errorlevel 1 (
    echo.
    echo  Python is not installed.
    echo  Install Python 3.12 from https://www.python.org/downloads/
    echo  IMPORTANT: tick "Add python.exe to PATH" during install, then run start.bat again.
    echo.
    pause
    exit /b 1
  )
  set PY=python
) else (
  set PY=py -3
)

if not exist ".venv\Scripts\python.exe" (
  echo  First run: setting things up. This takes a few minutes, only once...
  %PY% -m venv .venv
  if errorlevel 1 ( echo Could not create the virtual environment. & pause & exit /b 1 )
  ".venv\Scripts\python.exe" -m pip install --upgrade pip
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
  if errorlevel 1 ( echo Installing packages failed - check your internet and run start.bat again. & pause & exit /b 1 )
)

if not exist ".env" (
  copy ".env.example" ".env" >nul
  echo.
  echo  A file called .env was created. Notepad will open it now:
  echo  paste your GEMINI_API_KEY and other keys, save, close Notepad.
  echo.
  notepad ".env"
)

echo.
echo  Starting YT Auto Studio... your browser will open at http://127.0.0.1:5000
echo  Keep this black window open while you use the app. Close it to stop.
echo.
start "" http://127.0.0.1:5000
".venv\Scripts\python.exe" app.py
pause

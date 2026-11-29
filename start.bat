@echo off
title signalbot
cd /d "%~dp0"
if not exist app.py (
  echo It looks like start.bat was opened from inside the zip file.
  echo Right-click the zip, choose "Extract All...", then run start.bat
  echo from the extracted signalbot folder.
  pause
  exit /b
)
where python >nul 2>nul
if errorlevel 1 (
  echo Python wasn't found. Install it from https://www.python.org/downloads/
  echo and tick "Add python.exe to PATH" during setup, then run this again.
  pause
  exit /b
)
if not exist .venv (
  echo First run: setting things up. This takes a minute...
  python -m venv .venv
)
call .venv\Scripts\activate.bat
python updater.py --if-auto
:run
python -m pip install -q --disable-pip-version-check --prefer-binary -r requirements.txt
if errorlevel 1 (
  echo.
  echo Installing the bot's packages failed - see the message above.
  echo Fix what it says (or send a screenshot), then run start.bat again.
  pause
  exit /b
)
python app.py
if %errorlevel%==3 goto run
pause

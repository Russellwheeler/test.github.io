@echo off
rem Copies the treadmill program onto the ESP32 and restarts it.
rem Plug the board in, CLOSE THONNY (it holds the USB port), then double-click this file.
cd /d "%~dp0"

set PY=
where py >nul 2>nul && set PY=py
if not defined PY where python >nul 2>nul && set PY=python
if not defined PY (
  echo Python isn't installed. Get it from https://www.python.org/downloads/
  echo and tick "Add python.exe to PATH" during setup. Then run this again.
  pause
  exit /b 1
)

echo Installing mpremote (the ESP32 copy tool)...
%PY% -m pip install --quiet --upgrade mpremote
if errorlevel 1 (
  echo Couldn't install mpremote. Check the internet connection.
  pause
  exit /b 1
)

echo.
echo Copying files to the ESP32...
%PY% -m mpremote connect auto cp main.py ftms.py hr.py sensors.py config.py : + reset
if errorlevel 1 (
  echo.
  echo Couldn't reach the board. Is Thonny closed? Is the USB cable plugged in?
  echo If Windows doesn't list a "USB-SERIAL CH340" port in Device Manager, install the CH340 driver.
  pause
  exit /b 1
)

echo.
echo Done. The board has restarted: connect from the web app on your phone.
echo To watch its messages, open Thonny and press Stop/Restart.
pause

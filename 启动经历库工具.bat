@echo off
cd /d "%~dp0"
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
set STREAMLIT_BROWSER_GATHER_USAGE_STATS=false

where py >nul 2>&1
if not errorlevel 1 goto :use_py
where python >nul 2>&1
if not errorlevel 1 goto :use_python

echo Python 3.10 or newer was not found.
echo Install it from https://www.python.org/downloads/
echo Tick Add python.exe to PATH, then double-click this file again.
echo.
pause
exit /b 1

:use_py
py -3 "%~dp0launch.py"
if errorlevel 1 goto :fail
exit /b 0

:use_python
python "%~dp0launch.py"
if errorlevel 1 goto :fail
exit /b 0

:fail
echo.
echo The tool did not start. Read the messages above.
pause
exit /b 1

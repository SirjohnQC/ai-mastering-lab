@echo off
setlocal
cd /d "%~dp0"
title FRANKENSTEM

if exist ".venv\Scripts\python.exe" set "FRANKENSTEM_PYTHON=%~dp0.venv\Scripts\python.exe"
if not defined FRANKENSTEM_PYTHON for /f "delims=" %%P in ('where.exe python.exe 2^>nul') do if not defined FRANKENSTEM_PYTHON set "FRANKENSTEM_PYTHON=%%P"
if not defined FRANKENSTEM_PYTHON goto :missing

"%FRANKENSTEM_PYTHON%" -c "import PySide6, numpy, scipy, soundfile, sounddevice, PIL" || goto :dependencies
"%FRANKENSTEM_PYTHON%" scripts\desktop.py
if errorlevel 1 goto :failed
exit /b 0

:missing
echo Python was not found. See "Run the desktop app" in README.md.
goto :failed

:dependencies
echo Install the missing desktop dependencies with:
echo "%FRANKENSTEM_PYTHON%" -m pip install -e ".[analysis]" -r requirements-gui.txt sounddevice Pillow

:failed
echo.
echo FRANKENSTEM could not start. See the message above.
pause
exit /b 1

@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo Python ortami bulunamadi. Once Kurulum.bat dosyasini calistirin.
  pause
  exit /b 1
)
rem The venv's own pythonw.exe (made by uv) starts the console python.exe, which opens a black window.
rem Start the base pythonw.exe instead, as this venv (__PYVENV_LAUNCHER__), so no window opens.
set "PYHOME="
for /f "usebackq tokens=1,* delims== " %%a in (".venv\pyvenv.cfg") do if /i "%%a"=="home" set "PYHOME=%%b"
if defined PYHOME if exist "%PYHOME%\pythonw.exe" (
  set "__PYVENV_LAUNCHER__=%~dp0.venv\Scripts\pythonw.exe"
  start "" "%PYHOME%\pythonw.exe" "%~dp0SyncWork.py"
  exit /b 0
)
start "" ".venv\Scripts\pythonw.exe" "%~dp0SyncWork.py"

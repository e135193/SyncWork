@echo off
cd /d "%~dp0"
where uv >nul 2>nul
if errorlevel 1 goto python_install
uv venv --python 3.13 .venv
if errorlevel 1 goto failed
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
if errorlevel 1 goto failed
goto success
:python_install
py -3.13 -m venv .venv
if errorlevel 1 goto failed
.venv\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 goto failed
:success
echo Kurulum tamamlandi. Baslat.bat ile acabilirsiniz.
pause
exit /b 0
:failed
echo Kurulum basarisiz. Python 3.13 veya uv kurulumunu ve internet baglantisini kontrol edin.
pause
exit /b 1

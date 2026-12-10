@echo off
rem FamilySOS Desktop: local .venv + one-file windowed FamilySOS.exe in dist\
setlocal
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
    py -3 -m venv .venv || python -m venv .venv || goto :fail
)
.venv\Scripts\python.exe -m pip install --disable-pip-version-check -q --upgrade pip || goto :fail
.venv\Scripts\python.exe -m pip install --disable-pip-version-check -q -r requirements.txt || goto :fail
.venv\Scripts\python.exe make_icon.py icon.ico || goto :fail
.venv\Scripts\pyinstaller.exe --noconfirm --clean --onefile --windowed --name FamilySOS ^
    --icon icon.ico --hidden-import pystray._win32 familysos.py || goto :fail
if exist config.json copy /y config.json dist\config.json >nul
echo.
echo OK: %~dp0dist\FamilySOS.exe
echo config.json must lie next to FamilySOS.exe (it is NOT inside the .exe).
exit /b 0
:fail
echo BUILD FAILED
exit /b 1

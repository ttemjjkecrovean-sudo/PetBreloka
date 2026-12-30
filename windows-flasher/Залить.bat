@echo off
rem Окно прошивки Пипа: порт, кнопка «Залить», лог.
chcp 65001 >nul
cd /d "%~dp0"

where py >nul 2>&1
if %ERRORLEVEL%==0 (
  py -3 "%~dp0flasher.py"
  if errorlevel 1 pause
  exit /b %ERRORLEVEL%
)

where python >nul 2>&1
if %ERRORLEVEL%==0 (
  python "%~dp0flasher.py"
  if errorlevel 1 pause
  exit /b %ERRORLEVEL%
)

echo Python 3 не найден.
echo Установите его с https://www.python.org/downloads/
echo При установке отметьте галочку "Add python.exe to PATH".
echo Затем снова дважды щёлкните Залить.bat
pause
exit /b 1

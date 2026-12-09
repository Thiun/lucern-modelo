@echo off
rem Doble clic para volver los datos al estado inicial de la demostracion.
echo Esto borra lo hecho en pruebas y restaura los datos de la demo.
pause
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0reiniciar-demo.ps1"
pause

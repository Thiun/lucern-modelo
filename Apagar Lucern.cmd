@echo off
rem Doble clic para apagar Lucern (los datos se conservan).
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0detener.ps1"
timeout /t 5 >nul

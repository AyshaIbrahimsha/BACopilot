@echo off
rem Double-click launcher for dev.ps1 (bypasses the PowerShell script execution policy for this run only).
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0dev.ps1" %*
if errorlevel 1 pause

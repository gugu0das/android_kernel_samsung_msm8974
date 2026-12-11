@echo off
powershell.exe -NoLogo -NoProfile -ExecutionPolicy RemoteSigned -File "%~dp0collect.ps1" -Mode test -Screenshot
pause

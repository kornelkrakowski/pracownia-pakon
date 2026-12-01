@echo off
setlocal
if exist "%~dp0Pracownia Pakon.exe" (
    start "" "%~dp0Pracownia Pakon.exe" --scanner-host
) else (
    start "" "%~dp0dist\Pracownia Pakon.exe" --scanner-host
)

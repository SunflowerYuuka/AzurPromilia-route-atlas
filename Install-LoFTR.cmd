@echo off
setlocal DisableDelayedExpansion
title Azur Promilia - LoFTR Setup
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0Install-LoFTR.ps1" %*
set "result=%errorlevel%"
if "%~1"=="" pause
exit /b %result%

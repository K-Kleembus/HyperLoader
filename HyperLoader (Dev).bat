@echo off
rem Starts HyperLoader straight from the source code (no build). Code changes take effect immediately.
start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0main.py" %*

@echo off
rem Startet HyperLoader direkt aus dem Quellcode (ohne Build). Änderungen am Code wirken sofort.
start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0main.py" %*

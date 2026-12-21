@echo off
rem pngcarver launcher - run from anywhere:
rem   C:\...\pngcarver\pngcarver.bat IMAGE [options]
setlocal
set "PYTHONPATH=%~dp0;%PYTHONPATH%"
py -m pngcarver %*
endlocal

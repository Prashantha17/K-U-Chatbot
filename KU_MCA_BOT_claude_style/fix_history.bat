@echo off
echo Clearing corrupt history files...
if exist history\ (
    del /Q history\*.json 2>nul
    echo Done. All student chat histories cleared.
) else (
    echo No history folder found. Nothing to clear.
)
pause

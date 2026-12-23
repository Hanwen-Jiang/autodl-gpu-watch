@echo off
setlocal
cd /d "%~dp0" || exit /b 1
where py >nul 2>&1
if errorlevel 1 (
    python -I -B autodl_gpu_watch.py login
) else (
    py -3 -I -B autodl_gpu_watch.py login
)
set "rc=%errorlevel%"
pause
exit /b %rc%

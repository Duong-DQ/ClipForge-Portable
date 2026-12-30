@echo off
chcp 65001 >nul
title Story Video Tool - Web UI (TU DONG)
cd /d "%~dp0"

rem ---- Tim Python ----
set "PY="
py -3 -c "import sys" >nul 2>nul && set "PY=py -3"
if not defined PY python -c "import sys" >nul 2>nul && set "PY=python"
if not defined PY (
    echo [LOI] Khong tim thay Python tren may.
    echo       Cai Python tu python.org roi chay lai file nay.
    pause
    exit /b 1
)

echo --- MO WEB UI (TU DONG: Gemini tom tat - ve anh - draft/SRT) ---
echo (Trang web se mo tu dong. GIU CUA SO nay mo de tool van chay;
echo  muon tat thi nhan Ctrl+C hoac dong cua so.)
echo.
%PY% webui.py
echo.
echo [Da dung] Bam phim bat ky de dong...
pause >nul

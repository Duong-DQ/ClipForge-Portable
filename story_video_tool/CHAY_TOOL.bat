@echo off
chcp 65001 >nul
title Story Video Tool - CapCut Draft Builder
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

rem ---- Neu co tham so (vd: CHAY_TOOL.bat 2) thi chay thang muc do roi thoat ----
set "ONESHOT="
set "CHON=%~1"
if not "%CHON%"=="" set "ONESHOT=1"

:menu
if not defined CHON (
    cls
    echo ==================================================
    echo    STORY VIDEO TOOL - CapCut Draft Builder
    echo ==================================================
    echo    1. Cai dat thu vien  (chay 1 lan dau tien)
    echo    2. Tao du an MAU de test  (khong can CapCut)
    echo    3. Dong goi DRAFT CapCut  (du an that)
    echo    4. Kiem tra cau truc Draft
    echo    5. MO WEB UI - chay TU DONG (Gemini - ve anh - draft/SRT)
    echo    0. Thoat
    echo ==================================================
    set "chon="
    set /p "chon=  Chon [0-5] roi Enter: "
    set "CHON=%chon%"
)
if "%CHON%"=="1" goto CAIDAT
if "%CHON%"=="2" goto MAU
if "%CHON%"=="3" goto DUNGDRAFT
if "%CHON%"=="4" goto KIEMTRA
if "%CHON%"=="5" goto WEBUI
if "%CHON%"=="0" exit /b 0
set "CHON="
goto menu

:CAIDAT
cls
echo --- Cai dat thu vien (requirements.txt) ---
%PY% -m pip install -r requirements.txt
if defined ONESHOT exit /b
echo.
echo Xong. Bam phim bat ky de ve menu...
pause >nul
set "CHON="
goto menu

:MAU
cls
echo --- Tao du an mau (3 canh gia) ---
if exist ".scratch\sample_project" (
    echo [Chu y] Thu muc mau da ton tai, se tao lai.
    rmdir /s /q ".scratch\sample_project" 2>nul
)
%PY% make_sample.py --out ".scratch\sample_project"
if errorlevel 1 goto LOI
echo.
echo --- Dong goi draft tu du an mau (che do test, khong can CapCut) ---
%PY% draft_builder.py --project-dir ".scratch\sample_project" --output-dir ".scratch\test_draft"
if errorlevel 1 goto LOI
echo.
echo --- Kiem tra draft vua tao ---
%PY% check_draft.py ".scratch\test_draft\sample_project"
if defined ONESHOT exit /b
echo.
pause
set "CHON="
goto menu

:DUNGDRAFT
cls
echo --- Dong goi DRAFT CapCut tu du an THAT ---
echo.
echo Thu muc du an can co cau truc:
echo    scenes.json        (danh sach canh: text + prompt)
echo    audio\01.wav ...   (giong doc tung canh)
echo    images\01.png ...  (anh tung canh)
echo.
set "PDIR=%~2"
if not defined PDIR set /p "PDIR=  Keo tha thu muc du an vao day roi Enter: "
if not defined PDIR exit /b
set "PDIR=%PDIR:"=%"
%PY% draft_builder.py --project-dir "%PDIR%"
if errorlevel 1 goto LOI
echo.
echo [OK] Draft da ghi vao thu muc Projects cua CapCut.
echo      Mo CapCut PC >> Projects >> thay draft moi nhat.
echo      Phu de co san tai: %PDIR%\subtitles.srt
if defined ONESHOT exit /b
echo.
pause
set "CHON="
goto menu

:KIEMTRA
cls
echo --- Kiem tra cau truc mot Draft ---
echo     (go duong dan thu muc draft, vi du:
echo      %%APPDATA%%\CapCut\User Data\Projects\Comfy\ten-draft)
echo.
set "DDIR=%~2"
if not defined DDIR set /p "DDIR=  Keo tha thu muc draft vao day roi Enter: "
if not defined DDIR exit /b
set "DDIR=%DDIR:"=%"
%PY% check_draft.py "%DDIR%"
if defined ONESHOT exit /b
echo.
pause
set "CHON="
goto menu

:WEBUI
cls
echo --- MO WEB UI (che do TU DONG: Gemini tom tat - ve anh - draft/SRT) ---
echo (Trang web se mo tu dong. GIU CUA SO nay mo de tool van chay;
echo  muon tat thi nhan Ctrl+C hoac dong cua so.)
echo.
%PY% webui.py
if defined ONESHOT exit /b
echo.
pause
set "CHON="
goto menu

:LOI
echo.
echo [LOI] Co loi xay ra, xem thong bao phia tren.
if defined ONESHOT exit /b 1
pause
set "CHON="
goto menu

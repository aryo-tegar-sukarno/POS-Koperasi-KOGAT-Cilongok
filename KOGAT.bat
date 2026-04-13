@echo off
title Run Python App - KOGAT

REM ================================
REM Masuk ke folder project
REM ================================
cd /d "%~dp0"

REM ================================
REM Cek Python
REM ================================
python --version >nul 2>&1
IF ERRORLEVEL 1 (
    echo Python tidak ditemukan!
    echo Pastikan Python sudah terinstall dan ada di PATH.
    pause
    exit /b
)

REM ================================
REM Jalankan Python di background
REM ================================
echo Menjalankan app.py ...
start "" cmd /k python app.py

REM ================================
REM Jalankan Wampserver64
REM ================================
echo Menjalankan Wampserver64...
start "" "C:\wamp64\wampmanager.exe"

REM ================================
REM Buka Mozilla Firefox
REM ================================
echo Membuka Mozilla Firefox...
start firefox http://localhost:5000

REM ================================
REM Selesai
REM ================================
exit

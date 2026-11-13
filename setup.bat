@echo off
title iPhone Studio Camera - Instalador de Entorno
cd /d "%~dp0"

echo ============================================================
echo   iPhone Studio Camera - Instalacion de Dependencias
echo ============================================================
echo.

if not exist "engine\venv" (
    echo Creando entorno virtual de Python en engine\venv...
    python -m venv engine\venv
)

echo Instalando librerias desde requirements.txt...
engine\venv\Scripts\python.exe -m pip install --upgrade pip
engine\venv\Scripts\python.exe -m pip install -r requirements.txt

echo.
echo ============================================================
echo   Validando Autoprueba del Sistema...
echo ============================================================
engine\venv\Scripts\python.exe engine\webcam_core.py --self-test

echo.
echo Entorno listo con exito. Ya puedes ejecutar start.bat o iPhoneCam.exe
pause

@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo Installation absente : suis la section Installation du README.
  pause
  exit /b 1
)
title Observatoire macro - laisser cette fenetre ouverte
echo Observatoire macro : http://127.0.0.1:8420
echo Laisse cette fenetre ouverte. Ferme-la pour arreter.
.venv\Scripts\python.exe -m observatoire --open
pause

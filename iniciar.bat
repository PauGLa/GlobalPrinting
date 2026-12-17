@echo off
rem Arranca PrintFlow en Windows. La primera vez crea el entorno e instala dependencias.
cd /d "%~dp0"
if not exist .venv (
  py -3 -m venv .venv
  .venv\Scripts\pip install -r requirements.txt
)
if not exist config.yaml copy config.example.yaml config.yaml
.venv\Scripts\python -m printflow --config config.yaml

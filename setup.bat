@echo off
setlocal
cd /d "%~dp0"
set "TASK_PYTHON="
if defined VIRTUAL_ENV if exist "%VIRTUAL_ENV%\Scripts\python.exe" set "TASK_PYTHON=%VIRTUAL_ENV%\Scripts\python.exe"
if not defined TASK_PYTHON if defined CONDA_PREFIX if exist "%CONDA_PREFIX%\python.exe" set "TASK_PYTHON=%CONDA_PREFIX%\python.exe"
if not defined TASK_PYTHON if exist "%~dp0.venv\Scripts\python.exe" set "TASK_PYTHON=%~dp0.venv\Scripts\python.exe"
if not defined TASK_PYTHON if exist "%USERPROFILE%\.conda\envs\pavane\python.exe" set "TASK_PYTHON=%USERPROFILE%\.conda\envs\pavane\python.exe"
if not defined TASK_PYTHON (
  python -m venv .venv
  if errorlevel 1 (
    echo Install Python 3.11+ and enable Add Python to PATH, then retry.
    pause
    exit /b 1
  )
  set "TASK_PYTHON=%~dp0.venv\Scripts\python.exe"
)
set "TASK_CONFIG=%~1"
if not defined TASK_CONFIG set "TASK_CONFIG=%~dp0config.json"
"%TASK_PYTHON%" scripts\bootstrap.py --config "%TASK_CONFIG%" --setup
if errorlevel 1 pause

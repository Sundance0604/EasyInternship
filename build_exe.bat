@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Run setup.bat first to create the build environment.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" scripts\build_exe.py
if errorlevel 1 (
  echo Build failed. See the output above.
  pause
  exit /b 1
)
echo Build complete. Files are in dist.
pause

@echo off
rem Jumbo Roll Wastage - starts the web app on http://localhost:8600
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo First run: setting up Python environment, please wait...
  python -m venv .venv
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
)
if not exist "frontend\dist\index.html" (
  echo Building the web page, please wait...
  pushd frontend
  call npm install
  call npm run build
  popd
)
start "" http://localhost:8600
".venv\Scripts\python.exe" -m uvicorn server.main:app --host 127.0.0.1 --port 8600

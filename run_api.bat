@echo off
REM Terminal 1: start the backend
python -m uvicorn app.api:app --port 8000

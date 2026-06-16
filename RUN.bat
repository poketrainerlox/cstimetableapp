@echo off
echo ============================================
echo   NPS Teacher Substitution Dashboard
echo   Installing dependencies...
echo ============================================
pip install -r requirements.txt --quiet
echo.
echo Starting Dashboard...
echo ============================================
python main.py
pause

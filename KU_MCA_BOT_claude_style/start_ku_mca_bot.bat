@echo off
title KU MCA CHATBOT — Kishkinda University
color 1F
cls

echo.
echo  ================================================
echo    KU MCA CHATBOT — Kishkinda University
echo    Master of Computer Applications 2024-2026
echo  ================================================
echo.

REM ── Google Gemini API Key ─────────────────────────────────
set GOOGLE_API_KEY=AIzaSyCjYJwbLRXVkqSv64TmbuuTkD67MWp1UpA
REM ─────────────────────────────────────────────────────────

echo  [*] API Key loaded successfully.

echo  [*] Starting KU MCA CHATBOT on http://localhost:5000
echo  [*] Pre-loaded PDF: MCA_Syllabus_2024-26.pdf
echo  [*] Upload more PDFs via Admin panel
echo.
echo  Student Login : MCA-001 to MCA-060
echo  Password      : ku2024@01 (replace 01 with your number)
echo  Admin Login   : admin / KU_MCA@2025
echo  Admin URL     : http://localhost:5000/admin
echo.
echo  ================================================
echo.

REM Open browser after 2 seconds
start /b "" cmd /c "timeout /t 2 >nul && start http://localhost:5000"

python backend\app.py

pause

@echo off
title KU MCA CHATBOT — Install Dependencies
color 1F
cls

echo.
echo  ================================================
echo    KU MCA CHATBOT — Installing Dependencies
echo  ================================================
echo.
echo  Installing required Python packages...
echo.

pip install flask requests

echo.
echo  ================================================
echo  Installation complete!
echo.
echo  NOTE: This bot does NOT need Ollama or any
echo  local model. It uses the Anthropic Claude API.
echo.
echo  NEXT STEP:
echo  1. Open start_ku_mca_bot.bat
echo  2. Replace 'your_anthropic_api_key_here' with
echo     your actual Anthropic API key
echo  3. Run start_ku_mca_bot.bat
echo  ================================================
echo.

pause

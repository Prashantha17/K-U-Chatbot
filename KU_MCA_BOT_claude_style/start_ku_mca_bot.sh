#!/bin/bash
# ============================================================
#   KU MCA CHATBOT — Kishkinda University
#   Startup Script for Linux / macOS / WSL
# ============================================================

echo ""
echo "  ================================================"
echo "    KU MCA CHATBOT — Kishkinda University"
echo "    Master of Computer Applications 2024-2026"
echo "  ================================================"
echo ""

# ── SET YOUR ANTHROPIC API KEY BELOW ─────────────────────────
# Get your key from: https://console.anthropic.com/
# It looks like:  sk-ant-api03-xxxxxxxxxxxx...
# This project uses the Google Gemini 2.0 Flash API.

export GOOGLE_API_KEY="AIzaSyCjYJwbLRXVkqSv64TmbuuTkD67MWp1UpA"

echo "  ✓  API Key loaded"
echo "  ✓  Starting KU MCA CHATBOT on http://localhost:5000"
echo ""
echo "  Student Login : MCA-001 to MCA-060"
echo "  Password      : ku2024@01 (replace 01 with your number)"
echo "  Admin Login   : admin / KU_MCA@2025"
echo "  Admin URL     : http://localhost:5000/admin"
echo ""
echo "  ================================================"
echo ""

# Open browser (optional — comment out if not needed)
if command -v xdg-open &>/dev/null; then
    (sleep 2 && xdg-open http://localhost:5000) &
elif command -v open &>/dev/null; then
    (sleep 2 && open http://localhost:5000) &
fi

python3 app.py

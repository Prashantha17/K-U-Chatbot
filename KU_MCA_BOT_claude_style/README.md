# KU MCA CHATBOT 🦁
### Kishkinda University — MCA Academic Assistant
**Batch 2024-2026 | CBCS/OBE Scheme**

---

## 📌 What is this?

KU MCA CHATBOT is a PDF-based AI chatbot for MCA students at Kishkinda University. 
It answers questions **only from uploaded PDF documents** — no hardcoded dataset.

**Pre-loaded PDF:** `MCA_Syllabus_2024-26.pdf` (Batch 2024-26)  
**You can add more:** Lab manuals, question papers, notes, handouts

---

## 🚀 Quick Setup

### Step 1 — Install Python
Download Python 3.9+ from https://python.org

### Step 2 — Install dependencies
Double-click: `install_dependencies.bat`

### Step 3 — Add your API key
Open `start_ku_mca_bot.bat` in Notepad, find:
```
set ANTHROPIC_API_KEY=your_anthropic_api_key_here
```
Replace with your real key from https://console.anthropic.com

### Step 4 — Run the bot
Double-click: `start_ku_mca_bot.bat`  
Browser opens at http://localhost:5000 automatically

---

## 🗂 Project Structure

```
KU_MCA_BOT/
├── app.py                    ← Main Flask application
├── start_ku_mca_bot.bat      ← Run the bot (Windows)
├── install_dependencies.bat  ← Install requirements
├── pdfs/                     ← Pre-loaded PDFs (permanent)
│   └── MCA_Syllabus_2024-26.pdf
├── uploads/                  ← Admin-uploaded PDFs
├── data/                     ← Extracted text cache (auto-generated)
├── history/                  ← Student chat logs (auto-generated)
└── templates/
    ├── login.html
    ├── chat.html
    ├── admin.html
    └── student_history.html
```

---

## 👤 Login Credentials

| Type | Username | Password |
|------|----------|----------|
| Student | MCA-001 | ku2024@01 |
| Student | MCA-002 | ku2024@02 |
| … | MCA-001 to MCA-060 | ku2024@01 to ku2024@60 |
| Admin | admin | KU_MCA@2025 |

---

## 📚 How PDF Knowledge Works

1. PDFs in `pdfs/` folder = always loaded (pre-loaded)
2. PDFs uploaded via Admin panel = saved to `uploads/`  
3. Both are indexed automatically — no restart needed after upload
4. Text is cached in `data/` folder for fast access
5. Bot searches relevant chunks based on student's question

**Best PDF types:** Text-based PDFs (not scanned images)  
**Add PDFs:** Admin panel → Upload New PDF section

---

## 🌐 Features

- ✅ PDF-only knowledge base (no hallucination from internet)
- ✅ Trilingual: English / ಕನ್ನಡ / हिंदी
- ✅ Dark mode
- ✅ Chat history per student
- ✅ Export chat as text file
- ✅ Quick topic shortcuts
- ✅ Admin panel with PDF upload/delete
- ✅ Student activity tracking
- ✅ 60 student accounts (MCA-001 to MCA-060)
- ✅ Uses Claude Sonnet (Anthropic API)

---

## ⚙️ Config

Edit in `app.py`:
- `MODEL` — change Claude model
- `MAX_TOKENS` — response length
- `ADMIN_CREDENTIALS` — change admin password
- Add more students to `STUDENT_CREDENTIALS`

---

## 📞 Support

KU MCA CHATBOT | Kishkinda University | Batch 2024-26

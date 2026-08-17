"""
KU MCA CHATBOT - Kishkinda University MCA Chatbot
Backend: d:/KU_MCA_BOT_updated/backend/app.py
Frontend templates: d:/KU_MCA_BOT_updated/frontend/templates/
Batch: 2024-2026
"""

import os
import json
import struct
import zlib
import hashlib
import re
import threading
import uuid
from datetime import datetime, timedelta
from functools import wraps
from pathlib import Path
import requests
import pymongo
from werkzeug.security import generate_password_hash, check_password_hash
from flask import (Flask, render_template, request, jsonify,
                   session, redirect, url_for, send_from_directory, make_response)
import io
try:
    from fpdf import FPDF
    FPDF_AVAILABLE = True
except ImportError:
    FPDF_AVAILABLE = False

# ─── Folder layout ───────────────────────────────────────────────────────────
# backend/app.py  <-- you are here
# frontend/templates/  <-- HTML templates
# frontend/static/     <-- CSS / JS assets (if any)
BASE_DIR     = Path(__file__).parent          # .../backend/
FRONT_DIR    = BASE_DIR.parent / "frontend"   # .../frontend/

app = Flask(
    __name__,
    template_folder=str(FRONT_DIR / "templates"),
    static_folder=str(FRONT_DIR / "static")
)
app.secret_key = os.environ.get("SECRET_KEY", "ku_mca_secret_2024_kishkinda")

# ─── Config ───────────────────────────────────────────────────────────────────
GOOGLE_API_KEY = os.environ.get("GOOGLE_API_KEY", "AIzaSyCjYJwbLRXVkqSv64TmbuuTkD67MWp1UpA")
GEMINI_API_URL = "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent"
MAX_TOKENS     = 1500

PDF_DIR     = BASE_DIR / "pdfs"      # pre-loaded PDFs
UPLOAD_DIR  = BASE_DIR / "uploads"   # teacher-uploaded PDFs
HISTORY_DIR = BASE_DIR / "history"   # per-student JSON chat logs
DATA_DIR    = BASE_DIR / "data"      # extracted text cache

for d in [PDF_DIR, UPLOAD_DIR, HISTORY_DIR, DATA_DIR]:
    d.mkdir(exist_ok=True)

TEXT_DATASET_FILE = DATA_DIR / "admin_text_dataset.txt"

# ─── Chat Sessions ────────────────────────────────────────────────────────────
SESSIONS_DIR = BASE_DIR / "sessions"
SESSIONS_DIR.mkdir(exist_ok=True)

def _sess_dir(uid: str) -> Path:
    d = SESSIONS_DIR / uid
    d.mkdir(exist_ok=True)
    return d

def get_sessions_index(uid: str) -> list:
    f = _sess_dir(uid) / "index.json"
    if f.exists():
        try: return json.loads(f.read_text(encoding="utf-8", errors="replace"))
        except: return []
    return []

def _save_sessions_index(uid: str, idx: list):
    (_sess_dir(uid) / "index.json").write_text(
        json.dumps(idx, ensure_ascii=False, indent=2), encoding="utf-8")

def get_session_msgs(uid: str, sid: str) -> list:
    f = _sess_dir(uid) / f"{sid}.json"
    if f.exists():
        try: return json.loads(f.read_text(encoding="utf-8", errors="replace"))
        except: return []
    return []

def _save_session_msgs(uid: str, sid: str, msgs: list):
    (_sess_dir(uid) / f"{sid}.json").write_text(
        json.dumps(msgs, ensure_ascii=False, indent=2), encoding="utf-8")

def create_session(uid: str) -> str:
    sid = "s" + datetime.now().strftime("%Y%m%d%H%M%S")
    idx = get_sessions_index(uid)
    idx.insert(0, {"id": sid, "title": "New Chat",
                   "created_at": datetime.now().isoformat(),
                   "updated_at": datetime.now().isoformat()})
    _save_sessions_index(uid, idx)
    return sid

def add_to_session(uid: str, sid: str, role: str, content: str):
    msgs = get_session_msgs(uid, sid)
    msgs.append({"role": role, "content": content,
                 "timestamp": datetime.now().isoformat()})
    if len(msgs) > 80: msgs = msgs[-80:]
    _save_session_msgs(uid, sid, msgs)
    if role == "user":
        idx = get_sessions_index(uid)
        for s in idx:
            if s["id"] == sid:
                if s["title"] == "New Chat":
                    s["title"] = content[:40] + ("..." if len(content) > 40 else "")
                s["updated_at"] = datetime.now().isoformat()
                break
        _save_sessions_index(uid, idx)


def load_text_dataset() -> str:
    """Load admin-provided text dataset (trained via Train Bot)."""
    if TEXT_DATASET_FILE.exists():
        return TEXT_DATASET_FILE.read_text(encoding="utf-8", errors="replace")
    return ""

def save_text_dataset(text: str):
    """Save admin-provided text dataset."""
    TEXT_DATASET_FILE.write_text(text, encoding="utf-8")

# ─── MongoDB Setup ────────────────────────────────────────────────────────────
try:
    mongo_client = pymongo.MongoClient("mongodb://localhost:27017/", serverSelectionTimeoutMS=2000)
    db = mongo_client["kumca_db"]
    users_collection = db["users"]
    # Ensure default faculty exists
    if not users_collection.find_one({"username": "faculty"}):
        users_collection.insert_one({
            "username": "faculty", 
            "password": generate_password_hash("faculty123"), 
            "role": "faculty", 
            "name": "Faculty Member", 
            "batch": "N/A"
        })
except Exception as e:
    print(f"MongoDB connection failed: {e}")

# ─── Minimal pure-Python PDF text extractor ───────────────────────────────────
def _decode_pdf_string(raw: bytes) -> str:
    """Decode a PDF string token (hex or literal)."""
    try:
        if raw.startswith(b"<"):
            hex_str = raw[1:-1].replace(b" ", b"")
            return bytes.fromhex(hex_str.decode()).decode("utf-16-be" if raw[1:3] == b"\xfe\xff" or raw[1:5] == b"feff" else "latin-1", errors="replace")
        elif raw.startswith(b"("):
            return raw[1:-1].decode("latin-1", errors="replace")
    except Exception:
        pass
    return ""

def extract_pdf_text_simple(pdf_path: str) -> str:
    """
    Extract text from PDF using PyPDF2 if available, fallback to basic parsing.
    """
    try:
        import PyPDF2
        reader = PyPDF2.PdfReader(pdf_path)
        text_pieces = []
        for page in reader.pages:
            t = page.extract_text()
            if t:
                text_pieces.append(t)
        return "\n".join(text_pieces)
    except Exception as e_pdf:
        try:
            data = Path(pdf_path).read_bytes()
            text_pieces = []

            # Strategy 1: extract text between BT...ET blocks
            bt_et = re.findall(rb"BT\s*(.*?)\s*ET", data, re.DOTALL)
            for block in bt_et:
                # Find all string objects: (text) or <hex>
                tokens = re.findall(rb"\((?:[^()\\]|\\.)*\)|<[0-9a-fA-F\s]+>", block)
                for tok in tokens:
                    decoded = _decode_pdf_string(tok)
                    if decoded.strip():
                        text_pieces.append(decoded)

            # Strategy 2: fallback — grab all parenthesised strings
            if len(" ".join(text_pieces)) < 500:
                all_strings = re.findall(rb"\((?:[^()\\]|\\.)*\)", data)
                for s in all_strings:
                    decoded = _decode_pdf_string(s)
                    cleaned = re.sub(r"[^\x20-\x7e\n\r\t]", " ", decoded)
                    if len(cleaned.strip()) > 3:
                        text_pieces.append(cleaned)

            raw_text = "\n".join(text_pieces)

            # Clean up: collapse whitespace, remove lone chars
            raw_text = re.sub(r"[ \t]{3,}", "  ", raw_text)
            raw_text = re.sub(r"\n{4,}", "\n\n", raw_text)
            lines = [l for l in raw_text.splitlines() if len(l.strip()) > 2]
            return "\n".join(lines)

        except Exception as e:
            return f"[Error extracting PDF: {e} / PyPDF2 error: {e_pdf}]"

def load_all_pdfs() -> dict:
    """
    Load text from all PDFs in pdfs/ and uploads/.
    Returns {filename: text_content}.
    Cache extracted text in data/ to avoid re-processing.
    """
    all_docs = {}
    for directory in [PDF_DIR, UPLOAD_DIR]:
        for pdf_file in directory.glob("*.pdf"):
            cache_file = DATA_DIR / (pdf_file.stem + ".txt")
            if cache_file.exists():
                text = cache_file.read_text(encoding="utf-8", errors="replace")
            else:
                text = extract_pdf_text_simple(str(pdf_file))
                cache_file.write_bytes(text.encode("utf-8", errors="replace"))
            if text.strip():
                all_docs[pdf_file.name] = text
    return all_docs

def build_context(query: str, docs: dict, max_chars: int = 12000) -> str:
    """
    Simple keyword-based retrieval — find most relevant chunks from PDFs.
    Returns a context string to inject into the prompt.
    """
    if not docs:
        return ""

    query_words = set(re.findall(r"\w+", query.lower()))
    scored = []
    for fname, text in docs.items():
        chunks = [text[i:i+800] for i in range(0, len(text), 600)]
        for chunk in chunks:
            chunk_words = set(re.findall(r"\w+", chunk.lower()))
            score = len(query_words & chunk_words)
            if score > 0:
                scored.append((score, fname, chunk))

    scored.sort(key=lambda x: -x[0])
    selected = []
    total = 0
    for score, fname, chunk in scored[:20]:
        if total + len(chunk) > max_chars:
            break
        selected.append(f"[Source: {fname}]\n{chunk}")
        total += len(chunk)

    return "\n\n---\n\n".join(selected)


def _clean_for_pdf(text: str) -> str:
    """
    Remove emoji, non-latin-1 characters and markdown symbols
    so fpdf2 core fonts can render the text without crashing.
    """
    # Replace common markdown emoji shortcuts with text equivalents
    emoji_map = {
        "🎓": "[Degree]", "📋": "[Details]", "✅": "[OK]", "💼": "[Career]",
        "📚": "[Subjects]", "📞": "[Contact]", "⚙️": "", "🧠": "", "👋": "",
        "📄": "[PDF]", "📎": "", "⬇": "", "✔": "[OK]", "🛑": "[STOP]",
        "🌙": "", "📂": "[File]", "🗑": "", "↩": "", "⭐": "*",
        "💻": "[IT]", "🏠": "[Hostel]", "🚌": "[Bus]",
    }
    for emoji, replacement in emoji_map.items():
        text = text.replace(emoji, replacement)

    # Remove any remaining non-latin-1 characters (catches all other emojis)
    cleaned = []
    for ch in text:
        try:
            ch.encode("latin-1")
            cleaned.append(ch)
        except (UnicodeEncodeError, UnicodeDecodeError):
            # Replace un-encodable char with nothing
            pass
    return "".join(cleaned)


def generate_reply_pdf(title: str, content: str) -> bytes:
    """
    Convert a plain-text / markdown bot reply into a styled PDF.
    Returns raw PDF bytes.
    No subclassing — direct calls only to avoid text-color bleed from header().
    """
    if not FPDF_AVAILABLE:
        raise RuntimeError("fpdf2 not installed")

    clean_title   = _clean_for_pdf(title)
    clean_content = _clean_for_pdf(content)

    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=20)
    pdf.add_page()

    # ── Manual header bar ───────────────────────────────────────────────────
    pdf.set_fill_color(15, 36, 86)          # KU navy
    pdf.rect(0, 0, 210, 22, "F")
    pdf.set_font("Helvetica", "B", 13)
    pdf.set_text_color(200, 162, 39)        # KU gold
    pdf.set_xy(10, 5)
    pdf.cell(130, 8, "KU BOT  --  Kishkinda University", align="L")
    pdf.set_font("Helvetica", "", 8)
    pdf.set_text_color(210, 210, 210)
    pdf.set_xy(10, 14)
    pdf.cell(130, 6, "AI-Generated Academic Document", align="L")

    # ── RESET to dark BEFORE writing any body content ───────────────────────
    pdf.set_text_color(30, 30, 30)
    pdf.set_xy(10, 28)                      # Start body below header

    # ── Title ───────────────────────────────────────────────────────────────
    pdf.set_font("Helvetica", "B", 14)
    pdf.set_text_color(15, 36, 86)
    pdf.multi_cell(190, 8, clean_title)
    # Gold underline
    y_after_title = pdf.get_y()
    pdf.set_draw_color(200, 162, 39)
    pdf.set_line_width(0.7)
    pdf.line(10, y_after_title + 1, 200, y_after_title + 1)
    pdf.set_y(y_after_title + 5)

    # ── Body — parse markdown line by line ───────────────────────────────────
    pdf.set_text_color(30, 30, 30)   # always dark before body loop

    def strip_md_bold(s):
        s = re.sub(r"\*\*(.+?)\*\*", r"\1", s)
        s = re.sub(r"\*(.+?)\*",     r"\1", s)
        return s.strip()

    for raw_line in clean_content.splitlines():
        line = raw_line.strip()

        # blank line = small gap
        if not line:
            pdf.ln(2)
            continue

        # separator line (===... or ---...)
        if re.match(r"^[=\-]{4,}$", line):
            y = pdf.get_y()
            pdf.set_draw_color(180, 180, 180)
            pdf.set_line_width(0.3)
            pdf.line(10, y + 2, 200, y + 2)
            pdf.ln(4)
            continue

        # ## SEMESTER headings (h2)
        if line.startswith("## "):
            pdf.set_font("Helvetica", "B", 13)
            pdf.set_fill_color(230, 235, 245)
            pdf.set_text_color(15, 36, 86)
            text = strip_md_bold(line[3:])
            pdf.multi_cell(190, 8, text, fill=True)
            pdf.set_text_color(30, 30, 30)   # reset after heading
            pdf.ln(2)
            continue

        # ### sub-headings (h3)
        if line.startswith("### "):
            pdf.set_font("Helvetica", "B", 11)
            pdf.set_text_color(60, 80, 130)
            text = strip_md_bold(line[4:])
            pdf.set_x(10)
            pdf.multi_cell(190, 7, text)
            pdf.set_text_color(30, 30, 30)   # reset after heading
            pdf.ln(1)
            continue

        # # h1
        if line.startswith("# "):
            pdf.set_font("Helvetica", "B", 15)
            pdf.set_text_color(15, 36, 86)
            text = strip_md_bold(line[2:])
            pdf.multi_cell(190, 9, text)
            pdf.set_text_color(30, 30, 30)
            pdf.ln(2)
            continue

        # Bullet lines: "- ..." or "* ..."
        if line.startswith("- ") or line.startswith("* "):
            pdf.set_font("Helvetica", "", 10)
            pdf.set_text_color(30, 30, 30)
            text = strip_md_bold(line[2:])
            x_before = pdf.get_x()
            y_before = pdf.get_y()
            # Draw bullet dot then text
            pdf.set_x(14)
            pdf.cell(5, 6, "-")
            pdf.set_x(20)
            pdf.multi_cell(175, 6, text)
            continue

        # Numbered: "1. ..." / "1a. ..."
        num_match = re.match(r"^(\d+[a-z]?\.\s+)(.+)", line)
        if num_match:
            pdf.set_font("Helvetica", "", 10)
            pdf.set_text_color(30, 30, 30)
            prefix = num_match.group(1)
            body   = strip_md_bold(num_match.group(2))
            pdf.set_x(10)
            pdf.cell(12, 6, prefix)
            pdf.set_x(22)
            pdf.multi_cell(173, 6, body)
            continue

        # Normal paragraph
        pdf.set_font("Helvetica", "", 10)
        pdf.set_text_color(30, 30, 30)
        pdf.set_x(10)
        pdf.multi_cell(190, 6, strip_md_bold(line))

    # ── Footer ──────────────────────────────────────────────────────────────
    total_pages = pdf.page
    for page_num in range(1, total_pages + 1):
        pdf.page = page_num
        pdf.set_y(-14)
        pdf.set_font("Helvetica", "I", 8)
        pdf.set_text_color(140, 140, 140)
        ts = datetime.now().strftime("%d %b %Y %H:%M")
        pdf.cell(0, 8,
                 f"KU BOT  |  {ts}  |  Page {page_num} of {total_pages}",
                 align="C")

    pdf.page = total_pages   # restore to last page before output
    return bytes(pdf.output())


# ─── Chat history helpers ──────────────────────────────────────────────────────


def get_history(user_id: str) -> list:
    f = HISTORY_DIR / f"{user_id}.json"
    if f.exists():
        try:
            raw = f.read_text(encoding="utf-8", errors="replace").strip()
            if not raw:
                return []
            return json.loads(raw)
        except Exception:
            f.unlink()
            return []
    return []

def save_history(user_id: str, history: list):
    f = HISTORY_DIR / f"{user_id}.json"
    f.write_text(json.dumps(history, ensure_ascii=False, indent=2), encoding="utf-8")

def add_message(user_id: str, role: str, content: str):
    h = get_history(user_id)
    h.append({
        "role": role,
        "content": content,
        "timestamp": datetime.now().isoformat()
    })
    # Keep last 60 messages per student
    if len(h) > 60:
        h = h[-60:]
    save_history(user_id, h)

# ─── Auth decorators ───────────────────────────────────────────────────────────
def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return decorated

def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if session.get("role") != "admin":
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return decorated

# ─── Routes ───────────────────────────────────────────────────────────────────
@app.route("/")
def index():
    if "user_id" not in session:
        return redirect(url_for("login"))
    return redirect(url_for("chat"))

@app.route("/login", methods=["GET", "POST"])
def login():
    error = None
    reset_success = request.args.get("reset") == "1"
    if request.method == "POST":
        uid = request.form.get("username", "").strip()
        pwd = request.form.get("password", "").strip()

        if uid == "admin" and pwd == "KU_MCA@2025":
            session["user_id"] = uid
            session["role"] = "admin"
            session["name"] = "Administrator"
            return redirect(url_for("admin"))

        try:
            user = users_collection.find_one({"username": uid})
            if user and check_password_hash(user["password"], pwd):
                session["user_id"] = uid
                session["role"] = user["role"]
                session["name"] = user["name"]
                session["batch"] = user.get("batch", "")
                return redirect(url_for("chat"))
            error = "Invalid credentials. Please register or check your username/password."
        except Exception as e:
            error = f"Database connection error: Make sure MongoDB is running locally! ({str(e)})"

    return render_template("login.html", error=error, reset_success=reset_success)

@app.route("/register", methods=["GET", "POST"])
def register():
    error = None
    if request.method == "POST":
        uid = request.form.get("username", "").strip()
        pwd = request.form.get("password", "").strip()
        name = request.form.get("name", "").strip()
        batch = request.form.get("batch", "2024-26").strip()

        if not uid or not pwd or not name:
            error = "All fields are required"
        else:
            try:
                if users_collection.find_one({"username": uid}):
                    error = "Student ID already exists! Try logging in."
                else:
                    users_collection.insert_one({
                        "username": uid,
                        "password": generate_password_hash(pwd),
                        "role": "student",
                        "name": name,
                        "batch": batch
                    })
                    return redirect(url_for("login"))
            except Exception as e:
                error = f"Database connection error: Make sure MongoDB is running locally! ({str(e)})"
            
    return render_template("register.html", error=error)

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))

# ─── Forgot Password ──────────────────────────────────────────────────────────
@app.route("/forgot_password", methods=["GET", "POST"])
def forgot_password():
    """Step 1: Verify identity via username + registered full name."""
    if request.method == "GET":
        return render_template("forgot_password.html", step=1,
                               error=None, prefill_username="", prefill_name="")

    username  = request.form.get("username",  "").strip()
    full_name = request.form.get("full_name",  "").strip()

    if not username or not full_name:
        return render_template("forgot_password.html", step=1,
                               error="Both Student ID and Full Name are required.",
                               prefill_username=username, prefill_name=full_name)

    # Admin account cannot be reset via this page
    if username.lower() == "admin":
        return render_template("forgot_password.html", step=1,
                               error="Admin password cannot be reset here. Contact system support.",
                               prefill_username=username, prefill_name=full_name)

    try:
        # Case-insensitive username lookup using MongoDB regex
        user = users_collection.find_one(
            {"username": {"$regex": f"^{re.escape(username)}$", "$options": "i"}}
        )
    except Exception as e:
        return render_template("forgot_password.html", step=1,
                               error=f"Database error: {e}",
                               prefill_username=username, prefill_name=full_name)

    # Case-insensitive, whitespace-tolerant name comparison
    if not user or user.get("name", "").strip().lower() != full_name.strip().lower():
        return render_template("forgot_password.html", step=1,
                               error="No account found with that Student ID and Full Name. "
                                     "Please enter exactly the name you registered with.",
                               prefill_username=username, prefill_name=full_name)

    # Store the EXACT username from DB in session (handles case differences)
    exact_username = user["username"]
    session["pwd_reset_user"] = exact_username
    return render_template("forgot_password.html", step=2,
                           error=None, success=None, verified_user=exact_username)


@app.route("/forgot_password/reset", methods=["POST"])
def reset_password():
    """Step 2: Set a new password for the verified user."""
    verified_user = session.get("pwd_reset_user")
    username      = request.form.get("username", "").strip()

    # Guard: must have gone through Step 1
    if not verified_user or verified_user != username:
        return redirect(url_for("forgot_password"))

    new_pwd     = request.form.get("new_password",     "").strip()
    confirm_pwd = request.form.get("confirm_password", "").strip()

    if not new_pwd or not confirm_pwd:
        return render_template("forgot_password.html", step=2,
                               error="Both password fields are required.",
                               success=None, verified_user=username)

    if len(new_pwd) < 6:
        return render_template("forgot_password.html", step=2,
                               error="Password must be at least 6 characters.",
                               success=None, verified_user=username)

    if new_pwd != confirm_pwd:
        return render_template("forgot_password.html", step=2,
                               error="Passwords do not match. Please try again.",
                               success=None, verified_user=username)

    try:
        users_collection.update_one(
            {"username": username},
            {"$set": {"password": generate_password_hash(new_pwd)}}
        )
        # Clear the reset session token
        session.pop("pwd_reset_user", None)
    except Exception as e:
        return render_template("forgot_password.html", step=2,
                               error=f"Database error: {e}",
                               success=None, verified_user=username)

    # Redirect to login with a success flag
    return redirect(url_for("login", reset="1"))

@app.route("/chat")
@login_required
def chat():
    uid = session["user_id"]
    # Always start a fresh new session on login.
    # Old sessions are preserved in the index and accessible via the sidebar history.
    sid = create_session(uid)
    session["chat_session_id"] = sid
    return render_template("chat.html",
                           user_id=uid,
                           name=session.get("name", "Student"),
                           batch=session.get("batch", "2024-26"),
                           role=session.get("role", "student"),
                           restored_sid="",
                           api_key_missing=not bool(GOOGLE_API_KEY))

@app.route("/api/chat", methods=["POST"])
@login_required
def api_chat():
    data = request.get_json()
    user_msg = (data.get("message") or "").strip()
    language = data.get("language", "en")   # en | kn | hi

    if not user_msg:
        return jsonify({"error": "Empty message"}), 400

    log_user_msg = user_msg

    # ── Context-awareness follow-up check (for ambiguous syllabus/sem queries) ──
    uid = session["user_id"]
    history = get_history(uid)
    if history and len(history) >= 2:
        last_ast = history[-1]
        last_usr = history[-2]
        if (
            last_ast.get("role") == "assistant" 
            and last_usr.get("role") == "user"
            and "Would you like to see the **BCA** or **MCA** syllabus?" in last_ast.get("content", "")
        ):
            cleaned_msg = re.sub(r"[^\w\s]", "", user_msg.lower()).strip()
            if cleaned_msg in {"mca", "bca", "mca syllabus", "bca syllabus"}:
                prev_q = last_usr.get("content", "").strip()
                user_msg = f"{prev_q} {user_msg}"
        elif (
            last_ast.get("role") == "assistant" 
            and last_usr.get("role") == "user"
            and "Would you like to see the BCA or MCA & Bus & Hostel fees structure?" in last_ast.get("content", "")
        ):
            cleaned_msg = re.sub(r"[^\w\s]", "", user_msg.lower()).strip()
            if cleaned_msg in {"mca", "bca", "hostel", "bus", "mca fees", "bca fees", "hostel fees", "bus fees", "mca fees structure", "bca fees structure", "hostel fees structure", "bus fees structure"}:
                prev_q = last_usr.get("content", "").strip()
                if "hostel" in cleaned_msg:
                    user_msg = "hostel fees structure"
                elif "bus" in cleaned_msg:
                    user_msg = "bus fees structure"
                else:
                    user_msg = f"{cleaned_msg} {prev_q}"

    # Override logging helpers locally so that original user message is saved
    _orig_add_message = globals()['add_message']
    _orig_add_to_session = globals()['add_to_session']

    def add_message(u_id, role, content):
        if role == "user" and content == user_msg:
            content = log_user_msg
        _orig_add_message(u_id, role, content)

    def add_to_session(u_id, s_id, role, content):
        if role == "user" and content == user_msg:
            content = log_user_msg
        _orig_add_to_session(u_id, s_id, role, content)

    # ── Basic greeting shortcut (no API needed) ───────────────────────────────
    msg_lower = user_msg.lower().strip().rstrip("!")
    greetings = {"hi", "hello", "hey", "hii", "helo", "hai", "good morning", "good afternoon", "good evening", "good night", "good nigh"}
    cleaned_greeting = re.sub(r"[^\w\s]", "", msg_lower).strip()
    if cleaned_greeting in greetings or msg_lower in greetings:
        if cleaned_greeting == "hi" or msg_lower == "hi":
            faq_reply = "Hi! I'm your KU MCA Academic Assistant. How may I help you?"
        elif cleaned_greeting in {"good night", "good nigh"} or msg_lower in {"good night", "good nigh"}:
            faq_reply = "Good Night! 🌙 Have a peaceful night and sweet dreams. 😊"
        else:
            current_hour = datetime.now().hour
            if 5 <= current_hour < 12:
                faq_reply = "Good Morning! 🌅 Welcome to KU MCA Chatbot. How can I assist you today?"
            elif 12 <= current_hour < 17:
                faq_reply = "Good Afternoon! ☀️ Welcome to KU MCA Chatbot. How can I help you today?"
            elif 17 <= current_hour < 21:
                faq_reply = "Good Evening! 🌇 Welcome to KU MCA Chatbot. How may I assist you?"
            else:
                faq_reply = "Good Night! 🌙 Welcome to KU MCA Chatbot. Feel free to ask any academic questions."

        uid = session["user_id"]
        sid = session.get("chat_session_id") or create_session(uid)
        session["chat_session_id"] = sid
        add_message(uid, "user", user_msg)
        add_message(uid, "assistant", faq_reply)
        add_to_session(uid, sid, "user", user_msg)
        add_to_session(uid, sid, "assistant", faq_reply)
        return jsonify({"reply": faq_reply, "timestamp": datetime.now().strftime("%H:%M"),
                        "session_id": sid})
    # ── End greeting shortcut ─────────────────────────────────────────────────────

    # ── How are you shortcut (no API needed) ──────────────────────────────────
    how_are_you_triggers = {"how are you", "how are u", "how r you", "how r u"}
    cleaned_how = re.sub(r"[^\w\s]", "", msg_lower).strip()
    if cleaned_how in how_are_you_triggers:
        faq_reply = "I'm functioning perfectly and ready to help you. What would you like to know?"
        uid = session["user_id"]
        sid = session.get("chat_session_id") or create_session(uid)
        session["chat_session_id"] = sid
        add_message(uid, "user", user_msg)
        add_message(uid, "assistant", faq_reply)
        add_to_session(uid, sid, "user", user_msg)
        add_to_session(uid, sid, "assistant", faq_reply)
        return jsonify({"reply": faq_reply, "timestamp": datetime.now().strftime("%H:%M"),
                        "session_id": sid})

    # ── Name query shortcut (no API needed) ───────────────────────────────────
    name_triggers = {"what is your name", "whats your name", "what is your name?", "whats your name?", "who are you", "who r u", "who are u"}
    cleaned_name_query = re.sub(r"[^\w\s]", "", msg_lower).strip()
    if cleaned_name_query in name_triggers:
        faq_reply = "I am the KU MCA Chatbot, an AI-powered academic assistant developed to help MCA students and faculty members."
        uid = session["user_id"]
        sid = session.get("chat_session_id") or create_session(uid)
        session["chat_session_id"] = sid
        add_message(uid, "user", user_msg)
        add_message(uid, "assistant", faq_reply)
        add_to_session(uid, sid, "user", user_msg)
        add_to_session(uid, sid, "assistant", faq_reply)
        return jsonify({"reply": faq_reply, "timestamp": datetime.now().strftime("%H:%M"),
                        "session_id": sid})

    # ── Capabilities query shortcut (no API needed) ───────────────────────────
    capabilities_triggers = {"what can you do", "what can u do", "what you can do", "what u can do"}
    cleaned_cap = re.sub(r"[^\w\s]", "", msg_lower).strip()
    if cleaned_cap in capabilities_triggers:
        faq_reply = "I can help with syllabus information, examination schedules, faculty details, academic regulations, department information, and other MCA-related queries."
        uid = session["user_id"]
        sid = session.get("chat_session_id") or create_session(uid)
        session["chat_session_id"] = sid
        add_message(uid, "user", user_msg)
        add_message(uid, "assistant", faq_reply)
        add_to_session(uid, sid, "user", user_msg)
        add_to_session(uid, sid, "assistant", faq_reply)
        return jsonify({"reply": faq_reply, "timestamp": datetime.now().strftime("%H:%M"),
                        "session_id": sid})

    # ── Help query shortcut (no API needed) ───────────────────────────────────
    help_triggers = {"can you help me", "can u help me", "help me"}
    cleaned_help = re.sub(r"[^\w\s]", "", msg_lower).strip()
    if cleaned_help in help_triggers:
        faq_reply = "Absolutely! Please ask your question, and I'll do my best to assist you."
        uid = session["user_id"]
        sid = session.get("chat_session_id") or create_session(uid)
        session["chat_session_id"] = sid
        add_message(uid, "user", user_msg)
        add_message(uid, "assistant", faq_reply)
        add_to_session(uid, sid, "user", user_msg)
        add_to_session(uid, sid, "assistant", faq_reply)
        return jsonify({"reply": faq_reply, "timestamp": datetime.now().strftime("%H:%M"),
                        "session_id": sid})

    # ── Help list shortcut (no API needed) ────────────────────────────────────
    if msg_lower.strip().rstrip("?") == "help":
        faq_reply = "Sure! You can ask me about:\n\nMCA & BCA syllabus\nExamination schedules\nFaculty details\nAcademic regulations\nDepartment information\nStudent support services"
        uid = session["user_id"]
        sid = session.get("chat_session_id") or create_session(uid)
        session["chat_session_id"] = sid
        add_message(uid, "user", user_msg)
        add_message(uid, "assistant", faq_reply)
        add_to_session(uid, sid, "user", user_msg)
        add_to_session(uid, sid, "assistant", faq_reply)
        return jsonify({"reply": faq_reply, "timestamp": datetime.now().strftime("%H:%M"),
                        "session_id": sid})

    # ── Goodbye query shortcut (no API needed) ────────────────────────────────
    bye_triggers = {"bye", "goodbye", "good bye", "bye bye", "byebye"}
    cleaned_bye = re.sub(r"[^\w\s]", "", msg_lower).strip()
    if cleaned_bye in bye_triggers:
        faq_reply = "Goodbye! Have a great day and best wishes for your studies."
        uid = session["user_id"]
        sid = session.get("chat_session_id") or create_session(uid)
        session["chat_session_id"] = sid
        add_message(uid, "user", user_msg)
        add_message(uid, "assistant", faq_reply)
        add_to_session(uid, sid, "user", user_msg)
        add_to_session(uid, sid, "assistant", faq_reply)
        return jsonify({"reply": faq_reply, "timestamp": datetime.now().strftime("%H:%M"),
                        "session_id": sid})

    # ── See you later shortcut (no API needed) ────────────────────────────────
    see_later_triggers = {"see you later", "see u later", "see you", "see u", "talk to you later", "talk to u later", "catch you later", "catch u later"}
    cleaned_later = re.sub(r"[^\w\s]", "", msg_lower).strip()
    if cleaned_later in see_later_triggers:
        faq_reply = "See you later! I'm always here whenever you need academic assistance."
        uid = session["user_id"]
        sid = session.get("chat_session_id") or create_session(uid)
        session["chat_session_id"] = sid
        add_message(uid, "user", user_msg)
        add_message(uid, "assistant", faq_reply)
        add_to_session(uid, sid, "user", user_msg)
        add_to_session(uid, sid, "assistant", faq_reply)
        return jsonify({"reply": faq_reply, "timestamp": datetime.now().strftime("%H:%M"),
                        "session_id": sid})

    # ── Nice to meet you shortcut (no API needed) ─────────────────────────────
    meet_triggers = {"nice to meet you", "nice to meet u", "glad to meet you", "glad to meet u", "pleased to meet you", "pleased to meet u", "nice meeting you", "nice meeting u"}
    cleaned_meet = re.sub(r"[^\w\s]", "", msg_lower).strip()
    if cleaned_meet in meet_triggers:
        faq_reply = "Nice to meet you too! How can I assist you today?"
        uid = session["user_id"]
        sid = session.get("chat_session_id") or create_session(uid)
        session["chat_session_id"] = sid
        add_message(uid, "user", user_msg)
        add_message(uid, "assistant", faq_reply)
        add_to_session(uid, sid, "user", user_msg)
        add_to_session(uid, sid, "assistant", faq_reply)
        return jsonify({"reply": faq_reply, "timestamp": datetime.now().strftime("%H:%M"),
                        "session_id": sid})

    # ── University query shortcut (no API needed) ─────────────────────────────
    uni_triggers = {"what university is this chatbot for", "what university this chatbot is for", "which university is this chatbot for", "which university this chatbot is for"}
    cleaned_uni = re.sub(r"[^\w\s]", "", msg_lower).strip()
    if cleaned_uni in uni_triggers:
        faq_reply = "This chatbot is designed to provide academic support and information for MCA students of Kishkinda University."
        uid = session["user_id"]
        sid = session.get("chat_session_id") or create_session(uid)
        session["chat_session_id"] = sid
        add_message(uid, "user", user_msg)
        add_message(uid, "assistant", faq_reply)
        add_to_session(uid, sid, "user", user_msg)
        add_to_session(uid, sid, "assistant", faq_reply)
        return jsonify({"reply": faq_reply, "timestamp": datetime.now().strftime("%H:%M"),
                        "session_id": sid})

    # ── Human query shortcut (no API needed) ──────────────────────────────────
    human_triggers = {"are you a human", "are you human", "are u a human", "are u human", "are you a robot", "are you robot", "are u a robot", "are u robot"}
    cleaned_human = re.sub(r"[^\w\s]", "", msg_lower).strip()
    if cleaned_human in human_triggers:
        faq_reply = "No, I am an AI-powered chatbot designed to assist students with academic information and support."
        uid = session["user_id"]
        sid = session.get("chat_session_id") or create_session(uid)
        session["chat_session_id"] = sid
        add_message(uid, "user", user_msg)
        add_message(uid, "assistant", faq_reply)
        add_to_session(uid, sid, "user", user_msg)
        add_to_session(uid, sid, "assistant", faq_reply)
        return jsonify({"reply": faq_reply, "timestamp": datetime.now().strftime("%H:%M"),
                        "session_id": sid})

    # ── Academic questions query shortcut (no API needed) ─────────────────────
    academic_triggers = {"can you answer academic questions", "can u answer academic questions", "can you answer study questions", "can u answer study questions"}
    cleaned_academic = re.sub(r"[^\w\s]", "", msg_lower).strip()
    if cleaned_academic in academic_triggers:
        faq_reply = "Yes, I can answer questions related to MCA & BCA courses, syllabus, examinations, faculty information, and university regulations."
        uid = session["user_id"]
        sid = session.get("chat_session_id") or create_session(uid)
        session["chat_session_id"] = sid
        add_message(uid, "user", user_msg)
        add_message(uid, "assistant", faq_reply)
        add_to_session(uid, sid, "user", user_msg)
        add_to_session(uid, sid, "assistant", faq_reply)
        return jsonify({"reply": faq_reply, "timestamp": datetime.now().strftime("%H:%M"),
                        "session_id": sid})

    # ── MCA courses query shortcut (no API needed) ────────────────────────────
    mca_courses_triggers = {"what courses are available in mca", "what courses are there in mca", "courses available in mca", "courses in mca"}
    cleaned_mca_courses = re.sub(r"[^\w\s]", "", msg_lower).strip()
    if cleaned_mca_courses in mca_courses_triggers:
        faq_reply = "I can provide information about the MCA curriculum, semester-wise syllabus, and course structure."
        uid = session["user_id"]
        sid = session.get("chat_session_id") or create_session(uid)
        session["chat_session_id"] = sid
        add_message(uid, "user", user_msg)
        add_message(uid, "assistant", faq_reply)
        add_to_session(uid, sid, "user", user_msg)
        add_to_session(uid, sid, "assistant", faq_reply)
        return jsonify({"reply": faq_reply, "timestamp": datetime.now().strftime("%H:%M"),
                        "session_id": sid})

    # ── Why study MCA shortcut (no API needed) ────────────────────────────────
    study_mca_triggers = {"why should i study mca at kishkinda university", "why should i study mca at ku", "why should i study mca in ku", "why i should study mca in ku", "why study mca in ku", "why study mca at kishkinda university", "why study mca at ku"}
    cleaned_study = re.sub(r"[^\w\s]", "", msg_lower).strip()
    if cleaned_study in study_mca_triggers:
        faq_reply = "Studying MCA at Kishkinda University offers a strong combination of academic excellence, industry-oriented learning, and career opportunities. The MCA program is designed to equip students with advanced knowledge in computer applications, software development, data science, artificial intelligence, cloud computing, cybersecurity, and emerging technologies.\n\n### Key Benefits of MCA at Kishkinda University\n\n* **Industry-Relevant Curriculum** aligned with current technology trends.\n* **Experienced Faculty Members** with strong academic and technical expertise.\n* **Hands-on Learning** through projects, seminars, workshops, and practical sessions.\n* **Modern Computing Facilities** and access to digital learning resources.\n* **Career-Oriented Training** in programming, software engineering, databases, AI, and cloud technologies.\n* **Placement Support** with opportunities in software companies, IT services, and technology organizations.\n* **Research and Innovation Opportunities** for students interested in advanced studies and emerging technologies.\n* **Academic Guidance and Student Support** throughout the program.\n* **Exposure to Real-World Technologies** through industry interactions and project-based learning.\n\n### Career Opportunities After MCA\n\nGraduates can pursue careers as:\n\n* Software Developer\n* Full Stack Developer\n* Data Analyst\n* Data Scientist\n* AI/ML Engineer\n* Cybersecurity Analyst\n* Cloud Engineer\n* Database Administrator\n* System Analyst\n* IT Consultant\n* Research Scholar\n\nThe MCA program at Kishkinda University aims to develop technical expertise, problem-solving skills, and professional competence, preparing students for successful careers in the IT industry and higher education."
        uid = session["user_id"]
        sid = session.get("chat_session_id") or create_session(uid)
        session["chat_session_id"] = sid
        add_message(uid, "user", user_msg)
        add_message(uid, "assistant", faq_reply)
        add_to_session(uid, sid, "user", user_msg)
        add_to_session(uid, sid, "assistant", faq_reply)
        return jsonify({"reply": faq_reply, "timestamp": datetime.now().strftime("%H:%M"),
                        "session_id": sid})

    # ── Job vacancies query shortcut (no API needed) ──────────────────────────
    job_vacancies_triggers = {
        "are there any job vacancies for mca students at ku",
        "are there any job vacancy for mca students at ku",
        "are there any job vacancy with mca in ku",
        "are there any job vacancy with mca at ku",
        "any job vacancies for mca in ku",
        "any job vacancy with mca in ku",
        "are there any job vacancies for mca students"
    }
    cleaned_job = re.sub(r"[^\w\s]", "", msg_lower).strip()
    if cleaned_job in job_vacancies_triggers:
        faq_reply = "Kishkinda University provides placement assistance and campus recruitment opportunities for MCA students. MCA graduates can pursue careers as Software Developers, Data Analysts, Cloud Engineers, Cybersecurity Analysts, Database Administrators, AI/ML Engineers, and IT Consultants. Students are advised to regularly check placement notifications and contact the placement cell for current job openings and campus drives."
        uid = session["user_id"]
        sid = session.get("chat_session_id") or create_session(uid)
        session["chat_session_id"] = sid
        add_message(uid, "user", user_msg)
        add_message(uid, "assistant", faq_reply)
        add_to_session(uid, sid, "user", user_msg)
        add_to_session(uid, sid, "assistant", faq_reply)
        return jsonify({"reply": faq_reply, "timestamp": datetime.now().strftime("%H:%M"),
                        "session_id": sid})

    # ── Thanks & Ok acknowledgement shortcut (no API needed) ──────────────────
    thanks_triggers = {
        "thanks", "thank you", "thank u", "thankyou", "thnk u", "thx", "tq", "ty",
        "thank u so much", "thank you so much", "thanks a lot", "thanks a million",
        "many thanks", "thank u sm", "thank you sm"
    }
    ok_triggers = {
        "ok", "okay", "okey", "k", "okayy", "okies", "fine", "cool", "super", "awesome",
        "great", "nice", "perfect", "got it", "noted", "sure", "well done", "good", "done"
    }

    cleaned_ack = re.sub(r"[^\w\s]", "", msg_lower).strip()
    if cleaned_ack in thanks_triggers or any(cleaned_ack.startswith(x) for x in ["thank you", "thank u", "thanks"]):
        faq_reply = "You are most welcome! 😊 If you have any other questions about Kishkinda University's BCA or MCA programs, feel free to ask!"
        uid = session["user_id"]
        sid = session.get("chat_session_id") or create_session(uid)
        session["chat_session_id"] = sid
        add_message(uid, "user", user_msg)
        add_message(uid, "assistant", faq_reply)
        add_to_session(uid, sid, "user", user_msg)
        add_to_session(uid, sid, "assistant", faq_reply)
        return jsonify({"reply": faq_reply, "timestamp": datetime.now().strftime("%H:%M"),
                        "session_id": sid})

    if cleaned_ack in ok_triggers or cleaned_ack in {"ok thanks", "ok thank you", "ok thank u"}:
        faq_reply = "Great! Let me know if there is anything else you'd like to know about our BCA or MCA courses. I'm always here to help! 👍"
        uid = session["user_id"]
        sid = session.get("chat_session_id") or create_session(uid)
        session["chat_session_id"] = sid
        add_message(uid, "user", user_msg)
        add_message(uid, "assistant", faq_reply)
        add_to_session(uid, sid, "user", user_msg)
        add_to_session(uid, sid, "assistant", faq_reply)
        return jsonify({"reply": faq_reply, "timestamp": datetime.now().strftime("%H:%M"),
                        "session_id": sid})
    # ── End Thanks & Ok shortcut ──────────────────────────────────────────────

    # ── "what is mca" Shortcut ────────────────────────────────────────────────
    if re.sub(r"[^\w\s]", "", msg_lower).strip() == "what is mca":
        faq_reply = "Master Of Computer Applications"
        uid = session["user_id"]
        sid = session.get("chat_session_id") or create_session(uid)
        session["chat_session_id"] = sid
        add_message(uid, "user", user_msg)
        add_message(uid, "assistant", faq_reply)
        add_to_session(uid, sid, "user", user_msg)
        add_to_session(uid, sid, "assistant", faq_reply)
        return jsonify({"reply": faq_reply, "timestamp": datetime.now().strftime("%H:%M"),
                        "session_id": sid})

    # ── MCA program shortcut (no API needed) ──────────────────────────────────
    mca_triggers = {"mca", "about mca", "mca program", "mca course",
                    "mca details", "tell me about mca", "mca info", "mca information",
                    "mca programme", "mca available", "mca in ku", "ku mca",
                    "is mca available",
                    "do you have mca", "does ku have mca", "mca at ku",
                    "mca offered", "mca admission", "join mca", "enroll in mca",
                    "mca programme in ku", "do you have mca programme in ku",
                    "is there mca in ku", "ku offer mca", "mca at kishkinda university"}

    # Keyword-based detection: catches natural-language variants like
    # "do you have mca programme in ku?" / "is mca offered at ku?"
    _mca_words = set(re.findall(r"\w+", msg_lower))
    _mca_context_keywords = {"have", "offer", "offered", "available", "programme",
                              "program", "ku", "university", "kishkinda", "admission",
                              "join", "enroll", "enrolment", "about", "details", "info",
                              "course", "apply", "get", "start", "do", "does", "is",
                              "what", "tell", "show", "provide", "give"}
    _is_mca_query = (
        "mca" in _mca_words and
        bool(_mca_words & _mca_context_keywords) and
        not bool(_mca_words & {
            "faculty", "teacher", "professor", "lecturer", "staff", "hod",
            "syllabus", "sylubus", "sylabus", "syllbus", "syllabvs", "syllabi", "curriculum", "curriculam", "curriculm",
            "syallbus", "syallabus", "sylabuss", "syllabuss", "syllabuls", "syllablas", "sylabu", "sylby", "curriculem",
            "subject", "subjects", "course", "courses", "sem", "semester",
            "fee", "fees", "cost", "charges", "payment",
            "placement", "placements", "career", "job", "jobs", "recruit", "company", "companies",
            "specialization", "specializations", "specialize", "specializing", "specialising", "specialisation", "specialisations",
            "sports", "athletics", "gym", "fitness", "games", "event", "events", "hackathon", "hackathons",
            "skill", "skills", "gain", "gained", "learn", "learning",
            "eligibility", "eligible", "admission", "admissions",
            "background", "backgrounds", "non-computer"
        })
    )

    if msg_lower in mca_triggers or _is_mca_query:
        faq_reply = (
            "## 🎓 MCA — Master of Computer Applications\n\n"
            "**Kishkinda University, Ballari** offers a 2-year full-time MCA program "
            "(Batch 2024–2026) designed to build advanced software engineering and IT management skills.\n\n"
            "### 📋 Key Highlights\n"
            "- **Duration:** 2 Years (4 Semesters)\n"
            "- **Batch:** 2024 – 2026\n"
            "- **University:** Kishkinda University, Ballari, Karnataka\n"
            "- **Medium:** English\n\n"
            "### ✅ Eligibility\n"
            "- BCA / B.Sc (CS / IT / Maths) or equivalent graduation\n"
            "- Minimum 50% marks in graduation (45% for SC/ST)\n"
            "- Karnataka PGCET / KUSAT entrance score required\n\n"
            "### 💰 Fee Structure\n"
            "- **KUSAT Quota (45%):** Rs 1,25,000 per year\n"
            "- **Management Quota (15%):** Rs 1,50,000 per year\n"
            "- **Lateral Entry (2nd Year):** Rs 1,25,000 per year\n\n"
            "### 📚 What You Will Learn\n"
            "- Mathematical Foundation & Research Methodology\n"
            "- Data Structures & Design and Analysis of Algorithms\n"
            "- Programming Languages (C, Python, Java, R)\n"
            "- Web Stack Development (PHP & Database Connectivity)\n"
            "- Database Management System (SQL & NoSQL)\n"
            "- Software Engineering & DevOps\n"
            "- Artificial Intelligence & Machine Learning\n"
            "- Advanced Electives (Deep Learning, NLP, Generative AI, Blockchain, IoT, Cyber Security)\n\n"
            "### 💼 Career Opportunities\n"
            "- Software Developer / Engineer\n"
            "- System Analyst\n"
            "- Database Administrator\n"
            "- IT Project Manager\n"
            "- Data Scientist / AI Engineer\n\n"
            "### 📞 Need More Info?\n"
            "Ask me about **syllabus**, **faculty**, **admission process**, or **placement records**!"
        )
        uid = session["user_id"]
        sid = session.get("chat_session_id") or create_session(uid)
        session["chat_session_id"] = sid
        add_message(uid, "user", user_msg)
        add_message(uid, "assistant", faq_reply)
        add_to_session(uid, sid, "user", user_msg)
        add_to_session(uid, sid, "assistant", faq_reply)
        return jsonify({"reply": faq_reply, "timestamp": datetime.now().strftime("%H:%M"),
                        "session_id": sid})
    # ── End MCA shortcut ──────────────────────────────────────────────────────

    # ── BCA program shortcut (no API needed) ──────────────────────────────────
    bca_triggers = {"bca", "about bca", "what is bca", "bca program", "bca course",
                    "bca details", "tell me about bca", "bca info", "bca information",
                    "abovt bca", "bca overview"}
    if msg_lower in bca_triggers:
        faq_reply = (
            "## 🎓 BCA — Bachelor of Computer Applications\n\n"
            "**Kishkinda University, Ballari** offers a 3-year full-time BCA program "
            "designed to build a strong foundation in computer science, programming, and IT applications.\n\n"
            "### 📋 Key Highlights\n"
            "- **Duration:** 3 Years (6 Semesters)\n"
            "- **University:** Kishkinda University, Ballari, Karnataka\n"
            "- **Medium:** English\n\n"
            "### ✅ Eligibility\n"
            "- Passed 2-year Pre-University (10+2) in Science / Commerce / Arts (Karnataka or equivalent)\n"
            "- **OR** passed 3-year Diploma from Board of Technical Education, Karnataka (or equivalent)\n\n"
            "### 🏆 Selection Process\n"
            "- As per Government guidelines and reservation policy\n\n"
            "### 💰 Fees\n"
            "- **Merit Quota:** Rs 60,000 per year\n"
            "- **Management Quota:** Rs 1,00,000 per year\n\n"
            "### 💼 Career Opportunities\n"
            "- Software Developer\n"
            "- Database Administrator\n"
            "- Network Engineer\n"
            "- Mobile Application Developer\n"
            "- Web Developer\n"
            "- Test Engineer\n"
            "- Cyber Security Analyst\n"
            "- AI / Machine Learning Engineer\n"
            "- UI/UX Designer\n"
            "- System Analyst\n\n"
            "### 📞 Need More Info?\n"
            "Ask me about **BCA syllabus**, **faculty**, **admission dates**, or **career after BCA**!"
        )
        uid = session["user_id"]
        sid = session.get("chat_session_id") or create_session(uid)
        session["chat_session_id"] = sid
        add_message(uid, "user", user_msg)
        add_message(uid, "assistant", faq_reply)
        add_to_session(uid, sid, "user", user_msg)
        add_to_session(uid, sid, "assistant", faq_reply)
        return jsonify({"reply": faq_reply, "timestamp": datetime.now().strftime("%H:%M"),
                        "session_id": sid})
    # ── End BCA shortcut ──────────────────────────────────────────────────────

    # ── Highest Package shortcut (no API needed) ──────────────────────────────
    highest_package_triggers = {
        "highest package", "higest package", "highest ctc", "higest ctc",
        "what is the highest package", "what is the higest package",
        "what is highest package", "what is higest package",
        "highest package details", "higest package details"
    }
    _hp_words = set(re.findall(r"\w+", msg_lower))
    _is_highest_package_query = (
        msg_lower in highest_package_triggers or
        (("highest" in _hp_words or "higest" in _hp_words) and 
         ("package" in _hp_words or "ctc" in _hp_words or "salary" in _hp_words))
    )
    if _is_highest_package_query:
        faq_reply = "The highest package offered at Kishkinda University is **INR 19.50 LPA** in **2023-24**."
        uid = session["user_id"]
        sid = session.get("chat_session_id") or create_session(uid)
        session["chat_session_id"] = sid
        add_message(uid, "user", user_msg)
        add_message(uid, "assistant", faq_reply)
        add_to_session(uid, sid, "user", user_msg)
        add_to_session(uid, sid, "assistant", faq_reply)
        return jsonify({"reply": faq_reply, "timestamp": datetime.now().strftime("%H:%M"),
                        "session_id": sid})

    # ── Placement shortcut (no API needed) ───────────────────────────────────
    placement_triggers = {
        "placement", "placements", "placement record", "placement statistics",
        "companies in ku", "recruiting companies", "which companies recruit",
        "top companies ku", "campus placement", "campus placements",
        "placement cell", "placement 2024", "placement 2025",
        "highest package", "average package", "highest salary ku",
        "average salary ku", "how many students placed", "tcs placement",
        "ibm placement", "accenture placement", "cognizant placement",
        "hcl placement", "tech mahindra placement", "job placement ku",
        "placement details", "placement info", "placement at ku",
        "ku placements", "placement ku", "placement data"
    }
    _pl_words = set(re.findall(r"\w+", msg_lower))
    _pl_context_keywords = {
        "placement", "placements", "placed", "company", "companies",
        "recruit", "recruiter", "package", "salary", "lpa", "ctc",
        "job", "jobs", "campus", "offer", "tcs", "ibm", "accenture",
        "cognizant", "hcl", "infosys", "wipro", "bosch", "mahindra",
        "icici", "axis", "bank", "hired", "hire", "selection",
        "internship", "intern"
    }
    _is_placement_query = (
        bool(_pl_words & _pl_context_keywords) and
        not bool(_pl_words & {
            "training", "trainings", "prepare", "preparation", "prep",
            "mock", "interview", "interviews", "role", "roles",
            "career", "careers", "opportunity", "opportunities"
        })
    )
    if msg_lower in placement_triggers or _is_placement_query:
        faq_reply = (
            "## 🏢 Kishkinda University — Placements (2023–2025)\n\n"
            "### 📊 Key Highlights\n"
            "- 🎓 **Students Placed:** 854+\n"
            "- 🏢 **Recruiting Companies:** 75+\n"
            "- 💰 **Highest CTC:** INR 19.50 LPA in 2023-24\n"
            "- 📈 **Average Package:** INR 4.5 LPA\n\n"
            "---\n\n"
            "### 💻 IT & Technology\n"
            "TCS, IBM, Tech Mahindra, Accenture, Cognizant, HCL, Kyndryl, Tata Elxsi, "
            "Bosch, Zscaler, Tietoevry, Siemens, Savantis, Chaitra Soft, Coherent, "
            "Clarivate, DISYS, GAO Tek Inc., Lekha, Baldota\n\n"
            "### 🏗️ Engineering & Infrastructure\n"
            "Schneider Electric, MEIL, Kalpa-Taru, Harita Techserv, Force Motors, "
            "DS Engineers, Feedback Infra, Triveni Turbines\n\n"
            "### 🏦 Banking & Finance\n"
            "ICICI Bank, Axis Bank, ESAF Small Finance Bank, Shriram Finance, NJ Group\n\n"
            "### 🛒 E-Commerce, Retail & Services\n"
            "D Mart, PVR Cinemas, Mahindra Logistics, BYJU'S, Next Education, "
            "Intellipaat, Intertrust Group, Corizo, Course5, Ecolab, Diageo, Rain Industries\n\n"
            "### 🏥 Healthcare & Others\n"
            "Carelon, Pramuk Health Services, Primetec, SAHI, Chimera, "
            "Halleys Blue, Jindal Sanjeevani, Actalent, Akkodis\n\n"
            "---\n\n"
            "### 📞 Placement Cell Contact\n"
            "- **Email:** admissions@kishkindauniversity.edu.in\n"
            "- **Phone:** 6364482227 / 6364482226 / 8050001687\n"
            "- **Website:** www.kishkindauniversity.edu.in/placements.html\n\n"
            "Ask me about **MCA placements**, **BCA placements**, **specific companies**, or **job roles**!"
        )
        uid = session["user_id"]
        sid = session.get("chat_session_id") or create_session(uid)
        session["chat_session_id"] = sid
        add_message(uid, "user", user_msg)
        add_message(uid, "assistant", faq_reply)
        add_to_session(uid, sid, "user", user_msg)
        add_to_session(uid, sid, "assistant", faq_reply)
        return jsonify({"reply": faq_reply, "timestamp": datetime.now().strftime("%H:%M"),
                        "session_id": sid})
    # ── End Placement shortcut ────────────────────────────────────────────────

    # ── Register/Signup shortcut (no API needed) ──────────────────────────────
    if msg_lower in {"register", "registrer", "registrar"}:
        faq_reply = "The Registrar & Pro Vice Chancellor of Kishkinda University is **Dr. U. Eranna**."
        uid = session["user_id"]
        sid = session.get("chat_session_id") or create_session(uid)
        session["chat_session_id"] = sid
        add_message(uid, "user", user_msg)
        add_message(uid, "assistant", faq_reply)
        add_to_session(uid, sid, "user", user_msg)
        add_to_session(uid, sid, "assistant", faq_reply)
        return jsonify({"reply": faq_reply, "timestamp": datetime.now().strftime("%H:%M"),
                        "session_id": sid})

    register_triggers = {
        "registration", "signup", "how to register", "how to signup", "create account",
        "student registration", "register account", "new account"
    }
    _reg_words = set(re.findall(r"\w+", msg_lower))
    _is_register_query = (
        msg_lower in register_triggers or
        (bool(_reg_words & {"signup", "registration"}) and bool(_reg_words & {"how", "create", "new", "account", "student"})) or
        (bool(_reg_words & {"register"}) and bool(_reg_words & {"how", "create", "new", "account", "student", "process", "steps"}))
    )
    if _is_register_query:
        faq_reply = (
            "## 📝 Student Account Registration\n\n"
            "To register a new student account at Kishkinda University MCA Bot:\n\n"
            "1. **Log out** of your current session (click the **Logout** button in the sidebar or top navigation bar).\n"
            "2. On the login screen, click **\"Register here\"** under the login form.\n"
            "3. Enter the following details:\n"
            "   - **Student ID / Username** (e.g., your registration number)\n"
            "   - **Full Name**\n"
            "   - **Password**\n"
            "   - **Batch** (default is 2024-26)\n"
            "4. Click **Register** to create your account.\n\n"
            "Once registered, you can log in immediately using your Student ID and password."
        )
        uid = session["user_id"]
        sid = session.get("chat_session_id") or create_session(uid)
        session["chat_session_id"] = sid
        add_message(uid, "user", user_msg)
        add_message(uid, "assistant", faq_reply)
        add_to_session(uid, sid, "user", user_msg)
        add_to_session(uid, sid, "assistant", faq_reply)
        return jsonify({"reply": faq_reply, "timestamp": datetime.now().strftime("%H:%M"),
                        "session_id": sid})

    # ── Ambiguous Syllabus Shortcut (BCA vs MCA check) ────────────────────────
    _syllabus_keywords = {
        "syllabus", "syllabi", "sylubus", "sylabus", "syllbus", 
        "syllabvs", "syllabuss", "syllabuls", "syllablas", "syallbus", 
        "syallabus", "sylabus", "sylabuss", "sylabu", "sylby",
        "curriculum", "curriculam", "curriculm", "curriculem",
        "subjects", "scheme", "courses", "subject"
    }
    _msg_tokens = set(re.findall(r"[a-zA-Z]+|\d+", msg_lower))

    # ── "2 sem" Ambiguous Clarification Shortcut ──────────────────────────────
    _is_2_sem_query = (
        bool(_msg_tokens & {"2", "2nd", "second"}) 
        and bool(_msg_tokens & {"sem", "semester"}) 
        and not bool(_msg_tokens & {"bca", "mca", "hostel", "bus"})
    )
    if _is_2_sem_query:
        faq_reply = (
            "Would you like to see the BCA or MCA & Bus & Hostel fees structure?\n\n"
            "Please specify the program (for example, \"BCA \" or \"MCA \" or \"Hostel\" or \"Bus\" fees structure) so I can provide the correct course details."
        )
        uid = session["user_id"]
        sid = session.get("chat_session_id") or create_session(uid)
        session["chat_session_id"] = sid
        add_message(uid, "user", user_msg)
        add_message(uid, "assistant", faq_reply)
        add_to_session(uid, sid, "user", user_msg)
        add_to_session(uid, sid, "assistant", faq_reply)
        return jsonify({"reply": faq_reply, "timestamp": datetime.now().strftime("%H:%M"),
                        "session_id": sid})
    
    # Check if this is a general/ambiguous syllabus query
    is_syllabus_query = False
    if bool(_msg_tokens & _syllabus_keywords):
        is_syllabus_query = True
    elif bool(_msg_tokens & {"sem", "semester"}) and not bool(_msg_tokens & {
        "fee", "fees", "placement", "placements", "faculty", "admission", "admissions", 
        "hod", "exam", "exams", "result", "results", "timetable", "schedule", 
        "date", "dates", "contact", "phone", "address"
    }):
        is_syllabus_query = True
    
    if is_syllabus_query and not ("bca" in _msg_tokens or "mca" in _msg_tokens):
        faq_reply = (
            "Would you like to see the **BCA** or **MCA** syllabus?\n\n"
            "Please specify the program (for example, *\"BCA 2nd sem syllabus\"* or *\"MCA syllabus\"*) "
            "so I can provide the correct course details."
        )
        uid = session["user_id"]
        sid = session.get("chat_session_id") or create_session(uid)
        session["chat_session_id"] = sid
        add_message(uid, "user", user_msg)
        add_message(uid, "assistant", faq_reply)
        add_to_session(uid, sid, "user", user_msg)
        add_to_session(uid, sid, "assistant", faq_reply)
        return jsonify({"reply": faq_reply, "timestamp": datetime.now().strftime("%H:%M"),
                        "session_id": sid})
    # ── Specific and Unified Fees Shortcuts (BCA, MCA, Hostel, Bus, no API needed) ───────
    _fees_keywords = {"fee", "fees", "charge", "charges", "cost", "costs", "payment", "payments", "tuition", "hostel", "hostels", "bus", "buses", "transport"}
    _fees_phrases = {"both", "all 3", "all three", "all", "3", "three"}
    
    is_mca_fees = "mca" in _msg_tokens and bool(_msg_tokens & _fees_keywords)
    is_bca_fees = "bca" in _msg_tokens and bool(_msg_tokens & _fees_keywords)
    is_hostel_fees = bool(_msg_tokens & {"hostel", "hostels"}) and bool(_msg_tokens & _fees_keywords) and not ("mca" in _msg_tokens or "bca" in _msg_tokens)
    is_bus_fees = bool(_msg_tokens & {"bus", "buses", "transport"}) and bool(_msg_tokens & _fees_keywords) and not ("mca" in _msg_tokens or "bca" in _msg_tokens or "hostel" in _msg_tokens or "hostels" in _msg_tokens)
    
    if is_mca_fees or is_bca_fees or is_hostel_fees or is_bus_fees or bool(_msg_tokens & _fees_keywords) or (msg_lower in _fees_phrases):
        if is_mca_fees:
            faq_reply = (
                "## 💻 MCA Fee Structure — Kishkinda University\n\n"
                "| Quota | Fee Per Year | Total (2 Years) |\n"
                "| :--- | :--- | :--- |\n"
                "| **KUSAT Quota (45% seats)** | Rs 1,25,000 | Rs 2,50,000 |\n"
                "| **Management Quota (15% seats)** | Rs 1,50,000 | Rs 3,00,000 |\n"
                "| **Lateral Entry (Direct 2nd Year)** | Rs 1,25,000 | Rs 1,25,000 |\n\n"
                "## 🏠 Hostel Fee Structure — Kishkinda University\n\n"
                "| Room Type | Fee Per Year |\n"
                "| :--- | :--- |\n"
                "| **Boys Hostel (4 Sharing)** | Rs 60,000 |\n"
                "| **Girls Hostel (4 Sharing)** | Rs 60,000 |\n"
                "| **Boys Hostel (2 Sharing)** | Rs 75,000 |\n"
                "| **Girls Hostel (2 Sharing)** | Rs 75,000 |\n\n"
                "## 🚌 Bus Fee Structure — Kishkinda University\n\n"
                "| Details | Fee Per Year |\n"
                "| :--- | :--- |\n"
                "| **Bus Fee (Academics only)** | Rs 15,000 |\n\n"
                "*Note: Bus fees Structure is 15000 rs/- 1 year Academics only After renewal it.*"
            )
        elif is_bca_fees:
            faq_reply = (
                "## 🎓 BCA Fee Structure — Kishkinda University\n\n"
                "| Quota | Fee Per Year | Total (3 Years) |\n"
                "| :--- | :--- | :--- |\n"
                "| **Merit Quota** | Rs 60,000 | Rs 1,80,000 |\n"
                "| **Management Quota** | Rs 1,00,000 | Rs 3,00,000 |\n\n"
                "## 🏠 Hostel Fee Structure — Kishkinda University\n\n"
                "| Room Type | Fee Per Year |\n"
                "| :--- | :--- |\n"
                "| **Boys Hostel (4 Sharing)** | Rs 60,000 |\n"
                "| **Girls Hostel (4 Sharing)** | Rs 60,000 |\n"
                "| **Boys Hostel (2 Sharing)** | Rs 75,000 |\n"
                "| **Girls Hostel (2 Sharing)** | Rs 75,000 |\n\n"
                "## 🚌 Bus Fee Structure — Kishkinda University\n\n"
                "| Details | Fee Per Year |\n"
                "| :--- | :--- |\n"
                "| **Bus Fee (Academics only)** | Rs 15,000 |\n\n"
                "*Note: Bus fees Structure is 15000 rs/- 1 year Academics only After renewal it.*"
            )
        elif is_hostel_fees:
            faq_reply = (
                "## 🏠 Hostel Fee Structure — Kishkinda University\n\n"
                "| Room Type | Fee Per Year |\n"
                "| :--- | :--- |\n"
                "| **Boys Hostel (4 Sharing)** | Rs 60,000 |\n"
                "| **Girls Hostel (4 Sharing)** | Rs 60,000 |\n"
                "| **Boys Hostel (2 Sharing)** | Rs 75,000 |\n"
                "| **Girls Hostel (2 Sharing)** | Rs 75,000 |"
            )
        elif is_bus_fees:
            faq_reply = (
                "## 🚌 Bus Fee Structure — Kishkinda University\n\n"
                "| Details | Fee Per Year |\n"
                "| :--- | :--- |\n"
                "| **Bus Fee (Academics only)** | Rs 15,000 |\n\n"
                "*Note: Bus fees Structure is 15000 rs/- 1 year Academics only After renewal it.*"
            )
        else:
            faq_reply = (
                "I know about the MCA & BCA & Hostel & Bus fees structures. Here are the details:\n\n"
                "## 🎓 BCA Fee Structure — Kishkinda University\n\n"
                "| Quota | Fee Per Year | Total (3 Years) |\n"
                "| :--- | :--- | :--- |\n"
                "| **Merit Quota** | Rs 60,000 | Rs 1,80,000 |\n"
                "| **Management Quota** | Rs 1,00,000 | Rs 3,00,000 |\n\n"
                "## 💻 MCA Fee Structure — Kishkinda University\n\n"
                "| Quota | Fee Per Year | Total (2 Years) |\n"
                "| :--- | :--- | :--- |\n"
                "| **KUSAT Quota (45% seats)** | Rs 1,25,000 | Rs 2,50,000 |\n"
                "| **Management Quota (15% seats)** | Rs 1,50,000 | Rs 3,00,000 |\n"
                "| **Lateral Entry (Direct 2nd Year)** | Rs 1,25,000 | Rs 1,25,000 |\n\n"
                "## 🏠 Hostel Fee Structure — Kishkinda University\n\n"
                "| Room Type | Fee Per Year |\n"
                "| :--- | :--- |\n"
                "| **Boys Hostel (4 Sharing)** | Rs 60,000 |\n"
                "| **Girls Hostel (4 Sharing)** | Rs 60,000 |\n"
                "| **Boys Hostel (2 Sharing)** | Rs 75,000 |\n"
                "| **Girls Hostel (2 Sharing)** | Rs 75,000 |\n\n"
                "## 🚌 Bus Fee Structure — Kishkinda University\n\n"
                "| Details | Fee Per Year |\n"
                "| :--- | :--- |\n"
                "| **Bus Fee (Academics only)** | Rs 15,000 |\n\n"
                "*Note: Bus fees Structure is 15000 rs/- 1 year Academics only After renewal it.*"
            )
        uid = session["user_id"]
        sid = session.get("chat_session_id") or create_session(uid)
        session["chat_session_id"] = sid
        add_message(uid, "user", user_msg)
        add_message(uid, "assistant", faq_reply)
        add_to_session(uid, sid, "user", user_msg)
        add_to_session(uid, sid, "assistant", faq_reply)
        return jsonify({"reply": faq_reply, "timestamp": datetime.now().strftime("%H:%M"),
                        "session_id": sid})


    # ── Complete MCA Syllabus shortcut (all 4 semesters, no API needed) ───────

    mca_syllabus_triggers = {
        "mca syllabus", "mca syllabus pdf", "complete mca syllabus",
        "generate complete mca syllabus", "generate mca syllabus",
        "full mca syllabus", "mca complete syllabus", "mca all semesters",
        "mca sem syllabus", "all semester syllabus mca", "mca 4 semester syllabus",
        "show mca syllabus", "mca course syllabus", "mca curriculum",
        "master of computer applications", "mca — master of computer applications",
        "mca - master of computer applications", "mca – master of computer applications",
        "🎓 mca — master of computer applications", "🎓 mca - master of computer applications",
        "🎓 mca – master of computer applications"
    }
    # Detect if user is asking for a SPECIFIC semester — if so, skip this
    # generic shortcut and let the Q&A dataset return the correct semester.
    _sem_specific_words = {
        "1st", "2nd", "3rd", "4th", "first", "second", "third", "fourth",
        "sem1", "sem2", "sem3", "sem4",
    }
    _msg_words = set(re.findall(r"\w+", msg_lower))
    _sem_pattern = re.search(r"\b(sem|semester)\s*[1-4]\b|\b[1-4]\s*(st|nd|rd|th)?\s*(sem|semester)\b", msg_lower)
    _is_sem_specific = bool(_sem_pattern) or bool(_msg_words & _sem_specific_words)

    _syllabus_words = {
        "syllabus", "syllabi", "sylubus", "sylabus", "syllbus", 
        "syllabvs", "syllabuss", "syllabuls", "syllablas", "syallbus", 
        "syallabus", "sylabus", "sylabuss", "sylabu", "sylby",
        "curriculum", "curriculam", "curriculm", "curriculem"
    }
    if not _is_sem_specific and (
        msg_lower in mca_syllabus_triggers or (
            bool(_msg_words & _syllabus_words) and "mca" in _msg_words
        )
    ):
        faq_reply = (
            "## 🎓 MCA — Master of Computer Applications\n"
            "### Kishkinda University, Ballari | 2 Years | 4 Semesters | 100 Credits\n\n"
            "---\n\n"
            "## 📘 SEMESTER I — 24 Credits\n\n"
            "| Code | Subject |\n"
            "|---|---|\n"
            "| 25MCA110 | Mathematical Foundation for Computer Applications |\n"
            "| 25MCA120 | Data Structures & Applications |\n"
            "| 25MCA130 | Python Programming |\n"
            "| 25MCA140 | Web Stack Development through PHP |\n"
            "| 25MCA150 | Unix & Shell Programming |\n"
            "| 25MCA160 | Programming in C |\n"
            "| 25ENG170 | Communicative English |\n\n"
            "**1. Mathematical Foundation (25MCA110)** — Linear algebra (matrices, determinants, eigenvalues & vectors), Probability theory & distributions, Correlation & regression analysis, Sampling theory, Trees & graph fundamentals\n\n"
            "**2. Data Structures & Applications (25MCA120)** — Arrays, stacks & queues, Linked lists (singly, doubly, circular), Trees & graphs, Searching & sorting algorithms, Algorithm analysis & complexity\n\n"
            "**3. Python Programming (25MCA130)** — Python basics (variables, data types, operators), Functions & recursion, Lists, dictionaries, tuples & sets, OOP (classes, inheritance, polymorphism), File handling & advanced features\n\n"
            "**4. Web Stack Development through PHP (25MCA140)** — PHP basics, syntax & control structures, Functions & arrays, PHP with MySQL database connectivity, Web application development using PHP\n\n"
            "**5. Unix & Shell Programming (25MCA150)** — Linux/Unix commands & file system, Shell scripting basics, Control structures in shell, File handling & automation scripts\n\n"
            "**6. Programming in C (25MCA160)** — Data types, operators & control flow, Functions & recursion, Pointers & arrays, Structured programming with structures\n\n"
            "**7. Communicative English (25ENG170)** — Grammar & communication skills, Professional English usage, Reading, writing & presentation skills\n\n"
            "---\n\n"
            "## 📘 SEMESTER II — 26 Credits\n\n"
            "| Code | Subject |\n"
            "|---|---|\n"
            "| 25MCA210 | Database Management System |\n"
            "| 25MCA220 | Object Oriented Programming with Java |\n"
            "| 25MCA230 | Software Engineering & Project Management |\n"
            "| 25MCA240 | R Programming |\n"
            "| 25MCA25X | Professional Elective-1 (choose one) |\n"
            "| 25MCA26X | Open Elective-1 |\n"
            "| 25PWS260 | Professional Writing Skills in English |\n\n"
            "**1. DBMS (25MCA210)** — DBMS basics & data models, ER model & ER diagrams, Relational algebra & SQL, Joins, views & nested queries, Normalization (1NF, 2NF, 3NF, BCNF), Transaction management & ACID properties, Concurrency control & NoSQL\n\n"
            "**2. OOP with Java (25MCA220)** — Java basics (classes, objects, constructors), Inheritance & polymorphism, Interfaces & abstract classes, Exception handling, Packages & Java APIs, Multithreading basics\n\n"
            "**3. Software Engineering & Project Management (25MCA230)** — SDLC models, Agile & Scrum, Requirements engineering & UML, Design patterns, Software testing (unit, integration, acceptance), Project planning & management\n\n"
            "**4. R Programming (25MCA240)** — R basics (vectors, matrices, data frames), Control structures & functions, Statistical analysis & hypothesis testing, Data visualization with ggplot2, Regression & predictive analysis\n\n"
            "**Professional Elective-1 — Choose One:**\n"
            "- **25MCA251 — Data Communication:** Network fundamentals, protocols, error detection & correction\n"
            "- **25MCA252 — Foundation of Data Science:** Data science pipeline, exploratory analysis, visualization\n"
            "- **25MCA253 — Cyber Security:** Security basics, cryptography (symmetric & asymmetric), network security, firewalls, IDS/IPS, ethical hacking basics\n\n"
            "---\n\n"
            "## 📘 SEMESTER III — 26 Credits\n\n"
            "| Code | Subject |\n"
            "|---|---|\n"
            "| 25MCA310 | Design and Analysis of Algorithms |\n"
            "| 25MCA320 | Machine Learning |\n"
            "| 25MCA330 | Data Mining |\n"
            "| 25MCA340 | Research Methodology |\n"
            "| 25MCA35X | Professional Elective-2 (choose one) |\n"
            "| 25MCA36X | Professional Elective-3 (choose one) |\n"
            "| 25MCA370 | Internship / Mini Project |\n\n"
            "**1. Design & Analysis of Algorithms (25MCA310)** — Algorithm fundamentals & complexity, Asymptotic notations (Big O, Omega, Theta), Divide & conquer (merge sort, quick sort), Greedy algorithms (Prim's, Kruskal's, Dijkstra's), Dynamic programming, Backtracking & branch and bound, NP-completeness\n\n"
            "**2. Machine Learning (25MCA320)** — ML basics & types of learning, Supervised learning (regression, classification), Decision trees & random forests, Support Vector Machines (SVM), Unsupervised learning (K-Means, hierarchical clustering), Neural networks & deep learning basics, Model evaluation (cross-validation, confusion matrix)\n\n"
            "**3. Data Mining (25MCA330)** — Data mining concepts & process, Data preprocessing & cleaning, Association rule mining (Apriori algorithm), Classification (Naive Bayes, ID3, C4.5), Clustering (K-Means, DBSCAN), Outlier detection\n\n"
            "**4. Research Methodology (25MCA340)** — Research process & types, Literature review & citation, Hypothesis formulation & testing, Data collection methods, Statistical tools for research, Research paper writing & ethics\n\n"
            "**Professional Elective-2 — Choose One:**\n"
            "- **25MCA351 — Artificial Intelligence:** AI basics, search strategies (BFS, DFS, A*), propositional & first-order logic, Bayesian reasoning\n"
            "- **25MCA352 — Cloud Computing:** Cloud architecture, SaaS/PaaS/IaaS, virtualization, cloud security, AWS/Azure/GCP\n"
            "- **25MCA353 — Data Visualization using Python:** Matplotlib, Seaborn, Plotly, interactive dashboards, storytelling with data\n\n"
            "**Professional Elective-3 — Choose One:**\n"
            "- **25MCA361 — Distributed Computing:** Distributed system concepts, message passing, consistency, fault tolerance, MapReduce\n"
            "- **25MCA362 — Big Data:** Hadoop, HDFS, MapReduce, YARN, Hive, Pig, Spark basics\n"
            "- **25MCA363 — IoT:** IoT architecture, sensors & actuators, communication protocols, IoT platforms, smart applications\n\n"
            "**7. Internship / Mini Project (25MCA370)** — Industry internship or mini project, real-world application development, project report & presentation\n\n"
            "---\n\n"
            "## 📘 SEMESTER IV — 24 Credits\n\n"
            "| Code | Subject |\n"
            "|---|---|\n"
            "| 25MCA41X | Professional Elective-4 (choose one) |\n"
            "| 25MCA42X | Professional Elective-5 (choose one) |\n"
            "| 25MCA430 | Project Work (Major) |\n"
            "| — | Online Course (SWAYAM / MOOCs) |\n\n"
            "**Professional Elective-4 — Choose One:**\n"
            "- **25MCA411 — Deep Learning:** Neural network architectures, Backpropagation, CNN (image classification, object detection), RNN & LSTM (sequence modelling), Transfer learning, GANs\n"
            "- **25MCA412 — Computer Vision:** Image processing basics, Feature extraction, Object detection & recognition, OpenCV, Image segmentation, Deep learning for vision\n"
            "- **25MCA413 — DevOps:** DevOps culture & principles, CI/CD pipelines, Git & version control, Docker & containerization, Kubernetes, Infrastructure as Code, Monitoring & logging\n\n"
            "**Professional Elective-5 — Choose One:**\n"
            "- **25MCA421 — Natural Language Processing:** NLP basics, Text preprocessing (tokenization, stemming, lemmatization), Language models, Sentiment analysis, Named entity recognition, Text classification, Transformers & BERT\n"
            "- **25MCA422 — Generative AI:** Introduction to Generative AI, Large Language Models (LLMs), GANs, Variational Autoencoders, Prompt engineering, AI content generation, Ethics in AI\n"
            "- **25MCA423 — Blockchain Technology:** Blockchain basics & architecture, Cryptographic hashing, Distributed ledger, Consensus mechanisms, Smart contracts, Ethereum & Solidity, Decentralized applications (DApps)\n\n"
            "**Project Work (25MCA430)** — Major final year project (individual or group), real-world application development & deployment, regular reviews & progress evaluations, final report submission, presentation & Viva voce\n\n"
            "**Online Course** — Mandatory certification from SWAYAM / NPTEL / Coursera / edX on a chosen technology topic"
        )
        uid = session["user_id"]
        sid = session.get("chat_session_id") or create_session(uid)
        session["chat_session_id"] = sid
        add_message(uid, "user", user_msg)
        add_message(uid, "assistant", faq_reply)
        add_to_session(uid, sid, "user", user_msg)
        add_to_session(uid, sid, "assistant", faq_reply)
        return jsonify({"reply": faq_reply, "timestamp": datetime.now().strftime("%H:%M"),
                        "session_id": sid,
                        "offer_pdf": True,
                        "pdf_title": "KU MCA Complete Syllabus - All 4 Semesters"})
    # ── End complete MCA syllabus shortcut ────────────────────────────────────

    if not GOOGLE_API_KEY:
        return jsonify({"error": "GOOGLE_API_KEY not set."}), 500

    # Load trained dataset and PDFs
    text_dataset = load_text_dataset()
    docs = load_all_pdfs()
    context = build_context(user_msg, docs)

    # ── Detect if user wants syllabus/course info as PDF ──────────────────────
    pdf_download_triggers = {
        "syllabus", "syllabi", "curriculum", "subjects",
        "pdf", "download", "scheme", "structure"
    }
    user_query_words = set(re.findall(r"\w+", user_msg.lower()))
    offer_pdf_download = bool(user_query_words & pdf_download_triggers) and FPDF_AVAILABLE
    # ── End PDF offer detection ─────────────────────────────────────────────────

    # ── Direct Q&A lookup in trained dataset (keyword-first smart matcher) ────
    # Strips stop words → matches only MEANINGFUL keywords against every Q&A pair.
    # Works for any natural-language phrasing without needing the Gemini API.
    if text_dataset:
        user_lower = user_msg.lower().strip()

        # ── Stop words: common English noise words that carry no topic meaning ──
        STOP_WORDS = {
            "a", "an", "the", "is", "are", "was", "were", "be", "been", "being",
            "do", "does", "did", "have", "has", "had", "will", "would", "could",
            "should", "may", "might", "shall", "can", "need", "dare", "ought",
            "i", "we", "you", "he", "she", "they", "it", "me", "us", "him",
            "her", "them", "my", "your", "his", "its", "our", "their",
            "this", "that", "these", "those", "what", "which", "who", "whom",
            "where", "when", "why", "how", "all", "any", "both", "each",
            "few", "more", "most", "other", "some", "such", "no", "not",
            "only", "same", "so", "than", "too", "very", "just", "also",
            "and", "but", "or", "nor", "for", "yet", "so", "if", "then",
            "in", "on", "at", "by", "with", "about", "against", "between",
            "into", "through", "during", "before", "after", "above", "below",
            "from", "up", "down", "out", "off", "over", "under", "again",
            "further", "there", "here", "now", "tell", "give", "show",
            "please", "provide", "want", "know", "find", "get", "let", "like",
            "of", "to", "as", "at", "by",
            "st", "nd", "rd", "th",
            "details", "detail", "detailed", "explanation", "explain", "information", "info"
        }

        SYNONYMS = {
            "faculties": "faculty", "faculty": "faculty",
            "teachers": "faculty", "teacher": "faculty",
            "professors": "faculty", "professor": "faculty",
            "lecturers": "faculty", "lecturer": "faculty",
            "staffs": "faculty", "staff": "faculty",
            "syllabuses": "syllabus", "syllabi": "syllabus",
            "fees": "fee", "fee": "fee",
            "programmes": "programme", "program": "programme",
            "programs": "programme", "courses": "course",
            "eligibilities": "eligibility", "eligible": "eligibility",
            "admission": "admission", "admissions": "admission",
            "semester": "sem", "semesters": "sem",
            "1st": "1", "2nd": "2", "3rd": "3", "4th": "4",
            "first": "1", "second": "2", "third": "3", "fourth": "4",
            "head": "hod", "chairman": "hod", "chair": "hod",
            "dept": "department", "dpt": "department",
            "university": "ku", "kishkinda": "ku",
            "ballari": "ku", "belllary": "ku",
            "chancellor": "chancellor", "vice": "vice",
            "registrar": "registrar", "register": "registrar", "registrer": "registrar", "finance": "finance",
            "placement": "career", "placements": "career",
            "job": "career", "jobs": "career",
            "salary": "career", "package": "career",
            "topper": "topper", "rank": "topper", "ranker": "topper",
            "lover": "lover", "overaction": "over", "action": "over",
            "hackathons": "hackathon", "events": "event",
            "conducted": "conduct", "conducts": "conduct", "conduct": "conduct", "held": "conduct",
            "subjects": "subject", "subject": "subject", "studies": "study", "study": "study",
            "list": "list", "lists": "list", "curriculum": "syllabus",
            "specializations": "specialization", "specialization": "specialization", "specialize": "specialization", "specializes": "specialization", "specializing": "specialization",
            "internships": "internship", "internship": "internship",
            "skills": "skill", "skill": "skill",
            "languages": "language", "language": "language",
            "technologies": "technology", "technology": "technology",
            "learning": "learn", "learn": "learn", "learnt": "learn", "taught": "learn",
            "mathematics": "maths", "maths": "maths", "math": "maths",
            "obe": "obe",
            "ethics": "ethics", "ethical": "ethics",
            "leadership": "leadership",
            "seminar": "seminar", "seminars": "seminar",
            "presentation": "presentation", "presentations": "presentation",
            "teamwork": "teamwork", "teams": "teamwork", "team": "teamwork",
            "mentoring": "mentor", "mentor": "mentor", "mentors": "mentor",
            "integrity": "integrity",
            "discussion": "discussion", "discussions": "discussion",
            "sports": "sports", "sport": "sports",
            "athletics": "sports", "athletic": "sports",
            "games": "sports", "game": "sports",
            "fitness": "sports", "gym": "sports",
            "coaches": "coach", "coach": "coach", "coaching": "coach",
        }

        # Build all_db_kws from text_dataset
        all_db_kws = set()
        pairs = re.findall(r"Q:\s*(.+?)\nA:\s*(.+?)(?=\nQ:|\Z)", text_dataset, re.DOTALL)
        for q, a in pairs:
            words = re.findall(r"[a-zA-Z]+|\d+", q.lower())
            for w in words:
                w = SYNONYMS.get(w, w)
                if w not in STOP_WORDS and (len(w) > 1 or w.isdigit()):
                    all_db_kws.add(w)

        def _keywords(text: str, is_user_query: bool = False) -> set:
            """Extract meaningful keywords by removing stop words & expanding synonyms."""
            import difflib
            words = re.findall(r"[a-zA-Z]+|\d+", text.lower())
            result = set()
            for w in words:
                if is_user_query and all_db_kws:
                    mapped_w = SYNONYMS.get(w, w)
                    if mapped_w in STOP_WORDS:
                        continue
                    if mapped_w not in all_db_kws and len(mapped_w) >= 4:
                        if mapped_w not in {"register", "registration", "signup"}:
                            matches = difflib.get_close_matches(mapped_w, list(all_db_kws), n=1, cutoff=0.75)
                            if matches:
                                mapped_w = matches[0]
                    w = mapped_w
                else:
                    w = SYNONYMS.get(w, w)
                if w not in STOP_WORDS and (len(w) > 1 or w.isdigit()):
                    result.add(w)
            return result

        user_kws = _keywords(user_lower, is_user_query=True)

        best_score = 0
        best_answer = None

        # Parse all Q&A pairs from dataset
        pairs = re.findall(r"Q:\s*(.+?)\nA:\s*(.+?)(?=\nQ:|\Z)", text_dataset, re.DOTALL)
        for q, a in pairs:
            q_lower = q.lower().strip()
            q_kws   = _keywords(q_lower)
            if not q_kws:
                continue

            # Priority 1: Exact question match (case-insensitive)
            if user_lower == q_lower:
                best_score = 1.0
                best_answer = a.strip()
                break

            # Priority 2: Phrase containment (Q inside user msg or vice versa)
            if len(q_kws) >= 2 and (user_lower in q_lower or q_lower in user_lower):
                score = 0.95
                if score > best_score:
                    best_score = score
                    best_answer = a.strip()
                continue

            # Priority 3: Keyword overlap scoring (stop-word-free)
            if not user_kws or not q_kws:
                continue
            overlap = len(user_kws & q_kws)
            if overlap == 0:
                continue
            # Score = overlap / union (Jaccard-style but on keyword sets)
            score = overlap / len(user_kws | q_kws)

            # Bonus: if ALL question keywords appear in the user message → high confidence
            if q_kws.issubset(user_kws):
                # Do not apply the 0.80 bonus if the user's message has extra keywords that are major topic/intent words not in the question
                extra_kws = user_kws - q_kws
                major_topic_words = {
                    "faculty", "syllabus", "fee", "placement", "admission", "hod", "address", "contact",
                    "registrar", "chancellor", "vice", "pro", "topper", "trust", "finance", "mca", "bca", "hackathon", "subject", "study",
                    "specialization", "internship", "skill", "language", "technology", "learn", "maths",
                    "obe", "ethics", "leadership", "seminar", "presentation", "teamwork", "mentor", "integrity", "discussion",
                    "sports", "coach", "sem", "1", "2", "3", "4", "5", "6",
                    "attendance", "requirement", "requirements", "qualifying", "regulation", "regulations", "grade", "grades", 
                    "class", "cgpa", "sgpa", "gpa", "duration", "credit", "credits", "binary", "project"
                }
                if not (extra_kws & major_topic_words):
                    score = max(score, 0.80)

            # ── Semester/number mismatch penalty ─────────────────────────────
            # If the user specifies a number (e.g. "3rd sem") and the Q&A entry
            # contains a DIFFERENT number (e.g. "1st sem"), heavily penalize so
            # the wrong-semester entry never wins over the correct one.
            user_nums = {w for w in user_kws if w.isdigit()}
            q_nums    = {w for w in q_kws if w.isdigit()}
            if user_nums and q_nums and not (user_nums & q_nums):
                score *= 0.2   # 80% penalty for mismatched numbers (wrong semester)
            # ── End mismatch penalty ──────────────────────────────────────────

            # Adaptive threshold based on query complexity
            if len(q_kws) == 1:
                # Single-keyword Q needs very high overlap
                threshold = 0.70
            elif len(q_kws) == 2:
                threshold = 0.50
            else:
                threshold = 0.35   # multi-keyword Qs → lower bar for natural language
            if score >= threshold and score > best_score:
                best_score = score
                best_answer = a.strip()
        # Return trained answer directly (no API call)
        if best_score >= 0.4 and best_answer:
            uid = session["user_id"]
            sid = session.get("chat_session_id") or create_session(uid)
            session["chat_session_id"] = sid
            add_message(uid, "user", user_msg)
            add_message(uid, "assistant", best_answer)
            add_to_session(uid, sid, "user", user_msg)
            add_to_session(uid, sid, "assistant", best_answer)
            return jsonify({"reply": best_answer, "timestamp": datetime.now().strftime("%H:%M"),
                            "session_id": sid,
                            "offer_pdf": offer_pdf_download,
                            "pdf_title": user_msg[:60]})
        else:
            import difflib
            # Check for unrecognized spelling errors (only flag if we have a close match)
            raw_words = re.findall(r"[a-zA-Z]+|\d+", user_lower)
            unrecognized_matches = []
            for w in raw_words:
                mapped_w = SYNONYMS.get(w, w)
                if mapped_w in STOP_WORDS or len(mapped_w) < 4:
                    continue
                if mapped_w not in all_db_kws:
                    matches = difflib.get_close_matches(mapped_w, list(all_db_kws), n=1, cutoff=0.65)
                    if matches:
                        suggestion = matches[0]
                        len_diff = abs(len(mapped_w) - len(suggestion))
                        if len_diff <= 3 and len_diff <= max(len(mapped_w), len(suggestion)) * 0.35:
                            unrecognized_matches.append((w, suggestion))
            
            if unrecognized_matches and not context.strip():
                suggestions_txt = []
                for wrong, correct in unrecognized_matches:
                    suggestions_txt.append(f"'{wrong}' (did you mean '{correct}'?)")
                if len(suggestions_txt) == 1:
                    reply = f"I couldn't find a match for the word {suggestions_txt[0]}. Please check your spelling and type the correct word."
                else:
                    reply = f"I couldn't find a match for the words: {', '.join(suggestions_txt)}. Please check your spelling and type the correct words."
                
                uid = session["user_id"]
                sid = session.get("chat_session_id") or create_session(uid)
                session["chat_session_id"] = sid
                add_message(uid, "user", user_msg)
                add_message(uid, "assistant", reply)
                add_to_session(uid, sid, "user", user_msg)
                add_to_session(uid, sid, "assistant", reply)
                return jsonify({"reply": reply, "timestamp": datetime.now().strftime("%H:%M"),
                                "session_id": sid})
    # ── End direct Q&A lookup ────────────────────────────────────────────────

    # Language instruction
    lang_map = {
        "kn": "Respond in Kannada (ಕನ್ನಡ) language.",
        "hi": "Respond in Hindi (हिंदी) language.",
        "en": "Respond in English."
    }
    lang_instruction = lang_map.get(language, "Respond in English.")

    system_prompt = f"""You are KU BOT, the official AI assistant for Kishkinda University (KU), Karnataka — powered by advanced AI trained in the style of Claude (by Anthropic).
You help students and faculty with questions about MCA and BCA programs.

{lang_instruction}

---

TRAINED KNOWLEDGE BASE (Q&A pairs added by faculty/admin via Train Bot):
{text_dataset if text_dataset else "No training data has been added yet."}

PDF KNOWLEDGE BASE (extracted from uploaded course documents):
{context if context else "No PDF documents loaded yet."}

---

YOUR PERSONALITY & RESPONSE STYLE (follow Claude AI's approach):
- Be warm, helpful, and direct — like a knowledgeable senior student or faculty assistant.
- Give well-structured answers: use bullet points, numbered lists, or short paragraphs as appropriate.
- Be concise but complete — don't pad answers unnecessarily, but don't be so brief that you miss important details.
- Use a friendly but professional tone. Avoid being robotic or overly formal.
- If a question is ambiguous, answer the most likely interpretation and briefly clarify what you assumed.
- When answering, lead with the most important information first.
- Format multi-part answers clearly with headers or numbered steps when helpful.

KNOWLEDGE GUIDELINES:
1. PRIORITIZE the TRAINED KNOWLEDGE BASE for all KU-specific facts (faculty names, fees, schedules, eligibility, etc.).
2. For general computer science or academic questions not in the knowledge base, you MAY use your general knowledge — but clearly note it's general information: "Based on general knowledge (not KU-specific): ..."
3. For KU-specific questions (e.g. HOD name, fee structure, specific faculty) that are NOT in the knowledge base, respond: "I don't have that specific information yet. Your faculty can add it via the Train Bot admin panel."
4. NEVER fabricate KU-specific facts (names, dates, fees, results) that aren't in the knowledge base.
5. When a question matches a trained Q&A closely, use that answer as your primary source — you may rephrase it naturally for clarity.
6. If asked about your capabilities or who you are, explain you are KU BOT, an AI assistant for Kishkinda University's MCA/BCA programs.

RESPONSE FORMAT RULES:
- For factual questions: give a direct answer, then any helpful context.
- For process/how-to questions: use numbered steps.
- For comparison questions: use a brief table or side-by-side bullets.
- For eligibility/admission queries: list requirements clearly with bullet points.
- Keep responses under 300 words unless the question genuinely requires more detail.
"""

    # Build message history for Claude (last 10 turns)
    history = get_history(session["user_id"])
    messages = []
    for h in history[-20:]:
        if h["role"] in ("user", "assistant"):
            messages.append({"role": h["role"], "content": h["content"]})
    messages.append({"role": "user", "content": user_msg})

    # Call Gemini API
    try:
        # Build Gemini contents: prepend system prompt as first user turn
        gemini_contents = [{"role": "user", "parts": [{"text": system_prompt}]},
                           {"role": "model", "parts": [{"text": "Understood. I am KU BOT and will follow these instructions."}]}]
        for m in messages[:-1]:  # history except last user message
            role = "user" if m["role"] == "user" else "model"
            gemini_contents.append({"role": role, "parts": [{"text": m["content"]}]})
        gemini_contents.append({"role": "user", "parts": [{"text": user_msg}]})

        resp = requests.post(
            f"{GEMINI_API_URL}?key={GOOGLE_API_KEY}",
            headers={"content-type": "application/json"},
            json={
                "contents": gemini_contents,
                "generationConfig": {"maxOutputTokens": MAX_TOKENS}
            },
            timeout=60
        )
        if resp.status_code != 200:
            if resp.status_code == 429 and context.strip():
                lines = context.split("---")
                best_snippet = lines[0].strip()
                reply = f"Based on the PDF documents:\n\n{best_snippet}\n\n*(Note: This response was retrieved directly from the PDF database due to AI rate limits.)*"
                try:
                    new_entry = f"\nQ: {user_msg}\nA: {reply}\n"
                    with open(TEXT_DATASET_FILE, "a", encoding="utf-8") as f:
                        f.write(new_entry)
                except Exception as ex:
                    print(f"Failed to auto-train fallback PDF Q&A: {ex}")
                uid = session["user_id"]
                sid = session.get("chat_session_id") or create_session(uid)
                session["chat_session_id"] = sid
                add_message(uid, "user", user_msg)
                add_message(uid, "assistant", reply)
                add_to_session(uid, sid, "user", user_msg)
                add_to_session(uid, sid, "assistant", reply)
                return jsonify({"reply": reply, "timestamp": datetime.now().strftime("%H:%M"), "session_id": sid, "offer_pdf": offer_pdf_download, "pdf_title": user_msg[:60]})
            
            if resp.status_code == 429:
                reply = "I've hit the API rate limit for today. 🛑\n\nI can still answer questions from my trained knowledge base directly. For questions that require my full AI capabilities, please try again after the limit resets (usually within 24 hours), or ask your admin to configure a new API key."
                add_message(session["user_id"], "user", user_msg)
                add_message(session["user_id"], "assistant", reply)
                return jsonify({"reply": reply, "timestamp": datetime.now().strftime("%H:%M")})
            
            if context.strip():
                lines = context.split("---")
                best_snippet = lines[0].strip()
                reply = f"Based on the PDF documents:\n\n{best_snippet}\n\n*(Note: This response was retrieved directly from the PDF database.)*"
                try:
                    new_entry = f"\nQ: {user_msg}\nA: {reply}\n"
                    with open(TEXT_DATASET_FILE, "a", encoding="utf-8") as f:
                        f.write(new_entry)
                except Exception as ex:
                    print(f"Failed to auto-train fallback PDF Q&A: {ex}")
                uid = session["user_id"]
                sid = session.get("chat_session_id") or create_session(uid)
                session["chat_session_id"] = sid
                add_message(uid, "user", user_msg)
                add_message(uid, "assistant", reply)
                add_to_session(uid, sid, "user", user_msg)
                add_to_session(uid, sid, "assistant", reply)
                return jsonify({"reply": reply, "timestamp": datetime.now().strftime("%H:%M"), "session_id": sid, "offer_pdf": offer_pdf_download, "pdf_title": user_msg[:60]})
            
            return jsonify({"error": f"API error {resp.status_code}: {resp.text[:200]}"}), 500

        bot_reply = resp.json()["candidates"][0]["content"]["parts"][0]["text"]

        # Auto-train/add PDF-based Q&A to the dataset
        if context.strip():
            try:
                new_entry = f"\nQ: {user_msg}\nA: {bot_reply}\n"
                with open(TEXT_DATASET_FILE, "a", encoding="utf-8") as f:
                    f.write(new_entry)
            except Exception as e:
                print(f"Failed to auto-train PDF Q&A: {e}")

    except Exception as e:
        if context.strip():
            lines = context.split("---")
            best_snippet = lines[0].strip()
            reply = f"Based on the PDF documents:\n\n{best_snippet}\n\n*(Note: This response was retrieved directly from the PDF database.)*"
            try:
                new_entry = f"\nQ: {user_msg}\nA: {reply}\n"
                with open(TEXT_DATASET_FILE, "a", encoding="utf-8") as f:
                    f.write(new_entry)
            except Exception as ex:
                print(f"Failed to auto-train fallback PDF Q&A: {ex}")
            uid = session["user_id"]
            sid = session.get("chat_session_id") or create_session(uid)
            session["chat_session_id"] = sid
            add_message(uid, "user", user_msg)
            add_message(uid, "assistant", reply)
            add_to_session(uid, sid, "user", user_msg)
            add_to_session(uid, sid, "assistant", reply)
            return jsonify({"reply": reply, "timestamp": datetime.now().strftime("%H:%M"), "session_id": sid, "offer_pdf": offer_pdf_download, "pdf_title": user_msg[:60]})
        return jsonify({"error": str(e)}), 500

    # Save to history (admin panel) + session (sidebar)
    uid = session["user_id"]
    sid = session.get("chat_session_id") or create_session(uid)
    session["chat_session_id"] = sid
    add_message(uid, "user", user_msg)
    add_message(uid, "assistant", bot_reply)
    add_to_session(uid, sid, "user", user_msg)
    add_to_session(uid, sid, "assistant", bot_reply)

    return jsonify({"reply": bot_reply, "timestamp": datetime.now().strftime("%H:%M"),
                    "session_id": sid,
                    "offer_pdf": offer_pdf_download,
                    "pdf_title": user_msg[:60]})


# ─── Generate PDF from bot reply ───────────────────────────────────────────────────
@app.route("/api/generate_pdf", methods=["POST"])
@login_required
def api_generate_pdf():
    """Generate a PDF from the bot's reply text and stream it back for download."""
    if not FPDF_AVAILABLE:
        return jsonify({"error": "PDF generation not available (fpdf2 not installed)"}), 500

    data  = request.get_json() or {}
    title   = data.get("title", "KU BOT — Syllabus Summary").strip()[:120]
    content = data.get("content", "").strip()

    if not content:
        return jsonify({"error": "No content provided"}), 400

    try:
        pdf_bytes = generate_reply_pdf(title, content)
    except Exception as e:
        return jsonify({"error": f"PDF generation failed: {e}"}), 500

    # Safe filename
    safe_name = re.sub(r"[^\w\s-]", "", title).strip().replace(" ", "_")[:60]
    filename  = f"KU_BOT_{safe_name}.pdf"

    response = make_response(pdf_bytes)
    response.headers["Content-Type"]        = "application/pdf"
    response.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
    response.headers["Content-Length"]      = len(pdf_bytes)
    return response

@app.route("/api/clear_history", methods=["POST"])
@login_required
def clear_history():
    f = HISTORY_DIR / f"{session['user_id']}.json"
    if f.exists():
        f.unlink()
    return jsonify({"ok": True})

# ─── Session API routes ──────────────────────────────────────────────────────
@app.route("/api/latest_session")
@login_required
def api_latest_session():
    """Return the most recent session that has messages, for auto-restore on login."""
    uid = session["user_id"]
    idx = get_sessions_index(uid)
    for s in idx:
        msgs = get_session_msgs(uid, s["id"])
        if msgs:
            return jsonify({"session": s, "messages": msgs})
    return jsonify({"session": None, "messages": []})

@app.route("/api/sessions")
@login_required
def api_sessions():
    uid = session["user_id"]
    idx = get_sessions_index(uid)
    # Only return sessions that have at least one message
    result = [s for s in idx if get_session_msgs(uid, s["id"])]
    return jsonify(result)

@app.route("/api/session/<sid>")
@login_required
def api_get_session(sid):
    msgs = get_session_msgs(session["user_id"], sid)
    return jsonify(msgs)

@app.route("/api/new_chat", methods=["POST"])
@login_required
def api_new_chat():
    uid = session["user_id"]
    sid = create_session(uid)
    session["chat_session_id"] = sid
    return jsonify({"session_id": sid, "ok": True})

@app.route("/api/session/<sid>/delete", methods=["POST"])
@login_required
def api_delete_session(sid):
    uid = session["user_id"]
    f = _sess_dir(uid) / f"{sid}.json"
    if f.exists(): f.unlink()
    idx = [s for s in get_sessions_index(uid) if s["id"] != sid]
    _save_sessions_index(uid, idx)
    return jsonify({"ok": True})

@app.route("/api/train", methods=["POST"])
@login_required
def api_train():
    if session.get("role") not in ("admin", "faculty"):
        return jsonify({"error": "Unauthorized — only faculty and admin can add training data"}), 403
    data = request.get_json()
    q = (data.get("question") or "").strip()
    a = (data.get("answer") or "").strip()
    if not q or not a:
        return jsonify({"error": "Question and answer are required"}), 400
    
    try:
        new_entry = f"\nQ: {q}\nA: {a}\n"
        with open(TEXT_DATASET_FILE, "a", encoding="utf-8") as f:
            f.write(new_entry)
        return jsonify({"success": True})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

# ─── Admin routes ──────────────────────────────────────────────────────────────
@app.route("/admin")
@admin_required
def admin():
    # Gather stats
    all_students = []
    
    try:
        students = users_collection.find({"role": "student"})
        for user in students:
            uid = user["username"]
            h = get_history(uid)
            all_students.append({
                "id": uid,
                "name": user.get("name", uid),
                "batch": user.get("batch", "-"),
                "messages": len(h),
                "last_active": h[-1]["timestamp"][:10] if h else "Never"
            })
    except Exception as e:
        print(f"Error fetching students: {e}")
        
    all_students.sort(key=lambda x: -x["messages"])

    # Gather faculty list
    all_faculties = []
    try:
        faculties = users_collection.find({"role": "faculty"})
        for user in faculties:
            all_faculties.append({
                "username": user["username"],
                "name": user.get("name", user["username"])
            })
    except Exception as e:
        print(f"Error fetching faculties: {e}")

    # PDF list
    pdf_docs = load_all_pdfs()

    total_msgs = sum(s["messages"] for s in all_students)
    active_students = sum(1 for s in all_students if s["messages"] > 0)

    try:
        total_students = users_collection.count_documents({"role": "student"})
    except Exception:
        total_students = 0

    return render_template("admin.html",
                           students=all_students,
                           faculties=all_faculties,
                           pdf_names=list(pdf_docs.keys()),
                           total_msgs=total_msgs,
                           active_students=active_students,
                           total_students=total_students)

@app.route("/admin/add_faculty", methods=["POST"])
@admin_required
def admin_add_faculty():
    data = request.get_json() or {}
    name = data.get("name", "").strip()
    username = data.get("username", "").strip()
    password = data.get("password", "").strip()

    if not name or not username or not password:
        return jsonify({"error": "All fields are required"}), 400

    try:
        if users_collection.find_one({"username": username}):
            return jsonify({"error": "Username/ID already exists"}), 400

        users_collection.insert_one({
            "username": username,
            "password": generate_password_hash(password),
            "role": "faculty",
            "name": name,
            "batch": "N/A"
        })
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"error": f"Database error: {e}"}), 500

@app.route("/admin/delete_faculty/<username>", methods=["POST"])
@admin_required
def admin_delete_faculty(username):
    if username == "faculty":
        return jsonify({"error": "Cannot delete default faculty account"}), 400
    try:
        users_collection.delete_one({"username": username})
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"error": f"Database error: {e}"}), 500

@app.route("/admin/student/<uid>")
@admin_required
def admin_student(uid):
    h = get_history(uid)
    try:
        user = users_collection.find_one({"username": uid})
        if user:
            info = {"name": user.get("name", uid), "batch": user.get("batch", "-")}
        else:
            info = {"name": uid, "batch": "-"}
    except Exception:
        info = {"name": uid, "batch": "-"}
    return render_template("student_history.html", uid=uid, info=info, history=h)

training_jobs = {}
training_jobs_lock = threading.Lock()

def update_job_status(job_id, status, error=None, pairs_count=0):
    with training_jobs_lock:
        if job_id not in training_jobs:
            training_jobs[job_id] = {}
        training_jobs[job_id]["status"] = status
        if error:
            training_jobs[job_id]["error"] = error
        if pairs_count:
            training_jobs[job_id]["pairs_count"] = pairs_count
        training_jobs[job_id]["updated_at"] = datetime.now().isoformat()
    try:
        if "db" in globals() and db is not None:
            db["training_jobs"].update_one(
                {"job_id": job_id},
                {"$set": {
                    "status": status,
                    "error": error,
                    "pairs_count": pairs_count,
                    "updated_at": datetime.now().isoformat()
                }},
                upsert=True
            )
    except Exception as ex:
        print(f"Failed to update job in Mongo: {ex}")

def background_train_pdf(job_id, filename, file_path):
    update_job_status(job_id, "extracting_text")
    try:
        text = extract_pdf_text_simple(str(file_path))
        if not text or not text.strip() or text.startswith("[Error"):
            update_job_status(job_id, "failed", error="Failed to extract text or PDF was empty.")
            return

        cache_file = DATA_DIR / (Path(filename).stem + ".txt")
        cache_file.write_bytes(text.encode("utf-8", errors="replace"))

        if len(text.strip()) < 100:
            update_job_status(job_id, "failed", error="Extracted text is too short to generate QA pairs.")
            return

        update_job_status(job_id, "ai_training")

        prompt = f"""You are a professional university course syllabus and academic document analyzer.
Analyze the following text extracted from the document "{filename}":
---
{text[:100000]}
---

Generate 15 to 20 detailed, key academic questions a student or faculty member might ask about this specific document, along with precise, complete answers directly based on the content of the document.

You MUST format your output strictly as Q&A pairs in the following format:
Q: [Question]
A: [Answer]

Rules:
- Do NOT add any preamble, intro, numbering, or concluding text.
- Do NOT use blank lines between Q: and A: of the same pair.
- Leave exactly one blank line between different Q&A pairs.
- Make the questions natural, direct, and specifically about this document.
- The answers must be fully factual and accurate to the document. Do not invent details.
"""

        contents = [{"role": "user", "parts": [{"text": prompt}]}]
        resp = requests.post(
            f"{GEMINI_API_URL}?key={GOOGLE_API_KEY}",
            headers={"content-type": "application/json"},
            json={
                "contents": contents,
                "generationConfig": {"maxOutputTokens": 3000}
            },
            timeout=120
        )

        if resp.status_code != 200:
            update_job_status(job_id, "failed", error=f"Gemini API returned error code {resp.status_code}: {resp.text[:200]}")
            return

        response_text = resp.json()["candidates"][0]["content"]["parts"][0]["text"]

        pairs = re.findall(r"Q:\s*(.+?)\nA:\s*(.+?)(?=\nQ:|\Z)", response_text, re.DOTALL)
        if not pairs:
            pairs = re.findall(r"(?i)Q:\s*(.+?)\n(?i)A:\s*(.+?)(?=\n(?i)Q:|\Z)", response_text, re.DOTALL)

        if not pairs:
            update_job_status(job_id, "failed", error="Gemini API did not return text in the expected Q: and A: format.")
            return

        formatted_qa = ""
        for q, a in pairs:
            formatted_qa += f"\nQ: {q.strip()}\nA: {a.strip()}\n"

        with open(TEXT_DATASET_FILE, "a", encoding="utf-8") as f:
            f.write(formatted_qa)

        update_job_status(job_id, "completed", pairs_count=len(pairs))

    except Exception as e:
        update_job_status(job_id, "failed", error=str(e))

@app.route("/admin/upload_pdf", methods=["POST"])
@admin_required
def upload_pdf():
    file = request.files.get("pdf_file")
    if not file or not file.filename.endswith(".pdf"):
        return jsonify({"error": "Please upload a valid PDF file"}), 400

    save_path = UPLOAD_DIR / file.filename
    file.save(str(save_path))

    # Clear cache so it gets re-extracted
    cache = DATA_DIR / (Path(file.filename).stem + ".txt")
    if cache.exists():
        cache.unlink()

    # Generate job ID and start training background task
    job_id = str(uuid.uuid4())
    update_job_status(job_id, "pending")

    thread = threading.Thread(target=background_train_pdf, args=(job_id, file.filename, save_path))
    thread.daemon = True
    thread.start()

    return jsonify({"ok": True, "filename": file.filename, "job_id": job_id})

@app.route("/admin/training_status/<job_id>")
@admin_required
def training_status(job_id):
    job = None
    with training_jobs_lock:
        if job_id in training_jobs:
            job = training_jobs[job_id].copy()
    
    if not job:
        try:
            if "db" in globals() and db is not None:
                db_job = db["training_jobs"].find_one({"job_id": job_id})
                if db_job:
                    job = {
                        "status": db_job.get("status"),
                        "error": db_job.get("error"),
                        "pairs_count": db_job.get("pairs_count", 0),
                        "updated_at": db_job.get("updated_at")
                    }
        except Exception as e:
            print(f"Failed to check Mongo training status: {e}")
            
    if not job:
        return jsonify({"error": "Job not found"}), 404
        
    return jsonify(job)

@app.route("/admin/delete_pdf/<filename>", methods=["POST"])
@admin_required
def delete_pdf(filename):
    # Only allow deleting from uploads/ (not pre-loaded pdfs/)
    target = UPLOAD_DIR / filename
    if target.exists():
        target.unlink()
    cache = DATA_DIR / (Path(filename).stem + ".txt")
    if cache.exists():
        cache.unlink()
    return jsonify({"ok": True})

@app.route("/admin/pdfs_status")
@admin_required
def pdfs_status():
    docs = load_all_pdfs()
    info = {}
    for fname, text in docs.items():
        info[fname] = {
            "chars": len(text),
            "words": len(text.split()),
            "source": "pre-loaded" if (PDF_DIR / fname).exists() else "uploaded"
        }
    return jsonify(info)

@app.route("/admin/save_text_dataset", methods=["POST"])
@admin_required
def save_text_dataset_route():
    text = request.get_json().get("text", "")
    save_text_dataset(text)
    return jsonify({"ok": True, "chars": len(text)})

@app.route("/admin/get_text_dataset")
@admin_required
def get_text_dataset_route():
    return jsonify({"text": load_text_dataset()})

if __name__ == "__main__":
    print("\n" + "="*55)
    print("  KU BOT - Kishkinda University AI Assistant")
    print("  Powered by Gemini AI · Claude-style Intelligence")
    print("="*55)
    if not GOOGLE_API_KEY:
        print("  [!] GOOGLE_API_KEY not set!")
    else:
        print("  [OK] Gemini API key loaded")
    docs = load_all_pdfs()
    print(f"  [OK] PDFs loaded: {len(docs)} document(s)")
    for name in docs:
        print(f"       - {name}")
    print("="*55)
    print("  URL  : http://localhost:5000")
    print("  Admin: admin / KU_MCA@2025")
    print("="*55 + "\n")
    app.run(debug=False, host="0.0.0.0", port=5000)

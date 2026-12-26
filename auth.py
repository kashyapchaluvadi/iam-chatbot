"""auth.py - passwordless login: enter email, get a one-time code (SQLite, no extra packages)."""
import hashlib
import hmac
import os
import re
import secrets
import smtplib
import sqlite3
import time
from contextlib import contextmanager
from email.message import EmailMessage

from dotenv import load_dotenv

load_dotenv()

DB_PATH = "users.db"
SMTP_USER = (os.getenv("SMTP_USER") or "").strip()
SMTP_PASSWORD = (os.getenv("SMTP_APP_PASSWORD") or "").replace(" ", "")
ADMIN_EMAIL = (os.getenv("ADMIN_EMAIL") or "").strip().lower()

# OPTIONAL: if ALLOWED_EMAILS is empty, ANY email address may log in.
# If you fill it in (comma-separated), only those emails can log in.
ALLOWED = {
    e.strip().lower()
    for e in (os.getenv("ALLOWED_EMAILS") or "").split(",")
    if e.strip()
}
if ALLOWED and ADMIN_EMAIL:
    ALLOWED.add(ADMIN_EMAIL)

MAX_OTPS_PER_DAY = int(os.getenv("MAX_OTPS_PER_DAY") or 200)  # protects the sender Gmail
OTP_TTL = 300          # code valid for 5 minutes
MAX_OTP_TRIES = 5      # wrong attempts per code
RESEND_WAIT = 60       # seconds between codes for the same email
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
REQUIRED_DOMAIN = "@gmail.com"  # only Gmail addresses may log in


@contextmanager
def db():
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db():
    with db() as c:
        c.executescript(
            """
            CREATE TABLE IF NOT EXISTS otps(
                email TEXT PRIMARY KEY,
                code_hash TEXT,
                expires REAL,
                tries INTEGER DEFAULT 0,
                last_sent REAL
            );
            CREATE TABLE IF NOT EXISTS events(
                id INTEGER PRIMARY KEY,
                ts REAL,
                username TEXT,
                email TEXT,
                kind TEXT,
                detail TEXT
            );
            """
        )


def log_event(kind, username="", email="", detail=""):
    with db() as c:
        c.execute(
            "INSERT INTO events(ts, username, email, kind, detail) VALUES(?,?,?,?,?)",
            (time.time(), username, email, kind, detail),
        )


def _h(code, email):
    return hashlib.sha256(f"{email}:{code}".encode("utf-8")).hexdigest()


def send_email(to, subject, body, attachment=None):
    if not SMTP_USER or not SMTP_PASSWORD:
        raise RuntimeError("SMTP_USER / SMTP_APP_PASSWORD missing in .env")
    msg = EmailMessage()
    msg["From"] = SMTP_USER
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    if attachment:
        name, data = attachment
        msg.add_attachment(data, maintype="text", subtype="csv", filename=name)
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as server:
        server.login(SMTP_USER, SMTP_PASSWORD)
        server.send_message(msg)


def request_otp(email):
    """Send a one-time code to the email address. Returns (ok, message)."""
    email = (email or "").strip().lower()
    if len(email) > 254 or not EMAIL_RE.match(email):
        return False, "Please enter a valid email address."
    if not email.endswith(REQUIRED_DOMAIN):
        return False, "Kindly enter only an email address that ends with @gmail.com."
    if ALLOWED and email not in ALLOWED:
        return False, "This email is not approved. Please contact the administrator."

    now = time.time()
    with db() as c:
        sent_today = c.execute(
            "SELECT COUNT(*) FROM events WHERE kind='otp_sent' AND ts >= ?",
            (now - 86400,),
        ).fetchone()[0]
        if sent_today >= MAX_OTPS_PER_DAY:
            return False, "The daily limit for verification codes was reached. Please try again tomorrow."
        row = c.execute("SELECT last_sent FROM otps WHERE email=?", (email,)).fetchone()
        if row and now - row["last_sent"] < RESEND_WAIT:
            return False, "Please wait a minute before asking for another code."
        code = f"{secrets.randbelow(10**6):06d}"
        c.execute(
            "INSERT OR REPLACE INTO otps(email, code_hash, expires, tries, last_sent) "
            "VALUES(?,?,?,?,?)",
            (email, _h(code, email), now + OTP_TTL, 0, now),
        )
    try:
        send_email(
            email,
            "Your IAM Assistant login code",
            f"Your login code is: {code}\n\n"
            "It is valid for 5 minutes. If you did not request it, ignore this email.",
        )
    except Exception as e:
        with db() as c:
            c.execute("DELETE FROM otps WHERE email=?", (email,))
        return False, f"Could not send the email ({type(e).__name__}). Check the email settings."
    log_event("otp_sent", email=email)
    return True, "A 6-digit code was sent to your email."


def verify_login(email, code):
    """Check the code. Returns (user_dict_or_None, message)."""
    email = (email or "").strip().lower()
    code = (code or "").strip()
    now = time.time()
    kind, detail, user = None, "", None
    with db() as c:
        row = c.execute("SELECT * FROM otps WHERE email=?", (email,)).fetchone()
        if not row:
            msg = "Please request a code first."
        elif now > row["expires"]:
            c.execute("DELETE FROM otps WHERE email=?", (email,))
            msg, kind, detail = "The code expired. Please request a new one.", "login_failed", "expired code"
        elif row["tries"] >= MAX_OTP_TRIES:
            msg, kind, detail = "Too many wrong attempts. Please request a new code.", "login_blocked", "too many tries"
        elif not hmac.compare_digest(row["code_hash"], _h(code, email)):
            c.execute("UPDATE otps SET tries = tries + 1 WHERE email=?", (email,))
            msg, kind, detail = "Wrong code. Please try again.", "login_failed", "wrong code"
        else:
            c.execute("DELETE FROM otps WHERE email=?", (email,))
            user = {"username": email, "email": email, "is_admin": email == ADMIN_EMAIL}
            msg, kind = "OK", "login"
    if kind:
        log_event(kind, username=email, email=email, detail=detail)
    return user, msg

"""BytLearn cloud API — PostgreSQL-backed FastAPI service for Render + Vercel."""

from collections import Counter, defaultdict
from datetime import datetime, timedelta
from email.message import EmailMessage
from pathlib import Path
import hashlib
import html
import json
import math
import os
import random
import re
import secrets
import smtplib
import ssl
import threading
import time

import bcrypt
import httpx
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import Column, Float, Integer, String, Text, func, text
from sqlalchemy.orm import Session

import models
from database import Base, IS_POSTGRES, STATE, engine, get_db
from student_stats import get_student_statistics

BASE_DIR = Path(__file__).resolve().parent

# ---------------------------------------------------------------------------
# Fast in-memory caches (keeps immutable NCERT study content instant on Render)
# ---------------------------------------------------------------------------
_CACHE_LOCK = threading.Lock()
_CLASSES_CACHE: list[dict] | None = None
_SUBJECTS_CACHE: list[dict] | None = None
_CHAPTERS_CACHE: list[dict] | None = None
_CHAPTER_BY_ID: dict[int, dict] = {}
_SUMMARIES_CACHE: dict[int, list[dict]] = {}
_FLASHCARDS_CACHE: dict[int, list[dict]] = {}
_CHUNKS_CACHE: dict[int, list[dict]] = {}
# Short-lived session cache (token_hash -> (uid, session_expires, cache_until))
_SESSION_CACHE: dict[str, tuple[int, float, float]] = {}
# In-memory rate limits (bucket -> (window_start, hits))
_RATE_MEM: dict[str, tuple[float, int]] = {}
# Keep-alive HTTP client for Groq & webhook calls (avoids repeated TLS handshakes)
_HTTP = httpx.Client(
    timeout=25.0,
    follow_redirects=True,
    limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
)


# ---------------------------------------------------------------------------
# Additional lightweight app tables stored inside the SAME PostgreSQL database
# ---------------------------------------------------------------------------
class AuthChallenge(Base):
    __tablename__ = "auth_challenges"

    email = Column(String(255), primary_key=True)
    purpose = Column(String(32), primary_key=True)
    secret = Column(String(128), nullable=False)
    expires = Column(Float, nullable=False)
    attempts = Column(Integer, nullable=False, default=0)
    name = Column(String(100), nullable=True)
    password_hash = Column(String(255), nullable=True)


class AuthSession(Base):
    __tablename__ = "auth_sessions"

    token = Column(String(128), primary_key=True)
    uid = Column(Integer, nullable=False, index=True)
    expires = Column(Float, nullable=False)


class RateLimit(Base):
    __tablename__ = "rate_limits"

    bucket = Column(String(255), primary_key=True)
    start = Column(Float, nullable=False)
    hits = Column(Integer, nullable=False, default=0)


class QuizPaper(Base):
    __tablename__ = "quiz_papers"

    ticket = Column(String(128), primary_key=True)
    uid = Column(Integer, nullable=False, index=True)
    expires = Column(Float, nullable=False)
    created_at = Column(Float, nullable=False, index=True)
    items = Column(Text, nullable=False)
    answers = Column(Text, nullable=True)


# Create only the app-state tables if they do not exist yet (existing tables stay untouched).
Base.metadata.create_all(
    bind=engine,
    tables=[
        AuthChallenge.__table__,
        AuthSession.__table__,
        RateLimit.__table__,
        QuizPaper.__table__,
    ],
)


# ---------------------------------------------------------------------------
# App & Middleware
# ---------------------------------------------------------------------------
app = FastAPI(title="BytLearn API", docs_url=None, redoc_url=None, openapi_url=None)

_extra_origins = [
    o.strip()
    for o in os.getenv("ALLOWED_ORIGINS", "").split(",")
    if o.strip()
]
ALLOWED_ORIGINS = [
    "https://bytelearn-frontend.vercel.app",
    "http://127.0.0.1:8730",
    "http://localhost:8730",
    *_extra_origins,
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["Cache-Control"] = "no-store"
    return response


# ---------------------------------------------------------------------------
# Health & Root
# ---------------------------------------------------------------------------
@app.api_route("/", methods=["GET", "HEAD"])
def root():
    return {"status": "ok", "service": "BytLearn API"}


@app.get("/health")
def health(db: Session = Depends(get_db)):
    try:
        chapters_count, students_count = db.execute(
            text(
                "SELECT "
                "(SELECT COUNT(*) FROM chapters), "
                "(SELECT COUNT(*) FROM students)"
            )
        ).fetchone()
        return {
            "status": "ok",
            "database": "postgresql" if IS_POSTGRES else "sqlite",
            "chapters": chapters_count,
            "students": students_count,
            "mail_configured": _mail_mode() in ("brevo", "resend", "webhook", "smtp", "local"),
            "mail_provider": _mail_mode(),
            "groq_configured": bool(os.getenv("GROQ_API_KEY", "").strip()),
        }
    except Exception as exc:
        return JSONResponse(
            {"status": "error", "detail": type(exc).__name__},
            status_code=503,
        )


# ---------------------------------------------------------------------------
# Security, Cookies, Rate Limiting & Email helpers
# ---------------------------------------------------------------------------
def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _is_secure_request(request: Request) -> bool:
    proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    return proto == "https" or request.url.scheme == "https" or bool(os.getenv("RENDER"))


def _set_cookie(response: Response, request: Request, key: str, value: str, max_age: int):
    response.set_cookie(
        key=key,
        value=value,
        httponly=True,
        samesite="lax",
        secure=_is_secure_request(request),
        path="/",
        max_age=max_age,
    )


def _clear_cookie(response: Response, request: Request, key: str):
    response.delete_cookie(
        key=key,
        httponly=True,
        samesite="lax",
        secure=_is_secure_request(request),
        path="/",
    )


def _rate_limit(db: Session, bucket: str, max_hits: int, period_seconds: int):
    now = time.time()
    with _CACHE_LOCK:
        entry = _RATE_MEM.get(bucket)
        if not entry or entry[0] <= now - period_seconds:
            _RATE_MEM[bucket] = (now, 1)
            return
        start, hits = entry
        hits += 1
        _RATE_MEM[bucket] = (start, hits)
    if hits > max_hits:
        raise HTTPException(status_code=429, detail="Too many requests. Try again later.")


def _validate_and_hash_password(raw: str) -> str:
    encoded = raw.encode("utf-8")
    if not (
        8 <= len(encoded) <= 72
        and any(c.isupper() for c in raw)
        and any(c.islower() for c in raw)
        and any(c.isdigit() for c in raw)
        and any(not c.isalnum() for c in raw)
    ):
        raise HTTPException(
            status_code=400,
            detail="Use 8-72 characters with uppercase, lowercase, a number and a symbol.",
        )
    return bcrypt.hashpw(encoded, bcrypt.gensalt()).decode("utf-8")


def _verify_password(plain: str, stored_hash: str, db: Session, user: models.Student) -> bool:
    if not plain or not stored_hash or len(plain.encode("utf-8")) > 72:
        return False
    if stored_hash.startswith(("$2a$", "$2b$", "$2y$")):
        try:
            return bcrypt.checkpw(plain.encode("utf-8"), stored_hash.encode("utf-8"))
        except ValueError:
            return False
    # Support legacy plaintext rows and auto-upgrade them to bcrypt on successful login.
    if secrets.compare_digest(plain, stored_hash):
        user.password_hash = bcrypt.hashpw(plain.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")
        db.commit()
        return True
    return False


def _mail_mode() -> str:
    explicit = os.getenv("BYTLEARN_MAIL", "").strip().lower()
    if explicit == "local":
        return "local"
    if os.getenv("BREVO_API_KEY", "").strip():
        return "brevo"
    if os.getenv("RESEND_API_KEY", "").strip():
        return "resend"
    if os.getenv("MAIL_WEBHOOK_URL", "").strip():
        return "webhook"
    if explicit == "smtp":
        return "smtp"
    if not explicit and os.getenv("SMTP_USER", "").strip() and os.getenv("SMTP_PASSWORD", "").strip():
        return "smtp"
    return "off"


def _clear_rate_limit(db: Session, bucket: str):
    with _CACHE_LOCK:
        _RATE_MEM.pop(bucket, None)


def _deliver_otp(email: str, code: str, purpose: str):
    mode = _mail_mode()
    subject = "BytLearn verification code"
    body_text = f"Your BytLearn {purpose} code is {code}. It expires in 10 minutes."

    if mode == "local":
        STATE.mkdir(exist_ok=True, parents=True)
        (STATE / "last-otp.txt").write_text(f"{purpose} {email} {code}", encoding="utf-8")
        return

    if mode == "brevo":
        api_key = os.getenv("BREVO_API_KEY", "").strip()
        from_email = (
            os.getenv("BREVO_FROM_EMAIL")
            or os.getenv("MAIL_FROM")
            or os.getenv("SMTP_USER")
            or ""
        ).strip()
        if not from_email:
            raise HTTPException(
                status_code=503,
                detail="Set BREVO_FROM_EMAIL to your verified Brevo sender address.",
            )
        try:
            res = httpx.post(
                "https://api.brevo.com/v3/smtp/email",
                headers={"api-key": api_key, "Content-Type": "application/json"},
                json={
                    "sender": {"name": "BytLearn", "email": from_email},
                    "to": [{"email": email}],
                    "subject": subject,
                    "textContent": body_text,
                },
                timeout=15.0,
            )
            if res.status_code >= 400:
                print(f"[MAIL] Brevo HTTP {res.status_code}: {res.text[:200]}", flush=True)
                raise HTTPException(
                    status_code=503,
                    detail=f"Brevo email failed (HTTP {res.status_code}). Check BREVO_API_KEY and BREVO_FROM_EMAIL.",
                )
            return
        except HTTPException:
            raise
        except Exception as exc:
            print(f"[MAIL] Brevo error: {type(exc).__name__}", flush=True)
            raise HTTPException(status_code=503, detail="Could not send email via Brevo.") from exc

    if mode == "resend":
        api_key = os.getenv("RESEND_API_KEY", "").strip()
        from_email = (
            os.getenv("RESEND_FROM_EMAIL")
            or os.getenv("MAIL_FROM")
            or "onboarding@resend.dev"
        ).strip()
        try:
            res = httpx.post(
                "https://api.resend.com/emails",
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json={"from": from_email, "to": [email], "subject": subject, "text": body_text},
                timeout=15.0,
            )
            if res.status_code >= 400:
                print(f"[MAIL] Resend HTTP {res.status_code}: {res.text[:200]}", flush=True)
                raise HTTPException(
                    status_code=503,
                    detail=f"Resend email failed (HTTP {res.status_code}). Check RESEND_API_KEY and sender domain.",
                )
            return
        except HTTPException:
            raise
        except Exception as exc:
            print(f"[MAIL] Resend error: {type(exc).__name__}", flush=True)
            raise HTTPException(status_code=503, detail="Could not send email via Resend.") from exc

    if mode == "webhook":
        webhook_url = os.getenv("MAIL_WEBHOOK_URL", "").strip()
        payload = {"to": email, "subject": subject, "text": body_text, "purpose": purpose}
        secret = os.getenv("MAIL_WEBHOOK_SECRET", "").strip()
        if secret:
            payload["secret"] = secret
        try:
            res = _HTTP.post(webhook_url, json=payload, timeout=15.0)
            body = res.text.strip().lower()
            if res.status_code >= 400 or body != "ok":
                print(f"[MAIL] Webhook HTTP {res.status_code}: {body[:120]}", flush=True)
                raise HTTPException(
                    status_code=503,
                    detail=f"Email webhook rejected request (HTTP {res.status_code}, {body[:40] or 'empty'}).",
                )
            return
        except HTTPException:
            raise
        except Exception as exc:
            print(f"[MAIL] Webhook error: {type(exc).__name__}", flush=True)
            raise HTTPException(status_code=503, detail="Could not send email via webhook.") from exc

    if mode != "smtp":
        raise HTTPException(
            status_code=503,
            detail="Email delivery is not configured. Set BREVO_API_KEY, RESEND_API_KEY, or MAIL_WEBHOOK_URL on Render.",
        )

    smtp_host = os.getenv("SMTP_HOST", "smtp.gmail.com").strip() or "smtp.gmail.com"
    smtp_port = int(os.getenv("SMTP_PORT", "587").strip() or "587")
    smtp_user = os.getenv("SMTP_USER", "").strip()
    smtp_password = os.getenv("SMTP_PASSWORD", "").strip()
    if not smtp_user or not smtp_password:
        raise HTTPException(
            status_code=503,
            detail="Email delivery is not configured. Set SMTP_USER and SMTP_PASSWORD.",
        )
    if smtp_host.lower() == "smtp.gmail.com":
        smtp_password = smtp_password.replace(" ", "")
    try:
        msg = EmailMessage()
        msg["From"] = smtp_user
        msg["To"] = email
        msg["Subject"] = subject
        msg.set_content(body_text)
        with smtplib.SMTP(smtp_host, smtp_port, timeout=10) as smtp:
            smtp.starttls(context=ssl.create_default_context())
            smtp.login(smtp_user, smtp_password)
            smtp.send_message(msg)
    except Exception as exc:
        print(f"[MAIL] SMTP failed ({smtp_host}:{smtp_port}): {type(exc).__name__}: {exc}", flush=True)
        hint = (
            " Render Free blocks outbound SMTP ports (25/465/587) — switch to BREVO_API_KEY or MAIL_WEBHOOK_URL (HTTPS)."
            if os.getenv("RENDER")
            else ""
        )
        raise HTTPException(
            status_code=503,
            detail=f"Could not send verification email ({type(exc).__name__}).{hint}",
        ) from exc


def _issue_challenge(
    db: Session,
    email: str,
    purpose: str,
    name: str | None = None,
    pw_hash: str | None = None,
):
    code = f"{secrets.randbelow(1000000):06d}"
    existing = db.query(AuthChallenge).filter_by(email=email, purpose=purpose).first()
    if existing:
        existing.secret = _digest(code)
        existing.expires = time.time() + 600
        existing.attempts = 0
        existing.name = name
        existing.password_hash = pw_hash
    else:
        db.add(
            AuthChallenge(
                email=email,
                purpose=purpose,
                secret=_digest(code),
                expires=time.time() + 600,
                attempts=0,
                name=name,
                password_hash=pw_hash,
            )
        )
    db.commit()
    _deliver_otp(email, code, purpose)
    return {"message": "Check your inbox."}


def _consume_challenge(db: Session, email: str, purpose: str, secret: str) -> AuthChallenge:
    row = db.query(AuthChallenge).filter_by(email=email, purpose=purpose).first()
    if (
        not row
        or row.expires <= time.time()
        or row.attempts >= 5
        or not secrets.compare_digest(row.secret, _digest(secret))
    ):
        if row:
            row.attempts += 1
            db.commit()
        raise HTTPException(status_code=400, detail="Invalid or expired code.")
    db.delete(row)
    db.commit()
    return row


def _public_student(user: models.Student) -> dict:
    return {
        "student_id": user.student_id,
        "email": user.email,
        "name": user.name,
        "profile_picture": user.profile_picture,
        "class_id": user.class_id,
    }


def current_uid(request: Request, db: Session = Depends(get_db)) -> int:
    raw_token = request.cookies.get("session", "")
    if not raw_token:
        raise HTTPException(status_code=401, detail="Please sign in again.")
    token_hash = _digest(raw_token)
    now = time.time()
    cached = _SESSION_CACHE.get(token_hash)
    if cached and cached[2] > now and cached[1] > now:
        return cached[0]
    row = (
        db.query(AuthSession)
        .filter(AuthSession.token == token_hash, AuthSession.expires > now)
        .first()
    )
    if not row:
        _SESSION_CACHE.pop(token_hash, None)
        raise HTTPException(status_code=401, detail="Please sign in again.")
    _SESSION_CACHE[token_hash] = (row.uid, row.expires, now + 60.0)
    return row.uid


# ---------------------------------------------------------------------------
# Request schemas
# ---------------------------------------------------------------------------
class EmailIn(BaseModel):
    email: EmailStr

    def address(self) -> str:
        return self.email.strip().lower()


class SignupIn(EmailIn):
    name: str = Field(min_length=1, max_length=35, pattern=r"^[^<>\x00-\x1f]+$")
    password_hash: str
    class_id: int | None = None


class LoginIn(EmailIn):
    password: str


class CodeIn(EmailIn):
    otp: str = Field(pattern=r"^\d{6}$")


class ResetIn(EmailIn):
    new_password: str


class ProfileIn(BaseModel):
    name: str = Field(min_length=1, max_length=35, pattern=r"^[^<>\x00-\x1f]+$")
    profile_picture: str | None = Field(
        None,
        max_length=2000000,
        pattern=r"^data:image/(jpeg|png|webp|gif);base64,[a-zA-Z0-9+/=]+$",
    )


class DoubtIn(BaseModel):
    chapter_id: int
    question: str = Field(min_length=2, max_length=600)
    section: str | None = None
    user_id: int | None = None


class QuizIn(BaseModel):
    chapter_id: int | None = None
    chapter_ids: list[int] = Field(default_factory=list, max_length=100)
    num_questions: int = Field(10, ge=1, le=90)
    class_type: str | None = None
    section: str | None = None
    topic: str | None = Field(None, max_length=200)


class ResultIn(BaseModel):
    ticket: str
    student_id: int
    user_answers: list[int | None]
    total_time_seconds: float = Field(ge=0, le=14400)


# ---------------------------------------------------------------------------
# Authentication & Profile Routes
# ---------------------------------------------------------------------------
@app.post("/register")
def register(data: SignupIn, db: Session = Depends(get_db)):
    email = data.address()
    if len(email) > 40:
        raise HTTPException(status_code=400, detail="Email must be 40 characters or fewer.")
    name = data.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Name is required.")
    existing = (
        db.query(models.Student)
        .filter(func.lower(models.Student.email) == email)
        .first()
    )
    if existing:
        raise HTTPException(status_code=409, detail="Already registered. Use Login or Forgot Password.")
    pw_hash = _validate_and_hash_password(data.password_hash)
    bucket = "register:" + email
    _rate_limit(db, bucket, 1, 45)
    try:
        return _issue_challenge(db, email, "register", name=name, pw_hash=pw_hash)
    except HTTPException:
        _clear_rate_limit(db, bucket)
        raise


@app.post("/send_otp")
def resend_otp(data: EmailIn, db: Session = Depends(get_db)):
    email = data.address()
    _rate_limit(db, "register:" + email, 1, 45)
    row = db.query(AuthChallenge).filter_by(email=email, purpose="register").first()
    if not row:
        raise HTTPException(status_code=400, detail="Register first.")
    return _issue_challenge(db, email, "register", name=row.name, pw_hash=row.password_hash)


@app.post("/verify_otp")
def verify_otp(data: CodeIn, db: Session = Depends(get_db)):
    email = data.address()
    row = _consume_challenge(db, email, "register", data.otp)
    existing = (
        db.query(models.Student)
        .filter(func.lower(models.Student.email) == email)
        .first()
    )
    if existing:
        raise HTTPException(status_code=409, detail="Already registered.")
    student = models.Student(
        name=row.name or "Student",
        email=row.email,
        password_hash=row.password_hash or "",
        is_verified=1,
        otp_attempts=0,
    )
    db.add(student)
    db.commit()
    return {"message": "Verified"}


@app.post("/forgot_password")
def forgot_password(data: EmailIn, db: Session = Depends(get_db)):
    email = data.address()
    bucket = "forgot:" + email
    _rate_limit(db, bucket, 1, 45)
    user = (
        db.query(models.Student)
        .filter(func.lower(models.Student.email) == email)
        .first()
    )
    if user:
        try:
            _issue_challenge(db, email, "reset")
        except HTTPException:
            _clear_rate_limit(db, bucket)
            raise
    return {"message": "If registered, check your email."}


@app.post("/verify_reset_otp")
def verify_reset_otp(
    data: CodeIn, request: Request, response: Response, db: Session = Depends(get_db)
):
    email = data.address()
    _consume_challenge(db, email, "reset", data.otp)
    token = secrets.token_urlsafe(32)
    existing = db.query(AuthChallenge).filter_by(email=email, purpose="grant").first()
    if existing:
        existing.secret = _digest(token)
        existing.expires = time.time() + 300
        existing.attempts = 0
    else:
        db.add(
            AuthChallenge(
                email=email,
                purpose="grant",
                secret=_digest(token),
                expires=time.time() + 300,
                attempts=0,
            )
        )
    db.commit()
    _set_cookie(response, request, "reset", token, 300)
    return {"message": "Verified"}


@app.post("/reset_password")
def reset_password(
    data: ResetIn, request: Request, response: Response, db: Session = Depends(get_db)
):
    email = data.address()
    grant = request.cookies.get("reset", "")
    if not grant:
        raise HTTPException(status_code=400, detail="Verify the reset code first.")
    _consume_challenge(db, email, "grant", grant)
    new_hash = _validate_and_hash_password(data.new_password)
    user = (
        db.query(models.Student)
        .filter(func.lower(models.Student.email) == email)
        .first()
    )
    if not user:
        raise HTTPException(status_code=404, detail="Account not found.")
    user.password_hash = new_hash
    db.query(AuthSession).filter_by(uid=user.student_id).delete()
    db.commit()
    with _CACHE_LOCK:
        for tok in [k for k, v in _SESSION_CACHE.items() if v[0] == user.student_id]:
            _SESSION_CACHE.pop(tok, None)
    _clear_cookie(response, request, "reset")
    return {"message": "Password changed"}


@app.post("/login")
def login(
    data: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)
):
    email = data.address()
    _rate_limit(db, "login:" + email, 10, 300)
    user = (
        db.query(models.Student)
        .filter(func.lower(models.Student.email) == email)
        .first()
    )
    if not user or not user.is_verified or not _verify_password(
        data.password, user.password_hash or "", db, user
    ):
        raise HTTPException(status_code=401, detail="Invalid email or password.")
    token = secrets.token_urlsafe(32)
    token_hash = _digest(token)
    now = time.time()
    expires = now + 86400
    db.query(AuthSession).filter(AuthSession.expires <= now).delete()
    db.add(AuthSession(token=token_hash, uid=user.student_id, expires=expires))
    db.commit()
    _SESSION_CACHE[token_hash] = (user.student_id, expires, now + 60.0)
    _set_cookie(response, request, "session", token, 86400)
    return _public_student(user)


@app.post("/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    raw_token = request.cookies.get("session", "")
    if raw_token:
        token_hash = _digest(raw_token)
        _SESSION_CACHE.pop(token_hash, None)
        db.query(AuthSession).filter_by(token=token_hash).delete()
        db.commit()
    _clear_cookie(response, request, "session")
    return {"message": "Signed out"}


@app.get("/students")
def get_me(uid: int = Depends(current_uid), db: Session = Depends(get_db)):
    user = db.query(models.Student).filter_by(student_id=uid).first()
    if not user:
        raise HTTPException(status_code=401, detail="Please sign in again.")
    return [_public_student(user)]


@app.put("/students/{student_id}")
def update_profile(
    student_id: int,
    data: ProfileIn,
    uid: int = Depends(current_uid),
    db: Session = Depends(get_db),
):
    if uid != student_id:
        raise HTTPException(status_code=403, detail="Account mismatch.")
    name = data.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Name is required.")
    user = db.query(models.Student).filter_by(student_id=uid).first()
    if not user:
        raise HTTPException(status_code=404, detail="Account not found.")
    user.name = name
    if data.profile_picture is not None:
        user.profile_picture = data.profile_picture
    db.commit()
    return _public_student(user)


@app.get("/students/{student_id}/statistics")
def student_statistics(
    student_id: int,
    uid: int = Depends(current_uid),
    db: Session = Depends(get_db),
):
    if uid != student_id:
        raise HTTPException(status_code=403, detail="Account mismatch.")
    return get_student_statistics(uid, db)


# ---------------------------------------------------------------------------
# Committed revision guides (all 79 chapters — zero PDF dependency)
# ---------------------------------------------------------------------------
_GUIDE_CACHE: dict[int, str] | None = None
_SPECIAL_GUIDES: dict[str, str] | None = None


def _load_guides() -> tuple[dict[int, str], dict[str, str]]:
    global _GUIDE_CACHE, _SPECIAL_GUIDES
    if _GUIDE_CACHE is not None and _SPECIAL_GUIDES is not None:
        return _GUIDE_CACHE, _SPECIAL_GUIDES

    guides: dict[int, str] = {}
    specials: dict[str, str] = {}
    try:
        topics_lines = (BASE_DIR / "topics.txt").read_text(encoding="utf-8").splitlines()
        teaching_map: dict[int, list[str]] = {}
        for line in (BASE_DIR / "teaching.txt").read_text(encoding="utf-8").splitlines():
            parts = line.split("|")
            if len(parts) >= 5 and parts[0].isdigit():
                teaching_map[int(parts[0])] = parts[1:]

        for idx, line in enumerate(
            (BASE_DIR / "revision.txt").read_text(encoding="utf-8").splitlines()
        ):
            parts = line.split("|")
            if len(parts) < 5 or not parts[0].isdigit():
                continue
            cid = int(parts[0])
            points = parts[1:]
            headings = topics_lines[idx].split("|") if idx < len(topics_lines) else []
            sections = []
            for i, point in enumerate(points):
                head = headings[i] if i < len(headings) else f"Key Concept {i + 1}"
                sections.append(f"### {head}\n\n{point.strip()}")
            qa = teaching_map.get(cid, [])
            if len(qa) >= 4:
                sections.append(
                    f"### Concept Check\n\n**{qa[0].strip()}**\n\n{qa[1].strip()}"
                )
                sections.append(
                    f"### Check your understanding\n\n**{qa[2].strip()}**\n\n{qa[3].strip()}"
                )
            guides[cid] = "\n\n".join(sections)

        for fname, title in (("plant.md", "plant kingdom"), ("solutions.md", "solutions")):
            fpath = BASE_DIR / fname
            if fpath.is_file():
                specials[title] = fpath.read_text(encoding="utf-8").strip()
    except OSError:
        pass

    _GUIDE_CACHE = guides
    _SPECIAL_GUIDES = specials
    return guides, specials


def _clean_notes(text_value: str) -> str:
    cleaned = text_value.split("### Find it in NCERT")[0]
    cleaned = re.sub(
        r"(?i)[ \t]*\(?[ \t]*(?:\\?\[|\\\()?[ \t]*\*{0,2}\bpp?\.\s*\d+(?:\s*[-‐‑–—,]\s*\d+)*\*{0,2}[ \t]*(?:\\?\]|\\\))?[ \t]*\)?",
        "",
        cleaned,
    )
    return re.sub(r"[ \t]+\.", ".", cleaned).strip()


# ---------------------------------------------------------------------------
# Textbook Retrieval & Groq AI helpers (uses PostgreSQL ncert + bytelearn_documents)
# ---------------------------------------------------------------------------
STOP_WORDS = frozenset(
    """
    a an the and or but if then else for of to in on at by with from as is are was were
    be been being do does did have has had can could may might must shall should will would
    this that these those it its they them their we us our you your he him his she her
    what which who whom whose where when why how about into over after before under between
    very more most some any such only own same so than too just also not no nor out up down
    explain define describe tell give write state list name mention find ncert chapter
    """.split()
)


def _tokenize(value: str) -> list[str]:
    return [
        tok
        for tok in re.findall(r"[a-z0-9]+", value.lower())
        if len(tok) > 2 and tok not in STOP_WORDS
    ]


def _split_sentences(block: str) -> list[str]:
    raw = re.sub(r"\s+", " ", block or "").strip()
    if not raw:
        return []
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9])", raw)
    return [
        p.strip()
        for p in parts
        if 35 <= len(p.strip()) <= 360 and not p.strip().endswith("?")
    ]


def _ensure_curriculum_cache(db: Session):
    global _CLASSES_CACHE, _SUBJECTS_CACHE, _CHAPTERS_CACHE, _CHAPTER_BY_ID
    if (
        _CLASSES_CACHE is not None
        and _SUBJECTS_CACHE is not None
        and _CHAPTERS_CACHE is not None
    ):
        return
    with _CACHE_LOCK:
        if _CHAPTERS_CACHE is None:
            rows = (
                db.query(
                    models.Chapter.chapter_id,
                    models.Chapter.chapter_name,
                    models.Chapter.subject_id,
                    models.Chapter.chapter_number,
                    models.Subject.subject_name,
                    models.Subject.class_id,
                    models.Class.class_name,
                )
                .join(models.Subject, models.Chapter.subject_id == models.Subject.subject_id)
                .join(models.Class, models.Subject.class_id == models.Class.class_id)
                .order_by(models.Chapter.chapter_id)
                .all()
            )
            _CHAPTERS_CACHE = [
                {
                    "chapter_id": r[0],
                    "chapter_name": r[1],
                    "subject_id": r[2],
                    "chapter_number": r[3],
                    "subject_name": r[4],
                    "class_id": r[5],
                    "class_name": r[6],
                }
                for r in rows
            ]
            _CHAPTER_BY_ID = {c["chapter_id"]: c for c in _CHAPTERS_CACHE}
        if _CLASSES_CACHE is None:
            c_rows = db.query(models.Class).order_by(models.Class.class_id).all()
            _CLASSES_CACHE = [
                {"class_id": r.class_id, "class_name": r.class_name} for r in c_rows
            ]
        if _SUBJECTS_CACHE is None:
            s_rows = db.query(models.Subject).order_by(models.Subject.subject_id).all()
            _SUBJECTS_CACHE = [
                {
                    "subject_id": r.subject_id,
                    "subject_name": r.subject_name,
                    "class_id": r.class_id,
                }
                for r in s_rows
            ]


def _chapter_meta(db: Session, chapter_id: int) -> dict | None:
    _ensure_curriculum_cache(db)
    return _CHAPTER_BY_ID.get(chapter_id)


def _fetch_chapter_chunks(db: Session, chapter_id: int) -> list[dict]:
    cached = _CHUNKS_CACHE.get(chapter_id)
    if cached is not None:
        return cached
    chunks: list[dict] = []
    # Prefer rich metadata chunks from bytelearn_documents when present
    if IS_POSTGRES:
        doc_rows = db.execute(
            text(
                "SELECT content, metadata, chapter_id, chapter_name "
                "FROM bytelearn_documents WHERE chapter_id = :cid LIMIT 120"
            ),
            {"cid": chapter_id},
        ).fetchall()
        for content, meta, cid, cname in doc_rows:
            if not content:
                continue
            page = 1
            if isinstance(meta, dict):
                page = meta.get("page_start") or meta.get("page") or 1
            elif isinstance(meta, str):
                try:
                    m = json.loads(meta)
                    page = m.get("page_start") or m.get("page") or 1
                except ValueError:
                    page = 1
            chunks.append(
                {
                    "cid": cid,
                    "chapter": cname or "",
                    "page": int(page) if str(page).isdigit() else 1,
                    "text": content,
                }
            )
    if not chunks:
        ncert_rows = (
            db.query(models.Ncert.ncert_text, models.Ncert.chapter_id)
            .filter(models.Ncert.chapter_id == chapter_id)
            .limit(120)
            .all()
        )
        ch = _chapter_meta(db, chapter_id)
        cname = ch["chapter_name"] if ch else ""
        for idx, (body, cid) in enumerate(ncert_rows, start=1):
            if body:
                chunks.append({"cid": cid, "chapter": cname, "page": idx, "text": body})
    if chunks:
        with _CACHE_LOCK:
            _CHUNKS_CACHE[chapter_id] = chunks
    return chunks


def _rank_passages(
    db: Session, chapter_id: int, question: str, chapter_name: str, limit_n: int = 6
) -> list[dict]:
    q_tokens = set(_tokenize(question))
    if not q_tokens:
        return []
    q_stems = {t.rstrip("s") for t in q_tokens}

    chunks = _fetch_chapter_chunks(db, chapter_id)
    # Also widen search across NCERT if chapter chunks yield very weak matches.
    candidates: list[tuple[float, dict]] = []

    def score_chunks(chunk_list: list[dict], boost: float = 1.0):
        doc_freq: Counter[str] = Counter()
        parsed_sentences = []
        for ch in chunk_list:
            for sent in _split_sentences(ch["text"]):
                toks = Counter(t.rstrip("s") for t in _tokenize(sent))
                if not toks:
                    continue
                for tok in toks:
                    doc_freq[tok] += 1
                parsed_sentences.append((ch, sent, toks))
        total_docs = max(len(parsed_sentences), 1)
        for ch, sent, toks in parsed_sentences:
            overlap = q_stems & toks.keys()
            if not overlap:
                continue
            score = boost * sum(
                math.log(1 + total_docs / doc_freq[t]) * min(toks[t], 3) ** 0.5
                for t in overlap
            )
            candidates.append(
                (
                    score,
                    {
                        "cid": ch["cid"],
                        "chapter": ch["chapter"] or chapter_name,
                        "page": ch["page"],
                        "sentence": sent,
                    },
                )
            )

    score_chunks(chunks, boost=1.2)

    if len(candidates) < 2 and IS_POSTGRES:
        like_terms = sorted(q_tokens, key=len, reverse=True)[:3]
        if like_terms:
            clauses = " OR ".join(f"content ILIKE :t{i}" for i in range(len(like_terms)))
            params = {f"t{i}": f"%{term}%" for i, term in enumerate(like_terms)}
            extra_rows = db.execute(
                text(
                    f"SELECT content, metadata, chapter_id, chapter_name "
                    f"FROM bytelearn_documents WHERE {clauses} LIMIT 40"
                ),
                params,
            ).fetchall()
            extra_chunks = []
            for content, meta, cid, cname in extra_rows:
                page = 1
                if isinstance(meta, dict):
                    page = meta.get("page_start") or meta.get("page") or 1
                extra_chunks.append(
                    {
                        "cid": cid,
                        "chapter": cname or "",
                        "page": int(page) if str(page).isdigit() else 1,
                        "text": content,
                    }
                )
            score_chunks(extra_chunks, boost=1.0)

    candidates.sort(key=lambda pair: -pair[0])
    seen: set[str] = set()
    picked: list[dict] = []
    for _, item in candidates:
        sig = item["sentence"][:80].lower()
        if sig in seen:
            continue
        seen.add(sig)
        picked.append(item)
        if len(picked) >= limit_n:
            break
    return picked


def _groq_json(db: Session, system_prompt: str, payload: dict | list) -> tuple[dict, str]:
    api_key = os.getenv("GROQ_API_KEY", "").strip()
    model = os.getenv("BYTLEARN_GROQ_MODEL", "llama-3.3-70b-versatile").strip() or "llama-3.3-70b-versatile"
    if not api_key:
        return {}, "Groq API key not set"
    daily_cap = max(0, int(os.getenv("GROQ_DAILY_CALLS", "100") or "100"))
    if daily_cap == 0:
        return {}, "Groq disabled"

    now = time.time()
    pause_entry = _RATE_MEM.get("groq-retry")
    if pause_entry and pause_entry[0] > now:
        return {}, f"Groq rate limit · retry in {int(pause_entry[0] - now) + 1}s"

    day_bucket = f"groq-day-{int(now // 86400)}"
    with _CACHE_LOCK:
        start_d, hits_d = _RATE_MEM.get(day_bucket, (now, 0))
        if hits_d >= daily_cap:
            return {}, f"Daily Groq cap reached ({daily_cap})"
        _RATE_MEM[day_bucket] = (start_d, hits_d + 1)

    try:
        res = _HTTP.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
                ],
                "temperature": 0.25,
                "max_tokens": 1100,
                "response_format": {"type": "json_object"},
            },
            timeout=25.0,
        )
        if res.status_code == 429:
            retry_after = float(res.headers.get("retry-after", "30") or 30)
            retry_until = time.time() + min(max(retry_after, 5), 120)
            with _CACHE_LOCK:
                _RATE_MEM["groq-retry"] = (retry_until, 1)
            return {}, f"Groq rate limit (HTTP 429) · retry in {int(retry_after)}s"
        if res.status_code >= 400:
            return {}, f"Groq error (HTTP {res.status_code})"
        content = res.json()["choices"][0]["message"]["content"]
        data = json.loads(content)
        return (data if isinstance(data, dict) else {}), "ok"
    except Exception as exc:
        return {}, f"Groq unavailable ({type(exc).__name__})"


# ---------------------------------------------------------------------------
# Curriculum & Study Routes (authenticated via session cookie)
# ---------------------------------------------------------------------------
@app.get("/classes")
def list_classes(uid: int = Depends(current_uid), db: Session = Depends(get_db)):
    _ensure_curriculum_cache(db)
    return _CLASSES_CACHE


@app.get("/subjects")
def list_subjects(uid: int = Depends(current_uid), db: Session = Depends(get_db)):
    _ensure_curriculum_cache(db)
    return _SUBJECTS_CACHE


@app.get("/chapters")
def list_chapters(uid: int = Depends(current_uid), db: Session = Depends(get_db)):
    _ensure_curriculum_cache(db)
    return _CHAPTERS_CACHE


@app.get("/summaries")
def get_summaries(
    chapter_id: int,
    uid: int = Depends(current_uid),
    db: Session = Depends(get_db),
):
    cached = _SUMMARIES_CACHE.get(chapter_id)
    if cached is not None:
        return cached
    ch = _chapter_meta(db, chapter_id)
    if not ch:
        raise HTTPException(status_code=404, detail="Chapter not found.")

    db_rows = (
        db.query(models.Summary)
        .filter(models.Summary.chapter_id == chapter_id)
        .all()
    )
    result = [
        {
            "chapter_id": r.chapter_id,
            "summary_data": _clean_notes(r.summary_data or ""),
            "original": True,
        }
        for r in db_rows
        if (r.summary_data or "").strip()
    ]

    guides, specials = _load_guides()
    cname_key = ch["chapter_name"].strip().lower()
    guide_md = specials.get(cname_key) or guides.get(chapter_id)
    if guide_md:
        result.insert(
            0,
            {
                "chapter_id": chapter_id,
                "summary_data": _clean_notes(guide_md),
                "original": False,
            },
        )
    else:
        for row in result:
            row["original"] = False
    with _CACHE_LOCK:
        _SUMMARIES_CACHE[chapter_id] = result
    return result


@app.get("/flashcards")
def get_flashcards(
    chapter_id: int,
    uid: int = Depends(current_uid),
    db: Session = Depends(get_db),
):
    cached = _FLASHCARDS_CACHE.get(chapter_id)
    if cached is not None:
        return cached
    ch = _chapter_meta(db, chapter_id)
    if not ch:
        raise HTTPException(status_code=404, detail="Chapter not found.")
    rows = (
        db.query(models.Flashcard)
        .filter(models.Flashcard.chapter_id == chapter_id)
        .order_by(models.Flashcard.flashcard_id)
        .all()
    )
    out = []
    for r in rows:
        raw = (r.flashcard_data or "").strip()
        if not raw:
            continue
        raw = re.sub(r"\[\d+\]", "", raw).strip()
        out.append({"chapter_id": chapter_id, "flashcard_data": raw})
    with _CACHE_LOCK:
        _FLASHCARDS_CACHE[chapter_id] = out
    return out


@app.post("/ask-doubt")
def ask_doubt(
    q: DoubtIn,
    uid: int = Depends(current_uid),
    db: Session = Depends(get_db),
):
    _rate_limit(db, f"ask:{uid}", 20, 60)
    ch = _chapter_meta(db, q.chapter_id)
    if not ch:
        raise HTTPException(status_code=404, detail="Chapter not found.")

    norm_q = re.sub(r"\bwhat['’]?s\b", "what is", q.question.strip().lower()).strip(" ?!.")
    conversational = bool(
        re.fullmatch(
            r"(hi|hello|hey|hai|hiya)( there)?|(?:who|what) (?:are|r) (?:you|u)|what can (?:you|u) do|help|your name",
            norm_q,
        )
    )

    if conversational:
        data, status = _groq_json(
            db,
            'Reply warmly in 1-2 short sentences as BytLearn, an NCERT NEET study tutor. Output {"answer":"..."}.',
            {"question": q.question, "chapter": ch["chapter_name"]},
        )
        answer = (data.get("answer") or "").strip()
        if answer:
            return {"answer": answer, "sources": [], "mode": "Groq AI", "reference": ""}
        return {
            "answer": f"I'm BytLearn, your NCERT tutor! Ask me anything about {ch['chapter_name']} or any NEET chapter.",
            "sources": [],
            "mode": "BytLearn Tutor",
            "reference": "",
        }

    passages = _rank_passages(db, q.chapter_id, q.question, ch["chapter_name"], limit_n=6)
    ai_answer = ""
    mode = ""
    chosen_sources = passages[:3]

    if passages:
        data, status = _groq_json(
            db,
            (
                "Answer the student's NCERT/NEET question clearly as a friendly tutor in under 120 words. "
                "Ground your answer in the provided textbook excerpts and explain why simply. "
                'Return {"answer":"...","sources":[0,1]} using zero-based indexes of excerpts you used.'
            ),
            {
                "question": q.question,
                "chapter": ch["chapter_name"],
                "excerpts": [f"{p['chapter']}: {p['sentence']}" for p in passages],
            },
        )
        if isinstance(data.get("answer"), str) and data["answer"].strip():
            ai_answer = data["answer"].strip()
            ids = data.get("sources")
            if isinstance(ids, list) and all(isinstance(i, int) and 0 <= i < len(passages) for i in ids):
                chosen_sources = [passages[i] for i in dict.fromkeys(ids)][:3]
            mode = "Groq AI"
        else:
            ai_answer = passages[0]["sentence"]
            chosen_sources = passages[:1]
            mode = f"NCERT excerpts · {status}"
    else:
        data, status = _groq_json(
            db,
            (
                "Answer the student's NCERT/NEET science question accurately in under 110 words in simple language. "
                'Return {"answer":"..."}.'
            ),
            {"question": q.question, "chapter": ch["chapter_name"]},
        )
        if isinstance(data.get("answer"), str) and data["answer"].strip():
            ai_answer = data["answer"].strip()
            chosen_sources = []
            mode = "Groq AI"
        else:
            return {
                "answer": "I couldn't find matching NCERT excerpts for that question. Try adding a specific concept or keyword.",
                "sources": [],
                "mode": status or "No matching text",
                "reference": "",
            }

    # Persist doubt + answer in PostgreSQL
    try:
        doubt = models.Doubt(
            doubt_question=q.question,
            student_id=uid,
            chapter_id=q.chapter_id,
            created_at=datetime.utcnow(),
        )
        db.add(doubt)
        db.flush()
        db.add(
            models.Response(
                doubt_response=ai_answer,
                doubt_id=doubt.doubt_id,
                created_at=datetime.utcnow(),
            )
        )
        db.commit()
    except Exception:
        db.rollback()

    sources = [
        {"page": s["page"], "chapter_id": s["cid"], "chapter": s["chapter"]}
        for s in chosen_sources
    ]
    return {"answer": ai_answer, "sources": sources, "mode": mode, "reference": ""}


def _extract_candidate_facts(db: Session, ch: dict, max_facts: int = 80) -> list[dict]:
    chunks = _fetch_chapter_chunks(db, ch["chapter_id"])
    facts = []
    seen = set()
    for chunk in chunks:
        for sent in _split_sentences(chunk["text"]):
            if len(sent) < 45 or len(sent) > 260:
                continue
            if re.search(r"(figure|fig\.|table\s+\d|exercise|example\s+\d|\bpage\b)", sent, re.I):
                continue
            key = sent[:60].lower()
            if key in seen:
                continue
            seen.add(key)
            facts.append(
                {
                    "chapter_id": ch["chapter_id"],
                    "chapter_name": ch["chapter_name"],
                    "page": chunk["page"],
                    "fact": sent,
                }
            )
            if len(facts) >= max_facts:
                return facts
    return facts


def _make_fallback_mcq(item: dict, distractor_pool: list[str]) -> dict | None:
    fact = item["fact"]
    # Pick a meaningful scientific keyword/phrase from the sentence
    words = [
        w
        for w in re.findall(r"[A-Za-z][A-Za-z-]{4,}", fact)
        if w.lower() not in STOP_WORDS
    ]
    if not words:
        return None
    answer = max(dict.fromkeys(words), key=len)
    stem = re.sub(r"\b" + re.escape(answer) + r"\b", "______", fact, count=1)
    if stem == fact:
        return None
    others = [w for w in distractor_pool if w.lower() != answer.lower()]
    if len(others) < 3:
        return None
    choices = [answer] + random.sample(others, 3)
    random.shuffle(choices)
    return {
        "question": html.escape(f"Complete the NCERT statement: {stem}"),
        "options": [html.escape(c) for c in choices],
        "correct_answer": "ABCD"[choices.index(answer)],
        "explanation": html.escape(f"{fact} — NCERT · {item['chapter_name']}"),
        "chapter_id": item["chapter_id"],
        "chapter_name": item["chapter_name"],
        "page": item["page"],
    }


@app.post("/generate_mock_test")
@app.post("/generate_quiz")
def generate_quiz(
    q: QuizIn,
    uid: int = Depends(current_uid),
    db: Session = Depends(get_db),
):
    _rate_limit(db, f"quiz:{uid}", 15, 60)
    ids = [q.chapter_id] if q.chapter_id else list(dict.fromkeys(q.chapter_ids))
    if not ids:
        raise HTTPException(status_code=400, detail="Select at least one chapter.")

    chapters = []
    for cid in ids:
        meta = _chapter_meta(db, cid)
        if not meta:
            raise HTTPException(status_code=404, detail=f"Chapter {cid} not found.")
        chapters.append(meta)

    # Track recently used facts per student so back-to-back quizzes stay fresh
    recent_explanations: set[str] = set()
    recent_papers = (
        db.query(QuizPaper)
        .filter_by(uid=uid)
        .order_by(QuizPaper.created_at.desc())
        .limit(15)
        .all()
    )
    for paper in recent_papers:
        try:
            for prev in json.loads(paper.items):
                if prev.get("chapter_id") in ids:
                    recent_explanations.add((prev.get("explanation") or "")[:90])
        except ValueError:
            pass

    # Rotate across chapters / subjects
    by_subject: dict[int, list[dict]] = defaultdict(list)
    for ch in chapters:
        by_subject[ch["subject_id"]].append(ch)
    for lst in by_subject.values():
        random.shuffle(lst)

    ordered_chapters: list[dict] = []
    subject_keys = list(by_subject.keys())
    random.shuffle(subject_keys)
    while any(by_subject[s] for s in subject_keys):
        for s in subject_keys:
            if by_subject[s]:
                ordered_chapters.append(by_subject[s].pop())

    pools: dict[int, list[dict]] = {}
    all_terms: list[str] = []
    for ch in ordered_chapters:
        raw_facts = _extract_candidate_facts(db, ch, max_facts=45)
        fresh = [
            f
            for f in raw_facts
            if html.escape(f"{f['fact']} — NCERT · {f['chapter_name']}")[:90]
            not in recent_explanations
        ]
        pool = fresh if len(fresh) >= 3 else raw_facts
        random.shuffle(pool)
        pools[ch["chapter_id"]] = pool
        for f in pool[:10]:
            for w in re.findall(r"[A-Za-z][A-Za-z-]{4,}", f["fact"]):
                if w.lower() not in STOP_WORDS:
                    all_terms.append(w)

    term_pool = list(dict.fromkeys(all_terms))
    selected_facts: list[dict] = []
    quiz: list[dict] = []

    while len(quiz) < q.num_questions:
        progressed = False
        for ch in ordered_chapters:
            pool = pools.get(ch["chapter_id"], [])
            while pool:
                candidate = pool.pop()
                mcq = _make_fallback_mcq(candidate, term_pool)
                if mcq:
                    selected_facts.append(candidate)
                    quiz.append(mcq)
                    progressed = True
                    break
            if len(quiz) >= q.num_questions:
                break
        if not progressed:
            break

    if not quiz:
        raise HTTPException(
            status_code=404,
            detail="Not enough textbook content found to build a quiz for this selection.",
        )

    # Upgrade batches of 10 with Groq AI conceptual MCQs
    ai_count = 0
    last_status = ""
    for start in range(0, len(quiz), 10):
        batch = quiz[start : start + 10]
        batch_facts = selected_facts[start : start + 10]
        data, status = _groq_json(
            db,
            (
                "Generate one conceptual NCERT/NEET MCQ per indexed fact. "
                "Provide 4 plausible, distinct options. Put the correct answer FIRST, "
                "copied verbatim as a short phrase from the fact. Avoid blanks or ambiguous stems. "
                'Return {"items":[{"index":0,"question":"...?","options":["correct","wrong1","wrong2","wrong3"]}]}.'
            ),
            [{"index": i, "fact": f["fact"]} for i, f in enumerate(batch_facts)],
        )
        if status != "ok":
            last_status = status
            break
        items = data.get("items")
        if not isinstance(items, list):
            last_status = "AI questions not validated"
            break
        used = set()
        for item in items:
            if not isinstance(item, dict):
                continue
            i = item.get("index")
            stem = item.get("question")
            choices = item.get("options")
            if type(i) is not int or not 0 <= i < len(batch) or i in used:
                continue
            if (
                not isinstance(stem, str)
                or not 15 <= len(stem.strip()) <= 260
                or not stem.strip().endswith("?")
            ):
                continue
            if (
                not isinstance(choices, list)
                or len(choices) != 4
                or not all(isinstance(x, str) and 0 < len(x.strip()) <= 120 for x in choices)
            ):
                continue
            opts = [x.strip() for x in choices]
            if len({x.casefold() for x in opts}) != 4:
                continue
            correct = opts[0]
            random.shuffle(opts)
            batch[i].update(
                question="AI practice · " + html.escape(stem.strip()),
                options=[html.escape(x) for x in opts],
                correct_answer="ABCD"[opts.index(correct)],
            )
            used.add(i)
            ai_count += 1

    ticket = secrets.token_urlsafe(24)
    now = time.time()
    db.query(QuizPaper).filter(QuizPaper.expires < now, QuizPaper.answers.is_(None)).delete()
    db.add(
        QuizPaper(
            ticket=ticket,
            uid=uid,
            expires=now + 14400,
            created_at=now,
            items=json.dumps(quiz),
            answers=None,
        )
    )
    db.commit()

    mode = (
        f"Groq AI {ai_count}/{len(quiz)}"
        if ai_count
        else f"Groq AI 0/{len(quiz)} · NCERT practice · {last_status or 'AI questions not validated'}"
    )
    return {"quiz": quiz, "ticket": ticket, "ai_count": ai_count, "mode": mode}


@app.post("/save_quiz_result")
def save_quiz_result(
    data: ResultIn,
    uid: int = Depends(current_uid),
    db: Session = Depends(get_db),
):
    if data.student_id != uid:
        raise HTTPException(status_code=403, detail="Account mismatch.")

    paper = (
        db.query(QuizPaper)
        .filter(
            QuizPaper.ticket == data.ticket,
            QuizPaper.uid == uid,
            QuizPaper.answers.is_(None),
            QuizPaper.expires > time.time(),
        )
        .first()
    )
    if not paper:
        raise HTTPException(status_code=409, detail="Quiz expired or already submitted.")

    items = json.loads(paper.items)
    if len(items) != len(data.user_answers) or any(
        a not in (None, 0, 1, 2, 3) for a in data.user_answers
    ):
        raise HTTPException(status_code=400, detail="Invalid answers.")

    groups: dict[int | None, list[bool]] = defaultdict(list)
    for item, ans in zip(items, data.user_answers):
        groups[item.get("chapter_id")].append(ans == "ABCD".index(item["correct_answer"]))

    total_correct = sum(sum(v) for v in groups.values())
    score = round(100.0 * total_correct / len(items), 2)
    now = datetime.utcnow()
    single_cid = next(iter(groups)) if len(groups) == 1 else None

    attempt_num = (
        db.query(func.count(models.Quiz.quiz_id))
        .filter(
            models.Quiz.student_id == uid,
            models.Quiz.chapter_id == single_cid if single_cid is not None else models.Quiz.chapter_id.is_(None),
        )
        .scalar()
        + 1
    )

    quiz_row = models.Quiz(
        created_at=now,
        result_date=now,
        attempt_number=attempt_num,
        started_at=now - timedelta(seconds=data.total_time_seconds),
        ended_at=now,
        score=score,
        chapter_id=single_cid,
        student_id=uid,
    )
    db.add(quiz_row)
    db.flush()

    for chapter_id, hits in groups.items():
        db.add(
            models.Progress(
                student_id=uid,
                chapter_id=chapter_id,
                quiz_id=quiz_row.quiz_id,
                accuracy=round(100.0 * sum(hits) / len(hits), 2),
                avg_time=round(data.total_time_seconds / len(items), 2),
            )
        )

    paper.answers = json.dumps(data.user_answers)
    db.commit()
    return {"score": score, "quiz_id": quiz_row.quiz_id}

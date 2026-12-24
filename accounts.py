"""Local authentication. The mail sink is deliberately outside the web root."""

import hashlib, os, secrets, smtplib, ssl, time
from email.message import EmailMessage
import bcrypt
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, EmailStr, Field
from textbooks import connect, STATE
from database import SessionLocal
from student_stats import get_student_statistics

routes = APIRouter()


def database():
    db = connect()
    try:
        yield db
    finally:
        db.close()


def setup(db):
    db.executescript("""
    create table if not exists challenges(email text,purpose text,secret text,expires real,attempts int,name text,password text,primary key(email,purpose));
    create table if not exists sessions(token text primary key,uid int,expires real);
    create table if not exists limits(bucket text primary key,start real,hits int);
    create table if not exists papers(ticket text primary key,uid int,expires real,items text,answers text);
    """)


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def limit(db, key, n, period):
    now = time.time()
    with db:
        db.execute(
            "delete from limits where bucket=? and start<=?", (key, now - period)
        )
        hits = db.execute(
            "insert into limits values(?,?,1) on conflict(bucket) do update set hits=hits+1 returning hits",
            (key, now),
        ).fetchone()[0]
    if hits > n:
        raise HTTPException(429, "Try again later.")


def current(request: Request, db=Depends(database)):
    row = db.execute(
        "select uid from sessions where token=? and expires>?",
        (digest(request.cookies.get("session", "")), time.time()),
    ).fetchone()
    if not row:
        raise HTTPException(401, "Please sign in again.")
    return row[0]


def own(uid, student_id):
    if uid != student_id:
        raise HTTPException(403, "Account mismatch.")


class Email(BaseModel):
    email: EmailStr

    def address(self):
        return self.email.lower()


class Signup(Email):
    name: str = Field(min_length=1, max_length=35, pattern=r"^[^<>\x00-\x1f]+$")
    password_hash: str


class Login(Email):
    password: str


class Code(Email):
    otp: str = Field(pattern=r"^\d{6}$")


class Reset(Email):
    new_password: str


class Profile(BaseModel):
    name: str = Field(min_length=1, max_length=35, pattern=r"^[^<>\x00-\x1f]+$")
    profile_picture: str | None = Field(
        None,
        max_length=2000000,
        pattern=r"^data:image/(jpeg|png|webp|gif);base64,[a-zA-Z0-9+/=]+$",
    )


def password(value):
    if not (
        8 <= len(value.encode()) <= 72
        and any(c.isupper() for c in value)
        and any(c.islower() for c in value)
        and any(c.isdigit() for c in value)
        and any(not c.isalnum() for c in value)
    ):
        raise HTTPException(
            400, "Use 8–72 bytes with uppercase, lowercase, a number and a symbol."
        )
    return bcrypt.hashpw(value.encode(), bcrypt.gensalt()).decode()


def deliver(email, code, purpose):
    mode = os.getenv("BYTLEARN_MAIL", "off")
    if mode == "local":
        (STATE / "last-otp.txt").write_text(
            f"{purpose} {email} {code}", encoding="utf8"
        )
        return
    if mode != "smtp":
        raise HTTPException(503, "Email delivery is not configured.")
    try:
        msg = EmailMessage()
        msg["From"] = os.environ["SMTP_USER"]
        msg["To"] = email
        msg["Subject"] = "BytLearn verification code"
        msg.set_content(
            f"Your BytLearn {purpose} code is {code}. It expires in 10 minutes."
        )
        with smtplib.SMTP(
            os.environ["SMTP_HOST"], int(os.getenv("SMTP_PORT", "587")), timeout=12
        ) as smtp:
            smtp.starttls(context=ssl.create_default_context())
            password = os.environ["SMTP_PASSWORD"]
            if os.environ["SMTP_HOST"] == "smtp.gmail.com":
                password = password.replace(" ", "")
            smtp.login(os.environ["SMTP_USER"], password)
            smtp.send_message(msg)
    except (KeyError, OSError, ValueError) as exc:
        raise HTTPException(
            503, "Could not send verification email. Check SMTP settings."
        ) from exc


def issue(db, email, purpose, name=None, pw=None):
    code = f"{secrets.randbelow(1000000):06}"
    with db:
        db.execute(
            "insert or replace into challenges values(?,?,?,?,0,?,?)",
            (email, purpose, digest(code), time.time() + 600, name, pw),
        )
        deliver(email, code, purpose)
    return {"message": "Check your inbox."}


def consume(db, email, purpose, secret):
    db.execute("begin immediate")
    row = db.execute(
        "select * from challenges where email=? and purpose=?", (email, purpose)
    ).fetchone()
    if (
        not row
        or row["expires"] <= time.time()
        or row["attempts"] >= 5
        or not secrets.compare_digest(row["secret"], digest(secret))
    ):
        db.execute(
            "update challenges set attempts=attempts+1 where email=? and purpose=?",
            (email, purpose),
        )
        db.commit()
        raise HTTPException(400, "Invalid or expired code.")
    db.execute("delete from challenges where email=? and purpose=?", (email, purpose))
    return row


@routes.post("/register")
def register(data: Signup, db=Depends(database)):
    email = data.address()
    limit(db, "register" + email, 1, 45)
    if not data.name.strip():
        raise HTTPException(400, "Name is required.")
    if db.execute("select 1 from students where email=?", (email,)).fetchone():
        raise HTTPException(409, "Already registered.")
    return issue(db, email, "register", data.name.strip(), password(data.password_hash))


@routes.post("/send_otp")
def resend(data: Email, db=Depends(database)):
    email = data.address()
    limit(db, "register" + email, 1, 45)
    row = db.execute(
        "select * from challenges where email=? and purpose='register'", (email,)
    ).fetchone()
    if not row:
        raise HTTPException(400, "Register first.")
    return issue(db, email, "register", row["name"], row["password"])


@routes.post("/verify_otp")
def verify(data: Code, db=Depends(database)):
    with db:
        row = consume(db, data.address(), "register", data.otp)
        db.execute(
            "insert into students(name,email,password_hash,is_verified,otp_attempts) values(?,?,?,1,0)",
            (row["name"], row["email"], row["password"]),
        )
    return {"message": "Verified"}


@routes.post("/forgot_password")
def forgot(data: Email, db=Depends(database)):
    email = data.address()
    limit(db, "forgot" + email, 1, 45)
    if db.execute("select 1 from students where email=?", (email,)).fetchone():
        issue(db, email, "reset")
    return {"message": "If registered, check your email."}


@routes.post("/verify_reset_otp")
def verify_reset(data: Code, response: Response, db=Depends(database)):
    token = secrets.token_urlsafe(32)
    with db:
        consume(db, data.address(), "reset", data.otp)
        db.execute(
            "insert or replace into challenges values(?,'grant',?,?,0,null,null)",
            (data.address(), digest(token), time.time() + 300),
        )
    response.set_cookie("reset", token, httponly=True, samesite="strict", max_age=300)
    return {"message": "Verified"}


@routes.post("/reset_password")
def reset(data: Reset, request: Request, response: Response, db=Depends(database)):
    with db:
        consume(db, data.address(), "grant", request.cookies.get("reset", ""))
        db.execute(
            "update students set password_hash=? where email=?",
            (password(data.new_password), data.address()),
        )
        db.execute(
            "delete from sessions where uid in (select student_id from students where email=?)",
            (data.address(),),
        )
    response.delete_cookie("reset")
    return {"message": "Password changed"}


def public(db, uid):
    return dict(
        db.execute(
            "select student_id,email,name,profile_picture,class_id from students where student_id=?",
            (uid,),
        ).fetchone()
    )


@routes.post("/login")
def login(data: Login, response: Response, db=Depends(database)):
    limit(db, "login" + data.address(), 10, 300)
    row = db.execute(
        "select * from students where email=? and is_verified=1", (data.address(),)
    ).fetchone()
    if (
        not row
        or len(data.password.encode()) > 72
        or not bcrypt.checkpw(data.password.encode(), row["password_hash"].encode())
    ):
        raise HTTPException(401, "Invalid login.")
    token = secrets.token_urlsafe(32)
    with db:
        db.execute("delete from sessions where expires<=?", (time.time(),))
        db.execute(
            "insert into sessions values(?,?,?)",
            (digest(token), row["student_id"], time.time() + 86400),
        )
    response.set_cookie(
        "session", token, httponly=True, samesite="strict", max_age=86400
    )
    return public(db, row["student_id"])


@routes.post("/logout")
def logout(request: Request, response: Response, db=Depends(database)):
    with db:
        db.execute(
            "delete from sessions where token=?",
            (digest(request.cookies.get("session", "")),),
        )
    response.delete_cookie("session")
    return {"message": "Signed out"}


@routes.get("/students")
def me(uid=Depends(current), db=Depends(database)):
    return [public(db, uid)]


@routes.put("/students/{student_id}")
def update(student_id: int, data: Profile, uid=Depends(current), db=Depends(database)):
    own(uid, student_id)
    if not data.name.strip():
        raise HTTPException(400, "Name is required.")
    with db:
        db.execute(
            "update students set name=?,profile_picture=? where student_id=?",
            (data.name.strip(), data.profile_picture, uid),
        )
    return public(db, uid)


@routes.get("/students/{student_id}/statistics")
def statistics(student_id: int, uid=Depends(current)):
    own(uid, student_id)
    with SessionLocal() as db:
        return get_student_statistics(uid, db)

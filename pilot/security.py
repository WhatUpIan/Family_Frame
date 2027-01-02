"""Web sessions, password confirmation and optional verified email recovery."""
import os
import re
import secrets
import smtplib
import sqlite3
import ssl
import threading
import time
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass
from email.message import EmailMessage

from fastapi import BackgroundTasks, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

if __package__:
    from . import access_hold, admin_history
else:
    import access_hold, admin_history


def setup(db):
    # No legacy address is considered verified on upgrade.
    db.executescript("""
        CREATE TABLE IF NOT EXISTS verified_emails(
            principal TEXT PRIMARY KEY REFERENCES accounts(principal) ON DELETE CASCADE,
            email TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS email_codes(
            principal TEXT REFERENCES accounts(principal) ON DELETE CASCADE, purpose TEXT NOT NULL,
            email TEXT NOT NULL, hashed TEXT NOT NULL, browser TEXT, expires INTEGER NOT NULL,
            PRIMARY KEY(principal,purpose));
        CREATE TABLE IF NOT EXISTS email_limits(address TEXT, purpose TEXT, requested INTEGER);
    """)


def invalidate(db, subject):
    db.execute("DELETE FROM email_codes WHERE principal=?", (subject,))


def unverify(db, subject):
    invalidate(db, subject)
    db.execute("DELETE FROM verified_emails WHERE principal=?", (subject,))


@dataclass(frozen=True, repr=False)
class Provider:
    host: str
    port: int
    sender: str
    user: str
    password: str


def _address(value):
    # Existing login names are more permissive than single SMTP mailboxes.
    return len(value) <= 254 and re.fullmatch(
        r"[a-zA-Z0-9._%+-]{1,64}@[a-zA-Z0-9-]{1,63}(?:[.][a-zA-Z0-9-]{1,63})+", value)


def _provider():
    if os.getenv("FRAME_EMAIL_RECOVERY","").strip().lower() != "true":
        return None
    host = os.getenv("FRAME_SMTP_HOST","").strip()
    port = os.getenv("FRAME_SMTP_PORT","465").strip()
    sender = os.getenv("FRAME_SMTP_FROM","").strip()
    user = os.getenv("FRAME_SMTP_USER","").strip()
    password = os.getenv("FRAME_SMTP_PASSWORD","")
    if (port not in ("465","587") or not re.fullmatch(r"[a-zA-Z0-9.-]{1,253}",host)
            or not _address(sender) or not user or not password.strip()
            or not all(s.isascii() and s.isprintable() for s in (user,password))):
        return None
    return Provider(host,int(port),sender,user,password)


def _send(provider, email, purpose, token):
    message = EmailMessage()
    message["From"] = provider.sender
    message["To"] = email
    message["Subject"] = "Framelee email verification" if purpose=="verify" else "Framelee password reset"
    instruction = ("Enter this code in Account settings in the same browser to enable email recovery."
                   if purpose=="verify" else "Enter this code under Forgot password to reset your password.")
    message.set_content(f"{instruction}\n\n{token}\n\n"
                        "This code expires in 15 minutes. Never share it with anyone. "
                        "If you didn’t request this code, you can ignore this email.")
    try:
        context = ssl.create_default_context()
        if provider.port == 465:
            connection = smtplib.SMTP_SSL(provider.host,provider.port,timeout=10,context=context)
        else:
            connection = smtplib.SMTP(provider.host,provider.port,timeout=10)
        with connection as server:
            if provider.port == 587:
                server.starttls(context=context)
            server.login(provider.user,provider.password)
            return not server.send_message(message,from_addr=provider.sender,to_addrs=[email])
    except (OSError, ValueError, smtplib.SMTPException):
        # SMTP replies can contain addresses or sensitive connection details.
        return False


def _reserve(db, digest, subject, email, purpose, browser=None):
    now = int(time.time())
    address = digest(email)
    db.execute("DELETE FROM email_limits WHERE requested<=?", (now-86400,))
    count, latest = db.execute("""SELECT count(*),max(requested) FROM email_limits
        WHERE address=? AND purpose=?""", (address,purpose)).fetchone()
    if count >= 3 or (latest and latest>now-60):
        return None
    db.execute("INSERT INTO email_limits VALUES(?,?,?)", (address,purpose,now))
    token = secrets.token_urlsafe(24)
    db.execute("INSERT OR REPLACE INTO email_codes VALUES(?,?,?,?,?,?)",
               (subject,purpose,email,digest(token),browser,now+900))
    return token


def recovery_account(db, email, hashed):
    """Only called from the same write transaction that consumes the code."""
    now = time.time()
    # An organizer can help a known enrolled owner without replacing the
    # account. The organizer must still be signed in when the code is used.
    assisted = db.execute("""SELECT a.principal FROM accounts a
        JOIN homes h ON h.id=a.principal
        JOIN email_codes c ON c.principal=a.principal AND c.email=a.email
        JOIN sessions s ON s.hashed=c.browser AND s.principal='admin'
        WHERE a.email=? AND c.purpose='assist' AND c.hashed=? AND c.expires>? AND s.expires>?""",
        (email,hashed,now,now)).fetchone()
    if assisted:
        return assisted
    if not _provider():
        return None
    return db.execute("""SELECT a.principal FROM accounts a
        JOIN verified_emails v ON v.principal=a.principal AND v.email=a.email
        JOIN email_codes c ON c.principal=a.principal AND c.email=a.email
        WHERE a.email=? AND c.purpose='reset' AND c.hashed=? AND c.expires>?""",
        (email,hashed,time.time())).fetchone()


class Confirmation(BaseModel, extra="forbid"):
    current: str = Field(min_length=1, max_length=256)


class ChangePassword(Confirmation):
    password: str = Field(max_length=256)
    confirm: str = Field(max_length=256)


class Assistance(Confirmation):
    email: str = Field(min_length=3, max_length=254)


class Address(BaseModel, extra="forbid"):
    email: str = Field(max_length=254)


class Code(BaseModel, extra="forbid"):
    code: str = Field(max_length=100)


def mount(app, registry, identity, check, digest, issue, workers):
    if __package__:
        from . import accounts
    else:
        import accounts

    def browser(request: Request, user=Depends(identity)):
        if request.headers.get("authorization") or request.headers.get("x-frame") != "portal":
            raise HTTPException(403)
        return accounts.principal(user)

    def active(db, request, subject):
        row = db.execute("""SELECT expires FROM sessions
            WHERE hashed=? AND principal=? AND expires>?""",
            (digest(request.cookies.get("ff24","")),subject,time.time())).fetchone()
        if not row:
            raise HTTPException(401)
        return row[0]

    def others(db, subject):
        count = db.execute("SELECT count(*) FROM sessions WHERE principal=? AND expires>?",
                           (subject,time.time())).fetchone()[0]
        return max(0, count-1)

    @app.get("/security")
    def status(request: Request, subject=Depends(browser)):
        with registry() as db:
            db.execute("BEGIN")
            expires = active(db, request, subject)
            row = db.execute("SELECT email FROM accounts WHERE principal=?", (subject,)).fetchone()
            email = row[0] if row else ""
            verified = db.execute("SELECT 1 FROM verified_emails WHERE principal=? AND email=?",
                                  (subject,email)).fetchone()
            pending = db.execute("""SELECT 1 FROM email_codes WHERE principal=? AND purpose='verify'
                AND email=? AND browser=? AND expires>?""",
                (subject,email,digest(request.cookies["ff24"]),time.time())).fetchone()
            return dict(email=email, expires=expires, other_sessions=others(db,subject),
                        mail=bool(_provider() and _address(email)), verified=bool(verified), pending=bool(pending))

    @app.post("/security/admin/shorten")
    def shorten(request: Request, subject=Depends(browser)):
        # Opt in for this session only. Never extend the original expiry,
        # change the account or affect another browser or a TV.
        if subject != "admin":
            raise HTTPException(403)
        with registry() as db:
            db.execute("BEGIN IMMEDIATE")
            previous = active(db, request, subject)
            expires = min(previous, int(time.time()) + 900)
            if expires < previous:
                db.execute("UPDATE sessions SET expires=? WHERE principal=? AND hashed=?",
                           (expires,subject,digest(request.cookies["ff24"])))
                admin_history.record(db, None, "Administrator session shortened")
        return {"expires": expires}

    def verify(request, subject, password):
        with registry() as db:
            db.execute("BEGIN")
            active(db, request, subject)
            row = db.execute("SELECT * FROM accounts WHERE principal=?", (subject,)).fetchone()
        if not row:
            raise HTTPException(409, "Create your email login first.")
        with workers:
            key = accounts.verifier(password,row["salt"])
        if not secrets.compare_digest(row["verifier"],key):
            raise HTTPException(400, "Check your current password.")
        return row

    @contextmanager
    def locked(request, account):
        # Password derivation runs off the SQLite write lock. A logout, reset or
        # competing change must invalidate the request before it can commit.
        subject = account["principal"]
        with registry() as db:
            db.execute("BEGIN IMMEDIATE")
            expires = active(db, request, subject)
            if not db.execute("SELECT 1 FROM accounts WHERE principal=? AND verifier=? AND salt=?",
                              (subject,account["verifier"],account["salt"])).fetchone():
                raise HTTPException(401)
            yield db, expires

    def renew(db, response, subject, expires):
        revoked = others(db, subject)
        invalidate(db, subject)
        db.execute("DELETE FROM sessions WHERE principal=?", (subject,))
        # Replace this cookie as well, keeping its original expiration.
        issue(db, response, subject, expires-time.time()>43200, expires=expires)
        return {"revoked": revoked}

    @app.post("/security/assist/{home}", dependencies=[Depends(check)])
    def assist(home: str, body: Assistance, request: Request, subject=Depends(browser)):
        if subject!="admin":
            raise HTTPException(403)
        account = verify(request,subject,body.current)
        email = body.email.strip().lower()
        with locked(request,account) as (db,expires):
            if not db.execute("""SELECT 1 FROM accounts a JOIN homes h ON h.id=a.principal
                              WHERE h.id=? AND a.email=?""", (home,email)).fetchone():
                raise HTTPException(400,"Confirm the frame and its existing sign-in email with the owner.")
            if access_hold.status(db, home)["held"]:
                raise HTTPException(409, "Restore owner access before creating a recovery code.")
            code = _reserve(db,digest,home,email,"assist",digest(request.cookies["ff24"]))
            if not code:
                raise HTTPException(429,"Wait a minute between codes. Limit of three per account per day.")
            deadline = db.execute("SELECT expires FROM email_codes WHERE principal=? AND purpose='assist'",
                                  (home,)).fetchone()[0]
            admin_history.record(db, home, "Owner recovery code issued")
        return {"code":code,"expires":min(expires,deadline)}

    @app.delete("/security/assist/{home}")
    def cancel_assistance(home: str, request: Request, subject=Depends(browser)):
        if subject!="admin":
            raise HTTPException(403)
        with registry() as db:
            db.execute("BEGIN IMMEDIATE")
            active(db,request,subject)
            canceled = db.execute("DELETE FROM email_codes WHERE principal=? AND purpose='assist' AND browser=?",
                                  (home,digest(request.cookies["ff24"])))
            if canceled.rowcount:
                admin_history.record(db, home, "Owner recovery code canceled")
        return {"ok":True}

    @app.post("/security/password", dependencies=[Depends(check)])
    def password(body: ChangePassword, request: Request, response: Response, subject=Depends(browser)):
        if len(body.password.strip()) < 12:
            raise HTTPException(400, "Choose at least 12 characters.")
        if body.password != body.confirm:
            raise HTTPException(400, "The new passwords must match.")
        if body.password == body.current:
            raise HTTPException(400, "Choose a different new password.")
        account = verify(request,subject,body.current)
        salt = secrets.token_bytes(16)
        with workers:
            key = accounts.verifier(body.password,salt)
        with locked(request, account) as (db, expires):
            db.execute("UPDATE accounts SET salt=?,verifier=? WHERE principal=?", (salt,key,subject))
            return renew(db, response, subject, expires)

    @app.post("/security/recovery", dependencies=[Depends(check)])
    def recovery(body: Confirmation, request: Request, response: Response, subject=Depends(browser)):
        account = verify(request,subject,body.current)
        with locked(request, account) as (db, expires):
            key = secrets.token_urlsafe(24)
            db.execute("UPDATE accounts SET recovery=? WHERE principal=?", (digest(key),subject))
            return dict(recovery=key, **renew(db, response, subject, expires))

    @app.post("/security/sessions", dependencies=[Depends(check)])
    def end_sessions(body: Confirmation, request: Request, response: Response, subject=Depends(browser)):
        account = verify(request,subject,body.current)
        with locked(request, account) as (db, expires):
            return renew(db, response, subject, expires)

    @app.get("/security/options")
    def options():
        return {"email": bool(_provider())}

    def deliver(provider, email, purpose, token):
        if _send(provider, email, purpose, token):
            return True
        with registry() as db:
            db.execute("DELETE FROM email_codes WHERE hashed=?", (digest(token),))
        return False

    @app.post("/security/email/send", dependencies=[Depends(check)])
    def send_code(body: Confirmation, request: Request, subject=Depends(browser)):
        provider = _provider()
        if not provider:
            raise HTTPException(409, "Email recovery is unavailable.")
        account = verify(request,subject,body.current)
        email = account["email"]
        if not _address(email):
            raise HTTPException(409, "This login cannot receive an email code.")
        with locked(request, account) as (db, _):
            token = _reserve(db,digest,subject,email,"verify",digest(request.cookies["ff24"]))
            if not token:
                raise HTTPException(429, "Wait a minute between codes. You can request three per day.")
        if not deliver(provider,email,"verify",token):
            raise HTTPException(503, "Couldn't send the code. Try again later or use your saved recovery key.")
        return {"ok":True}

    @app.post("/security/email/confirm", dependencies=[Depends(check)])
    def confirm(body: Code, request: Request, subject=Depends(browser)):
        if not _provider():
            raise HTTPException(409, "Email recovery is unavailable.")
        with registry() as db:
            db.execute("BEGIN IMMEDIATE")
            active(db,request,subject)
            row = db.execute("""SELECT a.email FROM accounts a JOIN email_codes c
                ON a.principal=c.principal AND a.email=c.email WHERE a.principal=? AND c.purpose='verify'
                AND c.browser=? AND c.hashed=? AND c.expires>?""",
                (subject,digest(request.cookies["ff24"]),digest(body.code.strip()),time.time())).fetchone()
            if not row:
                raise HTTPException(400, "Check your code in the same browser. Codes expire in 15 minutes.")
            invalidate(db,subject)
            db.execute("INSERT OR REPLACE INTO verified_emails VALUES(?,?)", (subject,row[0]))
        return {"ok":True}

    @app.post("/security/email/disable", dependencies=[Depends(check)])
    def disable(body: Confirmation, request: Request, response: Response, subject=Depends(browser)):
        account = verify(request, subject, body.current)
        with locked(request,account) as (db, expires):
            unverify(db,subject)
            return renew(db,response,subject,expires)

    def reset_code(email):
        provider = _provider()
        if not provider or not _address(email):
            return
        try:
            with registry() as db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("""SELECT a.principal FROM accounts a JOIN verified_emails v
                    ON v.principal=a.principal AND v.email=a.email WHERE a.email=?""", (email,)).fetchone()
                if not row or access_hold.status(db, row[0])["held"]:
                    return
                token = _reserve(db,digest,row[0],email,"reset")
            if token:
                deliver(provider,email,"reset",token)
        except sqlite3.Error:
            # The public response has already finished. The saved key remains valid.
            return

    mail_requests = deque()
    mail_lock = threading.Lock()

    @app.post("/security/email/request")
    def request_code(body: Address, jobs: BackgroundTasks, request: Request):
        if request.headers.get("authorization") or request.headers.get("x-frame") != "portal":
            raise HTTPException(403)
        # A burst of email requests must not use up the login attempt budget.
        with mail_lock:
            now = time.monotonic()
            while mail_requests and mail_requests[0] <= now-60:
                mail_requests.popleft()
            if len(mail_requests) >= 40:
                return {"ok":True}
            mail_requests.append(now)
        # Defer every account lookup, throttle decision and SMTP interaction until
        # after the same HTTP response for known, unverified and unknown addresses.
        jobs.add_task(reset_code,body.email.strip().lower())
        return {"ok":True}

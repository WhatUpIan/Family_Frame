"""Private pilot logins. An email login alone never authorizes recovery."""
import hashlib
import re
import secrets
import sqlite3
import threading
import time
from collections import deque

from fastapi import Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

if __package__:
    from . import access_hold, security
else:
    import access_hold, security


class Login(BaseModel):
    email: str = Field(default="", max_length=254)
    password: str = Field(min_length=1, max_length=256)
    confirm: str | None = Field(default=None, max_length=256)
    remember: bool = False


class Activation(Login):
    invitation: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")


class Recovery(Login):
    key: str = Field(min_length=20, max_length=100)


def setup(db, admin):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS accounts(
            principal TEXT PRIMARY KEY,email TEXT UNIQUE NOT NULL,
            salt BLOB NOT NULL, verifier BLOB NOT NULL, recovery TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS sessions(
            hashed TEXT PRIMARY KEY,principal TEXT NOT NULL,expires INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS spare_numbers(number TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS admin_version(version BLOB);
    """)
    security.setup(db)
    version = hashlib.sha256(admin).digest()
    if not db.execute("SELECT 1 FROM admin_version WHERE version=?", (version,)).fetchone():
        forget(db,"admin")
        db.execute("DELETE FROM admin_version")
        db.execute("INSERT INTO admin_version VALUES(?)", (version,))


def forget(db, principal):
    security.unverify(db, principal)
    db.execute("DELETE FROM sessions WHERE principal=?", (principal,))
    db.execute("DELETE FROM accounts WHERE principal=?", (principal,))


def principal(user):
    if user[0] == "tv":
        raise HTTPException(403)
    return user[1] or "admin"


def verifier(password, salt):
    return hashlib.scrypt(password.encode(),salt=salt,n=32768,r=8,p=2,maxmem=64*1024**2)


def session(db,request,digest):
    row = db.execute("SELECT principal FROM sessions WHERE hashed=? AND expires>?",
                     (digest(request.cookies.get("ff24","")),time.time())).fetchone()
    if not row:
        raise HTTPException(401)
    access_hold.enforce(db, row[0])
    return ("admin",None) if row[0]=="admin" else ("owner",row[0])


def mount(app, registry, identity, resolve, digest, prefix):
    path = prefix + "/"
    attempts = deque()
    lock = threading.Lock()
    workers = threading.BoundedSemaphore(2)

    def portal_header(request: Request):
        if request.headers.get("x-frame") != "portal":
            raise HTTPException(403)

    def check(request: Request):
        portal_header(request)
        with lock:
            now = time.monotonic()
            while attempts and attempts[0] < now-60:
                attempts.popleft()
            if len(attempts) >= 40:
                raise HTTPException(429, "Too many attempts. Wait a minute and try again.")
            attempts.append(now)

    def discard(db, hashed):
        db.execute("DELETE FROM email_codes WHERE browser=?", (hashed,))
        db.execute("DELETE FROM sessions WHERE hashed=?", (hashed,))

    def issue(db, response, subject, remember, expires=None, request=None):
        # Check under the same write lock as password changes, invitation
        # redemption and session creation, including after slow password hashing.
        access_hold.enforce(db, subject)
        raw = secrets.token_urlsafe(36)
        now = int(time.time())
        ttl = expires-now if expires is not None else (2592000 if remember else 43200)
        if ttl <= 0:
            raise HTTPException(401)
        # Successful sign-in replaces just this browser's previous session,
        # including when another tab has signed in to a different account.
        if request and request.cookies.get("ff24"):
            discard(db,digest(request.cookies["ff24"]))
        db.execute("DELETE FROM sessions WHERE expires<=?", (now,))
        db.execute("INSERT INTO sessions VALUES(?,?,?)", (digest(raw),subject,now+ttl))
        response.set_cookie("ff24",raw,httponly=True,secure=True,samesite="lax",
                            path=path,max_age=ttl if remember else None)
        return {"ok":True}

    @app.post("/login", dependencies=[Depends(check)])
    def login(body: Login, response: Response, request: Request):
        email = body.email.lower().strip()
        if not email:
            with registry() as db:
                db.execute("BEGIN IMMEDIATE")
                user = resolve(body.password.strip(), db)
                return issue(db,response,principal(user),body.remember,request=request)
        with registry() as db:
            row = db.execute("SELECT * FROM accounts WHERE email=?", (email,)).fetchone()
        with workers:
            key = verifier(body.password,row["salt"] if row else bytes(16))
        if not row or not secrets.compare_digest(row["verifier"],key):
            raise HTTPException(401)
        with registry() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM accounts WHERE email=? AND verifier=?", (email,key)).fetchone():
                raise HTTPException(401)
            return issue(db,response,row["principal"],body.remember,request=request)

    @app.post("/logout", dependencies=[Depends(portal_header)])
    def logout(request: Request,response: Response):
        hashed = digest(request.cookies.get("ff24",""))
        expected = request.headers.get("x-frame-context")
        with registry() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT principal FROM sessions WHERE hashed=?", (hashed,)).fetchone()
            if expected and row and expected != row[0]:
                raise HTTPException(412, "Your login changed in another tab. Reload to continue.")
            discard(db,hashed)
        response.delete_cookie("ff24",path=path,secure=True,httponly=True,samesite="lax")
        return {"ok":True}

    @app.get("/profile")
    def profile(user=Depends(identity)):
        with registry() as db:
            row = db.execute("SELECT email FROM accounts WHERE principal=?", (principal(user),)).fetchone()
            return {"email":row[0] if row else "", "context":principal(user)}

    def save(body, response, user=None, request=None):
        email = body.email.lower().strip()
        # Existing invitation, registration and recovery clients omit this field.
        if "confirm" in body.model_fields_set and body.confirm != body.password:
            raise HTTPException(400,"The new passwords must match.")
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+",email) or len(body.password.strip()) < 12:
            raise HTTPException(400,"Enter an email and at least 12 password characters.")
        salt, recovery = secrets.token_bytes(16), secrets.token_urlsafe(24)
        with workers:
            key = verifier(body.password,salt)
        with registry() as db:
            db.execute("BEGIN IMMEDIATE")
            if user or isinstance(body,Activation):
                if isinstance(body,Activation):
                    row = db.execute("SELECT home FROM invitations WHERE hashed=? AND expires>?",
                                     (digest(body.invitation),time.time())).fetchone()
                    if not row:
                        raise HTTPException(409,"Invitation expired or replaced. Ask your organizer for a fresh link.")
                    subject = row[0]
                    access_hold.enforce(db, subject)
                    db.execute("UPDATE invitations SET hashed=NULL WHERE home=?", (subject,))
                elif session(db,request,digest) != user:
                    raise HTTPException(401)
                else:
                    subject = principal(user)
                try:
                    db.execute("INSERT INTO accounts VALUES(?,?,?,?,?)",
                               (subject,email,salt,key,digest(recovery)))
                except sqlite3.IntegrityError:
                    raise HTTPException(409,"This account or email is already registered.")
                # Retire household invitations once claimed. Keep the Railway administrator password.
                if subject == "original":
                    db.execute("DELETE FROM original_owner")
                elif subject != "admin":
                    db.execute("UPDATE homes SET owner=? WHERE id=?", (digest(secrets.token_urlsafe(32)),subject))
            else:
                hashed = digest(body.key.strip())
                row = db.execute("SELECT principal FROM accounts WHERE email=? AND recovery=?",
                                 (email,hashed)).fetchone()
                if not row and body.confirm is not None:
                    row = security.recovery_account(db,email,hashed)
                if not row:
                    raise HTTPException(400,"Check the email and recovery key.")
                subject = row[0]
                db.execute("UPDATE accounts SET salt=?,verifier=?,recovery=? WHERE principal=?",
                           (salt,key,digest(recovery),subject))
            security.invalidate(db,subject)
            db.execute("DELETE FROM sessions WHERE principal=?", (subject,))
            issue(db,response,subject,body.remember,request=request)
        return {"recovery":recovery}

    @app.post("/activate", dependencies=[Depends(check)])
    def activate(body: Activation,response: Response,request: Request):
        return save(body,response,request=request)

    @app.post("/register", dependencies=[Depends(check)])
    def register(body: Login,response: Response,request: Request,user=Depends(identity)):
        return save(body,response,user,request)

    @app.post("/recover", dependencies=[Depends(check)])
    def recover(body: Recovery,response: Response,request: Request):
        return save(body,response,request=request)

    security.mount(app,registry,identity,check,digest,issue,workers)

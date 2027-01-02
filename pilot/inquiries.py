"""A bounded, invitation-only contact inbox. Never creates logins or sends messages."""
import hashlib
import re
import secrets
import threading
import time
from collections import deque
from typing import Literal

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.concurrency import run_in_threadpool

if __package__:
    from . import admin_history
else:
    import admin_history

State = Literal["new","reviewing","invited","closed"]
Topic = Literal["personal","business","both","account","photos","tv","venue","privacy","other"]
MAX_RECORDS = 500


class Inquiry(BaseModel):
    model_config = ConfigDict(extra="forbid",strict=True)
    kind: Literal["access","support"]
    topic: Topic
    name: str = Field(min_length=1,max_length=70)
    email: str = Field(min_length=3,max_length=254)
    message: str = Field(default="",max_length=1200)
    request_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    consent: bool
    company_site: str = Field(default="",max_length=256)


class Decision(BaseModel):
    state: State
    note: str = Field(default="",max_length=800)
    version: str = Field(pattern=r"^[0-9a-f]{24}$")


class Source(BaseModel):
    id: str = Field(pattern=r"^[0-9a-f]{24}$")
    version: str = Field(pattern=r"^[0-9a-f]{24}$")


def claim(db, source, home):
    """Link enrollment and ticket state atomically inside the existing transaction."""
    changed = db.execute("""UPDATE inquiries SET state='invited',updated=?,version=?
        WHERE id=? AND version=? AND kind='access' AND state IN ('new','reviewing')
        AND NOT EXISTS(SELECT 1 FROM inquiry_frames WHERE inquiry=inquiries.id)""",
        (int(time.time()),secrets.token_hex(12),source.id,source.version))
    if not changed.rowcount:
        raise HTTPException(409, "This request changed or already has an invitation. Refresh the inbox.")
    db.execute("INSERT INTO inquiry_frames VALUES(?,?)", (source.id,home))


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS inquiries(
        id TEXT PRIMARY KEY, request_id TEXT UNIQUE NOT NULL,
        kind TEXT NOT NULL, topic TEXT NOT NULL, name TEXT NOT NULL, email TEXT NOT NULL,
        message TEXT NOT NULL, created INTEGER NOT NULL, updated INTEGER NOT NULL,
        state TEXT NOT NULL, note TEXT NOT NULL, version TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS inquiry_frames(
        inquiry TEXT PRIMARY KEY REFERENCES inquiries(id) ON DELETE CASCADE,
        home TEXT UNIQUE REFERENCES homes(id))""")


def mount(app, registry, operator, current_operator):
    # Limit submissions in memory. The single server neither trusts an arbitrary
    # client-provided forwarding header nor stores raw IPs in the contact list.
    recent = deque()
    guard = threading.Lock()
    salt = secrets.token_bytes(32)

    def rate_limit(client):
        network = hashlib.sha256(salt+client.encode()).digest()
        stamp = time.monotonic()
        with guard:
            while recent and recent[0][0] < stamp-600:
                recent.popleft()
            if len(recent)>=120 or sum(ip==network for _,ip in recent)>=12:
                raise HTTPException(429, "Please wait a few minutes before trying again.")
            recent.append((stamp,network))

    def save(row):
        timestamp = int(time.time())
        receipt = {"reference":row.request_id[:10].upper()}
        if row.company_site:
            return receipt
        name, email, message = row.name.strip(), row.email.strip().lower(), row.message.strip()
        access = row.topic in ("personal","business","both")
        valid = (row.consent and name and not re.search(r"[\x00-\x1f\x7f]",row.name)
                 and re.fullmatch(r"[^@\s<>\\\x00-\x1f]+@[^@\s<>\\\x00-\x1f]+\.[^@\s<>\\\x00-\x1f]+",email)
                 and (row.kind=="access")==access and (access or message)
                 and "\x00" not in message)
        if not valid:
            raise HTTPException(400, "Check your name, email and request details.")
        with registry() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM inquiries WHERE request_id=?", (row.request_id,)).fetchone():
                return receipt
            if db.execute("SELECT count(*) FROM inquiries").fetchone()[0]>=MAX_RECORDS:
                raise HTTPException(503, "Our inbox is full. Please try later.")
            db.execute("INSERT INTO inquiries VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", (
                secrets.token_hex(12), row.request_id, row.kind, row.topic, name, email, message,
                timestamp, timestamp, "new", "", secrets.token_hex(12)))
        return receipt

    @app.post("/inquiries",status_code=202)
    async def submit(request: Request):
        if request.headers.get("X-Frame")!="website":
            raise HTTPException(403)
        payload = bytearray()
        async for part in request.stream():
            payload.extend(part)
            if len(payload)>12288:
                raise HTTPException(413, "Please shorten your message.")
        if request.headers.get("content-type","").split(";")[0].strip().lower()!="application/json":
            raise HTTPException(415)
        try:
            item = Inquiry.model_validate_json(payload)
        except ValidationError:
            # Avoid reflecting personal information in an error response.
            raise HTTPException(422, "Check your entries and try again.") from None
        rate_limit(request.client.host if request.client else "unknown")
        return await run_in_threadpool(save, item)

    @app.get("/inquiries")
    def listing(request: Request, state: Literal["all","open","new","reviewing","invited","closed"]="all",
                kind: Literal["all","access","support"]="all", page: int=1,
                summary: bool=False, reference: str="", _=operator):
        if page<1 or page>100:
            raise HTTPException(400)
        conditions, args = ["1"], []
        if state=="open":
            conditions.append("state IN ('new','reviewing')")
        elif state!="all":
            conditions.append("state=?")
            args.append(state)
        if kind!="all":
            conditions.append("kind=?")
            args.append(kind)
        if reference:
            if not re.fullmatch("[a-fA-F0-9]{1,10}",reference):
                raise HTTPException(400,"Use the letters and digits from the receipt.")
            conditions.append("request_id LIKE ?")
            args.append(reference.lower()+"%")
        where=" AND ".join(conditions)
        with registry() as db:
            db.execute("BEGIN")
            current_operator(db, request)
            count, unresolved, unread = db.execute("""SELECT count(*),
                coalesce(sum(state IN ('new','reviewing')),0),coalesce(sum(state='new'),0)
                FROM inquiries""").fetchone()
            # A tiny change marker lets another tab keep an open support draft
            # intact. The poll never returns addresses, messages or notes.
            revision = hashlib.sha256()
            for version, active in db.execute("""SELECT q.version,a.principal IS NOT NULL
                FROM inquiries q LEFT JOIN inquiry_frames f ON q.id=f.inquiry
                LEFT JOIN accounts a ON a.principal=f.home ORDER BY q.rowid"""):
                revision.update((version+str(active)).encode())
            info = dict(open=unresolved,new=unread,stored=count,limit=MAX_RECORDS,
                        revision=revision.hexdigest()[:24])
            if summary:
                return info
            total = db.execute("SELECT count(*) FROM inquiries WHERE "+where,args).fetchone()[0]
            items = db.execute(f"""SELECT id,upper(substr(request_id,1,10)) AS reference,
                kind,topic,name,email,message,created,updated,state,note,version,
                (SELECT home FROM inquiry_frames WHERE inquiry=inquiries.id) AS home,
                EXISTS(SELECT 1 FROM accounts a JOIN inquiry_frames i ON i.home=a.principal
                    WHERE i.inquiry=inquiries.id) AS active FROM inquiries
                WHERE {where} ORDER BY rowid DESC LIMIT 20 OFFSET ?""",(*args,(page-1)*20))
            return dict(info,items=[dict(item) for item in items],total=total,
                        page=page,pages=max(1,(total+19)//20))

    @app.put("/inquiries/{key}")
    def update(key: str, body: Decision, request: Request, _=operator):
        with registry() as db:
            db.execute("BEGIN IMMEDIATE")
            current_operator(db, request)
            if body.state=="invited" and not db.execute(
                    "SELECT 1 FROM inquiry_frames WHERE inquiry=?", (key,)).fetchone():
                raise HTTPException(409, "Prepare the invitation before marking this request invited.")
            row = db.execute("UPDATE inquiries SET state=?,note=?,version=?,updated=? WHERE id=? AND version=?",
                (body.state,body.note.strip(),secrets.token_hex(12),int(time.time()),key,body.version))
            if not row.rowcount:
                raise HTTPException(409, "This request changed. Refresh to see the latest version.")
            admin_history.record(db, None, "Inbox request updated", body.state.title())
        return {"ok":True}

    @app.delete("/inquiries/{key}")
    def discard(key: str, request: Request, version: str|None=None, _=operator):
        with registry() as db:
            db.execute("BEGIN IMMEDIATE")
            current_operator(db, request)
            row = db.execute("DELETE FROM inquiries WHERE id=? AND (? IS NULL OR version=?)", (key,version,version))
            if not row.rowcount:
                raise HTTPException(409 if version else 404, "Request changed or already removed.")
            admin_history.record(db, None, "Inbox request removed")
        return {"ok":True}

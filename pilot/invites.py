"""Household invitations. Only the token digest persists in the registry."""
import os
import secrets
import time

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, Field, model_validator
from typing import Literal

STOP_COMMANDS = frozenset({"STOP", "CANCEL", "END", "QUIT", "UNSUBSCRIBE", "STOPALL", "REVOKE", "OPT OUT"})
START_COMMANDS = frozenset({"START", "UNSTOP"})


class Invitation(BaseModel):
    name: str = Field(min_length=1,max_length=32)
    cell: str | None = Field(default=None,pattern=r"^\+1[2-9][0-9]{9}$")
    method: Literal["messages","telnyx","link"]
    consent: bool = False
    request_id: str = Field(pattern=r"^[a-zA-Z0-9-]{16,64}$")

    @model_validator(mode="after")
    def recipient(self):
        if (self.method=="link") != (self.cell is None):
            raise ValueError("A cellphone is required only for a text invitation.")
        return self


def setup(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS invitations(
            home TEXT PRIMARY KEY REFERENCES homes(id), name TEXT, cell TEXT,
            hashed TEXT UNIQUE, expires INTEGER, state TEXT, provider_id TEXT,
            added INTEGER, method TEXT, created INTEGER);
        CREATE TABLE IF NOT EXISTS invite_requests(
            id TEXT PRIMARY KEY, home TEXT, created INTEGER, method TEXT, cell TEXT, consent INTEGER);
        CREATE TABLE IF NOT EXISTS sms_stops(cell TEXT PRIMARY KEY);
    """)


def enabled():
    return os.getenv("TELNYX_INVITES_ENABLED","").lower().strip()=="true"


def status(db, home):
    if db.execute("SELECT 1 FROM accounts WHERE principal=?", (home,)).fetchone():
        return {"state":"Active"}
    row = db.execute("SELECT name,cell,expires,state FROM invitations WHERE home=?", (home,)).fetchone()
    if not row:
        return {"state":"Awaiting activation"}
    return dict(row) if row["expires"] > time.time() else dict(row,state="Expired")


def prepare(db, home, number, body, base, reserved, digest, verified, personal=True):
    now = int(time.time())
    name = body.name.strip()
    if not name or not base:
        raise HTTPException(400,"Check the contact name and public domain.")
    if body.cell and (body.cell == reserved or db.execute("SELECT 1 FROM homes WHERE number=?", (body.cell,)).fetchone()):
        raise HTTPException(409,"Enter the person’s own cellphone, separate from the gallery number.")
    if db.execute("SELECT 1 FROM accounts WHERE principal=?", (home,)).fetchone():
        raise HTTPException(409,"This family has already activated its account.")
    if db.execute("SELECT 1 FROM invite_requests WHERE id=?", (body.request_id,)).fetchone():
        raise HTTPException(409,"This request was already processed. Refresh the dashboard.")
    if db.execute("SELECT 1 FROM sms_stops WHERE cell=?", (body.cell,)).fetchone():
        raise HTTPException(409,"This cellphone opted out of invitations.")
    if body.method=="telnyx":
        if not enabled() or not body.consent or number not in verified:
            raise HTTPException(409,"Confirm SMS consent and check the sending number on the configured Telnyx profile.")
        history = db.execute("""SELECT max(created),count(*) FROM invite_requests
            WHERE method='telnyx' AND cell=? AND created>?""",(body.cell,now-86400)).fetchone()
        if history[1]>=3 or (history[0] and history[0]>now-60):
            raise HTTPException(429,"Wait 60 seconds between texts. Limit of three per cellphone per day.")
    previous = db.execute("SELECT * FROM invitations WHERE home=?", (home,)).fetchone()
    if personal and previous and previous["cell"]!=body.cell and previous["added"]:
        db.execute("DELETE FROM senders WHERE home=? AND number=? AND name=?",
                   (home,previous["cell"],previous["name"]))
    added = 0
    if personal and body.cell:
        added = db.execute("INSERT OR IGNORE INTO senders VALUES(?,?,?)",(home,body.cell,name)).rowcount
    if personal and previous and previous["cell"]==body.cell and previous["added"]:
        added |= db.execute("UPDATE senders SET name=? WHERE home=? AND number=? AND name=?",
                            (name,home,body.cell,previous["name"])).rowcount
    # Replacing an unclaimed invitation invalidates prior owner links, never TV credentials.
    db.execute("UPDATE homes SET owner=? WHERE id=?", (digest(secrets.token_urlsafe(32)),home))
    db.execute("DELETE FROM sessions WHERE principal=?", (home,))
    token = secrets.token_urlsafe(32)
    state = {"messages":"Draft ready","link":"Link ready","telnyx":"Sending"}[body.method]
    db.execute("INSERT INTO invite_requests VALUES(?,?,?,?,?,?)",
               (body.request_id,home,now,body.method,body.cell,int(body.consent)))
    db.execute("INSERT OR REPLACE INTO invitations VALUES(?,?,?,?,?,?,NULL,?,?,?)",
               (home,name,body.cell,digest(token),now+48*3600,state,added,body.method,now))
    text = f"Family Frame: Save {number} for photos. Activate within 48 hours: {base}/#invite={token}"
    if body.method=="link":
        text = f"Your private Framelee invitation is ready. Activate it within 48 hours at {base}/#invite={token}"
    return dict(number=number,cell=body.cell,message=text,state=state)


def deliver(registry, result, body, digest):
    if body.method!="telnyx":
        return result
    text = result["message"]
    hashed = digest(text.split("#invite=")[1])
    state, provider = "Delivery unknown", None
    try:
        response = httpx.post("https://api.telnyx.com/v2/messages",timeout=12,
            headers={"Authorization":"Bearer "+os.environ["TELNYX_API_KEY"].strip()},
            json={"from":result["number"],"to":body.cell,"type":"SMS",
                  "messaging_profile_id":os.environ["TELNYX_MESSAGING_PROFILE_ID"].strip(),
                  "text":text+"\nReply STOP to opt out."})
        if response.is_success:
            provider = response.json()["data"]["id"]
            if isinstance(provider,str) and provider:
                state = "Accepted by Telnyx"
            else:
                provider = None
        elif 400<=response.status_code<500:
            state = f"Rejected by Telnyx (HTTP {response.status_code})"
    except (httpx.HTTPError,ValueError,KeyError,TypeError):
        pass  # An ambiguous result must never trigger an automatic retry.
    with registry() as db:
        db.execute("UPDATE invitations SET state=?,provider_id=? WHERE hashed=?",(state,provider,hashed))
    return dict(result,state=state)


def event(db, kind, payload):
    if kind=="message.finalized":
        for recipient in payload.get("to") or []:
            state = {"delivered":"Delivered","delivery_failed":"Delivery failed",
                     "sending_failed":"Sending failed","delivery_unconfirmed":"Delivery unconfirmed"}.get(recipient.get("status"))
            if state:
                db.execute("UPDATE invitations SET state=? WHERE provider_id=? AND cell=?",
                           (state,payload["id"],recipient["phone_number"]))
    if kind=="message.received" and len(payload.get("to",[]))==1:
        cell = payload["from"]["phone_number"]
        target = payload["to"][0]["phone_number"]
        if not db.execute("SELECT 1 FROM homes WHERE number=?",(target,)).fetchone():
            return
        command = (payload.get("text") or "").strip().upper()
        if command in STOP_COMMANDS:
            db.execute("INSERT OR IGNORE INTO sms_stops VALUES(?)",(cell,))
        elif command in START_COMMANDS:
            db.execute("DELETE FROM sms_stops WHERE cell=?",(cell,))

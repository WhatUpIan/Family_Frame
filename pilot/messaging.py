"""System SMS. Reservations are audit records, never a replayable outbox."""
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import hmac
import logging
import os
import re
import sqlite3
import time

import httpx
from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

if __package__:
    from . import admin_history, inventory
else:
    import admin_history, inventory

LOG = logging.getLogger("uvicorn.error")
# Approval requires a separate reviewed release, even if old Railway switches are still set.
RELEASED = False
PHONE = re.compile(r"\+1[2-9][0-9]{9}")
CENTS_PER_SEGMENT = 2
CONSENT_VERSION = "updates-1"
INVITE_VERSION = "invite-1"
WELCOME = ("Framelee photo receipts are on. Frequency varies. Msg & data rates may apply. "
           "Consent is not a condition of purchase. Reply HELP for help or STOP to opt out.")
RECEIPT = "Framelee received your photo message for processing. Reply STOP to opt out or HELP for help."
HELP = "Framelee photo receipts. Help: support@framelee.com. Msg & data rates may apply. Reply STOP to opt out."
INVITE_FOOTER = "\nReply STOP to opt out."
TITLES = {"welcome":"Opt-in confirmation", "receipt":"Photo receipt", "invite":"One-time invitation",
          "help":"Help", "stop":"Opt-out", "start":"Carrier restart"}
FINAL = {"delivered":"Delivered", "delivery_failed":"Delivery failed",
         "sending_failed":"Sending failed", "delivery_unconfirmed":"Delivery unconfirmed"}


def invitation_text(number, base, token):
    return f"Framelee photos: {number}. Join within 48 hours: {base}/#invite={token}"


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    version: int = Field(ge=0, le=2**63-2)
    paused: bool
    receipts: bool
    invites: bool
    cap_cents: int = Field(ge=0, le=10000)


def setup(db):
    # Existing homes and approved senders start without subscriptions.
    db.executescript("""
    CREATE TABLE IF NOT EXISTS sms_settings(
        id INTEGER PRIMARY KEY CHECK(id=1), version INTEGER NOT NULL, paused INTEGER NOT NULL,
        receipts INTEGER NOT NULL, invites INTEGER NOT NULL, cap_cents INTEGER NOT NULL, secret BLOB NOT NULL);
    INSERT OR IGNORE INTO sms_settings VALUES(1,0,1,1,1,200,randomblob(32));
    CREATE TABLE IF NOT EXISTS sms_subscriptions(
        home TEXT NOT NULL, recipient TEXT NOT NULL, line TEXT NOT NULL, proof TEXT NOT NULL,
        consent TEXT NOT NULL, since INTEGER NOT NULL, PRIMARY KEY(home,recipient,line));
    CREATE TABLE IF NOT EXISTS sms_history(
        id INTEGER PRIMARY KEY, event TEXT UNIQUE NOT NULL, home TEXT, recipient TEXT, ending TEXT,
        kind TEXT NOT NULL, status TEXT NOT NULL, detail TEXT NOT NULL, at INTEGER NOT NULL,
        occurred INTEGER NOT NULL, segments INTEGER NOT NULL DEFAULT 0, cents INTEGER NOT NULL DEFAULT 0,
        consent TEXT, provider TEXT UNIQUE);
    CREATE INDEX IF NOT EXISTS sms_month ON sms_history(at);
    CREATE INDEX IF NOT EXISTS sms_contact ON sms_history(recipient,at);
    """)


def settings(db):
    row = db.execute("SELECT version,paused,receipts,invites,cap_cents FROM sms_settings WHERE id=1").fetchone()
    return Settings(version=row[0], paused=bool(row[1]), receipts=bool(row[2]), invites=bool(row[3]),
                    cap_cents=row[4])


def tag(db, value):
    secret = db.execute("SELECT secret FROM sms_settings WHERE id=1").fetchone()[0]
    return hmac.new(secret, value.encode(), hashlib.sha256).hexdigest()


def flag(name):
    return os.getenv(name,"").strip().lower()=="true"


def approved_lines():
    raw = [x.strip() for x in os.getenv("FRAMELEE_SMS_APPROVED_NUMBERS","").split(",")]
    if not all(PHONE.fullmatch(x) for x in raw):
        return set()
    return set(raw)


def enabled():
    # The campaign setting is an operator attestation, never a live approval check.
    return bool(RELEASED and flag("FRAMELEE_SMS_ENABLED") and inventory.configured()
                and re.fullmatch(r"C[A-Z0-9]{6,15}",os.getenv("FRAMELEE_SMS_APPROVED_CAMPAIGN","").strip())
                and approved_lines())


def invitations_enabled(db=None):
    if not enabled() or not flag("TELNYX_INVITES_ENABLED"):
        return False
    if db is None:
        return True
    cfg = settings(db)
    return cfg.invites and not cfg.paused and balance(db,cfg) >= CENTS_PER_SEGMENT


def receipts_enabled(db, number):
    if not enabled() or number not in approved_lines():
        return False
    cfg = settings(db)
    return cfg.receipts and not cfg.paused and balance(db,cfg) >= CENTS_PER_SEGMENT


def month_start():
    return int(datetime.fromtimestamp(time.time(),timezone.utc).replace(
        day=1,hour=0,minute=0,second=0,microsecond=0).timestamp())


def balance(db, cfg):
    used = db.execute("SELECT coalesce(sum(cents),0) FROM sms_history WHERE at>=?",(month_start(),)).fetchone()[0]
    return cfg.cap_cents - used


def segments(text):
    # GSM basic characters and URL-safe tokens only. Reject unexpected text
    # instead of under-budgeting a Unicode or extended SMS.
    if not re.fullmatch(r"[a-zA-Z0-9 .,@:+/#=_?!&()'\n-]{1,306}",text):
        raise ValueError("Unexpected message template")
    return 1 if len(text) <= 160 else 2


def report(db):
    cfg = settings(db)
    month = db.execute("""SELECT count(*) FILTER(WHERE cents>0) AS attempted,
        count(*) FILTER(WHERE status='Blocked') AS blocked,
        count(*) FILTER(WHERE status='Delivered') AS delivered,
        count(*) FILTER(WHERE status IN ('Sending failed','Delivery failed','Rejected by Telnyx')) AS failed,
        coalesce(sum(cents),0) AS reserved_cents,coalesce(sum(segments),0) AS segments
        FROM sms_history WHERE at>=?""",(month_start(),)).fetchone()
    recent = [dict(kind=TITLES[row[0]], status=row[1], detail=row[2], at=row[3],
                   ending=row[4], segments=row[5], cents=row[6])
              for row in db.execute("""SELECT kind,status,detail,at,ending,segments,cents FROM sms_history
                                        ORDER BY id DESC LIMIT 50""")]
    sample = invitation_text("+12025550100","https://framelee.com/manage","EXAMPLE-ONLY")+INVITE_FOOTER
    examples = [dict(kind=TITLES[k],text=text) for k,text in
                (("welcome",WELCOME),("receipt",RECEIPT),("invite",sample),("help",HELP))]
    return dict(released=RELEASED, configured=enabled(), ready=enabled() and not cfg.paused
                and balance(db,cfg)>=CENTS_PER_SEGMENT and (cfg.receipts or invitations_enabled(db)),
                settings=cfg.model_dump(), month=dict(month), cents_per_segment=CENTS_PER_SEGMENT,
                subscribed=db.execute("""SELECT count(*) FROM sms_subscriptions s JOIN sms_history h ON h.event=s.proof
                                         WHERE h.status IN ('Accepted by Telnyx','Delivered')""").fetchone()[0],
                stopped=db.execute("SELECT count(*) FROM sms_stops").fetchone()[0],
                invitations=invitations_enabled(db), recent=recent, examples=examples)


def mount(app, registry, operator, current_operator):
    @app.get("/admin/messaging")
    def overview(request: Request, _=operator):
        try:
            with registry() as db:
                db.execute("BEGIN")
                current_operator(db,request)
                return report(db)
        except sqlite3.Error:
            raise HTTPException(503,"Messaging records are temporarily unavailable.") from None

    @app.put("/admin/messaging")
    def update(body: Settings, request: Request, _=operator):
        try:
            with registry() as db:
                db.execute("BEGIN IMMEDIATE")
                current_operator(db,request)
                changed = db.execute("""UPDATE sms_settings SET version=version+1,paused=?,receipts=?,
                    invites=?,cap_cents=? WHERE id=1 AND version=?""",
                    (body.paused,body.receipts,body.invites,body.cap_cents,body.version))
                if not changed.rowcount:
                    raise HTTPException(409,"Messaging settings changed. Refresh before saving again.")
                detail = ("Paused" if body.paused else "Pause lifted") + " · $%.2f monthly" % (body.cap_cents/100)
                detail += " · Receipts " + ("on" if body.receipts else "off")
                detail += " · Invitations " + ("on" if body.invites else "off")
                admin_history.record(db,None,"Messaging settings saved",detail)
                return report(db)
        except sqlite3.Error:
            raise HTTPException(503,"Could not save messaging settings.") from None


@dataclass(frozen=True, repr=False)
class Message:
    """In-memory only. No recipient, link or body is reconstructed from the ledger."""
    event: str
    home: str
    line: str
    cell: str
    kind: str
    text: str
    proof: str | None = None


def record(db, event, home, cell, kind, status, detail, occurred, *, parts=0, consent=None):
    db.execute("""INSERT INTO sms_history(event,home,recipient,ending,kind,status,detail,at,occurred,segments,cents,consent)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
        (event,home,tag(db,cell),cell[-4:],kind,status,detail,int(time.time()),occurred,parts,
         parts*CENTS_PER_SEGMENT,consent))


def subscribed(db, home, cell, line):
    return db.execute("""SELECT proof FROM sms_subscriptions WHERE home=? AND recipient=? AND line=?""",
                      (home,tag(db,cell),tag(db,line))).fetchone()


def blocked(db, msg, *, recheck=False):
    if not enabled():
        return "Outbound release locked"
    if msg.line not in approved_lines() or not PHONE.fullmatch(msg.cell) or msg.cell in approved_lines():
        return "Number unavailable"
    if db.execute("SELECT 1 FROM sms_stops WHERE cell=?",(msg.cell,)).fetchone():
        return "Recipient opted out"
    cfg = settings(db)
    if cfg.paused:
        return "Paused by administrator"
    if msg.kind=="invite":
        if not cfg.invites or not invitations_enabled():
            return "Invitations disabled"
        if not db.execute("""SELECT 1 FROM invitations WHERE home=? AND hashed=? AND cell=?
                AND method='telnyx' AND state='Sending' AND expires>?""",
                (msg.home,msg.proof,msg.cell,int(time.time()))).fetchone():
            return "Invitation replaced"
    elif msg.kind in ("welcome","receipt"):
        if not cfg.receipts:
            return "Receipts disabled"
        proof = subscribed(db,msg.home,msg.cell,msg.line)
        if not proof or proof[0]!=msg.proof:
            return "Consent unavailable"
    elif msg.kind!="help":
        return "Unsupported message"
    if balance(db,cfg) < (0 if recheck else segments(msg.text)*CENTS_PER_SEGMENT):
        return "Monthly budget reached"
    if not recheck:
        today = db.execute("""SELECT count(*) FROM sms_history WHERE recipient=? AND cents>0 AND at>?""",
                           (tag(db,msg.cell),int(time.time())-86400)).fetchone()[0]
        if today>=25:
            return "Daily recipient limit reached"
    return ""


def reserve(db, msg, occurred):
    """Called under BEGIN IMMEDIATE. Failed invitations roll back household changes too."""
    reason = blocked(db,msg)
    if reason and msg.kind=="invite":
        raise HTTPException(409,reason+". Use a private link instead.")
    version = {"invite":INVITE_VERSION,"welcome":CONSENT_VERSION,"receipt":CONSENT_VERSION}.get(msg.kind)
    record(db,msg.event,msg.home,msg.cell,msg.kind,"Blocked" if reason else "Reserved",
           reason or "",occurred,parts=0 if reason else segments(msg.text),consent=None if reason else version)
    return not reason


def claim(db, msg):
    """Commit a single attempt before HTTP. Re-check consent after the webhook returns."""
    db.execute("BEGIN IMMEDIATE")
    row = db.execute("""SELECT at FROM sms_history WHERE event=? AND status='Reserved' AND kind=?
                         AND home=? AND recipient=?""",(msg.event,msg.kind,msg.home,tag(db,msg.cell))).fetchone()
    if not row:
        return False
    reason = blocked(db,msg,recheck=True)
    if row[0]<max(month_start(),int(time.time())-60):
        reason = "Expired reservation"
    if reason:
        db.execute("""UPDATE sms_history SET status='Blocked',detail=?,segments=0,cents=0 WHERE event=?""",
                   (reason,msg.event))
        if msg.kind=="welcome":
            db.execute("DELETE FROM sms_subscriptions WHERE proof=?",(msg.event,))
        if msg.kind=="invite":
            db.execute("UPDATE invitations SET state='Blocked' WHERE hashed=?",(msg.proof,))
        return False
    db.execute("UPDATE sms_history SET status='Delivery unknown' WHERE event=?",(msg.event,))
    return True


def deliver(registry, msg):
    """One transport for every application SMS. Never retry, including ambiguous results."""
    with registry() as db:
        if not claim(db,msg):
            return "Blocked"
    state, provider, detail = "Delivery unknown", None, ""
    try:
        if not RELEASED:
            return "Blocked"
        response = httpx.post("https://api.telnyx.com/v2/messages",timeout=10,
            headers={"Authorization":"Bearer "+os.environ["TELNYX_API_KEY"].strip()},
            json={"from":msg.line,"to":msg.cell,"type":"SMS","text":msg.text,
                  "messaging_profile_id":os.environ["TELNYX_MESSAGING_PROFILE_ID"].strip()})
        if response.is_success:
            value = response.json()["data"]["id"]
            if isinstance(value,str) and 0<len(value)<=128:
                state, provider = "Accepted by Telnyx", value
        elif 400<=response.status_code<500:
            state, detail = "Rejected by Telnyx", f"HTTP {response.status_code}"
    except (httpx.HTTPError,ValueError,KeyError,TypeError):
        pass
    with registry() as db:
        db.execute("BEGIN IMMEDIATE")
        ref = tag(db,"provider:"+provider) if provider else None
        db.execute("UPDATE sms_history SET status=?,provider=?,detail=? WHERE event=?",
                   (state,ref,detail,msg.event))
        if msg.kind=="welcome" and not provider:
            db.execute("DELETE FROM sms_subscriptions WHERE proof=?",(msg.event,))
        if msg.kind=="invite":
            db.execute("UPDATE invitations SET state=?,provider_id=? WHERE hashed=?",(state,provider,msg.proof))
    return state


def finalized(db, payload):
    provider = payload.get("id")
    if not isinstance(provider,str) or not provider:
        return
    ref = tag(db,"provider:"+provider)
    for recipient in payload.get("to") or []:
        status, cell = FINAL.get(recipient.get("status")), recipient.get("phone_number")
        if not status or not isinstance(cell,str):
            continue
        db.execute("""UPDATE sms_history SET status=? WHERE provider=? AND recipient=?
                      AND status='Accepted by Telnyx'""",(status,ref,tag(db,cell)))
        if status!="Delivered":
            db.execute("""DELETE FROM sms_subscriptions WHERE proof IN (
                SELECT event FROM sms_history WHERE kind='welcome' AND provider=? AND recipient=? AND status=?)""",
                (ref,tag(db,cell),status))
        # Final reports can also arrive for invitations accepted before the upgrade.
        db.execute("""UPDATE invitations SET state=? WHERE provider_id=? AND cell=?
                      AND state='Accepted by Telnyx'""",(status,provider,cell))

"""Interpret authenticated Telnyx webhooks after the normal gallery intake."""
from datetime import datetime
import logging
import os
import re
import sqlite3
import time

from fastapi import HTTPException

if __package__:
    from . import messaging as sms
else:
    import messaging as sms

LOG = logging.getLogger("uvicorn.error")
STOP_COMMANDS = frozenset({"STOP","CANCEL","END","QUIT","UNSUBSCRIBE","STOPALL","STOP ALL",
                           "REVOKE","OPT OUT","OPTOUT","OPT-OUT"})
START_COMMANDS = frozenset({"START","UNSTOP"})
JOIN = "RECEIPTS"


def timestamp(value):
    """Compare provider event times rather than webhook retry times, in microseconds."""
    if value is None:
        return 0
    try:
        instant = datetime.fromisoformat(value)
        if instant.tzinfo is not None:
            return int(instant.timestamp()*1000000)
    except (ValueError, TypeError, OverflowError, OSError):
        pass
    return 0


def handle(db, home, cell, line, p, when, command, accepted):
    db.execute("BEGIN IMMEDIATE")
    event = sms.tag(db,"received:"+p["id"])
    if db.execute("SELECT 1 FROM sms_history WHERE event=?",(event,)).fetchone():
        return
    recipient = sms.tag(db,cell)
    at = timestamp(p.get("received_at") or when)
    now = time.time_ns()//1000
    current = now-900000000 <= at <= now+300000000
    same_profile = bool(p.get("messaging_profile_id") and
                        p["messaging_profile_id"]==os.getenv("TELNYX_MESSAGING_PROFILE_ID","").strip())
    # A STOP always wins, including on the original family number and on mixed media.
    # Profile-wide suppression predates this release and remains authoritative.
    if command in STOP_COMMANDS:
        db.execute("INSERT OR IGNORE INTO sms_stops VALUES(?)",(cell,))
        db.execute("DELETE FROM sms_subscriptions WHERE recipient=?",(recipient,))
        sms.record(db,event,None,cell,"stop","Opted out","All Framelee numbers",at if current else now)
        return
    latest = db.execute("""SELECT max(occurred) FROM sms_history
        WHERE recipient=? AND kind IN ('stop','start')""",(recipient,)).fetchone()[0]
    if command in START_COMMANDS:
        if not same_profile or not current or (latest and at<=latest):
            sms.record(db,event,None,cell,"start","Ignored","Unconfirmed or stale restart",0)
            return
        db.execute("DELETE FROM sms_stops WHERE cell=?",(cell,))
        sms.record(db,event,None,cell,"start","Restarted","No new subscription",at)
        return
    if command=="HELP":
        # The carrier profile owns standalone HELP, STOP and START replies.
        sms.record(db,event,home,cell,"help","Provider managed","No app reply",at)
        return
    if not same_profile or not current or (latest and at<=latest):
        return
    if command==JOIN:
        # A crashed worker may leave a pending welcome without an accepted
        # provider response. Only a fresh request can restart that opt-in.
        db.execute("""DELETE FROM sms_subscriptions WHERE home=? AND recipient=? AND proof IN (
            SELECT event FROM sms_history WHERE kind='welcome'
            AND status IN ('Reserved','Delivery unknown') AND at<?)""",
            (home,recipient,int(time.time())-120))
        if sms.subscribed(db,home,cell,line):
            sms.record(db,event,home,cell,"welcome","Unchanged","Already subscribed",at)
            return
        db.execute("INSERT INTO sms_subscriptions VALUES(?,?,?,?,?,?)",
                   (home,recipient,sms.tag(db,line),event,sms.CONSENT_VERSION,at))
        msg = sms.Message(event,home,line,cell,"welcome",sms.WELCOME,event)
        if not sms.reserve(db,msg,at):
            # No backlog of consent or replies collected while the release is locked.
            db.execute("DELETE FROM sms_subscriptions WHERE proof=?",(event,))
            return
        return msg
    if command=="FRAMELEE HELP":
        msg = sms.Message(event,home,line,cell,"help",sms.HELP)
    elif accepted:
        proof = db.execute("""SELECT s.proof FROM sms_subscriptions s JOIN sms_history h ON h.event=s.proof
                          WHERE s.home=? AND s.recipient=? AND s.line=? AND s.consent=? AND s.since<?
                          AND h.status IN ('Accepted by Telnyx','Delivered')""",
                          (home,recipient,sms.tag(db,line),sms.CONSENT_VERSION,at)).fetchone()
        if not proof:
            return
        msg = sms.Message(event,home,line,cell,"receipt",sms.RECEIPT,proof[0])
    else:
        return
    if sms.reserve(db,msg,at):
        return msg


def send_once(registry, msg):
    try:
        sms.deliver(registry,msg)
    except Exception:
        # Provider or storage outages must not retry or expose the request body.
        LOG.warning("System SMS attempt interrupted. Check delivery history.")


def incoming(registry, tasks, home, p, when, accepted):
    cell, line = p["from"]["phone_number"], p["to"][0]["phone_number"]
    command = " ".join((p.get("text") or "").upper().split())
    if command=="FRAMELEE UPDATES":  # Earlier dashboard drafts used this spelling.
        command = JOIN
    essential = command in STOP_COMMANDS or command in START_COMMANDS
    if not essential and (p.get("media") or command not in (JOIN,"HELP","FRAMELEE HELP")):
        if not accepted or not sms.enabled():
            return
        command = ""
    # Keep legacy international opt-outs even though only +1 recipients are eligible.
    valid = re.fullmatch(r"\+[1-9][0-9]{7,14}",cell) if essential else sms.PHONE.fullmatch(cell)
    if not valid or not p["id"]:
        return
    try:
        with registry() as db:
            msg = handle(db,home,cell,line,p,when,command,accepted)
        if msg and tasks is not None:
            tasks.add_task(send_once,registry,msg)
    except sqlite3.Error:
        if essential:
            raise HTTPException(503,"Please retry this preference change.") from None
        LOG.warning("System SMS unavailable. Gallery intake is unchanged.")

"""Per-frame opt-in for Appstore screens. No implicit migration of earlier photos."""
import hashlib
import hmac
import secrets
import time

from fastapi import HTTPException

TERMS = "2026-12"
AGREE = "FRAMELEE AGREE"
WITHDRAW = "FRAMELEE OFF"


def setup(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS store_salt(id INTEGER PRIMARY KEY CHECK(id=1), salt BLOB NOT NULL);
        INSERT OR IGNORE INTO store_salt VALUES(1,randomblob(32));
        CREATE TABLE IF NOT EXISTS store_authors(
            author TEXT PRIMARY KEY, ticket TEXT NOT NULL, terms TEXT NOT NULL, accepted INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS store_commands(event TEXT PRIMARY KEY, received INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS store_jobs(job INTEGER PRIMARY KEY, author TEXT, ticket TEXT);
        CREATE TABLE IF NOT EXISTS store_media(
            photo TEXT PRIMARY KEY, author TEXT, ticket TEXT, terms TEXT NOT NULL, recorded INTEGER NOT NULL);
        CREATE INDEX IF NOT EXISTS store_media_author ON store_media(author);
        CREATE TABLE IF NOT EXISTS guest_blocks(author TEXT PRIMARY KEY, blocked INTEGER NOT NULL);
    """)


def accepted(request):
    return request.headers.get("X-Framelee-Terms") == TERMS


def author(db, payload, guest):
    # A per-frame keyed tag can match a later opt-out or a blocked guest without
    # keeping another copy of their phone number. Consent is audience-specific.
    number = (payload.get("from") or {}).get("phone_number")
    if not isinstance(number,str) or not number:
        return None
    salt = db.execute("SELECT salt FROM store_salt").fetchone()[0]
    return hmac.digest(salt, (("guest:" if guest else "personal:")+number).encode(), "sha256").hex()


def blocked(db, tag):
    return bool(tag and db.execute("SELECT 1 FROM guest_blocks WHERE author=?", (tag,)).fetchone())


def command(db, payload, tag, text, allowed):
    if not tag or text not in (AGREE, WITHDRAW) or payload.get("media") or len(payload["to"])!=1:
        return
    now = int(time.time())
    # Each provider event belongs to one audience even if a retry arrives
    # after a mode switch or an update to the approved sender list.
    event = hashlib.sha256(payload["id"].encode()).hexdigest()
    if not db.execute("INSERT OR IGNORE INTO store_commands VALUES(?,?)", (event,now)).rowcount:
        return
    if text == WITHDRAW:
        # A later agreement issues a fresh ticket and cannot unhide earlier media.
        db.execute("DELETE FROM store_authors WHERE author=?", (tag,))
    elif allowed:
        db.execute("""INSERT INTO store_authors VALUES(?,?,?,?)
            ON CONFLICT(author) DO UPDATE SET ticket=excluded.ticket,terms=excluded.terms,accepted=excluded.accepted
            WHERE store_authors.terms<>excluded.terms""", (tag,secrets.token_hex(16),TERMS,now))


def queued(db, job, tag, guest):
    receipt = db.execute("SELECT ticket FROM store_authors WHERE author=? AND terms=?", (tag,TERMS)).fetchone()
    if receipt or (guest and tag):
        db.execute("INSERT INTO store_jobs VALUES(?,?,?)", (job,tag,receipt[0] if receipt else None))


def complete(db, job, photo):
    db.execute("""INSERT INTO store_media SELECT ?,author,ticket,?,? FROM store_jobs WHERE job=?""",
               (photo,TERMS,int(time.time()),job))
    db.execute("DELETE FROM store_jobs WHERE job=?", (job,))


def web(db, key, agreed):
    db.execute("DELETE FROM store_media WHERE photo=?", (key,))
    if agreed:
        db.execute("INSERT INTO store_media VALUES(?,NULL,NULL,?,?)", (key,TERMS,int(time.time())))


def edited(db, key, agreed):
    # An editor can narrow, never grant, the original sender's permission.
    if not agreed:
        db.execute("UPDATE store_media SET terms='' WHERE photo=?", (key,))


# Apply before sorting and LIMIT, including for rotated Personal photos. Neither
# cached renders nor direct image requests are an alternate route to old photos.
ELIGIBLE = """SELECT sm.photo FROM store_media sm LEFT JOIN store_authors sa ON sa.author=sm.author
              WHERE sm.terms=? AND (sm.author IS NULL OR (sa.terms=sm.terms AND sa.ticket=sm.ticket))"""


def allows(db, key):
    return bool(db.execute("SELECT 1 WHERE ? IN ("+ELIGIBLE+")", (key,TERMS)).fetchone())


def block_guest(db, key):
    row = db.execute("""SELECT author FROM store_media WHERE photo=? AND author IS NOT NULL
                      AND (photo IN (SELECT id FROM review_queue) OR photo IN (SELECT id FROM business_photos)
                           OR photo IN (SELECT id FROM business_removed))""", (key,)).fetchone()
    if not row:
        raise HTTPException(404,"This guest has no sender record. Reject or remove the photo instead.")
    tag = row[0]
    db.execute("INSERT OR IGNORE INTO guest_blocks VALUES(?,?)",(tag,int(time.time())))
    db.execute("DELETE FROM store_authors WHERE author=?", (tag,))
    db.execute("DELETE FROM guest_jobs WHERE job IN (SELECT job FROM store_jobs WHERE author=?)",(tag,))
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='intake_times'").fetchone():
        db.execute("DELETE FROM intake_times WHERE job IN (SELECT job FROM store_jobs WHERE author=?)",(tag,))
    db.execute("DELETE FROM store_jobs WHERE author=?", (tag,))
    ids = "SELECT photo FROM store_media WHERE author=?"
    db.execute("INSERT OR IGNORE INTO business_removed SELECT * FROM business_photos WHERE id IN ("+ids+")",(tag,))
    db.execute("DELETE FROM business_photos WHERE id IN ("+ids+")",(tag,))
    db.execute("DELETE FROM review_queue WHERE id IN ("+ids+")",(tag,))
    db.execute("DELETE FROM store_media WHERE author=? AND photo NOT IN (SELECT id FROM business_removed)",(tag,))


def quarantined(db, key):
    return bool(db.execute("""SELECT 1 FROM store_media JOIN guest_blocks USING(author)
                          WHERE photo=?""", (key,)).fetchone())

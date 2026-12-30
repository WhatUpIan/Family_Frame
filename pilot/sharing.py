"""Per-frame opt-in for Appstore screens. No implicit migration of earlier photos."""
import hashlib
import hmac
import secrets
import time

from fastapi import HTTPException

TERMS = "2026-12"
FAMILY_TERMS = "family-v1"
AGREE = "FRAMELEE AGREE"
WITHDRAW = "FRAMELEE OFF"
OPTOUTS = "CREATE TABLE IF NOT EXISTS family_optouts(author TEXT PRIMARY KEY, recorded INTEGER NOT NULL)"


def setup(db):
    db.execute(OPTOUTS)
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
        CREATE TABLE IF NOT EXISTS family_agreements(
            actor TEXT NOT NULL, terms TEXT NOT NULL, accepted INTEGER NOT NULL,
            PRIMARY KEY(actor,terms));
        CREATE TABLE IF NOT EXISTS family_decisions(
            photo TEXT PRIMARY KEY, actor TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('owner','member')),
            terms TEXT NOT NULL, decision TEXT NOT NULL CHECK(decision IN ('share','withdraw','decline','review')),
            recorded INTEGER NOT NULL, revision TEXT NOT NULL, author TEXT);
        CREATE INDEX IF NOT EXISTS family_decisions_author ON family_decisions(author);
        CREATE TABLE IF NOT EXISTS family_revisions(photo TEXT PRIMARY KEY, revision TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS family_reviews(
            id TEXT PRIMARY KEY, role TEXT NOT NULL, context TEXT NOT NULL,
            member TEXT NOT NULL, author TEXT NOT NULL, confirm_number INTEGER NOT NULL,
            token TEXT UNIQUE, session TEXT UNIQUE, code TEXT, attempts INTEGER NOT NULL,
            deadline INTEGER NOT NULL, expires INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS family_review_items(
            photo TEXT PRIMARY KEY, review TEXT NOT NULL, revision TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS family_review_selection ON family_review_items(review);
        CREATE TRIGGER IF NOT EXISTS family_release AFTER DELETE ON family_reviews
        BEGIN
            DELETE FROM family_review_items WHERE review=OLD.id;
        END;
        CREATE TABLE IF NOT EXISTS family_future(
            author TEXT PRIMARY KEY, member TEXT NOT NULL, role TEXT NOT NULL, context TEXT NOT NULL,
            terms TEXT NOT NULL, revision TEXT NOT NULL, recorded INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS family_jobs(job INTEGER PRIMARY KEY, member TEXT NOT NULL, grant_id TEXT);
        CREATE TABLE IF NOT EXISTS family_sources(photo TEXT PRIMARY KEY, member TEXT NOT NULL);
        CREATE TRIGGER IF NOT EXISTS family_job_done AFTER DELETE ON store_jobs
        BEGIN
            DELETE FROM family_jobs WHERE job=OLD.job;
        END;

        -- A linked OFF voids pending handoffs, future intake and previous
        -- decisions, including a fresh member selection after an older OFF.
        CREATE TRIGGER IF NOT EXISTS family_stop AFTER INSERT ON family_optouts
        BEGIN
            DELETE FROM family_reviews WHERE author=NEW.author;
            DELETE FROM family_future WHERE author=NEW.author;
            UPDATE family_decisions SET decision='withdraw',recorded=NEW.recorded,
                revision=lower(hex(randomblob(16))) WHERE decision='share' AND
                (author=NEW.author OR photo IN (SELECT photo FROM store_media WHERE author=NEW.author));
        END;
        CREATE TRIGGER IF NOT EXISTS family_pending_stop AFTER DELETE ON store_authors
        WHEN EXISTS (SELECT 1 FROM family_reviews WHERE author=OLD.author)
          OR EXISTS (SELECT 1 FROM family_future WHERE author=OLD.author)
        BEGIN
            INSERT OR REPLACE INTO family_optouts VALUES(OLD.author,strftime('%s','now'));
        END;

        -- Include removed Personal photos and pending downloads. Guest jobs
        -- never use inbox.url, and guest media has its own moderation tables.
        CREATE VIEW IF NOT EXISTS family_ticket_sources AS
            SELECT m.author,m.ticket FROM store_media m WHERE m.author IS NOT NULL
                AND NOT EXISTS (SELECT 1 FROM review_queue WHERE id=m.photo)
                AND NOT EXISTS (SELECT 1 FROM business_photos WHERE id=m.photo)
                AND NOT EXISTS (SELECT 1 FROM business_removed WHERE id=m.photo)
            UNION ALL
            SELECT j.author,j.ticket FROM store_jobs j JOIN inbox i ON i.rowid=j.job
                WHERE j.author IS NOT NULL AND i.url IS NOT NULL;

        -- 4.0 OFF deletes the receipt without knowing about family sharing.
        -- Protect linked ticketless items even through a code-only rollback.
        CREATE TRIGGER IF NOT EXISTS family_receipt_removed AFTER DELETE ON store_authors
        WHEN EXISTS (SELECT 1 FROM family_ticket_sources WHERE author=OLD.author)
          OR EXISTS (SELECT 1 FROM family_decisions WHERE author=OLD.author)
        BEGIN
            INSERT OR REPLACE INTO family_optouts VALUES(OLD.author,strftime('%s','now'));
            UPDATE family_decisions SET decision='withdraw',recorded=strftime('%s','now'),
                revision=lower(hex(randomblob(16))) WHERE decision='share' AND author=OLD.author;
        END;

        -- Deleting and restoring a photo can reuse both its key and its rowid.
        -- Advance its review revision even if there was no grant to invalidate.
        CREATE TRIGGER IF NOT EXISTS family_removed AFTER DELETE ON photos
        BEGIN
            INSERT OR REPLACE INTO family_revisions VALUES(OLD.id,lower(hex(randomblob(16))));
            UPDATE family_decisions SET decision='review',revision=lower(hex(randomblob(16)))
                WHERE photo=OLD.id AND decision='share';
            UPDATE store_media SET terms='' WHERE photo=OLD.id
                AND EXISTS (SELECT 1 FROM family_decisions WHERE photo=OLD.id);
        END;
        CREATE TRIGGER IF NOT EXISTS family_caption AFTER UPDATE OF caption ON photos
        WHEN OLD.caption IS NOT NEW.caption
        BEGIN
            INSERT OR REPLACE INTO family_revisions VALUES(OLD.id,lower(hex(randomblob(16))));
            UPDATE family_decisions SET decision='review',revision=lower(hex(randomblob(16)))
                WHERE photo=OLD.id AND decision='share';
            UPDATE store_media SET terms='' WHERE photo=OLD.id
                AND EXISTS (SELECT 1 FROM family_decisions WHERE photo=OLD.id);
        END;
        CREATE TRIGGER IF NOT EXISTS family_content AFTER UPDATE OF jpeg,sender ON photos
        WHEN OLD.jpeg IS NOT NEW.jpeg OR OLD.sender IS NOT NEW.sender
        BEGIN
            INSERT OR REPLACE INTO family_revisions VALUES(OLD.id,lower(hex(randomblob(16))));
            UPDATE family_decisions SET decision='review',revision=lower(hex(randomblob(16)))
                WHERE photo=OLD.id AND decision='share';
            UPDATE store_media SET terms='' WHERE photo=OLD.id;
        END;
    """)
    # Preserve only proven withdrawals before a failed download or erasure
    # can destroy its last evidence. No grants or old records are changed.
    retain_withdrawals(db)


def retain_withdrawals(db, *, author=None, removed_photo=None):
    if removed_photo is not None:
        # Verified support also processes pre-upgrade copies without the view.
        db.execute(OPTOUTS)
        source, args = "SELECT author,ticket FROM store_media WHERE photo=?", (removed_photo,)
    elif author is not None:
        source, args = "SELECT author,ticket FROM family_ticket_sources WHERE author=?", (author,)
    else:
        source, args = "SELECT author,ticket FROM family_ticket_sources", ()
    db.execute(f"""INSERT OR IGNORE INTO family_optouts
        SELECT s.author,? FROM ({source}) s LEFT JOIN store_authors a ON a.author=s.author
        WHERE s.author IS NOT NULL AND s.ticket IS NOT NULL AND s.ticket IS NOT a.ticket""",
        (int(time.time()), *args))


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


def watch_withdrawal(db, tag):
    # 4.0 signals OFF solely by deleting an author receipt. A dormant row
    # makes that deletion observable without granting any Amazon permission
    # or replacing a real receipt. A later AGREE issues a new ticket.
    if tag:
        db.execute("INSERT OR IGNORE INTO store_authors VALUES(?,?,'',0)", (tag,secrets.token_hex(16)))


def command(db, payload, tag, text, allowed, *, guest):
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
        if not guest:
            # Keep this tombstone for private messages without a legacy ticket,
            # including any queued at the time of withdrawal.
            db.execute("INSERT OR REPLACE INTO family_optouts VALUES(?,?)", (tag,now))
    elif allowed:
        db.execute("""INSERT INTO store_authors VALUES(?,?,?,?)
            ON CONFLICT(author) DO UPDATE SET ticket=excluded.ticket,terms=excluded.terms,accepted=excluded.accepted
            WHERE store_authors.terms<>excluded.terms""", (tag,secrets.token_hex(16),TERMS,now))


def queued(db, job, tag, guest, membership=None):
    receipt = db.execute("SELECT ticket FROM store_authors WHERE author=? AND terms=?", (tag,TERMS)).fetchone()
    if tag and not guest and not receipt:
        retain_withdrawals(db, author=tag)
        watch_withdrawal(db, tag)
    # Retain the keyed source of new Personal messages even without a grant.
    # Old rows with only a display name are deliberately left unattributed.
    if tag:
        db.execute("INSERT INTO store_jobs VALUES(?,?,?)", (job,tag,receipt[0] if receipt else None))
        if not guest and membership:
            member, grant = membership(db, tag)
            if member:
                db.execute("INSERT INTO family_jobs VALUES(?,?,?)", (job,member,grant))


def complete(db, job, photo, *, guest, membership=None):
    db.execute("""INSERT INTO store_media SELECT ?,author,ticket,
               CASE WHEN ticket IS NOT NULL OR ? THEN ? ELSE '' END,? FROM store_jobs WHERE job=?""",
               (photo,guest,TERMS,int(time.time()),job))
    if not guest:
        row = db.execute("""SELECT f.member,f.grant_id,s.author FROM family_jobs f
                            JOIN store_jobs s ON s.job=f.job WHERE f.job=?""", (job,)).fetchone()
        if row:
            member, grant, tag = row
            db.execute("INSERT INTO family_sources VALUES(?,?)", (photo,member))
            # A fresh opt-in cannot authorize an older or still pending job.
            if grant and membership and membership(db, tag) == (member,grant):
                db.execute("""INSERT INTO family_decisions(photo,actor,role,terms,decision,recorded,revision,author)
                    VALUES(?,?,'member',?,'share',?,?,?)""",
                    (photo,member,FAMILY_TERMS,int(time.time()),secrets.token_hex(16),tag))
    db.execute("DELETE FROM store_jobs WHERE job=?", (job,))


def web(db, key, agreed):
    db.execute("DELETE FROM store_media WHERE photo=?", (key,))
    if agreed:
        db.execute("INSERT INTO store_media VALUES(?,NULL,NULL,?,?)", (key,TERMS,int(time.time())))


def edited(db, key, agreed):
    # An editor can narrow, never grant, the original sender's permission.
    if not agreed:
        db.execute("UPDATE store_media SET terms='' WHERE photo=?", (key,))


# A missing or replaced sender ticket is evidence of a prior withdrawal even
# on an older volume without family_optouts. Never infer this from names.
PROTECTED = """SELECT sm.photo FROM store_media sm LEFT JOIN store_authors sa ON sa.author=sm.author
               WHERE sm.author IS NOT NULL AND
               ((sm.ticket IS NOT NULL AND sm.ticket IS NOT sa.ticket) OR
                (sm.ticket IS NULL AND sm.author IN (SELECT author FROM family_optouts)))
               UNION ALL
               SELECT fs.photo FROM family_sources fs LEFT JOIN store_media sm ON sm.photo=fs.photo
               WHERE sm.author IS NULL"""

# A family decision supersedes the Amazon-only receipt, even when it expires.
# New store channels must use only FAMILY_ELIGIBLE. Today's Amazon clients
# also retain their existing scoped grants, including Business assets.
AMAZON_ELIGIBLE = """SELECT sm.photo FROM store_media sm LEFT JOIN store_authors sa ON sa.author=sm.author
                     WHERE sm.terms=? AND (sm.author IS NULL OR (sa.terms=sm.terms AND sa.ticket=sm.ticket))
                     AND NOT EXISTS (SELECT 1 FROM family_decisions d WHERE d.photo=sm.photo)"""
FAMILY_ELIGIBLE = f"""SELECT d.photo FROM family_decisions d JOIN photos p ON p.id=d.photo
                      JOIN family_agreements a ON a.actor=d.actor AND a.terms=d.terms
                      WHERE d.terms='{FAMILY_TERMS}' AND d.decision='share'
                      AND NOT EXISTS (SELECT 1 FROM display_settings WHERE mode='business')
                      AND (d.photo NOT IN ({PROTECTED}) OR
                           (d.role='member' AND EXISTS (SELECT 1 FROM family_sources fs
                            JOIN store_media sm ON sm.photo=fs.photo WHERE fs.photo=d.photo
                            AND fs.member=d.actor AND sm.author=d.author)))"""
ELIGIBLE = AMAZON_ELIGIBLE + " UNION ALL " + FAMILY_ELIGIBLE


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

"""Explicit Personal TV permissions. The gallery owns every household's decisions."""
import hmac
import json
import secrets
import time
from contextlib import closing, contextmanager
from dataclasses import dataclass
from sqlite3 import Connection
from typing import Literal

from fastapi import HTTPException, Request
from pydantic import BaseModel, Field, StrictBool

if __package__:
    from . import business, sharing
else:
    import business, sharing


RULES = ("Share only photos and captions you have permission to show on this family's connected "
         "Framelee TV apps. Respect everyone's privacy and any objection. No abusive or unlawful "
         "content. You can stop sharing without deleting a photo from private screens.")
PERMISSION = "I have permission to share these photos and captions and know of no objection."
VERSION = sharing.FAMILY_TERMS


class Agreement(BaseModel, extra="forbid"):
    context: str = Field(pattern=r"^[0-9a-f]{32}$")
    version: str = Field(min_length=1, max_length=32)


class Photo(BaseModel, extra="forbid"):
    id: str = Field(pattern=r"^[0-9a-f]{48}$")
    revision: str = Field(pattern=r"^[0-9a-f]{32}$")


class Choice(Agreement):
    photos: list[Photo] = Field(min_length=1, max_length=100)
    decision: Literal["share", "withdraw"]
    permission: StrictBool = False


def setup_registry(users):
    # Preserve the distinction between registering an existing login and
    # replacing it, even if an older server performs the reset. Registration
    # inserts the account before retiring the old code. Reset replaces the
    # code and removes the account (if there was one) in one transaction.
    users.executescript("""
        CREATE TABLE IF NOT EXISTS family_owner_epochs(home TEXT PRIMARY KEY, revision TEXT NOT NULL);
        CREATE TRIGGER IF NOT EXISTS family_original_code AFTER INSERT ON original_owner
        BEGIN
            INSERT OR REPLACE INTO family_owner_epochs VALUES('original',lower(hex(randomblob(16))));
        END;
        CREATE TRIGGER IF NOT EXISTS family_owner_code AFTER UPDATE OF owner ON homes
        WHEN NEW.owner IS NOT OLD.owner AND NOT EXISTS (SELECT 1 FROM accounts WHERE principal=NEW.id)
        BEGIN
            INSERT OR REPLACE INTO family_owner_epochs VALUES(NEW.id,lower(hex(randomblob(16))));
        END;
        CREATE TRIGGER IF NOT EXISTS family_owner_account AFTER DELETE ON accounts
        WHEN EXISTS (SELECT 1 FROM homes WHERE id=OLD.principal)
        BEGIN
            INSERT OR REPLACE INTO family_owner_epochs VALUES(OLD.principal,lower(hex(randomblob(16))));
        END;
    """)


def _digest(salt, *fields):
    return hmac.digest(salt, json.dumps(fields).encode(), "sha256").hex()[:32]


def owner_actor(users, db, home, role):
    salt = db.execute("SELECT salt FROM store_salt").fetchone()[0]
    if role == "admin":
        revision = users.execute("SELECT hex(version) FROM admin_version").fetchone()[0]
    else:
        row = users.execute("SELECT revision FROM family_owner_epochs WHERE home=?", (home,)).fetchone()
        revision = row[0] if row else ""
    return _digest(salt, "owner", home, role, revision)


def context(db, home, actor):
    salt = db.execute("SELECT salt FROM store_salt").fetchone()[0]
    settings = db.execute("SELECT mode,revision FROM display_settings").fetchone()
    return _digest(salt, "context", home, actor, settings, VERSION)


def agreed(db, actor):
    return bool(db.execute("SELECT 1 FROM family_agreements WHERE actor=? AND terms=?", (actor,VERSION)).fetchone())


def check_version(version):
    if version != VERSION:
        raise HTTPException(428, "Read the current family sharing rules and try again.")


def accept(db, actor, version):
    check_version(version)
    db.execute("INSERT OR IGNORE INTO family_agreements VALUES(?,?,?)", (actor,VERSION,int(time.time())))


def require_agreement(db, actor):
    if not agreed(db, actor):
        raise HTTPException(428, "Agree to the family sharing rules first.")


def record(db, key, actor, role, decision, *, author=None):
    """Write one checked selection inside the caller's gallery transaction."""
    if decision == "share":
        require_agreement(db, actor)
    else:
        # Narrow the legacy receipt too, so a code rollback honors a stop.
        # Keep its original author and ticket for any later SMS opt-out.
        sharing.edited(db, key, False)
    db.execute("""INSERT OR REPLACE INTO family_decisions
        (photo,actor,role,terms,decision,recorded,revision,author) VALUES(?,?,?,?,?,?,?,?)""",
        (key,actor,role,VERSION,decision,int(time.time()),secrets.token_hex(16),author))


def photos(db, keys=None):
    """Metadata only. Use the same two permission queries as actual playback."""
    where = "WHERE p.id IN ("+",".join("?" for _ in keys)+")" if keys is not None else ""
    salt = db.execute("SELECT salt FROM store_salt").fetchone()[0]
    rows = db.execute(f"""SELECT p.id,coalesce(m.view_id,p.id),p.sender,p.caption,d.role,
        p.id IN ({sharing.AMAZON_ELIGIBLE}), p.id IN ({sharing.FAMILY_ELIGIBLE}),
        p.id IN ({sharing.PROTECTED}), d.revision,r.revision
        FROM photos p LEFT JOIN personal_meta m ON m.photo=p.id
        LEFT JOIN family_decisions d ON d.photo=p.id LEFT JOIN family_revisions r ON r.photo=p.id
        {where} ORDER BY p.rowid DESC""", (sharing.TERMS, *(keys or ())))
    result = []
    for row in rows:
        key, view, sender, caption, role, amazon, family, protected = row[:8]
        member = role == "member"
        shared = bool(amazon or family)
        result.append(dict(id=key, view=view, sender=sender, caption=caption,
                           revision=_digest(salt, "photo", row), shared=shared,
                           scope="family" if family else "amazon" if amazon else "private",
                           member=member, protected=bool(protected),
                           can_share=not (member or family or protected),
                           can_withdraw=shared and not member, can_invite=member or not shared))
    return result


def selection(db, requested):
    expected = {p.id:p.revision for p in requested}
    if len(expected) != len(requested):
        raise HTTPException(400, "Select each photo only once.")
    current = photos(db, expected)
    if len(current) != len(expected) or any(p["revision"] != expected[p["id"]] for p in current):
        raise HTTPException(409, "A selected photo changed. Refresh and review it again.")
    return current


def members(users, home, original):
    if home == "original":
        # The original gallery starts with configured senders. Apply the
        # registry snapshot even if the in-memory map hasn't caught up yet.
        active = original.config["family"].copy()
        for number, name in users.execute("SELECT number,name FROM overrides"):
            if name:
                active[number] = name
            else:
                active.pop(number, None)
        return [dict(number=n,name=v) for n,v in sorted(active.items())]
    return [dict(row) for row in users.execute(
        "SELECT number,name FROM senders WHERE home=? ORDER BY name", (home,))]


@dataclass(frozen=True)
class Owner:
    users: Connection
    db: Connection
    home: str
    actor: str
    context: str


def mount(app, registry, identify, family_id, gallery_for, original):
    @contextmanager
    def owner(request, *, write=False, expected=None):
        # Registry first, like pairing and screen changes. Re-resolve the
        # actual login under lock, including after a long upload conversion.
        begin = "BEGIN IMMEDIATE" if write else "BEGIN"
        with registry() as users:
            users.execute(begin)
            user = identify(users, request)
            home = family_id(user)
            with closing(gallery_for(home).connect()) as db, db:
                db.execute(begin)
                if business.check_view(db, request) != "personal":
                    raise HTTPException(409, "Switch to Personal to manage family sharing.")
                actor = owner_actor(users, db, home, user[0])
                current = context(db, home, actor)
                if write and expected != current:
                    raise HTTPException(409, "Your family or login changed. Refresh to continue.")
                yield Owner(users, db, home, actor, current)

    @app.get("/family")
    def overview(request: Request):
        with owner(request) as page:
            return dict(context=page.context, version=VERSION, agreed=agreed(page.db, page.actor),
                        rules=RULES, permission=PERMISSION, photos=photos(page.db),
                        members=members(page.users, page.home, original), screens=[], invitations=[])

    @app.post("/family/agree")
    def agree(request: Request, body: Agreement):
        with owner(request, write=True, expected=body.context) as page:
            accept(page.db, page.actor, body.version)
        return {"agreed":True}

    @app.post("/family/decide")
    def decide(request: Request, body: Choice):
        with owner(request, write=True, expected=body.context) as page:
            check_version(body.version)
            if body.decision == "share":
                require_agreement(page.db, page.actor)
                if not body.permission:
                    raise HTTPException(403, PERMISSION)
            selected = selection(page.db, body.photos)
            if not all(p["can_"+body.decision] for p in selected):
                raise HTTPException(403, "You cannot make this choice for the selected photos.")
            for photo in selected:
                record(page.db, photo["id"], page.actor, "owner", body.decision)
        return {"ok":True, "count":len(selected)}

    return owner

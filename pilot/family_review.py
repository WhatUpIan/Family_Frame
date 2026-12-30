"""Owner-verified handoff for a reserved selection of Personal photos."""
import base64
import hashlib
import hmac
import io
import re
import secrets
import sqlite3
import time
from contextlib import closing, contextmanager
from typing import Annotated

import qrcode
from fastapi import HTTPException, Request, Response
from pydantic import BaseModel, Field, StrictBool

if __package__:
    from . import business, family_sharing as family, library, sharing
else:
    import business, family_sharing as family, library, sharing


LINK_LIFETIME = 24 * 3600
CODE_LIFETIME = 600
REVIEW_LIFETIME = 1800
ATTEMPTS = 5
TOKEN = r"^[A-Za-z0-9_-]{43}$"
Identifier = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
PhotoId = Annotated[str, Field(pattern=r"^[0-9a-f]{48}$")]


class Invite(family.Agreement):
    member: Identifier
    photos: list[family.Photo] = Field(min_length=1, max_length=100)
    confirm_number: StrictBool = False


class Cancel(BaseModel, extra="forbid"):
    context: Identifier
    id: Identifier


class Verify(Cancel):
    code: str = Field(pattern=r"^[0-9]{6}$")


class Claim(BaseModel, extra="forbid"):
    token: str = Field(pattern=TOKEN)


class Decision(BaseModel, extra="forbid"):
    version: str = Field(min_length=1, max_length=32)
    share: list[PhotoId] = Field(default_factory=list, max_length=100)
    decline: list[PhotoId] = Field(default_factory=list, max_length=100)
    withdraw: list[PhotoId] = Field(default_factory=list, max_length=100)
    agree: StrictBool = False
    permission: StrictBool = False
    future: StrictBool | None = None


def denied():
    raise HTTPException(403, "This review is unavailable. Ask the owner for a new invitation.")


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def code_digest(db, review, code):
    salt = db.execute("SELECT salt FROM store_salt").fetchone()[0]
    return hmac.digest(salt, (review+code).encode(), "sha256").hex()


def reviews(db, condition="1", args=()):
    cursor = db.cursor()
    cursor.row_factory = sqlite3.Row
    return cursor.execute("SELECT * FROM family_reviews WHERE "+condition, args)


def state(row):
    if row["token"]:
        return "waiting"
    return "claimed" if row["code"] else "verified"


def authorities(db, items, members):
    """Use recorded intake membership and decisions, never the displayed sender."""
    keys = [p["id"] for p in items]
    if not keys:
        return {}
    where, args = "", ()
    if len(keys) <= 100:
        where, args = " WHERE p.id IN ("+",".join("?" for _ in keys)+")", keys
    data = db.execute("""SELECT p.id,d.actor,sm.author,s.member FROM photos p
        LEFT JOIN family_decisions d ON d.photo=p.id
        LEFT JOIN store_media sm ON sm.photo=p.id LEFT JOIN family_sources s ON s.photo=p.id"""+where, args)
    provenance = {key:(actor,tag,source) for key,actor,tag,source in data}
    result = {}
    for p in items:
        key = p["id"]
        actor, tag, source = provenance[key]
        # A known tag without an intake epoch cannot establish continuity of
        # membership. Keep any old veto. A name alone conveys no authority.
        result[key] = [m.actor for m in members.values() if p["can_invite"]
                       and (not p["member"] or actor == m.actor)
                       and ((not tag and not source) or (tag == m.author and source == m.actor))]
    return result


def current(users, db, home, row, members):
    """Recheck the entire handoff in the same transaction as its use."""
    member = members.get(row["member"])
    if (not member or member.author != row["author"] or row["deadline"] <= time.time()
            or business.enabled(db)):
        return []
    issuer = family.owner_actor(users, db, home, row["role"])
    if family.context(db, home, issuer) != row["context"]:
        return []
    expected = dict(db.execute("SELECT photo,revision FROM family_review_items WHERE review=?", (row["id"],)))
    items = family.photos(db, expected)
    if not items or len(items) != len(expected) or any(p["revision"] != expected[p["id"]] for p in items):
        return []
    eligible = authorities(db, items, {member.actor:member})
    if not all(eligible.values()):
        return []
    return items


def active(page, members, *, prune=False):
    for row in reviews(page.db).fetchall():
        items = current(page.users, page.db, page.home, row, members)
        if items:
            yield row, items
        elif prune:
            page.db.execute("DELETE FROM family_reviews WHERE id=?", (row["id"],))


def overview(page, original, items):
    members = family.approved(page.users, page.db, page.home, original)
    candidates = authorities(page.db, items, members)
    reserved, invitations = set(), []
    for row, selection in active(page, members):
        reserved.update(p["id"] for p in selection)
        if row["context"] == page.context:
            member = members[row["member"]]
            invitations.append(dict(id=row["id"], name=member.name, number=member.number,
                                    count=len(selection), expires=row["deadline"], state=state(row),
                                    confirm_number=bool(row["confirm_number"])))
    for p in items:
        p["reserved"] = p["id"] in reserved
        p["invite_members"] = [] if p["reserved"] else candidates[p["id"]]
        p["can_invite"] = bool(p["invite_members"])
        if p["reserved"]:
            p["can_share"] = p["can_withdraw"] = False
    return dict(invitations=invitations,
                members=[dict(name=m.name, number=m.number) for m in members.values()],
                member_ids={m.number:m.actor for m in members.values()})


def require_available(page, original, selected):
    members = family.approved(page.users, page.db, page.home, original)
    keys = {p["id"] for p in selected}
    for _, items in active(page, members, prune=True):
        if any(p["id"] in keys for p in items):
            raise HTTPException(403, "A contributor is reviewing a selected photo.")
    return members


def issue(page, original, base, body):
    family.check_version(body.version)
    if not base:
        raise HTTPException(503, "Missing public domain.")
    items = family.selection(page.db, body.photos)
    members = require_available(page, original, items)
    member = members.get(body.member)
    if not member or not all(authorities(page.db, items, {member.actor:member}).values()):
        raise HTTPException(403, "Choose photos this approved family member can review.")
    sharing.watch_withdrawal(page.db, member.author)
    token, review = secrets.token_urlsafe(32), secrets.token_hex(16)
    expires = int(time.time()) + LINK_LIFETIME
    page.db.execute("""INSERT INTO family_reviews
        (id,role,context,member,author,confirm_number,token,attempts,deadline,expires)
        VALUES(?,?,?,?,?,?,?,?,?,?)""",
        (review,page.role,page.context,member.actor,member.author,body.confirm_number,
         digest(token),ATTEMPTS,expires,expires))
    page.db.executemany("INSERT INTO family_review_items VALUES(?,?,?)",
                        ((p["id"],review,p["revision"]) for p in items))
    url = base+"/family-review#"+token
    image = io.BytesIO()
    qrcode.make(url, box_size=8, border=4).convert("RGB").save(image, format="PNG")
    return dict(id=review, url=url, qr=base64.b64encode(image.getvalue()).decode(), expires=expires)


def submit(users, db, home, row, member, items, body):
    family.check_version(body.version)
    private = {p["id"] for p in items if not p["shared"]}
    shared = {p["id"] for p in items if p["shared"]}
    chosen = body.share + body.decline + body.withdraw
    if len(chosen) != len(set(chosen)):
        raise HTTPException(400, "Choose each photo once.")
    if not set(body.share+body.decline) <= private or not set(body.withdraw) <= shared:
        denied()
    if set(body.share+body.decline) != private:
        raise HTTPException(400, "Choose whether to share or decline each private photo.")
    if body.future and not row["confirm_number"]:
        raise HTTPException(403, "The owner must confirm this number first.")
    if body.share or body.future:
        if not body.permission:
            raise HTTPException(403, family.PERMISSION)
        if body.agree:
            family.accept(db, member.actor, body.version)
        family.require_agreement(db, member.actor)
    for choice in ("share","decline","withdraw"):
        for key in getattr(body, choice):
            family.record(db, key, member.actor, "member", choice, author=member.author)
    if body.future is not None:
        # Other open sessions must not reverse this number choice from a
        # stale screen. A new grant never reuses the old queue ticket.
        db.execute("DELETE FROM family_reviews WHERE member=?", (member.actor,))
        db.execute("DELETE FROM family_future WHERE author=?", (member.author,))
        if body.future:
            db.execute("""INSERT INTO family_future VALUES(?,?,?,?,?,?,?)""",
                       (member.author,member.actor,row["role"],row["context"],body.version,
                        secrets.token_hex(16),int(time.time())))
    else:
        db.execute("DELETE FROM family_reviews WHERE id=?", (row["id"],))
    return dict(ok=True, shared=len(body.share), declined=len(body.decline), withdrawn=len(body.withdraw),
                future=bool(family.future(users, db, home, member)))


def mount(app, registry, gallery_for, original, owner, base):
    @contextmanager
    def recipient(credential, *, claim=False, write=False):
        if not re.fullmatch(TOKEN, credential):
            denied()
        column = "token" if claim else "session"
        value = digest(credential)
        with registry() as users:
            users.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            homes = [r[0] for r in users.execute("SELECT id FROM homes")]
            if original:
                homes.insert(0, "original")
            # At most five galleries. Keep all handoff state in the same
            # gallery transaction as the photos, including single-use claims.
            for home in homes:
                with closing(gallery_for(home).connect()) as db, db:
                    if not db.execute(f"SELECT 1 FROM family_reviews WHERE {column}=?", (value,)).fetchone():
                        continue
                    db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                    row = reviews(db, column+"=?", (value,)).fetchone()
                    members = family.approved(users, db, home, original)
                    items = current(users, db, home, row, members) if row else []
                    if not items:
                        denied()
                    yield users, db, home, row, members[row["member"]], items
                    return
        denied()

    @app.post("/family/invite")
    def invite(request: Request, body: Invite):
        with owner(request, write=True, expected=body.context) as page:
            return issue(page, original, base, body)

    @app.post("/family/cancel")
    def cancel(request: Request, body: Cancel):
        with owner(request, write=True, expected=body.context) as page:
            if not page.db.execute("DELETE FROM family_reviews WHERE id=? AND context=?",
                                   (body.id,page.context)).rowcount:
                denied()
        return {"ok":True}

    @app.post("/family/review/claim")
    def claim(body: Claim):
        with recipient(body.token, claim=True, write=True) as (_,db,_,row,_,_):
            session, code = secrets.token_urlsafe(32), f"{secrets.randbelow(1000000):06d}"
            expires = min(row["expires"], int(time.time())+CODE_LIFETIME)
            db.execute("UPDATE family_reviews SET token=NULL,session=?,code=?,deadline=? WHERE id=?",
                       (digest(session),code_digest(db,row["id"],code),expires,row["id"]))
        return dict(session=session, code=code, expires=expires)

    @app.post("/family/verify")
    def verify(request: Request, body: Verify):
        with owner(request, write=True, expected=body.context) as page:
            db = page.db
            row = reviews(db, "id=? AND context=? AND code IS NOT NULL", (body.id,page.context)).fetchone()
            members = family.approved(page.users, db, page.home, original)
            if not row or not current(page.users, db, page.home, row, members):
                denied()
            if hmac.compare_digest(row["code"], code_digest(db,body.id,body.code)):
                expires = min(row["expires"], int(time.time())+REVIEW_LIFETIME)
                db.execute("UPDATE family_reviews SET code=NULL, deadline=? WHERE id=?", (expires,body.id))
                return {"ok":True}
            if row["attempts"] <= 1:
                db.execute("DELETE FROM family_reviews WHERE id=?", (body.id,))
            else:
                db.execute("UPDATE family_reviews SET attempts=attempts-1 WHERE id=?", (body.id,))
        # Raise only after committing the failed attempt.
        raise HTTPException(403, "The code did not match. Check the code or start a new review.")

    @app.get("/family/review/status")
    def status(request: Request):
        with recipient(request.headers.get("X-Framelee-Review","")) as (users,db,home,row,member,items):
            if state(row) != "verified":
                return dict(verified=False, expires=row["deadline"])
            future = bool(family.future(users, db, home, member))
            return dict(verified=True, expires=row["deadline"], version=family.VERSION, rules=family.RULES,
                        permission=family.PERMISSION, agreed=family.agreed(db,member.actor),
                        photos=[dict(id=p["id"],caption=p["caption"],shared=p["shared"]) for p in items],
                        can_enable_future=bool(row["confirm_number"]), future=future,
                        number_suffix=member.number[-4:] if row["confirm_number"] or future else "")

    @app.get("/family/review/thumbnail/{key}")
    def thumbnail(request: Request, key: str):
        with recipient(request.headers.get("X-Framelee-Review","")) as (_,db,_,row,_,items):
            if state(row) != "verified" or not any(p["id"] == key for p in items):
                denied()
            # Only the exact stable ID, never an alternative rotated TV alias.
            image = db.execute("""SELECT p.jpeg,m.turns FROM photos p
                LEFT JOIN personal_meta m ON m.photo=p.id WHERE p.id=?""", (key,)).fetchone()
            return Response(library.photo_view(*image, thumbnail=True), media_type="image/jpeg")

    @app.post("/family/review/decide")
    def decide(request: Request, body: Decision):
        with recipient(request.headers.get("X-Framelee-Review",""), write=True) as data:
            if state(data[3]) != "verified":
                denied()
            return submit(*data, body)

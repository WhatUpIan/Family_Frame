"""Administrator support uses registry facts and aggregate gallery diagnostics."""
import hashlib
import json
import secrets
import sqlite3
import time
from contextlib import contextmanager

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

if __package__:
    from . import access_hold, admin_history, business, displays, invites, library, operations, plans, sharing
else:
    import access_hold, admin_history, business, displays, invites, library, operations, plans, sharing


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    revision: str = Field(pattern=r"^[0-9a-f]{32}$")


class Note(Change):
    text: str = Field(min_length=1, max_length=800)


class Pause(Change):
    paused: bool


def setup(db):
    # Only the original gallery has no homes row. A verified offline removal
    # deletes that secondary household's notes together with its other records.
    db.execute("""CREATE TABLE IF NOT EXISTS customer_notes(
        id INTEGER PRIMARY KEY, home TEXT REFERENCES homes(id) ON DELETE CASCADE,
        text TEXT NOT NULL, created INTEGER NOT NULL)""")
    db.execute("CREATE INDEX IF NOT EXISTS notes_home ON customer_notes(home,id)")


def _revision(*fields):
    return hashlib.sha256(json.dumps(fields).encode()).hexdigest()[:32]


def _notes_revision(db, home):
    key = None if home == "original" else home
    latest = db.execute("SELECT max(id) FROM customer_notes WHERE home IS ?", (key,)).fetchone()[0]
    return _revision(home, latest)


def _household(db, home, original):
    if home == "original" and original is not None:
        return dict(id=home, name="My family", number=original.config["number"], original=True)
    row = db.execute("SELECT id,name,number FROM homes WHERE id=?", (home,)).fetchone()
    if not row or home in ("admin", "original"):
        raise HTTPException(404, "Household not found.")
    return dict(row, original=False)


def _devices(db, home):
    store = {row[0] for row in db.execute("""SELECT d.id FROM devices d JOIN store_devices s
             ON s.device=d.id WHERE d.home=?""", (home,))}
    rows = displays.linked(db, home)
    for row in rows:
        row["channel"] = "Legacy" if row.get("legacy") else "Amazon" if row["id"] in store else "Direct"
    return rows


def _profile(db, home, original, detail, plans_ready):
    result = _household(db, home, original)
    account = db.execute("SELECT email FROM accounts WHERE principal=?", (home,)).fetchone()
    email = account[0] if account else None
    if result["original"] and not account:
        issued = db.execute("SELECT 1 FROM original_owner").fetchone()
        invitation = "Owner code issued" if issued else "Managed by administrator"
    else:
        invitation = invites.status(db,home)["state"]
    # A public form can claim any email. Return references for investigation
    # only. Neither its contents nor the submitter's name establish identity.
    support = [dict(r) for r in db.execute("""SELECT upper(substr(request_id,1,10)) AS reference,
               topic,state,updated FROM inquiries WHERE email=? AND kind='support'
               ORDER BY updated DESC,rowid DESC""", (email,))]
    access = access_hold.status(db, home)
    plan = None
    if plans_ready:
        plan = db.execute("SELECT plan,grandfathered FROM household_plans WHERE home=?", (home,)).fetchone()
    devices = _devices(db, home)
    result.update(email=email, registered=bool(account), invitation=invitation,
                  held=access["held"], revision_hold=access["revision"],
                  plan=plan[0] if plan else None, grandfathered=bool(plan[1]) if plan else None,
                  paired=sum(not s.get("legacy") for s in devices), screen_count=len(devices),
                  open_support=sum(r["state"] in ("new","reviewing") for r in support))
    if detail:
        key = None if home == "original" else home
        notes = [dict(r) for r in db.execute("""SELECT text,created FROM customer_notes
                 WHERE home IS ? ORDER BY id DESC""", (key,))]
        grants = [dict(r) for r in db.execute("""SELECT previous,plan,changed FROM plan_changes
                  WHERE home=? ORDER BY revision DESC LIMIT 10""", (home,))] if plan else []
        result.update(support=support, notes=notes, revision=_notes_revision(db,home), grant_history=grants)
    return result, devices


def _screen_state(db, home, device):
    # Bind the edit to the named device and owner's policy too. Check-in times
    # and incoming photos change frequently and never invalidate a confirmation.
    key = device["id"]
    row = db.execute("""SELECT
        (SELECT revision FROM screen_settings WHERE id=?),
        (SELECT revision FROM display_settings),
        (SELECT blanked FROM screen_pause),
        (SELECT revision FROM screen_admin_pause WHERE id=?),
        (SELECT paused FROM screen_admin_pause WHERE id=?)""", (key,key,key)).fetchone()
    return bool(row[-1]), _revision(home, key, device["name"], device["linked"], device["channel"], *row)


def _totals(db, public):
    where, args = business.guest_filter() if public else ("1", ())
    table = "business_photos" if public else "photos"
    photos, size, approved = db.execute(f"""SELECT count(*),coalesce(sum(length(jpeg)),0),
        count(*) FILTER (WHERE id IN ({sharing.ELIGIBLE})) FROM {table} WHERE {where}""",
        (sharing.TERMS, *args)).fetchone()
    if public:
        queued = db.execute("SELECT count(*) FROM guest_jobs").fetchone()[0]
        pending = db.execute("SELECT count(*) FROM review_queue").fetchone()[0]
    else:
        queued = db.execute("SELECT count(*) FROM inbox WHERE url IS NOT NULL").fetchone()[0]
        pending = 0
    return dict(photos=photos, size=size, amazon_approved=approved, queued=queued, pending=pending)


def _playlist(db, selection, store):
    # Use the player's selection and permission predicates, with no projection
    # of identifiers, captions, thumbnails, senders or album names.
    source, args, _ = library._source(db, selection)
    if store:
        source += " WHERE p.id IN (" + sharing.ELIGIBLE + ")"
        args = (*args, sharing.TERMS)
    return db.execute(f"SELECT count(*) FROM {source}", args).fetchone()[0]


def _diagnose(db, home, devices, detail):
    public = business.enabled(db)
    totals = _totals(db, public)
    all_paused = displays.paused(db)
    promos = business.active_promotions(db) if public and detail and devices else []
    available = {}
    screens = []
    for device in devices:
        key = device["id"]
        seen = db.execute("SELECT seen,platform FROM screen_seen WHERE id=?", (key,)).fetchone()
        profile = displays.details(db,key)
        admin = bool(profile.get("admin_paused"))
        row = dict(device, seen=seen[0] if seen else None, admin_paused=admin, all_paused=all_paused,
                   owner_paused=profile["blanked"])
        if detail:
            store = device["channel"] == "Amazon"
            selection = profile["selection"]
            if (selection,store) not in available:
                if public:
                    count = totals["amazon_approved"] if store else totals["photos"]
                    bonus = sum(not store or sharing.allows(db,k) for k in promos)
                else:
                    count, bonus = _playlist(db,selection,store), 0
                available[selection,store] = min(count, library.MAX_PHOTOS) + bonus
            eligible = available[selection,store]
            reason = "All paused" if all_paused else displays.reason(profile,public)
            if not reason and not eligible:
                reason = ("No photos approved for Amazon" if store and totals["photos"] and not totals["amazon_approved"]
                          else "No eligible slides" if public else "No eligible photos in playlist")
            paired = not device.get("legacy")
            revision = _screen_state(db, home, device)[1] if paired else None
            hours = profile["quiet"]
            row.update(name=profile.get("name",device["name"]), platform=seen[1] if seen else None,
                       audience=profile["audience"], quiet={k:hours[k] for k in ("start","end","zone")} if hours else None,
                       reason=reason, eligible=eligible, can_pause=paired, revision=revision)
        screens.append(row)
    totals.update(available=True, mode="business" if public else "personal",
                  paused=sum(s["admin_paused"] or s["owner_paused"] or all_paused for s in screens),
                  seen=max((s["seen"] for s in screens if s["seen"] is not None), default=None))
    if detail:
        totals["screens"] = screens
    return totals


def _gallery(gallery_for, result, devices, detail):
    try:
        gallery = gallery_for(result["id"])
        with operations.reader(gallery.db, time.monotonic()+.7) as db:
            return _diagnose(db, result["id"], devices, detail)
    except (sqlite3.Error, OSError, KeyError, ValueError, TypeError):
        totals = dict(available=False, mode=None, photos=None, size=None, amazon_approved=None,
                      queued=None, pending=None, paused=None, seen=None)
        if detail:
            totals["screens"] = [dict(device, platform=None, seen=None, audience=None, quiet=None,
                owner_paused=None, all_paused=None, admin_paused=None, reason="Gallery unavailable",
                eligible=None, can_pause=False, revision=None) for device in devices]
        return totals


def mount(app, registry, operator, identify, gallery_for, original):
    @contextmanager
    def records():
        try:
            with registry() as db:
                yield db
        except (sqlite3.Error, OSError, KeyError):
            raise HTTPException(503, "Customer information is temporarily unavailable.") from None

    def read(request, home=None):
        detail = home is not None
        with records() as db:
            db.execute("BEGIN")
            ids = [home] if detail else (["original"] if original is not None else []) + [
                r[0] for r in db.execute("SELECT id FROM homes ORDER BY rowid")]
            try:
                plans.require_ready(db)
                ready = True
            except sqlite3.Error:
                ready = False
            rows = [_profile(db, key, original, detail, ready) for key in ids]
        # Do not hold a registry read lock while waiting for a busy gallery.
        for result, devices in rows:
            result.update(_gallery(gallery_for, result, devices, detail))
        # An owner login in another tab retires the original admin session.
        # Verify it again after the slow part, outside the earlier snapshot.
        with records() as db:
            if identify(db, request)[0] != "admin":
                raise HTTPException(403)
        return rows[0][0] if detail else dict(homes=[r for r, _ in rows])

    @app.get("/admin/customers")
    def directory(request: Request, _=operator):
        return read(request)

    @app.get("/admin/customers/{home}")
    def customer(home: str, request: Request, _=operator):
        return read(request,home)

    def authorize(db, request, home):
        db.execute("BEGIN IMMEDIATE")
        if identify(db,request)[0] != "admin":
            raise HTTPException(403)
        _household(db,home,original)

    @app.post("/admin/customers/{home}/notes")
    def note(home: str, body: Note, request: Request, _=operator):
        text = body.text.strip()
        if not text or any(ord(c)<32 and c not in "\r\n\t" for c in text):
            raise HTTPException(422, "Enter a support note.")
        with records() as db:
            authorize(db, request, home)
            if _notes_revision(db,home) != body.revision:
                raise HTTPException(409, "Notes changed. Refresh before adding another note.")
            db.execute("INSERT INTO customer_notes(home,text,created) VALUES(?,?,?)",
                       (None if home=="original" else home, text, int(time.time())))
            admin_history.record(db,home,"Note added")
            return dict(ok=True, revision=_notes_revision(db,home))

    @app.put("/admin/customers/{home}/screens/{screen}")
    def pause(home: str, screen: str, body: Pause, request: Request, _=operator):
        with records() as db:
            _household(db,home,original)
            # The registry supplies the gallery path, never request data. Attach
            # before BEGIN so pairing, pause and history share one transaction.
            path = gallery_for(home).db
            if path.is_symlink() or not path.is_file():
                raise HTTPException(503, "Gallery unavailable.")
            db.execute("ATTACH DATABASE ? AS playback", (path.absolute().as_uri()+"?mode=rw",))
            authorize(db,request,home)
            device = next((s for s in _devices(db,home) if s["id"] == screen and not s.get("legacy")), None)
            if not device:
                raise HTTPException(404, "That TV is no longer paired with this household.")
            paused, revision = _screen_state(db,home,device)
            if revision != body.revision:
                raise HTTPException(409, "TV settings changed. Refresh before trying again.")
            if paused != body.paused:
                db.execute("""INSERT INTO playback.screen_admin_pause(id,paused,revision) VALUES(?,?,?)
                    ON CONFLICT(id) DO UPDATE SET paused=excluded.paused,revision=excluded.revision""",
                    (screen,body.paused,secrets.token_hex(12)))
                admin_history.record(db,home,"TV paused" if body.paused else "TV resumed",screen)
                revision = _screen_state(db,home,device)[1]
            return dict(ok=True, revision=revision)

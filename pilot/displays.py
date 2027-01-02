"""Screen policy shared by owners, paired TVs and the original Roku."""
import hashlib
import json
import secrets
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

if __package__:
    from . import business, library, pairing
else:
    import business, library, pairing


class Quiet(BaseModel):
    start: str = Field(pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    end: str = Field(pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    zone: str = Field(max_length=64, pattern=r"^[A-Za-z0-9_+/-]+$")

    @model_validator(mode="after")
    def valid(self):
        if self.start == self.end:
            raise ValueError("Choose two different times")
        try:
            ZoneInfo(self.zone)
        except (ValueError, ZoneInfoNotFoundError):
            raise ValueError("Unknown time zone")
        return self


class Control(BaseModel):
    model_config = ConfigDict(extra="forbid")
    context: str = Field(max_length=64)
    blanked: StrictBool


class Profile(Control):
    blanked: StrictBool = False
    name: str = Field(min_length=1, max_length=40)
    revision: str = Field(max_length=24)
    audience: Literal["follow","personal","business"] = "follow"
    quiet: Quiet | None = None
    selection: str | None = Field(default=None, max_length=24)
    style: pairing.Preferences | None = None


def setup(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS screen_settings(
            id TEXT PRIMARY KEY, revision TEXT NOT NULL, profile TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS screen_seen(
            id TEXT PRIMARY KEY, seen INTEGER NOT NULL, platform TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS screen_pause(
            singleton INTEGER PRIMARY KEY CHECK(singleton=1), blanked INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS screen_admin_pause(
            id TEXT PRIMARY KEY, paused INTEGER NOT NULL CHECK(paused IN (0,1)),
            revision TEXT NOT NULL);
    """)


def now():
    return datetime.now(timezone.utc)


def paused(db):
    return db.execute("SELECT 1 FROM screen_pause WHERE blanked=1").fetchone() is not None


def owner_profile(db, screen):
    row = db.execute("SELECT revision,profile FROM screen_settings WHERE id=?", (screen,)).fetchone()
    if row:
        return dict(json.loads(row[1]), revision=row[0])
    return dict(revision="", blanked=False, audience="follow", quiet=None, style=None, selection=None)


def details(db, screen):
    # Include support pauses for playback, preview, owner status and Family TV
    # prompts. Owner writes always start from owner_profile, never this overlay.
    profile = owner_profile(db, screen)
    if screen and db.execute("SELECT 1 FROM screen_admin_pause WHERE id=? AND paused=1", (screen,)).fetchone():
        profile["admin_paused"] = True
    return profile


def reason(profile, public):
    if profile.get("admin_paused"):
        return "Paused by administrator"
    if profile["blanked"]:
        return "Paused"
    if profile["audience"] not in ("follow", "business" if public else "personal"):
        return "Mode locked"
    hours = profile["quiet"]
    if hours:
        try:
            local = now().astimezone(ZoneInfo(hours["zone"])).strftime("%H:%M")
        except (ValueError, ZoneInfoNotFoundError):
            # A time zone removed from the database should never expose photos.
            return "Check time zone"
        start, end = hours["start"], hours["end"]
        if (start <= local < end) if start < end else (local >= start or local < end):
            return "Quiet hours"
    return None


def policy(db, screen):
    config = details(db, screen)
    return paused(db) or bool(reason(config, business.enabled(db))), config["selection"]


def style(db, screen, inherited=None):
    profile = owner_profile(db, screen)
    pref = profile["style"]
    if pref:
        keys = ("layout", "frame", "surround", "caption", "duration")
        return dict(revision=profile["style_revision"], options=[pref[k] for k in keys])
    # A Roku remembers its last applied settings. Send an explicit reset when a
    # screen returns to its defaults and the household has never saved a style.
    if not inherited and profile.get("style_revision"):
        return dict(revision=profile["style_revision"], options=[0]*5)
    return inherited


def check_in(gallery, screen, request):
    # Only the authenticated TV identity chooses a screen. Player hints affect
    # the label, never authorization. No IP address or token is logged here.
    if not screen:
        return
    label = {"fire-tv":"Fire TV", "vizio":"Vizio", "roku":"Roku"}.get(
        request.headers.get("X-Framelee-Player","").lower(),
        "Roku" if screen=="legacy" or screen.startswith("package-") else "TV")
    stamp = int(time.time())
    try:
        with closing(gallery.connect()) as db, db:
            db.execute("PRAGMA busy_timeout=100")
            row = db.execute("SELECT seen FROM screen_seen WHERE id=?", (screen,)).fetchone()
            if not row or stamp - row[0] >= 60:
                db.execute("""INSERT INTO screen_seen VALUES (?,?,?)
                    ON CONFLICT(id) DO UPDATE SET seen=excluded.seen,platform=excluded.platform
                    WHERE screen_seen.seen<=excluded.seen-60""", (screen,stamp,label))
    except sqlite3.OperationalError:
        # Status updates are best effort during another write or low disk space.
        pass


def package_id(hashed):
    # A new package gets its own profile, even when replacing another package
    # for this household. Do not expose any portion of the stored credential.
    return "package-"+hashlib.sha256(("profile:"+hashed).encode()).hexdigest()[:24]


def initialize(gallery, screen, approval=None):
    """A new pairing on a business frame must never switch to family photos."""
    with closing(gallery.connect()) as db, db:
        if approval=="business" or business.enabled(db):
            profile = owner_profile(db, screen)
            if not profile.pop("revision"):
                profile["audience"] = "business"
                db.execute("INSERT OR IGNORE INTO screen_settings VALUES (?,?,?)",
                           (screen,secrets.token_hex(12),json.dumps(profile)))


def linked(db, home):
    screens = pairing.devices(db,home)
    package = db.execute("SELECT tv FROM homes WHERE id=? AND tv IS NOT NULL", (home,)).fetchone()
    if home=="original" or package:
        screens.insert(0,dict(id="legacy" if home=="original" else package_id(package[0]),
                              name="Original Roku" if home=="original" else "Older Roku package",
                              linked=None,legacy=True))
    return screens


def mount(app, household, registry, gallery_for, slides, check_household):
    def check_screen(db, home, screen):
        if not any(row["id"] == screen for row in linked(db,home)):
            raise HTTPException(404, "That TV is no longer connected.")

    def context(db,home):
        settings = db.execute("SELECT mode,revision FROM display_settings").fetchone()
        return hashlib.sha256(json.dumps([home,settings]).encode()).hexdigest()[:32]

    def check_context(db, home, body):
        if context(db,home) != body.context:
            raise HTTPException(409, "Your frame changed. Refresh before editing TV settings.")

    @app.get("/displays")
    def status(request: Request, home=household):
        with registry() as users:
            rows = linked(users,home)
            parent = pairing.style(users,home)
        with closing(gallery_for(home).connect()) as db:
            db.execute("BEGIN")
            all_paused = paused(db)
            public = business.check_view(db,request)=="business"
            for device in rows:
                screen = device["id"]
                profile = details(db, screen)
                last = db.execute("SELECT seen,platform FROM screen_seen WHERE id=?", (screen,)).fetchone()
                device.update(profile)
                device.update(seen=last[0] if last else None, platform=last[1] if last else None,
                              reason="All paused" if all_paused else reason(profile, public))
            return dict(screens=rows, context=context(db,home), blanked=all_paused, style=parent, playlists=library.options(db),
                        default=None if public else library.default_selection(db), business=public)

    @app.put("/displays")
    def pause(body: Control, request: Request, home=household):
        with registry() as users:
            users.execute("BEGIN IMMEDIATE")
            check_household(users, request, home)
            with closing(gallery_for(home).connect()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                check_context(db,home,body)
                db.execute("INSERT OR REPLACE INTO screen_pause VALUES(1,?)", (body.blanked,))
        return dict(blanked=body.blanked)

    @app.put("/displays/{screen}")
    def change(screen: str, body: Profile, request: Request, home=household):
        name = " ".join(body.name.split())
        if not name:
            raise HTTPException(400, "Name this TV.")
        with registry() as users:
            users.execute("BEGIN IMMEDIATE")
            check_household(users, request, home)
            check_screen(users,home,screen)
            with closing(gallery_for(home).connect()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                check_context(db,home,body)
                previous = owner_profile(db,screen)
                if previous["revision"] != body.revision:
                    raise HTTPException(409, "These settings changed. Reopen them and try again.")
                if body.selection not in (None,previous["selection"]) and not any(
                        row["id"]==body.selection for row in library.options(db)):
                    raise HTTPException(409, "That playlist is unavailable. Choose a different one.")
                saved = {k:v for k,v in previous.items() if k not in ("revision","name")}
                saved.update(body.model_dump(exclude={"context","revision","name"},exclude_unset=True))
                if saved["style"] != previous["style"]:
                    saved["style_revision"] = secrets.token_hex(12)
                elif "style_revision" in previous:
                    saved["style_revision"] = previous["style_revision"]
                if screen=="legacy" or screen.startswith("package-"):
                    saved["name"] = name
                else:
                    users.execute("UPDATE devices SET name=? WHERE id=? AND home=?", (name,screen,home))
                db.execute("INSERT OR REPLACE INTO screen_settings VALUES(?,?,?)",
                           (screen,secrets.token_hex(12),json.dumps(saved)))
        return {"ok": True}

    def chosen(home, screen):
        store = False
        if screen:
            with registry() as users:
                check_screen(users,home,screen)
                store = bool(users.execute("SELECT 1 FROM store_devices WHERE device=?", (screen,)).fetchone())
        return gallery_for(home), store

    @app.get("/displays/preview")
    def preview(screen: str="", pair: bool=False, mode: str="", home=household):
        gallery, store = chosen(home,screen)
        return slides.listing(gallery, pair, screen=screen, expected_mode=mode, store=store)

    @app.get("/displays/preview/{key}")
    def preview_image(key: str, screen: str="", layout: str="smart", frame: str="none",
                      bg: str="blur", mode: str="", home=household):
        gallery, store = chosen(home,screen)
        return slides.slide(gallery, key, layout, frame, bg, screen=screen, expected_mode=mode, store=store)

"""Family Frame pilot. Single process, one registry and up to five isolated inboxes."""
import base64
import hashlib
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from contextlib import asynccontextmanager, closing, contextmanager
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

if __package__:
    from . import access_hold, admin_history, costs, customers, family_sharing, plans, store_review
    from .media import Gallery, LOG, require_tables
    from . import slides, pairing, accounts, inventory, invites, business, links, library, displays, inquiries, staff, operations
    from . import family_tv, messaging, sms_events
else:
    import access_hold, admin_history, costs, customers, family_sharing, plans, store_review
    from media import Gallery, LOG, require_tables
    import slides, pairing, accounts, inventory, invites, business, links, library, displays, inquiries, staff, operations
    import family_tv, messaging, sms_events

HERE = Path(__file__).resolve().parent
MAX_HOMES = 5
PHONE = r"^\+1[2-9][0-9]{9}$"
EXISTING_PHONE = r"^\+[1-9][0-9]{7,14}$"


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


class Contact(BaseModel):
    name: str = Field(min_length=1, max_length=32)
    number: str = Field(pattern=PHONE)


class AddSender(Contact):
    only_new: bool = False


class RenameSender(Contact):
    number: str = Field(pattern=EXISTING_PHONE)
    previous: str = Field(min_length=1, max_length=256)


class RemoveSender(BaseModel):
    number: str = Field(pattern=EXISTING_PHONE)
    name: str = Field(min_length=1, max_length=256)
    previous: str | None = Field(default=None, min_length=1, max_length=256)


class Spare(BaseModel):
    number: str = Field(pattern=PHONE)


class Enrollment(BaseModel):
    mode: business.Mode = "personal"
    invite: invites.Invitation | None = None
    inquiry: inquiries.Source | None = None
    name: str = Field(min_length=1,max_length=32)
    number: str | None = Field(default=None,pattern=PHONE)
    source: str = Field(default="manual",pattern="^(manual|pool|telnyx)$")


def build(original=None, storage=None, password=None):
    if original is not None:
        root = storage
        admin = password
        key = original.key
        prefix = "/manage"
    else:
        if any(k in os.environ for k in ("FRAME_DIR", "FRAME_PASSWORD", "TELNYX_NUMBER", "FAMILY")):
            raise RuntimeError("Use the repository root for an existing household")
        root = Path(os.environ["PILOT_DIR"]).resolve()
        if not root.is_dir() or root == Path("/data") or (root / "family.sqlite").exists():
            raise RuntimeError("Mount a dedicated test directory")
        admin = os.environ["PILOT_ADMIN"].strip().encode()
        if len(admin) < 32 or not admin.isascii():
            raise RuntimeError("Set a random 32+ character pilot admin credential")
        key = Ed25519PublicKey.from_public_bytes(base64.b64decode(os.environ["PILOT_PUBLIC_KEY"].strip(), validate=True))
        prefix = ""
    reserved = original.config["number"] if original else None
    domain = os.getenv("RAILWAY_PUBLIC_DOMAIN", "").strip()
    origin, webhook_domain = links.addresses(domain, integrated=original is not None)
    if domain and not origin:
        raise RuntimeError("Invalid Railway domain")
    base = origin + prefix if origin else ""

    registry_path = root / "pilot.sqlite"
    if not registry_path.is_file() and any(path.is_dir() for path in root.iterdir()):
        raise RuntimeError("Missing household registry. Check the storage volume.")

    @contextmanager
    def registry(*, initialize=False):
        mode = "rwc" if initialize else "rw"
        with closing(sqlite3.connect(registry_path.as_uri()+"?mode="+mode, uri=True, timeout=5)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            yield db

    new_registry = not registry_path.exists()
    with registry(initialize=new_registry) as db:
        if not new_registry:
            required = {"homes","senders"}
            if original:
                # Integrated 2.5 and 3.0 registries must retain owner and
                # pairing data, including removals from the original FAMILY.
                required.update({"accounts","sessions","devices","overrides","original_owner"})
            require_tables(db, required)
        db.executescript("""
        CREATE TABLE IF NOT EXISTS homes(
            id TEXT PRIMARY KEY, name TEXT NOT NULL, number TEXT UNIQUE NOT NULL,
            owner TEXT UNIQUE NOT NULL, tv TEXT UNIQUE);
        CREATE TABLE IF NOT EXISTS senders(
            home TEXT REFERENCES homes(id), number TEXT, name TEXT NOT NULL,
            PRIMARY KEY(home,number));
        """)
        pairing.setup(db)
        accounts.setup(db, admin)
        admin_history.setup(db)
        costs.setup(db)
        customers.setup(db)
        access_hold.setup(db)
        family_sharing.setup_registry(db)
        family_tv.setup(db)
        invites.setup(db)
        messaging.setup(db)
        inquiries.setup(db)
        if original:
            with db:
                family_sharing.configured_members(db, original)
            family = original.config["family"]
            for number, name in db.execute("SELECT number,name FROM overrides"):
                if name:
                    family[number] = name
                else:
                    family.pop(number, None)
            original.approvals_loaded = True
        galleries = {}
        for (home,) in db.execute("SELECT id FROM homes"):
            if not (root / home / "photos.sqlite").is_file():
                raise RuntimeError("Missing registered gallery. Check the storage volume.")
            galleries[home] = Gallery(root / home, existing=True)
        try:
            plans.setup(db, galleries, original)
        except sqlite3.Error:
            # Plan data is optional for all existing screens and galleries.
            LOG.error("Household plans incomplete. Check the registry before enrolling new households.")
    if original:
        family_sharing.bind_intake(original, registry, "original", original)
    for home, gallery in galleries.items():
        family_sharing.bind_intake(gallery, registry, home, original)

    publishing = threading.Lock()
    enrollments = threading.Lock()

    def gallery_for(home):
        if home == "original":
            return original
        if home in galleries:
            return galleries[home]
        # A registry reader can see a new row just after SQLite commits it.
        with publishing:
            return galleries[home]

    def provision(db, home, mode):
        directory = root / home
        created = False
        try:
            directory.mkdir(mode=0o700)
            created = True
            gallery = Gallery(directory)
            family_sharing.bind_intake(gallery, registry, home, original)
            if mode == "business":
                with closing(gallery.connect()) as files, files:
                    business.set_mode(files, mode)
            with publishing:
                db.commit()
                galleries[home] = gallery
        except (OSError, sqlite3.Error):
            db.rollback()
            # A failed enrollment must not leave a phantom home in the offline
            # backup inventory. Only undo files created for this new home.
            if created and not db.execute("SELECT 1 FROM homes WHERE id=?", (home,)).fetchone():
                try:
                    for suffix in ("-journal","-wal","-shm",""):
                        (directory / ("photos.sqlite"+suffix)).unlink(missing_ok=True)
                    directory.rmdir()
                except OSError:
                    LOG.error("Check storage after incomplete household setup.")
            raise HTTPException(503,"Could not prepare the gallery. Check storage before trying again.") from None

    def stats(home, request=None):
        with closing(gallery_for(home).connect()) as db:
            db.execute("BEGIN")
            if request is not None:
                check_view(db, request)
            table = business.library(db)
            count, size = db.execute(f"SELECT count(*),coalesce(sum(length(jpeg)),0) FROM {table}").fetchone()
            if table == "business_photos":
                queued = db.execute("SELECT count(*) FROM guest_jobs").fetchone()[0]
                pending = db.execute("SELECT count(*) FROM review_queue").fetchone()[0]
                return dict(mode="business", photos=count, size=size, queued=queued, pending=pending)
            queued = db.execute("SELECT count(*) FROM inbox WHERE url IS NOT NULL").fetchone()[0]
        return dict(mode="personal", photos=count, size=size, queued=queued, pending=0)

    def work(stop):
        while not stop.is_set():
            active = False
            for gallery in list(galleries.values()):
                try:
                    active |= gallery.process()
                except Exception:
                    LOG.error("Could not process pilot inbox. Check storage.")
            if not active:
                stop.wait(1)

    @asynccontextmanager
    async def lifespan(app):
        stop = threading.Event()
        thread = threading.Thread(target=work, args=(stop,), daemon=True)
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join(2)

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    links.mount_phone(app, base)

    @app.exception_handler(RequestValidationError)
    async def invalid_fields(request, error):
        # FastAPI normally echoes invalid inputs, including account credentials.
        return JSONResponse({"detail":"Check your entries and try again."},status_code=422)

    @app.middleware("http")
    async def privacy(request: Request, call_next):
        response = await call_next(request)
        # A disconnected native client still needs to recognize a 401 or 410.
        # Never derive successful playback authority from the channel header.
        if (getattr(request.state,"store",False)
                or (response.status_code >= 400 and request.headers.getlist("X-Framelee-Channel")==["amazon"])):
            response.headers["X-Framelee-Channel"] = "amazon"
        response.headers.update({
            "Cache-Control": "private, no-store",
            "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'self'; img-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
        })
        return response

    @app.get("/")
    def index():
        return links.page(HERE / "index.html", origin, prefix,
                          fragments=("library","venue","displays","security","operations","inbox","family",
                                     "admin","costs","messaging"))

    @app.get("/family-review")
    def review_page():
        # All resources and links on this page stay on this origin. The invitation
        # fragment and review credentials never appear in an HTTP request URL.
        return links.page(HERE / "family-review.html", "", prefix,
                          headers={"X-Robots-Tag":"noindex, nofollow"})

    def include_asset(name):
        @app.get("/"+name)
        def asset():
            media_type = "text/javascript" if name.endswith(".js") else "text/css"
            return FileResponse(HERE / name, media_type=media_type)

    for name in ("ui.js","studio.js","style.css","library.js","library.css","venue.js","venue.css",
                 "displays.js","displays.css","staff.js","staff.css","security.js","security.css",
                 "operations.js","operations.css","inbox.js","inbox.css","removal.js","senders.js",
                 "admin.js","admin.css","costs.js","costs.css","messaging.js","messaging.css",
                 "plans.js","plans.css","family.js","family.css","family-review.js"):
        include_asset(name)

    app.mount("/brand", StaticFiles(directory=HERE / "brand"), name="brand")

    @app.get("/health")
    def health():
        return {"ok": True, "edition": business.EDITION,
                "snapshot_complete": bool(original and (root.parent / "before-2.5" / "complete").is_file())}

    def resolve(value, db, request=None):
        if secrets.compare_digest(value.encode(), admin):
            return "admin", None
        hashed = digest(value)
        if original and db.execute("SELECT 1 FROM original_owner WHERE owner=?", (hashed,)).fetchone():
            return "owner", "original"
        device = db.execute("""SELECT home,id,terms FROM devices LEFT JOIN store_devices
                            ON store_devices.device=devices.id WHERE token=?""", (hashed,)).fetchone()
        if device:
            if request is not None:
                request.state.screen = device["id"]
                request.state.store = device["terms"] is not None
                if not request.state.store and request.headers.get("X-Framelee-Channel")=="amazon":
                    raise HTTPException(403)
            return "tv", device[0]
        row = db.execute("SELECT id,owner FROM homes WHERE owner=? OR tv=?", (hashed,hashed)).fetchone()
        if not row:
            raise HTTPException(401)
        if hashed == row["owner"]:
            access_hold.enforce(db, row["id"])
        if request is not None and hashed != row["owner"]:
            request.state.screen = displays.package_id(hashed)
        return ("owner" if hashed == row["owner"] else "tv"), row["id"]

    def identify(db, request):
        auth = request.headers.get("authorization","")
        if auth.startswith("Bearer "):
            return resolve(auth[7:],db,request)
        if request.headers.get("x-frame")=="portal" and request.cookies.get("ff24"):
            user = accounts.session(db,request,digest)
            expected = request.headers.get("x-frame-context")
            if expected and expected != accounts.principal(user):
                raise HTTPException(412, "Your login changed in another tab. Reload to continue.")
            return user
        raise HTTPException(401)

    def identity(request: Request):
        with registry() as db:
            return identify(db, request)

    accounts.mount(app,registry,identity,resolve,digest,prefix)

    def require(*roles):
        def check(user=Depends(identity)):
            if user[0] not in roles:
                raise HTTPException(403)
            return user[1]
        return Depends(check)

    def family_id(user=Depends(identity)):
        if user[0] == "admin" and original:
            return "original"
        if user[0] != "owner":
            raise HTTPException(403)
        return user[1]

    def frame_number(home):
        if home == "original":
            return reserved
        with registry() as db:
            return db.execute("SELECT number FROM homes WHERE id=?", (home,)).fetchone()[0]

    def check_household(db, request, home):
        if family_id(identify(db, request)) != home:
            raise HTTPException(412, "Your login changed in another tab. Reload to continue.")

    household = Depends(family_id)
    family_owner = family_sharing.mount(app, registry, identify, family_id, gallery_for, original, base)
    family_tv.mount(app, registry, family_owner, gallery_for, digest)
    library.mount(app, household, gallery_for, family_owner)
    business.mount(app, household, gallery_for, frame_number)
    staff.mount(app, household, gallery_for,
                lambda: list(galleries.values()) + ([original] if original else []), base, prefix)
    displays.mount(app, household, registry, gallery_for, slides, check_household)
    pairing.mount(app, registry, household, base, reserved, digest, slides, identify, family_id, gallery_for,
                  check_household)
    owner = require("owner")
    operator = require("admin")

    def current_operator(db, request):
        # A browser login may have changed while waiting on SQLite or Telnyx.
        if identify(db, request)[0] != "admin":
            raise HTTPException(403)

    admin_history.mount(app, registry, operator, current_operator)
    messaging.mount(app, registry, operator, current_operator)
    costs.mount(app, registry, operator, identify, gallery_for, original, webhook_domain)
    customers.mount(app, registry, operator, identify, gallery_for, original)
    access_hold.mount(app, registry, operator, identify)
    reader = require("owner", "tv")
    store_review.mount(app, registry)

    def slide_reader(request: Request):
        # Deliberately narrower than a TV account. No profile, library,
        # phone number, other device, read/write dashboard or messaging access.
        if store_review.device(request, registry, digest):
            request.state.store = True
            return store_review.REVIEW
        role, home = identity(request)
        if role not in ("owner", "tv"):
            raise HTTPException(403)
        return home

    inquiries.mount(app, registry, operator, current_operator)
    operations.mount(app, operator, registry, gallery_for, root, original)
    plans.mount(app, registry, gallery_for, household, operator, original, identify)

    @app.get("/account")
    def account(request: Request, mine: bool=False, user=Depends(identity)):
        role, home = user
        with registry() as db:
            if role == "admin" and mine and original:
                role, home = "owner", "original"
            if role == "admin":
                rows = db.execute("""SELECT id,name,number,tv IS NOT NULL AS issued,
                                  (SELECT count(*) FROM senders WHERE home=homes.id) AS approved
                                  FROM homes ORDER BY rowid""")
                homes = [dict(r) for r in rows]
                if original:
                    homes.insert(0, dict(id="original", name="My family", number=reserved,
                                         issued=True, approved=len(original.config["family"])))
                for entry in homes:
                    # Registry facts remain available even if one gallery goes
                    # offline. Leave owner reads strict and omit invite details.
                    entry["paired"] = len(pairing.devices(db, entry["id"]))
                    try:
                        entry.update(stats(entry["id"]))
                    except (sqlite3.Error, OSError, KeyError):
                        entry.update(status="unavailable", mode=None, photos=None,
                                     size=None, queued=None, pending=None)
                        continue
                    if entry["id"] != "original":
                        entry["invitation"] = invites.status(db, entry["id"])
                return {"role": role, "homes": homes, "limit": MAX_HOMES, "original": bool(original),
                        "spares":inventory.available(db,reserved),"telnyx":inventory.configured(),
                        "sms":messaging.invitations_enabled(db)}
            if role != "owner":
                raise HTTPException(403)
            extra = dict(devices=pairing.devices(db, home), style=pairing.style(db, home), **stats(home, request))
            extra["store_screens"] = bool(db.execute("""SELECT 1 FROM store_devices AS s JOIN devices AS d
                ON d.id=s.device WHERE d.home=? LIMIT 1""", (home,)).fetchone())
            if home == "original":
                return dict(role=role,name="My family",number=reserved,protected=True,
                            receipts_available=messaging.receipts_enabled(db,reserved),
                            senders=[dict(number=n,name=v) for n,v in sorted(family.items())], **extra)
            row = db.execute("SELECT name,number,tv IS NOT NULL AS issued FROM homes WHERE id=?", (home,)).fetchone()
            senders = db.execute("SELECT name,number FROM senders WHERE home=? ORDER BY name", (home,))
            return {"role": role, **dict(row), **extra, "senders": [dict(r) for r in senders],
                    "receipts_available": messaging.receipts_enabled(db,row["number"])}

    @app.post("/inventory/check")
    def check_inventory(request: Request, _=operator):
        candidates = inventory.discover(webhook_domain)
        with registry() as db:
            current_operator(db, request)
            return {"eligible":len(candidates),"available":len(inventory.available(db,reserved,candidates))}

    @app.put("/inventory")
    def reserve(body: Spare, request: Request, _=operator):
        number = body.number
        if not re.fullmatch(PHONE,number):
            raise HTTPException(400,"Use a US number with +1.")
        with registry() as db:
            db.execute("BEGIN IMMEDIATE")
            current_operator(db, request)
            if not inventory.available(db,reserved,[number]):
                raise HTTPException(409,"This number is already assigned.")
            if db.execute("INSERT OR IGNORE INTO spare_numbers VALUES(?)",(number,)).rowcount:
                admin_history.record(db, None, "Spare number added")
        return {"ok":True}

    @app.delete("/inventory")
    def unreserve(body: Spare, request: Request, _=operator):
        number = body.number
        with registry() as db:
            db.execute("BEGIN IMMEDIATE")
            current_operator(db, request)
            if db.execute("DELETE FROM spare_numbers WHERE number=?",(number,)).rowcount:
                admin_history.record(db, None, "Spare number removed")
        return {"ok":True}

    def verified_numbers(body):
        if body and body.method=="telnyx":
            if not invites.enabled() or not body.consent:
                raise HTTPException(409,"Enable Telnyx invitations and confirm consent first.")
            return inventory.discover(webhook_domain)
        return None

    @app.post("/homes/{home}/invite")
    def reinvite(home: str, body: invites.Invitation, request: Request, _=operator):
        verified = verified_numbers(body)
        with registry() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT number FROM homes WHERE id=?", (home,)).fetchone()
            if not row:
                raise HTTPException(404)
            current_operator(db, request)
            access_hold.enforce(db, home)
            with closing(gallery_for(home).connect()) as files:
                personal = not business.enabled(files)
            result = invites.prepare(db,home,row[0],body,base,reserved,digest,verified,personal)
            admin_history.record(db, home, "Invitation prepared")
        return invites.deliver(registry,result,body)

    @app.post("/homes")
    def enroll(contact: Enrollment, request: Request, _=operator):
        if not contact.name.strip():
            raise HTTPException(400,"Enter a household name")
        verified = verified_numbers(contact.invite)
        candidates = None
        if contact.source == "telnyx":
            if not inventory.configured():
                raise HTTPException(409,"Connect Telnyx or add spare numbers first.")
            candidates = verified if verified is not None else inventory.discover(webhook_domain)
        if contact.source == "manual" and (not contact.number or contact.number == reserved):
            raise HTTPException(409,"Enter a dedicated, unassigned number.")
        home, token = secrets.token_hex(16), secrets.token_urlsafe(32)
        # Queue competing enrollments before opening a registry transaction.
        # The other new galleries can take longer than SQLite's busy timeout
        # on a slow volume. Ordinary reads remain available during setup.
        with enrollments, registry() as db:
            db.execute("BEGIN IMMEDIATE")
            current_operator(db, request)
            if db.execute("SELECT count(*) FROM homes").fetchone()[0] >= MAX_HOMES - int(bool(original)):
                raise HTTPException(409, "All five households are enrolled")
            number = contact.number
            if contact.source != "manual":
                free = inventory.available(db,reserved,candidates)
                if not free:
                    raise HTTPException(409,"No unused MMS numbers available. Add a spare first.")
                number = free[0]
            db.execute("DELETE FROM spare_numbers WHERE number=?", (number,))
            try:
                db.execute("INSERT INTO homes VALUES(?,?,?,?,NULL)",
                           (home, contact.name.strip(), number, digest(token)))
            except sqlite3.IntegrityError:
                raise HTTPException(409, "This number already belongs to a household")
            if contact.inquiry:
                if not contact.invite or contact.invite.method!="link":
                    raise HTTPException(400,"Prepare a private link for this access request.")
                inquiries.claim(db,contact.inquiry,home)
            if contact.invite:
                result = invites.prepare(db,home,number,contact.invite,base,reserved,digest,verified,
                                         contact.mode == "personal")
            try:
                plans.enroll(db, home, contact.mode, original)
            except sqlite3.Error:
                raise HTTPException(503, "Could not prepare the plan. Check storage before trying again.") from None
            admin_history.record(db, home, "Household enrolled", contact.mode.title())
            provision(db,home,contact.mode)
        if contact.invite:
            return invites.deliver(registry,result,contact.invite)
        return {"code": token,"number":number}

    @app.post("/homes/{home}/reset")
    def reset(home: str, request: Request, _=operator):
        token = secrets.token_urlsafe(32)
        with registry() as db:
            db.execute("BEGIN IMMEDIATE")
            current_operator(db, request)
            row = db.execute("SELECT tv FROM homes WHERE id=?", (home,)).fetchone()
            if not row:
                raise HTTPException(404)
            access_hold.enforce(db, home)
            # Older clients could reset an owner and silently drop every TV.
            # Serialize against pairing and reject before touching any credential.
            if row["tv"] is not None or db.execute("SELECT 1 FROM devices WHERE home=?", (home,)).fetchone():
                raise HTTPException(409, "A TV is linked. Use owner recovery to keep every screen connected.")
            db.execute("UPDATE homes SET owner=? WHERE id=?", (digest(token), home))
            db.execute("DELETE FROM invitations WHERE home=?", (home,))
            accounts.forget(db,home)
            pairing.cancel_pending(db, home)
            admin_history.record(db, home, "Unlinked owner code reset")
            staff.revoke_all(gallery_for(home))
        return {"code": token}

    if original:
        @app.post("/family-code")
        def family_code(request: Request, _=operator):
            token = secrets.token_urlsafe(32)
            with registry() as db:
                db.execute("BEGIN IMMEDIATE")
                current_operator(db, request)
                accounts.forget(db,"original")
                db.execute("INSERT OR REPLACE INTO original_owner VALUES(1,?)", (digest(token),))
                admin_history.record(db, "original", "Family owner code issued")
            return {"code": token}

    # The original webhook reads the same family mapping. Keep its updates in
    # commit order while SQLite serializes changes from invitation workflows.
    sender_lock = threading.Lock()

    def change_sender(request, home, number, name, *, previous=None, only_new=False):
        if name is not None and not name:
            raise HTTPException(400, "Enter a name")
        with sender_lock, registry() as db:
            db.execute("BEGIN IMMEDIATE")
            check_household(db, request, home)
            with closing(gallery_for(home).connect()) as files:
                check_view(files, request)
                if (previous is not None or only_new) and business.enabled(files):
                    raise HTTPException(409, "Switch to Personal to manage approved senders.")
            if home == "original":
                current = family.get(number)
            else:
                row = db.execute("SELECT name FROM senders WHERE home=? AND number=?", (home, number)).fetchone()
                current = row[0] if row else None
            if previous is not None and current != previous:
                raise HTTPException(409, "This sender changed. Refresh the list and try again.")
            if only_new and current is not None:
                raise HTTPException(409, "This number is already approved. Choose Manage to edit it.")
            if name is not None and current == name:
                return {"ok": True}
            if home == "original":
                db.execute("INSERT OR REPLACE INTO overrides VALUES(?,?)", (number, name))
                db.commit()
                if name is None:
                    family.pop(number, None)
                else:
                    family[number] = name
            elif name is None:
                db.execute("DELETE FROM senders WHERE home=? AND number=?", (home, number))
            else:
                db.execute("INSERT OR REPLACE INTO senders VALUES(?,?,?)", (home, number, name))
        return {"ok": True}

    @app.put("/senders")
    def approve(contact: AddSender, request: Request, home=household):
        return change_sender(request, home, contact.number, contact.name.strip(), only_new=contact.only_new)

    @app.patch("/senders")
    def rename_sender(contact: RenameSender, request: Request, home=household):
        return change_sender(request, home, contact.number, contact.name.strip(), previous=contact.previous)

    @app.post("/senders/remove")
    def remove(contact: RemoveSender, request: Request, home=household):
        return change_sender(request, home, contact.number, None, previous=contact.previous)

    check_view = business.check_view

    def collection(home,request):
        with closing(gallery_for(home).connect()) as db:
            db.execute("BEGIN")
            check_view(db,request)
            rows = db.execute(f"SELECT id,sender,caption FROM {business.library(db)} ORDER BY rowid DESC")
            return {"photos": [dict(id=k, sender=n, caption=c) for k,n,c in rows]}

    @app.get("/changes")
    def changes(request: Request, home=household):
        # Poll metadata only. Reading a JPEG, saving a draft or receiving a TV
        # check-in should never interrupt the current selection or an open edit.
        with closing(gallery_for(home).connect()) as db:
            db.execute("BEGIN")
            check_view(db, request)
            table = business.library(db)
            state = hashlib.sha256(table.encode())
            for row in db.execute(f"SELECT id,sender,caption FROM {table} ORDER BY rowid"):
                state.update(json.dumps(row).encode())
            if table == "photos":
                state.update(library.default_selection(db).encode())
                for source in ("personal_meta","personal_albums"):
                    for row in db.execute(f"SELECT * FROM {source} ORDER BY rowid"):
                        state.update(json.dumps(row).encode())
            return {"revision":state.hexdigest()[:24], "business":table=="business_photos"}

    def original_image(home, key, request):
        with closing(gallery_for(home).connect()) as db:
            db.execute("BEGIN")
            check_view(db,request)
            if not business.enabled(db):
                return Response(library.image(db, key), media_type="image/jpeg")
            row = db.execute(f"SELECT jpeg FROM {business.library(db)} WHERE id=?", (key,)).fetchone()
            if not row:
                raise HTTPException(404)
            return Response(row[0], media_type="image/jpeg")

    if original:
        @app.get("/archive")
        def archive(request: Request,_=operator):
            return collection("original",request)

        @app.get("/archive/{photo}")
        def archived_image(photo: str, request: Request, _=operator):
            return original_image("original", photo, request)

    @app.get("/slides")
    def frames(request: Request, pair: bool = False, home=Depends(slide_reader)):
        if home is store_review.REVIEW:
            return store_review.listing()
        gallery = gallery_for(home)
        screen = getattr(request.state, "screen", None)
        displays.check_in(gallery,screen,request)
        result = slides.listing(gallery, pair, screen=screen, store=getattr(request.state,"store",False))
        with registry() as users, closing(gallery.connect()) as db:
            if screen and getattr(request.state,"store",False) and family_tv.capable(request):
                family_tv.slides(users, db, home, screen, digest(request.headers["authorization"][7:]), result)
            inherited = pairing.style(users,home)
            result["style"] = displays.style(db,screen,inherited)
        return result

    @app.get("/slide/{photo}")
    def view(photo: str, request: Request, layout: str="smart", frame: str="none", bg: str="blur", home=Depends(slide_reader)):
        if home is store_review.REVIEW:
            return store_review.sample(photo)
        return slides.slide(gallery_for(home), photo, layout, frame, bg, screen=getattr(request.state,"screen",None),
                            store=getattr(request.state,"store",False))

    @app.get("/feed")
    def feed(request: Request, home=reader, user=Depends(identity)):
        if user[0] == "tv":
            displays.check_in(gallery_for(home),request.state.screen,request)
            return slides.listing(gallery_for(home), False, full_personal=True, screen=request.state.screen,
                                  store=getattr(request.state,"store",False))
        return collection(home,request)

    @app.get("/image/{photo}")
    def image(photo: str, request: Request, home=reader, user=Depends(identity)):
        if user[0] == "tv":
            return slides.tv_image(gallery_for(home), photo, screen=request.state.screen,
                                   store=getattr(request.state,"store",False))
        return original_image(home, photo, request)

    def tables(db):
        return ("business_photos", "business_removed") if business.enabled(db) else ("photos", "removed")

    @app.delete("/image/{photo}")
    def delete(photo: str, request: Request, home=household):
        with closing(gallery_for(home).connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            check_view(db,request)
            photos, trash = tables(db)
            db.execute(f"CREATE TABLE IF NOT EXISTS {trash}(id TEXT PRIMARY KEY,sender TEXT,caption TEXT,jpeg BLOB)")
            if not db.execute(f"INSERT INTO {trash} SELECT * FROM {photos} WHERE id=?", (photo,)).rowcount:
                raise HTTPException(404)
            db.execute(f"DELETE FROM {photos} WHERE id=?", (photo,))
        return {"ok": True}

    def removed_table(db):
        _, trash = tables(db)
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (trash,)).fetchone():
            return trash

    @app.get("/removed")
    def removed(request: Request,details: bool=False,home=household):
        with closing(gallery_for(home).connect()) as db:
            db.execute("BEGIN")
            check_view(db,request)
            trash = removed_table(db)
            photos = [dict(id=k,sender=n,caption=c) for k,n,c in db.execute(
                f"SELECT id,sender,caption FROM {trash} ORDER BY rowid DESC")] if trash else []
            if details:
                lifetime = business.expiry_hours(db) if trash == "business_removed" else None
                if trash == "business_removed":
                    known = dict(db.execute("""SELECT m.photo,b.author IS NOT NULL FROM store_media m
                        LEFT JOIN guest_blocks b ON b.author=m.author JOIN business_removed r ON r.id=m.photo
                        WHERE m.author IS NOT NULL"""))
                    for photo in photos:
                        key = photo["id"]
                        photo.update(can_block=key in known and not known[key], blocked=bool(known.get(key)))
                return dict(photos=photos,lifetime=lifetime)
            return photos

    @app.get("/removed/{photo}")
    def removed_photo(photo: str, request: Request, thumbnail: bool=False, home=household):
        with closing(gallery_for(home).connect()) as db:
            db.execute("BEGIN")
            check_view(db,request)
            trash = removed_table(db)
            if not trash:
                raise HTTPException(404)
            row = db.execute(f"SELECT jpeg FROM {trash} WHERE id=?", (photo,)).fetchone()
            if not row:
                raise HTTPException(404)
            rotation = db.execute("SELECT turns FROM personal_meta WHERE photo=?", (photo,)).fetchone() \
                if trash=="removed" else None
        jpeg = library.photo_view(row[0], rotation[0] if rotation else 0, thumbnail=thumbnail)
        return Response(jpeg,media_type="image/jpeg")

    @app.post("/restore/{photo}")
    def restore(photo: str, request: Request, lifetime: int | None=None, home=household):
        with closing(gallery_for(home).connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            check_view(db,request)
            photos, trash = tables(db)
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (trash,)).fetchone():
                raise HTTPException(404)
            if trash=="business_removed" and business.sharing.quarantined(db,photo):
                raise HTTPException(409,"This guest was blocked. Their photos cannot be restored.")
            if not db.execute(f"INSERT INTO {photos} SELECT * FROM {trash} WHERE id=?", (photo,)).rowcount:
                raise HTTPException(404)
            if not db.execute(f"DELETE FROM {trash} WHERE id=?", (photo,)).rowcount:
                raise HTTPException(404)
            # Older clients restore indefinitely. The new confirmation shows
            # the exact guest lifetime and must match the policy at commit.
            if lifetime is not None:
                if photos!="business_photos" or lifetime!=business.expiry_hours(db):
                    raise HTTPException(409,"Guest lifetime changed. Refresh the gallery and review this photo again.")
                business.start_lifetime(db,photo,lifetime)
        return {"ok": True}

    @app.delete("/roku")
    def revoke(request: Request, home=owner):
        with registry() as db:
            db.execute("BEGIN IMMEDIATE")
            check_household(db, request, home)
            db.execute("UPDATE homes SET tv=NULL WHERE id=?", (home,))
        return {"ok": True}

    @app.post("/roku")
    def package(request: Request, home=owner):
        if home == "original":
            raise HTTPException(403)
        if not base:
            raise HTTPException(409, "Generate a pilot Railway domain first")
        token = secrets.token_urlsafe(36)
        with registry() as db:
            db.execute("BEGIN IMMEDIATE")
            check_household(db, request, home)
            number = db.execute("SELECT number FROM homes WHERE id=?", (home,)).fetchone()[0]
            body = slides.package(dict(number=number, url=base, token=token))
            displays.initialize(gallery_for(home),displays.package_id(digest(token)))
            db.execute("UPDATE homes SET tv=? WHERE id=?", (digest(token), home))
        return Response(body, media_type="application/zip",
                        headers={"Content-Disposition": 'attachment; filename="FamilyFrame-Pilot.zip"'})

    def route(body, stamp, signature, tasks=None, original_accepted=False):
        try:
            if abs(time.time() - int(stamp)) > 300:
                raise ValueError
            key.verify(base64.b64decode(signature, validate=True), stamp.encode() + b"|" + body)
        except (ValueError, InvalidSignature):
            raise HTTPException(403)
        try:
            event = json.loads(body)["data"]
            if event["event_type"] == "message.finalized":
                with registry() as db:
                    db.execute("BEGIN IMMEDIATE")
                    messaging.finalized(db,event["payload"])
            if event["event_type"] != "message.received":
                return
            p = event["payload"]
            if len(p["to"]) != 1:
                return
            to, sender = p["to"][0]["phone_number"], p["from"]["phone_number"]
            if not all(isinstance(x, str) for x in (to, sender, p["id"])):
                raise ValueError
        except (KeyError, ValueError, TypeError, AttributeError):
            raise HTTPException(400)
        if to == reserved:
            sms_events.incoming(registry,tasks,"original",p,event.get("occurred_at"),original_accepted)
            return
        with registry() as db:
            row = db.execute("""SELECT h.id,s.name FROM homes h LEFT JOIN senders s
                                ON h.id=s.home AND s.number=? WHERE h.number=?""", (sender, to)).fetchone()
        if row:
            accepted = gallery_for(row["id"]).queue(p, row["name"])
            sms_events.incoming(registry,tasks,row["id"],p,event.get("occurred_at"),accepted)

    app.state.route = route

    @app.post("/pilot/inbound", status_code=204)
    async def receive(request: Request, tasks: BackgroundTasks):
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > 256000:
                raise HTTPException(413)
        await run_in_threadpool(route, bytes(body), request.headers.get("telnyx-timestamp",""),
                                request.headers.get("telnyx-signature-ed25519",""),tasks)

    return app

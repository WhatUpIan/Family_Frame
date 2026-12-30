"""Per-household Personal library. The existing photos and removed tables stay intact."""
import asyncio
import hashlib
import io
import json
import os
import secrets
import shutil
import threading
from contextlib import closing, contextmanager
from typing import Annotated
from zipfile import ZipFile, ZipInfo

from fastapi import Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from PIL import Image
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

if __package__:
    from . import business, capacity, family_sharing, media, sharing
else:
    import business, capacity, family_sharing, media, sharing

MAX_ALBUMS = 100
MAX_PHOTOS = 100  # Roku requests up to 100 photos per slideshow.
MAX_EXPORT_BYTES = 40 * 1024**2
EXPORT_CHUNK = 128 * 1024


def setup(db):
    # Photo metadata survives the existing reversible move to "removed".
    db.executescript("""
        CREATE TABLE IF NOT EXISTS personal_meta(
            photo TEXT PRIMARY KEY, favorite INTEGER NOT NULL DEFAULT 0,
            turns INTEGER NOT NULL DEFAULT 0, view_id TEXT UNIQUE);
        CREATE TABLE IF NOT EXISTS personal_albums(
            id TEXT PRIMARY KEY, name TEXT NOT NULL, folded TEXT UNIQUE NOT NULL,
            version TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS personal_members(
            album TEXT NOT NULL, photo TEXT NOT NULL, position INTEGER NOT NULL,
            PRIMARY KEY(album,photo), UNIQUE(album,position));
        CREATE TABLE IF NOT EXISTS personal_default(
            singleton INTEGER PRIMARY KEY CHECK(singleton=1), selection TEXT NOT NULL);
    """)


def default_selection(db):
    row = db.execute("SELECT selection FROM personal_default").fetchone()
    return row[0] if row else ""


def options(db):
    if business.enabled(db):
        return []
    return [dict(id="", name="All photos"), dict(id="favorites", name="Favorites")] + [
        dict(id=k, name=name) for k, name in db.execute(
            "SELECT id,name FROM personal_albums ORDER BY folded")]


def _source(db, selection):
    """Use identical membership rules for the playlist and every image/cache hit."""
    if selection is None:
        selection = default_selection(db)
    source = "photos p LEFT JOIN personal_meta m ON m.photo=p.id"
    if selection == "":
        return source, (), "p.rowid DESC"
    if selection == "favorites":
        return "photos p JOIN personal_meta m ON m.photo=p.id AND m.favorite=1", (), "p.rowid DESC"
    # An unavailable or deleted album must never fall back to the full archive.
    return (source + " JOIN personal_members i ON i.photo=p.id AND i.album=?"
            " JOIN personal_albums a ON a.id=i.album", (selection,), "i.position")


def personal_rows(db, pair, full_personal=False, selection=None, store=False):
    if business.enabled(db):
        return []
    source, args, order = _source(db, selection)
    if store:
        source += " WHERE p.id IN ("+sharing.ELIGIBLE+")"
        args = (*args,sharing.TERMS)
    col = ",substr(p.jpeg,1,2048),coalesce(m.turns,0)" if pair else ""
    limit = "" if full_personal else " LIMIT 100"
    return db.execute(f"""SELECT coalesce(m.view_id,p.id),p.sender,p.caption{col}
                          FROM {source} ORDER BY {order}{limit}""", args).fetchall()


def allowed(db, key, selection=None, store=False):
    if business.enabled(db):
        return False
    source, args, _ = _source(db, selection)
    if store:
        source += " JOIN ("+sharing.ELIGIBLE+") permitted ON permitted.photo=p.id"
        args = (*args,sharing.TERMS)
    return db.execute(f"""SELECT 1 FROM {source}
        WHERE p.id=coalesce((SELECT photo FROM personal_meta WHERE view_id=?),?)
        AND coalesce(m.view_id,p.id)=?""", (*args, key, key, key)).fetchone() is not None


def image(db, key, *, thumbnail=False):
    """Accept stable dashboard keys or current TV keys. TVs check allowed() first."""
    if business.enabled(db):
        raise HTTPException(404)
    row = db.execute("""SELECT p.jpeg,m.turns FROM photos p LEFT JOIN personal_meta m ON m.photo=p.id
        WHERE p.id=coalesce((SELECT photo FROM personal_meta WHERE view_id=?),?)""", (key,key)).fetchone()
    if not row:
        raise HTTPException(404)
    return photo_view(*row, thumbnail=thumbnail)


def photo_view(jpeg, turns, *, thumbnail=False):
    """Produce an owner preview without rewriting the saved original."""
    if not turns and not thumbnail:
        return jpeg
    try:
        with Image.open(io.BytesIO(jpeg), formats=["JPEG"]) as source:
            target = io.BytesIO()
            if thumbnail:
                source.thumbnail((320, 320))
            view = source.rotate(-90 * turns, expand=True) if turns else source
            view.save(target, "JPEG", quality=80 if thumbnail else 92)
            return target.getvalue()
    except (OSError, ValueError, Image.DecompressionBombError):
        raise HTTPException(422, "Unreadable photo.") from None


class PhotoEdit(BaseModel, extra="forbid"):
    # Apply only explicitly supplied fields, so clearing a caption is unambiguous.
    caption: str = Field(default="", max_length=100)
    turns: int = Field(default=0, strict=True, ge=0, le=3)
    favorite: bool = Field(default=False, strict=True)
    version: str | None = Field(default=None, max_length=48)


def _edit(db, key, edits, agreed=False):
    changes = edits.model_dump(exclude_unset=True, exclude={"version"})
    if not changes:
        raise HTTPException(422, "Choose a change to save.")
    row = db.execute("""SELECT p.caption,coalesce(m.favorite,0),coalesce(m.turns,0),m.view_id
                        FROM photos p LEFT JOIN personal_meta m ON m.photo=p.id
                        WHERE p.id=?""", (key,)).fetchone()
    if not row:
        raise HTTPException(404)
    old_caption, old_favorite, old_turns, view = row
    if edits.version is not None and edits.version != (view or key):
        raise HTTPException(409, "This photo changed while you were editing. Refresh and try again.")
    caption = " ".join(edits.caption.split()) if "caption" in changes else old_caption
    favorite = bool(changes.get("favorite", old_favorite))
    turns = changes.get("turns", old_turns)
    if caption != old_caption:
        db.execute("UPDATE photos SET caption=? WHERE id=?", (caption, key))
        sharing.edited(db,key,agreed)
    # Roku detects new content by ID. The original key still addresses the stable
    # photo in the dashboard, its saved JPEG, and all of its album memberships.
    if (caption, turns) != (old_caption, old_turns):
        view = secrets.token_hex(24)
    db.execute("""INSERT INTO personal_meta(photo,favorite,turns,view_id) VALUES(?,?,?,?)
                  ON CONFLICT(photo) DO UPDATE SET favorite=excluded.favorite,
                  turns=excluded.turns, view_id=excluded.view_id""", (key,favorite,turns,view))
    return dict(id=key, caption=caption, favorite=favorite, turns=turns, view=view or key)


PhotoKey = Annotated[str, Field(pattern=r"^[0-9a-f]{48}$")]


class SelectedPhotos(BaseModel, extra="forbid"):
    photos: list[PhotoKey] = Field(min_length=1, max_length=MAX_PHOTOS)


class Favorites(SelectedPhotos):
    favorite: bool = Field(strict=True)


class PhotoExport(SelectedPhotos):
    captions: bool = Field(default=False, strict=True)


class Album(BaseModel, extra="forbid"):
    name: str = Field(max_length=60)
    photos: list[PhotoKey] = Field(max_length=MAX_PHOTOS)
    version: str | None = Field(default=None, max_length=24)


class Selection(BaseModel, extra="forbid"):
    selection: str = Field(max_length=24)
    previous: str | None = Field(default=None, max_length=24)


def _albums(db, key=None):
    result = {}
    rows = db.execute("""SELECT a.id,a.name,a.version,i.photo,p.id FROM personal_albums a
        LEFT JOIN personal_members i ON i.album=a.id LEFT JOIN photos p ON p.id=i.photo
        WHERE ? IS NULL OR a.id=? ORDER BY a.folded,i.position""", (key,key))
    for k, name, version, member, active in rows:
        if k not in result:
            result[k] = dict(id=k, name=name, version=version, photos=[], removed=0)
        if active is not None:
            result[k]["photos"].append(active)
        elif member is not None:
            result[k]["removed"] += 1
    for album in result.values():
        # Include visibility so a restore on another phone invalidates old drafts.
        revision = album["version"] + "".join(album["photos"])
        album["version"] = hashlib.sha256(revision.encode()).hexdigest()[:24]
    return list(result.values())


def _check_album(db, key, version):
    found = _albums(db, key)
    if not found:
        raise HTTPException(404, "That album is no longer available.")
    if version != found[0]["version"]:
        raise HTTPException(409, "This album changed while you were editing. Refresh and try again.")


def _check_members(db, members):
    if len(set(members)) != len(members):
        raise HTTPException(400, "Select each photo only once.")
    if members:
        slots = ",".join("?" for _ in members)
        count = db.execute(f"SELECT count(*) FROM photos WHERE id IN ({slots})", members).fetchone()[0]
        if count != len(members):
            raise HTTPException(404, "A selected photo is no longer available. Refresh your gallery.")


def _write_zip(db, body, target):
    """Validate and copy from one snapshot before sending any response bytes."""
    _check_members(db, body.photos)
    slots = ",".join("?" for _ in body.photos)
    # Captions are limited to 100 characters at ingest. Let JSON escape control
    # characters, including NUL, without shortening the saved text in SQLite.
    caption = "caption" if body.captions else "NULL"
    rows = db.execute(f"""SELECT id,rowid,length(jpeg),{caption}
        FROM photos WHERE id IN ({slots})""", body.photos)
    items = {key:(row, size, text) for key,row,size,text in rows}
    if any(not size for _,size,_ in items.values()):
        raise HTTPException(404, "A selected photo is unavailable. Refresh your gallery.")
    too_large = "This ZIP would exceed 40 MB. Choose fewer photos and try again."
    if sum(size for _,size,_ in items.values()) > MAX_EXPORT_BYTES:
        raise HTTPException(413, too_large)

    # JPEGs are already compressed. Read in chunks, use fixed names and never
    # include record keys, senders, household details or source filenames.
    labels = {}
    with ZipFile(target, "w") as archive:
        for index, key in enumerate(body.photos, 1):
            row, _, text = items[key]
            name = f"{index:03}.jpg"
            with db.blobopen("photos","jpeg",row,readonly=True) as source, archive.open(ZipInfo(name),"w") as dest:
                shutil.copyfileobj(source,dest,EXPORT_CHUNK)
            if body.captions:
                labels[name] = text or ""
        if labels:
            archive.writestr(ZipInfo("captions.json"), json.dumps(labels,ensure_ascii=False,indent=2))
    size = target.tell()
    if size > MAX_EXPORT_BYTES:  # Include the ZIP directory and optional captions.
        raise HTTPException(413, too_large)
    target.seek(0)
    return size


async def _send_zip(target):
    while chunk := target.read(EXPORT_CHUNK):
        yield chunk


def _save_album(db, body, key=None):
    name = " ".join(body.name.split())
    folded = name.casefold()
    if not name or folded in ("all photos", "favorites"):
        raise HTTPException(400, "Give the album a name other than All photos or Favorites.")
    if db.execute("SELECT 1 FROM personal_albums WHERE folded=? AND id<>?", (folded,key or "")).fetchone():
        raise HTTPException(409, "An album already has this name. Choose another.")
    members = body.photos.copy()
    _check_members(db, members)
    if key is None:
        if db.execute("SELECT count(*) FROM personal_albums").fetchone()[0] >= MAX_ALBUMS:
            raise HTTPException(409, "This frame holds up to 100 albums.")
        key = secrets.token_hex(12)
    else:
        _check_album(db, key, body.version)
        # Keep the slots of temporarily removed photos, including during a reorder.
        for photo, position in db.execute("""SELECT i.photo,i.position FROM personal_members i
            LEFT JOIN photos p ON p.id=i.photo WHERE i.album=? AND p.id IS NULL ORDER BY i.position""", (key,)):
            members.insert(position, photo)
        if len(members) > MAX_PHOTOS:
            raise HTTPException(400, "Albums hold 100 photos, including temporarily removed photos.")
        db.execute("DELETE FROM personal_members WHERE album=?", (key,))
    db.execute("""INSERT INTO personal_albums VALUES(?,?,?,?)
                  ON CONFLICT(id) DO UPDATE SET name=excluded.name, folded=excluded.folded,
                  version=excluded.version""", (key,name,folded,secrets.token_hex(12)))
    db.executemany("INSERT INTO personal_members VALUES(?,?,?)",
                   ((key,photo,index) for index,photo in enumerate(members)))
    return _albums(db, key)[0]


def _context(gallery, db):
    # A form or batch opened before a sign-in or mode change must stop safely.
    row = db.execute("SELECT revision FROM display_settings").fetchone()
    return hashlib.sha256(f"{gallery.db}:{row[0] if row else ''}".encode()).hexdigest()[:24]


@contextmanager
def _personal(gallery, write=False, context=None):
    with closing(gallery.connect()) as db, db:
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        if business.enabled(db) or (context is not None and context != _context(gallery, db)):
            # Match the portal's stale-mode response so it closes obsolete drafts.
            raise HTTPException(409, "Gallery mode changed. Refresh to continue.")
        yield db


def _limit():
    try:
        return max(0, int(os.getenv("FRAME_PERSONAL_UPLOAD_MB", "1024"))) * 1024**2
    except ValueError:
        return 0


def _used(db):
    size = db.execute("SELECT coalesce(sum(length(jpeg)),0) FROM photos").fetchone()[0]
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='removed'").fetchone():
        size += db.execute("SELECT coalesce(sum(length(jpeg)),0) FROM removed").fetchone()[0]
    return size


def _start(gallery, context):
    with _personal(gallery, context=context) as db:
        return _context(gallery, db)


def _save(gallery, raw, context, agreed=False, family=None):
    try:
        jpeg = media.normalize(raw)
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise HTTPException(400, "Choose a readable JPEG, PNG or WebP. Try a smaller photo.") from None
    key = secrets.token_hex(24)
    def insert(db):
        if _used(db) + len(jpeg) > _limit():
            raise HTTPException(507, "This frame has reached its upload limit. Contact your frame organizer.")
        if not capacity.available(gallery, len(jpeg)):
            raise HTTPException(507, "Storage is low. Contact your frame organizer.")
        db.execute("INSERT INTO photos VALUES(?, 'Family upload', '', ?)", (key, jpeg))
        sharing.web(db,key,agreed)
    if family is None:
        with _personal(gallery, True, context) as db:
            insert(db)
    else:
        with family as page:
            if context != _context(gallery, page.db):
                raise HTTPException(409, "Gallery mode changed. Refresh to continue.")
            insert(page.db)
            family_sharing.record(page.db, key, page.actor, "owner", "share")
    return {"id": key}


def mount(app, household, gallery_for, family_owner):
    # Only read one bounded request body and decode one photo at a time.
    # The portal runs as a single ASGI worker. Keep slow clients off the DB lock.
    uploading = asyncio.Lock()
    exporting = threading.Lock()

    async def export_slot():
        # The request scope retains the slot until delivery finishes or the
        # client disconnects. Never keep a DB transaction open for a slow reader.
        if not exporting.acquire(blocking=False):
            raise HTTPException(429, "A ZIP download is in progress. Try again shortly.",
                                headers={"Retry-After":"5"})
        try:
            with io.BytesIO() as target:
                yield target
        finally:
            exporting.release()

    @app.get("/library")
    def overview(home=household):
        gallery = gallery_for(home)
        with _personal(gallery) as db:
            edits = [dict(id=k, favorite=bool(fav), turns=turns, view=view or k)
                     for k,fav,turns,view in db.execute("""SELECT m.photo,m.favorite,m.turns,m.view_id
                         FROM personal_meta m JOIN photos p ON p.id=m.photo""")]
            return dict(selection=default_selection(db), albums=_albums(db), edits=edits,
                        used=_used(db), limit=_limit(), low_space=not capacity.available(gallery, 0),
                        context=_context(gallery, db))

    @app.post("/library/albums")
    def create_album(body: Album, context: str | None = None, home=household):
        with _personal(gallery_for(home), True, context) as db:
            return _save_album(db, body)

    @app.put("/library/albums/{key}")
    def update_album(key: str, body: Album, context: str | None = None, home=household):
        with _personal(gallery_for(home), True, context) as db:
            return _save_album(db, body, key)

    @app.delete("/library/albums/{key}")
    def delete_album(key: str, version: str | None = None, context: str | None = None, home=household):
        with _personal(gallery_for(home), True, context) as db:
            _check_album(db, key, version)
            db.execute("DELETE FROM personal_members WHERE album=?", (key,))
            db.execute("DELETE FROM personal_albums WHERE id=?", (key,))
            # Leave TV source references unresolved until explicitly reassigned.
        return {"ok": True}

    @app.put("/library/selection")
    def select(body: Selection, context: str | None = None, home=household):
        with _personal(gallery_for(home), True, context) as db:
            if body.selection not in {item["id"] for item in options(db)}:
                raise HTTPException(404, "That album is no longer available.")
            if body.previous is not None and body.previous != default_selection(db):
                raise HTTPException(409, "The slideshow changed. Refresh before choosing again.")
            db.execute("INSERT OR REPLACE INTO personal_default VALUES(1,?)", (body.selection,))
        return {"selection": body.selection}

    @app.patch("/library/photos/{key}")
    def edit(key: str, edits: PhotoEdit, request: Request, context: str | None = None, home=household):
        with _personal(gallery_for(home), True, context) as db:
            return _edit(db, key, edits,sharing.accepted(request))

    @app.put("/library/favorites")
    def favorites(body: Favorites, context: str | None = None, home=household):
        with _personal(gallery_for(home), True, context) as db:
            _check_members(db, body.photos)
            # One atomic change. Keep rotations, captions and TV keys intact.
            db.executemany("""INSERT INTO personal_meta(photo,favorite) VALUES(?,?)
                ON CONFLICT(photo) DO UPDATE SET favorite=excluded.favorite""",
                ((key,body.favorite) for key in body.photos))
        return body

    @app.post("/library/export")
    def export(body: PhotoExport, context: str, home=household, target=Depends(export_slot,scope="request")):
        with _personal(gallery_for(home), context=context) as db:
            size = _write_zip(db, body, target)
        return StreamingResponse(_send_zip(target), media_type="application/zip", headers={
            "Cache-Control":"private, no-store",
            "Content-Disposition":'attachment; filename="Framelee-photos.zip"',
            "Content-Length":str(size),
        })

    @app.get("/library/photos/{key}/download")
    def download(key: str, context: str | None = None, home=household):
        with _personal(gallery_for(home), context=context) as db:
            row = db.execute("SELECT jpeg FROM photos WHERE id=?", (key,)).fetchone()
            if not row:
                raise HTTPException(404)
            return Response(row[0], media_type="image/jpeg",
                            headers={"Content-Disposition": 'attachment; filename="Framelee-photo.jpg"'})

    @app.get("/library/photos/{key}/thumbnail")
    def thumbnail(key: str, context: str | None = None, home=household):
        with _personal(gallery_for(home), context=context) as db:
            return Response(image(db, key, thumbnail=True), media_type="image/jpeg")

    @app.post("/library/upload")
    async def upload(request: Request, context: str | None = None, home=household):
        gallery = gallery_for(home)
        family = None
        headers = request.headers
        if any(h in headers for h in ("X-Framelee-Family", "X-Framelee-Family-Context", "X-Framelee-Permission")):
            family_sharing.check_version(headers.get("X-Framelee-Family"))
            if headers.get("X-Framelee-Permission") != "true" or sharing.accepted(request):
                raise HTTPException(403, family_sharing.PERMISSION)
            if not context:
                raise HTTPException(409, "Refresh the library before sharing an upload.")
            family = family_owner(request, write=True, expected=headers.get("X-Framelee-Family-Context"))
        async with uploading:
            current = await run_in_threadpool(_start, gallery, context)
            raw = bytearray()
            try:
                async with asyncio.timeout(90):
                    async for chunk in request.stream():
                        if len(raw) + len(chunk) > media.LIMIT:
                            raise HTTPException(413, "Choose a photo up to 10 MB.")
                        raw.extend(chunk)
            except TimeoutError:
                raise HTTPException(408, "Upload timed out. Check your connection and try again.") from None
            return await run_in_threadpool(_save, gallery, raw, current,sharing.accepted(request),family)

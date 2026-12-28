"""Operator-only service measurements. No external requests or gallery content."""
import shutil
import sqlite3
import threading
import time
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import HTTPException

if __package__:
    from . import business, capacity, displays
else:
    import business, capacity, displays


MAX_FILE = 128 * 1024**2
MAX_SCAN = 256 * 1024**2
CHECK_LIMIT = 3.0
RECENT = 120
USAGE_FIELDS = ("personal_messages", "personal_attachments", "guest_messages",
                "guest_attachments", "approved", "rejected")
MEDIA = {
    "personal": "photos", "personal_removed": "removed",
    "business": "business_photos", "business_removed": "business_removed",
    "pending": "review_queue", "promotions": "promotions", "logo": "display_settings",
}


@contextmanager
def reader(path, deadline):
    # Live databases can have committed pages in a WAL. Never open immutable
    # or use sqlite3's default mode, which can silently create a missing file.
    if path.is_symlink() or not path.is_file():
        raise OSError
    with closing(sqlite3.connect(path.absolute().as_uri()+"?mode=ro", uri=True, timeout=.1)) as db:
        db.set_progress_handler(lambda: int(time.monotonic() > deadline), 1000)
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        yield db


def storage(root):
    free = total = live = needed = room = None
    try:
        live = capacity.live_bytes(root)
        needed = live + capacity.RESERVE
        volume = shutil.disk_usage(root)
        free, total = volume.free, volume.total
        room = free >= needed
    except OSError:
        pass
    return dict(free=free, total=total, live=live, needed=needed, room=room)


def snapshots(root):
    # A completion marker identifies a local upgrade snapshot. Its presence
    # is not evidence that the contents are still intact or stored off-site.
    complete = []
    try:
        for folder in root.glob("before-*"):
            if folder.is_symlink() or not folder.is_dir():
                continue
            paths = [folder / name for name in ("complete", "family.sqlite", "tv-token")]
            if all(p.is_file() and not p.is_symlink() for p in paths):
                complete.append((paths[0].stat().st_mtime_ns, (folder/"households-v2"/"pilot.sqlite").is_file()))
    except OSError:
        return dict(count=None, latest_at=None, includes_registry=None, offsite=None)
    latest, included = max(complete, default=(None, None))
    return dict(count=len(complete), latest_at=latest//10**9 if latest is not None else None,
                includes_registry=included, offsite=None)


def media_status(db, tables):
    result = {}
    for key, table in MEDIA.items():
        column = "logo" if key == "logo" else "jpeg"
        count, size = 0, 0
        if table in tables:
            count, size = db.execute(
                f"SELECT count(*),coalesce(sum(length({column})),0) FROM {table} WHERE {column} IS NOT NULL"
            ).fetchone()
        result[key] = dict(count=count, bytes=size)
    return result


def inbox_status(db, tables, kind):
    table = "inbox" if kind == "personal" else "guest_jobs"
    clock = "t.received" if "intake_times" in tables else "NULL"
    join = "LEFT JOIN intake_times t ON t.job=i.rowid" if "intake_times" in tables else ""
    row = db.execute(f"""SELECT count(*),coalesce(sum(i.attempts>0),0),
                         min({clock}),count({clock}),min(CASE WHEN i.due>0 THEN i.due END)
                         FROM {table} i {join} WHERE i.url IS NOT NULL""").fetchone()
    counts = None
    if "intake_totals" in tables:
        counts = db.execute("""SELECT since,completed,failed,last_completed,last_failed
                               FROM intake_totals WHERE kind=?""", (kind,)).fetchone()
    since, completed, failed, last_completed, last_failed = counts or (None,)*5
    return dict(queued=row[0], retrying=row[1], oldest=row[2], unknown_age=row[0]-row[3],
                next_retry=row[4], since=since, completed=completed, failed=failed,
                last_completed=last_completed, last_failed=last_failed)


def reporting_months(stamp):
    first = datetime.fromtimestamp(stamp, timezone.utc).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    previous = (first - timedelta(days=1)).replace(day=1)
    return [(day.strftime("%Y-%m"), int(day.timestamp())) for day in (first, previous)]


def usage_history(db, stamp):
    """Missing tracking metadata means unknown history, never a guessed zero."""
    try:
        start = db.execute("SELECT since FROM usage_monthly WHERE since IS NOT NULL LIMIT 1").fetchone()
        if not start or not isinstance(start[0], int) or not 0 < start[0] <= stamp:
            return None
        since = start[0]
        months = {}
        for month, _ in reporting_months(stamp):
            if month < business.usage_month(since):
                continue
            row = db.execute("SELECT "+",".join(USAGE_FIELDS)+" FROM usage_monthly WHERE month=?",
                             (month,)).fetchone()
            # After installation an idle month needs no extra row.
            if row and any(not isinstance(n, int) or n < 0 for n in row):
                return None
            months[month] = dict(zip(USAGE_FIELDS, row)) if row else dict.fromkeys(USAGE_FIELDS, 0)
        return dict(since=since, months=months)
    except sqlite3.Error:
        return None


def monthly_summary(frames, stamp):
    summary = []
    for month, start in reporting_months(stamp):
        reporting = [f["usage"] for f in frames if f.get("usage") and month in f["usage"]["months"]]
        counts = {field: sum(row["months"][month][field] for row in reporting)
                  for field in USAGE_FIELDS} if reporting else None
        summary.append(dict(month=month, reporting=len(reporting), counts=counts,
                            partial=sum(row["since"] > start for row in reporting)))
    return summary


def frame_status(name, gallery, devices, legacy, stamp):
    try:
        size = gallery.db.stat().st_size
        with reader(gallery.db, time.monotonic()+.7) as db:
            tables = {t for t, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            public = business.enabled(db)
            screens = set(devices)
            if legacy:
                screens.add(legacy)
            seen = [at for key, at in db.execute("SELECT id,seen FROM screen_seen") if key in screens]
            paused = db.execute("SELECT 1 FROM screen_pause WHERE blanked=1").fetchone() is not None
            return dict(name=name, status="ok", mode="business" if public else "personal", bytes=size,
                        media=media_status(db, tables),
                        inbox={kind: inbox_status(db, tables, kind) for kind in ("personal","guests")},
                        usage=usage_history(db, stamp) if "usage_monthly" in tables else None,
                        screens=dict(paired=len(devices), legacy=bool(legacy), paused=paused,
                                     last_seen=max(seen, default=None),
                                     recent=sum(0 <= stamp-at < RECENT for at in seen)))
    except (OSError, sqlite3.Error):
        return dict(name=name, status="unavailable")


def quick_check(path, required, deadline, remaining):
    if time.monotonic() >= deadline:
        return "busy", 0
    size = 0
    try:
        size = path.stat().st_size
        if size > min(MAX_FILE, remaining):
            return "too_large", 0
        with reader(path, min(deadline, time.monotonic()+.6)) as db:
            tables = {t for t, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not required.issubset(tables) or db.execute("PRAGMA quick_check(1)").fetchone() != ("ok",):
                return "failed", size
            if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
                return "failed", size
        return "passed", size
    except sqlite3.OperationalError:
        return "busy", size
    except (OSError, sqlite3.DatabaseError):
        return "failed", size


def mount(app, operator, registry, gallery_for, root, original):
    folder = Path(root)
    volume = folder.parent if original else folder
    checking = threading.Lock()
    next_check = 0

    def inventory():
        # Read the list first. Never hold a registry lock across a gallery read.
        with registry() as db:
            db.execute("PRAGMA busy_timeout=100")
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            homes = [(key, name, displays.package_id(token) if token is not None else None)
                     for key, name, token in db.execute("SELECT id,name,tv FROM homes ORDER BY rowid")]
            if original:
                homes.insert(0, ("original", "My family", "legacy"))
            screens = {}
            for key, home in db.execute("SELECT id,home FROM devices"):
                screens.setdefault(home, []).append(key)
        return [(name, gallery_for(key), screens.get(key, []), legacy) for key, name, legacy in homes]

    @app.get("/operations")
    def overview(_=operator):
        stamp = int(time.time())
        try:
            frames = [frame_status(*row, stamp) for row in inventory()]
        except (sqlite3.Error, KeyError, OSError):
            raise HTTPException(503, "The registry is busy or unavailable. Try again shortly.")
        disk = storage(volume)
        if any(frame["status"] != "ok" for frame in frames):
            disk["room"] = None
        return dict(sampled_at=stamp, recent_seconds=RECENT, frames=frames, usage=monthly_summary(frames, stamp),
                    storage=disk, snapshots=snapshots(volume))

    @app.post("/operations/check")
    def check(_=operator):
        nonlocal next_check
        if not checking.acquire(blocking=False):
            raise HTTPException(429, "A check is in progress.")
        try:
            start = time.monotonic()
            if start < next_check:
                raise HTTPException(429, "Allow 30 seconds between database checks.")
            next_check = start + 30
            targets = [("Registry", folder/"pilot.sqlite", {"homes","accounts","devices"})]
            targets.extend((name, gallery.db, {"photos","inbox"}) for name, gallery, _, _ in inventory())
            remaining, results = MAX_SCAN, []
            for label, path, required in targets:
                status, read = quick_check(path, required, start+CHECK_LIMIT, remaining)
                remaining -= read
                results.append(dict(name=label, status=status))
            return dict(checked_at=int(time.time()), databases=results)
        except (sqlite3.Error, KeyError, OSError):
            raise HTTPException(503, "Could not read the registry. Try again shortly.")
        finally:
            checking.release()

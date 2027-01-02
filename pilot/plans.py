"""One complimentary plan per household. Never consulted for photo or TV access."""
import logging
import sqlite3
import time
from contextlib import closing, contextmanager

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

if __package__:
    from . import admin_history, business
else:
    import admin_history, business


LOG = logging.getLogger("uvicorn.error")
CATALOG = {
    "free": dict(name="Free", proposed_tvs=1, proposed_photos=50),
    "family_plus": dict(name="Family Plus", proposed_tvs=5, proposed_photos=1000),
    "business": dict(name="Business", proposed_tvs=3, proposed_photos=2500),
}
_TABLES = {"plan_migration", "household_plans", "plan_changes"}


def require_ready(db):
    if not db.execute("SELECT 1 FROM plan_migration WHERE version=1").fetchone():
        raise sqlite3.DatabaseError("Missing household plan migration marker")
    if not db.execute("""SELECT 1 FROM sqlite_schema
                         WHERE type='trigger' AND name='protect_household_plan'""").fetchone():
        raise sqlite3.DatabaseError("Missing household protection")
    # Walk each saved grant back to enrollment. Checking only the latest change
    # would accept a regressed assignment or a gap after a partial restore.
    expected = {}
    for home, revision, plan in db.execute("SELECT home,revision,plan FROM household_plans"):
        if type(revision) is not int or revision < 1 or plan not in CATALOG:
            raise sqlite3.DatabaseError("Invalid household plan")
        expected[home] = (revision, plan)
    for home, revision, plan, previous in db.execute(
            "SELECT home,revision,plan,previous FROM plan_changes ORDER BY home DESC,revision DESC"):
        if (type(revision) is not int or revision < 2 or previous not in CATALOG
                or previous == plan or expected.get(home) != (revision, plan)):
            raise sqlite3.DatabaseError("Inconsistent plan changes")
        expected[home] = (revision - 1, previous)
    if any(revision != 1 for revision, _ in expected.values()):
        raise sqlite3.DatabaseError("Missing plan grant")


def _existing_plan(gallery):
    # The initial label is only a comparison. Protection never depends on mode.
    try:
        with closing(gallery.connect()) as files:
            if business.enabled(files):
                return "business"
    except (sqlite3.Error, OSError):
        LOG.warning("Could not read a gallery mode. Preserving complimentary family access.")
    return "family_plus"


def setup(db, galleries, original):
    """Run once after the existing registry and every gallery have been validated."""
    households = dict(galleries)
    if original is not None:
        households["original"] = original
    with db:
        db.execute("BEGIN IMMEDIATE")
        existing = {row[0] for row in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
        if existing & _TABLES:
            # Never reclassify a missing or partially restored record on restart.
            require_ready(db)
            if not _TABLES <= existing or not _complete(db, households):
                raise sqlite3.DatabaseError("Incomplete household plan records")
            return

        # Execute individual DDL statements since executescript would commit first.
        db.execute("CREATE TABLE plan_migration(version INTEGER PRIMARY KEY CHECK(version=1))")
        db.execute("""CREATE TABLE household_plans(
            home TEXT PRIMARY KEY NOT NULL,
            plan TEXT NOT NULL CHECK(plan IN ('free','family_plus','business')),
            grandfathered INTEGER NOT NULL CHECK(grandfathered IN (0,1)),
            revision INTEGER NOT NULL DEFAULT 1 CHECK(revision >= 1))""")
        db.execute("""CREATE TRIGGER protect_household_plan
            BEFORE UPDATE OF home, grandfathered ON household_plans
            WHEN NEW.home != OLD.home OR NEW.grandfathered != OLD.grandfathered
            BEGIN SELECT RAISE(ABORT, 'Permanent household protection'); END""")
        db.execute("""CREATE TABLE plan_changes(
            home TEXT NOT NULL REFERENCES household_plans(home) ON DELETE CASCADE,
            revision INTEGER NOT NULL, previous TEXT NOT NULL, plan TEXT NOT NULL,
            changed INTEGER NOT NULL, PRIMARY KEY(home, revision))""")
        for home, gallery in households.items():
            db.execute("INSERT INTO household_plans(home,plan,grandfathered) VALUES(?,?,1)",
                       (home, _existing_plan(gallery)))
        db.execute("INSERT INTO plan_migration VALUES(1)")


def _households(db, original):
    ids = ["original"] if original is not None else []
    ids.extend(row[0] for row in db.execute("SELECT id FROM homes ORDER BY rowid"))
    return ids


def _complete(db, ids):
    return {row[0] for row in db.execute("SELECT home FROM household_plans")} == set(ids)


def _require_coverage(db, original):
    if not _complete(db, _households(db, original)):
        raise sqlite3.DatabaseError("Incomplete household plan records")


def enroll(db, home, mode, original):
    """Participate in the registration transaction, including invitation rollback."""
    require_ready(db)
    plan = "business" if mode == "business" else "free"
    db.execute("INSERT INTO household_plans(home,plan,grandfathered) VALUES(?,?,0)", (home, plan))
    _require_coverage(db, original)


class Grant(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    plan: str = Field(min_length=1, max_length=32)
    revision: int = Field(ge=1, lt=2**63 - 1)


def _record(db, home):
    row = db.execute("SELECT plan,grandfathered,revision FROM household_plans WHERE home=?",
                     (home,)).fetchone()
    if not row:
        return None
    plan, protected, revision = row
    source = "administrator" if revision > 1 else "grandfathered" if protected else "enrollment"
    tvs = db.execute("SELECT count(*) FROM devices WHERE home=?", (home,)).fetchone()[0]
    return dict(plan=plan, **CATALOG[plan], revision=revision, grandfathered=bool(protected),
                source=source, billing_enabled=False, tvs=tvs)


def _photos(gallery_for, home):
    # One read across both galleries. Expired guests can await worker cleanup.
    try:
        with closing(gallery_for(home).connect()) as db:
            active, args = business.guest_filter()
            return db.execute(f"""SELECT (SELECT count(*) FROM photos) +
                           (SELECT count(*) FROM business_photos WHERE {active})""", args).fetchone()[0]
    except (sqlite3.Error, OSError, KeyError):
        return None


def mount(app, registry, gallery_for, household, operator, original, identify):
    @contextmanager
    def records(write=False):
        try:
            with registry() as db:
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                require_ready(db)
                yield db
        except sqlite3.Error:
            raise HTTPException(503, "Plan information is temporarily unavailable.") from None

    @app.get("/plan")
    def current(home=household):
        with records() as db:
            info = _record(db, home)
            if info is None:
                raise HTTPException(503, "Plan information is temporarily unavailable.")
        return dict(info, photos=_photos(gallery_for, home))

    @app.get("/plans")
    def overview(_=operator):
        with records() as db:
            ids = _households(db, original)
            complete = _complete(db, ids)
            rows = [(home, _record(db, home)) for home in ids]
        homes = [dict(info, home=home, photos=_photos(gallery_for, home)) if info
                 else dict(home=home, unavailable=True) for home, info in rows]
        return dict(billing_enabled=False, complete=complete, homes=homes,
                    catalog=[dict(plan=key, **value) for key, value in CATALOG.items()])

    @app.put("/homes/{home}/plan")
    def grant(request: Request, home: str, body: Grant, _=operator):
        if body.plan not in CATALOG:
            raise HTTPException(422, "Choose a listed plan.")
        with records(write=True) as db:
            # A login in another tab can retire a session while this request
            # waits for the write lock. Serialize the final check with the grant.
            if identify(db, request)[0] != "admin":
                raise HTTPException(403)
            _require_coverage(db, original)
            if not (original is not None and home == "original") and not db.execute(
                    "SELECT 1 FROM homes WHERE id=?", (home,)).fetchone():
                raise HTTPException(404, "Household not found.")
            current = _record(db, home)
            if not current:
                raise HTTPException(503, "Plan information is temporarily unavailable.")
            if current["revision"] != body.revision:
                raise HTTPException(409, "This plan changed. Refresh it before trying again.")
            revision = body.revision
            if current["plan"] != body.plan:
                revision += 1
                db.execute("UPDATE household_plans SET plan=?,revision=? WHERE home=?",
                           (body.plan, revision, home))
                db.execute("""INSERT INTO plan_changes(home,revision,previous,plan,changed)
                           VALUES(?,?,?,?,?)""", (home, revision, current["plan"], body.plan, int(time.time())))
                admin_history.record(db, home, "Plan changed",
                                     f"{current['name']} to {CATALOG[body.plan]['name']} · billing off")
        return dict(plan=body.plan, revision=revision, billing_enabled=False)

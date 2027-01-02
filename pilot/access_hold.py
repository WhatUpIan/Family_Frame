"""Reversible owner sign-in controls. TVs, reviewers and intake have separate authority."""
import sqlite3

from fastapi import HTTPException, Request
from pydantic import BaseModel, Field, StrictBool

if __package__:
    from . import admin_history
else:
    import admin_history


class Change(BaseModel, extra="forbid"):
    held: StrictBool
    revision: int = Field(strict=True, ge=0, le=2**63-1)


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS owner_holds(
        home TEXT PRIMARY KEY NOT NULL REFERENCES homes(id) ON DELETE CASCADE CHECK(home NOT IN ('original','admin')),
        held INTEGER NOT NULL CHECK(held IN (0,1)),
        revision INTEGER NOT NULL CHECK(revision>0))""")


def status(db, home):
    row = db.execute("SELECT held,revision FROM owner_holds WHERE home=?", (home,)).fetchone()
    return dict(held=bool(row[0]), revision=row[1]) if row else dict(held=False, revision=0)


def enforce(db, principal):
    if principal in ("admin", "original"):
        return
    try:
        if status(db, principal)["held"]:
            raise HTTPException(403, "Owner access is on hold. Contact your administrator.")
    except sqlite3.Error:
        raise HTTPException(503, "Could not check owner access. Try again later.") from None


def mount(app, registry, operator, identify):
    @app.put("/admin/customers/{home}/hold")
    def change(home: str, body: Change, request: Request, _=operator):
        try:
            with registry() as db:
                db.execute("BEGIN IMMEDIATE")
                # The browser may have switched accounts while waiting for the writer.
                if identify(db, request)[0] != "admin":
                    raise HTTPException(403)
                if home in ("admin", "original"):
                    raise HTTPException(403, "Access to this account is protected.")
                if not db.execute("SELECT 1 FROM homes WHERE id=?", (home,)).fetchone():
                    raise HTTPException(404, "Household not found.")
                current = status(db, home)
                if body.revision != current["revision"]:
                    raise HTTPException(409, "Owner access changed. Refresh before trying again.")
                if body.held == current["held"]:
                    return current
                revision = body.revision + 1
                db.execute("""INSERT INTO owner_holds(home,held,revision) VALUES(?,?,?)
                    ON CONFLICT(home) DO UPDATE SET held=excluded.held, revision=excluded.revision""",
                    (home, body.held, revision))
                if body.held:
                    # No browser or one-time code from before the hold can resume later.
                    # Keep the owner's password, saved recovery key and invitation intact.
                    db.execute("DELETE FROM sessions WHERE principal=?", (home,))
                    db.execute("DELETE FROM email_codes WHERE principal=?", (home,))
                admin_history.record(db, home, "Owner access held" if body.held else "Owner access restored")
                return dict(held=body.held, revision=revision)
        except sqlite3.Error:
            raise HTTPException(503, "Could not update owner access. Try again later.") from None

"""Private, content-free operator history. Writes use the action's own transaction."""
import sqlite3
import time

from fastapi import HTTPException, Query, Request


def setup(db):
    # The original family has no homes row. NULL alone means service-wide.
    db.execute("""CREATE TABLE IF NOT EXISTS admin_history(
        id INTEGER PRIMARY KEY,
        household TEXT REFERENCES homes(id) ON DELETE CASCADE,
        original INTEGER NOT NULL CHECK(original IN (0,1) AND (original=0 OR household IS NULL)),
        kind TEXT NOT NULL, detail TEXT NOT NULL, at INTEGER NOT NULL)""")
    db.execute("CREATE INDEX IF NOT EXISTS history_household ON admin_history(household, id)")


def record(db, home, kind, detail=""):
    """Use fixed event labels and operational metadata only. Never store free-form inputs here."""
    original = home == "original"
    db.execute("""INSERT INTO admin_history(household, original, kind, detail, at)
                  VALUES(?,?,?,?,?)""", (None if original else home, original, kind, detail, int(time.time())))


def mount(app, registry, operator, current_operator):
    @app.get("/admin/history")
    def history(request: Request, home: str | None = None, before: int | None = Query(None, ge=1, le=2**63-1),
                limit: int = Query(30, ge=1, le=100), _=operator):
        where, params = [], []
        if home == "original":
            where.append("original=1")
        elif home is not None:
            where.append("household=?")
            params.append(home)
        if before is not None:
            where.append("id<?")
            params.append(before)
        clause = " WHERE " + " AND ".join(where) if where else ""
        try:
            with registry() as db:
                rows = db.execute("""SELECT id, CASE WHEN original THEN 'original' ELSE household END AS home,
                    kind, detail, at FROM admin_history""" + clause + " ORDER BY id DESC LIMIT ?",
                    (*params, limit + 1)).fetchall()
                current_operator(db, request)
            return dict(events=[dict(row) for row in rows[:limit]], more=len(rows) > limit)
        except sqlite3.Error:
            raise HTTPException(503, "Activity is temporarily unavailable.") from None

"""A short, owner-issued Personal agreement for one Amazon screen."""
import secrets
import time
import unicodedata
from contextlib import closing, contextmanager
from typing import Literal

from fastapi import HTTPException, Request
from pydantic import Field

if __package__:
    from . import business, displays, family_sharing as family, pairing
else:
    import business, displays, family_sharing as family, pairing


LIFETIME = 120
RECENT = 300


class Arm(family.Agreement):
    screen: str = Field(pattern=r"^[0-9a-f]{24}$")
    # An untouched Personal display has no settings row and an empty revision.
    revision: str = Field(pattern=r"^(?:[0-9a-f]{24})?$")


def setup(users):
    users.executescript("""
        CREATE TABLE IF NOT EXISTS family_pairs(
            secret TEXT PRIMARY KEY REFERENCES store_challenges(secret) ON DELETE CASCADE,
            capability TEXT, role TEXT, context TEXT);
        CREATE TABLE IF NOT EXISTS family_screens(
            device TEXT PRIMARY KEY REFERENCES store_devices(device) ON DELETE CASCADE,
            version TEXT NOT NULL, seen INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS family_tv_requests(
            id TEXT PRIMARY KEY, home TEXT UNIQUE NOT NULL, role TEXT NOT NULL,
            context TEXT NOT NULL, version TEXT NOT NULL, expires INTEGER NOT NULL,
            device TEXT REFERENCES family_screens(device) ON DELETE CASCADE, revision TEXT,
            secret TEXT UNIQUE REFERENCES family_pairs(secret) ON DELETE CASCADE,
            CHECK ((device IS NULL) <> (secret IS NULL)));
    """)


def capable(request):
    return (request.headers.getlist("X-Framelee-Channel") == ["amazon"]
            and request.headers.getlist("X-Framelee-Family") == [family.VERSION])


def eligible(page):
    if displays.paused(page.db):
        return
    rows = page.users.execute("""SELECT d.id,d.name FROM devices d JOIN store_devices s ON s.device=d.id
        JOIN family_screens f ON f.device=d.id WHERE d.home=? AND f.version=? AND f.seen>?
        ORDER BY d.linked,d.rowid""", (page.home,family.VERSION,time.time()-RECENT))
    for screen, name in rows:
        profile = displays.details(page.db, screen)
        if not displays.reason(profile, False):
            yield screen, name, profile["revision"]


def outstanding(page, row):
    """The issuer can still cancel during a pause, quiet hours or a gap in TV check-ins."""
    if (not row or row["home"] != page.home or row["role"] != page.role
            or row["context"] != page.context or row["version"] != family.VERSION
            or row["expires"] <= time.time() or family.agreed(page.db, page.actor)
            or business.enabled(page.db)):
        return False
    if row["secret"]:
        return bool(page.users.execute("""SELECT 1 FROM challenges c JOIN store_challenges s USING(secret)
            JOIN family_pairs p USING(secret) WHERE c.secret=? AND c.home IS NULL AND c.code IS NULL
            AND s.reviewer IS NULL AND p.capability=? AND c.expires>?""",
            (row["secret"],family.VERSION,time.time())).fetchone())
    return displays.details(page.db, row["device"])["revision"] == row["revision"]


def active(page, row):
    if not outstanding(page, row) or displays.paused(page.db):
        return False
    return bool(row["secret"]) or any(device == row["device"] for device, _, _ in eligible(page))


def screens(page):
    row = page.users.execute("SELECT * FROM family_tv_requests WHERE home=?", (page.home,)).fetchone()
    result = []
    if not outstanding(page, row):
        row = None
    elif row["secret"]:
        name = page.users.execute("SELECT name FROM challenges WHERE secret=?", (row["secret"],)).fetchone()[0]
        result.append(dict(id=row["id"],name=name,pending=True,request=row["id"],expires=row["expires"]))
    choices = list(eligible(page))
    if row and row["device"] and not any(device == row["device"] for device, _, _ in choices):
        target = page.users.execute("""SELECT d.name FROM devices d JOIN family_screens f ON f.device=d.id
            WHERE d.home=? AND d.id=? AND f.version=?""", (page.home,row["device"],family.VERSION)).fetchone()
        if target:
            choices.append((row["device"], target[0], row["revision"]))
    for device, name, revision in choices:
        selected = row and row["device"] == device
        result.append(dict(id=device,name=name,revision=revision,pending=False,request=row["id"] if selected else None,
                           expires=row["expires"] if selected else None))
    return result


def screen_name(name):
    return " ".join(unicodedata.normalize("NFKC", name).casefold().split())


def revoke(users, row):
    if row["secret"]:
        # Losing a pending request must also destroy its poll credential.
        users.execute("DELETE FROM challenges WHERE secret=?", (row["secret"],))
    else:
        users.execute("DELETE FROM family_tv_requests WHERE id=?", (row["id"],))


def dismiss(page):
    row = page.users.execute("SELECT * FROM family_tv_requests WHERE home=? AND context=?",
                             (page.home,page.context)).fetchone()
    if row:
        revoke(page.users, row)


def remote_allowed(page, challenge):
    return challenge["capability"] == family.VERSION and not displays.paused(page.db)


def issue(page, *, device=None, revision=None, challenge=None):
    if family.agreed(page.db, page.actor) or displays.paused(page.db):
        raise HTTPException(409, "Check your family agreement and TV settings.")
    previous = page.users.execute("SELECT * FROM family_tv_requests WHERE home=?", (page.home,)).fetchone()
    if previous:
        if previous["role"] != page.role:
            issuer = family.owner_page(page.users, page.db, page.home, previous["role"])
            if outstanding(issuer, previous):
                raise HTTPException(409, "Another family login is already using this TV agreement.")
        revoke(page.users, previous)
    request, expires = secrets.token_hex(12), int(time.time()) + LIFETIME
    if challenge:
        expires = min(expires, challenge["expires"])
        # Retire only the waiting TV's code. Even 4.0 and the demo login
        # cannot claim it, and 4.0 still sees an unapproved (NULL home) poll.
        page.users.execute("UPDATE challenges SET code=NULL WHERE secret=?", (challenge["secret"],))
    page.users.execute("INSERT INTO family_tv_requests VALUES(?,?,?,?,?,?,?,?,?)",
                       (request,page.home,page.role,page.context,family.VERSION,expires,
                        device,revision,challenge["secret"] if challenge else None))
    return dict(ok=True,request=request,expires=expires)


def authorize_pair(page, key):
    page.users.execute("""INSERT INTO family_pairs(secret,role,context) VALUES(?,?,?)
        ON CONFLICT(secret) DO UPDATE SET role=excluded.role,context=excluded.context""",
        (key,page.role,page.context))
    pairing.authorize(page.users, key, page.home, "personal")


@contextmanager
def current(users, gallery_for, home, role, write=False):
    # The TV cannot supply a role, home or context. Rebuild the issuer's
    # current identity under the same registry-then-gallery locks as owners.
    if (role not in ("owner","admin") or (role=="admin" and home!="original")
            or (home!="original" and not users.execute("SELECT 1 FROM homes WHERE id=?", (home,)).fetchone())
            or (home=="original" and role=="owner" and not users.execute("""
                SELECT 1 FROM original_owner UNION ALL SELECT 1 FROM accounts WHERE principal='original'""").fetchone())):
        raise HTTPException(403)
    with closing(gallery_for(home).connect()) as db, db:
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield family.owner_page(users, db, home, role)


def prompt(row):
    return dict(request=row["id"],version=row["version"])


def pending(users, gallery_for, key):
    row = users.execute("SELECT * FROM family_tv_requests WHERE secret=?", (key,)).fetchone()
    if not row:
        raise HTTPException(410)
    with current(users, gallery_for, row["home"], row["role"]) as page:
        if not active(page, row):
            raise HTTPException(410)
        return dict(pending=True,familyAgreement=prompt(row))


def paired_terms(users, gallery_for, home, key):
    """Recheck Personal handoffs at the final token exchange, even after acceptance."""
    approved = users.execute("SELECT * FROM family_pairs WHERE secret=? AND context IS NOT NULL",
                             (key,)).fetchone()
    if not approved:
        return None
    with current(users, gallery_for, home, approved["role"]) as page:
        if (page.context != approved["context"] or business.enabled(page.db)
                or not family.agreed(page.db, page.actor)):
            raise HTTPException(410)
        return family.VERSION


def slides(users, db, home, device, token, result):
    """Remember upgrades only on the authenticated Amazon slide endpoint."""
    users.execute("BEGIN IMMEDIATE")
    if not users.execute("""SELECT 1 FROM devices d JOIN store_devices s ON d.id=s.device
        WHERE d.id=? AND d.home=? AND d.token=?""", (device,home,token)).fetchone():
        raise HTTPException(401)
    if result.get("blanked"):
        return
    db.execute("BEGIN")
    if business.enabled(db) or displays.policy(db, device)[0]:
        return
    users.execute("""INSERT INTO family_screens VALUES(?,?,?)
        ON CONFLICT(device) DO UPDATE SET version=excluded.version,seen=excluded.seen
        WHERE family_screens.seen<=excluded.seen-60 OR family_screens.version<>excluded.version""",
        (device,family.VERSION,int(time.time())))
    row = users.execute("SELECT * FROM family_tv_requests WHERE home=? AND device=?", (home,device)).fetchone()
    if row and active(family.owner_page(users, db, home, row["role"]), row):
        result["familyAgreement"] = prompt(row)


def mount(app, registry, owner, gallery_for, digest):
    @app.post("/family/tv")
    def arm(request: Request, body: Arm):
        with owner(request, write=True, expected=body.context) as page:
            family.check_version(body.version)
            # The dashboard identifies the remote by name. Check the exact
            # offer and any newly ambiguous names under the same write locks.
            current = list(eligible(page))
            for device, name, revision in current:
                if device != body.screen:
                    continue
                if revision != body.revision:
                    raise HTTPException(409, "TV settings changed. Check the name and choose the TV again.")
                if any(other != device and screen_name(label) == screen_name(name) for other, label, _ in current):
                    raise HTTPException(409, "Two TVs have the same name. Rename one in TVs & slideshow first.")
                return issue(page, device=device, revision=revision)
            raise HTTPException(409, "Open the current Amazon preview on this TV and try again.")

    @app.post("/family/tv/{key}/cancel")
    def cancel(key: str, request: Request, body: family.Agreement):
        with owner(request, write=True, expected=body.context) as page:
            family.check_version(body.version)
            row = page.users.execute("SELECT * FROM family_tv_requests WHERE id=? AND home=? AND context=?",
                                     (key,page.home,page.context)).fetchone()
            if not row:
                raise HTTPException(409, "This request is no longer available.")
            revoke(page.users, row)
        return {"ok":True}

    @app.post("/family/tv/{key}/{action}")
    def decide(key: str, action: Literal["accept","decline"], request: Request):
        request.state.store = request.headers.get("X-Framelee-Channel")=="amazon"
        header = request.headers.get("authorization","")
        if not capable(request) or not header.startswith("Bearer "):
            raise HTTPException(403)
        credential = digest(header[7:])
        with registry() as users:
            users.execute("BEGIN IMMEDIATE")
            row = users.execute("""SELECT t.* FROM family_tv_requests t
                LEFT JOIN devices d ON d.id=t.device AND d.home=t.home
                WHERE t.id=? AND (t.secret=? OR d.token=?)""", (key,credential,credential)).fetchone()
            if not row:
                raise HTTPException(403)
            with current(users, gallery_for, row["home"], row["role"], write=True) as page:
                if not active(page, row):
                    raise HTTPException(403)
                if action == "decline":
                    revoke(users, row)
                else:
                    family.accept(page.db, page.actor, row["version"])
                    if row["secret"]:
                        authorize_pair(page, row["secret"])
                    users.execute("DELETE FROM family_tv_requests WHERE id=?", (key,))
        return {"ok":True}

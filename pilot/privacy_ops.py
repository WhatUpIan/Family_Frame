"""Offline support tool. Produce a verified replacement volume, never edit the source.

Read docs/privacy-operations.md before use. An inbox request is not proof of identity.
No route, worker or deployment hook invokes this module.
"""
import argparse
import hashlib
import json
import re
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from backup_tool import BackupError, REGISTRY, _directory, _manifest, _publish_restore, _snapshot
from pilot import accounts, pairing, sharing


class Refused(ValueError):
    pass


def require(value):
    if not value:
        raise Refused("No output prepared. Verify the case, account, scope and empty destination.")


def open_copy(path):
    db = sqlite3.connect(path.as_uri()+"?mode=rw", uri=True)
    db.execute("PRAGMA trusted_schema=OFF")
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA secure_delete=ON")
    return db


def reviewed_case(db, home, reference):
    # The operator must already have proved control via a separate trusted channel.
    cases = db.execute("""SELECT q.id,a.email FROM inquiries q JOIN accounts a ON a.email=q.email
                         JOIN homes h ON h.id=a.principal
                         WHERE upper(substr(q.request_id,1,10))=? AND q.kind='support'
                         AND q.topic='privacy' AND q.state='reviewing' AND a.principal=?""",
                       (reference,home)).fetchall()
    require(len(cases)==1)
    return cases[0]


def remove_account(db, home, email):
    # Remove the linked enrollment and tickets from this login. Do not touch
    # other households linked to the same contact, or carrier opt-out records.
    db.execute("""DELETE FROM inquiries WHERE id IN (SELECT inquiry FROM inquiry_frames WHERE home=?)
               OR (email=? AND id NOT IN (SELECT inquiry FROM inquiry_frames))""",(home,email))
    db.execute("DELETE FROM email_limits WHERE address=?",(hashlib.sha256(email.encode()).hexdigest(),))
    accounts.forget(db,home)
    pairing.disconnect(db,home)
    # Older snapshots predate plans. New ones cascade only this home's grant history.
    if db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='household_plans'").fetchone():
        require(db.execute("DELETE FROM household_plans WHERE home=?", (home,)).rowcount == 1)
    if db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='family_owner_epochs'").fetchone():
        db.execute("DELETE FROM family_owner_epochs WHERE home=?", (home,))
    if db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='sms_history'").fetchone():
        db.execute("DELETE FROM sms_subscriptions WHERE home=?",(home,))
        # Keep only anonymous counts and reservations for monthly limits.
        db.execute("""UPDATE sms_history SET home=NULL,recipient=NULL,ending=NULL,provider=NULL,consent=NULL,
                      event=hex(randomblob(32)) WHERE home=?""",(home,))
    for table in ("styles","senders","invitations","invite_requests"):
        db.execute("DELETE FROM "+table+" WHERE home=?",(home,))
    require(db.execute("DELETE FROM homes WHERE id=?",(home,)).rowcount==1)


def remove_photo(gallery, photo):
    with closing(open_copy(gallery)) as db, db:
        existing = {row[0] for row in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
        trash = [t for t in ("removed","business_removed") if t in existing and
                 db.execute("SELECT 1 FROM "+t+" WHERE id=?",(photo,)).fetchone()]
        require(len(trash)==1)
        for table in ("photos","business_photos","review_queue"):
            require(not db.execute("SELECT 1 FROM "+table+" WHERE id=?", (photo,)).fetchone())
        if trash[0] == "removed":
            sharing.retain_withdrawals(db, removed_photo=photo)
        db.execute("DELETE FROM "+trash[0]+" WHERE id=?", (photo,))
        db.execute("DELETE FROM personal_members WHERE photo=?",(photo,))
        db.execute("DELETE FROM personal_meta WHERE photo=?",(photo,))
        db.execute("DELETE FROM store_media WHERE photo=?",(photo,))
        if "family_review_items" in existing:
            db.execute("DELETE FROM family_reviews WHERE id IN (SELECT review FROM family_review_items WHERE photo=?)",
                       (photo,))
        for table in ("family_decisions", "family_revisions", "family_sources"):
            if table in existing:
                db.execute("DELETE FROM "+table+" WHERE photo=?", (photo,))
        db.execute("DELETE FROM guest_expiry WHERE id=?",(photo,))


def prepare(source, target, home, reference, *, verified=False, removed_photo=None):
    """Only a fresh, separate output is supported. Original and shared admin are reserved."""
    require(verified is True and re.fullmatch(r"[0-9a-f]{32}",home))
    require(re.fullmatch(r"[0-9A-F]{10}",reference))
    require(removed_photo is None or re.fullmatch(r"[0-9a-f]{48}",removed_photo))
    source, target = _directory(Path(source)), _directory(Path(target))
    require(not target.is_relative_to(source) and not source.is_relative_to(target) and not any(target.iterdir()))
    with tempfile.TemporaryDirectory(dir=target,prefix=".privacy-") as tmp:
        stage = Path(tmp)
        _snapshot(source,stage)
        before = _manifest(stage,"offline")["files"]
        name = "households-v2/"+home+"/photos.sqlite"
        require(name in before)
        gallery = stage/name
        with closing(open_copy(stage/REGISTRY)) as db, db:
            ticket,email = reviewed_case(db,home,reference)
            if removed_photo is not None:
                remove_photo(gallery,removed_photo)
                db.execute("DELETE FROM inquiries WHERE id=?", (ticket,))
            else:
                remove_account(db,home,email)
            remaining = db.execute("SELECT COUNT(*) FROM homes").fetchone()[0] + 1
        if removed_photo is None:
            # Only the private scratch copy, before publication. Never follow a
            # link, remove a parent tree or change a mounted production file.
            require(gallery.resolve(strict=True)==gallery and gallery.is_relative_to(stage))
            gallery.unlink()
            gallery.parent.rmdir()
        after = _manifest(stage,"offline")["files"]
        require(set(after)==set(before)-({name} if removed_photo is None else set()))
        for key in after:
            if key not in (REGISTRY, name):
                require(after[key]==before[key])
        _publish_restore(stage,target,after)
    require(_manifest(target,"offline")["files"]==after)
    return dict(remaining_frames=remaining,scope="removed photo" if removed_photo else "household",
                output_verified=True,source_changed=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--target", required=True, type=Path)
    parser.add_argument("--home", required=True)
    parser.add_argument("--reference", required=True)
    parser.add_argument("--verified", action="store_true",
                        help="I independently verified identity, authority and the exact request.")
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument("--remove-account", action="store_true")
    scope.add_argument("--removed-photo")
    args = parser.parse_args()
    try:
        result = prepare(args.source,args.target,args.home,args.reference,verified=args.verified,
                         removed_photo=args.removed_photo)
    except (OSError,sqlite3.Error,BackupError,Refused):
        parser.exit(1,"Could not prepare a verified replacement. Keep the source. Do not deploy the output.\n")
    print(json.dumps(result,sort_keys=True))


if __name__=="__main__":
    main()

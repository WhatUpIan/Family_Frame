"""Rehearse a 3.1 upgrade to the current service and a code rollback with synthetic data."""
import io
import json
import os
import secrets
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
BASELINE = "f01b1c40900ab40e78ba554acc8d860ae0a1a7a9"
LABEL = "before-plans-rehearsal"
WEB = {"X-Frame": "portal"}
BASE = "https://example.org"
sys.path.insert(0, str(Path.cwd()))


def child(directory, phase, state=None, *, script=__file__):
    # No live settings, credentials or user-selected volume paths.
    system = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "TMP", "TEMP", "PATH") if k in os.environ}
    subprocess.run([sys.executable, "-B", str(Path(script).resolve()), phase],
                   cwd=directory, env=system, input=json.dumps(state), text=True, check=True, timeout=180)


def run(commit=BASELINE, *, script=__file__):
    with tempfile.TemporaryDirectory(prefix="framelee-previous-") as folder:
        old = subprocess.check_output(["git", "-C", str(ROOT), "archive", "--format=zip", commit])
        with ZipFile(io.BytesIO(old)) as files:
            files.extractall(folder)
        child(folder, "baseline", script=script)


def compare_upgrade(root, label, *, plans=False, sharing=True, from_admin=False):
    """Check every old row, then the exact new table names in each database."""
    import backup_tool
    import release_check

    match = release_check.compare(root, label)
    registry = {"sms_settings", "sms_subscriptions", "sms_history"}
    gallery = set()
    if not from_admin:
        registry.update({"admin_history", "customer_notes", "owner_holds", "cost_months", "cost_provider"})
        gallery.add("screen_admin_pause")
    if sharing:
        registry.update({"family_owner_epochs", "family_member_epochs", "family_config",
                         "family_pairs", "family_screens", "family_tv_requests"})
        gallery.update({"family_agreements", "family_decisions", "family_revisions", "family_optouts",
                        "family_reviews", "family_review_items", "family_future", "family_jobs", "family_sources"})
    if plans:
        registry.update({"plan_migration", "household_plans", "plan_changes"})
    for name in backup_tool._inventory(root):
        if name == "tv-token":
            continue
        expected = registry if name == backup_tool.REGISTRY else gallery
        with closing(release_check.readonly(root / label / name)) as old, \
                closing(release_check.readonly(root / name)) as new:
            added = release_check.required(new, name) - release_check.required(old, name)
            assert added == expected, ("Unexpected schema additions", added ^ expected)
    assert match["new_tables"] == len(registry) + match["households"] * len(gallery)
    return match


def baseline():
    import release_check
    from pilot.sharing import TERMS
    from test_slides import jpeg
    from test_upgrade import InPlace, bearer

    system = dict(os.environ)
    f = InPlace()
    f.setUp()
    try:
        image = jpeg(320, 240, "green")
        with closing(f.g.connect()) as db, db:
            db.execute("UPDATE photos SET jpeg=?", (image,))
        with closing(TestClient(f.build(), base_url=BASE, headers=WEB)) as c:
            def approve(owner, amazon=False):
                channel = {"X-Framelee-Channel": "amazon"} if amazon else {}
                ch = c.post("/manage/pair/start", headers=channel).raise_for_status().json()
                c.post("/manage/pair/approve", headers=owner,
                       json=dict(code=ch["code"], name="Living room", terms=TERMS)).raise_for_status()
                return bearer(ch["secret"])

            def finish(challenge):
                return bearer(c.post("/manage/pair/poll", headers=challenge).raise_for_status().json()["token"])

            def enroll(name, number, **extra):
                return c.post("/manage/homes", headers=f.admin,
                              json=dict(name=name, number=number, **extra)).raise_for_status().json()

            def upload(headers):
                return c.post("/manage/library/upload", headers=headers, content=image).raise_for_status().json()["id"]

            assert c.get("/health").json()["edition"] == "3.1"
            family = bearer(enroll("Oak", f.other)["code"])
            business = bearer(enroll("Cafe", "+12025550195", mode="business")["code"])
            invite = dict(name="Sam", request_id=secrets.token_hex(16), method="link")
            enroll("Pending", "+12025550196", invite=invite)
            homes = c.get("/manage/account", headers=f.admin).json()["homes"]
            original_tv = finish(approve(f.admin))
            private_tv = finish(approve(family))
            amazon_tv = finish(approve(family, True))
            pending_tv = approve(business)
            c.put("/manage/senders", headers=family, json=dict(name="Dad", number=f.sender)).raise_for_status()
            gone = upload(family)
            c.delete("/manage/image/" + gone, headers=family).raise_for_status()
            private = upload(family)
            shared = upload(family | {"X-Framelee-Terms": TERMS})
            c.put("/manage/mode", headers=business, json=dict(mode="personal")).raise_for_status()
            upload(business)
            c.put("/manage/mode", headers=business, json=dict(mode="business")).raise_for_status()
            with closing(sqlite3.connect(f.root / "households-v2" / homes[2]["id"] / "photos.sqlite")) as db, db:
                db.execute("INSERT INTO business_photos VALUES(?,'Guest','Approved',?)", (secrets.token_hex(24), image))
                db.execute("INSERT INTO review_queue VALUES(?,'Pending',?)", (secrets.token_hex(24), image))
                db.execute("INSERT INTO promotions VALUES(?,'Special',1,?)", (secrets.token_hex(24), image))
            c.post("/manage/login", json=dict(password=family["Authorization"].split()[1])).raise_for_status()
            c.post("/manage/register", json=dict(email="oak@example.org",
                   password=secrets.token_urlsafe(20), remember=True)).raise_for_status()
            f.send(c, f.number)
            state = dict(old=str(Path.cwd()), settings=dict(os.environ), session=c.cookies["ff24"],
                         original=original_tv, private=private_tv, amazon=amazon_tv, pending=pending_tv,
                         legacy=f.tv, shared=shared, personal=private, removed=gone)
        receipt = release_check.create(f.root, LABEL)
        assert (receipt["accounts"], receipt["sessions"], receipt["pairings"]) == (1, 1, 3)
        assert (receipt["photos"], receipt["removed"], receipt["pending"]) == (104, 1, 1)
        print("3.1 verified snapshot", receipt, flush=True)
        with patch.dict(os.environ, system, clear=True):
            child(ROOT, "upgrade", state)
    finally:
        f.doCleanups()


def verify_screens(c, state):
    def slides(device):
        response = c.get("/manage/slides", headers=state[device]).raise_for_status()
        if device == "amazon":
            assert response.headers["X-Framelee-Channel"] == "amazon"
        rows = response.json()["photos"]
        rendered = c.get("/manage/slide/" + rows[0]["id"], headers=state[device]).raise_for_status()
        assert rendered.headers["content-type"] == "image/jpeg"
        return [row["id"] for row in rows]

    assert len(c.get("/feed", headers=state["legacy"]).raise_for_status().json()["photos"]) == 100
    assert len(slides("original")) == 100
    assert set(slides("private")) == {state["personal"], state["shared"]}
    assert slides("amazon") == [state["shared"]]
    assert c.get("/manage/account", headers=WEB).raise_for_status().json()["name"] == "Oak"


def reopen(state, upgrade):
    import backup_tool
    import main
    import release_check
    from test_slides import jpeg
    from test_upgrade import bearer

    root = Path(os.environ["FRAME_DIR"])
    admin = bearer(os.environ["FRAME_PASSWORD"])

    def client(app):
        c = TestClient(app, base_url=BASE)
        c.cookies.set("ff24", state["session"], path="/manage/")
        return closing(c)

    if not upgrade:
        with client(main.app) as c:
            assert c.get("/health").json()["edition"] == "3.1"
            verify_screens(c, state)
        print("PASS old service reopened the upgraded registry and all prior screens", flush=True)
        return

    with client(main.build()) as c:
        match = compare_upgrade(root, LABEL, plans=True)
        health = release_check.service(c, root, 4)
        assert health["plans"] == health["grandfathered"] == 4 and not health["billing_enabled"]
        print("4.2 verified upgrade", match, health, flush=True)
        rows = c.get("/manage/plans", headers=admin).raise_for_status().json()["homes"]
        assert [r["plan"] for r in rows] == ["family_plus", "family_plus", "business", "family_plus"]
        assert [r["photos"] for r in rows] == [100, 2, 2, 0]
        assert c.get("/manage/removed", headers=WEB).json()[0]["id"] == state["removed"]
        verify_screens(c, state)
        another = c.post("/manage/pair/poll", headers=state["pending"]).raise_for_status().json()
        assert c.get("/manage/slides", headers=bearer(another["token"])).raise_for_status().json()["photos"]
        c.put("/manage/homes/" + rows[1]["home"] + "/plan", headers=admin,
              json=dict(plan="free", revision=1)).raise_for_status()
        personal = c.post("/manage/homes", headers=admin, json=dict(name="New",
                          number="+12025550197")).raise_for_status().json()["code"]
        assert c.get("/manage/plan", headers=bearer(personal)).json()["plan"] == "free"
    child(state["old"], "rollback", state)
    with client(main.build()) as c:
        verify_screens(c, state)
        owner = c.get("/manage/plan", headers=WEB).raise_for_status().json()
        assert owner["plan"] == "free" and owner["grandfathered"] and owner["revision"] == 2
        assert not c.get("/manage/plan", headers=bearer(personal)).json()["grandfathered"]

    with tempfile.TemporaryDirectory(prefix="framelee-restore-") as folder:
        archive, target = Path(folder) / "test.fbackup", Path(folder) / "restored"
        target.mkdir()
        secret = secrets.token_urlsafe(32)
        exported = backup_tool.export_volume(root, archive, secret)
        digest = exported["archive_sha256"]
        assert backup_tool.verify_archive(archive, secret, digest) == exported
        assert backup_tool.restore_volume(archive, target, secret, digest) == exported
        with patch.dict(os.environ, FRAME_DIR=str(target)):
            app = main.build()
            with client(app) as c:
                verify_screens(c, state)
                assert owner == c.get("/manage/plan", headers=WEB).json()
                assert not c.get("/manage/plan", headers=bearer(personal)).json()["grandfathered"]
                with patch("gallery.fetch", return_value=jpeg(200, 180, "blue")):
                    assert app.state.gallery.process()
                for path, device in (("/feed", "legacy"), ("/manage/slides", "original")):
                    assert c.get(path, headers=state[device]).json()["photos"][0]["caption"] == "New"
        print("PASS verified backup, restore, login, overage protection, pending MMS and TV access", flush=True)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable Python assertions for this rehearsal.")
    if len(sys.argv) == 1:
        run()
    elif sys.argv[1] == "baseline":
        baseline()
    else:
        payload = json.load(sys.stdin)
        with patch.dict(os.environ, payload["settings"]):
            reopen(payload, sys.argv[1] == "upgrade")

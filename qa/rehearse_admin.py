"""Exercise 4.2 against 4.1 and the earlier sharing release on a disposable volume."""
import json
import os
import secrets
import sys
import tempfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from rehearse_family import originals, request
from rehearse_plans import BASE, ROOT, WEB, child, compare_upgrade, run

BASELINE = "1061c4692041a47984c24739bc37db4d8070a089"
ADMIN_BASELINE = "3c1ef5fc61e336c9575bec2a0af3ecce3c24cd58"
LABEL = "before-admin-rehearsal"


def baseline():
    import release_check
    from test_family_sharing import FamilySharing
    from test_upgrade import bearer

    system = dict(os.environ)
    family = FamilySharing()
    family.setUp()
    try:
        store, f, req = family.store, family.f, family.req
        edition = req("/health").json()["edition"]
        assert edition in ("4.0","4.1")
        req("/admin/customers", status=200 if edition=="4.1" else 404)
        req("/admin/messaging", status=404)
        with closing(f.g.connect()) as db, db:
            db.execute("UPDATE photos SET jpeg=?", (store.jpg,))
        chosen, other = [row[0] for row in f.before[0][:2]]
        private, amazon = store.pair(False), store.pair()
        req("/family/decide", "POST", json=family.choice(family.agree(), chosen))
        assert [p["id"] for p in store.photos(amazon)] == [chosen]
        assert len(store.photos(private)) == 100
        account = req("/homes", "POST", json=dict(name="Oak", number=f.other)).json()
        owner = bearer(account["code"])
        home = req("/account").json()["homes"][1]["id"]
        req("/homes/"+home+"/plan", "PUT", json=dict(revision=1, plan="family_plus"))
        req("/library/upload", "POST", owner, content=store.jpg)
        ch = req("/pair/start", "POST").json()
        req("/pair/approve", "POST", owner, json=dict(code=ch["code"], name="Kitchen"))
        paired = bearer(req("/pair/poll", "POST", bearer(ch["secret"])).json()["token"])
        assert len(store.photos(paired)) == 1
        req("/login", "POST", WEB, json=dict(password=account["code"]))
        req("/register", "POST", WEB, json=dict(email="sample@example.org", password=secrets.token_urlsafe(24)))
        state = dict(old=str(Path.cwd()), settings=dict(os.environ), session=store.c.cookies["ff24"],
                     admin=f.admin, legacy=f.tv, private=private, amazon=amazon, paired=paired,
                     chosen=chosen, other=other, home=home, previous=edition)
        if edition=="4.1":
            exercise(store.c,state)
            records(store.c,state)
        match = release_check.create(f.root, LABEL)
        assert (match["photos"], match["pairings"], match["accounts"], match["sessions"]) == (101, 3, 1, 1)
        print("Verified "+edition+" snapshot", match, flush=True)
        with patch.dict(os.environ, system, clear=True):
            child(ROOT, "upgrade", state, script=__file__)
    finally:
        family.doCleanups()


def continuity(c, state):
    assert request(c, "account", WEB).json()["name"] == "Oak"
    assert request(c, "plan", WEB).json()["plan"] == "family_plus"
    photos = c.get("/feed", headers=state["legacy"]).raise_for_status().json()["photos"]
    assert len(photos) == 100
    assert len(request(c, "slides", state["private"]).json()["photos"]) == 100
    assert len(request(c, "slides", state["paired"]).json()["photos"]) == 1
    visible = request(c, "slides", state["amazon"]).json()["photos"]
    assert [p["id"] for p in visible] == [state["chosen"]]
    page = request(c, "family", state["admin"]).json()
    assert page["agreed"] and any(p["id"] == state["chosen"] and p["scope"] == "family" for p in page["photos"])
    assert not any(p["id"] == state["other"] and p["scope"] == "family" for p in page["photos"])


def exercise(c, state):
    admin = state["admin"]
    customer = "admin/customers/" + state["home"]
    data = request(c, customer, admin).json()
    assert data["registered"] and not data["held"] and not data["grandfathered"]
    assert data["grant_history"][0]["plan"] == "family_plus"
    request(c, customer+"/notes", admin, "POST", json=dict(text="Sample note", revision=data["revision"]))
    for pause in (True, False):
        screen, = request(c, customer, admin).json()["screens"]
        request(c, customer+"/screens/"+screen["id"], admin, "PUT",
                json=dict(revision=screen["revision"], paused=pause))
        assert bool(request(c, "slides", state["paired"]).json().get("blanked")) == pause
        assert len(request(c, "slides", state["amazon"]).json()["photos"]) == 1
    request(c, "homes/"+state["home"]+"/reset", admin, "POST", 409)
    month = request(c, "admin/costs", admin).json()["months"][0]
    month["book"]["settings"]["budget"] = 12.35
    request(c, "admin/costs/"+month["month"], admin, "PUT", json=month["book"])


def records(c, state):
    admin = state["admin"]
    report = request(c, "admin/costs", admin).json()
    assert report["summary"]["budget"] == 12.35 and report["billing_enabled"] is False
    owner = request(c, "admin/customers/" + state["home"], admin).json()
    assert owner["notes"][0]["text"] == "Sample note" and not owner["screens"][0]["admin_paused"]
    history = request(c, "admin/history", admin).json()["events"]
    assert [event["kind"] for event in history[:4]] == ["Updated cost records", "TV resumed", "TV paused", "Note added"]


def reopen(state, phase):
    import backup_tool
    import main
    import release_check

    root = Path(os.environ["FRAME_DIR"])
    saved = root / LABEL

    def client():
        c = TestClient(main.build(), base_url=BASE)
        c.cookies.set("ff24", state["session"], path="/manage/")
        return closing(c)

    with client() as c:
        if phase == "rollback":
            request(c, "admin/messaging", state["admin"], status=404)
            if state["previous"]=="4.1":
                records(c,state)
            else:
                request(c, "admin/customers", state["admin"], status=404)
            continuity(c, state)
            print("PASS "+state["previous"]+" reopened the same volume, owner session and TV permissions", flush=True)
            return
        admin_version = state["previous"]=="4.1"
        match = compare_upgrade(root, LABEL, sharing=False, from_admin=admin_version)
        assert match["new_tables"] == (3 if admin_version else 10) and match["advanced_checkins"] == 0
        service = release_check.service(c, root, 2)
        assert service["admin_customers"] == 2 and service["grandfathered"] == 1
        assert not any(service[k] for k in ("owner_holds", "admin_pauses", "billing_enabled"))
        assert release_check.compare(root, LABEL) == match
        assert service["sms_paused"] and not service["sms_released"] and not service["sms_attempts"]
        print("PASS exact 4.2 migration and read-only checks", match, service, flush=True)
        continuity(c, state)
        if not admin_version:
            exercise(c, state)
        records(c,state)
        originals(saved, root)
    child(state["old"], "rollback", state, script=__file__)
    with client() as c:
        continuity(c, state)
        records(c, state)
    with tempfile.TemporaryDirectory(prefix="framelee-admin-restore-") as folder:
        archive, target = Path(folder) / "test.fbackup", Path(folder) / "restored"
        target.mkdir()
        secret = secrets.token_urlsafe(32)
        exported = backup_tool.export_volume(root, archive, secret)
        digest = exported["archive_sha256"]
        assert backup_tool.verify_archive(archive, secret, digest) == exported
        assert backup_tool.restore_volume(archive, target, secret, digest) == exported
        with patch.dict(os.environ, FRAME_DIR=str(target)), client() as c:
            continuity(c, state)
            records(c, state)
            originals(saved, target)
    print("PASS encrypted restore preserved photos, approval, owner, TV credentials, notes and costs", flush=True)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable Python assertions for this rehearsal.")
    if len(sys.argv) == 1:
        run(ADMIN_BASELINE, script=__file__)
        run(BASELINE, script=__file__)
    elif sys.argv[1:] == ["baseline"]:
        baseline()
    elif sys.argv[1:] in (["upgrade"], ["rollback"]):
        payload = json.load(sys.stdin)
        with patch.dict(os.environ, payload["settings"]):
            reopen(payload, sys.argv[1])
    else:
        raise SystemExit("Run without arguments from the repository root.")

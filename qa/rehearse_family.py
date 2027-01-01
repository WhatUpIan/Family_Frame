"""Exercise family sharing across a real 4.0 upgrade, code rollback and encrypted restore."""
import json
import os
import secrets
import sys
import tempfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from fastapi.testclient import TestClient

from rehearse_plans import BASE, ROOT, WEB, child, compare_upgrade, run

BASELINE = "cea70ca7a3cc1c8b3292e119a57d2bd187d65452"
LABEL = "before-family-rehearsal"
PREVIEW = {"X-Framelee-Channel": "amazon", "X-Framelee-Family": "family-v1"}


def baseline():
    # Import from the archive only after the parent has stripped deployment settings.
    import release_check
    from test_store_sharing import Store

    system = dict(os.environ)
    store = Store()
    store.setUp()
    try:
        f, req = store.f, store.req
        assert req("/health").json()["edition"] == "4.0"
        req("/family", status=404)
        with closing(f.g.connect()) as db, db:
            db.execute("UPDATE photos SET jpeg=?", (store.jpg,))
        preview = store.pair() | PREVIEW
        displays = req("/displays").json()
        screen = next(s for s in displays["screens"] if s["name"] == "A new TV")
        req("/displays/" + screen["id"], "PUT", json=dict(
            name="Den", context=displays["context"], revision=screen["revision"]))
        old_tv, private = store.pair(), store.pair(False)
        store.text("FRAMELEE AGREE")
        store.text("Withdrawn", True)
        assert store.c.app.state.gallery.process()
        protected = store.photos(old_tv)[0]["id"]
        store.text("FRAMELEE OFF")
        store.text("FRAMELEE AGREE")
        assert not store.photos(old_tv)
        keep, stop = [req("/library/upload", "POST", store.yes, content=store.jpg).json()["id"]
                      for _ in range(2)]
        other = req("/homes", "POST", json=dict(name="Oak", number=f.other)).json()
        store.c.post("/manage/login", headers=WEB, json=dict(password=other["code"])).raise_for_status()
        store.c.post("/manage/register", headers=WEB, json=dict(email="oak@example.org",
                     password=secrets.token_urlsafe(20), remember=True)).raise_for_status()
        active, removed, edited, declined = [row[0] for row in f.before[0][:4]]
        state = dict(old=str(Path.cwd()), settings=dict(os.environ), session=store.c.cookies["ff24"],
                     owner=f.admin, sender=f.sender, legacy=f.tv, private=private, old_tv=old_tv,
                     preview=preview, screen=screen["id"], protected=protected, keep=keep, stop=stop,
                     active=active, removed=removed, edited=edited, declined=declined)
        match = release_check.create(f.root, LABEL)
        assert (match["photos"], match["pairings"], match["accounts"], match["sessions"]) == (103, 3, 1, 1)
        print("4.0 verified snapshot", match, flush=True)
        with patch.dict(os.environ, system, clear=True):
            child(ROOT, "upgrade", state, script=__file__)
    finally:
        store.doCleanups()


def originals(saved, root):
    """Compare the actual bytes again after edits, including a remove/restore that changes row order."""
    import release_check

    assert (saved / "tv-token").read_bytes() == (root / "tv-token").read_bytes()
    for file, query in (("family.sqlite", "SELECT * FROM photos ORDER BY id"),
                        (release_check.REGISTRY, "SELECT rowid,* FROM devices ORDER BY rowid"),
                        (release_check.REGISTRY, "SELECT rowid,* FROM store_devices ORDER BY rowid")):
        with closing(release_check.readonly(saved / file)) as old, closing(release_check.readonly(root / file)) as new:
            assert old.execute(query).fetchall() == new.execute(query).fetchall(), query


def request(c, path, who, method="GET", status=200, **kwargs):
    result = c.request(method, "/manage/" + path, headers=who, **kwargs)
    assert result.status_code == status, (method, path, result.status_code, status)
    return result


def screens(c, state, visible):
    def ids(response):
        return {p["id"] for p in response.json()["photos"]}

    assert request(c, "account", WEB).json()["name"] == "Oak"
    assert len(ids(c.get("/feed", headers=state["legacy"]).raise_for_status())) == 100
    assert len(ids(request(c, "feed", state["private"]))) == 103
    assert ids(request(c, "displays/preview?screen=" + state["screen"], state["owner"])) == visible
    for tv in (state["old_tv"], state["preview"]):
        slides = request(c, "slides", tv)
        assert slides.headers["X-Framelee-Channel"] == "amazon"
        assert ids(slides) == ids(request(c, "feed", tv)) == visible
        for key in ("active", "removed", "edited", "stop", "keep", "protected", "declined"):
            photo = state[key]
            for prefix in ("image/", "slide/"):
                request(c, prefix + photo, tv, status=200 if photo in visible else 404)


def selection(page, *ids):
    revisions = {p["id"]: p["revision"] for p in page["photos"]}
    return dict(context=page["context"], version=page["version"],
                photos=[dict(id=key, revision=revisions[key]) for key in ids])


def review(c, state, key):
    owner = state["owner"]
    page = request(c, "family", owner).json()
    body = selection(page, key) | dict(member=page["member_ids"][state["sender"]])
    issued = request(c, "family/invite", owner, "POST", json=body).json()
    token = urlsplit(issued["url"]).fragment
    claimed = request(c, "family/review/claim", {}, "POST", json=dict(token=token)).json()
    review = {"X-Framelee-Review": claimed["session"]}
    request(c, "family/review/thumbnail/" + key, review, status=403)
    request(c, "family/verify", owner, "POST", json=dict(
        context=page["context"], id=issued["id"], code=claimed["code"]))
    request(c, "family/review/thumbnail/" + key, review)
    return review


def authorize(c, state):
    from test_upgrade import bearer

    owner = state["owner"]
    page = request(c, "family", owner).json()
    assert not page["agreed"] and not page["screens"] and not page["invitations"]
    assert page["version"] == "family-v1"
    assert {p["id"] for p in page["photos"] if p["scope"] == "amazon"} == {state["keep"], state["stop"]}
    assert not any(p["scope"] == "family" for p in page["photos"])
    agreement = dict(context=page["context"], version=page["version"])
    challenge = request(c, "pair/start", PREVIEW, "POST").json()
    state["pending"] = bearer(challenge["secret"]) | PREVIEW
    grant = request(c, "pair/approve", owner, "POST", json=agreement | dict(
        code=challenge["code"], name="Kitchen", mode="personal", agreement="tv")).json()
    state["retired"] = "family/tv/" + grant["request"] + "/accept"
    context = request(c, "displays", owner).json()["context"]
    for pause in (True, False):
        request(c, "displays", owner, "PUT", json=dict(context=context, blanked=pause))
        request(c, "pair/poll", state["pending"], "POST", 410)
    request(c, state["retired"], state["pending"], "POST", 403)

    screens(c, state, {state["keep"], state["stop"]})
    offer, = request(c, "family", owner).json()["screens"]
    assert offer["name"] == "Den" and offer["id"] == state["screen"] and offer["revision"]
    body = agreement | dict(screen=offer["id"], revision=offer["revision"])
    grant = request(c, "family/tv", owner, "POST", json=body).json()
    path = "family/tv/" + grant["request"] + "/accept"
    request(c, path, state["old_tv"] | PREVIEW, "POST", 403)
    assert request(c, "slides", state["preview"]).json()["familyAgreement"]["request"] == grant["request"]
    request(c, path, state["preview"], "POST")
    screens(c, state, {state["keep"], state["stop"]})


def decisions(c, state):
    owner = state["owner"]
    page = request(c, "family", owner).json()
    assert page["agreed"] and not request(c, "family", WEB).json()["agreed"]
    request(c, "family/decide", owner, "POST", json=selection(page, state["stop"]) | dict(decision="withdraw"))
    request(c, "family/decide", owner, "POST", json=selection(page, state["active"], state["removed"]) |
            dict(decision="share", permission=True))
    refused = review(c, state, state["declined"])
    request(c, "family/review/decide", refused, "POST", json=dict(
        version=page["version"], decline=[state["declined"]]))
    state["stale"] = selection(page, state["edited"]) | dict(decision="share", permission=True)
    state["caption"] = next(p["caption"] for p in page["photos"] if p["id"] == state["edited"])
    state["review"] = review(c, state, state["edited"])
    screens(c, state, {state["keep"], state["active"], state["removed"]})
    pair = state["keep"] + "." + state["removed"]
    state["pair"] = "slide/" + pair + "?layout=pair"
    for tv in (state["old_tv"], state["preview"]):
        assert request(c, "slides?pair=true", tv).json()["photos"][0]["id"] == pair
        request(c, state["pair"], tv)


def rollback(c, state):
    owner = state["owner"]
    request(c, "family", owner, status=404)
    request(c, "pair/poll", state["pending"], "POST", 410)
    screens(c, state, {state["keep"]})
    # The old service knows nothing about family permissions. Make its writes
    # restore identical content under the same IDs and challenge stale choices.
    for caption in ("Corrected", state["caption"]):
        request(c, "library/photos/" + state["edited"], owner, "PATCH", json=dict(caption=caption))
    for key in ("removed", "declined"):
        request(c, "image/" + state[key], owner, "DELETE")
        request(c, "restore/" + state[key], owner, "POST")
    screens(c, state, {state["keep"]})
    print("PASS 4.0 rollback kept withdrawals closed and private screens working", flush=True)


def verify(c, state):
    owner = state["owner"]
    page = request(c, "family", owner).json()
    assert page["agreed"] and not page["invitations"]
    assert not request(c, "family", WEB).json()["agreed"]
    request(c, "pair/poll", state["pending"], "POST", 410)
    request(c, state["retired"], state["pending"], "POST", 403)
    request(c, "family/decide", owner, "POST", 409, json=state["stale"])
    request(c, "family/review/thumbnail/" + state["edited"], state["review"], status=403)
    request(c, "family/review/decide", state["review"], "POST", 403, json=dict(
        version=page["version"], share=[state["edited"]], agree=True, permission=True))
    for key in ("protected", "declined"):
        request(c, "family/decide", owner, "POST", 403, json=selection(page, state[key]) |
                dict(decision="share", permission=True))
    screens(c, state, {state["keep"], state["active"]})
    for tv in (state["old_tv"], state["preview"]):
        request(c, state["pair"], tv, status=404)
    request(c, state["pair"], state["private"])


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
            rollback(c, state)
            return
        match = compare_upgrade(root, LABEL)
        assert match["households"] == 2 and match["advanced_checkins"] == 0
        service = release_check.service(c, root, 2)
        assert service["plans"] == 2 and not service["billing_enabled"]
        print("PASS family migration", match, service, flush=True)
        authorize(c, state)
        decisions(c, state)
    child(state["old"], "rollback", state, script=__file__)
    with client() as c:
        verify(c, state)
        originals(saved, root)

    with tempfile.TemporaryDirectory(prefix="framelee-family-restore-") as folder:
        archive, target = Path(folder) / "test.fbackup", Path(folder) / "restored"
        target.mkdir()
        secret = secrets.token_urlsafe(32)
        exported = backup_tool.export_volume(root, archive, secret)
        digest = exported["archive_sha256"]
        assert backup_tool.verify_archive(archive, secret, digest) == exported
        assert backup_tool.restore_volume(archive, target, secret, digest) == exported
        with patch.dict(os.environ, FRAME_DIR=str(target)), client() as c:
            verify(c, state)
            originals(saved, target)
        print("PASS restart and encrypted restore preserved image and device bytes and rejected stale decisions",
              flush=True)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable Python assertions for this rehearsal.")
    if len(sys.argv) == 1:
        run(BASELINE, script=__file__)
    elif sys.argv[1:] == ["baseline"]:
        baseline()
    elif sys.argv[1:] in (["upgrade"], ["rollback"]):
        payload = json.load(sys.stdin)
        with patch.dict(os.environ, payload["settings"]):
            reopen(payload, sys.argv[1])
    else:
        raise SystemExit("Run without arguments from the repository root.")

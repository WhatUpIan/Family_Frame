"""Framelee web surfaces and continuity of the existing household service."""
import secrets
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

import test_upgrade
from pilot.media import Gallery
from test_upgrade import bearer


class Framelee(unittest.TestCase):
    def setUp(self):
        self.f = test_upgrade.InPlace()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)

    def client(self):
        return TestClient(self.f.build(), base_url="https://example.org", headers={"X-Frame": "portal"})

    def test_public_page_and_private_portal(self):
        with self.client() as c:
            for accept in ("*/*", "application/json"):
                r = c.get("/", headers={"Accept": accept})
                self.assertEqual(r.json(), {"status": "Family Frame is online."})
                self.assertIn("Accept", r.headers["vary"])
            page = c.get("/", headers={"Accept": "text/html,application/xhtml+xml"})
            self.assertIn("Who’s in your", page.text)
            self.assertIn('data-theme="light"', page.text)
            self.assertNotIn(self.f.number, page.text)
            self.assertNotIn(self.f.token, page.text)
            self.assertIn("Accept", page.headers["vary"])
            self.assertTrue(c.get("/health").json()["ok"])
            self.assertTrue(c.get("/manage/health").json()["snapshot_complete"])
            portal = c.get("/manage/")
            self.assertIn('data-theme="dark"', portal.text)
            self.assertIn("Add photos", portal.text)
            self.assertIn("no-store", portal.headers["cache-control"])
            self.assertIn("default-src 'self'", portal.headers["content-security-policy"])
            for file in ("framelee.css", "site.css", "base.css", "wordmark-on-dark.svg",
                         "wordmark-on-light.svg", "ee.svg", "icon-orange.svg", "icon-orange.png",
                         "dm-sans.woff2", "frame.jpg", "family.jpg", "friends.jpg"):
                asset = c.get("/manage/brand/" + file)
                self.assertEqual(asset.status_code, 200, file)
                self.assertEqual(asset.content, (Path(__file__).parent / "pilot/brand" / file).read_bytes())
            for path in ("app.py", "pilot.sqlite", "%2e%2e%2faccounts.py"):
                self.assertEqual(c.get("/manage/brand/" + path).status_code, 404)
            for path in ("account", "archive", "feed", "removed", "profile"):
                self.assertEqual(c.get("/manage/" + path).status_code, 401)

    def test_existing_household_session_invite_and_tv_after_restart(self):
        f = self.f
        login = dict(email="river@example.org", password=secrets.token_urlsafe(20), remember=True)
        with self.client() as old:
            code = old.post("/manage/homes", headers=f.admin, json={
                "name": "River", "number": f.other
            }).json()["code"]
            old.post("/manage/login", json={"password": code}).raise_for_status()
            old.post("/manage/register", json=login).raise_for_status()
            old.put("/manage/senders", json={"name": "Pat", "number": f.sender}).raise_for_status()
            challenge = old.post("/manage/pair/start").json()
            old.post("/manage/pair/approve", json={"code": challenge["code"], "name": "Den"}).raise_for_status()
            tv = bearer(old.post("/manage/pair/poll", headers=bearer(challenge["secret"])).json()["token"])
            old.put("/manage/style", json=dict(layout=1, frame=2, surround=1, caption=0, duration=2)).raise_for_status()
            home = old.get("/manage/account", headers=f.admin).json()["homes"][1]["id"]
            gallery = Gallery(f.root / "households-v2" / home)
            gallery.save(b"kept", "Pat", "Sunday")
            gallery.save(b"removed", "Pat", "Monday")
            deleted, kept = old.get("/manage/feed").json()["photos"]
            old.delete("/manage/image/" + deleted["id"]).raise_for_status()
            invitation = old.post("/manage/homes", headers=f.admin, json=dict(
                number="+12025550102", name="Hill", invite=dict(name="Lee", cell="+12025550103",
                method="messages", request_id=secrets.token_hex(16)))).json()["message"]
            before = old.get("/manage/account").json()
            session = old.cookies.get("ff24")

        with self.client() as new:
            new.cookies.set("ff24", session, domain="example.org", path="/manage/")
            self.assertEqual(new.get("/manage/account").json(), before)
            self.assertEqual(new.get("/manage/profile").json()["email"], login["email"])
            self.assertEqual(new.get("/manage/feed", headers=tv).json()["photos"], [kept])
            self.assertEqual(new.get("/manage/image/" + kept["id"]).content, b"kept")
            self.assertEqual(new.get("/manage/removed").json(), [deleted])
            self.assertEqual(new.get("/manage/archive").status_code, 403)
            self.assertEqual(new.get("/feed", headers=f.tv).status_code, 200)
            self.assertEqual(f.rows(f.root), f.before)
            new.post("/manage/login", json=login).raise_for_status()
            new.post("/manage/activate", json=dict(invitation=invitation.split("#invite=")[1],
                     email="hill@example.org", password=secrets.token_urlsafe(20))).raise_for_status()
            self.assertEqual(new.get("/manage/account").json()["name"], "Hill")
            self.assertEqual(new.get("/manage/image/" + kept["id"]).status_code, 404)

"""Exercise the store reviewer with disposable data through the real HTTP boundary."""
import hashlib
import secrets
import sqlite3
import time
import unittest
from contextlib import closing
from pathlib import Path

from fastapi.testclient import TestClient

import test_upgrade

STORE = {"X-Framelee-Channel": "amazon"}
WEB = {"X-Frame": "website"}


class Reviewer(unittest.TestCase):
    def setUp(self):
        self.f = test_upgrade.InPlace()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.c = TestClient(self.f.build(), base_url="https://example.org")
        self.addCleanup(self.c.close)
        self.path = self.f.root / "households-v2" / "pilot.sqlite"
        self.key = secrets.token_urlsafe(32)
        self.verifier = hashlib.sha256(self.key.encode()).hexdigest()

    def provision(self):
        from pilot import store_review
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("PRAGMA foreign_keys=ON")
            store_review.provision(db, self.verifier, 90)

    def start(self, store=True):
        r = self.c.post("/manage/pair/start", headers=STORE if store else {})
        self.assertEqual(r.status_code, 200)
        if store:
            self.assertEqual(r.headers.get("X-Framelee-Channel"), "amazon")
            qr = self.c.get("/manage/pair/qr/"+r.json()["code"],headers=STORE)
            self.assertEqual(qr.headers.get("X-Framelee-Channel"), "amazon")
        return r.json()

    def link(self, challenge, **change):
        payload = dict(login="amazon-review", access=self.key, code=challenge["code"], agree=True)
        payload.update(change)
        return self.c.post("/manage/review/pair", headers=WEB, json=payload)

    def poll(self, ch):
        return self.c.post("/manage/pair/poll", headers=test_upgrade.bearer(ch["secret"]))

    def test_private_page_and_disabled_by_default(self):
        page = self.c.get("/review")
        self.assertEqual(page.status_code, 200)
        self.assertIn('type="password"', page.text)
        self.assertIn("noindex", page.headers["x-robots-tag"])
        self.assertIn("no-store", page.headers["cache-control"])
        self.assertNotIn("/review", self.c.get("/sitemap.xml").text)
        self.assertNotIn(self.key, page.text)
        ch = self.start()
        self.assertEqual(self.link(ch).status_code, 401)
        self.assertEqual(self.poll(ch).json(), {"pending": True})

    def test_only_demo_receives_one_time_device(self):
        self.provision()
        before = self.c.get("/manage/account?mine=true", headers=self.f.admin).json()
        ch = self.start()
        result = self.link(ch)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertFalse(result.cookies)
        self.assertNotIn(self.key, result.text)
        self.assertEqual(self.link(ch).status_code, 409)
        self.assertEqual(self.c.post("/manage/pair/approve", headers=self.f.admin,
            json={"code": ch["code"], "name":"test", "terms":"2026-12"}).status_code, 409)
        r = self.poll(ch)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(set(r.json()), {"pending","token"})
        self.assertFalse(r.json()["pending"])
        self.assertEqual(self.poll(ch).status_code,410)
        token = r.json()["token"]
        access = test_upgrade.bearer(token)
        listing = self.c.get("/manage/slides?pair=true",headers=access)
        self.assertEqual(listing.status_code,200)
        self.assertEqual(self.c.get("/manage/slides",headers=access|STORE).headers.get("X-Framelee-Channel"),"amazon")
        photos = listing.json()["photos"]
        self.assertEqual(len(photos),3)
        for file, photo in zip(("family","friends","frame"),photos):
            self.assertRegex(photo["id"], r"^[0-9a-f]{48}$")
            r = self.c.get("/manage/slide/"+photo["id"], headers=access)
            self.assertEqual(r.content,(Path("pilot/brand")/(file+".jpg")).read_bytes())
            self.assertEqual(r.headers["content-type"],"image/jpeg")
            self.assertIn("no-store",r.headers["cache-control"])
        old = self.f.before[0][0][0]
        for path in (old, photos[0]["id"]+"."+old, "p"+old):
            self.assertEqual(self.c.get("/manage/slide/"+path, headers=access).status_code,404)
        for value in (self.key, token):
            for path in ("/manage/account","/manage/feed","/manage/profile","/manage/image/"+old,
                         "/manage/archive","/feed","/image/"+old):
                self.assertIn(self.c.get(path,headers=test_upgrade.bearer(value)).status_code,(401,403,404))
        self.assertEqual(self.c.get("/manage/account?mine=true",headers=self.f.admin).json()["devices"],before["devices"])
        self.assertEqual(self.f.rows(self.f.root), self.f.before)
        self.assertEqual(self.c.get("/image/"+old,headers=self.f.tv).content,b"jpeg\x00")
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM homes").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM accounts").fetchone()[0],0)
            self.assertNotIn(self.key, "\n".join(db.iterdump()))
            self.assertNotIn(token, "\n".join(db.iterdump()))

    def test_credentials_expiry_and_channel_isolation(self):
        self.provision()
        ch = self.start()
        invalid = self.c.post("/manage/review/pair", json=dict(login="amazon-review", access=self.key, code=ch["code"], agree=True))
        self.assertEqual(invalid.status_code,403)
        for change in (dict(access=self.verifier),dict(login="elsewhere"),dict(access=self.f.password),
                       dict(agree=False),dict(agree="false"),dict(code="unexpected")):
            r = self.link(ch,**change)
            self.assertIn(r.status_code,(401,403,422))
            self.assertNotIn(self.key,r.text)
        self.assertEqual(self.poll(ch).json(),{"pending":True})
        legacy = self.start(store=False)
        self.assertEqual(self.link(legacy).status_code,409)
        self.assertEqual(self.c.post("/manage/pair/approve", headers=self.f.admin,
            json={"code":legacy["code"],"name":"Original"}).status_code,200)
        self.assertEqual(self.poll(legacy).json()["number"],self.f.number)
        self.assertEqual(self.link(ch).status_code,200)
        token = test_upgrade.bearer(self.poll(ch).json()["token"])
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE review_devices SET expires=?", (int(time.time())-1,))
        self.assertEqual(self.c.get("/manage/slides",headers=token).status_code,401)
        ch = self.start()
        self.assertEqual(self.link(ch).status_code,200)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE review_access SET expires=0")
        self.assertEqual(self.poll(ch).status_code,410)
        self.assertEqual(self.link(self.start()).status_code,401)

    def test_revoke_removes_devices_and_reserved_challenges(self):
        self.provision()
        from pilot import store_review
        ch = self.start()
        self.assertEqual(self.link(ch).status_code,200)
        token = test_upgrade.bearer(self.poll(ch).json()["token"])
        pending = self.start()
        self.assertEqual(self.link(pending).status_code,200)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("PRAGMA foreign_keys=ON")
            with self.assertRaises(ValueError):
                store_review.provision(db,self.verifier,90)
            store_review.revoke(db)
        self.assertEqual(self.poll(pending).status_code,410)
        self.assertEqual(self.c.get("/manage/slides", headers=token).status_code,401)
        self.assertEqual(self.link(self.start()).status_code,401)
        self.assertEqual(self.c.get("/feed",headers=self.f.tv).status_code,200)

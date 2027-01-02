"""Verified deletion is an offline operator operation. A ticket cannot delete anything."""
import hashlib
import os
from pathlib import Path
import secrets
import sqlite3
import tempfile
import unittest
from contextlib import closing
from unittest.mock import patch

from fastapi.testclient import TestClient

from backup_tool import REGISTRY, _manifest
import test_upgrade
from test_slides import jpeg


class PrivacyWork(unittest.TestCase):
    def setUp(self):
        self.f = test_upgrade.InPlace()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.c = TestClient(self.f.build(), base_url="https://example.org")
        self.addCleanup(self.c.close)
        self.target = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.email = "operator@example.org"
        self.ref = secrets.token_hex(16)
        for name,number in (("First",self.f.other),("Second","+12025550199")):
            owner = test_upgrade.bearer(self.c.post("/manage/homes",headers=self.f.admin,
                        json={"name":name,"number":number}).raise_for_status().json()["code"])
            self.c.post("/manage/library/upload",headers=owner,content=jpeg(110,180,"blue")).raise_for_status()
            self.c.put("/manage/senders",headers=owner,
                       json={"name":"Allowed","number":self.f.sender}).raise_for_status()
            ch = self.c.post("/manage/pair/start").raise_for_status().json()
            self.c.post("/manage/pair/approve",headers=owner,json={"code":ch["code"],"name":"Screen"}).raise_for_status()
            self.c.post("/manage/pair/poll",headers=test_upgrade.bearer(ch["secret"])).raise_for_status()
        homes = self.c.get("/manage/account",headers=self.f.admin).json()["homes"]
        self.first,self.second = [h["id"] for h in homes[1:]]
        self.ticket = dict(kind="support",topic="privacy",name="Example",email=self.email,
                      message="Delete my account and the associated frame",request_id=self.ref,consent=True)
        self.c.post("/manage/inquiries",headers={"X-Frame":"website"},json=self.ticket).raise_for_status()
        with closing(sqlite3.connect(self.f.root/REGISTRY)) as db,db:
            # A fake activated login plus an active code, rate limit, and provider opt-out.
            db.execute("INSERT INTO accounts VALUES(?,?,X'10',X'20','fake-recovery')",(self.first,self.email))
            db.execute("INSERT INTO sessions VALUES('fake-session',?,9999999999)",(self.first,))
            db.execute("INSERT INTO verified_emails VALUES(?,?)",(self.first,self.email))
            db.execute("INSERT INTO email_codes VALUES(?,'verify',?,'testcode',NULL,9999999999)",(self.first,self.email))
            db.execute("INSERT INTO email_limits VALUES(?,'verify',123)",(hashlib.sha256(self.email.encode()).hexdigest(),))
            db.execute("INSERT INTO sms_stops VALUES(?)",(self.f.sender,))

    def accept(self):
        with closing(sqlite3.connect(self.f.root/REGISTRY)) as db,db:
            db.execute("UPDATE inquiries SET state='reviewing' WHERE request_id=?",(self.ref,))

    def prepare(self, **changes):
        from pilot import privacy_ops
        args=dict(source=self.f.root,target=self.target,home=self.first,reference=self.ref[:10].upper(),
                  verified=True)
        return privacy_ops.prepare(**(args|changes))

    def test_verified_account_copy_is_complete_and_does_not_edit_source(self):
        self.accept()
        with closing(sqlite3.connect(self.f.root/REGISTRY)) as db, db:
            for home in (self.first, self.second):
                db.execute("UPDATE household_plans SET plan='family_plus',revision=2 WHERE home=?", (home,))
                db.execute("INSERT INTO plan_changes VALUES(?,2,'free','family_plus',123)", (home,))
                db.execute("INSERT INTO sms_subscriptions VALUES(?, 'recipient','line',?,'updates-1',123)",(home,home))
                db.execute("""INSERT INTO sms_history(event,home,recipient,ending,kind,status,detail,at,occurred,cents)
                    VALUES(?,?,'recipient','0199','receipt','Delivered','',123,123,2)""",(home,home))
        before = _manifest(self.f.root,"test")
        result = self.prepare()
        self.assertEqual(result["remaining_frames"],2)
        self.assertNotIn(self.email,str(result))
        self.assertEqual(_manifest(self.f.root,"test"),before)
        new = _manifest(self.target,"test")
        self.assertNotIn("households-v2/"+self.first+"/photos.sqlite",new["files"])
        other="households-v2/"+self.second+"/photos.sqlite"
        for file in ("family.sqlite","tv-token",other):
            with self.subTest(file=file):
                self.assertEqual(new["files"][file].get("rows"),before["files"][file].get("rows"))
        self.assertEqual(self.f.rows(self.target),self.f.before)
        self.assertEqual((self.target/"tv-token").read_bytes(),(self.f.root/"tv-token").read_bytes())
        with closing(sqlite3.connect(self.target/REGISTRY)) as db:
            for table in ("inquiries","accounts","sessions","verified_emails","email_codes","email_limits"):
                self.assertEqual(db.execute("SELECT count(*) FROM "+table).fetchone()[0],0,table)
            self.assertEqual(db.execute("SELECT id FROM homes").fetchall(),[(self.second,)])
            self.assertEqual(set(db.execute("SELECT home FROM household_plans")),
                             {("original",), (self.second,)})
            self.assertEqual(db.execute("SELECT home,plan FROM plan_changes").fetchall(),
                             [(self.second, "family_plus")])
            for table in ("devices","senders"):
                self.assertEqual(db.execute("SELECT home FROM "+table).fetchall(),[(self.second,)])
            self.assertEqual(db.execute("SELECT cell FROM sms_stops").fetchone(),(self.f.sender,))
            self.assertEqual(db.execute("SELECT home FROM sms_subscriptions").fetchall(),[(self.second,)])
            self.assertEqual(db.execute("SELECT home,ending,recipient FROM sms_history WHERE home IS NULL").fetchall(),
                             [(None,None,None)])
            self.assertEqual(db.execute("SELECT sum(cents) FROM sms_history").fetchone(),(4,))
        self.assertNotIn(self.email.encode(),(self.target/REGISTRY).read_bytes())
        with patch.dict(os.environ,FRAME_DIR=str(self.target)), TestClient(self.f.build()) as test:
            self.assertEqual(test.get("/feed",headers=self.f.tv).status_code,200)
            self.assertEqual(len(test.get("/manage/account",headers=self.f.admin).json()["homes"]),2)

    def test_pre_plan_volume_can_still_be_processed(self):
        self.accept()
        with closing(sqlite3.connect(self.f.root/REGISTRY)) as db, db:
            for table in ("plan_changes", "household_plans", "plan_migration"):
                db.execute("DROP TABLE IF EXISTS " + table)
        self.assertEqual(self.prepare()["remaining_frames"], 2)

    def test_no_public_or_ambiguous_account_deletion(self):
        from pilot import privacy_ops
        with self.assertRaises(privacy_ops.Refused):
            self.prepare()
        self.accept()
        before = _manifest(self.f.root,"test")
        for change in (dict(home="original"),dict(home="admin"),dict(home="../family.sqlite"),
                       dict(verified=False),dict(reference="NOT-A-CASE"),dict(home=self.second),
                       dict(target=self.f.root)):
            with self.subTest(change=change),self.assertRaises(privacy_ops.Refused):
                self.prepare(**change)
        self.assertFalse(list(self.target.iterdir()))
        self.assertEqual(_manifest(self.f.root,"test"),before)
        self.assertEqual(self.c.post("/manage/privacy/erase",headers=self.f.admin,json=self.ticket).status_code,404)

    def test_removed_photo_only_keeps_the_associated_account_working(self):
        self.accept()
        gallery="households-v2/"+self.first+"/photos.sqlite"
        with closing(sqlite3.connect(self.f.root/gallery)) as db,db:
            photo=db.execute("SELECT id FROM photos").fetchone()[0]
            db.execute("INSERT INTO personal_meta VALUES(?,1,2,'rotated')",(photo,))
            db.execute("INSERT INTO personal_members VALUES('demo',?,0)",(photo,))
            db.execute("INSERT INTO store_media VALUES(?,NULL,NULL,'2026-12',1)",(photo,))
            db.execute("CREATE TABLE IF NOT EXISTS removed(id TEXT PRIMARY KEY,sender TEXT,caption TEXT,jpeg BLOB)")
            db.execute("INSERT INTO removed SELECT * FROM photos")
            db.execute("DELETE FROM photos")
        self.prepare(removed_photo=photo)
        with closing(sqlite3.connect(self.target/gallery)) as db:
            for table in ("removed","personal_meta","personal_members","store_media"):
                self.assertEqual(db.execute("SELECT count(*) FROM "+table).fetchone()[0],0)
        with closing(sqlite3.connect(self.target/REGISTRY)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM accounts").fetchone()[0],1)
            self.assertEqual(db.execute("SELECT count(*) FROM devices").fetchone()[0],2)

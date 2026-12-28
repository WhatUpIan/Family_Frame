"""Exercise the in-place path with fake records and the original Roku protocol."""
import base64
import io
import json
import os
import secrets
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

from gallery import Gallery


def bearer(value):
    return {"Authorization": "Bearer "+value}


class InPlace(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(temp)
        self.key = Ed25519PrivateKey.generate()
        public = base64.b64encode(self.key.public_key().public_bytes_raw()).decode()
        self.token = secrets.token_urlsafe(36)
        self.password = secrets.token_urlsafe(24)
        self.tv = bearer(self.token)
        self.admin = bearer(self.password)
        self.number = "+12025550190"
        self.sender = "+12025550192"
        self.other = "+12025550191"
        self.enterContext(patch.dict(os.environ, dict(
            FRAME_DIR=temp, FRAME_PASSWORD=self.password, TELNYX_PUBLIC_KEY=public,
            TELNYX_NUMBER=self.number, FAMILY=self.sender+"=Original",
            RAILWAY_PUBLIC_DOMAIN="example.org"),clear=True))
        (self.root/"tv-token").write_text(self.token)
        self.g = Gallery(self.root, dict(number=self.number, family={self.sender:"Original"},
                                          public_key=public, token=self.token))
        # Exercise the real save path once and seed the remaining unchanged
        # historical rows in one transaction instead of 99 disk syncs per case.
        self.g.save(b"jpeg\x00","Family","0")
        with closing(self.g.connect()) as db, db:
            db.executemany("INSERT INTO photos(id,sender,caption,jpeg) VALUES(?,?,?,?)",
                           ((secrets.token_hex(24),"Family",str(i),b"jpeg"+bytes([i])) for i in range(1,100)))
            db.execute("INSERT INTO inbox(message,part,url) VALUES('old',0,NULL)")
        self.before = self.rows(self.root)
        import main
        self.build = main.build

    def rows(self, folder):
        with closing(sqlite3.connect(folder / "family.sqlite")) as db:
            return [db.execute("SELECT * FROM "+table+" ORDER BY rowid").fetchall()
                    for table in ("photos","inbox")]

    def send(self, c, number):
        stamp = str(int(time.time()))
        msg = {"id": number, "from":{"phone_number":self.sender},"to":[{"phone_number":number}],
               "text":"New","media":[{"url":"https://media.telnyx.com/test.jpg"}]}
        body = json.dumps({"data":{"event_type":"message.received","payload":msg}}).encode()
        sig = self.key.sign(stamp.encode()+b"|"+body)
        r = c.post("/telnyx",content=body,headers={"telnyx-timestamp":stamp,
                   "telnyx-signature-ed25519":base64.b64encode(sig).decode()})
        self.assertEqual(r.status_code,204)

    def test_preserve(self):
        with TestClient(self.build()) as c:
            self.assertEqual(self.rows(self.root),self.before)
            self.assertEqual(self.rows(self.root/"before-portal"),self.before)
            self.assertEqual((self.root/"before-portal/tv-token").read_text(), self.token)
            self.assertEqual(c.get("/manage/").status_code,200)
            self.assertEqual(c.get("/manage/account",headers=self.tv).status_code,401)
            self.assertEqual(c.get("/manage/account",headers=self.admin).json()["homes"][0]["approved"],1)
            self.assertEqual(c.post("/manage/homes/original/reset", headers=self.admin).status_code,404)
            old = c.get("/roku",auth=("family",self.password))
            self.assertEqual(json.loads(ZipFile(io.BytesIO(old.content)).read("config.json"))["token"],self.token)
            photo = self.before[0][0][0]
            self.assertEqual(c.get("/image/"+photo,headers=self.tv).content,b"jpeg\x00")
            for number, status in [(self.number,409),(self.other,200)]:
                r=c.post("/manage/homes",headers=self.admin,json={"number":number,"name":"Other"})
                self.assertEqual(r.status_code,status)
            owner=bearer(r.json()["code"])
            self.assertEqual(c.get("/manage/archive",headers=owner).status_code,403)
            self.assertEqual(c.delete("/manage/image/"+photo,headers=owner).status_code,404)
            self.assertEqual(c.get("/feed",headers=owner).status_code,401)
            self.assertEqual(c.post("/manage/roku",headers=self.admin).status_code,403)
            self.assertEqual(c.put("/manage/senders",headers=owner,json={"name":"Second","number":self.sender}).status_code,200)
            tvfile=c.post("/manage/roku",headers=owner)
            cfg=json.loads(ZipFile(io.BytesIO(tvfile.content)).read("config.json"))
            self.assertEqual(cfg["url"],"https://example.org/manage")
            with patch("gallery.fetch",return_value=b"A"),patch("gallery.normalize",return_value=b"A"), \
                 patch("pilot.media.fetch",return_value=b"B"),patch("pilot.media.normalize",return_value=b"B"):
                self.send(c,self.number)
                self.send(c,self.other)
                for _ in range(50):
                    other=c.get("/manage/feed",headers=bearer(cfg["token"])).json()["photos"]
                    archive=c.get("/manage/archive",headers=self.admin).json()["photos"]
                    if other and len(archive)==101:break
                    time.sleep(.05)
                self.assertEqual(len(archive),101)
                self.assertEqual(len(other),1)
                self.assertEqual(other[0]["sender"],"Second")
                feed=c.get("/feed",headers=self.tv).json()["photos"]
                self.assertEqual(len(feed),100)
                self.assertEqual(feed[0]["sender"],"Original")
            for i in range(4):
                r=c.post("/manage/homes",headers=self.admin,json={"number":"+1202555010"+str(i),"name":"Home"})
                self.assertEqual(r.status_code,200 if i<3 else 409)
        for switch in ("off","on"):
            with patch.dict(os.environ,FRAME_PORTAL=switch), TestClient(self.build()) as c:
                self.assertEqual(c.get("/manage/").status_code,404 if switch=="off" else 200)
                self.assertEqual(c.get("/image/"+photo,headers=self.tv).content,b"jpeg\x00")
                self.assertEqual(self.rows(self.root)[0][:100],self.before[0])
                self.assertEqual(self.rows(self.root/"before-portal"),self.before)

    def test_snapshot_failure(self):
        with patch("upgrade.protect",side_effect=OSError),TestClient(self.build()) as c:
            self.assertEqual(c.get("/manage/").status_code,404)
            self.assertEqual(c.get("/feed",headers=self.tv).status_code,200)
            self.assertEqual(self.rows(self.root),self.before)

    def test_enrollment_storage_failure_rolls_back_and_allows_retry(self):
        from backup_tool import _inventory
        with TestClient(self.build(),raise_server_exceptions=False) as c:
            c.put("/manage/inventory",headers=self.admin,json={"number":self.other}).raise_for_status()
            data = {"source":"pool","name":"Example","mode":"business"}
            before = set(_inventory(self.root))
            for path in ("pilot.app.Gallery","pilot.business.set_mode"):
                with patch(path,side_effect=sqlite3.OperationalError("simulated full disk")):
                    response = c.post("/manage/homes",headers=self.admin,json=data)
                self.assertEqual(set(_inventory(self.root)),before)
                self.assertEqual(response.status_code,503)
                self.assertNotIn("simulated",response.text)
                profile = c.get("/manage/account",headers=self.admin).json()
                self.assertEqual(len(profile["homes"]),1)
                self.assertEqual(profile["spares"],[self.other])
            c.post("/manage/homes",headers=self.admin,json=data).raise_for_status()
            self.assertEqual(len(_inventory(self.root)),len(before)+1)
            self.assertEqual(self.rows(self.root),self.before)

    def test_enrollment_never_cleans_an_existing_directory(self):
        with TestClient(self.build(),raise_server_exceptions=False) as c:
            name = secrets.token_hex(16)
            directory = self.root/"households-v2"/name
            directory.mkdir()
            original = directory/"photos.sqlite"
            original.write_bytes(b"unrelated data")
            with patch("pilot.app.secrets.token_hex",return_value=name):
                r = c.post("/manage/homes",headers=self.admin,json={"name":"New","number":self.other})
            self.assertEqual(original.read_bytes(),b"unrelated data")
            self.assertEqual(r.status_code,503)
            self.assertEqual(len(c.get("/manage/account",headers=self.admin).json()["homes"]),1)

    def test_missing_registered_gallery_cannot_be_recreated_empty(self):
        with TestClient(self.build()) as c:
            c.post("/manage/homes",headers=self.admin,json={"number":self.other,"name":"Other"}).raise_for_status()
            name = c.get("/manage/account",headers=self.admin).json()["homes"][1]["id"]
        photo_file = self.root/"households-v2"/name/"photos.sqlite"
        photo_file.rename(photo_file.with_suffix(".offline"))
        with TestClient(self.build()) as c:
            self.assertFalse(photo_file.exists())
            self.assertEqual(c.get("/manage/health").status_code,404)
            self.assertEqual(c.get("/feed",headers=self.tv).status_code,200)
            self.assertEqual(self.rows(self.root),self.before)

    def test_existing_blank_gallery_is_never_initialized_over_a_registered_home(self):
        with TestClient(self.build()) as c:
            c.post("/manage/homes",headers=self.admin,json={"number":self.other,"name":"Other"}).raise_for_status()
            home = c.get("/manage/account",headers=self.admin).json()["homes"][1]["id"]
        gallery = self.root/"households-v2"/home/"photos.sqlite"
        gallery.rename(gallery.with_suffix(".offline"))
        with closing(sqlite3.connect(gallery)) as db, db:
            db.execute("CREATE TABLE unrelated(id INTEGER)")
        before = gallery.read_bytes()
        with TestClient(self.build()) as c:
            self.assertEqual(c.get("/manage/health").status_code,404)
            self.assertEqual(c.get("/feed",headers=self.tv).status_code,200)
            self.assertEqual(gallery.read_bytes(),before)

    def test_existing_empty_registry_cannot_claim_success_as_a_new_install(self):
        self.build()
        registry = self.root/"households-v2"/"pilot.sqlite"
        registry.rename(registry.with_suffix(".offline"))
        registry.touch()
        with TestClient(self.build()) as c:
            self.assertEqual(c.get("/manage/health").status_code,404)
            self.assertEqual(c.get("/feed",headers=self.tv).status_code,200)
            self.assertEqual(registry.read_bytes(),b"")

    def test_empty_original_file_never_becomes_a_fresh_gallery(self):
        gallery = self.root/"family.sqlite"
        gallery.rename(gallery.with_suffix(".offline"))
        gallery.touch()
        with self.assertRaises(RuntimeError):
            self.build()
        self.assertEqual(gallery.read_bytes(),b"")
        self.assertEqual((self.root/"tv-token").read_text(),self.token)

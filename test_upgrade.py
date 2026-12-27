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
        for i in range(100):
            self.g.save(b"jpeg"+bytes([i]),"Family",str(i))
        with closing(self.g.connect()) as db, db:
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

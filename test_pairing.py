import io
import json
import unittest
from zipfile import ZipFile
from contextlib import closing
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image

import test_upgrade
from test_upgrade import bearer


class Pairing(unittest.TestCase):
    def setUp(self):
        self.f = test_upgrade.InPlace()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.app = self.f.build()
        self.c = self.enterContext(TestClient(self.app))
        self.admin = self.f.admin
        self.other = bearer(self.c.post("/manage/homes", headers=self.admin,
            json={"name":"B","number":self.f.other}).json()["code"])

    def link(self, user):
        challenge = self.c.post("/manage/pair/start").json()
        secret = bearer(challenge["secret"])
        self.assertTrue(self.c.post("/manage/pair/poll",headers=secret).json()["pending"])
        data = dict(code=challenge["code"],name="Kitchen")
        self.assertEqual(self.c.post("/manage/pair/approve",json=data).status_code,401)
        self.assertEqual(self.c.post("/manage/pair/approve",headers=user,json=data).status_code,200)
        self.assertEqual(self.c.post("/manage/pair/approve",headers=self.other,json=data).status_code,409)
        self.assertEqual(self.c.post("/manage/pair/poll",headers=bearer(data["code"])).status_code,410)
        linked = self.c.post("/manage/pair/poll",headers=secret).json()
        self.assertEqual(self.c.post("/manage/pair/poll",headers=secret).status_code,410)
        return bearer(linked["token"])

    def test_qr_zip_and_expiry(self):
        with ZipFile(io.BytesIO(self.c.get("/manage/tv.zip").content)) as z:
            self.assertIsNone(z.testzip())
            self.assertEqual(json.loads(z.read("config.json")),
                dict(url="https://example.org/manage",pairing=True,token="",number=""))
            self.assertIn("components/PairTask.brs",z.namelist())
        ch = self.c.post("/manage/pair/start").json()
        uri = "/manage/pair/qr/"+ch["code"]
        with patch("pilot.pairing.qrcode.make",wraps=__import__("qrcode").make) as generate:
            self.assertEqual(Image.open(io.BytesIO(self.c.get(uri).content)).format,"PNG")
            self.assertEqual(generate.call_args.args[0],"https://example.org/manage/#pair="+ch["code"])
        with patch("pilot.pairing.time.time",return_value=5000000000):
            self.assertEqual(self.c.get(uri).status_code,404)
            self.assertEqual(self.c.post("/manage/pair/poll",headers=bearer(ch["secret"])).status_code,410)
            self.assertEqual(self.c.post("/manage/pair/approve",headers=self.admin,
                json=dict(code=ch["code"],name="Kitchen")).status_code,409)

    def test_isolation_and_revocation(self):
        tv = self.link(self.admin)
        b = self.link(self.other)
        second = self.link(self.admin)
        self.assertEqual(self.c.get("/manage/account",headers=tv).status_code,403)
        style = dict(layout=3,frame=4,surround=0,caption=1,duration=2)
        self.assertEqual(self.c.put("/manage/style",headers=tv,json=style).status_code,403)
        self.c.put("/manage/style",headers=self.admin,json=style).raise_for_status()
        a = self.c.get("/manage/slides",headers=tv).json()
        self.assertEqual(a["style"]["options"],list(style.values()))
        self.assertEqual(len(a["photos"]),100)
        self.assertEqual(self.c.get("/manage/slides",headers=b).json(),dict(photos=[],style=None))
        path = "/manage/image/"+a["photos"][0]["id"]
        self.assertEqual(self.c.get(path,headers=b).status_code,404)
        self.assertEqual(self.c.delete(path,headers=tv).status_code,403)
        devices = self.c.get("/manage/account?mine=true",headers=self.admin).json()["devices"]
        self.assertEqual(len(devices),2)
        url = "/manage/devices/"+devices[0]["id"]
        self.assertEqual(self.c.delete(url,headers=self.other).status_code,404)
        self.c.delete(url,headers=self.admin).raise_for_status()
        self.assertEqual(sorted(self.c.get(path,headers=h).status_code for h in (tv,second)),[200,401])
        home = self.c.get("/manage/account",headers=self.admin).json()["homes"][1]
        blocked = self.c.post("/manage/homes/"+home["id"]+"/reset",headers=self.admin)
        self.assertEqual(blocked.status_code,409)
        self.assertEqual(self.c.get("/manage/slides",headers=b).status_code,200)
        device, = self.c.get("/manage/account",headers=self.other).json()["devices"]
        self.c.delete("/manage/devices/"+device["id"],headers=self.other).raise_for_status()
        self.assertEqual(self.c.get("/manage/slides",headers=b).status_code,401)
        self.assertEqual(self.f.rows(self.f.root), self.f.before)
        self.assertEqual(self.f.rows(self.f.root/"before-2.5"), self.f.before)
        self.assertEqual(self.c.get("/feed",headers=self.f.tv).status_code,200)

    def test_restore_and_sender_persistence(self):
        owner = bearer(self.c.post("/manage/family-code",headers=self.admin).json()["code"])
        self.assertEqual(self.c.post("/manage/family-code",headers=owner).status_code,403)
        k = self.f.before[0][-1][0]
        self.c.delete("/manage/image/"+k,headers=owner).raise_for_status()
        self.assertEqual(self.c.get("/manage/removed",headers=self.other).json(),[])
        self.assertEqual(self.c.get("/manage/removed",headers=owner).json()[0]["id"],k)
        self.c.post("/manage/restore/"+k,headers=owner).raise_for_status()
        self.assertEqual(self.f.rows(self.f.root), self.f.before)
        contact = dict(name="Guest",number="+12025550123")
        self.c.put("/manage/senders",headers=owner,json=contact).raise_for_status()
        self.assertEqual(self.f.build().state.gallery.config["family"][contact["number"]],"Guest")
        self.c.post("/manage/senders/remove",headers=owner,json=contact).raise_for_status()
        self.assertNotIn(contact["number"], self.f.build().state.gallery.config["family"])

    def test_pilot_retention(self):
        home = self.c.get("/manage/account",headers=self.admin).json()["homes"][1]["id"]
        from pilot.media import Gallery
        g = Gallery(self.f.root/"households-v2"/home)
        for i in range(105):
            g.save(b"x","Sam",str(i))
        with closing(g.connect()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM photos").fetchone()[0],105)
        self.assertEqual(len(self.c.get("/manage/slides",headers=self.other).json()["photos"]),100)

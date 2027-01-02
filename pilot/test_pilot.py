import base64
import io
import json
import os
import secrets
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from zipfile import ZipFile

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient
from PIL import Image
from app import build


def auth(code):
    return {"Authorization": "Bearer " + code}


class Pilot(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.key = Ed25519PrivateKey.generate()
        public = base64.b64encode(self.key.public_key().public_bytes_raw()).decode()
        code = secrets.token_urlsafe(36)
        self.admin = auth(code)
        env = patch.dict(os.environ, dict(PILOT_ADMIN=code, PILOT_DIR=tmp.name, PILOT_PUBLIC_KEY=public,
                                           RAILWAY_PUBLIC_DOMAIN="pilot.example.org"), clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.c = self.enterContext(TestClient(build()))
        self.phone = "+12025550199"
        self.numbers = ["+1202555010" + str(i) for i in range(8)]
        self.sender = {"number": self.phone, "name": "Sam"}
        image = io.BytesIO()
        Image.new("RGB", (60, 90), "coral").save(image, "JPEG")
        self.download = self.enterContext(patch("media.fetch", return_value=image.getvalue()))

    def enroll(self, i):
        return self.c.post("/homes", headers=self.admin, json={"name": f"Home {i}", "number": self.numbers[i]})

    def tv(self, owner):
        with ZipFile(io.BytesIO(self.c.post("/roku", headers=owner).content)) as package:
            self.assertIsNone(package.testzip())
            self.assertIn(b"Family Frame Pilot", package.read("manifest"))
            config = json.loads(package.read("config.json"))
            self.assertEqual(config["url"], "https://pilot.example.org")
            self.assertEqual(set(config), {"number", "url", "token"})
            return auth(config["token"])

    def send(self, targets, mid="test", age=0, tamper=False):
        payload = {"id": mid, "to": [{"phone_number": n} for n in targets],
                   "from": {"phone_number": self.phone}, "text": mid,
                   "media": [{"content_type": "image/jpeg", "url": "https://media.telnyx.com/photo.jpg"}]}
        body = json.dumps({"data": {"event_type": "message.received", "payload": payload}}).encode()
        ts = str(int(time.time()) - age)
        sig = self.key.sign(ts.encode() + b"|" + body)
        return self.c.post("/pilot/inbound", content=body + (b" " if tamper else b""),
                           headers={"telnyx-timestamp": ts, "telnyx-signature-ed25519": base64.b64encode(sig).decode()})

    def photos(self, identity):
        return self.c.get("/feed", headers=identity).json()["photos"]

    def test_five_signed_deliveries(self):
        families = [auth(self.enroll(i).json()["code"]) for i in range(5)]
        tvs = []
        for i, owner in enumerate(families):
            self.c.put("/senders", headers=owner, json={**self.sender, "name": f"Sender {i}"})
            tvs.append(self.tv(owner))
            for _ in range(2):
                self.assertEqual(self.send([self.numbers[i]], str(i)).status_code, 204)
        for _ in range(50):
            if all(self.photos(tv) for tv in tvs):
                break
            time.sleep(.05)
        self.assertEqual(self.download.call_count, 5)
        for i, tv in enumerate(tvs):
            photo, = self.photos(tv)
            self.assertEqual((photo["sender"], photo["caption"]), (f"Sender {i}", str(i)))
            path = "/image/" + photo["id"]
            self.assertEqual(self.c.get(path, headers=tv).headers["content-type"], "image/jpeg")
            other = families[(i+1)%5]
            self.assertEqual(self.c.get(path,headers=other).status_code, 404)
            self.assertEqual(self.c.delete(path,headers=other).status_code, 404)
            self.assertEqual(self.c.delete(path,headers=tv).status_code, 403)
            self.assertTrue(self.c.delete(path,headers=families[i]).is_success)
            self.assertEqual(self.photos(tv), [])

    def test_capacity(self):
        with ThreadPoolExecutor(8) as pool:
            results = list(pool.map(self.enroll, range(8)))
        self.assertEqual(sorted(r.status_code for r in results), [200]*5+[409]*3)

    def test_credentials_and_roles(self):
        owner = auth(self.enroll(0).json()["code"])
        self.assertEqual(self.enroll(0).status_code,409)
        self.assertEqual(self.c.get("/account").status_code,401)
        self.assertEqual(self.c.get("/feed",headers=self.admin).status_code,403)
        self.assertEqual(self.c.post("/homes",headers=owner,json=self.sender).status_code,403)
        old = self.tv(owner)
        tv = self.tv(owner)
        self.assertEqual(self.c.get("/feed",headers=old).status_code,401)
        self.assertEqual(self.c.get("/account",headers=tv).status_code,403)
        self.assertEqual(self.c.put("/senders",headers=tv,json=self.sender).status_code,403)
        self.assertEqual(self.c.post("/roku",headers=tv).status_code,403)
        self.c.delete("/roku",headers=owner)
        self.assertEqual(self.c.get("/feed",headers=tv).status_code,401)
        tv = self.tv(owner)
        h, = self.c.get("/account",headers=self.admin).json()["homes"]
        reset = "/homes/"+h["id"]+"/reset"
        self.assertEqual(self.c.post(reset, headers=self.admin).status_code,409)
        self.assertEqual(self.c.get("/feed",headers=tv).status_code,200)
        self.c.delete("/roku",headers=owner).raise_for_status()
        new = auth(self.c.post(reset, headers=self.admin).json()["code"])
        for token in (owner,tv):
            self.assertEqual(self.c.get("/feed",headers=token).status_code,401)
        with TestClient(build()) as restarted:
            self.assertEqual(restarted.get("/account",headers=new).json()["number"],self.numbers[0])

    def test_rejections(self):
        owner = auth(self.enroll(0).json()["code"])
        self.enroll(1)
        self.c.put("/senders", headers=owner, json=self.sender)
        self.assertEqual(self.send(self.numbers[:1],age=600).status_code,403)
        self.assertEqual(self.send(self.numbers[:1],tamper=True).status_code,403)
        for targets in (self.numbers[:2],self.numbers[1:2],self.numbers[3:4]):
            self.assertEqual(self.send(targets).status_code,204)
        self.c.post("/senders/remove",headers=owner,json=self.sender)
        self.send(self.numbers[:1])
        self.assertEqual(self.c.post("/telnyx").status_code,404)
        time.sleep(1.2)
        self.download.assert_not_called()
        self.assertEqual(self.photos(owner),[])

    def test_refuses_legacy_config(self):
        with patch.dict(os.environ, {"FRAME_DIR":"/data"}):
            with self.assertRaises(RuntimeError):
                build()


if __name__ == "__main__":
    unittest.main()

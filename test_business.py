"""Exercise both Roku protocols and real signed messages without contacting Telnyx."""
import base64
import io
import json
import secrets
import time
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image

import test_upgrade
from pilot import business, media, slides
from test_slides import jpeg
from test_upgrade import bearer


class Business(unittest.TestCase):
    def setUp(self):
        self.f = test_upgrade.InPlace()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.app = self.f.build()
        # Keep workers stopped so mode changes can be exercised mid-delivery.
        self.c = TestClient(self.app)
        self.addCleanup(self.c.close)
        self.admin = self.f.admin
        self.tv = self.f.tv
        self.raw = jpeg(640, 360, "blue")
        self.enterContext(patch("gallery.fetch", return_value=self.raw))
        self.enterContext(patch("pilot.media.fetch", return_value=self.raw))

    def request(self, route, method="GET", who=None, status=200, **kwargs):
        r = self.c.request(method, route, headers=who or self.admin, **kwargs)
        self.assertEqual(r.status_code, status, (route, r.status_code))
        return r

    def mode(self, mode, who=None):
        self.request("/manage/mode", "PUT", who, json=dict(mode=mode))

    def text(self, number, sender="+12025550195", mid=None, group=False, tamper=False):
        to = [dict(phone_number=number)]
        if group:
            to.append(dict(phone_number=self.f.other))
        payload = dict(id=mid or secrets.token_hex(12), to=to, text="For review",
                       media=[dict(url="https://media.telnyx.com/example.jpg")])
        payload["from"] = dict(phone_number=sender)
        raw = json.dumps(dict(data=dict(event_type="message.received", payload=payload))).encode()
        stamp = str(int(time.time()))
        signature = self.f.key.sign(stamp.encode() + b"|" + raw)
        r = self.c.post("/telnyx", content=raw + (b" " if tamper else b""), headers={
            "telnyx-timestamp":stamp,"telnyx-signature-ed25519":base64.b64encode(signature).decode()})
        self.assertEqual(r.status_code, 403 if tamper else 204)

    def enroll(self):
        owner = bearer(self.request("/manage/homes","POST",json=dict(
            name="Cafe", number=self.f.other, mode="business")).json()["code"])
        home = self.request("/manage/account").json()["homes"][1]
        self.assertEqual(home["mode"], "business")
        self.assertEqual(home["approved"], 0)
        gallery = media.Gallery(self.f.root/"households-v2"/home["id"])
        code = self.request("/manage/pair/start", "POST").json()
        self.request("/manage/pair/approve", "POST", owner, json=dict(code=code["code"], name="Lobby"))
        token = self.request("/manage/pair/poll", "POST", bearer(code["secret"])).json()["token"]
        return owner, gallery, bearer(token)

    def queue(self, who=None):
        return self.request("/manage/business", who=who).json()["pending"]

    def test_business_invitation_keeps_personal_sender_list_empty(self):
        invitation = dict(name="Pat", cell=self.f.sender, method="messages", request_id=secrets.token_hex(16))
        self.request("/manage/homes", "POST", json=dict(
            name="Cafe", number=self.f.other, mode="business", invite=invitation))
        home = self.request("/manage/account").json()["homes"][1]
        self.assertEqual(home["approved"], 0)
        invitation.update(cell="+12025550198", request_id=secrets.token_hex(16))
        self.request("/manage/homes/"+home["id"]+"/invite", "POST", json=invitation)
        self.assertEqual(self.request("/manage/account").json()["homes"][1]["approved"], 0)

    def test_public_intake_isolated_even_across_mode_changes(self):
        f = self.f
        original = self.request("/feed", who=self.tv).json()
        old = original["photos"][0]["id"]
        self.text(f.number)
        self.assertFalse(f.g.process())
        self.mode("business")
        for path in ("/feed", "/slides"):
            self.assertEqual(self.request(path, who=self.tv).json()["photos"], [])
        for path in ("/image/", "/slide/"):
            self.request(path+old, who=self.tv, status=404)
        self.request("/manage/archive/"+old, status=404)
        self.request("/manage/image/"+old, "DELETE", status=404)
        self.text(f.number, group=True)
        self.text(f.number, tamper=True)
        self.assertFalse(f.g.process())
        self.text(f.number, mid="same")
        self.text(f.number, mid="same")
        self.mode("personal")
        self.assertTrue(f.g.process())
        self.assertFalse(f.g.process())
        self.assertEqual(self.request("/feed", who=self.tv).json(), original)
        self.request("/manage/business", status=409)
        self.mode("business")
        self.text(f.number, f.sender)
        self.assertTrue(f.g.process())
        first, other = self.queue()
        for p in ("/image/","/slide/"):
            self.request(p+first["id"], who=self.tv, status=404)
        self.assertFalse(self.request("/manage/archive").json()["photos"])
        path = "/manage/business/review/"+first["id"]
        raw = self.request(path).content
        self.request(path, "POST", json={"caption":"  Thanks   everyone! "})
        self.request(path, "POST", status=404, json={"caption":"Again"})
        self.request("/manage/business/review/"+other["id"], "DELETE")
        self.assertFalse(self.queue())
        approved, = self.request("/feed", who=self.tv).json()["photos"]
        self.assertEqual((approved["sender"],approved["caption"]), ("Guest","Thanks everyone!"))
        self.assertEqual(self.request("/manage/archive/"+first["id"]).content,raw)
        self.request("/manage/image/"+first["id"],"DELETE")
        self.request("/slide/"+approved["id"],who=self.tv,status=404)
        self.mode("personal")
        self.assertEqual(self.request("/manage/removed").json(), [])
        self.request("/manage/restore/"+first["id"], "POST", status=404)
        self.assertEqual(self.request("/feed", who=self.tv).json(), original)
        self.assertEqual(f.rows(f.root)[0], f.before[0])
        self.mode("business")
        self.request("/manage/restore/"+first["id"], "POST")
        self.assertEqual(self.request("/manage/archive/"+first["id"]).content,raw)

    def test_permissions_logo_promotions_and_paired_tv(self):
        owner, gallery, tv = self.enroll()
        prefix = "/manage/business"
        self.request(prefix, who=tv, status=403)
        self.request("/manage/mode", "PUT", tv, status=403, json=dict(mode="personal"))
        self.request(prefix+"/logo", "PUT", tv, status=403, content=self.raw)
        self.request(prefix+"/logo", "PUT", owner, status=400, content=b"broken")
        self.request(prefix+"/promotions?title=Offer", "POST", owner, status=413,
                     content=b"x"*(business.MAX_UPLOAD+1))
        self.mode("business")
        self.text(self.f.other)
        self.assertTrue(gallery.process())
        key = self.queue(owner)[0]["id"]
        path = prefix+"/review/"+key
        self.request(path, who=tv, status=403)
        self.request(path, "DELETE", tv, status=403)
        self.request(path, who=self.admin, status=404)
        self.request(path, "POST", self.admin, status=404, json=dict(caption=""))
        self.request("/manage/image/"+key, who=owner, status=404)
        self.request("/manage/image/"+key, who=tv, status=404)
        self.assertFalse(self.request("/manage/feed", who=tv).json()["photos"])
        raw = self.request(path, who=owner).content
        self.request(path, "POST", owner, json=dict(caption=""))
        slide = self.request("/manage/slides",who=tv).json()["photos"][0]["id"]
        original = self.request("/manage/slide/"+slide,who=tv).content
        logo = io.BytesIO()
        Image.new("RGBA",(100,100),(255,0,0,255)).save(logo,"PNG")
        self.request(prefix+"/logo","PUT",owner,content=logo.getvalue())
        self.request(prefix,"PUT",owner,json=dict(corner="top-left",opacity=100,scale=15))
        self.request(prefix+"/rotation","PUT",owner,json=dict(frequency=1))
        self.request("/manage/slide/"+slide,who=tv,status=404)
        new = self.request("/manage/slides",who=tv).json()["photos"][0]["id"]
        self.assertNotEqual(slide,new)
        for route in ("/manage/image/","/manage/slide/"):
            decorated = self.request(route+new,who=tv).content
            self.assertNotEqual(original, decorated)
            with Image.open(io.BytesIO(decorated)) as image:
                self.assertEqual(image.size, slides.SIZE)
                self.assertGreater(image.getpixel((105,105))[0], 240)
                self.assertGreater(image.getpixel((1800,600))[2], 240)
        self.assertEqual(self.request("/manage/image/"+key,who=owner).content,raw)
        promo = self.request(prefix+"/promotions?title=Private", "POST", owner,
                             content=self.raw).json()["id"]
        self.request("/slide/"+promo,who=self.tv,status=404)
        self.request(prefix+"/promotions/"+promo,who=tv,status=403)
        self.assertEqual(len(self.request("/manage/feed",who=owner).json()["photos"]),1)
        for path in ("/manage/feed","/manage/slides"):
            items = self.request(path,who=tv).json()["photos"]
            self.assertEqual([p["id"] for p in items], [new,promo])
            self.assertNotIn("Private",str(items))
        self.request("/manage/slide/"+promo,who=tv)
        self.request(prefix+"/promotions/"+promo, "PUT",owner,json=dict(active=False))
        self.request("/manage/slide/"+promo,who=tv,status=404)
        self.request("/manage/image/"+promo,who=tv,status=404)
        self.request(prefix+"/promotions/"+promo, "PUT",owner,json=dict(active=True))
        self.request("/manage/image/"+key,"DELETE",owner)
        with TestClient(self.f.build()) as restarted:
            self.assertEqual(restarted.get("/manage/slides",headers=tv).json()["photos"][0]["id"],promo)
            self.assertTrue(restarted.get(prefix,headers=owner).json()["logo"])
        self.request(prefix+"/promotions/"+promo,"DELETE",owner)
        self.request(prefix+"/logo","DELETE",owner)
        self.request("/manage/slide/"+promo,who=tv,status=404)
        self.assertFalse(self.request("/manage/slides",who=tv).json()["photos"])

    def test_bounded_guest_intake_and_pair_render(self):
        self.mode("business")
        self.raw = jpeg(90,160,"orange")
        with patch("gallery.fetch",return_value=self.raw), patch.object(business,"MAX_PENDING",2):
            for _ in range(3):
                self.text(self.f.number)
            for _ in range(2):
                self.assertTrue(self.f.g.process())
            self.text(self.f.number)
            self.assertFalse(self.f.g.process())
        self.assertEqual(len(self.queue()),2)
        for item in self.queue():
            self.request("/manage/business/review/"+item["id"],"POST",json=dict(caption=""))
        pair, = self.request("/slides?pair=true",who=self.tv).json()["photos"]
        self.assertIn(".",pair["id"])
        self.request("/slide/"+pair["id"]+"?layout=pair",who=self.tv)
        with patch.object(business,"space",return_value=False):
            self.text(self.f.number)
            self.assertFalse(self.f.g.process())
            self.request("/manage/business/promotions?title=Offer","POST",status=507,content=self.raw)

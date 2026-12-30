"""Private Roku and sideloaded screens stay live alongside a separately gated store screen."""
import base64
import json
import secrets
import time
import unittest
from contextlib import closing
from unittest.mock import patch

from fastapi.testclient import TestClient

import test_upgrade
from test_slides import jpeg
from test_upgrade import bearer

STORE = {"X-Framelee-Channel":"amazon"}
ACCEPT = {"X-Framelee-Terms":"2026-12"}


class Store(unittest.TestCase):
    def setUp(self):
        self.f = test_upgrade.InPlace()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.c = TestClient(self.f.build(), base_url="https://example.org")
        self.addCleanup(self.c.close)
        self.admin = self.f.admin
        self.yes = self.admin | ACCEPT
        self.jpg = jpeg(340,530,"blue")
        self.enterContext(patch("gallery.fetch",return_value=self.jpg))

    def req(self,path,method="GET",who=None,status=200,**kwargs):
        r = self.c.request(method,"/manage"+path,headers=who or self.admin,**kwargs)
        self.assertEqual(r.status_code,status,(path,r.status_code,r.text[:200] if r.status_code>=400 else ""))
        return r

    def pair(self, store=True):
        ch = self.req("/pair/start","POST",STORE if store else self.admin).json()
        form = dict(code=ch["code"],name="A new TV")
        if store:
            self.req("/pair/approve","POST",status=428,json=form)
            self.req("/pair/approve","POST",status=428,json=dict(form,terms="outdated"))
            self.assertTrue(self.req("/pair/poll","POST",bearer(ch["secret"])).json()["pending"])
            form["terms"]="2026-12"
        self.req("/pair/approve","POST",json=form)
        result = self.req("/pair/poll","POST",bearer(ch["secret"])).json()
        if store:
            self.assertNotIn("number",result)
        return bearer(result["token"])

    def text(self, text, photo=False, sender=None, message=None):
        p = dict(id=message or secrets.token_hex(12), to=[{"phone_number":self.f.number}], text=text,
                 media=[{"url":"https://media.telnyx.com/example.jpg"}] if photo else [])
        p["from"] = {"phone_number":sender or self.f.sender}
        raw = json.dumps(dict(data=dict(event_type="message.received",payload=p))).encode()
        stamp = str(int(time.time()))
        sig = self.f.key.sign(stamp.encode()+b"|"+raw)
        r = self.c.post("/telnyx",content=raw,headers={"telnyx-timestamp":stamp,
                        "telnyx-signature-ed25519":base64.b64encode(sig).decode()})
        self.assertEqual(r.status_code,204)

    def photos(self,tv,path="/slides"):
        return self.req(path,who=tv).json()["photos"]

    def test_no_backfill_and_isolation_on_image_cache_and_preview(self):
        private = self.pair(False)
        tv = self.pair()
        self.assertEqual(self.photos(tv),[])
        self.assertEqual(self.photos(tv,"/feed"),[])
        self.assertEqual(len(self.photos(private)),100)

        self.assertEqual(self.req("/slides",who=tv|STORE).headers.get("X-Framelee-Channel"),"amazon")
        self.req("/slides",who=private|STORE,status=403)
        first = self.f.before[0][0][0]
        self.req("/image/"+first,who=tv,status=404)
        self.req("/slide/"+first,who=tv,status=404)
        self.assertEqual(self.f.rows(self.f.root),self.f.before)
        unseen = self.req("/library/upload","POST",content=self.jpg).json()["id"]
        shown = self.req("/library/upload","POST",self.yes,content=self.jpg).json()["id"]
        self.assertEqual([p["id"] for p in self.photos(tv)],[shown])
        self.assertEqual(self.photos(tv,"/feed"),self.photos(tv))
        self.req("/slide/"+unseen,who=private)
        self.req("/slide/"+unseen,who=tv,status=404)
        self.req("/slide/"+shown+"."+unseen+"?layout=pair",who=private)
        self.req("/slide/"+shown+"."+unseen+"?layout=pair",who=tv,status=404)
        self.req("/image/"+shown,who=tv)
        self.req("/slide/"+shown,who=tv)
        devices = self.req("/account?mine=true").json()["devices"]
        screen = devices[-1]["id"]
        self.assertEqual(self.req("/displays/preview?screen="+screen).json()["photos"],self.photos(tv))
        self.req("/displays/preview/"+unseen+"?screen="+screen,status=404)
        self.req("/library/photos/"+shown,"PATCH",self.yes,json={"turns":1})
        rotated = self.photos(tv)[0]["id"]
        self.assertNotEqual(rotated,shown)
        self.req("/slide/"+shown,who=tv,status=404)
        self.req("/slide/"+rotated,who=tv)
        self.req("/library/photos/"+shown,"PATCH",json={"caption":"Private change"})
        self.assertEqual(self.photos(tv),[])
        self.req("/devices/"+screen,"DELETE")
        self.req("/slides",who=tv,status=401)
        self.assertEqual(len(self.photos(private)),100)

    def test_private_messages_continue_and_consent_applies_only_to_future_messages(self):
        tv = self.pair()
        self.text("Private",True)
        self.text("FRAMELEE AGREE",message="accept-1")
        self.assertTrue(self.f.g.process())
        self.assertEqual(self.photos(tv),[])
        self.assertEqual(self.c.get("/feed",headers=self.f.tv).json()["photos"][0]["caption"],"Private")
        self.text("For both screens",True)
        self.assertTrue(self.f.g.process())
        shared = self.photos(tv)
        self.assertEqual([p["caption"] for p in shared],["For both screens"])
        self.assertNotIn("Original",str(shared))
        self.req("/slide/"+shared[0]["id"],who=tv)
        self.text("Next message",True)
        self.text("FRAMELEE OFF")
        self.text("FRAMELEE AGREE",message="accept-1")
        self.assertTrue(self.f.g.process())
        self.assertEqual(self.photos(tv),[])
        self.req("/slide/"+shared[0]["id"],who=tv,status=404)
        self.text("Private again",True)
        self.assertTrue(self.f.g.process())
        self.assertEqual(self.photos(tv),[])
        self.text("FRAMELEE AGREE")
        self.assertEqual(self.photos(tv),[])
        self.text("Back",True)
        self.assertTrue(self.f.g.process())
        self.assertEqual([p["caption"] for p in self.photos(tv)],["Back"])
        self.assertEqual(len(self.f.rows(self.f.root)[0]),105)
        self.assertEqual(self.f.rows(self.f.root)[0][:100],self.f.before[0])

    def test_retried_text_does_not_authorize_a_different_audience(self):
        self.text("FRAMELEE AGREE",message="first-grant")
        self.req("/mode","PUT",json={"mode":"business"})
        self.text("FRAMELEE AGREE",message="first-grant")
        self.text("Without guest agreement",True)
        self.assertTrue(self.f.g.process())
        self.assertFalse(self.req("/business").json()["pending"][-1]["store_allowed"])
        self.text("FRAMELEE AGREE",message="guest-grant")
        self.text("With guest agreement",True)
        self.assertTrue(self.f.g.process())
        self.assertTrue(self.req("/business").json()["pending"][-1]["store_allowed"])

    def test_guest_block_still_works_without_optional_health_counters(self):
        self.req("/mode","PUT",json={"mode":"business"})
        self.text("first",True)
        self.assertTrue(self.f.g.process())
        key = self.req("/business").json()["pending"][0]["id"]
        self.text("queued",True)
        with closing(self.f.g.connect()) as db,db:
            db.execute("DROP TABLE intake_times")
        self.req("/business/review/"+key+"/block","POST")
        self.assertFalse(self.f.g.process())
        self.assertFalse(self.req("/business").json()["pending"])

    def test_guest_review_promotions_branding_and_sender_block(self):
        self.req("/mode","PUT",json={"mode":"business"})
        private = self.pair(False)
        tv = self.pair()
        guest = self.f.other
        def submit(caption,who=guest):
            self.text(caption,True,who)
            self.assertTrue(self.f.g.process())
            return self.req("/business").json()["pending"][-1]["id"]
        unaccepted = submit("old")
        self.req("/business/review/"+unaccepted,"POST",self.yes,json={"caption":"old"})
        self.assertEqual(self.photos(tv),[])
        self.text("FRAMELEE AGREE",sender=guest)
        no_editor_consent = submit("private")
        self.req("/business/review/"+no_editor_consent,"POST",json={"caption":"private"})
        shared = submit("public")
        self.assertEqual(self.photos(tv),[])
        self.req("/business/review/"+shared,"POST",self.yes,json={"caption":"screen"})
        self.assertEqual([p["caption"] for p in self.photos(tv)],["screen"])
        self.assertEqual(len(self.photos(private)),3)
        self.req("/business/logo","PUT",content=jpeg(200,100,"red"))
        key = self.photos(tv)[0]["id"]
        branded = self.req("/slide/"+key,who=private).content
        plain = self.req("/slide/"+key,who=tv).content
        self.assertNotEqual(branded,plain)
        self.req("/business/logo","PUT",self.yes,content=jpeg(200,100,"red"))
        key = self.photos(tv)[0]["id"]
        self.assertEqual(self.req("/slide/"+key,who=tv).content,branded)
        a = self.req("/business/promotions?title=Private","POST",content=self.jpg).json()["id"]
        b = self.req("/business/promotions?title=Public","POST",self.yes,content=self.jpg).json()["id"]
        self.assertEqual([p["id"] for p in self.photos(tv)],[key,b])
        self.req("/slide/"+a,who=tv,status=404)
        self.req("/slide/"+b,who=tv)
        abuse = submit("reported")
        self.assertTrue(self.req("/business").json()["pending"][-1]["can_block"])
        self.assertTrue(self.req("/business").json()["pending"][-1]["store_allowed"])
        self.req("/business/review/"+abuse+"/block","POST",tv,status=403)
        self.req("/business/review/"+abuse+"/block","POST")
        self.text("FRAMELEE AGREE",sender=guest)
        self.text("blocked",True,guest)
        self.assertFalse(self.f.g.process())
        self.assertEqual(self.req("/business").json()["pending"],[])
        self.assertEqual([p["id"] for p in self.photos(tv)],[b])
        self.req("/slide/"+key,who=tv,status=404)
        self.req("/slide/"+key,who=private,status=404)
        self.req("/restore/"+shared,"POST",status=409)
        removed = self.req("/removed?details=true").json()["photos"]
        self.assertTrue(all(item["blocked"] and not item["can_block"] for item in removed))
        submit("someone else",self.f.sender)
        with closing(self.f.g.connect()) as db:
            for name in ("store_authors","store_media","store_jobs"):
                self.assertNotIn(guest,str(db.execute("SELECT * FROM "+name).fetchall()))

    def test_block_from_removed_photo_cancels_backlog_without_changing_personal(self):
        self.req("/mode","PUT",json={"mode":"business"})
        self.text("photo one",True)
        self.assertTrue(self.f.g.process())
        first = self.req("/business").json()["pending"][0]
        self.assertFalse(first["store_allowed"])
        self.req("/business/review/"+first["id"],"POST",json={"caption":"front"})
        self.req("/image/"+first["id"],"DELETE")
        self.assertTrue(self.req("/removed?details=true").json()["photos"][0]["can_block"])
        self.text("next",True)
        self.req("/business/review/"+first["id"]+"/block","POST")
        self.assertFalse(self.f.g.process())
        self.req("/mode","PUT",json={"mode":"personal"})
        self.text("personal",True)
        self.assertTrue(self.f.g.process())
        self.assertEqual(self.c.get("/feed",headers=self.f.tv).json()["photos"][0]["caption"],"personal")

    def test_public_rules_and_deletion_request_have_a_direct_route(self):
        terms = self.c.get("/terms").text
        for phrase in ("FRAMELEE AGREE","FRAMELEE OFF","harassment","block","/contact?topic=privacy"):
            self.assertIn(phrase,terms)
        privacy = self.c.get("/privacy").text
        for phrase in ("account and its associated data","support@framelee.com","Appstore","backups",
                       "FRAMELEE OFF","/contact?topic=privacy","Help &amp; privacy"):
            self.assertIn(phrase,privacy)
        contact = self.c.get("/contact?topic=privacy").text
        for phrase in ("delete your account","report abuse","support@framelee.com"):
            self.assertIn(phrase,contact)

"""Check both names for the same service using only disposable households."""
import io
import json
import os
import secrets
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import httpx
import qrcode
from fastapi.testclient import TestClient

import test_upgrade
from test_upgrade import bearer
from test_messaging import allow_test_invitations


RAILWAY = "perceptive-courage-production-fc507ba8.up.railway.app"
OLD = "https://" + RAILWAY
SITE = "https://framelee.com"
PORTAL = SITE + "/manage"


class PublicLinks(unittest.TestCase):
    def setUp(self):
        self.f = test_upgrade.InPlace()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.enterContext(patch.dict(os.environ, RAILWAY_PUBLIC_DOMAIN=RAILWAY))
        self.c = self.enterContext(TestClient(self.f.build(), base_url=OLD))

    def test_navigation_and_manual_share_from_both_hosts(self):
        for host in (OLD, SITE):
            home = self.c.get(host + "/", headers={"Accept": "text/html"}).text
            dashboard = self.c.get(host + "/manage/").text
            self.assertEqual(home.count('href="' + PORTAL + '/"'), 3)
            self.assertIn('rel="canonical" href="' + SITE + '/"', home)
            self.assertIn('rel="canonical" href="' + PORTAL + '/"', dashboard)
            self.assertIn('href="' + PORTAL + '/tv.zip"', dashboard)
            self.assertIn('href="' + SITE + '/"', dashboard)
            self.assertNotIn(RAILWAY, home + dashboard)
            self.assertNotIn("location.origin", self.c.get(host + "/manage/ui.js").text)
            self.assertEqual(self.c.get(host + "/manage/account").status_code, 401)

    def test_mobile_dashboard_has_a_clean_start_url_and_public_qr(self):
        for host in (SITE, OLD):
            html = self.c.get(host + "/manage/").text
            self.assertIn('rel="manifest" href="./dashboard.webmanifest"', html)
            response = self.c.get(host + "/manage/dashboard.webmanifest")
            self.assertTrue(response.headers["content-type"].startswith("application/manifest+json"))
            data = response.json()
            self.assertEqual(data["name"], "Framelee")
            self.assertEqual(data["start_url"], "./")
            self.assertEqual(data["scope"], "./")
            self.assertEqual(data["display"], "standalone")
            for icon in data["icons"]:
                self.assertTrue(icon["src"].startswith("./brand/"))
                self.assertEqual(self.c.get(host + "/manage/" + icon["src"][2:]).status_code, 200)
            for private in (self.f.password, self.f.token, self.f.number, "#pair=", "#invite="):
                self.assertNotIn(private, response.text)
            qr = self.c.get(host + "/manage/phone-qr.png", headers={"Host":"unexpected.example"})
            self.assertEqual(qr.headers["content-type"], "image/png")
            expected = io.BytesIO()
            qrcode.make(PORTAL + "/", box_size=8, border=4).convert("RGB").save(expected, format="PNG")
            self.assertEqual(qr.content, expected.getvalue())

    def test_invite_and_resend_leave_telnyx_on_railway(self):
        f = self.f
        contact = dict(name="Pat", cell=f.sender, request_id=secrets.token_hex(16), method="messages")
        draft = self.c.post("/manage/homes", headers=f.admin, json=dict(
            name="Oak", number=f.other, invite=contact)).json()
        self.assertIn(PORTAL + "/#invite=", draft["message"])
        home = self.c.get("/manage/account", headers=f.admin).json()["homes"][1]["id"]
        contact.update(method="telnyx", consent=True, request_id=secrets.token_hex(16))
        with patch.dict(os.environ, TELNYX_INVITES_ENABLED="true", TELNYX_API_KEY="mock",
                        TELNYX_MESSAGING_PROFILE_ID="test"), \
                patch("pilot.inventory.discover", return_value={f.other}) as inventory, \
                patch("pilot.messaging.httpx.post", return_value=httpx.Response(
                    200, json={"data": {"id": "mock"}})) as send:
            allow_test_invitations(self)
            self.c.post("/manage/homes/" + home + "/invite", headers=f.admin,
                        json=contact).raise_for_status()
        inventory.assert_called_once_with(RAILWAY)
        text = send.call_args.kwargs["json"]["text"]
        self.assertIn(PORTAL + "/#invite=", text)
        self.assertNotIn(RAILWAY, text)

    def test_railway_can_advertise_the_custom_domain_on_restart(self):
        with patch.dict(os.environ, RAILWAY_PUBLIC_DOMAIN="framelee.com"), \
                TestClient(self.f.build(), base_url=SITE) as client, \
                patch("pilot.inventory.discover", return_value={self.f.other}) as inventory:
            client.post("/manage/inventory/check", headers=self.f.admin).raise_for_status()
            inventory.assert_called_once_with(RAILWAY)
            self.assertIn('href="' + PORTAL + '/tv.zip"', client.get("/manage/").text)

    def test_existing_railway_tv_can_pair_on_framelee(self):
        challenge = self.c.post("/manage/pair/start").json()
        code = challenge["code"]
        self.assertEqual(challenge["page"], PORTAL + "/")
        with patch("pilot.pairing.qrcode.make", wraps=qrcode.make) as make:
            self.c.get("/manage/pair/qr/" + code).raise_for_status()
            self.assertEqual(make.call_args.args[0], PORTAL + "/#pair=" + code)
        self.c.post(PORTAL + "/pair/approve", headers=self.f.admin,
                    json=dict(code=code, name="Hall")).raise_for_status()
        token = self.c.post("/manage/pair/poll", headers=bearer(challenge["secret"])).json()["token"]
        for host in (OLD, SITE):
            self.c.get(host + "/manage/feed", headers=bearer(token)).raise_for_status()
            self.c.get(host + "/feed", headers=self.f.tv).raise_for_status()

    def test_new_downloads_and_previous_rokus(self):
        with ZipFile(io.BytesIO(self.c.get("/manage/tv.zip").content)) as package:
            self.assertEqual(json.loads(package.read("config.json")),
                             dict(url=PORTAL, pairing=True, token="", number=""))
            scene = package.read("components/GalleryScene.brs").decode()
            self.assertIn(OLD + "/manage", scene)
            self.assertIn(PORTAL, scene)
        for path in ("/roku", "/roku?classic=true"):
            data = self.c.get(path, auth=("family", self.f.password))
            with ZipFile(io.BytesIO(data.content)) as package:
                self.assertEqual(json.loads(package.read("config.json")),
                                 dict(url=SITE, token=self.f.token, number=self.f.number))
        owner = self.c.post("/manage/homes", headers=self.f.admin,
                            json=dict(name="Oak", number=self.f.other)).json()["code"]
        data = self.c.post("/manage/roku", headers=bearer(owner))
        with ZipFile(io.BytesIO(data.content)) as package:
            self.assertEqual(json.loads(package.read("config.json"))["url"], PORTAL)

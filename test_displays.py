"""Real QR exchanges, independent playlists and cached slide authorization."""
import datetime as dt
import io
import json
import unittest
from zipfile import ZipFile
from contextlib import closing
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image

import test_upgrade
from test_slides import jpeg
from test_upgrade import bearer


class Displays(unittest.TestCase):
    def setUp(self):
        self.f = test_upgrade.InPlace()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.app = self.f.build()
        self.c = self.enterContext(TestClient(self.app, base_url="https://example.org"))
        self.admin = self.f.admin
        self.owner = bearer(self.req("/manage/homes", method="POST", json={
            "name":"Second", "number":self.f.other}).json()["code"])
        self.f.g.save(jpeg(120,100,"green"), "Green", "Fresh")
        self.first = self.pair("Living room")
        self.second = self.pair("Lobby")
        self.group = self.status()["context"]

    def req(self, route, user=None, method="GET", expect=200, **kwargs):
        res = self.c.request(method, route, headers=user or self.admin, **kwargs)
        self.assertEqual(res.status_code, expect, f"{route}: {res.content[:128]!r}")
        return res

    def pair(self, name, user=None):
        challenge = self.req("/manage/pair/start", method="POST").json()
        self.req("/manage/pair/approve",user,"POST",json={"code":challenge["code"],"name":name})
        result = self.req("/manage/pair/poll",bearer(challenge["secret"]),"POST").json()
        return bearer(result["token"])

    def status(self, user=None):
        return self.req("/manage/displays",user).json()

    def row(self, name, user=None):
        return next(s for s in self.status(user)["screens"] if s["name"] == name)

    def update(self, current, user=None, expect=200, **kw):
        before = self.row(current,user)
        payload = {key:before[key] for key in ("name","revision","style","blanked","quiet","audience","selection")}
        payload.update(context=self.group)
        payload.update(kw)
        return self.req("/manage/displays/"+before["id"],user,"PUT",expect,json=payload)

    def test_scoped_management_last_seen_and_inherited_styles(self):
        self.req("/manage/displays",self.first, expect=403)
        self.req("/manage/displays",{"X":"1"},expect=401)
        self.assertFalse(self.status(self.owner)["screens"])
        before = self.row("Lobby")
        self.assertIsNone(before["seen"])
        route = "/manage/displays/"+before["id"]
        data = {"context":self.status(self.owner)["context"],"name":"Not mine","revision":""}
        self.req(route,self.owner,"PUT",404,json=data)
        self.req(route,self.first,"PUT",403,json=data)
        self.req(route,self.admin,"PUT",409,json=data)
        self.req("/manage/slides",{**self.second,"X-Framelee-Player":"fire-tv"})
        self.assertGreater(self.row("Lobby")["seen"],0)
        self.assertEqual(self.row("Lobby")["platform"],"Fire TV")
        self.assertIsNone(self.row("Living room")["seen"])
        self.req("/manage/displays/preview?screen="+before["id"],self.owner,expect=404)
        self.req("/manage/displays/preview",self.first,expect=403)
        self.req("/manage/displays/preview?screen="+self.row("Living room")["id"])
        self.assertIsNone(self.row("Living room")["seen"])
        prefs = {"layout":1,"frame":4,"surround":2,"caption":1,"duration":3}
        self.update("Lobby",style=prefs,name="Lobby display")
        self.req(route,method="PUT",expect=409,json=dict(data,context=self.group))
        second = self.req("/manage/slides",self.second).json()["style"]
        self.assertEqual(second["options"],[1,4,2,1,3])
        self.assertIsNone(self.req("/manage/slides",self.first).json()["style"])
        self.update("Lobby display",style=None)
        self.assertEqual(self.req("/manage/slides",self.second).json()["style"]["options"],[0]*5)
        self.req("/manage/style",method="PUT",json=prefs)
        for token in (self.first,self.second):
            self.assertEqual(self.req("/manage/slides",token).json()["style"]["options"],[1,4,2,1,3])
        self.assertEqual(self.req("/manage/account?mine=true").json()["devices"][-1]["name"],"Lobby display")
        with TestClient(self.f.build()) as restarted:
            self.assertIn("Lobby display", restarted.get("/manage/displays",headers=self.admin).text)

    def test_every_feed_and_render_honors_pause_and_playlist(self):
        orig = self.req("/slides",self.f.tv).json()["photos"]
        key = orig[0]["id"]
        for path in ("/slide/","/image/"):
            self.req("/manage"+path+key,self.first)
        self.update("Living room",selection="favorites")
        for route in ("/manage/slides","/manage/feed"):
            self.assertFalse(self.req(route,self.first).json()["photos"])
        for path in ("/slide/","/image/"):
            self.req("/manage"+path+key,self.first,expect=404)
            self.req("/manage"+path+key,self.second)
        self.assertEqual(self.req("/slides",self.f.tv).json()["photos"],orig)
        self.update("Living room",selection=None,blanked=True)
        self.assertTrue(self.req("/manage/slides",self.first).json()["blanked"])
        body = {"context":self.group,"blanked":True}
        self.req("/manage/displays",self.owner,"PUT",409,json=body)
        self.req("/manage/displays",self.first,"PUT",403,json=body)
        self.req("/manage/displays",method="PUT",json=body)
        for prefix, user in (("",self.f.tv),("/manage",self.first),("/manage",self.second)):
            for route in ("/slides","/feed"):
                result = self.req(prefix+route,user).json()
                self.assertTrue(result["blanked"])
                item, = result["photos"]
                self.assertEqual(item["sender"]+item["caption"],"")
            for route in ("/slide/","/image/"):
                self.req(prefix+route+key,user,expect=404)
                black = self.req(prefix+route+item["id"],user)
                with Image.open(io.BytesIO(black.content)) as picture:
                    self.assertEqual(picture.size,(1920,1080))
                    self.assertIsNone(picture.getbbox())
        self.req("/manage/archive/"+key)
        self.req("/manage/displays",method="PUT",json=dict(body,blanked=False))
        self.assertEqual(self.req("/slides",self.f.tv).json()["photos"],orig)
        self.assertTrue(self.req("/manage/slides",self.first).json()["blanked"])
        self.assertEqual(self.req("/manage/slides",self.second).json()["photos"],orig)

    def test_lock_and_quiet_hours_across_midnight(self):
        quiet = {"start":"20:30","end":"06:00","zone":"America/Chicago"}
        for bad in [dict(quiet, zone="../outside"), dict(quiet, zone="Never/Here"),
                    dict(quiet, start="24:60"), dict(quiet,end="20:30")]:
            self.update("Lobby", quiet=bad,expect=422)
        self.update("Lobby",selection="ab"*12,expect=409)
        self.update("Lobby",audience="personal",quiet=quiet)
        for hour, minute, state in [(20,29,False),(20,30,True),(0,0,True),(5,59,True),(6,0,False)]:
            local = dt.datetime(2026,1,7,hour,minute,tzinfo=dt.timezone(dt.timedelta(hours=-6)))
            with patch("pilot.displays.now",return_value=local.astimezone(dt.timezone.utc)):
                self.assertEqual(self.req("/manage/slides",self.second).json().get("blanked",False),state)
        self.update("Lobby",quiet=None)
        self.req("/manage/mode",method="PUT",json={"mode":"business"})
        self.assertTrue(self.req("/manage/slides",self.second).json()["blanked"])
        self.assertEqual(self.req("/slides",self.f.tv).json()["photos"],[])
        public = self.pair("Counter")
        self.assertEqual(self.row("Counter")["audience"],"business")
        self.req("/manage/mode",method="PUT",json={"mode":"personal"})
        self.assertTrue(self.req("/manage/slides",public).json()["blanked"])
        self.assertTrue(self.req("/manage/slides",self.second).json()["photos"])

    def test_original_screen_legacy_package_and_disconnect(self):
        self.req("/manage/roku",self.owner,"POST")
        self.assertTrue(self.status(self.owner)["screens"][0]["legacy"])
        self.req("/manage/roku",self.owner,"DELETE")
        self.assertFalse(self.status(self.owner)["screens"])
        older = self.status()["screens"][0]
        self.assertEqual(older["id"],"legacy")
        self.update(older["name"],blanked=True)
        self.assertTrue(self.req("/slides",self.f.tv).json()["blanked"])
        self.assertNotIn("blanked",self.req("/manage/slides",self.first).json())
        sid = self.row("Living room")["id"]
        self.req("/manage/devices/"+sid, method="DELETE")
        self.req("/manage/slides",self.first,expect=401)
        self.req("/manage/displays/preview?screen="+sid,expect=404)
        self.assertNotIn(sid,str(self.status()))

    def test_changed_login_and_gallery_updates(self):
        login = {"X-Frame":"portal"}
        self.req("/manage/login",login,"POST",json=dict(password=self.f.password))
        tag = self.req("/manage/profile",login).json()["context"]
        current = {**login,"X-Frame-Context":tag}
        mark = self.req("/manage/changes",current).json()
        self.assertEqual(mark,self.req("/manage/changes",current).json())
        self.req("/manage/changes",self.first,expect=403)
        self.f.g.save(jpeg(60,125,"red"),"Taylor","Today")
        self.assertNotEqual(mark,self.req("/manage/changes",current).json())
        self.req("/manage/login",login,"POST",json=dict(password=self.owner["Authorization"][7:]))
        self.req("/manage/displays",current,expect=412)
        self.req("/manage/style",current,"PUT",412,json=dict(layout=0,frame=1,surround=0,caption=1,duration=3))
        self.assertIsNone(self.req("/manage/account",self.owner).json()["style"])

    def test_business_lock_survives_mode_change_before_first_tv_poll(self):
        self.req("/manage/mode",method="PUT",json={"mode":"business"})
        start = self.req("/manage/pair/start",method="POST").json()
        body = {"code":start["code"],"name":"Public screen","mode":"business"}
        self.req("/manage/pair/approve",method="POST",json=body)
        self.req("/manage/mode",method="PUT",json={"mode":"personal"})
        with TestClient(self.f.build()) as reopened:
            token = reopened.post("/manage/pair/poll",headers=bearer(start["secret"])).json()["token"]
            self.assertTrue(reopened.get("/manage/slides",headers=bearer(token)).json().get("blanked"))
        self.assertEqual(self.row("Public screen")["audience"],"business")
        body["code"] = self.req("/manage/pair/start",method="POST").json()["code"]
        self.req("/manage/pair/approve",method="POST",expect=409,json=body)

    def test_new_legacy_package_drops_revoked_settings_but_preserves_original(self):
        def issue():
            package=self.req("/manage/roku",self.owner,"POST")
            with ZipFile(io.BytesIO(package.content)) as z:
                return bearer(json.loads(z.read("config.json"))["token"])
        first=issue()
        self.req("/manage/slides",first)
        status=self.status(self.owner)
        self.update(status["screens"][0]["name"],self.owner,context=status["context"],name="Old house")
        self.assertTrue(self.row("Old house",self.owner)["seen"])
        self.req("/manage/roku",self.owner,"DELETE")
        self.req("/manage/mode",self.owner,"PUT",json={"mode":"business"})
        second=issue()
        self.req("/manage/slides",first,expect=401)
        latest=self.status(self.owner)["screens"][0]
        self.assertNotEqual(latest["name"],"Old house")
        self.assertIsNone(latest["seen"])
        self.assertEqual(latest["audience"],"business")
        self.req("/manage/mode",self.owner,"PUT",json={"mode":"personal"})
        self.assertTrue(self.req("/manage/slides",second).json()["blanked"])
        self.assertEqual(len(self.req("/feed",self.f.tv).json()["photos"]),100)

    def test_partial_settings_preserve_public_screen_limits(self):
        self.update("Lobby",audience="business",selection="favorites",blanked=True)
        row=self.row("Lobby")
        self.req("/manage/displays/"+row["id"],method="PUT",json={
            "context":self.group,"name":"Reception","revision":row["revision"]})
        new=self.row("Reception")
        self.assertEqual((new["blanked"],new["audience"],new["selection"]),(True,"business","favorites"))
        for payload in (dict(context=self.group),dict(context=self.group,blanked="false")):
            self.req("/manage/displays",method="PUT",json=payload,expect=422)

    def test_stale_business_dashboard_cannot_resume_or_read_private_photos(self):
        key=self.req("/manage/archive").json()["photos"][0]["id"]
        self.req("/manage/mode",method="PUT",json={"mode":"business"})
        before=self.status()
        target=before["screens"][1]
        self.req("/manage/displays",method="PUT",json=dict(context=before["context"],blanked=True))
        self.req("/manage/mode",method="PUT",json={"mode":"personal"})
        self.req("/manage/displays",method="PUT",expect=409,json=dict(context=before["context"],blanked=False))
        self.req("/manage/displays/"+target["id"],method="PUT",expect=409,json=dict(
            name="Stale",revision=target["revision"],context=before["context"]))
        stale={**self.admin,"X-Frame-Mode":"business"}
        for path in ("/archive","/archive/"+key,"/removed","/changes","/account?mine=true","/displays","/mode"):
            self.req("/manage"+path,stale,expect=409)
        self.req("/manage/mode",stale,"PUT",409,json={"mode":"business"})
        self.assertEqual(self.req("/manage/mode").json()["mode"],"personal")
        self.req("/manage/image/"+key,stale,"DELETE",409)
        self.req("/manage/displays/preview?mode=business",expect=409)
        self.req("/manage/displays/preview/"+key+"?mode=business",expect=409)
        self.req("/manage/archive/"+key)
        self.assertTrue(self.req("/manage/slides",self.first).json()["blanked"])

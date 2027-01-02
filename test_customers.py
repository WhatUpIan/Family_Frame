"""Support tools use synthetic households and the real TV authorization paths."""
import datetime as dt
import io
import json
import secrets
import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from unittest.mock import patch
from zipfile import ZipFile

from fastapi.testclient import TestClient

import test_upgrade
from backup_tool import REGISTRY
from pilot import accounts, operations, privacy_ops, sharing
from test_slides import jpeg
from test_upgrade import bearer


class Customers(unittest.TestCase):
    def setUp(self):
        self.f = test_upgrade.InPlace()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.admin = self.f.admin
        self.client = TestClient(self.f.build(), base_url="https://example.org/manage/")
        self.addCleanup(self.client.close)
        self.registry = self.f.root / REGISTRY
        self.owner = bearer(self.req("homes", "POST", json=dict(
            name="My family", number=self.f.other)).json()["code"])
        self.home = self.req("account").json()["homes"][1]["id"]
        self.file = self.registry.parent / self.home / "photos.sqlite"
        self.base = "admin/customers/" + self.home

    @contextmanager
    def database(self, path=None):
        with closing(sqlite3.connect((path or self.registry).as_uri()+"?mode=rw", uri=True)) as db, db:
            db.execute("PRAGMA foreign_keys=ON")
            yield db

    def req(self, path, method="GET", user=None, status=200, **kwargs):
        r = self.client.request(method, path, headers=self.admin if user is None else user, **kwargs)
        self.assertEqual(r.status_code, status, (path, r.status_code, r.text[:120] if r.is_error else ""))
        return r

    def pair(self, store=False):
        challenge = self.req("pair/start", "POST", {"X-Framelee-Channel":"amazon"} if store else {}).json()
        data = dict(code=challenge["code"], name="Den")
        if store:
            data["terms"] = sharing.TERMS
        self.req("pair/approve", "POST", self.owner, json=data)
        result = self.req("pair/poll", "POST", bearer(challenge["secret"])).json()
        return bearer(result["token"])

    def screen(self, channel="Direct"):
        return next(s for s in self.req(self.base).json()["screens"] if s["channel"] == channel)

    def pause(self, screen, paused=True, status=200):
        return self.req(self.base+"/screens/"+screen["id"], "PUT", status=status,
                        json=dict(paused=paused, revision=screen["revision"]))

    def configure(self, **changes):
        page = self.req("displays", user=self.owner).json()
        device, = page["screens"]
        body = dict(name=device["name"], revision=device["revision"], context=page["context"], **changes)
        self.req("displays/"+device["id"], "PUT", self.owner, json=body)

    def test_only_current_operators_can_read_or_write(self):
        tv = self.pair()
        selected = self.screen()
        note = dict(text="Private support", revision=self.req(self.base).json()["revision"])
        pause = dict(paused=True, revision=selected["revision"])
        portal = {"X-Frame":"portal"}
        self.req("login", "POST", portal, json=dict(password=self.f.password))
        for user, status in (({},401), (self.owner,403), (tv,403), (self.f.tv,401),
                             (portal | {"X-Frame-Context":self.home},412)):
            for endpoint, verb, data in (("admin/customers","GET",None), (self.base,"GET",None),
                                         (self.base+"/notes","POST",note),
                                         (self.base+"/screens/"+selected["id"],"PUT",pause)):
                self.req(endpoint, verb, user, status, json=data)
        self.req("admin/customers/unknown", status=404)
        self.req("admin/customers/unknown/notes", "POST", status=404, json=note)
        self.assertEqual(self.req(self.base).json()["notes"], [])
        self.assertFalse(self.screen()["admin_paused"])

    def test_login_change_during_gallery_read_never_returns_private_notes(self):
        self.req(self.base+"/notes", "POST", json=dict(text="Operator note",
                 revision=self.req(self.base).json()["revision"]))
        portal = {"X-Frame":"portal"}
        self.req("login", "POST", portal, json=dict(password=self.f.password))
        reader = operations.reader
        def switch_login(path, deadline):
            self.req("login", "POST", portal, json=dict(password=self.owner["Authorization"][7:]))
            return reader(path,deadline)
        with patch.object(operations,"reader",side_effect=switch_login):
            response = self.req(self.base,user=portal | {"X-Frame-Context":"admin"},status=401)
        self.assertNotIn("Operator note",response.text)
        self.assertEqual(self.req("account",user=portal).json()["role"],"owner")

    def test_login_rechecked_under_both_write_locks(self):
        tv = self.pair()
        screen = self.screen()
        portal = {"X-Frame":"portal"}
        session = accounts.session
        def switch_login(db,request,digest):
            user = session(db,request,digest)
            self.req("login","POST",portal,json=dict(password=self.owner["Authorization"][7:]))
            return user
        for path,verb,body in (("/notes","POST",dict(text="Stale",revision=self.req(self.base).json()["revision"])),
                               ("/screens/"+screen["id"],"PUT",dict(paused=True,revision=screen["revision"]))):
            self.req("login","POST",portal,json=dict(password=self.f.password))
            with patch.object(accounts,"session",side_effect=switch_login):
                self.req(self.base+path,verb,portal | {"X-Frame-Context":"admin"},401,json=body)
        self.assertEqual(self.req(self.base).json()["notes"],[])
        self.assertFalse(self.req("slides",user=tv).json().get("blanked"))

    def test_duplicate_names_private_contacts_and_unverified_support_references(self):
        self.req("senders", "PUT", self.owner, json=dict(name="Private sender", number=self.f.sender))
        invitation = self.req("homes", "POST", json=dict(name="My family", number="+12025550193",
            invite=dict(name="Private invitation", request_id=secrets.token_hex(16), method="link"))).json()
        portal = {"X-Frame":"portal"}
        self.req("login", "POST", portal, json=dict(password=self.owner["Authorization"][7:]))
        login = dict(email="customer@example.org", password="synthetic password")
        recovery = self.req("register", "POST", portal, json=login).json()["recovery"]
        report = dict(kind="support",topic="tv",name="Untrusted contact",email=login["email"],consent=True,
                      message="Sensitive message body",request_id=secrets.token_hex(16))
        receipt = self.req("inquiries","POST",{"X-Frame":"website"},202,json=report).json()
        self.f.g.save(b"secret jpeg", "Family sender", "Sensitive caption")
        listing = self.req("admin/customers")
        self.assertIn("no-store", listing.headers["cache-control"])
        original, secondary, invited = listing.json()["homes"]
        self.assertEqual((original["id"],secondary["id"]), ("original", self.home))
        self.assertEqual(original["name"], secondary["name"])
        self.assertTrue(original["original"] and original["grandfathered"])
        self.assertEqual((original["photos"],original["screen_count"],original["paired"]),(101,1,0))
        self.assertIsNone(original["email"])
        self.assertEqual((secondary["email"],secondary["registered"],secondary["plan"]),
                         ("customer@example.org",True,"free"))
        self.assertEqual((secondary["open_support"],original["open_support"]),(1,0))
        self.assertEqual(invited["invitation"],"Link ready")
        self.assertNotIn("support", secondary)
        detail = self.req(self.base)
        case, = detail.json()["support"]
        self.assertEqual(case["reference"], receipt["reference"])
        self.assertEqual(set(case), {"reference","topic","state","updated"})
        combined = listing.text + detail.text + self.req("admin/customers/original").text
        combined += self.req("admin/customers/"+invited["id"]).text
        for hidden in (self.f.sender, "Private sender", "Private invitation", "Untrusted contact",
                       "Sensitive message body", "Family sender", "Sensitive caption", self.f.token,
                       self.owner["Authorization"][7:], login["password"], recovery, report["request_id"],
                       invitation["message"].split("#invite=")[1], self.f.before[0][0][0]):
            self.assertNotIn(hidden, combined)

    def test_original_login_label_distinguishes_admin_access_from_an_issued_owner_code(self):
        path = "admin/customers/original"
        self.assertEqual(self.req(path).json()["invitation"],"Managed by administrator")
        token = self.req("family-code","POST").json()["code"]
        updated = self.req(path)
        self.assertEqual(updated.json()["invitation"],"Owner code issued")
        self.assertNotIn(token,updated.text)
        self.assertNotIn(token,self.req("admin/customers").text)

    def test_prior_grants_show_only_ten_latest_valid_changes_in_this_household(self):
        # A pre-dashboard registry has plan_changes but no matching admin_history.
        with self.database() as db:
            for revision in range(2,14):
                before,after = ("free","family_plus") if revision%2==0 else ("family_plus","free")
                db.execute("INSERT INTO plan_changes VALUES(?,?,?,?,?)",
                           (self.home,revision,before,after,1700000000+revision))
            db.execute("UPDATE household_plans SET revision=13 WHERE home=?",(self.home,))
        detail = self.req(self.base).json()
        self.assertIn("grant_history",detail)
        changes = detail["grant_history"]
        self.assertEqual(len(changes),10)
        self.assertEqual(changes[0],dict(previous="family_plus",plan="free",changed=1700000013))
        self.assertEqual(changes[-1],dict(previous="free",plan="family_plus",changed=1700000004))
        self.assertEqual(self.req("admin/customers/original").json()["grant_history"],[])
        self.assertNotIn("grant_history",self.req("admin/customers").text)
        with self.database() as db:
            db.execute("DELETE FROM plan_changes WHERE revision=8")
        incomplete = self.req(self.base).json()
        self.assertIsNone(incomplete["plan"])
        self.assertEqual(incomplete["grant_history"],[])

    def test_private_notes_scope_stale_revisions_and_verified_removal(self):
        original = "admin/customers/original"
        before = self.req(self.base).json()
        text = "Contacted about a dark screen"
        data = dict(text=text, revision=before["revision"])
        for bad in (dict(data,text=" \n"), dict(data,text="x"*801), dict(data,extra=True),
                    dict(data,text=25), dict(data,revision=1)):
            self.req(self.base+"/notes","POST",status=422,json=bad)
        self.req(original+"/notes","POST",status=409,json=data)
        def post(_):
            return self.client.post(self.base+"/notes",headers=self.admin,json=data).status_code
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sorted(pool.map(post,range(2))),[200,409])
        detail = self.req(self.base).json()
        self.assertEqual([n["text"] for n in detail["notes"]], [text])
        self.assertNotEqual(detail["revision"], before["revision"])
        self.assertNotIn(text, self.req("admin/customers").text)
        self.assertNotIn(text, self.req("account",user=self.owner).text)
        self.assertNotIn(text, self.req(original).text)
        self.assertNotIn(text, self.req("admin/history").text)
        self.req(original+"/notes","POST",json=dict(text="Keep",revision=self.req(original).json()["revision"]))
        self.req(self.base+"/hold","PUT",json=dict(held=True,revision=before["revision_hold"]))
        self.assertTrue(self.req(self.base).json()["held"])
        with self.database() as db:
            privacy_ops.remove_account(db,self.home,"customer@example.org")
            self.assertEqual(db.execute("SELECT text FROM customer_notes").fetchall(), [("Keep",)])
        self.req(self.base,status=404)
        self.assertEqual(self.req(original).json()["notes"][0]["text"],"Keep")

    def test_missing_gallery_is_unknown_and_cannot_be_recreated_by_a_pause(self):
        self.pair()
        device = self.screen()
        self.file.rename(self.file.with_suffix(".offline"))
        original, broken = self.req("admin/customers").json()["homes"]
        self.assertTrue(original["available"])
        self.assertFalse(broken["available"])
        self.assertEqual(broken["paired"], 1)
        for key in ("mode","photos","size","queued","pending","amazon_approved","paused","seen"):
            self.assertIsNone(broken[key])
        self.assertFalse(self.screen()["can_pause"])
        self.pause(device,status=503)
        self.assertFalse(self.file.exists())
        with self.database() as db:
            db.execute("DELETE FROM plan_migration")
        self.assertIsNone(self.req("admin/customers/original").json()["plan"])

    def test_original_and_legacy_packages_are_diagnostic_only(self):
        original = "admin/customers/original"
        legacy, = self.req(original).json()["screens"]
        package = self.req("roku","POST",self.owner)
        token = json.loads(ZipFile(io.BytesIO(package.content)).read("config.json"))["token"]
        self.req("slides",user=bearer(token))
        old = self.screen("Legacy")
        self.assertGreater(old["seen"],0)
        for path, screen in ((original,legacy),(self.base,old)):
            self.assertFalse(screen["can_pause"])
            self.req(path+"/screens/"+screen["id"],"PUT",status=404,json=dict(
                paused=True, revision="0"*32))
        self.assertNotIn(token,self.req(self.base).text)
        self.assertEqual(self.req("slides",user=bearer(token)).json()["photos"],[])
        self.assertEqual(len(self.req("https://example.org/slides", user=self.f.tv).json()["photos"]),100)
        self.assertEqual((self.f.root/"tv-token").read_text(), self.f.token)

    def test_paired_original_tv_can_pause_without_interrupting_legacy_or_changing_owner(self):
        self.owner = self.admin
        self.base = "admin/customers/original"
        paired = self.pair()
        self.pause(self.screen())
        self.assertTrue(self.req("slides",user=paired).json()["blanked"])
        self.assertEqual(len(self.req("https://example.org/slides",user=self.f.tv).json()["photos"]),100)
        self.pause(self.screen(),False)
        self.assertEqual(len(self.req("slides",user=paired).json()["photos"]),100)
        self.assertEqual(self.f.rows(self.f.root), self.f.before)
        self.assertEqual((self.f.root/"tv-token").read_text(),self.f.token)

    def test_pause_and_note_roll_back_on_history_failure(self):
        tv = self.pair()
        device = self.screen()
        with self.database() as db:
            db.execute("""CREATE TRIGGER fail_action BEFORE INSERT ON admin_history
                          BEGIN SELECT RAISE(ABORT,'Simulated history failure'); END""")
        self.pause(device,status=503)
        self.assertFalse(self.req("slides",user=tv).json().get("blanked"))
        self.assertEqual(self.screen()["revision"],device["revision"])
        self.req(self.base+"/notes","POST",status=503,json=dict(
            text="Not saved",revision=self.req(self.base).json()["revision"]))
        self.assertEqual(self.req(self.base).json()["notes"],[])
        with self.database() as db:
            db.execute("DROP TRIGGER fail_action")
        self.pause(device)
        self.pause(self.screen())
        self.pause(self.screen(),False)
        history = self.req("admin/history?home="+self.home).json()["events"]
        self.assertEqual([r["kind"] for r in history if r["kind"].startswith("TV ")],["TV resumed","TV paused"])

    def test_paused_amazon_tv_is_not_offered_for_remote_agreements(self):
        tv = self.pair(store=True)
        capable = tv | {"X-Framelee-Channel":"amazon", "X-Framelee-Family":sharing.FAMILY_TERMS}
        self.req("slides",user=capable)
        def offers():
            return self.req("family?status_only=true",user=self.owner).json()["screens"]
        self.assertEqual(len(offers()),1)
        self.pause(self.screen("Amazon"))
        self.assertEqual(offers(),[])
        self.assertTrue(self.req("slides",user=capable).json()["blanked"])
        self.pause(self.screen("Amazon"),False)
        self.assertEqual(len(offers()),1)

    def test_playlist_counts_and_withdrawal_match_amazon_playback(self):
        tv = self.pair(store=True)
        accept = self.owner | {"X-Framelee-Terms":sharing.TERMS}
        key = self.req("library/upload","POST",accept,content=jpeg(100,100,"purple")).json()["id"]
        self.assertEqual(self.screen("Amazon")["eligible"],1)
        self.configure(selection="favorites")
        self.assertEqual(self.screen("Amazon")["eligible"],0)
        self.assertEqual(self.req(self.base).json()["amazon_approved"],1)
        self.assertEqual(self.req("slides",user=tv).json()["photos"],[])
        self.configure(selection="")
        self.req("library/photos/"+key,"PATCH",self.owner,json=dict(caption="Private change"))
        self.assertEqual(self.req(self.base).json()["amazon_approved"],0)
        self.assertEqual(self.screen("Amazon")["eligible"],0)
        self.assertEqual(self.req("slides",user=tv).json()["photos"],[])

    def test_pause_targets_one_screen_persists_and_never_grants_or_revokes_sharing(self):
        first, second = self.pair(), self.pair(store=True)
        key = self.req("library/upload","POST",self.owner,content=jpeg(90,120,"green")).json()["id"]
        page = self.req("family",user=self.owner).json()
        agreement = dict(context=page["context"], version=page["version"])
        self.req("family/agree","POST",self.owner,json=agreement)
        chosen = dict(id=key, revision=page["photos"][0]["revision"])
        self.req("family/decide","POST",self.owner,json=dict(agreement, decision="share",
                                                          permission=True, photos=[chosen]))
        self.req("library/upload","POST",self.owner,content=jpeg(120,90,"blue"))
        self.req("slides",user=second | {"X-Framelee-Player":"fire-tv"})
        target = self.screen("Amazon")
        self.assertEqual((target["name"], target["platform"], target["eligible"]), ("Den","Fire TV",1))
        self.assertEqual(self.screen()["eligible"],2)
        self.assertEqual(self.req(self.base).json()["amazon_approved"],1)
        self.assertNotIn(key,self.req(self.base).text)
        def evidence():
            with self.database(self.file) as db, self.database() as users:
                return [db.execute("SELECT * FROM "+table).fetchall()
                        for table in ("family_agreements","family_decisions","screen_settings","photos")] + [
                    users.execute("SELECT * FROM devices").fetchall()]
        before = evidence()
        self.assertTrue(before[0] and before[1])
        self.req("slide/"+key,user=second)
        self.pause(target)
        self.pause(target,False,409)
        self.assertTrue(self.screen("Amazon")["admin_paused"])
        self.assertEqual(self.req(self.base).json()["paused"],1)
        with TestClient(self.f.build()) as restarted:
            self.assertTrue(restarted.get("/manage/slides",headers=second).json()["blanked"])
        for path in ("slides","feed"):
            self.assertTrue(self.req(path,user=second).json()["blanked"])
            self.assertEqual(len(self.req(path,user=first).json()["photos"]),2)
        for path in ("slide/","image/"):
            self.req(path+key,user=second,status=404)
            self.req(path+key,user=first)
        self.pause(self.screen("Amazon"),False)
        self.assertEqual([p["id"] for p in self.req("slides",user=second).json()["photos"]],[key])
        self.assertEqual(evidence(),before)

    def test_admin_pause_is_independent_of_owner_pause_quiet_hours_and_audience(self):
        tv = self.pair()
        first = self.screen()
        self.configure(blanked=True)
        self.pause(first,status=409)
        self.pause(self.screen())
        self.configure(blanked=False)
        self.assertTrue(self.req("slides",user=tv).json()["blanked"])
        self.assertTrue(self.req("displays",user=self.owner).json()["screens"][0]["reason"])
        self.configure(blanked=True)
        self.pause(self.screen(),False)
        self.assertTrue(self.screen()["owner_paused"])
        self.assertTrue(self.req("slides",user=tv).json()["blanked"])
        self.configure(blanked=False,audience="business")
        self.assertEqual(self.screen()["reason"],"Mode locked")
        self.pause(self.screen())
        self.pause(self.screen(),False)
        self.assertTrue(self.req("slides",user=tv).json()["blanked"])
        quiet = dict(start="23:00", end="07:00", zone="UTC")
        self.configure(audience="follow",quiet=quiet)
        with patch("pilot.displays.now",return_value=dt.datetime(2027,1,1,3,tzinfo=dt.timezone.utc)):
            self.pause(self.screen())
            self.pause(self.screen(),False)
            self.assertEqual(self.screen()["quiet"],quiet)
            self.assertEqual(self.screen()["reason"],"Quiet hours")
            self.assertTrue(self.req("slides",user=tv).json()["blanked"])
        page = self.req("displays",user=self.owner).json()
        self.req("displays","PUT",self.owner,json=dict(context=page["context"],blanked=True))
        self.pause(self.screen())
        self.pause(self.screen(),False)
        self.assertTrue(self.screen()["all_paused"])
        self.assertTrue(self.req("slides",user=tv).json()["blanked"])

    def test_wrong_or_disconnected_targets_and_bad_bodies_never_pause(self):
        self.pair()
        self.pair(store=True)
        direct = self.screen()
        body = dict(paused=True,revision=direct["revision"])
        route = "/screens/"+direct["id"]
        for bad in (dict(body,paused="true"),dict(body,paused=1),dict(body,disconnect=True)):
            self.req(self.base+route,"PUT",status=422,json=bad)
        self.req("admin/customers/original"+route,"PUT",status=404,json=body)
        self.req(self.base+"/screens/"+self.screen("Amazon")["id"],"PUT",status=409,json=body)
        self.req("devices/"+direct["id"],"DELETE",self.owner)
        self.pause(direct,status=404)
        self.assertFalse(self.screen("Amazon")["admin_paused"])

    def test_business_expiry_and_approval_counts_exclude_private_and_pending_media(self):
        self.req("mode","PUT",self.owner,json=dict(mode="business"))
        self.pair(store=True)
        with self.database(self.file) as db:
            db.executemany("INSERT INTO business_photos VALUES(?,?,?,?)",
                           [(str(k),"Private guest","Secret",b"blob") for k in range(3)])
            db.execute("INSERT INTO review_queue VALUES('review','Hidden',x'00')")
            db.execute("INSERT INTO guest_expiry VALUES('1',1)")
            db.executemany("INSERT INTO store_media VALUES(?,NULL,NULL,?,1)",
                           [(k,sharing.TERMS) for k in ("0","1","review")])
        detail = self.req(self.base).json()
        self.assertEqual((detail["mode"],detail["pending"],detail["photos"],detail["amazon_approved"]),
                         ("business",1,2,1))
        self.assertEqual(self.screen("Amazon")["eligible"],1)
        self.assertNotIn("Private guest", str(detail))
        self.assertNotIn("Secret", str(detail))

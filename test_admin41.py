"""Regression checks for the 4.1 administrator desk. All households are synthetic."""
import sqlite3
import time
import unittest
from contextlib import closing
from unittest.mock import patch

from fastapi.testclient import TestClient

import test_business


class AdminDesk(unittest.TestCase):
    def setUp(self):
        self.frame = test_business.Business()
        self.frame.setUp()
        self.addCleanup(self.frame.doCleanups)
        self.request = self.frame.request
        self.owner, self.gallery, self.tv = self.frame.enroll()
        self.home = self.request("/manage/account").json()["homes"][1]["id"]
        self.registry = self.frame.f.root / "households-v2" / "pilot.sqlite"

    def test_event_log_is_operator_only_and_never_includes_personal_content(self):
        path = "/manage/admin/history"
        self.assertEqual(self.frame.c.get(path).status_code, 401)
        for who in (self.owner, self.tv):
            self.request(path, who=who, status=403)
        response = self.request(path)
        self.assertIn("no-store", response.headers["cache-control"])
        initial = response.json()["events"]
        self.assertEqual([(e["home"], e["kind"]) for e in initial], [(self.home, "Household enrolled")])
        plan = "/manage/homes/" + self.home + "/plan"
        grant = dict(plan="family_plus", revision=1)
        self.request(plan, "PUT", json=grant)
        self.request(plan, "PUT", json=grant, status=409)
        self.request(plan, "PUT", json=dict(grant, revision=2))
        self.request("/manage/family-code", "POST")
        events = self.request(path).json()["events"]
        self.assertEqual(len(events), 3)
        self.assertEqual(events[0]["home"], "original")
        self.assertEqual(events[1]["kind"], "Plan changed")
        self.assertIn("Family Plus", events[1]["detail"])
        for sensitive in (self.frame.f.number, self.frame.f.other, self.frame.f.token, self.frame.f.password,
                          self.owner["Authorization"], "Cafe", "Lobby", "telnyx.com"):
            self.assertNotIn(sensitive, str(events))
        page = self.request(path + "?home=" + self.home + "&limit=1").json()
        self.assertEqual(page["events"], [events[1]])
        self.assertTrue(page["more"])
        second = self.request(path + "?home=" + self.home + "&before=" + str(events[1]["id"])).json()
        self.assertEqual(second, dict(events=initial, more=False))
        self.request(path + "?limit=0", status=422)
        self.request(path + "?limit=101", status=422)

    def test_old_reset_cannot_discard_linked_devices_or_owner_access(self):
        before = self.request("/manage/account", who=self.owner).json()["devices"]
        self.request("/manage/devices/" + before[0]["id"], "DELETE", status=404)
        self.request("/manage/admin/customers/" + self.home + "/screens/" + before[0]["id"], "DELETE", status=405)
        self.request("/manage/homes/" + self.home + "/reset", "POST", status=409)
        self.assertEqual(self.request("/manage/account", who=self.owner).json()["devices"], before)
        self.request("/manage/slides", who=self.tv)
        self.assertEqual(len(self.request("/manage/admin/history").json()["events"]), 1)

    def test_optional_short_session_affects_only_the_signed_in_operator_browser(self):
        path = "/manage/security/admin/shorten"
        web = {"X-Frame":"portal"}
        for bearer in (self.frame.admin, self.owner, self.tv):
            self.request(path, "POST", bearer, 403)
        with closing(TestClient(self.frame.app, base_url="https://example.org")) as browser, \
                closing(TestClient(self.frame.app, base_url="https://example.org")) as other:
            browser.post("/manage/login", headers=web,
                         json=dict(password=self.owner["Authorization"][7:])).raise_for_status()
            self.assertEqual(browser.post(path, headers=web).status_code, 403)
            for client in (browser, other):
                client.post("/manage/login", headers=web,
                            json=dict(password=self.frame.f.password, remember=True)).raise_for_status()
            expires = other.get("/manage/security", headers=web).json()["expires"]
            self.assertGreater(expires, time.time() + 86400)
            self.assertEqual(browser.post(path, headers=web | {"X-Frame-Context":self.home}).status_code, 412)
            expiry = browser.post(path, headers=web).raise_for_status().json()["expires"]
            self.assertAlmostEqual(expiry, time.time()+900, delta=5)
            self.assertEqual(browser.post(path, headers=web).json()["expires"], expiry)
            self.assertEqual(other.get("/manage/security", headers=web).json()["expires"], expires)
            self.assertEqual(browser.get("/manage/security", headers=web).json()["expires"], expiry)
            with patch("pilot.accounts.time.time", return_value=expiry+1):
                self.assertEqual(browser.get("/manage/profile", headers=web).status_code, 401)
                other.get("/manage/profile", headers=web).raise_for_status()
            self.request("/manage/slides", who=self.tv)
            self.request("/manage/account", who=self.owner)
            self.assertEqual(self.request("/manage/admin/history").json()["events"][0]["kind"],
                             "Administrator session shortened")

    def test_integrated_dashboard_and_non_private_assets(self):
        shell = self.frame.c.get("/manage/").raise_for_status().text
        self.assertIn("Framelee 4.2", shell)
        self.assertIn('id="admDesk"', shell)
        self.assertNotIn("{{", shell)
        self.assertNotIn(self.frame.f.other, shell)
        self.assertNotIn('id="replaceAccess"', shell)
        self.assertNotIn("disconnects its TV", shell)
        self.assertNotIn("full access reset", self.frame.c.get("/help").text.lower())
        self.assertIn("sign-in hold", self.frame.c.get("/help").text.lower())
        self.assertIn("support notes", self.frame.c.get("/privacy").text.lower())
        self.assertEqual(self.frame.c.get("/manage/health").json()["edition"], "4.2")
        for name in ("admin.css", "admin.js", "costs.css", "costs.js", "messaging.css", "messaging.js"):
            self.assertIn("./"+name, shell)
            self.frame.c.get("/manage/" + name).raise_for_status()

    def test_retired_browser_cannot_enroll_replace_login_or_update_support(self):
        from pilot import accounts
        web = {"X-Frame": "portal"}
        report = dict(kind="support", topic="tv", name="Test", email="example@example.org", consent=True,
                      message="A question", request_id="a"*32)
        self.request("/manage/inquiries", "POST", {"X-Frame":"website"}, 202, json=report)
        inquiry, = self.request("/manage/inquiries").json()["items"]
        url = "/manage/inquiries/" + inquiry["id"]
        snapshot = self.request("/manage/admin/history").json()
        with TestClient(self.frame.app, base_url="https://example.org/") as browser:
            session = accounts.session

            def switch_before_writer(db, request, digest):
                user = session(db, request, digest)
                browser.post("/manage/login", headers=web,
                             json=dict(password=self.owner["Authorization"][7:])).raise_for_status()
                return user

            for route, verb, body in [
                ("/manage/admin/history", "GET", None),
                ("/manage/homes", "POST", dict(name="New", number="+12025550194")),
                ("/manage/family-code", "POST", None),
                ("/manage/inventory", "PUT", dict(number="+12025550193")),
                ("/manage/inventory", "DELETE", dict(number="+12025550193")),
                (url, "PUT", dict(state="reviewing", version=inquiry["version"])),
                (url+"?version="+inquiry["version"], "DELETE", None)
            ]:
                with self.subTest(route=route, verb=verb):
                    browser.post("/manage/login", headers=web, json=dict(password=self.frame.f.password)).raise_for_status()
                    with patch.object(accounts, "session", side_effect=switch_before_writer):
                        response = browser.request(verb, route, headers=web | {"X-Frame-Context":"admin"}, json=body)
                    self.assertEqual(response.status_code, 401)
        self.assertEqual(self.request("/manage/admin/history").json(), snapshot)
        self.assertEqual(len(self.request("/manage/account").json()["homes"]), 2)
        self.assertEqual(self.request("/manage/inquiries").json()["items"], [inquiry])

    def test_event_write_is_in_same_transaction_and_cascades_on_private_erasure(self):
        from pilot import admin_history
        with closing(sqlite3.connect(self.registry)) as db:
            db.execute("PRAGMA foreign_keys=ON")
            admin_history.record(db, self.home, "Note added")
            db.rollback()
            self.assertEqual(db.execute("SELECT count(*) FROM admin_history").fetchone()[0], 1)
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertTrue(any(fk[2] == "homes" and fk[6] == "CASCADE"
                                for fk in db.execute("PRAGMA foreign_key_list(admin_history)")))

    def test_owner_write_queued_before_a_hold_cannot_change_or_disconnect_tvs(self):
        from pilot import accounts
        web = {"X-Frame":"portal", "X-Frame-Context":self.home}
        device, = self.request("/manage/account", who=self.owner).json()["devices"]
        self.request("/manage/roku", "POST", self.owner)
        status = self.request("/manage/displays", who=self.owner).json()
        desk = "/manage/admin/customers/" + self.home
        context = status["context"]
        device_settings = dict(context=context, name="Office", revision=status["screens"][0]["revision"])
        with closing(TestClient(self.frame.app, base_url="https://example.org/")) as browser:
            session = accounts.session

            def hold(held):
                revision = self.request(desk).json()["revision_hold"]
                self.request(desk + "/hold", "PUT", json=dict(held=held, revision=revision))

            def hold_after_identity(db, request, digest):
                user = session(db, request, digest)
                hold(True)
                return user

            for route, verb, body in [
                ("/manage/roku", "DELETE", None), ("/manage/roku", "POST", None),
                ("/manage/displays", "PUT", dict(context=context, blanked=True)),
                ("/manage/displays/" + device["id"], "PUT", device_settings),
                ("/manage/style", "PUT", dict(layout=0,frame=1,surround=0,caption=1,duration=3)),
                ("/manage/devices/" + device["id"], "DELETE", None)
            ]:
                with self.subTest(route=route):
                    browser.post("/manage/login", headers={"X-Frame":"portal"},
                                 json=dict(password=self.owner["Authorization"][7:])).raise_for_status()
                    try:
                        with patch.object(accounts, "session", side_effect=hold_after_identity):
                            queued = browser.request(verb, route, headers=web, json=body)
                        self.assertEqual(queued.status_code, 401)
                        self.request("/manage/slides", who=self.tv)
                    finally:
                        hold(False)
        self.assertTrue(self.request("/manage/account", who=self.owner).json()["issued"])
        self.assertEqual(self.request("/manage/account", who=self.owner).json()["devices"], [device])

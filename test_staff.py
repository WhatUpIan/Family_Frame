"""Disposable Business reviewer accounts and session boundaries."""
import secrets
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from urllib.parse import urlsplit
from unittest.mock import patch

from fastapi.testclient import TestClient

import test_business
from pilot import accounts
from test_upgrade import bearer


class Staff(unittest.TestCase):
    def setUp(self):
        self.frame = test_business.Business()
        self.frame.setUp()
        self.addCleanup(self.frame.doCleanups)
        self.owner, self.gallery, self.tv = self.frame.enroll()
        self.password = secrets.token_urlsafe(20)
        self.client = self.browser()

    def browser(self):
        client = TestClient(self.frame.app, base_url="https://example.org",
                            headers={"X-Frame": "review"})
        self.addCleanup(client.close)
        return client

    def manage(self, method="GET", who=None, suffix="", status=200, **kw):
        return self.frame.request("/manage/business/reviewers" + suffix, method,
                                  who or self.owner, status, **kw).json()

    def invite(self, name="Sam", who=None):
        data = self.manage("POST", who, json={"name": name})
        url = urlsplit(data.pop("link"))
        self.assertEqual((url.scheme, url.netloc, url.path, url.query),
                         ("https", "example.org", "/manage/staff/", ""))
        self.assertRegex(url.fragment, r"^invite=[A-Za-z0-9_-]{43}$")
        return data["reviewer"], url.fragment.split("=")[1]

    def activate(self, secret, client=None):
        client = client or self.client
        result = client.post("/manage/staff/activate", json={
            "invitation": secret, "password": self.password})
        self.assertEqual(result.status_code, 200, result.status_code)
        self.assertNotIn(secret, result.text)
        self.assertNotIn(self.password, result.text)
        client.headers["X-Review-Context"] = result.json()["context"]
        return result

    def login(self, name, client=None, status=200):
        client = client or self.client
        result = client.post("/manage/staff/login", json={"username": name, "password": self.password})
        self.assertEqual(result.status_code, status)
        if status == 200:
            client.headers["X-Review-Context"] = result.json()["context"]
        return result

    def guest(self):
        self.frame.text(self.frame.f.other)
        self.assertTrue(self.gallery.process())
        return self.frame.queue(self.owner)[-1]["id"]

    def test_single_use_invite_and_staff_login_do_not_grant_dashboard_access(self):
        reviewer, secret = self.invite()
        self.assertNotIn(secret, str(self.manage()))
        self.assertEqual(reviewer["state"], "invited")
        self.assertEqual(self.client.get("/manage/staff/").status_code, 200)
        self.assertEqual(self.client.get("/manage/staff/review").status_code, 401)
        self.assertEqual(self.client.post("/manage/staff/activate", json={
            "invitation": secret, "password": "short"}).status_code, 400)
        activation = self.activate(secret)
        self.assertEqual(activation.json()["name"], "Sam")
        self.assertEqual(activation.json()["username"], reviewer["username"])
        for value in ("Secure", "HttpOnly", "Path=/manage/staff/", "SameSite=strict"):
            self.assertIn(value, activation.headers["set-cookie"])
        self.assertIn("no-store", activation.headers["cache-control"])
        self.assertEqual(self.browser().post("/manage/staff/activate", json={
            "invitation": secret, "password": self.password}).status_code, 409)
        self.assertEqual(self.manage()["reviewers"][0]["state"], "active")
        raw = self.client.cookies["ff_review"]
        with closing(self.gallery.connect()) as db:
            dump = "\n".join(db.iterdump())
        for sensitive in (secret, raw, self.password):
            self.assertNotIn(sensitive, dump)
        for path in ("account", "profile", "feed", "business", "business/review",
                     "business/guest-qr", "business/reviewers", "removed", "displays"):
            self.assertEqual(self.client.get("/manage/" + path, headers={"X-Frame": "portal"}).status_code,
                             401, path)
        self.frame.request("/manage/business", who=bearer(raw), status=401)
        self.frame.request("/manage/account", who=bearer(secret), status=401)
        self.assertEqual(self.client.put("/manage/mode", json={"mode": "personal"}).status_code, 401)
        self.assertEqual(self.client.post("/manage/staff/logout").status_code, 200)
        self.assertEqual(self.client.get("/manage/staff/session").status_code, 401)
        self.login(reviewer["username"])
        self.assertEqual(self.client.get("/manage/staff/session").json()["name"], "Sam")

    def test_reviewer_can_only_decide_their_own_pending_photos(self):
        self.frame.mode("business")
        _, other_secret = self.invite(who=self.frame.admin)
        other = self.browser()
        self.activate(other_secret, other)
        reviewer, secret = self.invite()
        self.activate(secret)
        self.assertNotEqual(other.get("/manage/staff/session").json()["username"], reviewer["username"])
        first, second = self.guest(), self.guest()
        queue = "/manage/staff/review"
        self.assertEqual(other.get(queue).json()["pending"], [])
        pending = self.client.get(queue).json()
        self.assertEqual([p["id"] for p in pending["pending"]], [first, second])
        self.assertNotIn(self.frame.f.other, str(pending))
        self.assertNotIn("promotions", pending)
        path = queue + "/" + first
        self.assertEqual(other.get(path).status_code, 404)
        self.assertEqual(other.delete(path).status_code, 404)
        self.assertEqual(other.post(path, json={"caption": "Wrong"}).status_code, 404)
        self.assertEqual(self.client.get(path).content, self.frame.request(
            "/manage/business/review/" + first, who=self.owner).content)
        self.frame.request("/manage/business/expiry", "PUT", self.owner, json={"hours": 1})
        self.assertEqual(self.client.post(path, json={"caption": " Reviewed   safely! "}).status_code, 200)
        self.assertEqual(self.client.get(path).status_code, 404)
        self.assertEqual(self.client.post(path, json={"caption": "Again"}).status_code, 404)
        self.assertEqual(self.client.delete(queue + "/" + second).status_code, 200)
        self.assertEqual(self.client.get(queue).json()["pending"], [])
        visible, = self.frame.request("/manage/slides", who=self.tv).json()["photos"]
        self.assertEqual(visible["caption"], "Reviewed safely!")
        self.assertNotIn("Sam", str(visible))
        with closing(self.gallery.connect()) as db:
            self.assertEqual(db.execute("SELECT id FROM guest_expiry").fetchall(), [(first,)])
        self.assertEqual(self.client.get("/manage/image/" + first).status_code, 401)

    def test_revoke_pauses_access_immediately_and_personal_mode_ends_sessions(self):
        reviewer, secret = self.invite()
        self.activate(secret)
        key = self.guest()
        self.frame.mode("personal", self.owner)
        self.manage(status=409)
        self.assertEqual(self.client.get("/manage/staff/review").status_code, 401)
        self.login(reviewer["username"], status=401)
        self.frame.mode("business", self.owner)
        self.assertEqual(self.client.get("/manage/staff/review").status_code, 401)
        self.login(reviewer["username"])
        self.assertEqual(self.client.get("/manage/staff/review").status_code, 200)
        self.frame.mode("business")
        suffix = "/" + reviewer["id"]
        self.manage("DELETE", self.frame.admin, suffix=suffix, status=404)
        self.manage("DELETE", self.tv, suffix=suffix, status=403)
        self.manage("DELETE", suffix=suffix)
        self.assertFalse(self.manage()["reviewers"])
        path = "/manage/staff/review/" + key
        self.assertEqual(self.client.get(path).status_code, 401)
        self.assertEqual(self.client.delete(path).status_code, 401)
        self.assertEqual(self.client.post(path, json={"caption": "Late"}).status_code, 401)
        self.assertEqual(len(self.frame.queue(self.owner)), 1)
        self.login(reviewer["username"], status=401)

    def test_cookie_is_bound_to_the_session_and_owner_browser_is_blocked(self):
        reviewer, secret = self.invite()
        blocked = self.browser()
        blocked.cookies.set("ff24", secrets.token_urlsafe(32), domain="example.org", path="/manage/")
        self.assertEqual(blocked.post("/manage/staff/activate", json={
            "invitation": secret, "password": self.password}).status_code, 409)
        self.assertEqual(self.client.post("/manage/staff/activate", headers={"X-Frame": "portal"}, json={
            "invitation": secret, "password": self.password}).status_code, 403)
        self.activate(secret)
        self.login(reviewer["username"], blocked, status=409)
        path = "/manage/staff/review"
        self.assertEqual(self.client.get(path, headers={"X-Frame": "portal"}).status_code, 403)
        self.assertEqual(self.client.get(path, headers={"X-Review-Context": "stale"}).status_code, 412)
        key = self.guest()
        self.assertEqual(self.client.delete(path + "/" + key, headers={"X-Review-Context": ""}).status_code, 412)
        self.assertEqual(self.client.get(path).json()["pending"][0]["id"], key)

    def test_expired_and_cancelled_invites_cannot_establish_credentials(self):
        self.manage("POST", self.tv, status=403, json={"name": "Sam"})
        self.manage("POST", status=400, json={"name": "   "})
        reviewer, secret = self.invite()
        self.manage("POST", status=409, json={"name": " sam "})
        self.manage("DELETE", suffix="/" + reviewer["id"])
        self.assertEqual(self.client.post("/manage/staff/activate", json={
            "invitation": secret, "password": self.password}).status_code, 409)
        reviewer, secret = self.invite()
        with patch("pilot.staff.now", return_value=reviewer["expires"]):
            self.assertEqual(self.manage()["reviewers"][0]["state"], "expired")
            self.assertEqual(self.client.post("/manage/staff/activate", json={
                "invitation": secret, "password": self.password}).status_code, 409)
        self.login(reviewer["username"], status=401)

    def test_session_expiry_and_authentication_limit(self):
        reviewer, secret = self.invite()
        with patch("pilot.staff.now", return_value=reviewer["expires"] - 30) as clock:
            self.activate(secret)
            clock.return_value += 8 * 3600
            self.assertEqual(self.client.get("/manage/staff/review").status_code, 401)
        for _ in range(25):
            result = self.client.post("/manage/staff/activate", json={
                "invitation": secrets.token_urlsafe(32), "password": self.password})
            if result.status_code == 429:
                break
        self.assertEqual(result.status_code, 429)

    def test_only_unlinked_household_reset_invalidates_reviewers_and_pending_links(self):
        reviewer, secret = self.invite()
        self.activate(secret)
        _, pending = self.invite("Kim")
        home = self.frame.request("/manage/account").json()["homes"][1]["id"]
        reset = "/manage/homes/" + home + "/reset"
        self.frame.request(reset, "POST", status=409)
        self.frame.request("/manage/slides", who=self.tv)
        self.assertEqual(self.client.get("/manage/staff/session").status_code, 200)
        self.assertEqual(len(self.manage()["reviewers"]), 2)
        device, = self.frame.request("/manage/account", who=self.owner).json()["devices"]
        self.frame.request("/manage/devices/" + device["id"], "DELETE", self.owner)
        replacement = self.frame.request(reset, "POST").json()["code"]
        self.assertFalse(self.manage(who=bearer(replacement))["reviewers"])
        self.assertEqual(self.client.get("/manage/staff/session").status_code, 401)
        self.assertEqual(self.client.post("/manage/staff/activate", json={
            "invitation": pending, "password": self.password}).status_code, 409)
        self.login(reviewer["username"], status=401)

    def test_revocation_during_activation_cannot_recreate_a_login(self):
        reviewer, secret = self.invite()
        started, resume = threading.Event(), threading.Event()
        verifier = accounts.verifier

        def slow_hash(password, salt):
            started.set()
            self.assertTrue(resume.wait(10))
            return verifier(password, salt)

        with patch.object(accounts, "verifier", side_effect=slow_hash), ThreadPoolExecutor(1) as pool:
            result = pool.submit(self.client.post, "/manage/staff/activate",
                                 json={"invitation": secret, "password": self.password})
            try:
                self.assertTrue(started.wait(5))
                self.manage("DELETE", suffix="/" + reviewer["id"])
            finally:
                resume.set()
            self.assertEqual(result.result(timeout=10).status_code, 409)
        self.assertFalse(self.manage()["reviewers"])
        self.login(reviewer["username"], status=401)

    def test_reviewer_login_survives_restart_but_a_new_shift_ends_the_previous_one(self):
        reviewer, secret = self.invite()
        self.activate(secret)
        key = self.guest()
        with TestClient(self.frame.f.build(), base_url="https://example.org",
                        headers={"X-Frame": "review"}) as client:
            client.cookies.set("ff_review", self.client.cookies["ff_review"],
                               domain="example.org", path="/manage/staff/")
            self.assertEqual(client.get("/manage/staff/session").json()["name"], "Sam")
            self.login(reviewer["username"], client)
            self.assertEqual(client.get("/manage/staff/review").json()["pending"][0]["id"], key)
            self.assertEqual(self.client.get("/manage/staff/review").status_code, 401)

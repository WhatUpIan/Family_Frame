"""Owner access holds on disposable households, with no real deliveries."""
import secrets
import sqlite3
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from unittest.mock import patch

from fastapi.testclient import TestClient

import test_security
import test_upgrade
from pilot import accounts, media
from test_upgrade import bearer


class OwnerHold(unittest.TestCase):
    def setUp(self):
        self.f = test_upgrade.InPlace()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.app = self.f.build()
        self.admin = self.f.admin
        self.c = self.client()
        self.login = dict(email="owner@example.org", password=secrets.token_urlsafe(20))

    def client(self, app=None):
        client = TestClient(app or self.app, base_url="https://example.org/manage/", headers={"X-Frame": "portal"})
        self.addCleanup(client.close)
        return client

    def enroll(self, **options):
        data = dict(name="Bay", number=self.f.other, **options)
        result = self.c.post("homes", headers=self.admin, json=data).raise_for_status().json()
        self.home = self.c.get("account", headers=self.admin).json()["homes"][-1]["id"]
        self.url = f"admin/customers/{self.home}/hold"
        return result

    def change(self, held, revision):
        result = self.c.put(self.url, headers=self.admin, json=dict(held=held, revision=revision))
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json(), dict(held=held, revision=revision+1))

    def pair(self, owner):
        pair = self.c.post("pair/start").json()
        self.c.post("pair/approve", headers=owner, json=dict(code=pair["code"], name="Lobby")).raise_for_status()
        return bearer(self.c.post("pair/poll", headers=bearer(pair["secret"])).json()["token"])

    def test_hold_revokes_only_owner_sessions_and_preserves_login_and_saved_key(self):
        code = self.enroll()["code"]
        self.c.post("login", json={"password": code}).raise_for_status()
        recovery = self.c.post("register", json=self.login).raise_for_status().json()["recovery"]
        second, operator = self.client(), self.client()
        second.post("login", json=self.login).raise_for_status()
        operator.post("login", json={"password": self.f.password}).raise_for_status()
        self.change(True, 0)
        for c in (self.c, second):
            self.assertEqual(c.get("profile").status_code, 401)
            self.assertEqual(c.post("security/recovery", json={"current": self.login["password"]}).status_code, 401)
        self.assertEqual(operator.get("account").json()["role"], "admin")
        restarted = self.client(self.f.build())
        self.assertEqual(restarted.post("login", json=self.login).status_code, 403)
        reset = dict(self.login, key=recovery, password=secrets.token_urlsafe(20))
        self.assertEqual(restarted.post("recover", json=reset).status_code, 403)
        self.assertFalse(restarted.cookies.get("ff24"))
        self.change(False, 1)
        self.assertEqual(self.c.get("profile").status_code, 401)
        restarted.post("login", json=self.login).raise_for_status()
        restarted.post("recover", json=reset).raise_for_status()
        self.assertEqual(restarted.get("profile").json()["context"], self.home)

    def test_hold_during_password_verification_keeps_other_household_signed_in(self):
        code = self.enroll()["code"]
        self.c.post("login", json={"password": code}).raise_for_status()
        self.c.post("register", json=self.login).raise_for_status()
        other = self.client()
        duplicate = dict(name="Bay", number="+12025550194")
        second = other.post("homes", headers=self.admin, json=duplicate).json()["code"]
        other.post("login", json={"password": second}).raise_for_status()
        verifier = accounts.verifier

        def pause_during_hash(password, salt):
            self.change(True, 0)
            return verifier(password, salt)

        with patch.object(accounts, "verifier", side_effect=pause_during_hash):
            self.assertEqual(other.post("login", json=self.login).status_code, 403)
        self.assertEqual(other.get("account").json()["number"], duplicate["number"])
        self.assertEqual(self.c.get("account").status_code, 401)

    def test_old_owner_code_cannot_manage_while_paired_screen_and_mms_continue(self):
        code = self.enroll()["code"]
        owner = bearer(code)
        self.c.post("login", json={"password": code}).raise_for_status()
        tv = self.pair(owner)
        self.c.put("senders", headers=owner, json=dict(name="Pat", number=self.f.sender)).raise_for_status()
        page = self.c.get("family", headers=owner).json()
        agreement = dict(context=page["context"], version=page["version"])
        self.c.post("family/agree", headers=owner, json=agreement).raise_for_status()
        self.change(True, 0)
        for path in ("account", "slides", "family", "displays", "plan"):
            self.assertEqual(self.c.get(path, headers=owner).status_code, 403, path)
        self.assertEqual(self.c.post("login", json={"password": code}).status_code, 403)
        self.assertEqual(self.c.post("register", json=self.login).status_code, 401)
        self.assertEqual(self.c.put("mode", headers=owner, json={"mode": "business"}).status_code, 403)
        self.assertEqual(self.c.post("roku", headers=owner).status_code, 403)
        with closing(TestClient(self.app)) as webhook, patch("pilot.media.fetch", return_value=b"image"), \
                patch("pilot.media.normalize", return_value=b"image"):
            self.f.send(webhook, self.f.other)
            self.assertTrue(media.Gallery(self.f.root/"households-v2"/self.home).process())
            self.assertEqual(webhook.get("/feed", headers=self.f.tv).status_code, 200)
        photo, = self.c.get("slides", headers=tv).raise_for_status().json()["photos"]
        self.assertEqual(self.c.get("image/"+photo["id"], headers=tv).content, b"image")
        self.change(False, 1)
        self.assertTrue(self.c.get("family", headers=owner).json()["agreed"])
        self.c.post("login", json={"password": code}).raise_for_status()
        self.assertEqual(len(self.c.get("account").json()["devices"]), 1)

    def test_unclaimed_invitation_is_blocked_without_consuming_it(self):
        invitation = dict(name="Pat", method="link", request_id=secrets.token_hex(16))
        token = self.enroll(invite=invitation)["message"].split("#invite=")[1]
        body = dict(self.login, invitation=token)
        self.change(True, 0)
        invitation["request_id"] = secrets.token_hex(16)
        base = "homes/"+self.home
        self.assertEqual(self.c.post(base+"/invite", headers=self.admin, json=invitation).status_code, 403)
        self.assertEqual(self.c.post(base+"/reset", headers=self.admin).status_code, 403)
        self.assertEqual(self.c.post("activate", json=body).status_code, 403)
        self.assertFalse(self.c.cookies.get("ff24"))
        self.change(False, 1)
        self.c.post("activate", json=body).raise_for_status()
        self.assertEqual(self.c.get("profile").json()["email"], self.login["email"])

    def test_business_reviewers_and_their_invitations_remain_independent(self):
        owner = bearer(self.enroll(mode="business")["code"])

        def invite(name):
            link = self.c.post("business/reviewers", headers=owner, json=dict(name=name)).json()["link"]
            return link.split("#invite=")[1]

        def activate(token):
            staff = self.client()
            staff.headers["X-Frame"] = "review"
            body = dict(invitation=token, password=secrets.token_urlsafe(20))
            active = staff.post("staff/activate", json=body).raise_for_status().json()
            staff.headers["X-Review-Context"] = active["context"]
            return staff

        first = activate(invite("Sam"))
        pending = invite("Pat")
        self.change(True, 0)
        for staff in (first, activate(pending)):
            staff.get("staff/review").raise_for_status()
            self.assertEqual(staff.put(self.url, json=dict(held=False, revision=1)).status_code, 401)
        self.change(False, 1)
        self.assertEqual(len(self.c.get("business/reviewers", headers=owner).json()["reviewers"]), 2)

    def test_admin_only_strict_request_and_protected_accounts(self):
        owner = bearer(self.enroll()["code"])
        body = dict(held=True, revision=0)
        for auth, status in (({}, 401), (owner, 403), (self.pair(owner), 403)):
            self.assertEqual(self.c.put(self.url, headers=auth, json=body).status_code, status)
        for name, status in (("admin", 403), ("original", 403), ("unknown", 404)):
            result = self.c.put(f"admin/customers/{name}/hold", headers=self.admin, json=body)
            self.assertEqual(result.status_code, status)
        for change in (dict(held=1), dict(held="false"), dict(revision=True), dict(revision=-1),
                       dict(revision="0"), dict(revision=2**65), dict(home="original")):
            self.assertEqual(self.c.put(self.url, headers=self.admin, json=body | change).status_code, 422)
        self.c.get("account", headers=owner).raise_for_status()
        self.c.get("account?mine=true", headers=self.admin).raise_for_status()

    def test_concurrent_writes_stale_tabs_and_history_failure_are_atomic(self):
        code = self.enroll()["code"]
        self.c.post("login", json={"password": code}).raise_for_status()
        body = dict(held=True, revision=0)

        def hold():
            return self.c.put(self.url, headers=self.admin, json=body)

        with patch("pilot.admin_history.record", side_effect=sqlite3.OperationalError("private detail")):
            failure = hold()
        self.assertEqual(failure.status_code, 503)
        self.assertNotIn("private detail", failure.text)
        self.c.get("account").raise_for_status()
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sorted(pool.map(lambda _: hold().status_code, range(2))), [200, 409])
        self.assertEqual(self.c.put(self.url, headers=self.admin, json=dict(held=False, revision=0)).status_code, 409)
        self.assertEqual(self.c.get("account", headers=bearer(code)).status_code, 403)
        self.change(False, 1)
        self.assertEqual(hold().status_code, 409)
        unchanged = dict(held=False, revision=2)
        self.assertEqual(self.c.put(self.url, headers=self.admin, json=unchanged).json(), unchanged)
        events = self.c.get("admin/history?home="+self.home, headers=self.admin).json()["events"]
        self.assertEqual([event["kind"] for event in events],
                         ["Owner access restored", "Owner access held", "Household enrolled"])

    def test_operator_is_rechecked_when_a_different_login_replaces_the_cookie(self):
        code = self.enroll()["code"]
        self.c.post("login", json={"password": self.f.password}).raise_for_status()
        session = accounts.session

        def replace(db, request, digest):
            user = session(db, request, digest)
            self.c.post("login", json={"password": code}).raise_for_status()
            return user

        with patch.object(accounts, "session", side_effect=replace):
            result = self.c.put(self.url, headers={"X-Frame-Context": "admin"}, json=dict(held=True, revision=0))
        self.assertEqual(result.status_code, 401)
        self.c.get("account", headers=bearer(code)).raise_for_status()


class RecoveryHold(unittest.TestCase):
    def test_assistance_and_email_requests_respect_hold_without_disclosure(self):
        fixture = test_security.AccountSecurity()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        admin, path, body = fixture.organizer()
        outbox = fixture.mailbox()
        fixture.enable_recovery(outbox)
        home = path.rsplit("/", 1)[1]
        url = f"admin/customers/{home}/hold"
        fixture.email_request().raise_for_status()
        original = fixture.code(outbox[-1])
        admin.put(url, json=dict(held=True, revision=0)).raise_for_status()
        self.assertEqual(admin.post(path, json=body).status_code, 409)
        # Exceed the per-minute cooldown so it cannot mask a delivery during a hold.
        with patch("time.time", return_value=time.time()+61):
            self.assertEqual(fixture.email_request().content, fixture.email_request("unknown@example.org").content)
        self.assertEqual(len(outbox), 2)
        admin.put(url, json=dict(held=False, revision=1)).raise_for_status()
        reset = dict(fixture.login, key=original, confirm=fixture.login["password"])
        self.assertEqual(fixture.c.post("recover", json=reset).status_code, 400)
        code = admin.post(path, json=body).raise_for_status().json()["code"]
        admin.delete(path).raise_for_status()
        admin.delete(path).raise_for_status()
        events = admin.get("admin/history?home="+home).json()["events"]
        self.assertEqual([e["kind"] for e in events[:3]],
                         ["Owner recovery code canceled", "Owner recovery code issued", "Owner access restored"])
        for private in (code, original, body["current"], body["email"]):
            self.assertNotIn(private, str(events))

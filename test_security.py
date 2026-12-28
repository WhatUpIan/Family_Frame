"""Account controls and recovery against isolated frames. No external deliveries."""
import base64
import os
import re
import secrets
import sqlite3
import ssl
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

from pilot import accounts
from test_upgrade import bearer


MAIL = dict(FRAME_EMAIL_RECOVERY="true", FRAME_SMTP_HOST="smtp.example.org",
            FRAME_SMTP_USER="example", FRAME_SMTP_PASSWORD="fake-smtp-secret",
            FRAME_SMTP_FROM="accounts@example.org")


class AccountSecurity(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.registry = Path(root)/"households-v2"/"pilot.sqlite"
        self.admin = secrets.token_urlsafe(24)
        public = Ed25519PrivateKey.generate().public_key().public_bytes_raw()
        self.enterContext(patch.dict(os.environ, dict(
            FRAME_DIR=root, FRAME_PASSWORD=self.admin, TELNYX_PUBLIC_KEY=base64.b64encode(public).decode(),
            TELNYX_NUMBER="+12025550190", FAMILY="+12025550198=Test", RAILWAY_PUBLIC_DOMAIN="example.org"
        ), clear=True))
        import main
        self.build = main.build
        self.app = self.build()
        self.c = self.client()
        self.enroll = dict(name="Holiday", number="+12025550192")
        self.login = dict(email="river@example.org", password=secrets.token_urlsafe(18), remember=True)
        self.current = {"current": self.login["password"]}

    def client(self, app=None):
        client = TestClient(app or self.app, base_url="https://example.org/manage/", headers={"X-Frame":"portal"})
        self.addCleanup(client.close)
        return client

    def enroll_household(self):
        code = self.c.post("homes", headers=bearer(self.admin), json=self.enroll).raise_for_status().json()["code"]
        self.c.post("login", json={"password":code}).raise_for_status()

    def register(self):
        self.enroll_household()
        data = dict(self.login, confirm=self.login["password"])
        return self.c.post("register", json=data).raise_for_status().json()["recovery"]

    def other_browser(self):
        second = self.client()
        second.post("login", json=self.login).raise_for_status()
        return second

    def tv(self):
        pair = self.c.post("pair/start").raise_for_status().json()
        self.c.post("pair/approve", json={"code":pair["code"], "name":"Kitchen"}).raise_for_status()
        return bearer(self.c.post("pair/poll", headers=bearer(pair["secret"])).raise_for_status().json()["token"])

    def mailbox(self, port=465, offline=False, response_finished=None):
        """Exercise the actual SMTP adapter and inspect its output, never open a socket."""
        self.enterContext(patch.dict(os.environ, dict(MAIL, FRAME_SMTP_PORT=str(port))))
        outbox = []
        class Transport:
            def __init__(self, host, chosen, *, timeout, context=None):
                if host != "smtp.example.org" or chosen != port or not 0 < timeout < 30:
                    raise AssertionError("Unexpected mail host or timeout")
                self.context = context

            def __enter__(self):
                return self

            def __exit__(self,*args):
                return False

            def starttls(self, *, context):
                self.context = context

            def login(self, user, password):
                if not self.context or not self.context.check_hostname or self.context.verify_mode != ssl.CERT_REQUIRED:
                    raise AssertionError("SMTP credentials sent without verified TLS")
                if (user,password) != ("example","fake-smtp-secret"):
                    raise AssertionError("Unexpected SMTP credentials")
                if offline:
                    raise OSError("private server detail fake-smtp-secret")

            def send_message(self, message, from_addr, to_addrs):
                if [from_addr,to_addrs] != [MAIL["FRAME_SMTP_FROM"],[str(message["To"])]]:
                    raise AssertionError("Unexpected mail recipients")
                if response_finished and "reset" in message["Subject"] and not response_finished.wait(timeout=2):
                    raise AssertionError("A public response must not wait on SMTP")
                outbox.append(message)
                return {}
        self.enterContext(patch("smtplib.SMTP_SSL",Transport))
        self.enterContext(patch("smtplib.SMTP",Transport))
        return outbox

    def code(self, message):
        self.assertEqual(message["To"],self.login["email"])
        text = message.get_content()
        self.assertNotIn("https://",text)
        self.assertNotIn(self.login["password"],text)
        found = re.findall(r"(?m)^([A-Za-z0-9_-]{32})$",text)
        self.assertEqual(len(found),1)
        token = found[0]
        self.assertNotIn(token.encode(),self.registry.read_bytes())
        return token

    def enable_recovery(self, outbox):
        self.c.post("security/email/send",json=self.current).raise_for_status()
        verify = self.code(outbox[-1])
        self.c.post("security/email/confirm",json=dict(code=verify)).raise_for_status()
        self.assertTrue(self.c.get("security").json()["verified"])

    def email_request(self, email=None, client=None):
        return (client or self.client()).post("security/email/request",
                                             json={"email":email or self.login["email"]})

    def test_password_confirmation_preserves_unclaimed_invitation_and_recovery_key(self):
        invite = dict(name="Sam", cell="+12025550193", method="messages", request_id=secrets.token_hex(16))
        result = self.c.post("homes", headers=bearer(self.admin), json=dict(self.enroll, invite=invite))
        token = result.raise_for_status().json()["message"].split("#invite=")[1]
        activation = dict(self.login, invitation=token, confirm="wrong")
        self.assertEqual(self.c.post("activate", json=activation).status_code, 400)
        activation["confirm"] = self.login["password"]
        key = self.c.post("activate", json=activation).raise_for_status().json()["recovery"]
        data = dict(self.login, key=key, confirm="wrong")
        self.assertEqual(self.c.post("recover", json=data).status_code, 400)
        data["confirm"] = self.login["password"]
        self.c.post("recover", json=data).raise_for_status()

    def test_cookie_session_and_current_password_required_without_breaking_legacy_registration(self):
        self.enroll_household()
        self.assertEqual(self.c.post("register", json=dict(self.login, confirm="wrong")).status_code, 400)
        self.assertEqual(self.c.post("security/recovery", json=self.current).status_code, 409)
        self.c.post("register", json=self.login).raise_for_status()  # legacy client
        tv = self.tv()
        old = self.c.cookies["ff24"]
        for endpoint in ("security/recovery","security/sessions","security/password"):
            data = self.current
            if endpoint.endswith("password"):
                new = secrets.token_urlsafe(20)
                data = dict(self.current, password=new, confirm=new)
            self.assertEqual(self.c.post(endpoint, json=data, headers=tv).status_code, 403)
            self.assertEqual(self.c.post(endpoint, json=data, headers=bearer(self.admin)).status_code, 403)
            self.assertEqual(self.c.post(endpoint, json=data, headers={"X-Frame-Context":"other"}).status_code, 412)
            self.assertEqual(self.c.post(endpoint, json=dict(data,current="wrong")).status_code, 400)
            self.assertEqual(self.c.post(endpoint, json=data, headers={"X-Frame":""}).status_code, 403)
        self.assertEqual(self.c.cookies["ff24"], old)
        self.assertEqual(self.c.get("profile").json()["email"], self.login["email"])
        self.assertEqual(self.c.get("security", headers=tv).status_code, 403)
        self.assertEqual(self.client().get("security").status_code, 401)

    def test_change_password_rechecks_current_password_and_revokes_other_browsers_only(self):
        key = self.register()
        tv, second = self.tv(), self.other_browser()
        old = self.c.cookies["ff24"]
        info = self.c.get("security")
        self.assertEqual(info.status_code, 200)
        before = info.json()
        self.assertEqual(before["other_sessions"], 1)
        new = secrets.token_urlsafe(24)
        data = dict(self.current, password=new, confirm=new)
        for invalid in (dict(data,confirm="wrong"),dict(data,password="short",confirm="short"),
                        dict(data,password=self.login["password"],confirm=self.login["password"])):
            self.assertEqual(self.c.post("security/password",json=invalid).status_code,400)
        self.assertEqual(second.get("profile").status_code,200)
        result = self.c.post("security/password", json=data).raise_for_status()
        for flag in ("HttpOnly","Secure","SameSite=lax","Path=/manage/","Max-Age="):
            self.assertIn(flag, result.headers["set-cookie"])
        self.assertNotEqual(self.c.cookies["ff24"],old)
        self.assertEqual(self.c.get("profile", headers={"Cookie":"ff24="+old}).status_code,401)
        self.assertEqual(second.get("profile").status_code,401)
        after = self.c.get("security").raise_for_status().json()
        self.assertEqual(after["expires"],before["expires"])
        self.assertEqual(after["other_sessions"],0)
        self.assertEqual(second.post("login", json=self.login).status_code,401)
        second.post("login",json=dict(self.login,password=new)).raise_for_status()
        self.c.get("slides", headers=tv).raise_for_status()
        self.c.post("recover", json=dict(self.login,key=key)).raise_for_status()

    def test_rotate_key_and_revoke_others_keep_tvs_and_unrelated_principals(self):
        key = self.register()
        tv, second = self.tv(), self.other_browser()
        admin = self.client()
        admin.post("login",json={"password":self.admin}).raise_for_status()
        before = self.c.cookies["ff24"]
        result = self.c.post("security/sessions",json=self.current)
        self.assertEqual(result.status_code,200)
        self.assertEqual(result.json()["revoked"],1)
        self.assertNotEqual(self.c.cookies["ff24"],before)
        self.assertEqual(second.get("profile").status_code,401)
        second.post("login",json=self.login).raise_for_status()
        new = self.c.post("security/recovery",json=self.current).raise_for_status().json()["recovery"]
        self.assertNotEqual(new,key)
        self.assertEqual(second.get("profile").status_code,401)
        self.assertEqual(admin.get("account").json()["role"],"admin")
        self.assertEqual(self.c.post("recover",json=dict(self.login,key=key)).status_code,400)
        fresh = self.client(self.build())
        fresh.post("recover",json=dict(self.login,key=new)).raise_for_status()
        self.assertEqual(fresh.post("recover",json=dict(self.login,key=new)).status_code,400)
        fresh.get("slides",headers=tv).raise_for_status()
        self.assertEqual(self.c.get("profile").status_code,401)

    def test_simultaneous_password_changes_only_one_session_can_commit(self):
        self.register()
        other = self.other_browser()
        self.assertEqual(self.c.get("security").status_code,200)
        # Both requests finish checking the original password before either can commit.
        barrier = threading.Barrier(2)
        original = accounts.verifier
        def verify(password,salt):
            value = original(password,salt)
            if password == self.login["password"]:
                barrier.wait(timeout=10)
            return value
        choices = [secrets.token_urlsafe(16) for _ in range(2)]
        def change(client,password):
            return client.post("security/password", json=dict(self.current,password=password,confirm=password))
        with patch.object(accounts,"verifier",side_effect=verify), ThreadPoolExecutor(2) as workers:
            responses = list(workers.map(change,[self.c,other],choices))
        self.assertEqual(sorted(r.status_code for r in responses),[200,401])
        for response,password in zip(responses,choices):
            attempt = self.client().post("login",json=dict(self.login,password=password))
            self.assertEqual(attempt.status_code,200 if response.is_success else 401)
        with closing(sqlite3.connect(self.registry)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM sessions").fetchone()[0],2)

    def test_email_recovery_off_without_explicit_complete_tls_provider(self):
        self.register()
        self.assertEqual(self.c.get("security/options").status_code,200)
        self.assertFalse(self.c.get("security/options").json()["email"])
        outbox = self.mailbox()
        for missing in ("FRAME_EMAIL_RECOVERY","FRAME_SMTP_HOST","FRAME_SMTP_USER",
                        "FRAME_SMTP_PASSWORD","FRAME_SMTP_FROM","FRAME_SMTP_PORT"):
            with patch.dict(os.environ,{missing:"25" if missing=="FRAME_SMTP_PORT" else ""}):
                self.assertFalse(self.c.get("security/options").json()["email"])
                self.assertEqual(self.c.post("security/email/send",json=self.current).status_code,409)
                self.email_request().raise_for_status()
        self.assertFalse(outbox)

    def test_only_explicitly_verified_logins_can_use_email_recovery(self):
        outbox = self.mailbox()
        recovery = self.register()
        old_session = self.c.cookies["ff24"]
        unknown = self.email_request("nobody@example.org")
        self.assertEqual(unknown.status_code,200)
        self.assertEqual(self.email_request().content,unknown.content)
        self.assertFalse(outbox)
        self.assertFalse(self.c.get("security").json()["verified"])
        self.assertEqual(self.c.post("security/email/send",json={"current":"wrong"}).status_code,400)
        self.c.post("security/email/send",json=self.current).raise_for_status()
        self.assertEqual(len(outbox),1)
        verification = self.code(outbox[0])
        self.assertEqual(self.c.post("security/email/send",json=self.current).status_code,429)
        other = self.other_browser()
        self.assertEqual(other.post("security/email/confirm",json={"code":verification}).status_code,400)
        self.assertEqual(self.c.post("recover",json=dict(self.login,key=verification)).status_code,400)
        self.c.post("security/email/confirm",json={"code":verification}).raise_for_status()
        self.assertEqual(self.c.post("security/email/confirm",json={"code":verification}).status_code,400)
        self.assertTrue(self.c.get("security").json()["verified"])
        restarted = self.client(self.build())
        result = self.email_request(self.login["email"].upper(), restarted)
        self.assertEqual((result.status_code,result.content),(unknown.status_code,unknown.content))
        self.assertEqual(self.email_request().content,unknown.content)
        self.assertEqual(len(outbox),2)  # one verification, one reset even after another request
        code = self.code(outbox[-1])
        self.assertNotIn(code,result.text)
        new = secrets.token_urlsafe(20)
        body = dict(self.login,key=code,password=new,confirm=new)
        self.assertEqual(restarted.post("recover",json=dict(body,confirm="wrong")).status_code,400)
        restarted.post("recover",json=body).raise_for_status()
        self.assertEqual(other.get("profile").status_code,401)
        self.assertEqual(self.c.get("profile",headers={"Cookie":"ff24="+old_session}).status_code,401)
        self.assertEqual(restarted.post("recover",json=body).status_code,400)
        self.assertEqual(restarted.post("recover",json=dict(body,key=recovery)).status_code,400)
        self.assertEqual(restarted.post("login",json=self.login).status_code,401)
        restarted.post("login",json=dict(self.login,password=new)).raise_for_status()

    def test_email_expiry_and_turning_off_recovery_invalidate_codes(self):
        outbox = self.mailbox(port=587)
        key = self.register()
        self.assertEqual(self.c.post("security/email/send",json=self.current).status_code,200)
        old = self.code(outbox[-1])
        now = time.time()
        with patch("time.time",return_value=now+901):
            self.assertEqual(self.c.post("security/email/confirm",json={"code":old}).status_code,400)
            self.enable_recovery(outbox)
            self.email_request().raise_for_status()
            reset = self.code(outbox[-1])
        with patch("time.time",return_value=now+1802):
            body = dict(self.login,confirm=self.login["password"],key=reset)
            self.assertEqual(self.c.post("recover",json=body).status_code,400)
            self.email_request().raise_for_status()
            body.update(key=self.code(outbox[-1]))
            self.c.post("security/email/disable",json=self.current).raise_for_status()
            self.assertFalse(self.c.get("security").json()["verified"])
            self.assertEqual(self.c.post("recover",json=body).status_code,400)
            self.c.post("recover",json=dict(body,key=key)).raise_for_status()

    def test_simultaneous_email_code_redeems_only_once(self):
        outbox = self.mailbox()
        self.register()
        self.assertEqual(self.c.get("security/options").status_code,200)
        self.enable_recovery(outbox)
        self.email_request().raise_for_status()
        token = self.code(outbox[-1])
        def reset(password):
            return self.client().post("recover",json=dict(self.login,key=token,password=password,confirm=password))
        with ThreadPoolExecutor(2) as workers:
            results = list(workers.map(reset,[secrets.token_urlsafe(20),secrets.token_urlsafe(20)]))
        self.assertEqual(sorted(r.status_code for r in results),[200,400])

    def test_rotation_and_organizer_reset_invalidate_email_recovery(self):
        outbox = self.mailbox()
        self.register()
        self.assertEqual(self.c.get("security/options").status_code,200)
        self.enable_recovery(outbox)
        self.email_request().raise_for_status()
        body = dict(self.login,confirm=self.login["password"],key=self.code(outbox[-1]))
        self.c.post("security/recovery",json=self.current).raise_for_status()
        self.assertEqual(self.c.post("recover",json=body).status_code,400)
        admin = bearer(self.admin)
        home = self.c.get("account",headers=admin).json()["homes"][1]["id"]
        code = self.c.post("homes/"+home+"/reset",headers=admin).json()["code"]
        self.c.post("login",json={"password":code}).raise_for_status()
        self.c.post("register",json=self.login).raise_for_status()
        self.assertFalse(self.c.get("security").json()["verified"])

    def test_mail_failure_never_discloses_server_details_or_changes_access(self):
        outbox = self.mailbox(offline=True)
        key = self.register()
        result = self.c.post("security/email/send",json=self.current)
        self.assertEqual(result.status_code,503)
        self.assertNotIn("fake-smtp-secret",result.text)
        self.assertFalse(self.c.get("security").json()["pending"])
        self.assertFalse(outbox)
        self.c.post("recover",json=dict(self.login,key=key)).raise_for_status()

    def organizer(self):
        self.register()
        admin = self.client()
        admin.post("login",json={"password":self.admin}).raise_for_status()
        name = admin.get("account").json()["homes"][1]["id"]
        registration = dict(email="organizer@example.org", password=secrets.token_urlsafe(20))
        admin.post("register",json=registration).raise_for_status()
        return admin, "security/assist/"+name, dict(email=self.login["email"],current=registration["password"])

    def test_assisted_recovery_waits_for_redemption_and_preserves_tvs_and_login(self):
        admin, path, body = self.organizer()
        device = self.tv()
        before = self.c.get("account").json()
        outbox = self.mailbox()
        response = admin.post(path,json=body).raise_for_status()
        code = response.json()["code"]
        self.assertNotIn(code.encode(),self.registry.read_bytes())
        self.assertIn("no-store",response.headers["cache-control"])
        self.assertEqual(outbox,[])
        self.assertEqual(self.c.get("account").json(),before)
        self.assertEqual(admin.post(path,json=body).status_code,429)
        client = self.client()
        new = secrets.token_urlsafe(20)
        reset = dict(self.login,key=code,password=new,confirm=new)
        self.assertEqual(client.post("recover",json=dict(reset,email="wrong@example.org")).status_code,400)
        self.assertEqual(client.post("recover",json=reset).status_code,200)
        self.assertEqual(client.post("recover",json=reset).status_code,400)
        self.assertEqual(self.c.get("profile").status_code,401)
        self.assertEqual(client.get("account").json(),before)
        self.assertEqual(client.get("profile").json()["email"],self.login["email"])
        self.assertEqual(self.client().post("login",json=self.login).status_code,401)
        self.assertEqual(self.client().get("feed",headers=device).status_code,200)
        self.assertEqual(admin.get("profile").json()["context"],"admin")

    def test_assisted_recovery_requires_confirmed_organizer_session_and_known_member(self):
        admin, path, body = self.organizer()
        self.assertEqual(self.c.post(path,json=body).status_code,403)
        self.assertEqual(self.client().post(path,headers=bearer(self.admin),json=body).status_code,403)
        self.assertEqual(admin.post(path,json=dict(body,current="wrong")).status_code,400)
        self.assertEqual(admin.post(path,json=dict(body,email="wrong@example.org")).status_code,400)
        for other in ("original","admin","unused"):
            self.assertEqual(admin.post("security/assist/"+other,json=body).status_code,400)
        code = admin.post(path,json=body).raise_for_status().json()["code"]
        self.assertEqual(self.c.delete(path).status_code,403)
        admin.delete(path).raise_for_status()
        self.assertEqual(self.client().post("recover",json=dict(self.login,key=code,confirm=self.login["password"])).status_code,400)
        self.assertTrue(self.c.get("profile").is_success)

    def test_unused_organizer_code_expires_and_sign_out_cancels_it(self):
        from pilot import security
        admin, path, body = self.organizer()
        key = admin.post(path,json=body).raise_for_status().json()["code"]
        reset = dict(self.login,key=key,confirm=self.login["password"])
        with patch.object(security.time,"time",return_value=time.time()+901):
            self.assertEqual(self.client().post("recover",json=reset).status_code,400)
        admin.post("logout").raise_for_status()
        self.assertEqual(self.client().post("recover",json=reset).status_code,400)
        self.assertEqual(self.c.get("profile").status_code,200)

    def test_signed_in_user_can_sign_out_even_at_the_signin_limit(self):
        self.c.post("login",json={"password":self.admin}).raise_for_status()
        for _ in range(40):
            response = self.c.post("login",json={"password":"incorrect"})
        self.assertEqual(response.status_code,429)
        self.assertEqual(self.c.post("logout",headers={"X-Frame":""}).status_code,403)
        self.assertEqual(self.c.get("profile").status_code,200)
        self.c.post("logout",headers={"X-Frame-Context":"admin"}).raise_for_status()
        self.assertEqual(self.c.get("profile").status_code,401)

    def test_logout_of_a_stale_tab_cannot_sign_out_a_different_household(self):
        self.register()
        context = self.c.get("profile").json()["context"]
        self.c.post("login",json={"password":self.admin}).raise_for_status()
        result = self.c.post("logout",headers={"X-Frame-Context":context})
        self.assertEqual(result.status_code,412)
        self.assertEqual(self.c.get("account").json()["role"],"admin")
        self.c.post("logout",headers={"X-Frame-Context":"admin"}).raise_for_status()
        self.assertEqual(self.c.get("profile").status_code,401)

    def test_replacing_a_cookie_ends_only_that_session_after_success(self):
        outbox = self.mailbox()
        self.register()
        other = self.other_browser()
        old = {"Cookie":"ff24="+self.c.cookies["ff24"]}
        self.c.post("security/email/send",json=self.current).raise_for_status()
        self.assertTrue(outbox)
        self.assertEqual(self.c.post("login",json={"password":"invalid"}).status_code,401)
        self.assertTrue(self.c.get("security",headers=old).json()["pending"])
        self.c.post("login",json=self.login).raise_for_status()
        self.assertEqual(self.c.get("profile",headers=old).status_code,401)
        self.assertEqual(self.c.get("security").json()["other_sessions"],1)
        with closing(sqlite3.connect(self.registry)) as db:
            self.assertFalse(db.execute("SELECT 1 FROM email_codes").fetchone())
        replaced = {"Cookie":"ff24="+self.c.cookies["ff24"]}
        self.c.post("login",json={"password":self.admin}).raise_for_status()
        self.assertEqual(self.c.get("profile",headers=replaced).status_code,401)
        self.assertEqual(other.get("security").json()["other_sessions"],0)
        self.assertEqual(self.c.get("account").json()["role"],"admin")

    def test_email_requests_cannot_block_login_and_disallow_tv_credentials(self):
        self.register()
        body = {"email":self.login["email"]}
        tv = self.tv()
        self.assertEqual(self.c.post("security/email/request",json=body,headers=tv).status_code,403)
        caller = self.client()
        for _ in range(45):
            self.assertEqual(self.email_request(client=caller).status_code,200)
        caller.post("login",json=self.login).raise_for_status()
        caller.post("logout").raise_for_status()

    def test_email_delivery_independent_of_public_response_and_limited_per_day(self):
        sent = threading.Event()
        outbox = self.mailbox(response_finished=sent)
        self.register()
        self.enable_recovery(outbox)
        async def watch(scope,receive,send):
            async def forward(message):
                await send(message)
                if message["type"]=="http.response.body" and not message.get("more_body"):
                    sent.set()
            await self.app(scope,receive,forward)
        public = self.client(watch)
        now = time.time()
        for n in range(4):
            sent.clear()
            with patch("time.time",return_value=now+61*n):
                self.email_request(client=public).raise_for_status()
        self.assertEqual(len(outbox),4)  # one verification plus three allowed recoveries
        with patch("time.time",return_value=now+86401):
            self.email_request(client=public).raise_for_status()
        self.assertEqual(len(outbox),5)

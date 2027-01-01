"""Only a recent owner request lets one Amazon preview accept Personal terms."""
import datetime as dt
import hashlib
import secrets
import sqlite3
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from unittest.mock import patch

from fastapi.testclient import TestClient

import test_family_sharing
from test_upgrade import bearer


AMAZON = {"X-Framelee-Channel":"amazon"}
PREVIEW = AMAZON | {"X-Framelee-Family":"family-v1"}


class FamilyTV(unittest.TestCase):
    def setUp(self):
        self.owner = test_family_sharing.FamilySharing()
        self.owner.setUp()
        self.addCleanup(self.owner.doCleanups)
        self.store, self.f = self.owner.store, self.owner.f
        self.req, self.family = self.store.req, self.owner.family
        self.registry = self.f.root / "households-v2" / "pilot.sqlite"

    def status(self, who=None):
        page = self.req("/family?status_only=true", who=who).json()
        self.assertEqual(set(page), {"context","version","agreed","screens","invitations"})
        return page

    def start(self, headers=PREVIEW):
        result = self.req("/pair/start", "POST", headers)
        self.assertEqual(result.headers.get("X-Framelee-Channel"), "amazon")
        return result.json()

    def form(self, challenge, who=None, expect_remote=True):
        body = dict(code=challenge["code"], name="Den", mode="personal")
        detail = self.req("/pair/approve", "POST", who, 428, json=body).json()["detail"]
        self.assertIsInstance(detail, dict)
        page = self.family(who)
        self.assertEqual(detail, dict(context=page["context"], version="family-v1",
                                      rules=page["rules"], remote=expect_remote))
        return dict(body, context=detail["context"], version=detail["version"])

    def poll(self, challenge, status=200):
        result = self.req("/pair/poll", "POST", bearer(challenge["secret"]) | AMAZON, status)
        self.assertEqual(result.headers.get("X-Framelee-Channel"), "amazon")
        return result.json()

    def pending(self, who=None):
        challenge = self.start()
        body = dict(self.form(challenge, who), agreement="tv")
        grant = self.req("/pair/approve", "POST", who, json=body).json()
        self.assertRegex(grant.get("request",""), r"^[0-9a-f]{24}$")
        self.assertTrue(time.time() + 100 < grant["expires"] <= time.time() + 120)
        return challenge, grant

    def respond(self, credential, grant, action="accept", status=200):
        route = "/family/tv/"+grant["request"]+"/"+action
        result = self.req(route, "POST", credential, status)
        if credential.get("X-Framelee-Channel") == "amazon":
            self.assertEqual(result.headers.get("X-Framelee-Channel"), "amazon")
        if status == 200:
            self.assertEqual(result.json(), {"ok":True})

    def test_phone_saves_one_personal_agreement_across_pairings_without_selecting_photos(self):
        first = self.start()
        form = self.form(first)
        self.req("/pair/approve", "POST", status=428, json=dict(form, terms="2026-12"))
        self.req("/pair/approve", "POST", status=428, json=dict(form, agreement="phone", version="old"))
        self.req("/pair/approve", "POST", status=409, json=dict(form, agreement="phone", context="1"*32))
        self.assertFalse(self.status()["agreed"])
        self.assertEqual(self.poll(first), {"pending":True})
        self.req("/pair/approve", "POST", json=dict(form, agreement="phone"))
        self.assertTrue(self.status()["agreed"])
        for headers in (AMAZON, PREVIEW):
            challenge = self.start(headers)
            self.req("/pair/approve", "POST", json=dict(code=challenge["code"],name="Upstairs"))
            token = self.poll(challenge)["token"]
            self.assertEqual(self.store.photos(bearer(token)), [])
        linked = self.poll(first)
        self.assertEqual(set(linked), {"pending","token"})
        self.assertFalse(linked["pending"])
        self.assertEqual(self.store.photos(bearer(linked["token"])), [])
        other = bearer(self.req("/family-code","POST").json()["code"])
        self.form(self.start(), who=other)
        self.assertFalse(self.status(other)["agreed"])

    def test_legacy_phone_or_unchanged_terms_handshake_never_enables_remote_by_itself(self):
        legacy = self.store.pair()
        self.assertFalse(self.family()["agreed"])
        self.assertNotIn("familyAgreement", self.req("/slides", who=legacy|AMAZON).json())
        self.assertEqual(self.family()["screens"], [])
        challenge = self.start(AMAZON)
        form = self.form(challenge, expect_remote=False)
        self.req("/pair/approve", "POST", status=428, json=dict(form, agreement="tv"))
        self.req("/pair/approve", "POST", json=dict(form, agreement="phone"))
        self.assertTrue(self.status()["agreed"])
        self.assertNotIn("number", self.poll(challenge))
        self.assertEqual(self.status()["screens"], [])

    def test_pending_poll_has_no_device_or_access_until_owner_authorizes_that_one_preview(self):
        other = self.start()
        challenge, grant = self.pending()
        pending = bearer(challenge["secret"]) | PREVIEW
        self.assertEqual(self.poll(challenge), dict(pending=True, familyAgreement={
            "request":grant["request"],"version":"family-v1"}))
        self.assertNotIn("familyAgreement", self.poll(other))
        self.assertEqual(self.req("/account?mine=true").json()["devices"], [])
        with closing(sqlite3.connect(self.registry)) as users:
            # The 4.0 poll implementation only links a challenge with a home.
            self.assertEqual(users.execute("SELECT COUNT(*) FROM challenges WHERE home IS NOT NULL").fetchone()[0], 0)
            self.assertNotIn(challenge["secret"], "\n".join(users.iterdump()))
        page = self.status()
        self.assertFalse(page["agreed"])
        self.assertEqual(page["screens"], [dict(name="Den", pending=True, request=grant["request"],
                                                id=grant["request"], expires=grant["expires"])])
        for path in ("/slides","/family","/image/","/slide/"):
            self.req(path+(self.f.before[0][0][0] if path.endswith("/") else ""), who=pending, status=401)
        self.req("/pair/approve","POST",status=409,json=dict(code=challenge["code"],name="Duplicate"))
        for wrong in (bearer(other["secret"])|PREVIEW, self.store.pair()|PREVIEW, self.f.admin|PREVIEW,
                      bearer(grant["request"])|PREVIEW, bearer(challenge["secret"]),
                      pending|{"X-Framelee-Family":"old"}, pending|{"X-Framelee-Channel":"roku"}):
            self.respond(wrong, grant, status=403)
        self.assertFalse(self.status()["agreed"])
        self.respond(pending, grant)
        self.assertTrue(self.status()["agreed"])
        self.respond(pending, grant, status=403)
        tv = bearer(self.poll(challenge)["token"])
        self.poll(challenge, 410)
        self.assertEqual(self.store.photos(tv), [])
        self.req("/slide/"+self.f.before[0][0][0], who=tv, status=404)

    def test_pending_decline_expiry_or_owner_cancellation_requires_a_new_code(self):
        for event in ("decline","expire","cancel"):
            with self.subTest(event=event):
                challenge, grant = self.pending()
                secret = bearer(challenge["secret"]) | PREVIEW
                if event == "decline":
                    self.respond(secret, grant, "decline")
                elif event == "cancel":
                    self.cancel(grant)
                else:
                    with patch("time.time",return_value=grant["expires"]):
                        self.respond(secret, grant, status=403)
                        self.poll(challenge, 410)
                        self.assertFalse(self.status()["screens"])
                    continue
                self.respond(secret, grant, status=403)
                self.poll(challenge, 410)
                self.assertFalse(self.status()["screens"])
        self.assertFalse(self.status()["agreed"])
        self.assertEqual(self.req("/account?mine=true").json()["devices"], [])

    def test_explicit_unknown_store_cannot_fall_back_to_private_credentials(self):
        private = self.req("/pair/start", "POST").json()
        for channel in ("google","roku","Amazon",""):
            with self.subTest(channel=channel):
                headers = {"X-Framelee-Channel":channel}
                self.req("/pair/start", "POST", headers, 403)
                self.req("/pair/poll", "POST", bearer(private["secret"])|headers, 403)
        self.req("/pair/approve", "POST", status=409, json=dict(
            code=private["code"], name="Private", agreement="phone", version="family-v1", context="1"*32))
        self.req("/pair/approve", "POST", json=dict(code=private["code"],name="Private"))
        self.assertEqual(self.req("/pair/poll","POST",bearer(private["secret"])).json()["number"], self.f.number)

    def test_expired_code_and_disconnected_native_errors_are_channel_marked(self):
        tv, device = self.upgraded()
        self.req("/devices/"+device,"DELETE")
        for path, status in (("/slides",401),("/slide/"+self.f.before[0][0][0],401),("/pair/qr/12345678",404)):
            with self.subTest(path=path):
                self.assertEqual(self.req(path,who=tv,status=status).headers.get("X-Framelee-Channel"),"amazon")

    def test_stale_pairing_context_does_not_select_a_new_owner(self):
        owner = bearer(self.req("/family-code","POST").json()["code"])
        challenge = self.start()
        form = self.form(challenge,owner)
        for choice in ("tv","phone"):
            self.req("/pair/approve","POST", status=409, json=dict(form,agreement=choice))
        self.assertEqual(self.poll(challenge), {"pending":True})
        self.assertFalse(self.status()["agreed"])
        self.assertFalse(self.status(owner)["agreed"])

    def rename(self, device, name):
        displays = self.req("/displays").json()
        profile = next(s for s in displays["screens"] if s["id"] == device)
        body = dict(context=displays["context"],revision=profile["revision"],name=name)
        self.req("/displays/"+device, "PUT", json=body)

    def upgraded(self, name=None):
        tv = self.store.pair() | PREVIEW
        prior = self.family()["screens"]
        listing = self.req("/slides", who=tv).json()
        self.assertNotIn("familyAgreement", listing)
        screens = self.family()["screens"]
        self.assertEqual(len(screens), len(prior)+1)
        device = next(s["id"] for s in screens if s not in prior)
        if name:
            self.rename(device, name)
        return tv, device

    def arm(self, screen, who=None, status=200, **changes):
        page = self.status(who)
        revision = next((s["revision"] for s in page["screens"] if s["id"] == screen), "")
        body = dict(screen=screen,context=page["context"],version="family-v1",revision=revision) | changes
        result = self.req("/family/tv", "POST", who, status, json=body).json()
        if status == 200:
            self.assertRegex(result.get("request",""), r"^[0-9a-f]{24}$")
            self.assertTrue(time.time()+100 < result["expires"] <= time.time()+120)
        return result

    def cancel(self, grant, who=None, status=200):
        body = dict(context=self.status(who)["context"],version="family-v1")
        self.req("/family/tv/"+grant["request"]+"/cancel", "POST", who, status, json=body)

    def test_remote_requires_current_offer_and_unique_eligible_name(self):
        tv, device = self.upgraded()
        before = self.status()
        offered = dict(context=before["context"], version=before["version"], screen=device)
        self.req("/family/tv", "POST", status=422, json=offered)
        self.assertEqual(before["screens"][0]["revision"], "")
        self.rename(device, "Den")
        self.req("/family/tv", "POST", status=409, json=offered | {"revision":""})
        offer = self.family()["screens"][0]
        self.assertRegex(offer["revision"], r"^[0-9a-f]{24}$")
        other, second = self.upgraded("ＤＥＮ")
        self.req("/family/tv", "POST", status=409, json=offered | {"revision":offer["revision"]})
        self.arm(second, status=409)
        for token in (tv, other):
            self.assertNotIn("familyAgreement", self.req("/slides", who=token).json())
        self.rename(second, "Kitchen")
        self.rename(device, "Garden")
        self.rename(device, "Den")
        self.req("/family/tv", "POST", status=409, json=offered | {"revision":offer["revision"]})
        grant = self.arm(device)
        self.assertEqual(self.req("/slides", who=tv).json()["familyAgreement"]["request"], grant["request"])

    def test_upgraded_amazon_only_shows_one_authorized_request_and_never_a_private_image(self):
        first, device = self.upgraded()
        second, _ = self.upgraded("Kitchen")
        old, private = self.store.pair(), self.store.pair(False)
        self.assertEqual(len(self.status()["screens"]), 2)
        grant = self.arm(device)
        self.assertEqual(self.status()["screens"][0], dict(id=device,name="A new TV",pending=False,revision="",
                         request=grant["request"],expires=grant["expires"]))
        for who in (second, old|AMAZON, private, first|{"X-Framelee-Family":"old"}):
            other = self.req("/slides", who=who).json()
            self.assertNotIn("familyAgreement", other)
        self.assertNotIn("familyAgreement", self.req("/feed", who=first).json())
        self.assertNotIn("familyAgreement", self.req("/displays/preview?screen="+device).json())
        for wrong in (second,private|PREVIEW,old|PREVIEW,self.f.admin|PREVIEW,first|{"X-Framelee-Family":""}):
            self.respond(wrong, grant, status=403)
        self.req("/family/tv", "POST", first, 403, json=dict(
            context=self.status()["context"],version="family-v1",screen=device,revision=""))
        self.assertFalse(self.status()["agreed"])
        for path in ("/image/","/slide/"):
            self.req(path+self.f.before[0][0][0], who=first, status=404)
        self.assertEqual(self.req("/slides?pair=true", who=first).json()["familyAgreement"],
                         dict(request=grant["request"],version="family-v1"))
        self.respond(first, grant)
        self.respond(first, grant, status=403)
        self.assertTrue(self.status()["agreed"])
        self.assertNotIn("familyAgreement", self.req("/slides", who=first).json())
        self.assertEqual(self.store.photos(first), [])
        self.arm(device, status=409)

    def test_cancel_decline_expiry_replacement_and_disconnect_end_only_the_authorized_action(self):
        tv, device = self.upgraded()
        other, second = self.upgraded("Kitchen")
        grant = self.arm(device)
        self.cancel(grant)
        self.respond(tv, grant, status=403)
        grant = self.arm(device)
        self.respond(tv, grant, "decline")
        self.respond(tv, grant, status=403)
        self.assertNotIn("familyAgreement", self.req("/slides", who=tv).json())
        grant = self.arm(device)
        with patch("time.time",return_value=grant["expires"]):
            self.respond(tv, grant, status=403)
            self.assertNotIn("familyAgreement", self.req("/slides", who=tv).json())
        replacement = self.arm(second)
        self.respond(tv, grant, status=403)
        self.req("/devices/"+second,"DELETE")
        self.respond(other, replacement, status=403)
        self.assertFalse(self.status()["agreed"])
        self.assertEqual(self.store.photos(tv), [])

    def test_missing_stale_or_non_amazon_capability_is_not_an_eligible_screen(self):
        private, old = self.store.pair(False), self.store.pair()
        for who in (private|{"X-Framelee-Family":"family-v1"}, old|{"X-Framelee-Family":"family-v1"},
                    old|AMAZON, old|AMAZON|{"X-Framelee-Family":"unsupported"}):
            self.assertNotIn("familyAgreement", self.req("/slides", who=who).json())
        self.assertEqual(self.status()["screens"], [])
        for screen in self.req("/account?mine=true").json()["devices"]:
            self.arm(screen["id"], status=409)
        _, device = self.upgraded()
        with patch("time.time",return_value=int(time.time())+601):
            self.assertEqual(self.status()["screens"], [])
            self.arm(device, status=409)

    def test_business_uses_only_original_content_rules_and_cannot_take_a_personal_request(self):
        tv, device = self.upgraded()
        grant = self.arm(device)
        self.req("/mode","PUT",json={"mode":"business"})
        self.assertNotIn("familyAgreement",self.req("/slides", who=tv).json())
        self.respond(tv, grant, status=403)
        challenge = self.start()
        form = dict(code=challenge["code"],name="Lobby",mode="business")
        detail = self.req("/pair/approve","POST",status=428,json=form).json()["detail"]
        self.assertIsInstance(detail,str)
        self.req("/pair/approve","POST",json=dict(form,terms="2026-12"))
        public = bearer(self.poll(challenge)["token"]) | PREVIEW
        self.assertNotIn("familyAgreement",self.req("/slides", who=public).json())
        self.req("/mode","PUT",json={"mode":"personal"})
        self.respond(tv, grant, status=403)
        self.assertTrue(self.req("/slides", who=public).json()["blanked"])
        self.assertNotIn("Lobby", [s["name"] for s in self.status()["screens"]])
        self.assertFalse(self.status()["agreed"])

    def test_paused_locked_and_quiet_screens_cannot_prompt_or_accept(self):
        tv, device = self.upgraded()
        grant = self.arm(device)
        context = self.req("/displays").json()["context"]
        self.req("/displays","PUT",json=dict(context=context,blanked=True))
        self.respond(tv, grant, status=403)
        self.assertNotIn("familyAgreement", self.req("/slides",who=tv).json())
        self.arm(device, status=409)
        self.req("/displays","PUT",json=dict(context=context,blanked=False))
        for blocked in (dict(audience="business"),dict(blanked=True),
                        dict(quiet=dict(zone="UTC",start="05:00",end="20:00"))):
            profile = next(s for s in self.req("/displays").json()["screens"] if s["id"]==device)
            body = dict(context=context,name="Den",revision=profile["revision"],blanked=False,
                        audience="personal",quiet=None) | blocked
            self.req("/displays/"+device,"PUT", json=body)
            with patch("pilot.displays.now",return_value=dt.datetime(2026,1,1,12,tzinfo=dt.timezone.utc)):
                self.assertNotIn("familyAgreement",self.req("/slides",who=tv).json())
                self.assertFalse(self.status()["screens"])
                self.respond(tv, grant, status=403)
                self.arm(device, status=409)
        self.assertFalse(self.status()["agreed"])

    def test_cross_household_context_role_and_replaced_owner_cannot_use_a_request(self):
        tv, device = self.upgraded()
        owner = bearer(self.req("/family-code", "POST").json()["code"])
        other = bearer(self.req("/homes","POST",json=dict(name="B",number=self.f.other)).json()["code"])
        self.arm(device, who=other, status=409)
        self.arm(device, who=owner, status=409, context=self.status()["context"])
        self.arm(device, status=428, version="old")
        grant = self.arm(device, who=owner)
        for wrong in (other, None):
            self.cancel(grant, wrong, status=409)
        replacement = bearer(self.req("/family-code", "POST").json()["code"])
        self.assertNotIn("familyAgreement", self.req("/slides",who=tv).json())
        self.respond(tv, grant, status=403)
        self.assertFalse(self.status(replacement)["agreed"])
        new = self.arm(device, who=replacement)
        self.respond(tv, new)
        self.assertTrue(self.status(replacement)["agreed"])
        self.assertFalse(self.status()["agreed"])
        self.assertFalse(self.status(other)["agreed"])

    def test_reviewer_cannot_claim_a_pending_family_pair_or_respond_to_an_owner(self):
        from pilot import store_review
        access = secrets.token_urlsafe(32)
        with closing(sqlite3.connect(self.registry)) as users, users:
            store_review.provision(users, hashlib.sha256(access.encode()).hexdigest(), 1)
        def reviewer(challenge, status):
            form = dict(login="amazon-review",access=access,code=challenge["code"],agree=True)
            self.req("/review/pair","POST",{"X-Frame":"website"},status,json=form)
        challenge, grant = self.pending()
        reviewer(challenge, 409)
        demo = self.start()
        reviewer(demo, 200)
        self.req("/pair/approve","POST",status=409,json=dict(code=demo["code"],name="Demo"))
        sample = bearer(self.poll(demo)["token"]) | PREVIEW
        other = self.req("/slides", who=sample).json()
        self.assertNotIn("familyAgreement", other)
        self.assertEqual(len(other["photos"]), 3)
        self.respond(sample, grant, status=403)
        self.assertFalse(self.status()["agreed"])
        self.assertEqual(len(self.status()["screens"]),1)

    def test_simultaneous_decisions_cannot_both_succeed(self):
        tv, device = self.upgraded()
        request = self.arm(device)["request"]
        def decide(action):
            return self.store.c.post("/manage/family/tv/"+request+"/"+action,headers=tv).status_code
        with ThreadPoolExecutor(max_workers=2) as pool:
            accept, decline = pool.map(decide, ("accept","decline"))
        self.assertEqual(sorted([accept,decline]), [200,403])
        self.assertEqual(self.status()["agreed"], accept==200)

    def test_private_qr_remains_available_to_original_clients_until_exchange(self):
        challenge = self.req("/pair/start", "POST").json()
        self.req("/pair/approve", "POST", json=dict(code=challenge["code"],name="Private"))
        self.req("/pair/qr/"+challenge["code"])
        self.req("/pair/poll", "POST", bearer(challenge["secret"]))
        self.req("/pair/qr/"+challenge["code"], status=404)

    def test_another_role_cannot_replace_or_cancel_an_in_progress_owner_request(self):
        tv, device = self.upgraded()
        owner = bearer(self.req("/family-code", "POST").json()["code"])
        grant = self.arm(device, who=owner)
        self.arm(device, status=409)
        self.assertEqual(self.req("/slides",who=tv).json()["familyAgreement"]["request"], grant["request"])
        self.respond(tv, grant)
        self.assertTrue(self.status(owner)["agreed"])
        self.assertFalse(self.status()["agreed"])

    def test_blocked_frame_offers_phone_only_and_issued_request_rechecks_pause(self):
        challenge = self.start()
        context = self.req("/displays").json()["context"]
        self.req("/displays","PUT",json=dict(context=context,blanked=True))
        body = self.form(challenge,expect_remote=False)
        self.req("/pair/approve","POST",status=428,json=dict(body,agreement="tv"))
        self.req("/displays","PUT",json=dict(context=context,blanked=False))
        grant = self.req("/pair/approve","POST",json=dict(body,agreement="tv")).json()
        self.req("/displays","PUT",json=dict(context=context,blanked=True))
        self.respond(bearer(challenge["secret"])|PREVIEW,grant,status=403)
        self.poll(challenge,410)
        self.assertFalse(self.status()["agreed"])

    def test_phone_can_cancel_a_paired_or_pending_request_during_pause_or_after_resume(self):
        owner = bearer(self.req("/family-code", "POST").json()["code"])
        tv, device = self.upgraded()
        context = self.req("/displays").json()["context"]
        for pending in (False, True):
            for cancel_paused in (True, False):
                with self.subTest(pending=pending, cancel_paused=cancel_paused):
                    if pending:
                        challenge, grant = self.pending(owner)
                        remote = bearer(challenge["secret"]) | PREVIEW
                        self.assertEqual(self.poll(challenge)["familyAgreement"]["request"], grant["request"])
                    else:
                        grant = self.arm(device, who=owner)
                        remote = tv
                    waiting = [s for s in self.status(owner)["screens"] if s["request"]]
                    self.assertEqual([s["request"] for s in waiting], [grant["request"]])
                    self.req("/displays","PUT",json=dict(context=context,blanked=True))
                    try:
                        self.assertEqual(self.status(owner)["screens"], waiting)
                        self.assertEqual(self.family(owner)["screens"], waiting)
                        self.assertEqual(self.status()["screens"], [])
                        self.assertNotIn("familyAgreement", self.req("/slides", who=tv).json())
                        self.respond(remote, grant, status=403)
                        if cancel_paused:
                            self.cancel(grant, owner)
                    finally:
                        self.req("/displays","PUT",json=dict(context=context,blanked=False))
                    if not cancel_paused:
                        result = self.poll(challenge) if pending else self.req("/slides", who=tv).json()
                        self.assertEqual(result["familyAgreement"]["request"], grant["request"])
                        self.cancel(grant, owner)
                    self.respond(remote, grant, status=403)
                    if pending:
                        self.poll(challenge,410)
                    self.assertNotIn("familyAgreement", self.req("/slides", who=tv).json())
                    self.assertFalse(self.status(owner)["agreed"])

    def test_terminal_poll_while_paused_retires_only_that_pair_across_resume_and_restart(self):
        private = self.store.pair(False)
        previous = self.req("/account?mine=true").json()["devices"]
        challenge, grant = self.pending()
        secret = bearer(challenge["secret"])
        context = self.req("/displays").json()["context"]

        def pause(value):
            self.req("/displays","PUT",json=dict(context=context,blanked=value))

        pause(True)
        self.req("/pair/poll","POST",PREVIEW,401)
        self.req("/pair/poll","POST",bearer(grant["request"])|PREVIEW,410)
        self.req("/pair/poll","POST",secret|{"X-Framelee-Channel":"roku"},403)
        pause(False)
        self.assertEqual(self.poll(challenge)["familyAgreement"]["request"], grant["request"])
        pause(True)
        self.poll(challenge,410)
        pause(False)
        with closing(TestClient(self.f.build(), base_url="https://example.org")) as client:
            self.assertEqual(client.post("/manage/pair/poll",headers=secret|PREVIEW).status_code, 410)
            path = "/manage/family/tv/"+grant["request"]+"/accept"
            self.assertEqual(client.post(path,headers=secret|PREVIEW).status_code, 403)
            self.assertFalse(client.get("/manage/family?status_only=true",headers=self.f.admin).json()["agreed"])
            self.assertEqual(client.get("/manage/account?mine=true",headers=self.f.admin).json()["devices"], previous)
            self.assertEqual(len(client.get("/manage/feed",headers=private).json()["photos"]), 100)

    def test_a_new_version_stale_mode_or_replaced_owner_voids_a_pending_pair(self):
        owner = bearer(self.req("/family-code", "POST").json()["code"])
        challenge, grant = self.pending(owner)
        with patch("pilot.family_sharing.VERSION","family-v2"):
            self.poll(challenge,410)
            self.respond(bearer(challenge["secret"])|PREVIEW|{"X-Framelee-Family":"family-v2"},grant,status=403)
        challenge, grant = self.pending(owner)
        self.assertEqual(self.poll(challenge)["familyAgreement"]["request"], grant["request"])
        self.req("/mode","PUT",json=dict(mode="business"))
        self.req("/mode","PUT",json=dict(mode="personal"))
        self.poll(challenge,410)
        self.respond(bearer(challenge["secret"])|PREVIEW,grant,status=403)
        challenge, grant = self.pending(owner)
        self.respond(bearer(challenge["secret"])|PREVIEW,grant)
        replacement = bearer(self.req("/family-code", "POST").json()["code"])
        self.poll(challenge,410)
        self.assertFalse(self.status(replacement)["agreed"])
        self.assertFalse(self.req("/account?mine=true").json()["devices"])

    def test_phone_acceptance_retires_pending_tv_and_status_keeps_invitation_without_photos(self):
        key = self.owner.upload()
        page = self.family()
        body = dict(context=page["context"],version=page["version"],member=page["member_ids"][self.f.sender],
                    photos=self.owner.choice(page,key)["photos"])
        invitation = self.req("/family/invite","POST",json=body).json()
        challenge, grant = self.pending()
        self.owner.agree()
        self.poll(challenge,410)
        self.respond(bearer(challenge["secret"])|PREVIEW,grant,status=403)
        status = self.status()
        self.assertTrue(status["agreed"])
        self.assertFalse(status["screens"])
        self.assertEqual([i["id"] for i in status["invitations"]], [invitation["id"]])

    def test_other_household_can_only_finish_its_own_pair_and_reset_kills_pending_secrets(self):
        owner = bearer(self.req("/homes","POST",json=dict(name="B",number=self.f.other)).json()["code"])
        home = self.req("/account").json()["homes"][1]["id"]
        first, first_grant = self.pending()
        second, second_grant = self.pending(owner)
        self.respond(bearer(second["secret"])|PREVIEW,first_grant,status=403)
        self.respond(bearer(first["secret"])|PREVIEW,second_grant,status=403)
        fresh = bearer(self.req("/homes/"+home+"/reset","POST").json()["code"])
        self.poll(second,410)
        self.respond(bearer(second["secret"])|PREVIEW,second_grant,status=403)
        self.assertFalse(self.status(fresh)["agreed"])
        self.respond(bearer(first["secret"])|PREVIEW,first_grant)
        self.assertTrue(self.status()["agreed"])
        self.assertFalse(self.status(fresh)["agreed"])

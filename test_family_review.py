"""A contributor is verified by the owner and gets only the reserved Personal previews."""
import base64
import io
import os
import sqlite3
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from unittest.mock import patch
from urllib.parse import urlsplit

from fastapi.testclient import TestClient
from PIL import Image

import test_family_sharing
from test_upgrade import bearer


class FamilyReview(unittest.TestCase):
    def setUp(self):
        self.owner = test_family_sharing.FamilySharing()
        self.owner.setUp()
        self.addCleanup(self.owner.doCleanups)
        self.store, self.f = self.owner.store, self.owner.f
        self.req, self.family, self.upload = self.store.req, self.owner.family, self.owner.upload
        self.client = self.store.c
        self.home = self.client.app.state.gallery

    def invite_body(self, page, *keys, number=None, confirm=False):
        self.assertIn("member_ids", tuple(page))
        member = page["member_ids"][number or self.f.sender]
        return dict(context=page["context"], version=page["version"], member=member,
                    photos=self.owner.choice(page, *keys)["photos"], confirm_number=confirm)

    def invite(self, *keys, number=None, confirm=False, who=None, status=200):
        page = self.family(who)
        body = self.invite_body(page, *keys, number=number, confirm=confirm)
        return self.req("/family/invite", "POST", who, status, json=body).json()

    def claim(self, invitation, status=200):
        return self.req("/family/review/claim", "POST", {"X-Frame":"review"}, status,
                        json={"token":urlsplit(invitation["url"]).fragment}).json()

    def verify(self, invitation, session, who=None, status=200):
        body = dict(context=self.family(who)["context"], id=invitation["id"], code=session["code"])
        return self.req("/family/verify", "POST", who, status, json=body)

    def open_review(self, *keys, **options):
        invitation = self.invite(*keys, **options)
        session = self.claim(invitation)
        self.verify(invitation, session, options.get("who"))
        return session

    def review(self, session, path="status", *, status=200, body=None):
        headers = {"X-Framelee-Review":session["session"]}
        result = self.client.request("POST" if body is not None else "GET",
                                     "/manage/family/review/"+path, headers=headers, json=body)
        self.assertEqual(result.status_code, status, (path,result.status_code,result.text[:150] if result.is_error else ""))
        return result

    def choose(self, session, *, status=200, **choices):
        body = dict(version="family-v1", agree=True, permission=True)
        return self.review(session, "decide", status=status, body=body|choices).json()

    def message(self, caption, sender=None):
        self.store.text(caption, True, sender)
        self.assertTrue(self.home.process())
        return self.family()["photos"][0]["id"]

    def test_claim_is_single_use_and_previews_require_owner_handoff(self):
        key, private = self.upload(), self.upload()
        self.req("/library/photos/"+key, "PATCH", json={"caption":"Selected secret","turns":1})
        self.req("/library/photos/"+private, "PATCH", json={"caption":"Private secret"})
        invitation = self.invite(key)
        url = urlsplit(invitation["url"])
        self.assertEqual((url.scheme,url.netloc,url.path,url.query), ("https","example.org","/manage/family-review",""))
        self.assertRegex(url.fragment, r"^[A-Za-z0-9_-]{43}$")
        with Image.open(io.BytesIO(base64.b64decode(invitation["qr"]))) as qr:
            self.assertEqual(qr.format, "PNG")
            self.assertGreater(qr.width, 240)
        with closing(self.f.g.connect()) as db:
            stored = str(db.execute("SELECT * FROM family_reviews").fetchall())
            self.assertNotIn(url.fragment, stored)
            self.assertNotIn(self.f.sender, stored)
        session = self.claim(invitation)
        self.assertEqual(set(session), {"session","code","expires"})
        self.assertRegex(session["code"], r"^[0-9]{6}$")
        self.claim(invitation, 403)
        self.assertEqual(self.review(session).json(), dict(verified=False, expires=session["expires"]))
        response = self.client.get("/manage/family/review/thumbnail/"+key,
                                   headers={"X-Framelee-Review":session["session"]})
        self.assertEqual(response.status_code, 403)
        self.choose(session, share=[key], status=403)
        self.req("/family/review/status", status=403)
        self.req("/family", who={"X-Framelee-Review":session["session"]}, status=401)
        self.req("/family", who=bearer(session["session"]), status=401)
        listing = self.family()["invitations"]
        self.assertEqual([i["state"] for i in listing], ["claimed"])
        self.assertNotIn("code", listing[0])
        with closing(self.f.g.connect()) as db:
            stored = str(db.execute("SELECT * FROM family_reviews").fetchall())
            self.assertNotIn(url.fragment, stored)
            self.assertNotIn(session["session"], stored)
            self.assertNotIn(self.f.sender, stored)
        self.verify(invitation, session)
        status = self.review(session)
        self.assertIn("no-store", status.headers["cache-control"])
        self.assertTrue(status.json()["verified"])
        self.assertEqual(status.json()["photos"], [dict(id=key, caption="Selected secret", shared=False)])
        for hidden in (private,"Private secret",self.f.sender,"Original"):
            self.assertNotIn(hidden, status.text)
        preview = self.review(session, "thumbnail/"+key)
        self.assertIn("no-store", preview.headers["cache-control"])
        with Image.open(io.BytesIO(preview.content)) as photo:
            self.assertGreater(photo.width, photo.height)
            self.assertLessEqual(photo.width, 320)
        self.review(session, "thumbnail/"+private, status=403)
        self.choose(session, share=[private], status=403)
        self.assertFalse(self.review(session).json()["agreed"])

    def test_only_one_concurrent_claim_wins_and_cancel_revokes_while_releasing_reservations(self):
        key = self.upload()
        invitation = self.invite(key)
        token = urlsplit(invitation["url"]).fragment
        with ThreadPoolExecutor(2) as pool:
            responses = list(pool.map(lambda _: self.client.post("/manage/family/review/claim", json={"token":token}),
                                      range(2)))
        self.assertEqual(sorted(r.status_code for r in responses), [200,403])
        session = next(r.json() for r in responses if r.is_success)
        self.verify(invitation, session)
        self.req("/family/cancel", "POST", json=dict(context=self.family()["context"], id=invitation["id"]))
        self.review(session, status=403)
        self.choose(session, share=[key], status=403)
        self.assertTrue(self.owner.photo(self.family(), key)["can_share"])
        self.invite(key)

    def test_attempts_are_consumed_even_on_an_unsuccessful_verify(self):
        invitation = self.invite(self.upload())
        session = self.claim(invitation)
        wrong = "000000" if session["code"] != "000000" else "000001"
        for _ in range(5):
            self.verify(invitation, {"code":wrong}, status=403)
        self.verify(invitation, session, status=403)
        self.review(session, status=403)
        self.assertEqual(self.family()["invitations"], [])

    def test_expiry_applies_before_claim_before_verification_and_during_decision(self):
        key = self.upload()
        for stage in ("issue","claim","verify"):
            with self.subTest(stage=stage):
                invitation = self.invite(key)
                expires = invitation["expires"]
                if stage != "issue":
                    session = self.claim(invitation)
                    expires = session["expires"]
                    self.assertLessEqual(expires - time.time(), 600)
                if stage == "verify":
                    self.verify(invitation, session)
                    expires = self.review(session).json()["expires"]
                self.assertGreater(expires, time.time())
                self.assertLessEqual(expires - time.time(), 86400)
                with patch("time.time", return_value=expires):
                    if stage == "issue":
                        self.claim(invitation, 403)
                    elif stage == "claim":
                        self.verify(invitation, session, status=403)
                    else:
                        self.choose(session, share=[key], status=403)
                    self.assertEqual(self.family()["invitations"], [])
                    self.assertFalse(self.owner.photo(self.family(), key)["reserved"])
                self.req("/family/cancel", "POST", json=dict(id=invitation["id"], context=self.family()["context"]))

    def test_partial_approval_honors_decline_reapproval_and_withdrawal_without_repeating_terms(self):
        first, second = self.upload(), self.upload()
        tv = self.store.pair()
        self.owner.agree()
        member = self.open_review(first, second)
        self.assertFalse(self.review(member).json()["agreed"])
        for bad,status in (({"share":[first]},400), ({"share":[first,second],"agree":False},428),
                           ({"share":[first,second],"permission":False},403),
                           ({"share":[first,second],"agree":"true"},422),
                           ({"share":[first,second],"version":"old"},428),
                           ({"share":[first,second],"decline":[second]},400)):
            self.choose(member, status=status, **bad)
        self.assertFalse(self.review(member).json()["agreed"])
        self.assertEqual(self.store.photos(tv), [])
        chosen = self.choose(member, share=[first], decline=[second])
        self.assertEqual((chosen["shared"],chosen["declined"]), (1,1))
        self.review(member, status=403)
        self.assertEqual([p["id"] for p in self.store.photos(tv)], [first])
        self.req("/slide/"+first, who=tv)
        self.req("/family/decide", "POST", status=403, json=self.owner.choice(self.family(), second))
        self.req("/family/decide", "POST", status=403, json=self.owner.choice(self.family(), first, decision="withdraw"))
        self.req("/senders", "PUT", json=dict(number=self.f.other, name="Original"))
        for key in (first,second):
            self.invite(key, number=self.f.other, status=403)
        back = self.open_review(first, second)
        self.assertTrue(self.review(back).json()["agreed"])
        self.choose(back, share=[second], withdraw=[first], agree=False)
        self.assertEqual([p["id"] for p in self.store.photos(tv)], [second])
        self.req("/slide/"+first, who=tv, status=404)
        self.req("/library/photos/"+first, "PATCH", json=dict(caption="Edited"))
        self.req("/image/"+first, "DELETE")
        self.req("/restore/"+first, "POST")
        self.req("/family/decide", "POST", status=403, json=self.owner.choice(self.family(), first))
        back = self.open_review(first, second)
        self.choose(back, decline=[first], withdraw=[second], permission=False, agree=False)
        self.assertEqual(self.store.photos(tv), [])

    def test_decline_is_possible_without_agreement_and_does_not_bind_any_other_photo(self):
        first, second = self.upload(), self.upload()
        session = self.open_review(first)
        self.review(session, "decide", body=dict(version="family-v1", decline=[first]))
        page = self.owner.agree()
        self.req("/family/decide", "POST", status=403, json=self.owner.choice(page, first))
        self.req("/family/decide", "POST", json=self.owner.choice(page, second))
        self.assertFalse(self.review(self.open_review(first)).json()["agreed"])

    def test_reservation_excludes_owner_and_other_invitations_and_never_upgrades_amazon(self):
        first, second, amazon = self.upload(), self.upload(), self.upload(self.store.yes)
        self.req("/senders", "PUT", json=dict(number=self.f.other, name="Drew"))
        page = self.owner.agree()
        old = self.owner.choice(page, first, second)
        self.invite(first)
        self.req("/family/decide", "POST", status=403, json=old)
        self.invite(first, second, number=self.f.other, status=403)
        self.invite(second, amazon, number=self.f.other, status=403)
        page = self.family()
        held = self.owner.photo(page, first)
        self.assertTrue(held["reserved"])
        self.assertFalse(held["can_share"] or held["can_invite"])
        self.assertFalse(self.owner.photo(page, second)["reserved"])
        self.assertEqual(self.owner.photo(page, amazon)["scope"], "amazon")
        self.req("/family/decide", "POST", json=self.owner.choice(page, second))
        self.invite(second, number=self.f.other, status=403)
        self.req("/family/decide", "POST", json=self.owner.choice(self.family(), second, decision="withdraw"))
        self.invite(second, number=self.f.other)

    def test_caption_rotation_removal_restore_or_mode_round_trip_invalidates_entire_review(self):
        first, second = self.upload(), self.upload()
        for cause in ("caption","rotation","removal","mode"):
            with self.subTest(cause=cause):
                session = self.open_review(first, second)
                if cause == "caption":
                    old = self.owner.photo(self.family(), first)["caption"]
                    for caption in ("New",old):
                        self.req("/library/photos/"+first, "PATCH", json={"caption":caption})
                elif cause == "rotation":
                    self.req("/library/photos/"+first, "PATCH", json={"turns":2})
                elif cause == "removal":
                    self.req("/image/"+first, "DELETE")
                    self.req("/restore/"+first, "POST")
                else:
                    self.req("/mode", "PUT", json=dict(mode="business"))
                    self.review(session, status=403)
                    self.req("/mode", "PUT", json=dict(mode="personal"))
                self.review(session, "thumbnail/"+second, status=403)
                self.choose(session, share=[first,second], status=403)
                self.assertEqual(self.family()["invitations"], [])
                self.assertFalse(self.owner.photo(self.family(), second)["shared"])

    def test_owner_account_role_family_and_issuing_identity_are_rechecked(self):
        owner = bearer(self.req("/family-code", "POST").json()["code"])
        other = bearer(self.req("/homes", "POST", json=dict(number=self.f.other,name="Camp")).json()["code"])
        first = self.upload(owner)
        page = self.family(owner)
        request = self.invite_body(page, first)
        self.req("/family/invite", "POST", other, 409, json=request)
        self.req("/family/invite", "POST", self.store.pair(), 403, json=request)
        invitation = self.invite(first, who=owner)
        session = self.claim(invitation)
        for different in (self.f.admin,other):
            self.verify(invitation, session, different, status=403)
            self.req("/family/cancel", "POST", different, 403,
                     json=dict(context=self.family(different)["context"], id=invitation["id"]))
        self.verify(invitation, session, owner)
        self.req("/family-code", "POST")
        self.review(session, status=403)
        self.choose(session, share=[first], status=403)
        self.assertFalse(self.owner.photo(self.family(), first)["reserved"])

    def test_replacing_an_approved_member_cannot_inherit_agreement_review_or_previous_photos(self):
        other = bearer(self.req("/homes", "POST", json=dict(number=self.f.other,name="Camp")).json()["code"])
        self.req("/senders", "PUT", other, json=dict(number=self.f.sender, name="Original"))
        for who in (self.f.admin, other):
            for replace in ("remove","rename"):
                with self.subTest(original=who==self.f.admin,replace=replace):
                    key, waiting = self.upload(who), self.upload(who)
                    self.choose(self.open_review(key, who=who), share=[key])
                    pending = self.open_review(waiting, who=who)
                    old = self.invite_body(self.family(who), waiting)
                    if replace == "remove":
                        self.req("/senders/remove", "POST", who, json=dict(number=self.f.sender,name="Original"))
                    else:
                        self.req("/senders", "PATCH", who,
                                 json=dict(number=self.f.sender,name="Different",previous="Original"))
                    self.req("/senders", "PUT", who, json=dict(number=self.f.sender,name="Original"))
                    self.review(pending, status=403)
                    self.choose(pending, share=[waiting], status=403)
                    self.req("/family/invite", "POST", who, 403, json=old)
                    self.invite(key, who=who, status=403)
                    new = self.open_review(waiting, who=who)
                    self.assertFalse(self.review(new).json()["agreed"])
                    self.choose(new, decline=[waiting], permission=False, agree=False)

    def test_known_sender_requires_exact_intake_membership_even_before_the_first_invitation(self):
        self.req("/senders", "PUT", json=dict(number=self.f.other, name="Original"))
        key = self.message("Private message")
        self.store.text("Queued before removal", True)
        page = self.family()
        self.assertIn("member_ids", tuple(page))
        self.assertEqual(self.owner.photo(page,key)["invite_members"], [page["member_ids"][self.f.sender]])
        self.invite(key, number=self.f.other, status=403)
        self.req("/senders/remove", "POST", json=dict(number=self.f.sender,name="Original"))
        self.req("/senders", "PUT", json=dict(number=self.f.sender,name="Original"))
        self.assertTrue(self.home.process())
        for old in (key,self.family()["photos"][0]["id"]):
            self.invite(old, status=403)
        self.invite(self.message("New member owns this"))

    def test_off_revokes_the_session_and_queued_and_selected_shares_but_allows_fresh_member_decision(self):
        tv = self.store.pair()
        key = self.message("Private sender")
        uploaded = self.upload()
        self.choose(self.open_review(key, uploaded, confirm=True), share=[key,uploaded], future=True)
        self.assertEqual(len(self.store.photos(tv)), 2)
        waiting = self.open_review(key)
        self.store.text("Queued before OFF", True)
        self.store.text("FRAMELEE OFF")
        self.store.text("FRAMELEE AGREE")
        self.assertTrue(self.home.process())
        self.review(waiting, status=403)
        self.assertEqual(self.store.photos(tv), [])
        page = self.owner.agree()
        for denied in (key,uploaded,page["photos"][0]["id"]):
            self.req("/family/decide", "POST", status=403, json=self.owner.choice(page, denied))
        again = self.open_review(key)
        self.assertFalse(self.review(again).json()["future"])
        self.choose(again, share=[key], agree=False)
        self.assertEqual([p["id"] for p in self.store.photos(tv)], [key])
        self.store.text("FRAMELEE OFF")
        self.assertEqual(self.store.photos(tv), [])

    def test_future_requires_two_explicit_choices_and_cannot_apply_to_earlier_or_unrelated_media(self):
        tv, key = self.store.pair(), self.upload()
        first = self.open_review(key)
        self.assertFalse(self.review(first).json()["can_enable_future"])
        self.choose(first, share=[key], future=True, status=403)
        self.choose(first, share=[key])
        self.message("Not opted in")
        self.store.text("Queued before consent", True)
        later = self.open_review(key, confirm=True)
        page = self.review(later).json()
        self.assertTrue(page["can_enable_future"])
        self.assertEqual(page["number_suffix"], "0192")
        self.assertFalse(page["future"])
        self.choose(later, future=True, agree=False)
        self.assertTrue(self.home.process())
        self.req("/senders", "PUT", json=dict(number=self.f.other, name="Original"))
        self.message("Other number", sender=self.f.other)
        next_photo = self.message("Opted in")
        self.assertEqual([p["id"] for p in self.store.photos(tv)], [next_photo,key])
        current = self.open_review(next_photo)
        self.assertTrue(self.review(current).json()["future"])
        self.store.text("Queued while active", True)
        self.choose(current, withdraw=[next_photo], future=False, agree=False, permission=False)
        resumed = self.open_review(key, confirm=True)
        self.choose(resumed, future=True, agree=False)
        self.assertTrue(self.home.process())
        self.assertEqual([p["id"] for p in self.store.photos(tv)], [key])
        self.store.text("Queued before replacement", True)
        self.req("/senders/remove", "POST", json=dict(number=self.f.sender,name="Original"))
        self.req("/senders", "PUT", json=dict(number=self.f.sender,name="Original"))
        self.assertTrue(self.home.process())
        replacement = self.message("Replacement")
        self.assertFalse(self.owner.photo(self.family(), replacement)["shared"])
        self.assertEqual([p["id"] for p in self.store.photos(tv)], [key])

    def test_verified_erasure_clears_the_whole_reservation_and_session_when_one_photo_is_erased(self):
        from pilot.privacy_ops import remove_photo
        owner = bearer(self.req("/homes", "POST", json=dict(number=self.f.other,name="Camp")).json()["code"])
        self.req("/senders", "PUT", owner, json=dict(number=self.f.sender,name="Lee"))
        home = self.req("/account").json()["homes"][1]["id"]
        gallery = self.f.root/"households-v2"/home/"photos.sqlite"
        first, second = self.upload(owner), self.upload(owner)
        session = self.open_review(first, second, who=owner)
        self.req("/image/"+first, "DELETE", owner)
        remove_photo(gallery, first)
        self.review(session, status=403)
        with closing(sqlite3.connect(gallery)) as db:
            for table in ("family_reviews","family_review_items"):
                self.assertEqual(db.execute("SELECT count(*) FROM "+table).fetchone()[0], 0)
        self.assertFalse(self.owner.photo(self.family(owner), second)["reserved"])

    def legacy_off(self):
        from pilot import media, sharing
        with closing(self.f.g.connect()) as db, db:
            tag = sharing.author(db, {"from":{"phone_number":self.f.sender}}, False)
            # These are the pre-upgrade writer's queue, playback and OFF boundaries.
            self.assertIsNone(db.execute("SELECT ticket FROM store_authors WHERE author=? AND terms='2026-12'",
                                         (tag,)).fetchone())
            self.assertIsNone(db.execute("""SELECT sm.photo FROM store_media sm
                LEFT JOIN store_authors sa ON sa.author=sm.author WHERE sm.terms='2026-12'
                AND (sm.author IS NULL OR (sa.terms=sm.terms AND sa.ticket=sm.ticket))""").fetchone())
            self.assertEqual(db.execute("DELETE FROM store_authors WHERE author=?", (tag,)).rowcount, 1)
        media.setup_gallery(self.f.g.db, existing=True)

    def test_rollback_off_revokes_pending_handoff_even_without_a_legacy_sms_receipt(self):
        key = self.upload()
        session = self.open_review(key, confirm=True)
        self.legacy_off()
        self.review(session, status=403)
        self.choose(session, share=[key], future=True, status=403)
        self.assertEqual(self.family()["invitations"], [])

    def test_rollback_off_revokes_member_and_future_twice_without_any_sms_agreement(self):
        key, tv = self.upload(), self.store.pair()
        for i in range(2):
            session = self.open_review(key, confirm=True)
            self.choose(session, share=[key], future=True, agree=i==0)
            self.assertEqual([p["id"] for p in self.store.photos(tv)], [key])
            self.legacy_off()
            self.assertEqual(self.store.photos(tv), [])
            self.message("New private message")
            self.assertEqual(self.store.photos(tv), [])

    def test_rollback_off_revokes_owner_approval_of_ticketless_sender_media(self):
        key, tv = self.message("Originally private"), self.store.pair()
        self.req("/family/decide", "POST", json=self.owner.choice(self.owner.agree(), key))
        self.assertEqual([p["id"] for p in self.store.photos(tv)], [key])
        self.legacy_off()
        self.store.text("FRAMELEE AGREE")
        self.assertEqual(self.store.photos(tv), [])
        self.req("/family/decide", "POST", status=403, json=self.owner.choice(self.family(), key))

    def test_image_replacement_and_revert_invalidates_live_grants_and_reservations(self):
        key, tv = self.upload(), self.store.pair()
        self.choose(self.open_review(key), share=[key])
        waiting = self.open_review(key)
        with closing(self.f.g.connect()) as db, db:
            original = db.execute("SELECT jpeg FROM photos WHERE id=?", (key,)).fetchone()[0]
            for data in (b"replacement bytes",original):
                db.execute("UPDATE photos SET jpeg=? WHERE id=?", (data,key))
        self.review(waiting, status=403)
        self.assertEqual(self.store.photos(tv), [])
        self.assertFalse(self.owner.photo(self.family(), key)["can_share"])

    def test_a_rotated_id_alias_cannot_expose_an_unselected_preview(self):
        from test_slides import jpeg
        key = self.upload()
        hidden = self.req("/library/upload", "POST", content=jpeg(130,100,"red")).json()["id"]
        session = self.open_review(key)
        with closing(self.f.g.connect()) as db, db:
            db.execute("INSERT INTO personal_meta(photo,view_id) VALUES(?,?)", (hidden,key))
        with Image.open(io.BytesIO(self.review(session, "thumbnail/"+key).content)) as actual:
            r, _, b = actual.getpixel((10,10))
            self.assertGreater(b, r)

    def test_repeating_an_unchanged_approval_and_restarting_does_not_reset_the_current_member(self):
        key = self.upload()
        self.choose(self.open_review(key), share=[key])
        self.req("/senders", "PUT", json=dict(number=self.f.sender, name="Original"))
        invitation = self.invite(key)
        session = self.claim(invitation)
        self.verify(invitation, session)
        with TestClient(self.f.build()) as reopened:
            result = reopened.get("/manage/family/review/status",
                                  headers={"X-Framelee-Review":session["session"]}).raise_for_status()
            self.assertTrue(result.json()["agreed"])

    def test_original_config_replacement_and_reversion_never_revive_old_links_or_agreement(self):
        key, waiting = self.upload(), self.upload()
        self.choose(self.open_review(key), share=[key])
        stale = self.open_review(waiting)
        with patch.dict(os.environ, FAMILY=self.f.sender+"=Different"):
            with TestClient(self.f.build()) as replaced:
                response = replaced.get("/manage/family/review/status",
                                        headers={"X-Framelee-Review":stale["session"]})
                self.assertEqual(response.status_code, 403)
        with TestClient(self.f.build()) as restored:
            response = restored.get("/manage/family/review/status",
                                    headers={"X-Framelee-Review":stale["session"]})
            self.assertEqual(response.status_code, 403)
        self.invite(key, status=403)
        self.assertFalse(self.review(self.open_review(waiting)).json()["agreed"])

    def test_unknown_prior_membership_keeps_a_known_legacy_veto(self):
        self.store.text("FRAMELEE AGREE")
        key = self.message("Before membership tracking")
        with closing(self.f.g.connect()) as db, db:
            db.execute("DELETE FROM family_sources WHERE photo=?", (key,))
        self.store.text("FRAMELEE OFF")
        self.store.text("FRAMELEE AGREE")
        page = self.owner.agree()
        self.assertFalse(self.owner.photo(page,key)["can_invite"])
        self.invite(key, status=403)
        self.req("/family/decide", "POST", status=403, json=self.owner.choice(page,key))

    def test_a_missing_legacy_receipt_cannot_transfer_known_membership_to_another_sender(self):
        self.req("/senders", "PUT", json=dict(number=self.f.other, name="Original"))
        key = self.message("Known sender")
        self.store.text("FRAMELEE OFF")
        with closing(self.f.g.connect()) as db, db:
            db.execute("DELETE FROM store_media WHERE photo=?", (key,))
        with self.subTest(actor="owner"):
            self.assertFalse(self.owner.photo(self.family(), key)["can_share"])
        with self.subTest(actor="member"):
            self.invite(key, number=self.f.other, status=403)
        self.req("/family/decide", "POST", status=403, json=self.owner.choice(self.owner.agree(),key))

    def test_membership_registry_failure_keeps_private_intake_without_hiding_gallery_errors(self):
        key = self.upload()
        self.choose(self.open_review(key, confirm=True), share=[key], future=True)
        tv = self.store.pair()
        registry = self.f.root / "households-v2" / "pilot.sqlite"
        for table, phase in (("family_config","enqueue"), ("admin_version","complete")):
            with self.subTest(phase=phase), closing(sqlite3.connect(registry)) as users:
                if phase == "complete":
                    self.store.text(phase, True)
                users.execute(f"ALTER TABLE {table} RENAME TO unavailable")
                try:
                    if phase == "enqueue":
                        self.store.text(phase, True)
                    self.assertTrue(self.home.process())
                except sqlite3.Error as error:
                    self.fail(f"Private delivery failed during {phase}: {error}")
                finally:
                    users.execute(f"ALTER TABLE unavailable RENAME TO {table}")
                photo = self.family()["photos"][0]
                self.assertEqual((photo["caption"],photo["shared"]), (phase,False))
                self.assertEqual([p["id"] for p in self.store.photos(tv)], [key])
        resumed = self.message("Membership restored")
        self.assertTrue(self.owner.photo(self.family(), resumed)["shared"])
        with closing(self.home.connect()) as db:
            db.execute("ALTER TABLE family_future RENAME TO unavailable")
        with self.assertRaises(sqlite3.OperationalError):
            self.store.text("Gallery unavailable", True)

    def test_future_stops_on_issuer_or_mode_change_and_never_applies_to_business(self):
        owner = bearer(self.req("/family-code", "POST").json()["code"])
        key = self.upload()
        self.choose(self.open_review(key, who=owner, confirm=True), share=[key], future=True)
        self.store.text("While awaiting download", True)
        self.req("/family-code", "POST")
        self.assertTrue(self.home.process())
        self.assertFalse(self.family()["photos"][0]["shared"])
        session = self.open_review(key, confirm=True)
        self.assertFalse(self.review(session).json()["future"])
        self.choose(session, future=True, agree=False)
        self.req("/mode", "PUT", json=dict(mode="business"))
        self.store.text("Guest only", True)
        self.assertTrue(self.home.process())
        guest = self.req("/business").json()["pending"][-1]
        self.assertFalse(guest["store_allowed"])
        self.req("/mode", "PUT", json=dict(mode="personal"))
        later = self.message("After returning")
        self.assertFalse(self.owner.photo(self.family(), later)["shared"])

    def test_stop_after_removal_revokes_linked_items_and_a_new_member_cannot_reauthorize_them(self):
        tv, key = self.store.pair(), self.upload()
        self.choose(self.open_review(key), share=[key])
        self.req("/senders/remove", "POST", json=dict(number=self.f.sender, name="Original"))
        self.assertEqual([p["id"] for p in self.store.photos(tv)], [key])
        self.store.text("FRAMELEE OFF")
        self.assertEqual(self.store.photos(tv), [])
        self.req("/senders", "PUT", json=dict(number=self.f.sender, name="Original"))
        self.store.text("FRAMELEE AGREE")
        self.invite(key, status=403)
        self.req("/family/decide", "POST", status=403, json=self.owner.choice(self.owner.agree(),key))

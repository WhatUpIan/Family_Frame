"""Owner review uses existing Personal originals, devices and the real registry."""
import hashlib
import sqlite3
import unittest
from contextlib import closing
from unittest.mock import patch

from fastapi.testclient import TestClient

import test_store_sharing
from test_upgrade import bearer


class FamilySharing(unittest.TestCase):
    def setUp(self):
        self.store = test_store_sharing.Store()
        self.store.setUp()
        self.addCleanup(self.store.doCleanups)
        self.f = self.store.f
        self.req = self.store.req
        self.photos = self.store.photos

    def family(self, who=None):
        return self.req("/family", who=who).json()

    def agree(self, who=None):
        page = self.family(who)
        self.req("/family/agree", "POST", who, json=dict(context=page["context"], version="family-v1"))
        return self.family(who)

    def photo(self, page, key):
        return next(p for p in page["photos"] if p["id"] == key)

    def choice(self, page, *keys, decision="share"):
        return dict(context=page["context"], version="family-v1", decision=decision,
                    photos=[dict(id=k, revision=self.photo(page, k)["revision"]) for k in keys],
                    permission=decision == "share")

    def upload(self, who=None):
        return self.req("/library/upload", "POST", who, content=self.store.jpg).json()["id"]

    def test_agreement_alone_shares_nothing_and_review_keeps_originals_and_private_playback(self):
        private = self.store.pair(False)
        tv = self.store.pair()
        page = self.family()
        self.assertFalse(page["agreed"])
        self.assertEqual(page["version"], "family-v1")
        self.assertTrue(page["rules"])
        self.assertEqual(page["members"], [dict(name="Original", number=self.f.sender)])
        self.assertEqual(page["screens"], [])
        self.assertEqual(page["invitations"], [])
        first, second = [p[0] for p in self.f.before[0][:2]]
        choice = self.choice(page, first, second)
        self.req("/family/decide", "POST", status=428, json=choice)
        page = self.agree()
        self.assertTrue(page["agreed"])
        self.assertEqual(self.photos(tv), [])
        self.assertEqual(len(self.photos(private)), 100)
        self.req("/family/decide", "POST", json=choice)
        self.assertEqual([p["id"] for p in self.photos(tv)], [second, first])
        self.assertEqual(self.req("/image/"+first, who=tv).content, b"jpeg\x00")
        self.assertEqual(self.f.rows(self.f.root), self.f.before)
        self.assertEqual(len(self.photos(private)), 100)
        self.assertEqual(self.photo(self.family(), first)["scope"], "family")
        self.req("/family/decide", "POST", status=409, json=choice)
        self.assertTrue(self.agree()["agreed"])
        self.assertEqual(len(self.photos(tv)), 2)

    def test_registered_owner_cannot_act_for_my_family_and_replacement_cannot_inherit_agreement(self):
        owner = bearer(self.req("/homes", "POST", json=dict(name="A", number=self.f.other)).json()["code"])
        key = self.upload(owner)
        admin_page = self.agree()
        original = bearer(self.req("/family-code", "POST").json()["code"])
        self.assertFalse(self.family(original)["agreed"])
        self.assertFalse(self.family(owner)["agreed"])
        for who in (original, owner):
            self.req("/family/agree", "POST", who, 409,
                     json=dict(context=admin_page["context"], version="family-v1"))
            self.req("/family/decide", "POST", who, 409,
                     json=self.choice(admin_page, self.f.before[0][0][0]))
        self.req("/senders", "PUT", owner, json=dict(number=self.f.sender, name="Drew"))
        page = self.agree(owner)
        self.assertEqual(page["members"], [dict(name="Drew", number=self.f.sender)])
        self.assertEqual([p["id"] for p in page["photos"]], [key])
        self.req("/family/decide", "POST", owner, json=self.choice(page, key))
        self.assertTrue(self.photo(self.family(owner), key)["shared"])
        home = self.req("/account").json()["homes"][1]["id"]
        new = bearer(self.req("/homes/"+home+"/reset", "POST").json()["code"])
        self.req("/family", who=owner, status=401)
        self.assertFalse(self.family(new)["agreed"])
        self.req("/family/agree", "POST", new, 409, json=dict(context=page["context"], version="family-v1"))

    def test_rejects_tv_stale_mode_missing_permission_and_malformed_inputs_atomically(self):
        page = self.family()
        key = self.f.before[0][0][0]
        agreement = dict(context=page["context"], version="family-v1")
        tv = self.store.pair()
        self.req("/family", who=tv, status=403)
        self.req("/family/agree", "POST", tv, 403, json=agreement)
        self.req("/family/agree", "POST", status=428, json=dict(agreement, version="2026-12"))
        self.req("/family/agree", "POST", status=422, json=dict(agreement, photos=[key]))
        self.assertFalse(self.family()["agreed"])
        body = self.choice(self.agree(), key)
        self.req("/family/decide", "POST", tv, 403, json=body)
        for change, status in ((dict(permission="true"),422), (dict(permission=1),422),
                               (dict(permission=False),403), (dict(photos=[]),422),
                               (dict(version="v0"),428), (dict(photos=body["photos"]*2),400),
                               (dict(photos=body["photos"]+[dict(id="1"*48, revision="a"*32)]),409)):
            self.req("/family/decide", "POST", status=status, json=dict(body, **change))
        self.req("/mode", "PUT", json=dict(mode="business"))
        self.req("/family", status=409)
        self.req("/family/decide", "POST", status=409, json=body)
        self.req("/mode", "PUT", json=dict(mode="personal"))
        self.req("/family/decide", "POST", status=409, json=body)
        self.assertEqual(self.photos(tv), [])

    def test_withdrawal_rechecks_cache_pairs_feed_raw_image_and_dashboard(self):
        private, tv = self.store.pair(False), self.store.pair()
        first, second = self.upload(), self.upload()
        self.req("/family/decide", "POST", json=self.choice(self.agree(), first, second))
        pair = second+"."+first
        self.assertEqual(self.photos(tv, "/slides?pair=true")[0]["id"], pair)
        screen = self.req("/account?mine=true").json()["devices"][-1]["id"]
        paths = ["/slide/"+pair+"?layout=pair", "/slide/"+first, "/image/"+first]
        for path in paths:
            self.req(path, who=tv)
        preview = "/displays/preview/"+pair+"?layout=pair&screen="+screen
        self.req(preview)
        self.req("/family/decide", "POST", json=self.choice(self.family(), first, decision="withdraw"))
        for path in paths:
            self.req(path, who=tv, status=404)
            self.req(path, who=private)
        self.req(preview, status=404)
        self.req("/library/photos/"+first+"/thumbnail", who=tv, status=403)
        self.req("/library/photos/"+first+"/thumbnail")
        self.assertEqual([p["id"] for p in self.photos(tv, "/feed")], [second])
        self.req("/family/decide", "POST", json=self.choice(self.family(), first))
        self.req("/slide/"+pair+"?layout=pair", who=tv)

    def test_rotation_preserves_sharing_caption_revokes_it_and_restoration_invalidates_old_reviews(self):
        tv = self.store.pair()
        key = self.upload()
        self.req("/family/decide", "POST", json=self.choice(self.agree(), key))
        old = self.choice(self.family(), key, decision="withdraw")
        edit = "/library/photos/"+key
        view = self.req(edit, "PATCH", json=dict(turns=1)).json()["view"]
        self.assertEqual([p["id"] for p in self.photos(tv)], [view])
        self.req("/family/decide", "POST", status=409, json=old)
        self.req("/slide/"+key, who=tv, status=404)
        self.req("/slide/"+view, who=tv)
        self.req(edit, "PATCH", self.store.yes, json=dict(caption="Updated caption"))
        self.assertEqual(self.photos(tv), [])
        stale = self.choice(self.family(), key)
        self.req("/image/"+key, "DELETE")
        self.req("/family/decide", "POST", status=409, json=stale)
        self.req("/restore/"+key, "POST")
        self.req("/family/decide", "POST", status=409, json=stale)
        self.assertEqual(self.photos(tv), [])
        self.req("/family/decide", "POST", json=self.choice(self.family(), key))
        self.assertEqual(self.photos(tv)[0]["caption"], "Updated caption")

    def test_private_caption_change_and_revert_by_older_writer_stales_only_that_photo(self):
        first, second = [p[0] for p in self.f.before[0][:2]]
        page = self.agree()
        with closing(self.f.g.connect()) as db, db:
            db.execute("UPDATE photos SET caption='Correction' WHERE id=?", (first,))
            db.execute("UPDATE photos SET caption='0' WHERE id=?", (first,))
        self.assertEqual(self.f.rows(self.f.root), self.f.before)
        self.req("/family/decide", "POST", status=409, json=self.choice(page, first, second))
        self.assertFalse(self.photo(self.family(), second)["shared"])
        self.req("/family/decide", "POST", json=self.choice(page, second))

    def test_legacy_permission_remains_amazon_only_and_stop_works_on_rollback(self):
        tv = self.store.pair()
        old, upgraded = self.upload(self.store.yes), self.upload(self.store.yes)
        page = self.agree()
        self.assertEqual(self.photo(page, old)["scope"], "amazon")
        self.req("/family/decide", "POST", json=self.choice(page, upgraded))
        page = self.family()
        self.assertEqual(self.photo(page, old)["scope"], "amazon")
        self.assertEqual(self.photo(page, upgraded)["scope"], "family")
        self.req("/family/decide", "POST", json=self.choice(page, old, upgraded, decision="withdraw"))
        self.assertEqual(self.photos(tv), [])
        self.req("/family/decide", "POST", json=self.choice(self.family(), upgraded))
        self.assertEqual([p["id"] for p in self.photos(tv)], [upgraded])
        with closing(self.f.g.connect()) as db:
            # The exact permission boundary used by the previous server.
            self.assertEqual(db.execute("""SELECT sm.photo FROM store_media sm
                LEFT JOIN store_authors sa ON sa.author=sm.author WHERE sm.terms='2026-12'
                AND (sm.author IS NULL OR (sa.terms=sm.terms AND sa.ticket=sm.ticket))""").fetchall(), [])

    def test_opt_out_covers_private_queued_and_upgraded_sender_items_even_after_new_opt_in(self):
        tv = self.store.pair()
        self.agree()
        self.store.text("Before the Amazon terms", True)
        self.assertTrue(self.f.g.process())
        self.store.text("FRAMELEE AGREE")
        self.store.text("With an earlier grant", True)
        self.assertTrue(self.f.g.process())
        page = self.family()
        old, private = [p["id"] for p in page["photos"][:2]]
        self.req("/family/decide", "POST", json=self.choice(page, old, private))
        self.assertEqual(len(self.photos(tv)), 2)
        self.store.text("Queued before withdrawal", True)
        self.store.text("FRAMELEE OFF")
        self.store.text("FRAMELEE AGREE")
        self.assertTrue(self.f.g.process())
        self.assertEqual(self.photos(tv), [])
        page = self.family()
        queued = page["photos"][0]["id"]
        for key in (old, private, queued):
            self.assertFalse(self.photo(page, key)["can_share"])
            self.req("/family/decide", "POST", status=403, json=self.choice(page, key))
        self.req("/library/photos/"+old, "PATCH", self.store.yes, json=dict(caption="Changed"))
        self.req("/image/"+old, "DELETE")
        self.req("/restore/"+old, "POST")
        self.req("/family/decide", "POST", status=403, json=self.choice(self.family(), old))
        self.assertEqual(self.photos(tv), [])
        # A historic display name alone conveys neither authorship nor a veto.
        self.f.g.save(self.store.jpg, "Original", "Unknown sender")
        page = self.family()
        unknown = page["photos"][0]["id"]
        self.req("/family/decide", "POST", json=self.choice(page, unknown))
        self.assertEqual([p["id"] for p in self.photos(tv)], [unknown])

    def test_old_withdrawn_sender_ticket_also_protects_a_later_private_message(self):
        tv = self.store.pair()
        self.store.text("FRAMELEE AGREE")
        self.store.text("Originally permitted", True)
        self.assertTrue(self.f.g.process())
        with closing(self.f.g.connect()) as db, db:
            # An upgraded 4.0 gallery has no new opt-out records. Its old
            # photo still has a sender ticket invalidated by an earlier OFF.
            db.execute("DELETE FROM store_authors")
            db.execute("DELETE FROM family_optouts")
        self.store.text("Still private", True)
        self.assertTrue(self.f.g.process())
        self.store.text("FRAMELEE AGREE")
        page = self.agree()
        for photo in page["photos"][:2]:
            self.assertFalse(photo["can_share"], photo["caption"])
            self.req("/family/decide", "POST", status=403, json=self.choice(page, photo["id"]))
        self.store.text("New grant", True)
        self.assertTrue(self.f.g.process())
        self.assertEqual([p["caption"] for p in self.photos(tv)], ["New grant"])

    def upgrade_with_pending_withdrawal(self):
        from pilot.media import setup_gallery
        self.store.text("FRAMELEE AGREE")
        self.store.text("Pending at upgrade", True)
        with closing(self.f.g.connect()) as db, db:
            # Only the old queue ticket survives on this synthetic 4.0 volume.
            db.execute("DELETE FROM store_authors")
            db.execute("DELETE FROM family_optouts")
            job = db.execute("SELECT job FROM store_jobs").fetchone()[0]
        before = self.f.rows(self.f.root)
        setup_gallery(self.f.g.db, existing=True)
        setup_gallery(self.f.g.db, existing=True)
        self.assertEqual(self.f.rows(self.f.root), before)
        self.assertFalse(self.family()["agreed"])
        return job

    def test_upgrade_with_pending_withdrawn_ticket_protects_next_private_message(self):
        self.upgrade_with_pending_withdrawal()
        self.store.text("New private photo", True)
        self.assertTrue(self.f.g.process())
        self.assertTrue(self.f.g.process())
        page = self.agree()
        for p in page["photos"][:2]:
            self.req("/family/decide", "POST", status=403, json=self.choice(page, p["id"]))

    def test_failed_legacy_job_cannot_erase_the_only_withdrawal_evidence(self):
        from pilot import business
        job = self.upgrade_with_pending_withdrawal()
        business.retry(self.f.g, job, 4, False)
        self.assertFalse(self.f.g.process())
        self.store.text("After failure", True)
        self.assertTrue(self.f.g.process())
        page = self.agree()
        self.req("/family/decide", "POST", status=403, json=self.choice(page, page["photos"][0]["id"]))

    def test_verified_erasure_keeps_legacy_withdrawal_for_next_private_message(self):
        from pilot import media, sharing
        from pilot.privacy_ops import remove_photo
        owner = bearer(self.req("/homes", "POST", json=dict(name="A", number=self.f.other)).json()["code"])
        home = self.req("/account").json()["homes"][1]["id"]
        gallery = media.Gallery(self.f.root/"households-v2"/home, existing=True)
        key = self.upload(owner)
        self.req("/image/"+key, "DELETE", owner)
        payload = {"id":"after-erasure", "from":{"phone_number":self.f.sender},
                   "to":[{"phone_number":self.f.other}], "media":[{"url":"https://media.telnyx.com/example.jpg"}]}
        with closing(gallery.connect()) as db, db:
            tag = sharing.author(db, payload, False)
            db.execute("INSERT INTO store_media VALUES(?,?,'invalid','2026-12',1)", (key,tag))
            # A verified 4.0 copy can be processed before its first upgrade.
            db.execute("DROP VIEW IF EXISTS family_ticket_sources")
            db.execute("DROP TABLE family_optouts")
        remove_photo(gallery.db, key)
        with closing(gallery.connect()) as db:
            self.assertIsNone(db.execute("SELECT photo FROM store_media WHERE photo=?", (key,)).fetchone())
        media.setup_gallery(gallery.db, existing=True)
        gallery.queue(payload, "Approved sender")
        with patch.object(media, "fetch", return_value=self.store.jpg):
            self.assertTrue(gallery.process())
        page = self.agree(owner)
        self.req("/family/decide", "POST", owner, 403, json=self.choice(page, page["photos"][0]["id"]))

    def test_legacy_writer_off_hides_ticketless_family_photo_after_reupgrade(self):
        from pilot.media import setup_gallery
        tv = self.store.pair()
        self.store.text("Initially private", True)
        self.assertTrue(self.f.g.process())
        page = self.agree()
        key = page["photos"][0]["id"]
        self.req("/family/decide", "POST", json=self.choice(page, key))
        self.assertEqual([p["id"] for p in self.photos(tv)], [key])
        self.store.text("FRAMELEE AGREE")
        with closing(self.f.g.connect()) as db, db:
            # 4.0 OFF removes the known author receipt and records no other tag.
            self.assertEqual(db.execute("DELETE FROM store_authors").rowcount, 1)
        setup_gallery(self.f.g.db, existing=True)
        self.assertEqual(self.photos(tv), [])
        self.store.text("FRAMELEE AGREE")
        self.assertEqual(self.photos(tv), [])
        self.req("/family/decide", "POST", status=403, json=self.choice(self.family(), key))

    def test_owner_registration_and_restart_keep_agreement_but_old_server_reset_does_not(self):
        portal = {"X-Frame":"portal"}
        code = self.req("/homes", "POST", json=dict(name="A", number=self.f.other)).json()["code"]
        self.req("/login", "POST", portal, json={"password":code})
        page = self.agree(portal)
        self.req("/register", "POST", portal, json={"email":"a@example.org", "password":"A test passphrase"})
        self.assertTrue(self.family(portal)["agreed"])
        with TestClient(self.f.build(), base_url="https://example.org") as reopened:
            headers = portal | {"Cookie":"ff24="+self.store.c.cookies["ff24"]}
            result = reopened.get("/manage/family", headers=headers).raise_for_status().json()
            self.assertTrue(result["agreed"])
        home = self.req("/account").json()["homes"][1]["id"]
        new = "replacement-owner"
        with closing(sqlite3.connect(self.f.root/"households-v2"/"pilot.sqlite")) as users, users:
            # The 4.0 reset transaction is unaware of family sharing.
            users.execute("UPDATE homes SET owner=?,tv=NULL WHERE id=?", (hashlib.sha256(new.encode()).hexdigest(),home))
            users.execute("DELETE FROM sessions WHERE principal=?", (home,))
            users.execute("DELETE FROM accounts WHERE principal=?", (home,))
        self.assertFalse(self.family(bearer(new))["agreed"])
        self.req("/family/agree", "POST", bearer(new), 409,
                 json=dict(context=page["context"], version="family-v1"))

    def test_revoked_login_during_conversion_cannot_save_a_shared_upload(self):
        from pilot import media
        owner = bearer(self.req("/family-code", "POST").json()["code"])
        page = self.agree(owner)
        path = "/library/upload?context="+self.req("/library", who=owner).json()["context"]
        headers = owner | {"X-Framelee-Family":"family-v1", "X-Framelee-Permission":"true",
                           "X-Framelee-Family-Context":page["context"]}
        normalize = media.normalize

        def replace_during_conversion(raw):
            jpeg = normalize(raw)
            self.req("/family-code", "POST")
            return jpeg

        with patch.object(media, "normalize", side_effect=replace_during_conversion):
            self.req(path, "POST", headers, 401, content=self.store.jpg)
        self.assertEqual(self.f.rows(self.f.root), self.f.before)

    def test_member_refusal_survives_owner_edits_removal_and_attempted_withdrawal(self):
        tv = self.store.pair()
        self.agree()
        key = self.upload()
        with closing(self.f.g.connect()) as db, db:
            db.execute("""INSERT INTO family_decisions(photo,actor,role,terms,decision,recorded,revision)
                          VALUES(?,'member-a','member','family-v1','decline',1,'example')""", (key,))
        self.req("/library/photos/"+key, "PATCH", self.store.yes, json=dict(caption="New"))
        self.req("/image/"+key, "DELETE")
        self.req("/restore/"+key, "POST")
        page = self.family()
        for decision in ("withdraw", "share"):
            self.req("/family/decide", "POST", status=403, json=self.choice(page, key, decision=decision))
        self.assertEqual(self.photos(tv), [])

    def test_future_web_upload_choice_is_explicit_per_upload_and_bound_to_the_actor(self):
        tv = self.store.pair()
        page = self.family()
        headers = self.f.admin | {"X-Framelee-Family":"family-v1", "X-Framelee-Permission":"true",
                                  "X-Framelee-Family-Context":page["context"]}
        path = "/library/upload?context="+self.req("/library").json()["context"]
        self.req(path, "POST", headers, 428, content=self.store.jpg)
        self.agree()
        for change, status in (({"X-Framelee-Permission":"yes"},403), ({"X-Framelee-Family":"2026-12"},428),
                               ({"X-Framelee-Family-Context":"older"},409)):
            self.req(path, "POST", headers | change, status, content=self.store.jpg)
        owner = bearer(self.req("/family-code", "POST").json()["code"])
        self.agree(owner)
        self.req(path, "POST", headers | owner, 409, content=self.store.jpg)
        self.upload()
        shown = self.req(path, "POST", headers, content=self.store.jpg).json()["id"]
        self.upload()
        self.assertEqual([p["id"] for p in self.photos(tv)], [shown])
        self.assertEqual(len(self.family()["photos"]), 103)

    def test_verified_removed_photo_cleanup_erases_decision_and_revision_but_keeps_agreement(self):
        from pilot.privacy_ops import remove_photo
        owner = bearer(self.req("/homes", "POST", json=dict(name="B", number=self.f.other)).json()["code"])
        home = self.req("/account").json()["homes"][1]["id"]
        key = self.upload(owner)
        self.req("/family/decide", "POST", owner, json=self.choice(self.agree(owner), key))
        self.req("/image/"+key, "DELETE", owner)
        path = self.f.root/"households-v2"/home/"photos.sqlite"
        remove_photo(path, key)
        with closing(sqlite3.connect(path)) as db:
            for table in ("family_decisions", "family_revisions"):
                self.assertEqual(db.execute("SELECT count(*) FROM "+table+" WHERE photo=?", (key,)).fetchone()[0], 0)
        self.assertTrue(self.family(owner)["agreed"])

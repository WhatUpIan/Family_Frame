"""Household-level comparisons must never change a gallery or block a TV."""
import secrets
import sqlite3
import unittest
from contextlib import closing, contextmanager
from unittest.mock import patch

from fastapi.testclient import TestClient

from backup_tool import REGISTRY
import test_upgrade


class HouseholdPlans(unittest.TestCase):
    def setUp(self):
        self.f = test_upgrade.InPlace()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.admin = self.f.admin
        self.c = self.client()

    def client(self):
        c = TestClient(self.f.build(), base_url="https://example.org/manage/")
        self.addCleanup(c.close)
        return c

    @contextmanager
    def registry(self):
        with closing(sqlite3.connect(self.f.root / REGISTRY)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            yield db

    def saved(self):
        with self.registry() as db:
            return {r["home"]: dict(r) for r in db.execute("SELECT * FROM household_plans")}

    def create(self, mode="personal", number=None, **extra):
        contact = dict(name="West", number=number or self.f.other, mode=mode, **extra)
        result = self.c.post("homes", headers=self.admin, json=contact).raise_for_status().json()
        homes = self.c.get("account", headers=self.admin).raise_for_status().json()["homes"]
        return homes[-1]["id"], test_upgrade.bearer(result.get("code", ""))

    def legacy_registry(self):
        # Recreate the pre-plan registry in this disposable fixture.
        with self.registry() as db:
            for table in ("plan_changes", "household_plans", "plan_migration"):
                db.execute("DROP TABLE IF EXISTS " + table)

    def test_migrate_original_pending_invite_and_business_once(self):
        invitation = dict(name="Pat", request_id=secrets.token_hex(16), method="link")
        pending, _ = self.create(invite=invitation)
        business, owner = self.create("business", "+12025550199")
        self.legacy_registry()
        with self.registry() as db:
            before = [tuple(r) for r in db.execute("SELECT * FROM invitations")]
            self.assertTrue(before)
        c = self.client()
        initial = self.saved()
        self.assertEqual({k: v["plan"] for k, v in initial.items()},
                         {"original": "family_plus", pending: "family_plus", business: "business"})
        self.assertTrue(all(v["grandfathered"] for v in initial.values()))
        c.put("mode", headers=owner, json={"mode": "personal"}).raise_for_status()
        self.client()
        self.client()
        self.assertEqual(initial, self.saved())
        with self.registry() as db:
            self.assertEqual([tuple(r) for r in db.execute("SELECT * FROM invitations")], before)
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("UPDATE household_plans SET grandfathered=0 WHERE home='original'")
        self.assertEqual(self.f.rows(self.f.root), self.f.before)
        self.assertEqual((self.f.root / "tv-token").read_text(), self.f.token)

    def test_original_business_mode_and_label_fallback(self):
        self.c.put("mode", headers=self.admin, json={"mode": "business"}).raise_for_status()
        self.legacy_registry()
        self.client()
        self.assertEqual(self.saved()["original"]["plan"], "business")
        self.legacy_registry()
        with patch("pilot.business.enabled", side_effect=sqlite3.OperationalError("mode unavailable")):
            self.client()
        self.assertEqual(self.saved()["original"]["plan"], "family_plus")
        self.assertTrue(self.saved()["original"]["grandfathered"])

    def test_new_modes_ignore_supplied_plan_and_survive_reset_and_restarts(self):
        personal, owner = self.create(plan="business", grandfathered=True)
        venue, _ = self.create("business", "+12025550199")
        before = self.saved()
        self.assertEqual(before[personal]["plan"], "free")
        self.assertEqual(before[venue]["plan"], "business")
        self.assertFalse(before[personal]["grandfathered"] or before[venue]["grandfathered"])
        self.c.put("mode", headers=owner, json={"mode": "business"}).raise_for_status()
        self.c.post(f"homes/{personal}/reset", headers=self.admin).raise_for_status()
        self.client()
        self.assertEqual(self.saved(), before)

    def test_enrollment_and_plan_rollback_together(self):
        with patch("pilot.app.Gallery", side_effect=OSError("no space")):
            r = self.c.post("homes", headers=self.admin, json={"name": "Test", "number": self.f.other})
        self.assertEqual(r.status_code, 503)
        self.assertEqual(set(self.saved()), {"original"})
        with self.registry() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM homes").fetchone()[0], 0)
            db.execute("""CREATE TRIGGER fail_insert BEFORE INSERT ON household_plans
                          BEGIN SELECT RAISE(ABORT,'No new rows'); END""")
        r = self.c.post("homes", headers=self.admin, json={"name": "Test", "number": self.f.other})
        self.assertEqual(r.status_code, 503)
        self.assertEqual(set(self.saved()), {"original"})
        with self.registry() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM homes").fetchone()[0], 0)
            db.execute("DROP TRIGGER fail_insert")
        home, _ = self.create()
        self.assertEqual(set(self.saved()), {"original", home})

    def test_partial_records_never_backfill_new_homes_or_break_playback(self):
        home, _ = self.create()
        with self.registry() as db:
            db.execute("DELETE FROM household_plans WHERE home=?", (home,))
        for statement in (None, "DELETE FROM plan_migration"):
            if statement:
                with self.registry() as db:
                    db.execute(statement)
            c = self.client()
            self.assertEqual(set(self.saved()), {"original"})
            self.assertEqual(c.get("account", headers=self.admin).status_code, 200)
            self.assertEqual(len(c.get("https://example.org/feed", headers=self.f.tv).raise_for_status().json()["photos"]), 100)

    def test_partial_coverage_stops_plan_writes_even_when_storage_checks_pass(self):
        missing, owner = self.create()
        with self.registry() as db:
            db.execute("DELETE FROM household_plans WHERE home=?", (missing,))
        c = self.client()
        health = c.post("operations/check", headers=self.admin).raise_for_status().json()
        self.assertTrue(all(entry["status"] == "passed" for entry in health["databases"]))
        self.assertIs(c.get("plans", headers=self.admin).json().get("complete"), False)
        before = self.saved()
        enroll = c.post("homes", headers=self.admin, json=dict(name="Next", number="+12025550199"))
        grant = c.put("homes/original/plan", headers=self.admin, json=dict(plan="free", revision=1))
        self.assertEqual((enroll.status_code, grant.status_code), (503, 503))
        self.assertEqual(self.saved(), before)
        self.assertEqual(len(c.get("account", headers=self.admin).json()["homes"]), 2)
        self.assertEqual(c.get("slides", headers=self.pair(owner)).status_code, 200)

    def test_migration_is_atomic_and_standalone_has_no_original(self):
        from pilot import plans
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE homes(id TEXT PRIMARY KEY)")
            db.execute("INSERT INTO homes VALUES('pending')")
            db.commit()
            with patch("pilot.plans.business.enabled", side_effect=ValueError("unexpected")):
                with self.assertRaises(ValueError):
                    plans.setup(db, {"pending": self.f.g}, None)
            self.assertFalse(db.execute("SELECT name FROM sqlite_schema WHERE name LIKE '%plan%'").fetchall())
            plans.setup(db, {"pending": self.f.g}, None)
            self.assertEqual(db.execute("SELECT home,plan FROM household_plans").fetchall(),
                             [("pending", "family_plus")])

    def view(self, headers):
        response = self.c.get("plan", headers=headers).raise_for_status()
        self.assertIn("no-store", response.headers["cache-control"])
        result = response.json()
        self.assertIs(result["billing_enabled"], False)
        return result

    def pair(self, owner, store=False):
        from pilot.sharing import TERMS
        ch = self.c.post("pair/start", headers={"X-Framelee-Channel": "amazon"} if store else {})
        code = ch.raise_for_status().json()
        body = dict(code=code["code"], name="Shared screen", plan="business")
        if store:
            body["terms"] = TERMS
        self.c.post("pair/approve", headers=owner, json=body).raise_for_status()
        poll = self.c.post("pair/poll", headers=test_upgrade.bearer(code["secret"]))
        return test_upgrade.bearer(poll.raise_for_status().json()["token"])

    def test_role_boundaries_catalog_and_no_cross_household_details(self):
        import hashlib
        from pilot import store_review
        home, owner = self.create()
        other, _ = self.create("business", "+12025550199")
        overview = self.c.get("plans", headers=self.admin).raise_for_status().json()
        self.assertIs(overview["billing_enabled"], False)
        self.assertEqual([row["home"] for row in overview["homes"]], ["original", home, other])
        self.assertEqual([(p["name"], p["proposed_tvs"], p["proposed_photos"]) for p in overview["catalog"]],
                         [("Free", 1, 50), ("Family Plus", 5, 1000), ("Business", 3, 2500)])
        self.assertEqual(self.view(self.admin)["photos"], 100)
        plan = self.view(owner)
        self.assertEqual(plan["name"], "Free")
        self.assertEqual(plan["source"], "enrollment")
        for private in (home, other, self.f.number, self.f.other, "original", "catalog"):
            self.assertNotIn(private, str(plan))
        self.assertEqual(self.c.get("plan?home=original", headers=owner).json(), plan)
        tv = self.pair(owner)
        secret = secrets.token_urlsafe(24)
        with self.registry() as db:
            store_review.provision(db, hashlib.sha256(secret.encode()).hexdigest(), 1)
        ch = self.c.post("pair/start", headers={"X-Framelee-Channel": "amazon"}).json()
        self.c.post("review/pair", headers={"X-Frame": "website"},
                    json=dict(login="amazon-review", access=secret, code=ch["code"], agree=True)).raise_for_status()
        sample = self.c.post("pair/poll", headers=test_upgrade.bearer(ch["secret"])).json()
        reviewer = test_upgrade.bearer(sample["token"])
        self.assertEqual(self.view(owner)["tvs"], 1)
        self.assertEqual(self.view(self.admin)["tvs"], 0)
        for auth in ({}, tv, reviewer, self.f.tv, owner):
            if auth != owner:
                self.assertIn(self.c.get("plan", headers=auth).status_code, (401, 403))
            self.assertIn(self.c.get("plans", headers=auth).status_code, (401, 403))
            deny = self.c.put(f"homes/{home}/plan", headers=auth, json=dict(plan="business", revision=1))
            self.assertIn(deny.status_code, (401, 403))
        self.assertEqual(self.view(owner)["name"], "Free")

    def test_free_allows_upload_texting_and_two_distinct_screens(self):
        from pilot.media import Gallery
        from test_slides import jpeg
        home, owner = self.create()
        self.c.post("roku", headers=owner).raise_for_status()
        self.assertEqual(self.view(owner)["tvs"], 0)
        gallery = Gallery(self.f.root / "households-v2" / home, existing=True)
        image = jpeg(100, 100, "green")
        with closing(gallery.connect()) as db, db:
            db.executemany("INSERT INTO photos VALUES(?,'Mom','Test',?)",
                           ((secrets.token_hex(24), image) for _ in range(50)))
        tv = self.pair(owner)
        amazon = self.pair(owner, store=True)
        upload = self.c.post("library/upload", headers=owner, content=image).raise_for_status().json()
        view = self.view(owner)
        self.assertEqual((view["tvs"], view["photos"]), (2, 51))
        self.assertEqual((view["proposed_tvs"], view["proposed_photos"]), (1, 50))
        self.assertEqual(view["plan"], "free")
        self.c.put("senders", headers=owner, json=dict(number=self.f.sender, name="One")).raise_for_status()
        with closing(TestClient(self.c.app, base_url="https://example.org")) as root:
            self.f.send(root, self.f.other)
        with patch("pilot.media.fetch", return_value=image):
            self.assertTrue(gallery.process())
        self.assertEqual(self.view(owner)["photos"], 52)
        slides = self.c.get("slides", headers=tv).raise_for_status().json()
        self.assertEqual(len(slides["photos"]), 52)
        self.assertNotIn("plan", slides)
        # Store screens still require independent consent for each shared photo.
        self.assertFalse(self.c.get("slides", headers=amazon).raise_for_status().json()["photos"])
        self.c.delete("image/" + upload["id"], headers=owner).raise_for_status()
        self.assertEqual(self.view(owner)["photos"], 51)
        self.c.post("restore/" + upload["id"], headers=owner).raise_for_status()
        self.assertEqual(self.view(owner)["photos"], 52)
        device = self.c.get("account", headers=owner).json()["devices"][0]
        self.c.delete("devices/" + device["id"], headers=owner).raise_for_status()
        self.assertEqual(self.view(owner)["tvs"], 1)

    def test_active_photos_across_modes_exclude_expired_guests_and_non_photos(self):
        self.c.put("mode", headers=self.admin, json={"mode": "business"}).raise_for_status()
        with closing(self.f.g.connect()) as db, db:
            db.execute("UPDATE display_settings SET logo=X'01'")
            db.execute("INSERT INTO promotions VALUES('promo','Offer',1,X'12')")
            db.execute("INSERT INTO review_queue VALUES('pending','Pending',X'13')")
            db.execute("INSERT INTO business_removed VALUES('gone','Test','Removed',X'14')")
            for photo in ("expired", "visible"):
                db.execute("INSERT INTO business_photos VALUES(?,'Test','Guest',X'15')", (photo,))
            db.execute("INSERT INTO guest_expiry VALUES('expired',1)")
        view = self.view(self.admin)
        self.assertEqual(view["name"], "Family Plus")
        self.assertEqual(view["photos"], 101)
        self.c.put("mode", headers=self.admin, json={"mode": "personal"}).raise_for_status()
        self.assertEqual(self.view(self.admin), view)
        with closing(self.f.g.connect()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM business_photos").fetchone()[0], 2)

    def test_grants_are_strict_atomic_persistent_and_reject_stale_revisions(self):
        url = "homes/original/plan"
        body = dict(plan="free", revision=1)
        initial = self.view(self.admin)
        self.assertTrue(initial["grandfathered"])
        for change in (dict(plan="paid"), dict(grandfathered=False), dict(source="administrator"),
                       dict(billing_enabled=True), dict(revision=True), dict(revision=1.0),
                       dict(revision=-1), dict(revision=2**65), dict(revision="1")):
            self.assertEqual(self.c.put(url, headers=self.admin, json=body | change).status_code, 422)
        self.assertEqual(self.c.put("homes/no-such/plan", headers=self.admin, json=body).status_code, 404)
        portal = {"X-Frame": "portal"}
        self.c.post("login", headers=portal, json={"password": self.f.password}).raise_for_status()
        self.assertEqual(self.c.put(url, headers=portal | {"X-Frame-Context": "another"},
                                    json=body).status_code, 412)
        with self.registry() as db:
            db.execute("""CREATE TRIGGER no_history BEFORE INSERT ON plan_changes
                       BEGIN SELECT RAISE(ABORT,'Private details'); END""")
        failure = self.c.put(url, headers=self.admin, json=body)
        self.assertEqual(failure.status_code, 503)
        self.assertNotIn("Private details", failure.text)
        self.assertEqual(self.view(self.admin), initial)
        with self.registry() as db:
            db.execute("DROP TRIGGER no_history")
        result = self.c.put(url, headers=self.admin, json=body).raise_for_status().json()
        self.assertIs(result["billing_enabled"], False)
        stale = self.c.put(url, headers=self.admin, json=body | {"plan": "business"})
        self.assertEqual(stale.status_code, 409)
        self.c.put(url, headers=self.admin, json=dict(plan="free", revision=2)).raise_for_status()
        current = self.view(self.admin)
        self.assertEqual(current["revision"], 2)
        self.assertEqual(current["name"], "Free")
        self.assertEqual(current["source"], "administrator")
        self.assertTrue(current["grandfathered"])
        self.assertEqual(self.client().get("plan", headers=self.admin).json(), current)
        with self.registry() as db:
            history = [tuple(r) for r in db.execute("SELECT home,revision,previous,plan FROM plan_changes")]
            self.assertEqual(history, [("original", 2, "family_plus", "free")])
        self.assertEqual(self.f.rows(self.f.root), self.f.before)

    def test_grant_rechecks_a_login_replaced_before_the_write_transaction(self):
        from pilot import accounts
        home, owner = self.create()
        portal = {"X-Frame": "portal", "X-Frame-Context": "admin"}
        url = f"homes/{home}/plan"
        change = dict(plan="family_plus", revision=1)

        def login(auth):
            self.c.post("login", headers={"X-Frame": "portal"},
                        json={"password": auth["Authorization"].split(" ", 1)[1]}).raise_for_status()

        login(self.admin)
        session = accounts.session
        switched = False

        def switch_while_authorizing(db, request, digest):
            nonlocal switched
            user = session(db, request, digest)
            if not switched:
                switched = True
                login(owner)  # another tab commits before the grant obtains its write lock
            return user

        with patch.object(accounts, "session", side_effect=switch_while_authorizing):
            result = self.c.put(url, headers=portal, json=change)
        self.assertTrue(switched)
        self.assertEqual(result.status_code, 401)
        self.assertEqual(self.view(owner)["revision"], 1)
        self.assertEqual(self.c.put(url, headers=portal, json=change).status_code, 412)
        login(self.admin)
        self.assertEqual(self.c.put(url, headers=portal, json=change).raise_for_status().json()["revision"], 2)

    def test_simultaneous_admin_grants_can_only_commit_one_revision(self):
        from concurrent.futures import ThreadPoolExecutor
        home, owner = self.create()
        path = f"homes/{home}/plan"
        def grant(plan):
            return self.c.put(path, headers=self.admin, json=dict(plan=plan, revision=1)).status_code
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(grant, ("family_plus", "business"))), [200, 409])
        self.assertEqual(self.view(owner)["revision"], 2)
        with self.registry() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM plan_changes").fetchone()[0], 1)

    def test_unavailable_measurements_and_missing_and_partial_records(self):
        home, owner = self.create()
        with patch("pilot.media.Gallery.connect", side_effect=sqlite3.OperationalError("unavailable")):
            self.assertIsNone(self.view(owner)["photos"])
            self.assertEqual(self.view(owner)["tvs"], 0)
            overview = self.c.get("plans", headers=self.admin).raise_for_status().json()
            self.assertEqual(overview["homes"][0]["photos"], 100)
            self.assertIsNone(overview["homes"][1]["photos"])
        with self.registry() as db:
            db.execute("DELETE FROM household_plans WHERE home=?", (home,))
        self.assertEqual(self.c.get("plan", headers=owner).status_code, 503)
        overview = self.c.get("plans", headers=self.admin).raise_for_status().json()
        self.assertEqual(overview["homes"][1], dict(home=home, unavailable=True))
        self.assertEqual(self.c.put(f"homes/{home}/plan", headers=self.admin,
                                    json=dict(plan="free", revision=1)).status_code, 503)
        with self.registry() as db:
            db.execute("DELETE FROM plan_migration")
        self.assertEqual(self.c.get("plan", headers=self.admin).status_code, 503)
        self.assertEqual(self.c.get("plans", headers=self.admin).status_code, 503)
        self.assertEqual(self.c.get("account", headers=owner).status_code, 200)
        self.assertEqual(self.c.get("slides", headers=self.pair(owner)).status_code, 200)

    def test_lost_grant_history_is_reported_without_a_new_migration_or_new_enrollment(self):
        home, _ = self.create()
        self.c.put(f"homes/{home}/plan", headers=self.admin,
                   json=dict(plan="business", revision=1)).raise_for_status()
        self.c.post(f"homes/{home}/reset", headers=self.admin).raise_for_status()
        self.assertEqual(self.saved()[home]["plan"], "business")
        with self.registry() as db:
            db.execute("DELETE FROM plan_changes")
        self.assertEqual(self.c.get("plans", headers=self.admin).status_code, 503)
        with self.registry() as db:
            db.execute("DROP TABLE plan_changes")
        c = self.client()
        self.assertEqual(c.get("plans", headers=self.admin).status_code, 503)
        self.assertEqual(c.get("account", headers=self.admin).status_code, 200)
        result = c.post("homes", headers=self.admin, json={"name": "Next", "number": "+12025550199"})
        self.assertEqual(result.status_code, 503)
        self.assertEqual(set(self.saved()), {"original", home})
        with self.registry() as db:
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_schema WHERE name='plan_changes'").fetchone())

    def test_partial_grant_history_cannot_replace_a_later_plan(self):
        from pilot import plans
        home, owner = self.create()
        url = f"homes/{home}/plan"
        for revision, plan in enumerate(("family_plus", "business"), start=1):
            self.c.put(url, headers=self.admin, json=dict(plan=plan, revision=revision)).raise_for_status()
        self.assertEqual(self.view(owner)["revision"], 3)
        cases = {
            "missing earlier grant": "DELETE FROM plan_changes WHERE revision=2",
            "regressed to enrollment": "UPDATE household_plans SET revision=1,plan='free' WHERE revision=3",
            "future change": "UPDATE household_plans SET revision=2,plan='family_plus' WHERE revision=3",
            "broken chain": "UPDATE plan_changes SET previous='free' WHERE revision=3",
            "unknown plan": "UPDATE plan_changes SET previous='unknown' WHERE revision=2",
            "no change": "UPDATE plan_changes SET previous=plan WHERE revision=2",
            "extra initial grant": "INSERT INTO plan_changes VALUES('original',1,'business','family_plus',1)",
            "orphan": "INSERT INTO plan_changes VALUES('missing',2,'free','business',1)",
        }
        with self.registry() as db:
            db.execute("PRAGMA foreign_keys=OFF")  # emulate a restore from mismatched tables
            for case, statement in cases.items():
                with self.subTest(case=case):
                    db.execute(statement)
                    try:
                        with self.assertRaises(sqlite3.DatabaseError):
                            plans.require_ready(db)
                    finally:
                        db.rollback()
            plans.require_ready(db)
            db.execute("UPDATE household_plans SET revision=1,plan='free' WHERE revision=3")
        c = self.client()
        self.assertEqual(c.get("plan", headers=owner).status_code, 503)
        self.assertEqual(c.get("plans", headers=self.admin).status_code, 503)
        self.assertEqual(c.put(url, headers=self.admin, json=dict(plan="business", revision=1)).status_code, 503)
        self.assertEqual(c.get("account", headers=owner).status_code, 200)
        self.assertEqual(c.get("slides", headers=self.pair(owner)).status_code, 200)
        self.assertEqual(self.saved()[home]["revision"], 1)

    def test_original_owner_and_admin_share_one_protected_plan(self):
        code = self.c.post("family-code", headers=self.admin).raise_for_status().json()["code"]
        owner = test_upgrade.bearer(code)
        self.assertEqual(self.view(owner), self.view(self.admin))
        self.c.put("homes/original/plan", headers=self.admin,
                   json=dict(plan="business", revision=1)).raise_for_status()
        self.assertTrue(self.view(owner)["grandfathered"])
        self.assertEqual(self.view(owner)["name"], "Business")
        self.assertEqual(self.c.get("mode", headers=owner).json()["mode"], "personal")
        self.assertEqual(self.c.get("plans", headers=owner).status_code, 403)

    def test_portal_plan_controls_do_not_shadow_slide_scheduling(self):
        from collections import Counter
        from test_public_site import Markup
        page = Markup()
        page.feed(self.c.get("https://example.org/manage/").raise_for_status().text)
        self.assertEqual([key for key, n in Counter(page.ids).items() if n > 1], [])
        for key in ("planDialog", "planForm", "grantDialog", "grantForm"):
            self.assertIn(key, page.ids)

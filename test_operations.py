"""Administrative health information contains counts and never exposes gallery contents."""
import io
import json
import sqlite3
import time
import unittest
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import patch
from zipfile import ZipFile

from fastapi.testclient import TestClient

import test_business
import upgrade
from pilot import business
from pilot.app import digest
from test_upgrade import bearer


class Operations(unittest.TestCase):
    def setUp(self):
        self.frame = test_business.Business()
        self.frame.setUp()
        self.addCleanup(self.frame.doCleanups)
        self.original = self.frame.f
        self.owner, self.gallery, self.tv = self.frame.enroll()

    def status(self):
        result = self.frame.request("/manage/operations")
        self.assertIn("no-store", result.headers["cache-control"])
        return result.json()

    def test_operator_only_and_no_private_content(self):
        for path, method in [("/manage/operations", "GET"), ("/manage/operations/check", "POST")]:
            self.assertEqual(self.frame.c.request(method, path).status_code, 401)
            for who in (self.owner, self.tv):
                self.frame.request(path, method, who=who, status=403)
        f = self.original
        first = self.frame.request("/manage/archive").json()["photos"][0]
        self.frame.request("/manage/image/" + first["id"], "DELETE")
        self.frame.text(f.other)
        self.assertTrue(self.gallery.process())
        guest, = self.frame.queue(self.owner)
        self.frame.request("/manage/business/review/" + guest["id"], "POST", self.owner,
                           json={"caption": "Private caption"})
        self.frame.request("/manage/image/" + guest["id"], "DELETE", self.owner)
        self.frame.text(f.other)
        self.assertTrue(self.gallery.process())
        self.frame.text(f.other)
        self.frame.request("/manage/business/promotions?title=Hidden-promotion", "POST",
                           self.owner, content=self.frame.raw)
        self.frame.request("/manage/business/logo", "PUT", self.owner, content=self.frame.raw)
        self.frame.request("/manage/slides", who=self.tv)
        data = self.status()
        for private in (f.number, f.other, f.token, f.password, first["id"], guest["id"],
                        "Private caption", "Hidden-promotion", "For review", "Lobby", "https://", str(f.root)):
            self.assertNotIn(private, str(data))
        original, cafe = data["frames"]
        self.assertEqual(original["media"]["personal"]["count"], 99)
        self.assertEqual(original["media"]["personal"]["bytes"], 99 * 5)
        self.assertEqual(original["media"]["personal_removed"]["count"], 1)
        self.assertEqual(original["media"]["personal_removed"]["bytes"], 5)
        self.assertTrue(original["screens"]["legacy"])
        self.assertEqual(cafe["mode"], "business")
        self.assertEqual(cafe["media"]["business"]["count"], 0)
        for key in ("business_removed", "pending", "promotions", "logo"):
            self.assertEqual(cafe["media"][key]["count"], 1)
            self.assertGreater(cafe["media"][key]["bytes"], 0)
        self.assertEqual(cafe["inbox"]["guests"]["queued"], 1)
        self.assertEqual(cafe["screens"]["paired"], 1)
        self.assertEqual(cafe["screens"]["recent"], 1)
        self.assertGreater(cafe["screens"]["last_seen"], 0)
        with closing(self.gallery.connect()) as db, db:
            db.execute("INSERT INTO screen_seen VALUES('disconnected',?,'TV')", (int(time.time()),))
        device, = self.frame.request("/manage/account", who=self.owner).json()["devices"]
        self.frame.request("/manage/devices/" + device["id"], "DELETE", self.owner)
        self.assertEqual(self.status()["frames"][1]["screens"]["recent"], 0)

    def test_retries_and_known_terminal_outcomes_are_distinct_from_legacy_records(self):
        self.frame.text(self.original.other)
        job, _, _, _, attempts, guest = business.next_job(self.gallery)
        business.retry(self.gallery, job, attempts, guest)
        first = self.status()["frames"][1]["inbox"]["guests"]
        self.assertEqual((first["queued"], first["retrying"], first["failed"]), (1, 1, 0))
        self.assertTrue(first["oldest"])
        self.assertGreater(first["next_retry"], first["oldest"])
        for _ in range(2):
            business.retry(self.gallery, job, 4, guest)
        self.frame.text(self.original.other)
        self.assertTrue(self.gallery.process())
        self.frame.text(self.original.number, self.original.sender)
        job, _, _, _, _, guest = business.next_job(self.original.g)
        business.retry(self.original.g, job, 4, guest)
        with closing(self.original.g.connect()) as db, db:
            db.execute("""INSERT INTO inbox(message,part,url) VALUES('legacy',0,'https://example.org/hidden')""")
        home, cafe = self.status()["frames"]
        personal, guests = home["inbox"]["personal"], cafe["inbox"]["guests"]
        self.assertEqual((guests["queued"], guests["failed"], guests["completed"]), (0, 1, 1))
        self.assertTrue(guests["last_completed"])
        self.assertTrue(guests["last_failed"])
        self.assertEqual((personal["queued"], personal["unknown_age"], personal["failed"]), (1, 1, 1))
        self.assertIsNone(personal["oldest"])
        self.assertTrue(personal["since"])
        self.assertEqual(personal["completed"], 0)  # The legacy gallery has no receipt timestamps.

    def test_original_and_paired_screen_activity_have_a_two_minute_window(self):
        stamp = int(time.time())
        with patch("pilot.displays.time.time", return_value=stamp):
            self.frame.request("/feed", who=self.original.tv)
            self.frame.request("/manage/slides", who=self.tv)
        for age, recent in [(0, 1), (119, 1), (120, 0)]:
            with patch("pilot.operations.time.time", return_value=stamp + age):
                data = self.status()
            self.assertEqual(data["recent_seconds"], 120)
            original, cafe = (frame["screens"] for frame in data["frames"])
            self.assertEqual((original["paired"], original["legacy"]), (0, True))
            self.assertEqual((cafe["paired"], cafe["legacy"]), (1, False))
            for screens in (original, cafe):
                self.assertEqual((screens["last_seen"], screens["recent"]), (stamp, recent))

    def test_replaced_package_does_not_inherit_check_ins(self):
        def issue():
            body = self.frame.request("/manage/roku", "POST", self.owner).content
            with ZipFile(io.BytesIO(body)) as archive:
                self.assertTrue({"manifest", "source/main.brs", "config.json"} <= set(archive.namelist()))
                return json.loads(archive.read("config.json"))["token"]
        previous = issue()
        self.frame.request("/manage/slides", who=bearer(previous))
        self.frame.request("/manage/operations", who=bearer(previous), status=403)
        self.frame.request("/manage/operations/check", "POST", bearer(previous), status=403)
        data = self.status()
        with closing(self.gallery.connect()) as db:
            package_id, = db.execute("SELECT id FROM screen_seen").fetchone()
        self.assertTrue(package_id.startswith("package-"))
        self.assertNotIn(previous, str(data))
        self.assertNotIn(digest(previous), str(data))
        self.assertNotIn(package_id, str(data))
        initial = data["frames"][1]["screens"]
        self.assertIs(initial["legacy"], True)
        self.assertEqual(initial["recent"], 1)
        current = bearer(issue())
        self.frame.request("/manage/slides", who=bearer(previous), status=401)
        self.assertEqual(self.status()["frames"][1]["screens"]["recent"], 0)
        self.frame.request("/manage/slides", who=current)
        self.assertEqual(self.status()["frames"][1]["screens"]["recent"], 1)
        self.frame.request("/manage/roku", "DELETE", self.owner)
        revoked = self.status()["frames"][1]["screens"]
        self.assertFalse(revoked["legacy"])
        self.assertEqual(revoked["recent"], 0)

    def test_missing_telemetry_does_not_block_ingestion_or_make_up_failures(self):
        with closing(self.gallery.connect()) as db, db:
            db.execute("DROP TABLE intake_times")
            db.execute("DROP TABLE intake_totals")
        self.frame.text(self.original.other)
        self.assertTrue(self.gallery.process())
        self.frame.text(self.original.other)
        job, _, _, _, _, guest = business.next_job(self.gallery)
        business.retry(self.gallery, job, 4, guest)
        self.assertEqual(len(self.frame.queue(self.owner)), 1)
        inbox = self.status()["frames"][1]["inbox"]["guests"]
        self.assertEqual(inbox["queued"], 0)
        self.assertIsNone(inbox["failed"])

    def test_space_estimate_and_latest_completed_local_snapshot(self):
        f = self.original
        upgrade.snapshot(f.root, f.token, "3.1-test")
        (f.root / "before-incomplete").mkdir()
        (f.root / "before-incomplete" / "complete").touch()
        data = self.status()
        self.assertEqual(data["snapshots"]["count"], 2)
        self.assertTrue(data["snapshots"]["latest_at"])
        self.assertTrue(data["snapshots"]["includes_registry"])
        self.assertIsNone(data["snapshots"]["offsite"])
        expected = sum(p.stat().st_size for p in [f.root / "family.sqlite",
                       f.root / "households-v2" / "pilot.sqlite", self.gallery.db])
        self.assertEqual(data["storage"]["live"], expected)
        self.assertEqual(data["storage"]["needed"], expected + 64 * 1024**2)
        with patch("pilot.operations.shutil.disk_usage", return_value=SimpleNamespace(free=1024, total=4096)):
            self.assertFalse(self.status()["storage"]["room"])
        with patch("pilot.operations.shutil.disk_usage", side_effect=OSError("private-path")):
            status = self.status()
            self.assertIsNone(status["storage"]["room"])
            self.assertNotIn("private-path", str(status))

    def test_quick_check_is_explicit_read_only_limited_and_excludes_snapshots(self):
        before = self.original.rows(self.original.root)
        result = self.frame.request("/manage/operations/check", "POST").json()
        self.assertEqual(len(result["databases"]), 3)
        self.assertTrue(all(row["status"] == "passed" for row in result["databases"]))
        self.assertNotIn(str(self.original.root), str(result))
        self.assertEqual(self.original.rows(self.original.root), before)
        self.frame.request("/manage/operations/check", "POST", status=429)

    def test_large_database_is_skipped_instead_of_reported_as_checked(self):
        with patch("pilot.operations.MAX_FILE", 1):
            result = self.frame.request("/manage/operations/check", "POST").json()
        self.assertTrue(all(row["status"] == "too_large" for row in result["databases"]))

    def test_busy_gallery_does_not_hide_other_frames_or_report_a_false_success(self):
        with closing(self.gallery.connect()) as db:
            db.execute("BEGIN EXCLUSIVE")
            data = self.status()
            self.assertEqual(data["frames"][0]["status"], "ok")
            self.assertEqual(data["frames"][1]["status"], "unavailable")
            self.assertIsNone(data["storage"]["room"])
            checked = self.frame.request("/manage/operations/check", "POST").json()["databases"]
            self.assertEqual([row["status"] for row in checked], ["passed", "passed", "busy"])
        self.assertEqual(self.status()["frames"][1]["status"], "ok")

    def test_missing_gallery_after_start_keeps_administrator_support_and_other_frames_available(self):
        f = self.frame
        other = f.request("/manage/homes", "POST",
                          json={"name": "Available", "number": "+12025550197"}).json()
        before = f.request("/manage/account").json()["homes"]
        original_feed = f.request("/feed", who=self.original.tv).json()
        path = self.gallery.db
        offline = path.with_suffix(".offline")
        path.rename(offline)
        try:
            result = f.request("/manage/account")
            self.assertIn("no-store", result.headers["cache-control"])
            self.assertNotIn(str(path), result.text)
            home, missing, healthy = result.json()["homes"]
            self.assertEqual((home, healthy), (before[0], before[2]))
            self.assertEqual(missing["id"], before[1]["id"])
            self.assertEqual(missing["name"], "Cafe")
            self.assertEqual(missing["status"], "unavailable")
            self.assertEqual(missing["paired"], 1)  # Pairings come from the registry.
            for key in ("mode", "photos", "size", "queued", "pending"):
                self.assertIsNone(missing[key])
            self.assertNotIn("invitation", missing)
            self.assertEqual(self.status()["frames"][1]["status"], "unavailable")
            f.request("/manage/inquiries?summary=true")
            self.assertEqual(f.request("/manage/account", who=bearer(other["code"])).json()["name"], "Available")
            self.assertEqual(f.request("/feed", who=self.original.tv).json(), original_feed)
            # An owner must not fall back to the administrator or an empty gallery.
            with closing(TestClient(f.app, raise_server_exceptions=False)) as client:
                owner = client.get("/manage/account", headers=self.owner)
                self.assertGreaterEqual(owner.status_code, 500)
                self.assertNotIn(str(path), owner.text)
                self.assertNotIn("Available", owner.text)
            self.assertFalse(path.exists())
        finally:
            offline.rename(path)
        self.assertEqual(f.request("/manage/account").json()["homes"], before)

    def test_original_gallery_read_error_keeps_pilot_visible_and_does_not_expose_details(self):
        for error in (sqlite3.DatabaseError("private database error"), OSError("private file error")):
            with self.subTest(error=type(error)), patch.object(type(self.original.g), "connect", side_effect=error):
                result = self.frame.request("/manage/account")
                home, cafe = result.json()["homes"]
                self.assertNotIn("private", result.text)
                self.assertEqual(home["status"], "unavailable")
                self.assertIsNone(home["mode"])
                self.assertEqual(cafe["mode"], "business")
                self.assertIn("invitation", cafe)

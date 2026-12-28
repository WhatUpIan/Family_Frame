"""Synthetic receipts, review decisions and operator-only UTC monthly totals."""
import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

import test_business
import test_staff
from pilot import business, media, operations


def utc(year, month, day):
    return int(datetime(year, month, day, tzinfo=timezone.utc).timestamp())


START = utc(2026, 12, 15)
JAN = utc(2027, 1, 1)
FEB = utc(2027, 2, 1)


def message(key, parts=1):
    return dict(id=key, text="private caption", to=[{}],
                media=[dict(url=f"https://example.org/private-{i}", content_type="image/jpeg")
                       for i in range(parts)])


class MonthlyUsage(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        with patch("pilot.business.time.time", return_value=START):
            self.gallery = media.Gallery(Path(folder.name))

    def report(self, now=JAN):
        result = operations.frame_status("Sample", self.gallery, [], None, now)
        self.assertEqual(result["status"], "ok")
        return result["usage"]

    def guest_mode(self):
        with closing(self.gallery.connect()) as db, db:
            business.set_mode(db, "business")

    def test_tracking_starts_at_install_and_restart_never_backfills_legacy_receipts(self):
        with closing(self.gallery.connect()) as db, db:
            db.execute("INSERT INTO inbox(message,part) VALUES('old',0)")
            with patch("pilot.business.time.time", return_value=JAN):
                business.setup(db)
        history = self.report(START)
        self.assertEqual(history["since"], START)
        self.assertEqual(list(history["months"]), ["2026-12"])
        self.assertFalse(any(history["months"]["2026-12"].values()))
        with patch("pilot.business.time.time", return_value=JAN):
            self.gallery.queue(message("old", 2), "private name")
        counts = self.report()["months"]["2027-01"]
        self.assertEqual((counts["personal_messages"], counts["personal_attachments"]), (0, 1))
        later = self.report(FEB)
        self.assertEqual(set(later["months"]), {"2027-01", "2027-02"})
        self.assertFalse(any(later["months"]["2027-02"].values()))

    def test_partial_retry_across_year_boundary_with_mode_change_and_no_new_identifiers(self):
        first = message("private-key", 3)
        first["media"][0]["content_type"] = "audio/ogg"
        with patch("pilot.business.time.time", return_value=JAN - 1):
            self.gallery.queue(first, "private name")
            self.gallery.queue(first, "private name")
        with patch("pilot.business.time.time", return_value=JAN):
            self.guest_mode()
            self.gallery.queue(message("private-key", 4), None)
            self.gallery.queue(message("new-key", 2), None)
            self.gallery.queue(message("new-key", 2), None)
        history = self.report()
        before, after = (history["months"][m] for m in ("2026-12", "2027-01"))
        self.assertEqual((before["personal_messages"], before["personal_attachments"]), (1, 2))
        self.assertEqual((after["guest_messages"], after["guest_attachments"]), (1, 4))
        self.assertEqual((before["guest_messages"], after["personal_messages"]), (0, 0))
        with closing(self.gallery.connect()) as db:
            stored = db.execute("SELECT * FROM usage_monthly").fetchall()
            self.assertEqual(len(stored), 2)
            self.assertEqual({r[1] for r in db.execute("PRAGMA table_info(usage_monthly)")},
                             {"month", "since", "personal_messages", "personal_attachments",
                              "guest_messages", "guest_attachments", "approved", "rejected"})
        for text in ("private", "new-key", "https://"):
            self.assertNotIn(text, str(stored) + json.dumps(history))

    def test_skipped_messages_and_full_guest_queue_retry(self):
        with patch("pilot.business.time.time", return_value=JAN):
            self.gallery.queue(message("unauthorized"), None)
            self.gallery.queue(message("empty", 0), "sender")
            self.guest_mode()
            self.gallery.queue(dict(message("group"), to=[{}, {}]), None)
            with patch("pilot.business.accepting", return_value=False):
                self.gallery.queue(message("low"), None)
            with patch("pilot.business.MAX_PENDING", 1):
                self.gallery.queue(message("split", 3), None)
                self.gallery.queue(message("full", 2), None)
            self.gallery.queue(message("split", 3), None)
            job, *_, attempts, guest = business.next_job(self.gallery)
            business.retry(self.gallery, job, attempts, guest)
            business.retry(self.gallery, job, 4, guest)
        counts = self.report()["months"]["2027-01"]
        self.assertEqual((counts["guest_messages"], counts["guest_attachments"]), (1, 3))
        self.assertEqual(sum(counts.values()), 4)

    def test_concurrent_duplicate_webhooks_count_once(self):
        with patch("pilot.business.time.time", return_value=JAN), ThreadPoolExecutor(4) as pool:
            list(pool.map(lambda _: self.gallery.queue(message("burst", 3), "sender"), range(6)))
        counts = self.report()["months"]["2027-01"]
        self.assertEqual((counts["personal_messages"], counts["personal_attachments"]), (1, 3))

    def test_moderation_counts_decisions_once_in_their_own_month_and_rolls_back(self):
        self.guest_mode()
        with closing(self.gallery.connect()) as db, db:
            for key in ("approved", "discarded", "rollback"):
                db.execute("INSERT INTO review_queue VALUES(?,NULL,?)", (key, b"jpeg"))
        with closing(self.gallery.connect()) as db, patch("pilot.business.time.time", return_value=FEB):
            with db:
                business.approve_guest(db, "approved", "private caption")
                business.reject_guest(db, "discarded")
            with self.assertRaises(HTTPException), db:
                business.reject_guest(db, "discarded")
            with self.assertRaises(RuntimeError), db:
                business.approve_guest(db, "rollback", "")
                raise RuntimeError
        history = self.report(FEB)["months"]
        self.assertFalse(any(history["2027-01"].values()))
        self.assertEqual((history["2027-02"]["approved"], history["2027-02"]["rejected"]), (1, 1))

    def test_missing_broken_or_unwritable_counters_do_not_stop_intake_or_review(self):
        self.guest_mode()
        with patch("pilot.business.time.time", return_value=JAN):
            for index, sql in enumerate((
                """CREATE TRIGGER unavailable BEFORE INSERT ON usage_monthly
                   BEGIN SELECT RAISE(ABORT,'optional data unavailable'); END""",
                "DROP TABLE usage_monthly",
                "CREATE TABLE usage_monthly(broken BLOB)",
            )):
                with closing(self.gallery.connect()) as db, db:
                    db.execute(sql)
                self.gallery.queue(message(str(index), 2), None)
                for part in range(2):
                    job, *_ = business.next_job(self.gallery)
                    business.complete(self.gallery, b"jpeg", None, None, job, True)
                with closing(self.gallery.connect()) as db, db:
                    a, b = business.pending_guests(db)
                    business.approve_guest(db, a["id"], "")
                    business.reject_guest(db, b["id"])
                if index:
                    self.assertIsNone(self.report())
        with closing(self.gallery.connect()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM business_photos").fetchone()[0], 3)

    def test_denied_schema_creation_keeps_personal_intake_and_later_starts_without_backfill(self):
        with closing(self.gallery.connect()) as db, db:
            db.execute("DROP TABLE usage_monthly")
            db.set_authorizer(lambda op, name, *_: sqlite3.SQLITE_DENY
                              if op == sqlite3.SQLITE_CREATE_TABLE and name == "usage_monthly"
                              else sqlite3.SQLITE_OK)
            business.setup(db)
        self.gallery.queue(message("before"), "sender")
        job, _, _, _, _, guest = business.next_job(self.gallery)
        self.assertFalse(guest)
        business.complete(self.gallery, b"jpeg", "sender", "", job)
        self.assertIsNone(self.report())
        with patch("pilot.business.time.time", return_value=JAN):
            with closing(self.gallery.connect()) as db, db:
                business.setup(db)
            self.gallery.queue(message("before"), "sender")
            self.gallery.queue(message("after"), "sender")
        history = self.report()
        self.assertEqual(history["since"], JAN)
        self.assertNotIn("2026-12", history["months"])
        self.assertEqual(history["months"]["2027-01"]["personal_messages"], 1)

    def test_staff_and_owner_decisions_share_totals_without_reviewer_details(self):
        f = test_staff.Staff()
        f.setUp()
        self.addCleanup(f.doCleanups)
        reviewer, secret = f.invite("Private reviewer")
        f.activate(secret)
        a, b = f.guest(), f.guest()
        f.frame.request("/manage/business/review/"+a, "POST", f.owner, json={"caption": "Private caption"})
        self.assertEqual(f.client.delete("/manage/staff/review/"+a).status_code, 404)
        self.assertEqual(f.client.delete("/manage/staff/review/"+b).status_code, 200)
        f.frame.request("/manage/image/"+a, "DELETE", f.owner)
        f.frame.request("/manage/restore/"+a+"?lifetime=0", "POST", f.owner)
        self.assertEqual(f.client.get("/manage/operations", headers={"X-Frame": "portal"}).status_code, 401)
        report = f.frame.request("/manage/operations").json()
        counts = report["usage"][0]["counts"]
        self.assertEqual((counts["approved"], counts["rejected"], counts["guest_messages"]), (1, 1, 2))
        for text in (reviewer["name"], reviewer["username"], secret, a, b, "Private caption"):
            self.assertNotIn(text, str(report))

    def test_calendar_summary_distinguishes_unknown_zero_and_partial_frames(self):
        frame = dict(usage=self.report())
        rows = operations.monthly_summary([frame, {"usage": None}, {"status": "unavailable"}], JAN)
        self.assertEqual([(r["month"], r["reporting"], r["partial"]) for r in rows],
                         [("2027-01", 1, 0), ("2026-12", 1, 1)])
        self.assertFalse(any(rows[0]["counts"].values()))
        unknown = operations.monthly_summary([dict(usage=self.report(START))], START)[1]
        self.assertIsNone(unknown["counts"])
        self.assertEqual(unknown["reporting"], 0)

    def test_operator_summary_is_aggregate_only_and_combines_original_with_pilot(self):
        f = test_business.Business()
        f.setUp()
        self.addCleanup(f.doCleanups)
        owner, _, tv = f.enroll()
        f.text(f.f.number, f.f.sender, mid="original-private")
        f.text(f.f.other, mid="guest-private")
        f.text(f.f.other, mid="guest-private")
        for identity in (owner, tv):
            f.request("/manage/operations", who=identity, status=403)
        report = f.request("/manage/operations")
        self.assertIn("no-store", report.headers["cache-control"])
        current, previous = report.json()["usage"]
        self.assertEqual(current["reporting"], 2)
        self.assertEqual(current["counts"], dict(personal_messages=1, personal_attachments=1,
                                                guest_messages=1, guest_attachments=1, approved=0, rejected=0))
        self.assertIsNone(previous["counts"])
        for secret in ("Cafe", "My family", f.f.number, f.f.other, "private", f.f.token):
            self.assertNotIn(secret, json.dumps(report.json()["usage"]))

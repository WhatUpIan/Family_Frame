"""Venue controls on temporary frames. No messages or image fetches leave this test."""
import io
import json
import unittest
from contextlib import closing
from datetime import datetime
from unittest.mock import patch

import qrcode
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from PIL import Image

import test_business
from pilot import business


class Venue(unittest.TestCase):
    def setUp(self):
        self.frame = test_business.Business()
        self.frame.setUp()
        self.addCleanup(self.frame.doCleanups)
        self.frame.mode("business")
        self.original = self.frame.f
        self.clock = self.enterContext(patch.object(business, "time"))
        self.at("2026-06-01T13:00")

    def at(self, utc):
        self.clock.time.return_value = datetime.fromisoformat(utc + "+00:00").timestamp()

    def request(self, path="", *args, **kwargs):
        return self.frame.request("/manage/business" + path, *args, **kwargs)

    def publish(self, **params):
        return self.request("/promotions", "POST", params={"title": "Lunch", **params},
                            content=self.frame.raw).json()["id"]

    def test_schedule_preserves_older_slides_order_and_manual_pause(self):
        first = self.publish()
        self.assertTrue(self.request().json()["promotions"][0].get("eligible"))
        weekdays = dict(timezone="America/New_York", weekdays=[0, 2, 4],
                        start_date="2026-06-01", end_date="2026-06-05",
                        start_time="09:00", end_time="11:00")
        second = self.publish(schedule=json.dumps(weekdays))
        third = self.publish(active=False)
        with closing(self.original.g.connect()) as db:
            business.setup(db)  # Restarting a frame must preserve the schedule.
            self.assertEqual(business.active_promotions(db), [first, second])
            self.assertFalse(business.promotion_active(db, third))
            self.assertFalse(business.promotion_active(db, "missing"))
            for instant, visible in [
                ("2026-05-29T13:15", False),  # Friday before start
                ("2026-06-01T12:59", False),
                ("2026-06-01T13:00", True),   # Monday, 9 am EDT
                ("2026-06-01T15:00", False),
                ("2026-06-02T13:00", False),  # Tuesday excluded
                ("2026-06-05T14:59", True),   # Inclusive end date
                ("2026-06-08T13:30", False),
            ]:
                self.at(instant)
                self.assertEqual(business.promotion_active(db, second), visible, instant)
                self.assertEqual(business.active_promotions(db), [first, second] if visible else [first])
        item = "/promotions/" + second
        self.at("2026-06-03T14:00")
        self.request(item, "PUT", json={"active": False})
        saved = self.request().json()["promotions"][1]
        self.assertFalse(saved["eligible"])
        self.assertEqual(saved["schedule"], weekdays)
        self.request(item, "PUT", json={"active": True})
        self.assertTrue(self.request().json()["promotions"][1]["eligible"])
        self.at("2026-07-01T17:00")
        self.assertFalse(self.request().json()["promotions"][1]["eligible"])
        self.request(item, "PUT", json={"active": True, "schedule": None})
        self.assertTrue(self.request().json()["promotions"][1]["eligible"])

    def test_overnight_shift_belongs_to_the_start_day_across_dst(self):
        key = self.publish()
        shift = dict(timezone="America/New_York", weekdays=[5],
                     start_date="2026-10-31", end_date="2026-10-31",
                     start_time="23:00", end_time="02:00")
        self.request("/promotions/" + key, "PUT", json={"active": True, "schedule": shift})
        for instant, visible in [
            ("2026-10-31T05:00", False),  # Prior night, before the schedule starts
            ("2026-11-01T03:00", True),
            ("2026-11-01T05:30", True),   # First 1:30 am
            ("2026-11-01T06:30", True),   # Second 1:30 am
            ("2026-11-01T07:00", False),
            ("2026-11-08T04:00", False),
        ]:
            self.at(instant)
            item = self.request().json()["promotions"][0]
            self.assertEqual(item.get("eligible"), visible, instant)

    def test_invalid_schedule_cannot_go_live_or_overwrite_an_existing_one(self):
        plan = dict(timezone="UTC", weekdays=[0])
        key = self.publish(active=False, schedule=json.dumps(plan))
        for bad in (dict(timezone="../UTC"), dict(timezone="Mars/Olympus"),
                    dict(weekdays=[]), dict(weekdays=[-1]), dict(weekdays=[7]),
                    dict(start_date="2026-02-29"), dict(end_date="2026-1-1"),
                    dict(start_date="2027-01-01", end_date="2026-12-31"),
                    dict(start_time="12:00"), dict(end_time="14:00"),
                    dict(start_time="09:00", end_time="09:00"),
                    dict(start_time="24:10", end_time="09:00"), dict(day=[0])):
            with self.subTest(bad=bad):
                self.request("/promotions/" + key, "PUT", status=422,
                             json={"active": True, "schedule": {**plan, **bad}})
        self.request("/promotions", "POST", status=400, content=self.frame.raw,
                     params={"title": "Will not publish", "schedule": "{invalid"})
        item, = self.request().json()["promotions"]
        self.assertFalse(item["active"])
        self.assertEqual(item["schedule"]["timezone"], "UTC")
        self.assertEqual(item["schedule"]["weekdays"], [0])

    def test_household_and_mode_isolate_schedule_changes(self):
        owner, gallery, tv = self.frame.enroll()
        key = self.publish()
        path = "/promotions/" + key
        body = dict(active=True, schedule=dict(timezone="UTC", weekdays=[1]))
        self.request(path, "PUT", owner, status=404, json=body)
        self.request(path, "PUT", tv, status=403, json=body)
        self.request(path, "PUT", json=body)
        self.assertFalse(self.request().json()["promotions"][0].get("eligible", True))
        self.assertEqual(self.request(who=owner).json()["promotions"], [])
        self.frame.mode("personal")
        self.request(path, "PUT", status=409, json=body)
        self.frame.mode("business")
        self.request(path, "DELETE")
        self.assertEqual(self.request().json()["promotions"], [])

    def test_stale_schedule_editor_cannot_reactivate_or_delete_a_paused_slide(self):
        key = self.publish()
        record, = self.request().json()["promotions"]
        self.assertIn("version", record)
        path = "/promotions/" + key
        self.request(path, "PUT", json={"active": False})  # A second dashboard
        self.request(path, "PUT", status=409, json={"active": True, "version": record["version"],
                     "schedule": {"timezone": "UTC", "weekdays": [0]}})
        self.request(path, "DELETE", status=409, params={"version": record["version"]})
        new, = self.request().json()["promotions"]
        self.assertFalse(new["active"])
        self.assertIsNone(new["schedule"])
        self.request(path, "DELETE", params={"version": new["version"]})

    def test_invalid_saved_timezone_does_not_publish_without_a_schedule(self):
        key = self.publish()
        self.frame.request("/slide/" + key, who=self.frame.tv)
        with closing(self.original.g.connect()) as db, db:
            db.execute("INSERT INTO promotion_schedules VALUES(?,?)",
                       (key,json.dumps({"timezone": "Missing/Zone", "weekdays": [0]})))
        current, = self.request().json()["promotions"]
        self.assertTrue(current["invalid_schedule"])
        self.assertFalse(current["eligible"])
        self.assertFalse(self.frame.request("/slides", who=self.frame.tv).json()["photos"])
        self.frame.request("/slide/" + key, who=self.frame.tv, status=404)

    def test_tv_cannot_reuse_warm_promotion_or_guest_renders_after_expiry(self):
        self.request("/expiry", "PUT", json={"hours": 1})
        self.approve(self.guest())
        promo = self.publish(schedule=json.dumps(dict(
            timezone="UTC", weekdays=[0], start_time="13:00", end_time="14:00")))
        photo, slide = self.frame.request("/slides", who=self.frame.tv).json()["photos"]
        self.assertEqual(slide["id"], promo)
        for key in [photo["id"], promo]:
            self.frame.request("/slide/" + key, who=self.frame.tv)
            self.frame.request("/image/" + key, who=self.frame.tv)
        # No worker pass: these cached images still belong to rows on disk.
        self.at("2026-06-01T14:00")
        for route in ["/feed", "/slides"]:
            self.assertEqual(self.frame.request(route, who=self.frame.tv).json()["photos"], [])
        for key in [photo["id"], promo]:
            self.frame.request("/slide/" + key, who=self.frame.tv, status=404)
            self.frame.request("/image/" + key, who=self.frame.tv, status=404)
        self.request("/promotions/" + promo)
        self.assertFalse(self.frame.request("/manage/removed").json())

    def guest(self):
        self.frame.text(self.original.number)
        self.assertTrue(self.original.g.process())
        return self.frame.queue()[-1]

    def approve(self, item, caption="Lunch"):
        self.request("/review/" + item["id"], "POST", json={"caption": caption})

    def test_review_poll_preserves_pending_images_and_does_not_publish_guests(self):
        owner, _, tv = self.frame.enroll()
        first = self.guest()
        self.assertEqual(self.request("/review").json()["pending"], [first])
        self.frame.text(self.original.number)
        status = self.request("/review").json()
        self.assertEqual(status["processing"], 1)
        self.assertEqual(status["pending"], [first])
        self.assertNotIn("promotions", status)
        self.assertTrue(self.original.g.process())
        first_again, second = self.request("/review").json()["pending"]
        self.assertEqual(first_again, first)
        self.assertFalse(self.frame.request("/slides", who=self.frame.tv).json()["photos"])
        self.assertEqual(self.request("/review", who=owner).json()["pending"], [])
        self.request("/review", who=tv, status=403)
        self.approve(first, "Edited while reviewing")
        self.assertEqual(self.request("/review").json()["pending"], [second])
        photo, = self.frame.request("/slides", who=self.frame.tv).json()["photos"]
        self.assertTrue(photo["id"].endswith(first["id"]))
        self.assertEqual(photo["caption"], "Edited while reviewing")
        self.frame.mode("personal")
        self.request("/review", status=409)

    def test_expiry_is_opt_in_recoverable_and_does_not_affect_older_photos(self):
        self.assertEqual(self.request().json().get("expiry_hours"), 0)
        first = self.guest()
        self.approve(first)
        self.request("/expiry", "PUT", json={"hours": 1})
        second = self.guest()
        raw = self.request("/review/" + second["id"]).content
        self.approve(second)
        self.request("/expiry", "PUT", json={"hours": 0})
        pending = self.guest()
        self.at("2026-06-01T13:59")
        self.assertFalse(self.original.g.process())
        self.assertEqual(len(self.frame.request("/manage/archive").json()["photos"]), 2)
        self.at("2026-06-01T14:00")
        with closing(self.original.g.connect()) as db:
            sql, args = business.guest_filter()
            self.assertEqual(db.execute(f"SELECT id FROM business_photos WHERE {sql}", args).fetchall(),
                             [(first["id"],)])
        self.assertFalse(self.original.g.process())
        self.assertEqual(self.frame.queue(), [pending])
        removed, = self.frame.request("/manage/removed").json()
        self.assertEqual(removed["id"], second["id"])
        self.frame.mode("personal")
        self.assertEqual(self.frame.request("/manage/removed").json(), [])
        self.assertEqual(self.original.rows(self.original.root)[0], self.original.before[0])
        self.frame.mode("business")
        self.frame.request("/manage/restore/" + second["id"], "POST")
        self.at("2027-01-01T01:00")
        self.assertFalse(self.original.g.process())
        self.assertEqual(self.frame.request("/manage/archive/" + second["id"]).content, raw)
        self.assertEqual(len(self.frame.request("/manage/archive").json()["photos"]), 2)
        self.assertFalse(self.frame.request("/manage/removed").json())

    def test_removed_photo_review_is_owner_only_and_confirms_the_expiry_policy(self):
        item = self.guest()
        key = item["id"]
        raw = self.request("/review/"+key).content
        self.approve(item)
        path = "/manage/removed/"+key
        restore = "/manage/restore/"+key
        self.frame.request(path,status=404)
        self.frame.request("/manage/image/"+key,"DELETE")
        self.request("/expiry","PUT",json={"hours":6})
        details = self.frame.request("/manage/removed?details=true").json()
        self.assertEqual(details["lifetime"],6)
        self.assertEqual(details["photos"][0]["id"],key)
        result = self.frame.request(path)
        self.assertEqual(result.content,raw)
        self.assertIn("no-store",result.headers["Cache-Control"])
        with Image.open(io.BytesIO(self.frame.request(path+"?thumbnail=true").content)) as view:
            self.assertLessEqual(max(view.size),320)
        owner, _, television = self.frame.enroll()
        self.frame.request(path,who=owner,status=404)
        self.frame.request(path,who=television,status=403)
        self.frame.request(restore+"?lifetime=0","POST",status=409)
        self.frame.request("/manage/archive/"+key,status=404)
        self.frame.mode("personal")
        self.frame.request(path,status=404)
        self.frame.mode("business")
        self.frame.request(restore+"?lifetime=6","POST")
        self.frame.request(path,status=404)
        self.assertEqual(self.frame.request("/manage/archive/"+key).content,raw)
        self.at("2026-06-01T19:01")
        self.assertFalse(self.original.g.process())
        self.assertEqual(self.frame.request(path).content,raw)

    def test_expiry_controls_are_frame_specific_and_owner_only(self):
        owner, _, tv = self.frame.enroll()
        self.request("/expiry", "PUT", owner, json={"hours": 24})
        self.assertEqual(self.request(who=owner).json()["expiry_hours"], 24)
        self.assertEqual(self.request().json()["expiry_hours"], 0)
        self.request("/expiry", "PUT", tv, status=403, json={"hours": 1})
        self.request("/expiry", "PUT", owner, status=422, json={"hours": -1})
        self.request("/expiry", "PUT", owner, status=422, json={"hours": 87600})
        self.frame.mode("personal", owner)
        self.request("/expiry", "PUT", owner, status=409, json={"hours": 1})

    def test_qr_contains_only_the_assigned_number_and_requires_business_access(self):
        owner, _, tv = self.frame.enroll()
        path = "/guest-qr"
        for who, number in [(owner, self.original.other), (self.frame.admin, self.original.number)]:
            result = self.request(path, who=who, params={"number": "+12025550123"})
            self.assertIn("no-store", result.headers["cache-control"])
            self.assertEqual(result.headers["content-type"], "image/png")
            expected = qrcode.make("sms:" + number).convert("1")
            with Image.open(io.BytesIO(result.content)) as qr:
                decoded = qr.convert("1").resize(expected.size, Image.Resampling.NEAREST)
                self.assertEqual(decoded.tobytes(), expected.tobytes())
        self.request(path, who=tv, status=403)
        self.frame.mode("personal", owner)
        self.request(path, who=owner, status=409)

    def test_qr_accepts_an_original_international_frame_but_rejects_extra_recipients(self):
        api = FastAPI()
        number = "+442079460123"
        business.mount(api, Depends(lambda: "original"), lambda _: self.original.g, lambda _: number)
        with TestClient(api) as client:
            self.assertEqual(client.get("/business/guest-qr").status_code, 200)
            number = "+12025550100,+12025550101"
            self.assertEqual(client.get("/business/guest-qr").status_code, 409)

    def test_number_lookup_does_not_hold_a_gallery_lock(self):
        # A registry operation such as a reset can also need the gallery.
        def number(_):
            with closing(self.original.g.connect()) as db:
                db.execute("PRAGMA busy_timeout=0")
                db.execute("BEGIN EXCLUSIVE")
                db.rollback()
            return self.original.number
        api = FastAPI()
        business.mount(api, Depends(lambda: "original"), lambda _: self.original.g, number)
        with TestClient(api) as client:
            for path in ("", "/review", "/guest-qr"):
                with self.subTest(path=path):
                    self.assertEqual(client.get("/business" + path).status_code, 200)

    def test_low_backup_headroom_pauses_new_work_but_preserves_accepted_jobs(self):
        self.frame.text(self.original.number)
        with patch("pilot.capacity.available", return_value=False):
            self.assertTrue(self.request("/review").json()["low_space"])
            self.frame.text(self.original.number)
            self.assertTrue(self.original.g.process())
            self.assertFalse(self.original.g.process())
            self.assertEqual(len(self.frame.queue()), 1)
            self.request("/logo", "PUT", status=507, content=self.frame.raw)
            self.request("/promotions?title=Lunch", "POST", status=507, content=self.frame.raw)
            self.assertFalse(self.request().json()["promotions"])
            self.assertFalse(self.request().json()["logo"])

"""Operator checks use a disposable volume, no production numbers or messages."""
from contextlib import closing
import json
import os
import secrets
import sqlite3
import subprocess
import sys
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

import release_check as check
import test_upgrade
from test_slides import jpeg
from upgrade import snapshot


class ReleaseCheck(unittest.TestCase):
    def setUp(self):
        self.f = test_upgrade.InPlace()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.app = self.f.build()
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)
        self.c = self.client
        self.root = self.f.root
        self.label = "before-release-" + secrets.token_hex(4)
        self.folder = self.root / self.label
        # All original images must be decodable for the service check.
        with closing(self.f.g.connect()) as db, db:
            db.execute("UPDATE photos SET jpeg=?", (jpeg(120,80,"blue"),))
        self.c.post("/manage/homes",headers=self.f.admin,
                    json={"name":"Example","number":self.f.other}).raise_for_status()
        self.c.post("/manage/login",headers={"X-Frame":"portal"},
                    json={"password":self.f.password}).raise_for_status()
        snapshot(self.root,self.f.token,self.label.removeprefix("before-"))

    def test_additive_upgrade_and_strict_previous_row_comparison(self):
        with closing(self.f.g.connect()) as db, db:
            db.execute("CREATE TABLE future_feature(id TEXT)")
            db.execute("INSERT INTO future_feature VALUES('irrelevant')")
        out = check.compare(self.root,self.label)
        self.assertEqual((out["databases"],out["households"],out["photos"],out["sessions"]),(3,2,100,1))
        self.assertEqual(out["new_tables"],1)
        self.assertTrue(out["original_tv"])
        with closing(self.f.g.connect()) as db, db:
            db.execute("UPDATE photos SET jpeg=? WHERE rowid=50",(b"changed",))
        with self.assertRaises(check.Mismatch):
            check.compare(self.root,self.label)

    def test_checkin_option_only_accepts_later_times_for_identical_screens(self):
        with closing(self.f.g.connect()) as db, db:
            db.execute("INSERT INTO screen_seen VALUES('paired',100,'Fire TV')")
        label = self.label + "-active"
        check.create(self.root, label)
        with closing(self.f.g.connect()) as db, db:
            db.execute("UPDATE screen_seen SET seen=200")
        with self.assertRaises(check.Mismatch):
            check.compare(self.root, label)
        self.assertEqual(check.compare(self.root, label, allow_checkins=True)["advanced_checkins"], 1)
        for sql in ("UPDATE screen_seen SET seen=99",
                    "UPDATE screen_seen SET platform='TV'",
                    "UPDATE screen_seen SET id='changed'",
                    "INSERT INTO screen_seen VALUES('new',200,'Roku')",
                    "DELETE FROM screen_seen",
                    "UPDATE photos SET caption='different' WHERE rowid=2"):
            with self.subTest(sql=sql), closing(self.f.g.connect()) as db:
                db.execute("BEGIN")
                db.execute(sql)
                db.commit()
                with self.assertRaises(check.Mismatch):
                    check.compare(self.root, label, allow_checkins=True)
                if "photos" not in sql:
                    db.execute("DELETE FROM screen_seen")
                    db.execute("INSERT INTO screen_seen VALUES('paired',200,'Fire TV')")
                    db.commit()

    def test_cli_reports_only_aggregates_and_stops_on_lost_account(self):
        def invoke(ok):
            r = subprocess.run([sys.executable, "-B", "release_check.py", self.label], env=dict(os.environ),
                               text=True,capture_output=True,timeout=20)
            self.assertEqual(r.returncode,0 if ok else 1)
            for private in (self.f.password,self.f.token,self.f.other,"Example","Traceback",str(self.root)):
                self.assertNotIn(private, r.stdout+r.stderr)
            if ok:
                self.assertEqual(json.loads(r.stdout)["photos"],100)
        invoke(True)
        with closing(sqlite3.connect(self.root/"households-v2"/"pilot.sqlite")) as db,db:
            db.execute("DELETE FROM sessions")
        invoke(False)

    def test_without_rowid_compares_composite_keys_and_every_value(self):
        with closing(self.f.g.connect()) as db,db:
            db.execute("CREATE TABLE metrics(a TEXT, b INTEGER, count INTEGER, PRIMARY KEY(b,a)) WITHOUT ROWID")
            db.executemany("INSERT INTO metrics VALUES(?,?,?)", [("A",2,1),("B",1,1)])
        label = self.label+"-metrics"
        self.assertEqual(check.create(self.root,label)["new_tables"],0)
        with closing(self.f.g.connect()) as db,db:
            db.execute("UPDATE metrics SET count=2 WHERE b=2")
        with self.assertRaises(check.Mismatch):
            check.compare(self.root,label)

    def test_requires_fresh_complete_snapshot_with_original_credential(self):
        for invalid in ("..", "before-../folder", "before-wrong", "before-portal"):
            with self.assertRaises(check.Mismatch):
                check.compare(self.root,invalid)
        (self.folder/"tv-token").write_text(secrets.token_urlsafe(36))
        with self.assertRaises(check.Mismatch):
            check.compare(self.root,self.label)
        (self.folder/"tv-token").write_text(self.f.token)
        (self.folder/"complete").rename(self.folder/"incomplete")
        with self.assertRaises(check.Mismatch):
            check.compare(self.root,self.label)

    def test_new_checked_snapshot_cli_is_explicit_and_never_reuses_a_name(self):
        fresh = self.label + "-fresh"
        cmd = [sys.executable, "-B", "release_check.py", fresh, "--create"]
        for expected in (0,1):
            result = subprocess.run(cmd, text=True, capture_output=True, timeout=30)
            self.assertEqual(result.returncode, expected, result.stderr)
            if expected == 0:
                self.assertEqual(json.loads(result.stdout)["photos"],100)
            self.assertNotIn(self.f.token, result.stderr+result.stdout)
            self.assertEqual(check.compare(self.root,fresh)["new_tables"],0)
        for wrong in ("before-portal","before-2.5","before-../x","before-","/data"):
            with self.assertRaises(check.Mismatch):
                check.create(self.root,wrong)

    def test_matching_file_count_cannot_hide_a_different_registered_folder(self):
        for parent in [self.root,self.folder]:
            registered=parent/"households-v2"
            old=next(f for f in registered.iterdir() if f.is_dir())
            old.rename(registered/("d"*32))
        with self.assertRaises(check.Mismatch):
            check.compare(self.root,self.label)

    def test_new_snapshot_rejects_an_empty_database_in_a_registered_location(self):
        gallery = next((self.root/"households-v2").glob("*/photos.sqlite"))
        gallery.rename(gallery.with_suffix(".offline"))
        with closing(sqlite3.connect(gallery)) as db,db:
            db.execute("CREATE TABLE unrelated(id INTEGER)")
        with self.assertRaises(check.Mismatch):
            check.create(self.root,self.label+"-missing")
        self.assertFalse((self.root/(self.label+"-missing")/"complete").exists())

    def test_live_probe_checks_all_archived_jpegs_and_uses_original_token_without_check_in(self):
        from pilot import inventory
        with patch.object(inventory,"discover",return_value=[self.f.number,self.f.other]) as discover:
            report = check.service(self.c,self.root,2)
            discover.assert_not_called()
            self.assertEqual(report["edition"], "4.2")
            self.assertIs(report["sms_released"], False)
            self.assertIs(report["sms_ready"], False)
            self.assertIs(report["sms_paused"], True)
            self.assertEqual(report["sms_attempts"],0)
            self.assertEqual((report["plans"], report["grandfathered"]), (2, 1))
            self.assertIs(report["billing_enabled"], False)
            self.assertNotIn(self.f.other, str(report))
            self.assertEqual(report["archive_verified"],100)
            self.assertEqual(report["tv_images"],100)
            self.assertEqual(report["rendered"],1)
            self.assertEqual(report["admin_customers"],2)
            self.assertEqual(report["owner_holds"],0)
            self.assertEqual(report["admin_pauses"],0)
            self.assertEqual(report["cost_months"],2)
            with closing(self.f.g.connect()) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM screen_seen").fetchone()[0],0)
            info = check.service(self.c,self.root,2,verify_messaging=True)
            discover.assert_called_once()
            self.assertEqual(info["eligible"],2)
            self.assertEqual(info["available"],0)
        check.compare(self.root,self.label)
        with patch.dict(os.environ,FRAME_PASSWORD="incorrect"):
            with self.assertRaises(check.Mismatch):
                check.service(self.c,self.root,2)

    def test_release_guard_fails_even_when_a_send_switch_has_only_been_partly_enabled(self):
        state = self.c.get("/manage/admin/messaging",headers=self.f.admin).json()
        for key in ("released","configured","ready","invitations"):
            with self.subTest(key=key), self.assertRaises(check.Mismatch):
                check.check_sms(state | {key: True},False)
        with self.assertRaises(check.Mismatch):
            check.check_sms(state,True)
        self.assertNotIn("recent",check.check_sms(state,False))

    def test_service_requires_complete_billing_off_plan_information(self):
        from copy import deepcopy
        homes = self.c.get("/manage/account", headers=self.f.admin).json()["homes"]
        result = self.c.get("/manage/plans", headers=self.f.admin).json()
        for change in ({"home": "original"}, {"billing_enabled": True}, {"unavailable": True},
                       {"plan": "unknown"}, {"photos": None}, {"tvs": 99}):
            with self.subTest(change=change), self.assertRaises(check.Mismatch):
                altered = deepcopy(result)
                altered["homes"][1].update(change)
                check.check_plans(altered, homes)
        for change in ({"billing_enabled": True}, {"complete": False}, {"homes": result["homes"][:1]}):
            with self.assertRaises(check.Mismatch):
                check.check_plans(result | change, homes)
        result["homes"][0]["grandfathered"] = False
        with self.assertRaises(check.Mismatch):
            check.check_plans(result, homes)

    def test_cost_connectivity_is_read_only_and_reports_only_status(self):
        from pilot import costs
        rows = self.c.get("/manage/account", headers=self.f.admin).json()["homes"]
        current, previous = ("2027-01", "2026-12")
        sample = {(current,"balance"):costs.Snapshot(status="ok", amount=42.73),
                  (current,"inventory"):costs.Snapshot(status="ok", assigned=2, eligible=4, spares=2),
                  (current,"messaging"):costs.Snapshot(status="denied"),
                  (previous,"messaging"):costs.Snapshot(status="ok", amount=.377, records=50)}
        with patch.object(costs, "check_provider", return_value=sample), \
                patch.object(costs, "now", return_value=1798848000):
            status = check.cost_status(rows)
        self.assertEqual(status, {"balance":"ok", "inventory":"ok",
                                  "messaging_current":"denied", "messaging_previous":"ok"})
        check.compare(self.root, self.label)

    def test_first_plan_upgrade_must_protect_every_preexisting_household(self):
        label = self.label + "-before-plans"
        with closing(sqlite3.connect(self.root / check.REGISTRY)) as db, db:
            for table in ("plan_changes", "household_plans", "plan_migration"):
                db.execute("DROP TABLE " + table)
        check.create(self.root, label)
        self.f.build()
        self.assertEqual(check.compare(self.root, label)["new_tables"], 3)
        with closing(sqlite3.connect(self.root / check.REGISTRY)) as db, db:
            db.execute("DELETE FROM household_plans WHERE home!='original'")
        with self.assertRaises(check.Mismatch):
            check.compare(self.root, label)

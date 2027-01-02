"""Synthetic UTC receipts, operator roles and read-only account aggregates."""
import json
import os
import sqlite3
import unittest
from contextlib import closing
from datetime import datetime, timezone
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

import test_upgrade
from backup_tool import REGISTRY


def stamp(day):
    return int(datetime.fromisoformat(day).replace(tzinfo=timezone.utc).timestamp())


NOW = stamp("2027-01-13T07:15:22")
URL = "admin/costs"
MONTH = URL + "/2027-01"


def receipt(kind, amount, date="2027-01-11"):
    return dict(kind=kind, amount=amount, received=date)


class Costs(unittest.TestCase):
    def setUp(self):
        self.f = test_upgrade.InPlace()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.c = TestClient(self.f.build(), base_url="https://example.org/manage/")
        self.addCleanup(self.c.close)
        self.admin = self.f.admin
        with closing(self.f.g.connect()) as db, db:
            db.execute("DELETE FROM usage_monthly")
            db.execute("""INSERT INTO usage_monthly(month,since,personal_messages,personal_attachments)
                          VALUES('2026-12',?,7,35)""", (stamp("2026-12-31"),))
            db.execute("""INSERT INTO usage_monthly(month,personal_messages,personal_attachments,guest_messages)
                          VALUES('2027-01',3,18,2)""")
        self.clock = self.enterContext(patch("pilot.costs.now", return_value=NOW))

    def read(self):
        response = self.c.get(URL, headers=self.admin).raise_for_status()
        self.assertIn("no-store", response.headers["cache-control"])
        self.assertIs(response.json()["billing_enabled"], False)
        return response.json()

    def save(self, book, path=MONTH):
        return self.c.put(path, headers=self.admin, json=book).raise_for_status().json()

    def refresh(self):
        return self.c.post(URL + "/refresh", headers=self.admin).raise_for_status().json()

    def test_month_boundary_and_partial_activity_without_provider(self):
        with patch("httpx.AsyncClient") as network:
            report = self.read()
            network.assert_not_called()
        current, previous = report["months"]
        self.assertEqual([current["month"], previous["month"]], ["2027-01", "2026-12"])
        self.assertEqual(current["usage"]["messages"], 5)
        self.assertEqual(current["usage"]["homes"][0]["home"], "original")
        self.assertEqual(current["usage"]["partial"], 0)
        self.assertEqual(previous["usage"]["partial"], 1)
        self.assertEqual(previous["usage"]["messages"], 7)
        self.assertEqual(current["messaging"], dict(amount=.025, source="estimate"))
        self.assertEqual(current["lines"], dict(amount=1.1, source="estimate"))
        self.assertIsNone(previous["lines"]["amount"])
        self.assertIsNone(current["hosting"]["amount"])
        self.assertTrue(current["partial"])
        self.assertEqual(report["summary"]["total"], 1.125)
        self.assertEqual(report["summary"]["budget"], 10)
        for key in ("balance", "headroom", "eligible", "spares", "updated_at"):
            self.assertIsNone(report["summary"][key])
        self.clock.return_value = stamp("2027-02-01")
        current, previous = self.read()["months"]
        self.assertEqual(current["usage"]["messages"], 0)
        self.assertEqual(previous["usage"]["messages"], 5)
        self.clock.return_value = stamp("2026-11-30")
        current, previous = self.read()["months"]
        self.assertIsNone(current["usage"]["messages"])
        self.assertIsNone(previous["total"])

    def test_unavailable_gallery_cannot_be_read_as_zero_or_recreated(self):
        key = self.c.post("homes", headers=self.admin,
                          json=dict(name="My family", number=self.f.other)).raise_for_status().json()
        owner = test_upgrade.bearer(key["code"])
        home = self.c.get("account", headers=self.admin).json()["homes"][1]["id"]
        path = self.f.root / "households-v2" / home / "photos.sqlite"
        path.rename(path.with_suffix(".unavailable"))
        report = self.read()["months"][0]
        self.assertEqual(report["usage"]["reporting"], 1)
        self.assertEqual(report["usage"]["homes"][1]["home"], home)
        self.assertIsNone(report["usage"]["homes"][1]["messages"])
        self.assertTrue(report["partial"])
        self.assertFalse(path.exists())
        for token, status in ((owner, 403), ({}, 401), (self.f.tv, 401)):
            for method, path in (("GET", URL), ("PUT", MONTH), ("POST", URL + "/refresh")):
                r = self.c.request(method, path, headers=token, json=report["book"] if method == "PUT" else None)
                self.assertEqual(r.status_code, status, (method, path))

    def test_reconciliations_replace_estimates_without_counting_funding(self):
        book = self.read()["months"][0]["book"]
        book["settings"].update(line=2.15, part=.004, carrier=.0035, hosting=3.6, budget=5)
        book["entries"] = [receipt("one_off", .56), receipt("processing", .17),
                           receipt("credit", 5), receipt("funding", 25)]
        saved = self.save(book)
        self.assertEqual(saved["summary"]["total"], 6.5175)
        self.assertEqual(saved["summary"]["remaining"], -1.5175)
        self.assertTrue(saved["summary"]["alerts"])
        self.assertEqual(saved["months"][0]["confirmed"], .73)
        self.assertEqual(self.c.put(MONTH, headers=self.admin, json=book).status_code, 409)
        book = saved["months"][0]["book"]
        book["entries"] += [receipt("messaging", .2), receipt("lines", 1.7), receipt("hosting", 0)]
        current, previous = self.save(book)["months"]
        self.assertEqual(current["total"], 2.63)
        self.assertEqual(current["confirmed"], 2.63)
        self.assertFalse(current["estimated"])
        self.assertFalse(current["partial"])
        self.assertEqual(current["messaging"]["source"], "receipt")
        self.assertEqual(previous["book"]["entries"], [])
        self.assertEqual(previous["book"]["settings"]["budget"], 10)
        before = previous["book"]
        before["entries"] = [receipt("processing", 1)]
        self.save(before, URL + "/2026-12")
        self.assertEqual(self.read()["months"][1]["confirmed"], 1)
        self.assertEqual(self.f.rows(self.f.root), self.f.before)

    def test_strict_inputs_and_audit_rollback(self):
        book = self.read()["months"][0]["book"]
        for item in (dict(book, revision=False), dict(book, other=0),
                     *(dict(book, settings=dict(book["settings"], line=x))
                       for x in (True, -1, "1.5", 1.0000001, 10**12)),
                     dict(book, entries=[receipt("lines", 1)] * 2),
                     dict(book, entries=[receipt("credit", 1, "2027-02-01")]),
                     dict(book, entries=[receipt("credit", 1, "2026-02-30")]),
                     dict(book, entries=[receipt("unknown", 1)])):
            self.assertEqual(self.c.put(MONTH, headers=self.admin, json=item).status_code, 422, item)
        self.assertEqual(self.c.put(URL + "/2027-02", headers=self.admin, json=book).status_code, 422)
        book["settings"]["line"] = 2
        with patch("pilot.admin_history.record", side_effect=sqlite3.IntegrityError):
            self.assertEqual(self.c.put(MONTH, headers=self.admin, json=book).status_code, 503)
        self.assertEqual(self.read()["months"][0]["book"]["revision"], 0)

    def provider(self, override=None):
        calls = []
        self.enterContext(patch.dict(os.environ, TELNYX_API_KEY="fixture-private",
                                    TELNYX_MESSAGING_PROFILE_ID="fixture-profile"))
        async def get(client, url, **options):
            request = client.build_request("GET", url, **options)
            self.assertEqual(request.url.host, "api.telnyx.com")
            self.assertEqual(request.url.scheme, "https")
            self.assertFalse(client.follow_redirects)
            self.assertEqual(request.headers["authorization"], "Bearer fixture-private")
            path = request.url.path
            calls.append(path)
            if override:
                alternate = override(request)
                if alternate is not None:
                    return alternate
            if path == "/v2/balance":
                data = dict(data=dict(balance="2.2321", available_credit="100.00", currency="USD"))
            elif path == "/v2/messaging_profiles/fixture-profile":
                data = dict(data=dict(enabled=True, webhook_url="https://example.org/telnyx", webhook_api_version="2"))
            elif path.endswith("/phone_numbers"):
                rows = [dict(phone_number=n, country_code="US", features=dict(mms=dict(domestic_two_way=True)))
                        for n in (self.f.number, self.f.other, "+12025550194")]
                rows.append(dict(rows[0], phone_number="+12025550195", features=dict(mms=None)))
                data = dict(data=rows, meta=dict(total_pages=1))
            elif path == "/v2/usage_reports/summary":
                start, end = (request.url.params[k] for k in ("start_date", "end_date"))
                if start == "2026-12-01T00:00:00Z":
                    self.assertEqual(end, "2027-01-01T00:00:00Z")
                    data = dict(meta=dict(start_time=start, end_time=end), data=[])
                else:
                    self.assertEqual(start, "2027-01-01T00:00:00Z")
                    self.assertEqual(end, "2027-01-13T07:15:22Z")
                    data = dict(meta=dict(start_time=start, end_time="2027-01-13T08:00:00.000Z"),
                                data=[dict(product="messaging", record_count=13,
                                           costs=[dict(currency="USD", amount=.073221)]),
                                      dict(product="other", costs=[dict(currency="USD", amount=90)])])
            else:
                self.fail(path)
            return httpx.Response(200, json=dict(data, private="hidden field"), request=request)
        self.enterContext(patch("httpx.AsyncClient.get", new=get))
        return calls

    def test_separate_account_spares_and_rounded_usage_no_raw_payload(self):
        calls = self.provider()
        self.read()
        self.assertEqual(calls, [])
        result = self.refresh()
        self.assertEqual(len(calls), 5)
        self.assertEqual(self.read(), result)
        self.assertEqual(len(calls), 5)
        summary = result["summary"]
        self.assertEqual(summary["balance"], 2.2321)
        self.assertEqual((summary["eligible"], summary["spares"]), (3, 2))
        self.assertEqual((summary["renewal"], summary["headroom"]), (3.3, -1.0679))
        self.assertEqual(summary["total"], 3.373221)
        current, previous = result["months"]
        self.assertEqual(current["spare_cost"], 2.2)
        self.assertEqual(current["messaging"], dict(amount=.073221, source="telnyx"))
        self.assertEqual(current["provider"]["messaging"]["records"], 13)
        self.assertEqual(previous["messaging"], dict(amount=0, source="telnyx"))
        self.assertEqual(current["usage"]["homes"][0]["estimate"], .025)
        with closing(sqlite3.connect(self.f.root / REGISTRY)) as db:
            stored = db.execute("SELECT * FROM cost_provider").fetchall()
            self.assertTrue(stored)
        for value in ("fixture-private", "fixture-profile", "hidden field", self.f.number, self.f.other):
            self.assertNotIn(value, json.dumps([result, stored]))
        book = current["book"]
        book["entries"] = [receipt("messaging", .9)]
        self.assertEqual(self.save(book)["summary"]["total"], 4.2)
        self.assertEqual(len(calls), 5)

    def test_provider_failures_are_independent_missing_and_sanitized(self):
        self.assertEqual(self.refresh()["months"][0]["provider"]["balance"]["status"], "unconfigured")
        def bad(request):
            if request.url.path.endswith("/balance"):
                raise httpx.ReadTimeout("private error")
            if request.url.path.endswith("/summary"):
                return httpx.Response(403, json=dict(error="private error"), request=request)
        self.provider(bad)
        report = self.refresh()
        self.assertNotIn("private error", json.dumps(report))
        self.assertIsNone(report["summary"]["balance"])
        self.assertIsNone(report["summary"]["headroom"])
        self.assertEqual(report["summary"]["spares"], 2)
        current = report["months"][0]
        self.assertEqual(current["provider"]["balance"]["status"], "timeout")
        self.assertEqual(current["provider"]["messaging"]["status"], "denied")
        self.assertEqual(current["messaging"]["source"], "estimate")

    def test_reject_wrong_currency_malformed_inventory_and_wrong_utc_window(self):
        def broken(request):
            path = request.url.path
            if path.endswith("/balance"):
                value = dict(data=dict(currency="CAD", balance=8))
            elif path.endswith("/summary"):
                value = dict(data=[], meta=dict(start_time="2026-12-01T00:00:00.000Z",
                                                end_time="2027-01-01T01:00:00.000Z"))
            elif path.endswith("/phone_numbers"):
                value = dict(data=[{}], meta=dict(total_pages=1))
            else:
                return None
            return httpx.Response(200, request=request, json=value)
        self.provider(broken)
        report = self.refresh()
        self.assertIsNone(report["summary"]["eligible"])
        self.assertIsNone(report["summary"]["balance"])
        current, previous = report["months"]
        self.assertEqual(current["provider"]["balance"]["status"], "currency")
        self.assertEqual(current["provider"]["inventory"]["status"], "invalid")
        for record in (current, previous):
            self.assertEqual(record["provider"]["messaging"]["status"], "invalid")
            self.assertEqual(record["messaging"]["source"], "estimate")

    def test_saved_counts_age_out_and_enrollment_invalidates_matching(self):
        self.provider()
        self.refresh()
        self.clock.return_value = NOW + 86401
        old = self.read()
        self.assertIsNone(old["summary"]["headroom"])
        self.assertIn("stale", old["months"][0]["gaps"])
        self.c.post("homes", headers=self.admin, json=dict(name="Second", number=self.f.other)).raise_for_status()
        stale = self.read()
        self.assertIsNone(stale["summary"]["spares"])
        self.assertEqual(stale["summary"]["renewal"], 2.2)
        self.assertEqual(stale["months"][0]["provider"]["inventory"]["status"], "mismatch")
        self.assertTrue(any("Refresh Telnyx" in msg for msg in stale["summary"]["alerts"]))

    def test_malformed_mms_never_implies_zero_spares_or_renewal_headroom(self):
        mms = {}
        def partial(request):
            if request.url.path.endswith("/phone_numbers"):
                items = [dict(phone_number=self.f.number, country_code="US", features=dict(mms=dict(domestic_two_way=True))),
                         dict(phone_number=self.f.other, country_code="US", features=dict(mms=mms))]
                return httpx.Response(200, request=request, json=dict(data=items, meta=dict(total_pages=1)))
        self.provider(partial)
        for mms in ({}, {"domestic_two_way":"false"}, {"domestic_two_way":1}):
            with self.subTest(mms=mms):
                summary = self.refresh()["summary"]
                self.assertIsNone(summary["spares"])
                self.assertIsNone(summary["headroom"])

    def test_stale_balance_warns_even_when_inventory_denied_and_receipts_complete(self):
        def denied(request):
            if request.url.path.endswith("/phone_numbers"):
                return httpx.Response(403, request=request, json={})
        self.provider(denied)
        book = self.refresh()["months"][0]["book"]
        book["entries"] = [receipt(kind, 1) for kind in ("lines", "messaging", "hosting")]
        self.save(book)
        self.clock.return_value = NOW + 5*86400
        status = self.read()["summary"]
        self.assertFalse(status["partial"])
        self.assertTrue(any("Refresh Telnyx" in msg for msg in status["alerts"]))
        self.assertIsNone(status["headroom"])

    def test_recheck_session_after_provider_and_writer_lock(self):
        headers = {"X-Frame": "portal", "X-Frame-Context": "admin"}
        self.c.cookies.set("ff24", "fixture-session")
        self.provider()
        book = self.read()["months"][0]["book"]
        for path, method, body in ((MONTH, "PUT", book), (URL+"/refresh", "POST", None)):
            user = ("admin", None)
            with patch("pilot.accounts.session", side_effect=[user] * (2 if method == "POST" else 1)
                       + [("owner", "original")]):
                r = self.c.request(method, path, headers=headers, json=body)
            self.assertEqual(r.status_code, 412)
        report = self.read()
        self.assertEqual(report["months"][0]["book"]["revision"], 0)
        self.assertIsNone(report["summary"]["updated_at"])

    def test_do_not_return_costs_if_login_changes_during_gallery_reads(self):
        self.c.cookies.set("ff24", "fixture-session")
        headers = {"X-Frame": "portal", "X-Frame-Context": "admin"}
        admin = ("admin", None)
        with patch("pilot.accounts.session", side_effect=[admin, admin, ("owner", "original")]):
            result = self.c.get(URL, headers=headers)
        self.assertEqual(result.status_code, 412)
        self.assertNotIn("summary", result.json())

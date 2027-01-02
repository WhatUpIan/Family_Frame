"""System SMS release checks. All addresses, numbers and events here are synthetic."""
import base64
from datetime import datetime, timezone, timedelta
import json
import os
import secrets
import sqlite3
import time
import unittest
from contextlib import closing
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

import test_upgrade


def allow_test_invitations(test):
    """Simulate a future carrier-approved line in tests with a mocked transport."""
    test.enterContext(patch("pilot.messaging.RELEASED",True))
    test.enterContext(patch.dict(os.environ,FRAMELEE_SMS_ENABLED="true",
                                 FRAMELEE_SMS_APPROVED_CAMPAIGN="C123456",FRAMELEE_SMS_APPROVED_NUMBERS=test.f.other))
    test.c.put("https://example.org/manage/admin/messaging",headers=test.f.admin,
               json=dict(version=0,paused=False,receipts=True,invites=True,cap_cents=200)).raise_for_status()


class Messaging(unittest.TestCase):
    def setUp(self):
        self.f = test_upgrade.InPlace()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.admin = self.f.admin
        self.db = self.f.root / "households-v2" / "pilot.sqlite"
        self.cell, self.line = self.f.sender, self.f.number
        self.env = dict(TELNYX_INVITES_ENABLED="true", TELNYX_API_KEY="mock",
                        TELNYX_MESSAGING_PROFILE_ID="test", FRAMELEE_SMS_ENABLED="true",
                        FRAMELEE_SMS_APPROVED_CAMPAIGN="C123456",
                        FRAMELEE_SMS_APPROVED_NUMBERS=self.line+","+self.f.other)
        self.enterContext(patch.dict(os.environ, self.env))
        self.send = self.enterContext(patch("httpx.post"))
        self.send.side_effect = lambda *a, **kw: httpx.Response(200, json={"data":{"id":"out"+str(self.send.call_count)}})
        self.discover = self.enterContext(patch("pilot.inventory.discover", return_value={self.f.other}))
        self.enterContext(patch("gallery.fetch", return_value=b"jpeg"))
        self.enterContext(patch("gallery.normalize", return_value=b"jpeg"))
        self.enterContext(patch("pilot.media.fetch", return_value=b"jpeg"))
        self.enterContext(patch("pilot.media.normalize", return_value=b"jpeg"))
        self.c = self.enterContext(TestClient(self.f.build(), base_url="https://example.org/manage/",
                                             headers={"X-Frame":"portal"}))

    def rows(self, sql):
        with closing(sqlite3.connect(self.db)) as db:
            return db.execute(sql).fetchall()

    def info(self):
        r = self.c.get("admin/messaging", headers=self.admin)
        r.raise_for_status()
        return r.json()

    def settings(self, **changes):
        return self.c.put("admin/messaging", headers=self.admin, json=dict(self.info()["settings"], **changes))

    def incoming(self, text="", key=None, *, to=None, cell=None, parts=0, when=None, profile="test", signed=True):
        p = {"id":key or secrets.token_hex(8), "from":{"phone_number":cell or self.cell},
             "to":[{"phone_number":to or self.line}], "text":text, "messaging_profile_id":profile,
             "media":[{"url":"https://media.telnyx.com/test.jpg"} for _ in range(parts)]}
        return self.event("message.received", p, when, signed)

    def event(self, kind, payload, when=None, signed=True):
        event = {"event_type":kind,"payload":payload}
        if when!="omit":
            event["occurred_at"] = datetime.now(timezone.utc).isoformat() if when is None else when
        body = json.dumps({"data":event}).encode()
        stamp = str(int(time.time()))
        sig = self.f.key.sign(stamp.encode()+b"|"+body)
        r = self.c.post("https://example.org/telnyx", content=body, headers={"telnyx-timestamp":stamp,
                        "telnyx-signature-ed25519":base64.b64encode(sig).decode() if signed else ""})
        self.assertEqual(r.status_code, 204 if signed else 403)

    def invite(self):
        return self.c.post("homes", headers=self.admin, json=dict(name="Oak",number=self.f.other,
            invite=dict(name="Pat",cell=self.cell,consent=True,method="telnyx",request_id=secrets.token_hex(16))))

    def test_release_lock_includes_legacy_invites_even_with_all_settings(self):
        self.assertEqual(self.invite().status_code, 409)
        self.discover.assert_not_called()
        self.assertEqual(len(self.c.get("account",headers=self.admin).json()["homes"]), 1)
        self.assertFalse(self.info()["released"])
        self.assertFalse(self.info()["ready"])
        self.assertFalse(self.c.get("account",headers=self.admin).json()["sms"])
        self.incoming("RECEIPTS","join")
        self.incoming("HELP")
        self.incoming("photo",parts=1)
        self.assertTrue(self.rows("SELECT 1 FROM sms_history WHERE status='Blocked'"))
        self.assertEqual(self.info()["subscribed"], 0)
        self.assertEqual(self.info()["month"]["reserved_cents"], 0)
        self.send.assert_not_called()
        with patch("pilot.messaging.RELEASED", True):
            self.incoming("RECEIPTS","join")
            self.incoming("another photo",parts=1)
        self.send.assert_not_called()

    def test_admin_only_redacted_and_versioned(self):
        self.assertEqual(self.c.get("admin/messaging").status_code,401)
        self.assertEqual(self.c.get("admin/messaging",headers=self.f.tv).status_code,401)
        owner = test_upgrade.bearer(self.c.post("homes",headers=self.admin,
                                               json=dict(name="Oak",number=self.f.other)).json()["code"])
        controls = self.info()["settings"]
        self.assertEqual(self.c.get("admin/messaging",headers=owner).status_code,403)
        self.assertEqual(self.c.put("admin/messaging",headers=owner,json=controls).status_code,403)
        for change in (dict(enabled=True),dict(cap_cents=-1),dict(cap_cents=True),dict(cap_cents=100001),
                       dict(receipts="true"),dict(to=self.cell,text="send")):
            self.assertEqual(self.settings(**change).status_code,422)
        self.settings(paused=True,cap_cents=100).raise_for_status()
        self.assertEqual(self.c.put("admin/messaging",headers=self.admin,json=controls).status_code,409)
        self.assertTrue(self.info()["settings"]["paused"])
        self.assertEqual(self.info()["settings"]["cap_cents"],100)
        self.assertIn("Messaging",self.c.get("admin/history",headers=self.admin).text)
        self.incoming("STOP", "private-provider-id")
        self.assertEqual(self.info()["stopped"],1)
        self.assertNotIn(self.cell,json.dumps(self.info()))
        self.assertNotIn("private-provider-id",json.dumps(self.info()))
        self.send.assert_not_called()

    def simulate(self):
        self.enterContext(patch("pilot.messaging.RELEASED", True))
        self.settings(paused=False,receipts=True,invites=True,cap_cents=200).raise_for_status()

    def test_receipts_requires_a_separate_text_and_shares_one_subscription_with_old_phrase(self):
        self.simulate()
        self.incoming("RECEIPTS", parts=1)
        self.incoming("send receipts")
        self.incoming("RECEIPTS", profile="other")
        self.send.assert_not_called()
        self.incoming("  receipts  ")
        self.assertEqual(self.info()["subscribed"],1)
        for phrase in ("Frequency varies","rates may apply","not a condition of purchase","HELP","STOP"):
            self.assertIn(phrase,self.send.call_args.kwargs["json"]["text"])
        self.incoming("FRAMELEE UPDATES")
        self.incoming("RECEIPTS")
        self.assertEqual(self.send.call_count,1)
        self.incoming("STOP")
        self.incoming("RECEIPTS")
        self.assertEqual(self.info()["subscribed"],0)
        self.assertEqual(self.send.call_count,1)

    def test_explicit_scoped_consent_and_one_receipt_per_mms(self):
        self.simulate()
        self.incoming("FRAMELEE AGREE")
        self.incoming("START")
        self.incoming("FRAMELEE UPDATES", signed=False)
        self.incoming("FRAMELEE UPDATES", profile="other")
        self.incoming("FRAMELEE UPDATES", to="+12025550166")
        self.incoming("family caption",parts=1)
        self.send.assert_not_called()
        self.incoming("  framelee   updates  ","optin")
        self.incoming("FRAMELEE UPDATES","optin")
        self.assertEqual(self.send.call_count,1)
        self.assertEqual(self.info()["subscribed"],1)
        self.assertIn("STOP", self.send.call_args.kwargs["json"]["text"])
        self.incoming("private-caption", "photo1", parts=2)
        self.incoming("private-caption", "photo1", parts=2)
        self.incoming("unknown", parts=1,cell="+12025550167")
        self.assertEqual(self.send.call_count,2)
        sms = self.send.call_args.kwargs["json"]
        self.assertEqual((sms["from"],sms["to"]), (self.line,self.cell))
        self.assertIn("received",sms["text"])
        self.assertNotIn("private-caption",json.dumps(self.info())+sms["text"])
        self.assertNotIn(self.cell,json.dumps(self.info()))
        self.assertEqual(self.info()["month"]["reserved_cents"],4)

    def test_original_stop_start_does_not_restore_consent_or_accept_old_events(self):
        self.simulate()
        self.incoming("FRAMELEE UPDATES","a")
        self.incoming("STOP", "stop")
        self.assertEqual(self.rows("SELECT * FROM sms_stops"),[(self.cell,)])
        self.incoming("FRAMELEE UPDATES","b")
        self.incoming("START","start")
        self.incoming("FRAMELEE UPDATES","a")
        self.incoming("image",parts=1)
        self.assertEqual(self.info()["subscribed"],0)
        self.assertEqual(self.send.call_count,1)
        self.incoming("FRAMELEE UPDATES","c")
        self.incoming("STOP ALL","new-stop")
        self.incoming("START","start")
        self.incoming("image",parts=1)
        self.assertEqual(self.info()["stopped"],1)
        self.assertEqual(self.send.call_count,2)

    def test_atomic_budget_pause_and_no_retries(self):
        self.simulate()
        self.settings(cap_cents=4).raise_for_status()
        self.incoming("FRAMELEE UPDATES")
        self.settings(paused=True).raise_for_status()
        self.incoming("sample",parts=1)
        self.settings(paused=False).raise_for_status()
        self.send.side_effect = httpx.TimeoutException("private error")
        self.incoming("sample","unknown",parts=1)
        self.incoming("sample","unknown",parts=1)
        self.incoming("sample","cap",parts=1)
        self.assertEqual(self.send.call_count,2)
        recent = self.info()["recent"]
        self.assertEqual(recent[0]["status"],"Blocked")
        self.assertIn("budget",recent[0]["detail"].lower())
        self.assertEqual(recent[1]["status"],"Delivery unknown")
        self.assertNotIn("private error",json.dumps(recent))
        self.assertEqual(self.info()["month"]["reserved_cents"],4)
        self.assertEqual(self.invite().status_code,409)
        self.assertEqual(self.rows("SELECT id FROM homes"),[])

    def test_templates_fit_a_single_segment_and_invitations_never_enroll_recipients(self):
        from pilot import messaging as sms
        invite = sms.invitation_text(self.line,"https://framelee.com/manage","x"*43)+sms.INVITE_FOOTER
        for text in (invite,sms.HELP,sms.WELCOME,sms.RECEIPT):
            self.assertEqual(sms.segments(text),1)
            self.assertIn("Framelee",text)
            self.assertIn("STOP",text)
        with self.assertRaises(ValueError):
            sms.segments("🙂")
        self.simulate()
        result = self.invite().raise_for_status().json()
        self.assertEqual(result["state"],"Accepted by Telnyx")
        token = result["message"].split("#invite=")[1]
        self.assertEqual(self.info()["subscribed"],0)
        self.assertNotIn(token,json.dumps(self.info()))
        for table in ("sms_history","sms_subscriptions","sms_settings"):
            data = repr(self.rows("SELECT * FROM "+table))
            self.assertNotIn(token,data)
            self.assertNotIn(self.cell,data)
        self.incoming("sample",parts=1,to=self.f.other)
        self.send.assert_called_once()

    def test_extra_frame_consent_is_scoped_and_stop_covers_all_numbers(self):
        self.simulate()
        owner = test_upgrade.bearer(self.c.post("homes",headers=self.admin,
                                    json=dict(name="Oak",number=self.f.other)).json()["code"])
        self.c.put("senders",headers=owner,json=dict(name="Pat",number=self.cell)).raise_for_status()
        self.incoming("FRAMELEE UPDATES",to=self.f.other)
        self.incoming("image",parts=1)
        self.send.assert_called_once()
        self.incoming("image",parts=2,to=self.f.other)
        self.assertEqual(self.send.call_count,2)
        self.assertEqual(self.send.call_args.kwargs["json"]["from"],self.f.other)
        self.incoming("FRAMELEE UPDATES")
        self.assertEqual(self.info()["subscribed"],2)
        self.incoming("STOP",to=self.f.other,parts=1)
        self.incoming("image",parts=1)
        self.incoming("FRAMELEE HELP",to=self.f.other)
        self.assertEqual(self.send.call_count,3)
        self.assertEqual(self.info()["subscribed"],0)

    def test_no_consent_proof_collected_while_release_is_locked(self):
        self.incoming("FRAMELEE UPDATES")
        self.assertEqual(self.rows("SELECT consent FROM sms_history WHERE kind='welcome'"),[(None,)])
        self.assertEqual(self.rows("SELECT * FROM sms_subscriptions"),[])
        self.send.assert_not_called()

    def test_legacy_stop_records_apply_even_outside_the_sending_area(self):
        self.incoming("STOP",cell="+442079460123")
        self.assertEqual(self.rows("SELECT cell FROM sms_stops"),[("+442079460123",)])
        self.incoming("FRAMELEE UPDATES",cell="+442079460123")
        self.send.assert_not_called()

    def test_extra_release_conditions_and_template_help(self):
        self.simulate()
        for key,value in (("FRAMELEE_SMS_APPROVED_CAMPAIGN",""),("FRAMELEE_SMS_ENABLED","false"),
                          ("FRAMELEE_SMS_APPROVED_NUMBERS",self.f.other),("TELNYX_API_KEY",""),
                          ("FRAMELEE_SMS_APPROVED_NUMBERS",self.line+", *")):
            with self.subTest(key=key), patch.dict(os.environ,{key:value}):
                self.incoming("FRAMELEE UPDATES")
                self.assertEqual(self.info()["subscribed"],0)
        self.incoming("HELP")
        self.send.assert_not_called()
        self.assertEqual(self.info()["recent"][0]["status"],"Provider managed")
        self.incoming("FRAMELEE HELP","help")
        self.incoming("FRAMELEE HELP","help")
        self.assertIn("support@framelee.com",self.send.call_args.kwargs["json"]["text"])
        self.send.assert_called_once()

    def test_stop_between_reservation_and_provider_attempt(self):
        from pilot import messaging as sms
        self.simulate()
        self.incoming("FRAMELEE UPDATES")
        with patch("pilot.sms_events.send_once") as pending:
            self.incoming("sample",parts=1)
        registry,msg = pending.call_args.args
        self.incoming("UNSUBSCRIBE")
        self.assertEqual(sms.deliver(registry,msg),"Blocked")
        self.incoming("START")
        self.assertEqual(sms.deliver(registry,msg),"Blocked")
        self.assertEqual(self.info()["month"]["reserved_cents"],2)
        self.send.assert_called_once()

    def test_concurrent_events_spend_only_the_available_reservation(self):
        from concurrent.futures import ThreadPoolExecutor
        self.simulate()
        self.settings(cap_cents=4).raise_for_status()
        self.incoming("FRAMELEE UPDATES")
        with ThreadPoolExecutor(5) as pool:
            list(pool.map(lambda i:self.incoming("image",str(i),parts=1),[0,0,1,2,3]))
        self.assertEqual(self.send.call_count,2)
        self.assertEqual(self.info()["month"]["reserved_cents"],4)
        self.assertEqual(self.info()["month"]["blocked"],3)

    def test_stale_signed_events_cannot_enroll_or_undo_stop(self):
        self.simulate()
        def ago(seconds):
            return (datetime.now(timezone.utc)-timedelta(seconds=seconds)).isoformat()
        self.incoming("FRAMELEE UPDATES",when=ago(1800))
        self.incoming("FRAMELEE UPDATES",when="bad-event-time")
        self.incoming("STOP",when=ago(40))
        self.incoming("START",when=ago(90))
        self.incoming("FRAMELEE UPDATES",when=ago(60))
        self.assertEqual(self.info()["stopped"],1)
        self.incoming("START",when=ago(10))
        self.incoming("FRAMELEE UPDATES",when=ago(30))
        self.assertEqual(self.info()["stopped"],0)
        self.assertEqual(self.info()["subscribed"],0)
        self.send.assert_not_called()

    def test_verified_events_without_provider_time_cannot_override_an_opt_out(self):
        self.simulate()
        self.incoming("STOP",when="")
        self.incoming("START",when="")
        self.incoming("FRAMELEE UPDATES",when="")
        self.assertEqual(self.info()["stopped"],1)
        self.send.assert_not_called()

    def test_missing_receipt_timestamp_fails_closed_and_old_sms_does_not_reenroll(self):
        self.simulate()
        self.incoming("FRAMELEE UPDATES",when="")
        self.event("message.received",{"id":"null-time","text":"FRAMELEE UPDATES","messaging_profile_id":"test",
                    "from":{"phone_number":self.cell},"to":[{"phone_number":self.line}]},when="omit")
        self.send.assert_not_called()
        self.assertEqual(self.info()["subscribed"],0)

    def test_unsuccessful_welcome_cannot_leave_active_delivery(self):
        self.simulate()
        self.send.side_effect = [httpx.Response(400),httpx.TimeoutException("timeout")]
        self.incoming("FRAMELEE UPDATES")
        self.assertEqual(self.info()["subscribed"],0)
        self.incoming("image",parts=1)
        self.incoming("FRAMELEE UPDATES")
        self.assertEqual(self.info()["subscribed"],0)
        self.assertEqual(self.send.call_count,2)

    def test_failed_welcome_cancels_only_the_matching_subscription(self):
        self.simulate()
        self.incoming("FRAMELEE UPDATES")
        self.event("message.finalized",dict(id="out1",to=[dict(phone_number=self.cell,status="delivery_failed")]))
        self.assertEqual(self.info()["subscribed"],0)
        self.incoming("FRAMELEE UPDATES")
        self.event("message.finalized",dict(id="out1",to=[dict(phone_number=self.cell,status="delivery_failed")]))
        self.assertEqual(self.info()["subscribed"],1)

    def test_account_invitation_cannot_export_a_pending_draft_as_consent(self):
        self.simulate()
        self.incoming("FRAMELEE UPDATES")
        self.incoming("STOP")
        self.incoming("START")
        self.assertEqual(self.info()["subscribed"],0)
        self.settings(cap_cents=0).raise_for_status()
        self.assertEqual(self.invite().status_code,409)
        self.assertEqual(self.rows("SELECT id FROM homes"),[])
        self.assertFalse(self.info()["ready"])
        self.send.assert_called_once()

    def test_disabled_legacy_invite_flag_cannot_override_message_type(self):
        self.simulate()
        self.settings(invites=False).raise_for_status()
        self.assertEqual(self.invite().status_code,409)
        self.assertEqual(self.rows("SELECT id FROM homes"),[])
        self.send.assert_not_called()

    def test_finalized_matches_recipient_and_provider_once(self):
        self.simulate()
        self.incoming("FRAMELEE UPDATES")
        def finish(cell, status):
            self.event("message.finalized", dict(id="out1", to=[dict(phone_number=cell,status=status)]))
        finish("+12025550199","delivered")
        self.assertEqual(self.info()["recent"][0]["status"],"Accepted by Telnyx")
        finish(self.cell,"delivered")
        finish(self.cell,"delivery_failed")
        self.assertEqual(self.info()["recent"][0]["status"],"Delivered")
        self.send.assert_called_once()

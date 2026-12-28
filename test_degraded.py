"""Synthetic signed callbacks with the portal unavailable and the original TV still online."""
import base64
import json
import os
import secrets
import sqlite3
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

from gallery import create_app
from pilot.invites import START_COMMANDS, STOP_COMMANDS


ORIGINAL = "+12025550190"
OTHER = "+12025550191"
SENDER = "+12025550192"
ADDED = "+12025550193"


class DegradedPortal(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.key = Ed25519PrivateKey.generate()
        self.enterContext(patch.dict(os.environ, clear=True))
        import main  # Its module-level app must never read real settings.

        self.build = main.build
        os.environ.update(
            FRAME_DIR=str(self.root), FRAME_PASSWORD=secrets.token_urlsafe(32), FAMILY=SENDER+"=Original",
            TELNYX_NUMBER=ORIGINAL,
            TELNYX_PUBLIC_KEY=base64.b64encode(self.key.public_key().public_bytes_raw()).decode(),
        )
        self.registry = self.root / "households-v2" / "pilot.sqlite"

    def client(self, app=None):
        # Deliberately skip lifespan so no worker can fetch queued fixtures.
        client = TestClient(app or self.build())
        self.addCleanup(client.close)
        return client

    def signed(self, client, payload, kind="message.received", *, age=0, tamper=False):
        stamp = str(int(time.time()) - age)
        raw = json.dumps({"data": {"event_type": kind, "payload": payload}}).encode()
        signature = self.key.sign(stamp.encode() + b"|" + raw)
        return client.post("/telnyx", content=raw + (b" " if tamper else b""), headers={
            "telnyx-timestamp": stamp, "telnyx-signature-ed25519": base64.b64encode(signature).decode(),
        })

    def photo(self, target=ORIGINAL, sender=SENDER):
        return {"id": secrets.token_hex(8), "from": {"phone_number": sender},
                "to": [{"phone_number": target}], "text": "Private caption",
                "media": [{"url": "fixture:private.jpg"}]}

    def queued(self, client):
        with closing(client.app.state.gallery.connect()) as db:
            return db.execute("SELECT message,sender FROM inbox").fetchall()

    def test_failed_before_overrides_preserves_tv_but_retries_signed_deliveries(self):
        original = self.build().state.gallery
        original.save(b"saved", "Original", "Existing")
        tv = {"Authorization": "Bearer " + original.config["token"]}
        with self.assertLogs("uvicorn.error", "ERROR") as logs, \
             patch("upgrade.protect", side_effect=OSError("private path")):
            client = self.client()
        self.assertNotIn("private path", str(logs.output))
        health = client.get("/health")
        self.assertEqual(health.status_code, 503)
        self.assertEqual(health.json(), {"ok": False})
        self.assertEqual(client.get("/manage/").status_code, 404)
        self.assertEqual(client.get("/feed").status_code, 401)
        photo, = client.get("/feed", headers=tv).json()["photos"]
        self.assertEqual(client.get("/image/"+photo["id"], headers=tv).content, b"saved")
        self.assertEqual(client.get("/slides", headers=tv).status_code, 200)

        for target in (ORIGINAL, OTHER):
            response = self.signed(client, self.photo(target))
            self.assertEqual(response.status_code, 503)
            self.assertNotIn(target, response.text)
            self.assertNotIn("Private", response.text)
        self.assertEqual(self.signed(client, self.photo(), tamper=True).status_code, 403)
        self.assertEqual(self.signed(client, self.photo(), age=600).status_code, 403)
        self.assertEqual(client.post("/telnyx", content=b"x"*256001).status_code, 413)
        self.assertEqual(self.signed(client, {}, "unrelated.event").status_code, 204)
        self.assertEqual(self.queued(client), [])

    def test_late_failure_uses_loaded_overrides_and_retries_portal_events(self):
        self.assertEqual(self.client().get("/health").status_code, 200)
        # A missing registered gallery fails after the original sender overrides load.
        with closing(sqlite3.connect(self.registry)) as db, db:
            db.executemany("INSERT INTO overrides VALUES(?,?)", [(SENDER, None), (ADDED, "Added")])
            db.execute("INSERT INTO homes(id,name,number,owner) VALUES(?,?,?,?)",
                       (secrets.token_hex(16), "Other", OTHER, secrets.token_hex(32)))
        with self.assertLogs("uvicorn.error", "ERROR"):
            client = self.client()
        self.assertEqual(client.get("/health").status_code, 503)
        accepted = self.photo(sender=ADDED)
        for photo in (self.photo(), accepted, accepted):
            self.assertEqual(self.signed(client, photo).status_code, 204)
        self.assertEqual(self.queued(client), [(accepted["id"], "Added")])

        event = self.photo(sender=ADDED)
        for targets in ([], [{"phone_number": OTHER}], event["to"] + [{"phone_number": OTHER}]):
            self.assertEqual(self.signed(client, dict(event, to=targets)).status_code, 503)
        del event["to"]
        self.assertEqual(self.signed(client, event).status_code, 503)
        self.assertIn("STOP", STOP_COMMANDS)
        self.assertIn("START", START_COMMANDS)
        sms = {"id": "consent", "from": {"phone_number": ADDED}, "to": [{"phone_number": ORIGINAL}]}
        for command in STOP_COMMANDS | START_COMMANDS:
            sms["text"] = " " + command.lower() + " "
            self.assertEqual(self.signed(client, sms).status_code, 503)
        sms.update(to=[{"phone_number": OTHER}], text="STOP")
        self.assertEqual(self.signed(client, sms).status_code, 503)
        delivery = {"id": "invite", "to": [{"phone_number": ADDED, "status": "delivered"}]}
        self.assertEqual(self.signed(client, delivery, "message.finalized").status_code, 503)
        self.assertEqual(self.signed(client, delivery, "message.finalized", tamper=True).status_code, 403)
        self.assertEqual(self.queued(client), [(accepted["id"], "Added")])

    def test_standalone_and_intentionally_disabled_keep_original_behavior(self):
        os.environ["FRAME_PORTAL"] = "off"
        standalone = self.build()
        self.assertFalse(self.registry.parent.exists())
        direct = create_app(self.root, standalone.state.gallery.config)
        for app in (standalone, direct):
            client = self.client(app)
            self.assertTrue(client.get("/health").json()["ok"])
            self.assertEqual(self.signed(client, self.photo()).status_code, 204)
            self.assertEqual(self.signed(client, self.photo(OTHER)).status_code, 204)
            self.assertEqual(self.signed(client, {}, "message.finalized").status_code, 204)
        self.assertEqual(len(self.queued(client)), 2)

    def test_blocked_webhook_keeps_health_responsive_and_routes_in_order(self):
        app = self.build()
        gallery, portal = app.state.gallery, app.state.portal
        ingest, route = gallery.ingest, portal.state.route
        started, release = threading.Event(), threading.Event()
        calls = []

        def blocked(*args, **kwargs):
            calls.append(("original", threading.get_ident()))
            started.set()
            if not release.wait(10):
                raise AssertionError("Timed out waiting for the health request")
            ingest(*args, **kwargs)

        def forwarded(*args):
            calls.append(("portal", threading.get_ident()))
            route(*args)

        # Entering TestClient keeps both requests on the same ASGI event loop.
        # A text-only event exercises both routers without queuing a download.
        sms = self.photo()
        del sms["media"]
        with TestClient(app) as client, patch.object(gallery, "ingest", blocked), \
             patch.object(portal.state, "route", forwarded), ThreadPoolExecutor(2) as pool:
            webhook = pool.submit(self.signed, client, sms)
            try:
                self.assertTrue(started.wait(5))
                health = pool.submit(client.get, "/health").result(timeout=4)
                self.assertEqual(health.status_code, 200)
                self.assertFalse(webhook.done())
            finally:
                release.set()
            self.assertEqual(webhook.result(timeout=5).status_code, 204)
        self.assertEqual([name for name, _ in calls], ["original", "portal"])
        self.assertEqual(calls[0][1], calls[1][1])

    def test_original_only_registry_must_not_be_recreated(self):
        app = self.build()
        self.assertTrue(self.registry.is_file())
        self.registry.rename(self.root / "registry.offline")
        self.assertEqual(list(self.registry.parent.iterdir()), [])
        with self.assertLogs("uvicorn.error", "ERROR"):
            client = self.client()
        self.assertEqual(client.get("/health").status_code, 503)
        self.assertEqual(self.signed(client, self.photo()).status_code, 503)
        self.assertFalse(self.registry.exists())
        self.assertEqual(self.queued(client), [])
        self.assertEqual(client.app.state.gallery.config["token"], app.state.gallery.config["token"])

    def test_missing_whole_portal_folder_after_boot_preserves_the_original(self):
        before = self.build()
        self.registry.parent.rename(self.root/"offline")
        client = self.client()
        self.assertEqual(client.get("/health").status_code,503)
        self.assertFalse(self.registry.parent.exists())
        self.assertEqual(client.app.state.gallery.config["token"],before.state.gallery.config["token"])
        self.assertEqual(self.signed(client,self.photo()).status_code,503)

    def test_missing_approval_overrides_must_not_reinstate_removed_senders(self):
        self.build()
        with closing(sqlite3.connect(self.registry)) as db,db:
            db.execute("ALTER TABLE overrides RENAME TO offline")
        client = self.client()
        self.assertEqual(client.get("/health").status_code,503)
        self.assertEqual(self.signed(client,self.photo()).status_code,503)
        self.assertEqual(self.queued(client),[])

    def test_prior_volume_markers_block_fresh_original_credentials(self):
        for marker in ("before-portal", "before-2.5", "before-later", "households-v2"):
            with self.subTest(marker=marker):
                root = self.root / marker
                (root / marker).mkdir(parents=True)
                with patch.dict(os.environ, FRAME_DIR=str(root)), self.assertRaises(RuntimeError):
                    self.build()
                self.assertEqual(list(root.iterdir()), [root / marker])

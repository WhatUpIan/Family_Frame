"""Sender edits cannot silently revive a number removed in a different browser."""
import unittest
import os
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient
import test_upgrade
from test_upgrade import bearer


class Senders(unittest.TestCase):
    def setUp(self):
        f = self.f = test_upgrade.InPlace()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.c = self.enterContext(TestClient(f.build(), base_url="https://example.org/manage/"))
        result = self.c.post("homes", headers=f.admin, json={"number": f.other, "name": "Pine"})
        self.own = bearer(result.raise_for_status().json()["code"])
        self.contact = {"name": "Chris", "number": f.sender}

    def names(self, headers):
        return self.c.get("account?mine=true", headers=headers).raise_for_status().json()["senders"]

    def test_edit_and_remove_are_conditional_and_home_specific(self):
        data = dict(self.contact, previous="Original")
        self.assertEqual(self.c.patch("senders", headers=self.own, json=data).status_code, 409)
        self.c.put("senders", headers=self.own, json=self.contact).raise_for_status()
        self.c.patch("senders", headers=self.f.admin, json=data).raise_for_status()
        self.assertEqual(self.names(self.f.admin), [self.contact])
        self.assertEqual(self.c.app.state.gallery.config["family"][self.f.sender], "Chris")
        self.c.post("senders/remove", headers=self.f.admin, json=dict(data, previous="Chris")).raise_for_status()
        self.assertEqual(self.names(self.f.admin), [])
        self.assertNotIn(self.f.sender, self.c.app.state.gallery.config["family"])
        self.assertEqual(self.c.patch("senders", headers=self.f.admin, json=dict(data, previous="Chris")).status_code, 409)
        self.assertEqual(self.names(self.own), [self.contact])
        self.assertEqual(self.f.rows(self.f.root), self.f.before)
        # The original FAMILY configuration must not re-approve them on startup.
        with TestClient(self.f.build(), base_url="https://example.org/manage/") as restarted:
            self.assertEqual(restarted.get("account?mine=true", headers=self.f.admin).json()["senders"], [])

    def test_concurrent_rename_and_stale_remove(self):
        self.c.put("senders", headers=self.own, json=self.contact).raise_for_status()
        def change(name):
            return self.c.patch("senders", headers=self.own, json=dict(self.contact, previous="Chris", name=name))
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(change, ("Robin", "Casey")))
        self.assertEqual(sorted(r.status_code for r in results), [200, 409])
        self.assertEqual(self.c.post("senders/remove", headers=self.own,
                                     json=dict(self.contact, previous="Chris")).status_code, 409)
        self.assertEqual(self.c.put("senders", headers=self.own,
                                   json=dict(self.contact, only_new=True)).status_code, 409)
        self.assertIn(self.names(self.own)[0]["name"], ("Robin", "Casey"))
        self.c.put("senders", headers=self.own, json=self.contact).raise_for_status()
        self.c.post("senders/remove", headers=self.own, json=self.contact).raise_for_status()
        self.assertEqual(self.names(self.own), [])

    def test_existing_international_family_number_can_still_be_managed(self):
        phone = "+447700900123"
        with patch.dict(os.environ,FAMILY=phone+"=Chris",TELNYX_NUMBER="+447700900222"), \
                TestClient(self.f.build(),base_url="https://example.org/manage/") as original:
            data = {"name":"Chris S","previous":"Chris","number":phone}
            original.patch("senders",headers=self.f.admin,json=data).raise_for_status()
            original.post("senders/remove",headers=self.f.admin,json=dict(data,previous="Chris S")).raise_for_status()
            self.assertEqual(original.get("account?mine=true",headers=self.f.admin).json()["senders"],[])
            self.assertEqual(original.put("senders",headers=self.own,json=data).status_code,422)

    def test_mode_and_access_guards(self):
        data = dict(self.contact, previous="Chris")
        self.c.put("senders", headers=self.own, json=self.contact).raise_for_status()
        self.assertEqual(self.c.patch("senders", json=data).status_code, 401)
        self.assertEqual(self.c.patch("senders", headers=self.own, json=self.contact).status_code, 422)
        self.assertEqual(self.c.patch("senders", headers=self.own, json=dict(data, name=" ")).status_code, 400)
        self.c.put("mode", headers=self.own, json={"mode":"business"}).raise_for_status()
        for method, url in [("PATCH","senders"), ("PUT","senders"), ("POST","senders/remove")]:
            response = self.c.request(method, url, headers={**self.own, "X-Frame-Mode":"personal"}, json=data)
            self.assertEqual(response.status_code, 409)
        self.assertEqual(self.c.patch("senders", headers=self.own, json=data).status_code, 409)
        self.c.put("mode", headers=self.own, json={"mode":"personal"}).raise_for_status()
        self.assertEqual(self.names(self.own), [self.contact])

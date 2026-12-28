import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

import test_upgrade
from pilot import inventory
from test_upgrade import bearer


class Upgrade24(unittest.TestCase):
    def setUp(self):
        self.f = test_upgrade.InPlace()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.c = self.enterContext(TestClient(self.f.build(),base_url="https://example.org/manage/",
                                              headers={"X-Frame":"portal"}))
        self.admin = self.f.admin
        self.owner = {"name":"Oak","number":self.f.other}
        self.login = {"email":"oak@example.org","password":"private test sample","remember":True}

    def test_account_and_recovery(self):
        invite = self.c.post("homes",headers=self.admin,json=self.owner).json()["code"]
        self.assertEqual(self.c.post("register",json=self.login).status_code,401)
        self.c.post("login",json={"password":invite}).raise_for_status()
        response = self.c.post("register",json=self.login)
        key = response.json()["recovery"]
        for part in ("HttpOnly","Secure","Max-Age=2592000"):
            self.assertIn(part,response.headers["set-cookie"])
        self.assertEqual(self.c.get("account",headers=bearer(invite)).status_code,401)
        self.assertEqual(self.c.get("account").json()["name"],"Oak")
        self.assertEqual(self.c.get("account",headers={"X-Frame":""}).status_code,401)
        self.assertEqual(self.c.put("inventory",json={"number":self.f.sender}).status_code,403)
        self.c.post("logout").raise_for_status()
        self.assertEqual(self.c.get("account").status_code,401)
        self.c.post("login",json=self.login).raise_for_status()
        old = self.c.cookies.get("ff24")
        body = dict(self.login,key=key,password="different passphrase")
        self.c.post("recover",json=body).raise_for_status()
        self.assertEqual(self.c.post("recover",json=body).status_code,400)
        self.assertEqual(self.c.get("account",headers={"cookie":"ff24="+old}).status_code,401)
        self.assertEqual(self.c.post("login",json=self.login).status_code,401)
        self.c.post("login",json=body).raise_for_status()
        home = self.c.get("account",headers=self.admin).json()["homes"][1]["id"]
        self.c.post("homes/"+home+"/reset",headers=self.admin).raise_for_status()
        self.assertEqual(self.c.get("profile").status_code,401)
        self.assertEqual(self.c.post("login",json=body).status_code,401)
        self.assertEqual(self.f.before,self.f.rows(self.f.root))

    def test_atomic_inventory(self):
        self.assertEqual(self.c.put("inventory",json={"number":self.f.number},headers=self.admin).status_code,409)
        self.c.put("inventory",json=self.owner,headers=self.admin).raise_for_status()
        def enroll(name):
            return self.c.post("homes",headers=self.admin,json={"name":name,"source":"pool"})
        with ThreadPoolExecutor(2) as workers:
            results = list(workers.map(enroll,["Oak","Elm"]))
        self.assertEqual(sorted(r.status_code for r in results),[200,409])
        self.assertEqual(next(r.json()["number"] for r in results if r.is_success),self.f.other)
        account = self.c.get("account",headers=self.admin).json()
        self.assertEqual(account["spares"],[])
        self.assertEqual(len(account["homes"]),2)

    def test_live_inventory_protocol(self):
        env = dict(TELNYX_API_KEY="mock",TELNYX_MESSAGING_PROFILE_ID="test")
        def get(url,**kwargs):
            if url.endswith("/test"):
                data = dict(webhook_url="https://example.org/telnyx",webhook_api_version="2",enabled=True)
            else:
                self.assertTrue(url.endswith("/test/phone_numbers"))
                data = [dict(phone_number=n,country_code="US",features={"mms":{"domestic_two_way":n!=self.f.sender}})
                        for n in (self.f.number,self.f.sender,self.f.other)]
            return httpx.Response(200,json={"data":data},request=httpx.Request("GET",url))
        body = {"name":"Oak","source":"telnyx"}
        with patch.dict(os.environ,env),patch.object(inventory.httpx.Client,"get",side_effect=get):
            check = self.c.post("inventory/check",headers=self.admin)
            self.assertEqual(check.json(),{"eligible":2,"available":1})
            self.assertEqual(self.c.post("inventory/check").status_code,401)
            self.assertEqual(len(self.c.request("GET","account",headers=self.admin).json()["homes"]),1)
            r = self.c.post("homes",headers=self.admin,json=body)
            self.assertEqual(r.json()["number"],self.f.other)
            self.assertEqual(self.c.post("homes",headers=self.admin,json=body).status_code,409)
        with patch.dict(os.environ,env),patch.object(inventory.httpx.Client,"get",side_effect=httpx.TimeoutException("offline")):
            self.assertEqual(self.c.post("homes",headers=self.admin,json=body).status_code,502)

    def test_connection_errors(self):
        env = dict(TELNYX_API_KEY="secret-test-value",TELNYX_MESSAGING_PROFILE_ID="test")
        with patch.dict(os.environ,env):
            for status in (401,403,404,429,503):
                response = httpx.Response(status,text="secret-test-value",request=httpx.Request("GET","https://example.org"))
                with patch.object(inventory.httpx.Client,"get",return_value=response):
                    r = self.c.post("inventory/check",headers=self.admin)
                    self.assertEqual(r.status_code,502)
                    self.assertIn("HTTP "+str(status),r.text)
                    self.assertNotIn("secret-test-value",r.text)
            with patch.dict(os.environ,TELNYX_API_KEY="Bearer secret-test-value"):
                self.assertEqual(self.c.post("inventory/check",headers=self.admin).status_code,409)

    def test_snapshot_with_existing_household(self):
        from pilot.media import Gallery
        from upgrade import snapshot
        self.c.post("homes",headers=self.admin,json=self.owner).raise_for_status()
        home = self.c.get("account",headers=self.admin).json()["homes"][1]["id"]
        folder = "households-v2/"+home
        g = Gallery(self.f.root/folder)
        g.save(b"existing photo","Sam","Existing")
        snapshot(self.f.root,self.f.token,"test-copy")
        with closing(Gallery(self.f.root/"before-test-copy"/folder).connect()) as db:
            self.assertEqual(db.execute("SELECT jpeg FROM photos").fetchone()[0],b"existing photo")
        self.assertEqual(self.f.before,self.f.rows(self.f.root/"before-2.5"))
        self.assertEqual(self.f.before,self.f.rows(self.f.root))

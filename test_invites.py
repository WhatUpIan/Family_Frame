import base64
import json
import os
import secrets
import time
import unittest
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

import test_upgrade
from test_messaging import allow_test_invitations


class Invitations(unittest.TestCase):
    def setUp(self):
        self.f = test_upgrade.InPlace()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.c = self.enterContext(TestClient(self.f.build(),base_url="https://example.org/manage/",
                                              headers={"X-Frame":"portal"}))
        self.admin = self.f.admin
        self.contact = dict(name="Pat",cell=self.f.sender,request_id=secrets.token_hex(16),method="messages")
        self.house = dict(name="Oak",number=self.f.other)
        self.send = self.enterContext(patch("pilot.messaging.httpx.post"))
        self.discover = self.enterContext(patch("pilot.inventory.discover",return_value={self.f.other}))

    def enroll(self):
        return self.c.post("homes",headers=self.admin,json=dict(self.house,invite=self.contact))

    def homes(self):
        return self.c.get("account",headers=self.admin).json()["homes"]

    def activate(self, data):
        token = data["message"].split("#invite=")[1]
        return self.c.post("activate",json=dict(invitation=token,email="person@example.org",password="secure test password"))

    def signed(self,event,payload):
        stamp = str(int(time.time()))
        body = json.dumps({"data":{"event_type":event,"payload":payload}}).encode()
        sig = self.f.key.sign(stamp.encode()+b"|"+body)
        self.c.post("https://example.org/telnyx",content=body,headers={"telnyx-timestamp":stamp,
                    "telnyx-signature-ed25519":base64.b64encode(sig).decode()}).raise_for_status()

    def test_link_and_sender(self):
        r = self.enroll().json()
        self.assertIn("https://example.org/manage/#invite=",r["message"])
        self.assertEqual(r["cell"],self.f.sender)
        self.assertEqual(self.homes()[1]["approved"],1)
        self.send.assert_not_called()
        with patch("pilot.media.fetch",return_value=b"demo"),patch("pilot.media.normalize",return_value=b"demo"):
            self.signed("message.received",{"id":"picture","from":{"phone_number":self.f.sender},
                "to":[{"phone_number":self.f.other}],"media":[{"url":"https://media.telnyx.com/demo.jpg"}]})
            for _ in range(50):
                if self.homes()[1]["photos"]:
                    break
                time.sleep(.05)
        self.assertEqual(self.homes()[1]["photos"],1)
        self.activate(r).raise_for_status()
        self.assertEqual(self.activate(r).status_code,409)
        self.assertEqual(self.c.get("account").json()["senders"],[dict(number=self.f.sender,name="Pat")])
        home = self.homes()[1]
        self.assertEqual(home["invitation"]["state"],"Active")
        self.assertEqual(self.c.post("homes/"+home["id"]+"/invite",headers=self.admin,json=self.contact).status_code,409)
        self.assertEqual(self.f.before,self.f.rows(self.f.root))

    def test_existing_pending_and_replacement(self):
        old = self.c.post("homes",headers=self.admin,json=self.house).json()["code"]
        path = "homes/"+self.homes()[1]["id"]+"/invite"
        self.assertEqual(self.c.post(path,json=self.contact).status_code,401)
        first = self.c.post(path,headers=self.admin,json=self.contact).json()
        self.assertEqual(self.c.post("login",json={"password":old}).status_code,401)
        self.assertEqual(self.c.post(path,headers=self.admin,json=self.contact).status_code,409)
        updated = dict(self.contact,request_id=secrets.token_hex(16),cell="+12025550148")
        new = self.c.post(path,headers=self.admin,json=updated).json()
        self.assertEqual(self.activate(first).status_code,409)
        with patch("pilot.accounts.time.time",return_value=time.time()+49*3600):
            self.assertEqual(self.activate(new).status_code,409)
        self.activate(new).raise_for_status()
        self.assertEqual(self.c.get("account").json()["senders"],[dict(number=updated["cell"],name="Pat")])

    def test_gate_delivery_and_optout(self):
        self.contact.update(method="telnyx")
        self.assertEqual(self.enroll().status_code,409)
        self.enterContext(patch.dict(os.environ,TELNYX_INVITES_ENABLED="true",TELNYX_API_KEY="mock",
                                     TELNYX_MESSAGING_PROFILE_ID="test"))
        self.assertEqual(self.enroll().status_code,409)
        allow_test_invitations(self)
        self.contact["consent"]=True
        self.discover.return_value=set()
        self.assertEqual(self.enroll().status_code,409)
        self.assertEqual(len(self.homes()),1)
        self.send.assert_not_called()
        self.discover.return_value={self.f.other}
        self.send.return_value=httpx.Response(200,json={"data":{"id":"sms1"}})
        result=self.enroll().json()
        self.assertEqual(result["state"],"Accepted by Telnyx")
        sent=self.send.call_args.kwargs["json"]
        self.assertEqual((sent["from"],sent["to"]),(self.f.other,self.f.sender))
        self.assertIn("Reply STOP",sent["text"])
        self.signed("message.finalized",dict(id="sms1",to=[dict(phone_number=self.f.sender,status="delivered")]))
        home=self.homes()[1]
        self.assertEqual(home["invitation"]["state"],"Delivered")
        self.signed("message.received",{"id":"optout","from":{"phone_number":self.f.sender},
                                      "to":[{"phone_number":self.f.other}],"text":"STOP"})
        self.contact["request_id"]=secrets.token_hex(16)
        r=self.c.post("homes/"+home["id"]+"/invite",headers=self.admin,json=self.contact)
        self.assertIn("opted out",r.text)
        self.send.assert_called_once()

    def test_timeout_keeps_one_household(self):
        self.enterContext(patch.dict(os.environ,TELNYX_INVITES_ENABLED="true",TELNYX_API_KEY="mock",
                                     TELNYX_MESSAGING_PROFILE_ID="test"))
        self.contact.update(method="telnyx",consent=True)
        allow_test_invitations(self)
        self.send.side_effect=httpx.TimeoutException("offline")
        self.assertEqual(self.enroll().json()["state"],"Delivery unknown")
        self.assertEqual(self.enroll().status_code,409)
        self.assertEqual(len(self.homes()),2)
        self.send.assert_called_once()

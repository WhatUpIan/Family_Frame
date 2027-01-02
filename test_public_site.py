"""Public content, early access and help requests stay separate from household data."""
import secrets
import unittest
from html.parser import HTMLParser
from unittest.mock import patch
from urllib.parse import urlsplit

from fastapi.testclient import TestClient

import test_upgrade
from test_upgrade import bearer


class Markup(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls, self.ids, self.headings = [], [], 0
    def handle_starttag(self,tag,attrs):
        if tag=="h1":
            self.headings+=1
        for key,value in attrs:
            if key in ("href","src"):self.urls.append(value)
            if key=="action" and (value!="/manage/inquiries" or dict(attrs).get("method")!="post"):
                raise AssertionError("Unexpected public form target")
            if key=="id":self.ids.append(value)


class PublicSite(unittest.TestCase):
    def setUp(self):
        self.f = test_upgrade.InPlace()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.admin = self.f.admin
        self.c = self.enterContext(TestClient(self.f.build(),base_url="https://example.org"))
        self.web = {"X-Frame":"website"}
        self.owner = bearer(self.c.post("/manage/homes",headers=self.admin,
                            json={"name":"Lake","number":self.f.other}).json()["code"])

    def one(self,**kw):
        return dict({"kind":"access","topic":"business","name":"Ana","email":"ana@example.org",
                     "message":"I’d like to try a lobby display.","consent":True,
                     "request_id":secrets.token_hex(16)},**kw)

    def test_visit_all_static_paths(self):
        pages = ("/","/personal","/business","/designer","/devices","/help","/access","/contact","/privacy","/terms","/plans","/review","/sms")
        destinations=set()
        for url in pages:
            result=self.c.get(url,headers={"Accept":"text/html","Host":"untrusted.example"})
            self.assertEqual(result.status_code,200,url)
            self.assertIn("frame-ancestors 'none'",result.headers["content-security-policy"])
            self.assertIn('rel="canonical" href="https://example.org'+url+'"',result.text)
            self.assertIn('href="https://example.org/manage/"',result.text)
            self.assertNotIn("{{",result.text)
            self.assertNotIn(self.f.number,result.text)
            self.assertNotIn(self.f.password,result.text)
            self.assertNotIn(self.f.token,result.text)
            self.assertNotIn("untrusted.example",result.text)
            if url=="/review":
                self.assertEqual(result.headers["x-robots-tag"],"noindex, nofollow")
                self.assertIn("no-store",result.headers["cache-control"])
                self.assertIn("form-action 'none'",result.headers["content-security-policy"])
            if url in ("/terms","/contact","/privacy"):
                self.assertIn('href="mailto:support@framelee.com"',result.text)
            if url=="/devices":
                self.assertNotIn("In development",result.text)
                self.assertNotIn(".apk",result.text)
                self.assertIn("Roku player required",result.text)
            parser=Markup()
            parser.feed(result.text)
            self.assertEqual(parser.headings,1,url)
            self.assertEqual(len(parser.ids),len(set(parser.ids)),url)
            destinations.update(parser.urls)
        self.assertEqual(self.c.get("/").json(),{"status":"Family Frame is online."})
        for link in destinations:
            parts=urlsplit(link)
            self.assertNotEqual(parts.scheme,"javascript")
            if parts.scheme=="mailto":
                self.assertEqual(link,"mailto:support@framelee.com")
                continue
            if parts.hostname in ("example.org",None) and parts.path:
                self.assertLess(self.c.get(parts.path).status_code,400,link)
        sitemap=self.c.get("/sitemap.xml")
        self.assertEqual(sitemap.status_code,200)
        self.assertIn("https://example.org/business",sitemap.text)
        self.assertNotIn("/manage",sitemap.text)
        self.assertNotIn("/review",sitemap.text)
        self.assertIn("Disallow: /manage/",self.c.get("/robots.txt").text)
        for route in ("/secret","/public_site.py","/web/header.html","/manage/inquiries.py"):
            self.assertEqual(self.c.get(route).status_code,404)

    def test_sms_notice_explains_separate_opt_in_without_a_send_endpoint(self):
        page = self.c.get("/sms")
        self.assertEqual(page.status_code,200)
        for value in ("Very Good Creations LLC","RECEIPTS","202-555-0100","STOP","HELP","Message frequency",
                      "Message and data rates may apply","support@framelee.com","/privacy","/terms",
                      "not required","paused"):
            self.assertIn(value,page.text)
        self.assertNotIn(self.f.number,page.text)
        self.assertNotIn("sms:",page.text)
        self.assertNotIn("<form",page.text)
        self.assertIn("SMS consent",self.c.get("/privacy").text)
        self.assertIn("RECEIPTS",self.c.get("/terms").text)
        self.assertNotIn("FRAMELEE UPDATES",page.text)
        self.assertIn("/sms",self.c.get("/help").text)
        self.assertNotIn("{{",page.text)

    def test_public_plans_are_usage_comparisons_only_and_share_the_catalog(self):
        from pilot import plans
        from unittest.mock import patch
        html = self.c.get("/plans").raise_for_status().text
        for text in ("Free", "Family Plus", "Business", "1 TV", "5 TVs", "3 TVs",
                     "50 photos", "1,000 photos", "2,500 photos", "Billing is off",
                     "invitation", "proposed", "permanent", "Personal mode", "Business mode",
                     "https://example.org/access?mode=personal", "https://example.org/access?mode=business"):
            self.assertIn(text, html, text)
        for text in ("$", "checkout", "subscribe", "<form", "/manage/plans", "Lake", self.f.other):
            self.assertNotIn(text, html)
        with patch.dict(plans.CATALOG["family_plus"], proposed_photos=1012):
            self.assertIn("1,012 photos", self.c.get("/plans").text)
        self.assertIn("paired TVs", self.c.get("/help").text)
        self.assertIn("plan changes", self.c.get("/privacy").text)
        self.assertEqual(self.c.get("/plans", headers=self.owner).text, html)

    def test_public_designer_is_local_and_separate_from_publication(self):
        result=self.c.get("/designer",headers={**self.admin,"Host":"untrusted.example"})
        self.assertEqual(result.status_code,200)
        html=result.text
        self.assertIn("connect-src 'none'",result.headers["content-security-policy"])
        self.assertIn("form-action 'none'",result.headers["content-security-policy"])
        self.assertIn('width="1920" height="1080"',html)
        self.assertIn('/manage/brand/designer.js',html)
        self.assertIn('/manage/venue.js',html)
        self.assertIn('https://example.org/access?mode=business',html)
        self.assertNotIn('<form',html)
        self.assertNotIn(self.f.password,html)
        self.assertNotIn(self.f.number,html)
        self.assertNotIn("untrusted.example",html)
        self.assertNotIn('set-cookie',result.headers)
        self.assertEqual(self.c.post("/designer",json={}).status_code,405)
        for path in ("/business","/manage/","/help"):
            self.assertIn('href="https://example.org/designer"',self.c.get(path).text)
        self.assertIn('https://example.org/designer',self.c.get("/sitemap.xml").text)
        self.assertNotIn('/manage/brand/designer.js',self.c.get('/personal').text)
        self.assertEqual(self.f.rows(self.f.root),self.f.before)

    def test_access_and_support_are_admin_only(self):
        path="/manage/inquiries"
        inquiry=self.one()
        result=self.c.post(path,headers=self.web,json=inquiry)
        self.assertEqual(result.status_code,202)
        self.assertNotIn(inquiry["email"],result.text)
        again=self.c.post(path,headers=self.web,json=inquiry)
        self.assertEqual(again.json(),result.json())
        ticket=self.one(kind="support",topic="privacy",message="<b>Help me remove a picture</b>")
        self.assertEqual(self.c.post(path,headers=self.web,json=ticket).status_code,202)
        for unauth in (self.web,self.owner,self.f.tv):
            self.assertIn(self.c.get(path,headers=unauth).status_code,(401,403))
        listing=self.c.get(path,headers=self.admin).json()
        self.assertEqual(listing["open"],2)
        self.assertEqual(len(listing["items"]),2)
        item=listing["items"][0]
        self.assertEqual(item["kind"],"support")
        self.assertEqual(item["message"],ticket["message"])
        uri=path+"/"+item["id"]
        body={"state":"reviewing","note":"Looking into the request","version":item["version"]}
        self.assertEqual(self.c.put(uri,headers=self.owner,json=body).status_code,403)
        self.assertEqual(self.c.delete(uri,headers=self.owner).status_code,403)
        self.assertEqual(self.c.put(uri,headers=self.admin,json=body).status_code,200)
        self.assertEqual(self.c.put(uri,headers=self.admin,json=body).status_code,409)
        restored=TestClient(self.f.build()).get(path,headers=self.admin).json()["items"][0]
        self.assertEqual(restored["state"],"reviewing")
        self.assertEqual(restored["note"],body["note"])
        self.assertEqual(self.c.put(uri,headers=self.admin,json=dict(body,state="closed",version=restored["version"])).status_code,200)
        self.assertEqual(self.c.get(path,headers=self.admin).json()["open"],1)
        self.assertEqual(self.c.delete(uri,headers=self.admin).status_code,200)
        self.assertEqual(self.c.delete(uri,headers=self.admin).status_code,404)
        self.assertEqual(len(self.c.get(path,headers=self.admin).json()["items"]),1)
        self.assertEqual(len(self.c.get("/manage/account",headers=self.admin).json()["homes"]),2)
        self.assertEqual(self.f.rows(self.f.root),self.f.before)

    def test_inbox_summary_detects_replies_and_state_changes_without_sending_content(self):
        path = "/manage/inquiries"
        def summary():
            return self.c.get(path+"?summary=true",headers=self.admin).raise_for_status().json()
        empty = summary()
        self.assertEqual(empty["new"],0)
        contact = self.one()
        self.c.post(path,headers=self.web,json=contact).raise_for_status()
        waiting = summary()
        self.assertNotEqual(waiting["revision"],empty["revision"])
        self.assertEqual((waiting["new"],waiting["open"]),(1,1))
        self.assertNotIn("items",waiting)
        for field in ("name","email","message"):
            self.assertNotIn(contact[field],str(waiting))
        row = self.c.get(path,headers=self.admin).json()["items"][0]
        update = dict(state="reviewing",version=row["version"],note="Working on a reply")
        self.c.put(path+"/"+row["id"],headers=self.admin,json=update).raise_for_status()
        changed = summary()
        self.assertNotEqual(changed["revision"],waiting["revision"])
        self.assertEqual(changed,summary())
        self.assertEqual((changed["new"],changed["open"]),(0,1))
        self.assertNotIn(update["note"],str(changed))

    def test_bounded_consent_required_and_rate_limited(self):
        path="/manage/inquiries"
        self.assertEqual(self.c.post(path,json=self.one()).status_code,403)
        self.assertEqual(self.c.post(path,headers=self.web,content=b"z"*13000).status_code,413)
        for changes in [dict(consent=False),dict(email="bad email"),dict(message="q"*1201),
                        dict(name="  "),dict(kind="support",topic="bad"),dict(name="Header\nInjected")]:
            bad=self.c.post(path,headers=self.web,json=self.one(**changes))
            self.assertIn(bad.status_code,(400,422))
            self.assertNotIn("ana@example.org",bad.text)
        self.assertEqual(self.c.post(path,headers=self.web,json=self.one(company_site="https://spam.invalid")).status_code,202)
        self.assertFalse(self.c.get(path,headers=self.admin).json()["items"])
        codes=[self.c.post(path,headers=self.web,json=self.one(email=f"a{n}@example.org")).status_code for n in range(18)]
        self.assertIn(202,codes)
        self.assertEqual(codes[-1],429)
        self.assertLess(len(self.c.get(path,headers=self.admin).json()["items"]),18)

    def test_validation_never_reflects_passwords_or_contact_details(self):
        secret="private-input-"+"z"*265
        result=self.c.post("/manage/login",headers={"X-Frame":"portal"},json=dict(password=secret))
        self.assertEqual(result.status_code,422)
        self.assertNotIn("private-input",result.text)

    def test_invite_from_inbox_with_no_phone_or_automatic_delivery(self):
        base="/manage/inquiries"
        inquiry=self.one(topic="personal")
        self.c.post(base,headers=self.web,json=inquiry).raise_for_status()
        entry=self.c.get(base,headers=self.admin).json()["items"][0]
        ref=dict(id=entry["id"],version=entry["version"])
        link=dict(name="Ana",method="link",request_id=secrets.token_hex(16))
        body=dict(name="Ana’s family",mode="personal",number="+12025550133",invite=link,inquiry=ref)
        create=lambda payload:self.c.post("/manage/homes",headers=self.admin,json=payload)
        with patch("pilot.messaging.httpx.post") as send:
            stale=create(dict(body,inquiry=dict(ref,version="a"*24)))
            self.assertEqual(stale.status_code,409)
            self.assertEqual(len(self.c.get("/manage/account",headers=self.admin).json()["homes"]),2)
            data=create(body).raise_for_status().json()
            self.assertIsNone(data["cell"])
            invite=data["message"].split("#invite=")[-1]
            self.assertEqual(len(invite),43)
            self.assertEqual(create(dict(body,number="+12025550134",invite=dict(
                link,request_id=secrets.token_hex(16)))).status_code,409)
            joined=self.c.get(base,headers=self.admin)
            self.assertNotIn(invite,joined.text)
            item=joined.json()["items"][0]
            self.assertEqual(item["state"],"invited")
            self.assertEqual(joined.json()["open"],0)
            self.assertFalse(item["active"])
            self.assertEqual(len(self.c.get("/manage/account",headers=self.admin).json()["homes"]),3)
            with TestClient(self.f.build(),base_url="https://example.org",headers={"X-Frame":"portal"}) as member:
                signup=dict(invitation=invite,email=inquiry["email"],password=secrets.token_urlsafe(24))
                member.post("/manage/activate",json=signup).raise_for_status()
                self.assertEqual(member.get("/manage/account").json()["senders"],[])
                self.assertEqual(member.post("/manage/activate",json=signup).status_code,409)
            self.assertTrue(self.c.get(base,headers=self.admin).json()["items"][0]["active"])
            send.assert_not_called()
        self.assertEqual(self.f.rows(self.f.root),self.f.before)

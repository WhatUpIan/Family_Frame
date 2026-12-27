import io
import json
import unittest
from contextlib import closing
from zipfile import ZipFile
from xml.etree import ElementTree
from PIL import Image
from fastapi.testclient import TestClient
from pilot import slides
import test_upgrade


def jpeg(w,h,color):
    out=io.BytesIO()
    Image.new("RGB",(w,h),color).save(out,"JPEG")
    return out.getvalue()


class Slides(unittest.TestCase):
    def setUp(self):
        self.fixture = test_upgrade.InPlace()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.tv = self.fixture.tv
        self.c = self.enterContext(TestClient(self.fixture.build()))

    def test_original_download_rollback(self):
        self.assertEqual(self.c.get("/roku").status_code,401)
        for path, version in [("/roku","2"),("/roku?classic=true","1"),("/roku","2")]:
            r=self.c.get(path, auth=("family",self.fixture.password))
            self.assertEqual(r.status_code,200)
            with ZipFile(io.BytesIO(r.content)) as z:
                self.assertIsNone(z.testzip())
                self.assertIn("major_version="+version,z.read("manifest").decode())
                if version=="2":
                    self.assertIn("minor_version=5",z.read("manifest").decode())
                    self.assertIn("screensaver_title=Family Frame",z.read("manifest").decode())
                    source = z.read("source/main.brs").decode()
                    self.assertIn("sub RunScreenSaver()",source)
                    self.assertIn("sub Main()",source)
                    self.assertIn("2.5.zip",r.headers["Content-Disposition"])
                for n in z.namelist():
                    if n.endswith(".xml"):
                        ElementTree.fromstring(z.read(n))
                self.assertEqual(json.loads(z.read("config.json"))["token"], self.fixture.token)
        self.assertEqual(self.fixture.rows(self.fixture.root),self.fixture.before)

    def test_full_panel_frames(self):
        portrait = Image.new("RGB", (90,160), "red")
        for frame in slides.FRAMES[1:]:
            for layout, count in (("fit",1), ("fill",1), ("pair",2)):
                with self.subTest(frame=frame,layout=layout):
                    view = slides.compose([portrait]*count,layout,frame,"black")
                    edge = view.getpixel((0,0))
                    self.assertNotEqual(edge,(8,9,8))
                    for xy in [(0,540),(1919,540),(960,0),(960,1079),(1919,1079)]:
                        self.assertEqual(view.getpixel(xy),edge)
                    self.assertEqual(view.getpixel((64,540)) == (255,0,0),layout=="fill")
                    self.assertEqual(view.getpixel((960,540)) == (255,0,0),count==1)

    def test_pairing_and_read_only_rendering(self):
        for w,h,color in [(80,120,"red"),(100,150,"blue"),(200,120,"orange"),(80,130,"green")]:
            self.fixture.g.save(jpeg(w,h,color),color,"Photo")
        before=self.fixture.rows(self.fixture.root)
        self.assertEqual(self.c.get("/slides").status_code,401)
        plain=self.c.get("/slides",headers=self.tv).json()["photos"]
        paired=self.c.get("/slides?pair=true",headers=self.tv).json()["photos"]
        self.assertEqual(sorted(p["id"] for p in plain),sorted(k for p in paired for k in p["id"].split(".")))
        self.assertEqual(paired[0]["id"],plain[0]["id"]+"."+plain[2]["id"])
        self.assertEqual(paired[2]["sender"],"red")
        path="/slide/"+paired[0]["id"]+"?layout=pair"
        self.assertEqual(self.c.get(path).status_code,401)
        for idx,frame in enumerate(slides.FRAMES):
            url=path+"&frame="+frame+"&bg="+slides.BACKGROUNDS[idx%3]
            r=self.c.get(url,headers=self.tv)
            self.assertEqual(r.status_code,200)
            im=Image.open(io.BytesIO(r.content))
            self.assertEqual(im.size,slides.SIZE)
            self.assertGreater(im.getpixel((600,550))[1],100)
            self.assertGreater(im.getpixel((1300,550))[2],200)
        single="/slide/"+plain[0]["id"]
        for layout in ("smart","fill","fit"):
            r=self.c.get(single+"?bg=black&layout="+layout,headers=self.tv)
            self.assertEqual(r.status_code,200)
            self.assertEqual(Image.open(io.BytesIO(r.content)).getpixel((15,15))[1]>90,layout=="fill")
        self.assertEqual(self.c.get(single+"?frame=bad",headers=self.tv).status_code,400)
        self.assertEqual(self.fixture.rows(self.fixture.root),before)
        c=self.c
        owner=test_upgrade.bearer(c.post("/manage/homes",headers=self.fixture.admin,
                                     json=dict(name="Neighbors",number=self.fixture.other)).json()["code"])
        self.assertEqual(c.get("/manage"+path,headers=owner).status_code,404)
        self.assertEqual(c.get("/manage/slides",headers=owner).json()["photos"],[])
        with closing(self.fixture.g.connect()) as db, db:
            db.execute("DELETE FROM photos WHERE id=?",(plain[2]["id"],))
        self.assertEqual(self.c.get(path+"&frame=none&bg=blur",headers=self.tv).status_code,404)

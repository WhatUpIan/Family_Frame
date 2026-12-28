"""Personal photo management with disposable upgraded and newly enrolled frames."""
import asyncio
import io
import json
import os
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import patch
from zipfile import ZipFile

from fastapi.testclient import TestClient
from PIL import Image

import test_upgrade
from test_slides import jpeg
from test_upgrade import bearer


class Library(unittest.TestCase):
    def setUp(self):
        self.f = test_upgrade.InPlace()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.client = TestClient(self.f.build())
        self.addCleanup(self.client.close)
        self.admin = self.f.admin
        self.owner = bearer(self.request("/homes", "POST", self.admin, json={
            "name": "Cousins", "number": self.f.other,
        }).json()["code"])

    def request(self, path, method="GET", who=None, status=200, **kwargs):
        result = self.client.request(method, "/manage" + path, headers=who or self.owner, **kwargs)
        self.assertEqual(result.status_code, status, (method, path, result.status_code))
        return result

    def upload(self, data=None, who=None):
        if data is None:
            data = jpeg(80, 50, "blue")
        return self.request("/library/upload", "POST", who, content=data).json()["id"]

    def paired_tv(self):
        pair = self.request("/pair/start", "POST").json()
        self.request("/pair/approve", "POST", json=dict(code=pair["code"], name="Family room"))
        token = self.request("/pair/poll", "POST", bearer(pair["secret"])).json()["token"]
        return bearer(token)

    def edit(self, key, status=200, **values):
        return self.request("/library/photos/"+key, "PATCH", status=status, json=values).json()

    def album(self, name, photos, status=200, who=None):
        return self.request("/library/albums", "POST", who, status,
                            json={"name":name, "photos":photos}).json()

    def choose(self, selection, status=200, who=None):
        return self.request("/library/selection", "PUT", who, status, json={"selection":selection}).json()

    def play(self, tv):
        return [p["id"] for p in self.request("/slides", who=tv).json()["photos"]]

    def export_url(self, who=None):
        context = self.request("/library",who=who).json()["context"]
        return "/library/export?context="+context

    def test_zip_order_originals_and_optional_captions_are_private(self):
        a = self.upload(jpeg(80,50,"blue"))
        b = self.upload(jpeg(60,90,"yellow"))
        c = self.upload(jpeg(100,50,"green"))
        first = self.request("/library/photos/"+a+"/download").content
        second = self.request("/library/photos/"+b+"/download").content
        label = '../"Storm" <family> · 雪 🌤️\x00still text'
        self.edit(a, turns=1, caption=label, favorite=True)
        path = self.export_url()
        body = {"photos":[b,a]}
        result = self.request(path,"POST",json=body)
        self.assertEqual(result.headers["content-type"],"application/zip")
        self.assertEqual(result.headers["content-disposition"],'attachment; filename="Framelee-photos.zip"')
        self.assertEqual(result.headers["cache-control"],"private, no-store")
        self.assertEqual(int(result.headers["content-length"]),len(result.content))
        with ZipFile(io.BytesIO(result.content)) as archive:
            self.assertIsNone(archive.testzip())
            self.assertEqual(archive.namelist(),["001.jpg","002.jpg"])
            self.assertEqual(archive.read("001.jpg"),second)
            self.assertEqual(archive.read("002.jpg"),first)
        self.assertNotIn(label.encode(),result.content)
        data = self.request(path,"POST",json=dict(body,captions=True)).content
        with ZipFile(io.BytesIO(data)) as archive:
            self.assertEqual(archive.namelist(),["001.jpg","002.jpg","captions.json"])
            self.assertEqual(json.loads(archive.read("captions.json")),{"001.jpg":"","002.jpg":label})
        for private in (a,b,c,"Family upload","Cousins",self.f.other):
            self.assertNotIn(private.encode(),data)
        self.assertNotEqual(first,self.request("/image/"+a).content)

    def test_zip_requires_active_personal_household_and_valid_complete_selection(self):
        a, b = self.upload(), self.upload()
        foreign = self.f.before[0][0][0]
        path = self.export_url()
        body = {"photos":[a,b]}
        self.request(path,"POST",self.paired_tv(),status=403,json=body)
        self.assertEqual(self.client.post("/manage"+path,json=body).status_code,401)
        self.request("/library/export","POST",status=422,json=body)
        self.request(self.export_url(self.admin),"POST",status=409,json=body)
        self.request(path,"POST",status=404,json={"photos":[a,foreign]})
        self.request(path,"POST",status=400,json={"photos":[a,a]})
        for invalid in ({"photos":[]},{"photos":["../../test"]},{"photos":[f"{i:048x}" for i in range(101)]},
                        dict(body,captions="yes"),dict(body,filename="../../private")):
            self.request(path,"POST",status=422,json=invalid)
        self.request("/image/"+b,"DELETE")
        denied = self.request(path,"POST",status=404,json=body)
        self.assertNotEqual(denied.headers["content-type"],"application/zip")
        self.request("/mode","PUT",json={"mode":"business"})
        self.request(path,"POST",status=409,json={"photos":[a]})
        self.request("/mode","PUT",json={"mode":"personal"})
        self.request(path,"POST",status=409,json={"photos":[a]})
        self.request(self.export_url(),"POST",json={"photos":[a]})

    def test_zip_checks_total_size_before_opening_the_archive_and_supports_100_photos(self):
        photos = [f"{i:048x}" for i in range(100)]
        raw = jpeg(40,60,"purple")
        with closing(self.f.g.connect()) as db,db:
            db.executemany("INSERT INTO photos VALUES(?,?,?,?)",
                           ((key,"Synthetic","Test",raw) for key in photos))
        path = self.export_url(self.admin)
        body = {"photos":photos}
        with patch("pilot.library.MAX_EXPORT_BYTES",len(raw)*99), patch("pilot.library.ZipFile") as writer:
            result = self.request(path,"POST",self.admin,status=413,json=body)
            self.assertIn("fewer",result.json()["detail"])
            writer.assert_not_called()
        # The payload fits by itself but not once we include the archive headers.
        with patch("pilot.library.MAX_EXPORT_BYTES",len(raw)*100+1):
            self.request(path,"POST",self.admin,status=413,json=body)
        result = self.request(path,"POST",self.admin,json=body)
        with ZipFile(io.BytesIO(result.content)) as archive:
            self.assertEqual(archive.namelist(),[f"{n:03}.jpg" for n in range(1,101)])
            self.assertIsNone(archive.testzip())

    def test_zip_only_one_delivery_at_once_and_no_database_lock_during_download(self):
        source = io.BytesIO()
        Image.effect_noise((1280,900),100).convert("RGB").save(source,"JPEG",quality=95)
        key = self.upload(source.getvalue())
        path, body = self.export_url(), {"photos":[key]}
        began, resume = threading.Event(), threading.Event()
        chunks = []
        async def slow(scope,receive,send):
            async def forward(message):
                if message["type"]=="http.response.body" and message.get("body"):
                    chunks.append(len(message["body"]))
                    if not began.is_set():
                        began.set()
                        await asyncio.to_thread(resume.wait,10)
                await send(message)
            await self.client.app(scope,receive,forward)
        client = TestClient(slow)
        self.addCleanup(client.close)
        with ThreadPoolExecutor(1) as workers:
            current = workers.submit(client.post,"/manage"+path,headers=self.owner,json=body)
            try:
                self.assertTrue(began.wait(10))
                self.request(path,"POST",status=429,json=body)
                self.edit(key, caption="Saved while downloading")
            finally:
                resume.set()
            current.result(timeout=10).raise_for_status()
        self.assertGreater(len(chunks),1)
        self.assertLessEqual(max(chunks),256*1024)
        self.request(path,"POST",json=body)

    def test_zip_slot_released_on_disconnect(self):
        path, body = self.export_url(), {"photos":[self.upload()]}
        interrupted = threading.Event()
        async def broken(scope,receive,send):
            async def forward(message):
                if message["type"]=="http.response.body" and message.get("body"):
                    interrupted.set()
                    raise ConnectionResetError("Simulated disconnect")
                await send(message)
            await self.client.app(scope,receive,forward)
        client = TestClient(broken,raise_server_exceptions=False)
        self.addCleanup(client.close)
        client.post("/manage"+path,headers=self.owner,json=body)
        self.assertTrue(interrupted.is_set())
        self.request(path,"POST",json=body)

    def test_upload_normalizes_orientation_size_and_metadata(self):
        exif = Image.Exif()
        exif[274] = 6
        exif[315] = "private attribution"
        source = io.BytesIO()
        Image.new("RGB", (2400, 1200), "red").save(source, "JPEG", exif=exif)
        key = self.upload(source.getvalue())
        self.assertRegex(key, "^[0-9a-f]{48}$")
        photo, = self.request("/feed").json()["photos"]
        self.assertEqual(photo["id"], key)
        self.assertTrue(photo["sender"])
        self.assertEqual(photo["caption"], "")
        with Image.open(io.BytesIO(self.request("/image/" + key).content)) as image:
            self.assertEqual((image.format, image.size), ("JPEG", (540, 1080)))
            self.assertFalse(image.getexif())
        for fmt in ("PNG", "WEBP"):
            source = io.BytesIO()
            Image.new("RGB", (60, 90), "green").save(source, fmt)
            key = self.upload(source.getvalue())
            with Image.open(io.BytesIO(self.request("/image/" + key).content)) as image:
                self.assertEqual((image.format, image.size), ("JPEG", (60, 90)))
        self.assertEqual(self.f.rows(self.f.root), self.f.before)

    def test_failed_uploads_leave_existing_photos_alone(self):
        key = self.upload()
        for data in (b"", b"unreadable", jpeg(160, 90, "red")[:100], b"<svg/>"):
            self.request("/library/upload", "POST", status=400, content=data)
        self.request("/library/upload", "POST", status=413, content=b"x" * (10 * 1024**2 + 1))
        self.assertEqual([p["id"] for p in self.request("/feed").json()["photos"]], [key])

    def test_upload_limits_count_removed_and_reserve_snapshot_space(self):
        with patch.dict(os.environ, FRAME_PERSONAL_UPLOAD_MB="1"):
            # A high-frequency image occupies over half of this test quota.
            source = io.BytesIO()
            Image.effect_noise((1280, 900), 100).convert("RGB").save(source, "JPEG", quality=95)
            key = self.upload(source.getvalue())
            self.request("/image/"+key, "DELETE")
            info = self.request("/library").json()
            self.assertGreater(info.get("used", 0), 512 * 1024)
            self.assertEqual(info["limit"], 1024**2)
            self.request("/library/upload", "POST", status=507, content=source.getvalue())
            self.request("/restore/"+key, "POST")
            self.request("/image/"+key)
        with patch("pilot.capacity.shutil.disk_usage", return_value=SimpleNamespace(free=64*1024**2+100)):
            self.request("/library/upload", "POST", status=507, content=jpeg(160, 90, "blue"))
        self.assertEqual([p["id"] for p in self.request("/feed").json()["photos"]], [key])

    def test_upload_rejects_stale_household_or_mode_even_during_conversion(self):
        from pilot import media
        context = self.request("/library").json().get("context")
        self.assertTrue(context)
        path = "/library/upload?context=" + context
        data = jpeg(120, 90, "blue")
        self.request(path, "POST", self.admin, status=409, content=data)
        normalize = media.normalize
        def switch_mode(raw):
            self.request("/mode", "PUT", json={"mode":"business"})
            return normalize(raw)
        with patch("pilot.media.normalize", side_effect=switch_mode):
            stale = self.request(path, "POST", status=409, content=data)
        # The portal uses this detail to clear a view from an earlier mode.
        self.assertEqual(stale.json()["detail"], "Gallery mode changed. Refresh to continue.")
        self.request("/library", status=409)
        self.request("/library/upload", "POST", status=409, content=b"")
        self.request("/mode", "PUT", json={"mode":"personal"})
        self.request(path, "POST", status=409, content=data)
        self.assertEqual(self.request("/feed").json()["photos"], [])
        self.assertEqual(self.f.rows(self.f.root), self.f.before)

    def test_empty_selection_preserves_tv_feed_even_after_a_restart(self):
        before = self.f.before[0]
        info = self.request("/library", who=self.admin).json()
        self.assertEqual(info["selection"], "")
        self.assertEqual(info["albums"], [])
        from pilot import library
        with closing(self.f.g.connect()) as db:
            library.setup(db)
            self.assertEqual(library.personal_rows(db, False),
                             [p[:3] for p in reversed(before)])
            self.assertTrue(library.allowed(db, before[0][0], None))
            self.assertFalse(library.allowed(db, before[0][0], "favorites"))
            self.assertFalse(library.allowed(db, before[0][0], "missing-album"))
            self.assertEqual(library.personal_rows(db, True, selection="missing-album"), [])
            self.assertEqual(library.image(db, before[0][0]), before[0][3])
        self.assertEqual(self.f.rows(self.f.root), self.f.before)

    def test_rotations_change_tv_cache_keys_but_keep_original_download(self):
        tv = self.paired_tv()
        first = self.upload(jpeg(60, 80, "blue"))
        source = io.BytesIO()
        picture = Image.new("RGB", (160, 90), "blue")
        picture.paste("red", (0, 0, 80, 90))
        picture.save(source, "PNG")
        key = self.upload(source.getvalue())
        original = self.request("/image/"+key).content
        self.request("/slide/"+key, who=tv)
        self.assertEqual(len(self.request("/slides?pair=true", who=tv).json()["photos"]), 2)
        result = self.edit(key, turns=1)
        view = result["view"]
        self.assertNotEqual(view, key)
        for path in ("/image/", "/slide/"):
            self.request(path+key, who=tv, status=404)
        for data in (self.request("/image/"+key).content, self.request("/image/"+view, who=tv).content):
            with Image.open(io.BytesIO(data)) as image:
                self.assertEqual(image.size, (90, 160))
                self.assertGreater(image.getpixel((45, 25))[0], 230)  # left side is now on top
        pair, = self.request("/slides?pair=true", who=tv).json()["photos"]
        self.assertEqual(pair["id"], view+"."+first)
        self.request("/slide/"+pair["id"]+"?layout=pair", who=tv)
        download = self.request("/library/photos/"+key+"/download")
        self.assertIn("attachment", download.headers["content-disposition"])
        self.assertEqual(download.content, original)
        for n in (2, 3, 0):
            result = self.edit(key, turns=n, version=view)
            self.request("/image/"+view, who=tv, status=404)
            view = result["view"]
        self.assertEqual(self.request("/image/"+key).content, original)
        self.assertEqual(self.request("/image/"+view, who=tv).content, original)

    def test_caption_cleaning_favorites_and_stale_edit_protection(self):
        tv = self.paired_tv()
        key = self.upload()
        result = self.edit(key, caption="   Family\n   picnic!   ", favorite=True)
        self.assertTrue(result["favorite"])
        self.assertEqual(result["caption"], "Family picnic!")
        self.assertNotEqual(result["view"], key)
        photo, = self.request("/feed").json()["photos"]
        self.assertEqual((photo["id"], photo["caption"]), (key, "Family picnic!"))
        self.edit(key, caption="Old draft", version=key, status=409)
        for invalid in ({"caption":"x"*101}, {"turns":4}, {"turns":-1}, {"favorite":"false"},
                        {"sender":"Imposter"}, {"caption":None}, {}):
            self.edit(key, status=422, **invalid)
        with TestClient(self.f.build()) as restarted:
            photo, = restarted.get("/manage/feed", headers=tv).json()["photos"]
            self.assertEqual((photo["id"], photo["caption"]), (result["view"], "Family picnic!"))
            meta, = restarted.get("/manage/library", headers=self.owner).json()["edits"]
            self.assertTrue(meta["favorite"])
            self.assertEqual(meta["id"], key)
        self.assertEqual(self.edit(key, favorite=False)["view"], result["view"])
        self.assertEqual(self.edit(key, caption="")["caption"], "")

    def test_only_household_can_upload_edit_and_download_active_personal_photos(self):
        tv = self.paired_tv()
        key = self.upload()
        edit = "/library/photos/"+key
        for path, method, kwargs in (
            ("/library", "GET", {}), ("/library/upload", "POST", dict(content=jpeg(20,30,"red"))),
            (edit, "PATCH", dict(json={"turns":1})), (edit+"/download", "GET", {}),
        ):
            self.request(path, method, tv, status=403, **kwargs)
            self.assertEqual(self.client.request(method, "/manage"+path, **kwargs).status_code, 401)
        self.request(edit+"/download", who=self.admin, status=404)
        self.request(edit, "PATCH", self.admin, status=404, json={"favorite":True})
        self.request("/mode", "PUT", json={"mode":"business"})
        self.request(edit+"/download", status=409)
        self.edit(key, caption="Guest", status=409)
        self.request("/mode", "PUT", json={"mode":"personal"})
        self.request("/image/"+key, "DELETE")
        self.request(edit+"/download", status=404)
        self.edit(key, turns=1, status=404)

    def test_album_picker_gets_small_current_photos_only(self):
        key = self.upload(jpeg(1600, 800, "gold"))
        path = "/library/photos/"+key+"/thumbnail"
        self.edit(key, turns=1)
        with Image.open(io.BytesIO(self.request(path).content)) as image:
            self.assertEqual((image.format, image.size), ("JPEG", (160, 320)))
        self.request(path, who=self.paired_tv(), status=403)
        self.request(path, who=self.admin, status=404)
        self.request("/mode", "PUT", json={"mode":"business"})
        self.request(path, status=409)
        self.request("/mode", "PUT", json={"mode":"personal"})
        self.request("/image/"+key, "DELETE")
        self.request(path, status=404)

    def test_marking_favorites_in_bulk_is_atomic_and_preserves_existing_edits(self):
        tv = self.paired_tv()
        a, b, c = [self.upload() for _ in range(3)]
        view = self.edit(a, caption="Alpine lake", turns=1)["view"]
        album = self.album("Trail", [b,a,c])
        self.choose("favorites")
        path = "/library/favorites"
        mark = {"photos":[a,b], "favorite":True}
        self.assertEqual(self.request(path, "PUT", json=mark).json(),mark)
        self.request(path, "PUT", json=mark)
        self.assertEqual(self.play(tv), [b,view])
        details = self.request("/library").json()
        meta = {edit["id"]:edit for edit in details["edits"]}
        self.assertEqual((meta[a]["turns"],meta[a]["view"]),(1,view))
        self.assertEqual(details["albums"],[album])
        self.request("/image/"+c, "DELETE")
        for ids in ([a,c], [a,self.f.before[0][0][0]]):
            self.request(path, "PUT", status=404, json={"photos":ids, "favorite":False})
        self.assertEqual(self.play(tv), [b,view])
        self.request(path, "PUT", json=dict(mark,favorite=False))
        self.assertEqual(self.play(tv), [])
        self.request("/image/"+view, who=tv, status=404)
        self.choose(album["id"])
        self.assertEqual(self.play(tv), [b,view])

    def test_bulk_favorite_permissions_limits_and_context(self):
        tv = self.paired_tv()
        photo = self.upload()
        path = "/library/favorites"
        body = {"photos":[photo], "favorite":True}
        context = self.request("/library").json()["context"]
        self.request(path, "PUT", tv, status=403, json=body)
        self.assertEqual(self.client.put("/manage"+path,json=body).status_code,401)
        self.request(path, "PUT", self.admin, status=404, json=body)
        for invalid in ({"photos":[]}, {"photos":["unknown"]}, {"favorite":"false"}, {"caption":"change"},
                        {"photos":[f"{i:048x}" for i in range(101)]}):
            self.request(path, "PUT", status=422, json=dict(body, **invalid))
        self.request(path, "PUT", status=400, json=dict(body,photos=[photo,photo]))
        self.request("/mode", "PUT", json={"mode":"business"})
        self.request(path, "PUT", status=409, json=body)
        self.request("/mode", "PUT", json={"mode":"personal"})
        self.request(path+"?context="+context, "PUT", status=409, json=body)
        self.assertEqual(self.request("/library").json()["edits"], [])

    def test_album_order_and_current_membership_guard_both_legacy_routes_and_cache(self):
        tv = self.paired_tv()
        a, b, c = [self.upload() for _ in range(3)]
        self.assertEqual(self.play(tv), [c,b,a])
        album = self.album("  Summer   trip  ", [a,c])
        self.assertEqual(album["name"], "Summer trip")
        self.choose(album["id"])
        self.assertEqual(self.play(tv), [a,c])
        self.assertEqual([p["id"] for p in self.request("/feed", who=tv).json()["photos"]], [a,c])
        self.request("/image/"+b, who=tv, status=404)
        self.request("/image/"+b)
        self.request("/slide/"+a, who=tv)  # warm the cache
        route = "/library/albums/"+album["id"]
        update = {"name":"Vacation", "version":album["version"], "photos":[c,b]}
        saved = self.request(route, "PUT", json=update).json()
        self.assertEqual(self.play(tv), [c,b])
        self.request(route, "PUT", status=409, json=update)
        for path in ("/slide/", "/image/"):
            self.request(path+a, who=tv, status=404)
        self.request("/slide/"+b, who=tv)
        self.request(route+"?version="+saved["version"], "DELETE")
        self.assertEqual(self.play(tv), [])
        self.request("/slide/"+b, who=tv, status=404)
        self.choose(album["id"], status=404)
        with TestClient(self.f.build()) as restarted:
            self.assertEqual(restarted.get("/manage/feed", headers=tv).json()["photos"], [])
        self.choose("")
        self.assertEqual(self.play(tv), [c,b,a])

    def test_removed_photo_keeps_edits_and_album_slot_across_other_changes(self):
        tv = self.paired_tv()
        a, b, c = [self.upload() for _ in range(3)]
        original = self.request("/image/"+b).content
        view = self.edit(b, favorite=True, turns=3, caption="Winter")["view"]
        album = self.album("Winter", [a,b,c])
        self.choose(album["id"])
        self.assertEqual(self.play(tv), [a,view,c])
        self.request("/slide/"+view, who=tv)
        self.request("/image/"+b, "DELETE")
        self.assertEqual(self.play(tv), [a,c])
        self.request("/slide/"+view, who=tv, status=404)
        self.request("/library/photos/"+b+"/download", status=404)
        info = self.request("/library").json()
        self.assertEqual(info["edits"], [])
        current, = info["albums"]
        self.assertEqual((current["photos"], current["removed"]), ([a,c],1))
        self.request("/library/albums/"+album["id"], "PUT", json={
            "name":"Snow", "version":current["version"], "photos":[c,a]})
        self.request("/restore/"+b, "POST")
        self.assertEqual(self.play(tv), [c,view,a])
        self.assertEqual(self.request("/library/photos/"+b+"/download").content, original)
        self.assertEqual(self.request("/feed").json()["photos"][0]["caption"], "Winter")
        self.choose("favorites")
        self.assertEqual(self.play(tv), [view])
        self.edit(b, favorite=False)
        self.assertEqual(self.play(tv), [])
        self.request("/image/"+view, who=tv, status=404)

    def test_album_validation_and_permissions(self):
        tv = self.paired_tv()
        key = self.upload()
        foreign = self.f.before[0][0][0]
        self.album("Invalid", [key,key], status=400)
        self.album("Hidden", [foreign], status=404)
        self.album("Huge", [f"{i:048x}" for i in range(101)], status=422)
        for name in (" ", "Favorites", "ALL photos"):
            self.album(name, [key], status=400)
        album = self.album("Mornings", [])
        self.album(" mornings ", [key], status=409)
        self.choose(album["id"])
        self.assertEqual(self.play(tv), [])
        self.request("/image/"+key, who=tv, status=404)
        self.choose(album["id"], who=self.admin, status=404)
        self.choose("", who=tv, status=403)
        self.album("No", [key], who=tv, status=403)
        self.request("/library/albums/"+album["id"], "DELETE", tv, status=403)
        self.request("/library/albums/"+album["id"], "DELETE", self.admin, status=404)
        self.request("/mode", "PUT", json={"mode":"business"})
        self.album("Hidden", [key], status=409)
        self.choose("", status=409)
        self.request("/library/albums/"+album["id"], "DELETE", status=409)
        self.request("/mode", "PUT", json={"mode":"personal"})
        self.assertEqual(self.request("/library").json()["albums"], [album])

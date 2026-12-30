"""Read-only TV views. Never store a cropped or decorated copy in the gallery."""
import io
import json
import re
import threading
from collections import OrderedDict
from contextlib import closing
from functools import lru_cache
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from fastapi import HTTPException, Response
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps

if __package__:
    from . import business, library, displays, sharing
else:
    import business, library, displays, sharing

SIZE = (1920, 1080)
FRAMES = ("none", "white", "oak", "walnut", "gold", "instant", "holiday")
LAYOUTS = ("smart", "fit", "fill", "pair")
BACKGROUNDS = ("blur", "linen", "black")
VERSION = "2.5"
_lock = threading.Lock()
_cache = OrderedDict()
BLACK_KEY = "0"*48


def package(config, original=False):
    out = io.BytesIO()
    folder = Path(__file__).parent / "roku"
    with ZipFile(out, "w", ZIP_DEFLATED) as archive:
        for path in sorted(folder.rglob("*")):
            if path.name == "manifest":
                manifest = path.read_text()
                if original:
                    manifest = manifest.replace("title=Family Frame Pilot", "title=Family Frame")
                archive.writestr("manifest", manifest)
            elif path.suffix in (".brs", ".xml", ".png"):
                archive.write(path, path.relative_to(folder).as_posix())
        archive.writestr("config.json", json.dumps(config))
    return out.getvalue()


@lru_cache(maxsize=1024)
def portrait(header, turned=False):
    try:
        with Image.open(io.BytesIO(header), formats=["JPEG"]) as image:
            return image.width > image.height if turned else image.height > image.width
    except (ValueError, OSError):
        return False


def check_mode(db, expected_mode):
    if expected_mode and ("business" if business.enabled(db) else "personal") != expected_mode:
        raise HTTPException(409, "Frame mode changed. Open a fresh preview.")


def listing(gallery, pair, full_personal=False, screen=None, expected_mode=None, store=False):
    # Normalized JPEG headers fit in the prefix. Avoid loading full photos on polls.
    col = ",substr(jpeg,1,2048)" if pair else ""
    with closing(gallery.connect()) as db:
        db.execute("BEGIN")
        check_mode(db,expected_mode)
        blanked, selection = displays.policy(db,screen)
        if blanked:
            # Existing players expect an image and can disconnect on a 401/403.
            # An empty list would put the household's photo number on the TV.
            return {"blanked":True, "photos":[dict(id=BLACK_KEY,sender="",caption="")]}
        table = business.library(db)
        if table == "photos":
            rows = library.personal_rows(db, pair, full_personal, selection, store)
        else:
            where, args = business.guest_filter()
            if store:
                where += " AND id IN ("+sharing.ELIGIBLE+")"
                args = (*args,sharing.TERMS)
            rows = db.execute(f"SELECT id,sender,caption{col} FROM {table} WHERE {where} ORDER BY rowid DESC LIMIT 100", args).fetchall()
            revision, frequency = db.execute("SELECT revision,frequency FROM display_settings").fetchone()
            promos = [dict(id=k, sender="Promotion", caption="") for k in business.active_promotions(db)
                      if not store or sharing.allows(db,k)]
    slides, pending = [], None
    for row in rows:
        photo, sender, caption = row[:3]
        if store and table=="photos":
            sender = "Family"
        tall = pair and portrait(row[3], len(row)>4 and bool(row[4] % 2))
        if tall and pending is not None:
            pending["id"] += "." + photo
            if table == "photos":
                pending["sender"] += "  /  " + sender
            pending["caption"] = "   •   ".join(filter(None, [pending["caption"], caption]))
            pending = None
        else:
            item = dict(id=photo, sender=sender, caption=caption)
            slides.append(item)
            if tall:
                pending = item
    if table == "business_photos":
        # Roku caches local files by ID. A new watermark must change the ID too.
        for item in slides:
            item["id"] = "b" + revision + "_" + item["id"]
        if promos:
            mixed = []
            for index, item in enumerate(slides, 1):
                mixed.append(item)
                if index % frequency == 0:
                    mixed.append(promos[(index // frequency - 1) % len(promos)])
            mixed.extend(promos[len(slides) // frequency:])
            slides = mixed
    return {"photos": slides}


def backdrop(img, mode):
    if mode != "blur":
        return Image.new("RGB", SIZE, "#e7dfcf" if mode == "linen" else "#080908")
    small = ImageOps.fit(img, (128, 72), method=Image.Resampling.BILINEAR)
    small = small.filter(ImageFilter.GaussianBlur(5))
    return ImageEnhance.Brightness(small).enhance(.60).resize(SIZE, Image.Resampling.BILINEAR)


def compose(images, layout, frame, background):
    # One frame at the panel boundary, independent of photo aspect ratio.
    canvas = backdrop(images[0], background)
    draw = ImageDraw.Draw(canvas)
    w, h = SIZE
    def box(n):
        return n, n, w-n-1, h-n-1

    pad = 0
    extra = 54 if frame == "instant" else 0
    if frame != "none":
        pad = 24 if frame in ("white", "instant") else 33
        draw.rectangle(box(0), outline="#fffaf1", width=pad)
        if extra:
            draw.rectangle((0,h-pad-extra,w-1,h-pad), fill="#fffaf1")
        draw.rectangle((pad-1,pad-1,w-pad,h-pad-extra), outline="#b5aea2")
    if pad == 33:
        rail = 17
        palette = {
            "oak": ("#714528","#e1b589","#ae7141","#bd8650","#734628"),
            "walnut": ("#211411","#976343","#4a2e23","#603c2c","#321b12"),
            "gold": ("#775024","#ffebac","#c69744","#edc877","#775127"),
            "holiday": ("#1b372d","#dfb56f","#245140","#295a43","#b48a4a"),
        }[frame]
        for n in range(rail):
            tone = 0 if n==0 else 1 if n in (1,2,13) else 4 if n>=14 else 2+n%2
            draw.rectangle(box(n), outline=palette[tone])
        if frame=="holiday":
            for sx in (8,w-9):
                for sy in (8,h-9):
                    draw.ellipse((sx-5,sy-5,sx+5,sy+5),fill="#d65742")

    pair = len(images) == 2
    max_w = w//2 - pad - 12 if pair else w - 2*pad
    max_h = h - 2*pad - extra
    for index, image in enumerate(images):
        ratio = (image.width / image.height) / (max_w / max_h)
        crop = layout == "fill" or (layout == "smart" and min(ratio,1/ratio) >= .91)
        resize = ImageOps.fit if crop else ImageOps.contain
        fitted = resize(image, (max_w,max_h), method=Image.Resampling.LANCZOS)
        x = (w - fitted.width)//2
        if pair:
            x = w//2 + 12 if index else w//2 - 12 - fitted.width
        canvas.paste(fitted, (x, pad + (max_h - fitted.height)//2))
    return canvas


def render(images, layout, frame, background, branding=None):
    canvas = compose(images, layout, frame, background)
    if branding and branding[0]:
        data, corner, scale, opacity = branding
        with Image.open(io.BytesIO(data), formats=["PNG"]) as logo:
            logo = ImageOps.contain(logo, (SIZE[0]*scale//100, SIZE[1]//5), Image.Resampling.LANCZOS)
            x = 60 if corner.endswith("left") else SIZE[0] - 60 - logo.width
            # Leave space for the Roku caption plate in the lower left.
            y = 60 if corner.startswith("top") else SIZE[1] - logo.height - (235 if x == 60 else 96)
            canvas.paste(logo, (x,y), logo.getchannel("A").point(lambda v: v * opacity / 100))
    out = io.BytesIO()
    canvas.save(out, "JPEG", quality=88)
    return out.getvalue()


@lru_cache(maxsize=1)
def blank_jpeg():
    out = io.BytesIO()
    Image.new("RGB",SIZE,"black").save(out,"JPEG")
    return out.getvalue()


def blank(key):
    if key != BLACK_KEY:
        raise HTTPException(404)
    return Response(blank_jpeg(),media_type="image/jpeg",headers={"Cache-Control":"private, no-store"})


def tv_image(gallery, key, screen=None, store=False):
    with closing(gallery.connect()) as db:
        db.execute("BEGIN")
        blanked, selection = displays.policy(db,screen)
        if blanked:
            return blank(key)
        if not business.enabled(db):
            if not library.allowed(db, key, selection, store):
                raise HTTPException(404)
            return Response(library.image(db, key), media_type="image/jpeg", headers={"Cache-Control":"private, no-store"})
    return slide(gallery, key, "fit", "none", "blur", screen=screen, store=store)


def slide(gallery, key, layout, frame, background, screen=None, expected_mode=None, store=False):
    if layout not in LAYOUTS or frame not in FRAMES or background not in BACKGROUNDS:
        raise HTTPException(400)
    promo = re.fullmatch(r"p[0-9a-f]{48}", key)
    match = re.fullmatch(r"(?:b([0-9a-f]{16})_)?([0-9a-f]{48}(?:[.][0-9a-f]{48})?)",key)
    if not (promo or match):
        raise HTTPException(404)
    ids = [key] if promo else match[2].split(".")
    if promo:
        # Preserve the full promotional artwork, including text near the edges.
        layout, frame, background = "fit", "none", "black"
    if len(ids)==2 and (layout!="pair" or ids[0]==ids[1]):
        raise HTTPException(400)
    cache_key = (str(gallery.db), key, layout, frame, background, store)
    # Authenticate at the route and check current membership before every cache hit.
    with _lock, closing(gallery.connect()) as db:
        db.execute("BEGIN")
        check_mode(db,expected_mode)
        blanked, selection = displays.policy(db,screen)
        if blanked:
            return blank(key)
        table = business.library(db)
        guard, args = "", ()
        if promo:
            if table != "business_photos" or not business.promotion_active(db, key):
                raise HTTPException(404)
            table, guard = "promotions", " AND active=1"
        elif table == "business_photos":
            where, args = business.guest_filter()
            guard = " AND " + where
            if match[1] != db.execute("SELECT revision FROM display_settings").fetchone()[0]:
                raise HTTPException(404)
        elif match[1]:
            raise HTTPException(404)
        if store and table != "photos" and not all(sharing.allows(db,k) for k in ids):
            raise HTTPException(404)
        data = _cache.get(cache_key)
        col = "1" if data else "jpeg"
        if table == "photos":
            if not all(library.allowed(db, k, selection, store) for k in ids):
                raise HTTPException(404)
            if not data:
                rows = [(library.image(db, k),) for k in ids]
        else:
            rows = [db.execute(f"SELECT {col} FROM {table} WHERE id=?{guard}", (k,*args)).fetchone() for k in ids]
            if not all(rows):
                raise HTTPException(404)
        if not data:
            try:
                images = [Image.open(io.BytesIO(row[0]), formats=["JPEG"]).convert("RGB") for row in rows]
                branding = None
                if table == "business_photos" and (not store or sharing.allows(db,"logo")):
                    branding = db.execute("SELECT logo,corner,scale,opacity FROM display_settings").fetchone()
                db.commit()
                data = render(images, layout, frame, background, branding)
            except (ValueError, OSError):
                raise HTTPException(422, "Unreadable image")
            _cache[cache_key] = data
            while len(_cache)>32 or sum(map(len,_cache.values()))>20*1024**2:
                _cache.popitem(last=False)
        if cache_key in _cache:
            _cache.move_to_end(cache_key)
    return Response(data,media_type="image/jpeg", headers={"Cache-Control":"private, no-store"})

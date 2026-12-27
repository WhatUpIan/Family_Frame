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

SIZE = (1920, 1080)
FRAMES = ("none", "white", "oak", "walnut", "gold", "instant", "holiday")
LAYOUTS = ("smart", "fit", "fill", "pair")
BACKGROUNDS = ("blur", "linen", "black")
VERSION = "2.1"
_lock = threading.Lock()
_cache = OrderedDict()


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
def portrait(header):
    try:
        with Image.open(io.BytesIO(header), formats=["JPEG"]) as image:
            return image.height > image.width
    except (ValueError, OSError):
        return False


def listing(gallery, pair):
    # Normalized JPEG headers fit in the prefix. Avoid loading full photos on polls.
    col = ",substr(jpeg,1,2048)" if pair else ""
    with closing(gallery.connect()) as db:
        rows = db.execute("SELECT id,sender,caption" + col +
                          " FROM photos ORDER BY rowid DESC LIMIT 100").fetchall()
    slides, pending = [], None
    for row in rows:
        photo, sender, caption = row[:3]
        tall = pair and portrait(row[3])
        if tall and pending is not None:
            pending["id"] += "." + photo
            pending["sender"] += "  /  " + sender
            pending["caption"] = "   •   ".join(filter(None, [pending["caption"], caption]))
            pending = None
        else:
            item = dict(id=photo, sender=sender, caption=caption)
            slides.append(item)
            if tall:
                pending = item
    return {"photos": slides}


def backdrop(img, mode):
    if mode != "blur":
        return Image.new("RGB", SIZE, "#e7dfcf" if mode == "linen" else "#080908")
    small = ImageOps.fit(img, (128, 72), method=Image.Resampling.BILINEAR)
    small = small.filter(ImageFilter.GaussianBlur(5))
    return ImageEnhance.Brightness(small).enhance(.60).resize(SIZE, Image.Resampling.BILINEAR)


def place(canvas, img, center, frame):
    x, y = center[0] - img.width // 2, center[1] - img.height // 2
    if frame == "none":
        canvas.paste(img, (x, y))
        return
    mat = 24 if frame in ("white", "instant") else 16
    rail = 0 if frame in ("white", "instant") else 17
    extra = 54 if frame == "instant" else 0
    y -= extra // 2
    pad = mat + rail
    w, h = img.width + 2*pad, img.height + 2*pad + extra
    left, top = x - pad, y - pad
    shadow = Image.new("L", (w+48, h+48))
    ImageDraw.Draw(shadow).rectangle((24,24,w+23,h+23), fill=120)
    canvas.paste((0,0,0), (left-24,top-15,left+w+24,top+h+33), shadow.filter(ImageFilter.GaussianBlur(10)))
    draw = ImageDraw.Draw(canvas)
    def box(n):
        return left+n, top+n, left+w-n-1, top+h-n-1
    draw.rectangle(box(0), fill="#fffaf1")
    if rail:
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
            for sx in (left+8,left+w-9):
                for sy in (top+8,top+h-9):
                    draw.ellipse((sx-5,sy-5,sx+5,sy+5),fill="#d65742")
    draw.rectangle(box(pad-1),outline="#b5aea2")
    canvas.paste(img,(x,y))


def render(images, layout, frame, background):
    pair = len(images)==2
    margin = 62 if frame != "none" else 0
    max_w = (SIZE[0]//2 - 16 if pair else SIZE[0]) - 2*margin
    max_h = SIZE[1] - 2*margin - (54 if frame=="instant" else 0)
    canvas = backdrop(images[0], background)
    for index, image in enumerate(images):
        ratio = (image.width / image.height) / (max_w / max_h)
        crop = layout == "fill" or (layout == "smart" and min(ratio,1/ratio) >= .91)
        resize = ImageOps.fit if crop else ImageOps.contain
        fitted = resize(image,(max_w,max_h),method=Image.Resampling.LANCZOS)
        cx = SIZE[0]//2
        if pair:
            # Keep the two mats close to the center even for narrow portraits.
            offset = fitted.width//2 + margin + 12
            cx += offset if index else -offset
        place(canvas, fitted, (cx, SIZE[1]//2),frame)
    out = io.BytesIO()
    canvas.save(out, "JPEG", quality=88)
    return out.getvalue()


def slide(gallery, key, layout, frame, background):
    if layout not in LAYOUTS or frame not in FRAMES or background not in BACKGROUNDS:
        raise HTTPException(400)
    if not re.fullmatch(r"[0-9a-f]{48}(?:[.][0-9a-f]{48})?",key):
        raise HTTPException(404)
    ids = key.split(".")
    if len(ids)==2 and (layout!="pair" or ids[0]==ids[1]):
        raise HTTPException(400)
    cache_key = (str(gallery.db), key, layout, frame, background)
    # Authenticate at the route and check current membership before every cache hit.
    with _lock, closing(gallery.connect()) as db:
        data = _cache.get(cache_key)
        col = "1" if data else "jpeg"
        rows = [db.execute("SELECT "+col+" FROM photos WHERE id=?", (k,)).fetchone() for k in ids]
        if not all(rows):
            raise HTTPException(404)
        if not data:
            try:
                images = [Image.open(io.BytesIO(row[0]), formats=["JPEG"]).convert("RGB") for row in rows]
                data = render(images, layout, frame, background)
            except (ValueError, OSError):
                raise HTTPException(422, "Unreadable image")
            _cache[cache_key] = data
            while len(_cache)>32 or sum(map(len,_cache.values()))>20*1024**2:
                _cache.popitem(last=False)
        if cache_key in _cache:
            _cache.move_to_end(cache_key)
    return Response(data,media_type="image/jpeg", headers={"Cache-Control":"private, no-store"})

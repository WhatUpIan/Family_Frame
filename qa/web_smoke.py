"""Exercise Framelee in a fresh browser and a disposable loopback-only app."""

import argparse
import base64
import io
import json
import os
import secrets
import socket
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import httpx
import uvicorn
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from PIL import Image
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
BRAND = ROOT / "pilot" / "brand"
NUMBER = "+12025550190"  # Fictional 555 numbers throughout.
sys.path.insert(0, str(ROOT))


def bearer(token):
    return {"Authorization": "Bearer " + token}


@contextmanager
def local_app():
    # Windows needs its system environment when OpenSSL initializes.
    key = Ed25519PrivateKey.generate()
    password = secrets.token_urlsafe(32)
    with tempfile.TemporaryDirectory(prefix="framelee-smoke-") as folder, patch.dict(os.environ, clear=True):
        # Import only after clearing deployment settings. main builds an app at import.
        import main

        os.environ.update(
            FRAME_DIR=folder, FRAME_PASSWORD=password, FAMILY="+12025550191=Example",
            TELNYX_PUBLIC_KEY=base64.b64encode(key.public_key().public_bytes_raw()).decode(),
            TELNYX_NUMBER=NUMBER, RAILWAY_PUBLIC_DOMAIN="localhost",
        )
        app = main.build()
        # Keep background inbox workers off. The test processes one local fixture explicitly.
        server = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_level="error", access_log=False))
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
            thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
            thread.start()
            try:
                deadline = time.monotonic() + 10
                while not server.started:
                    if not thread.is_alive() or time.monotonic() > deadline:
                        raise RuntimeError("Local smoke server failed to start")
                    time.sleep(0.02)
                with httpx.Client(base_url=origin, trust_env=False, timeout=10) as api:
                    owner = api.post("/manage/family-code", headers=bearer(password)).raise_for_status().json()
                    yield api, owner["code"], key, app.state.gallery
            finally:
                server.should_exit = True
                thread.join(10)


def submit_guest(api, key, gallery):
    """Exercise the local webhook and decoder without downloading any remote media."""
    payload = {
        "id": secrets.token_hex(12), "from": {"phone_number": "+12025550193"},
        "to": [{"phone_number": NUMBER}], "text": "Guest sample",
        "media": [{"url": "fixture:guest.jpg", "content_type": "image/jpeg"}],
    }
    body = json.dumps({"data": {"event_type": "message.received", "payload": payload}}).encode()
    stamp = str(int(time.time()))
    signature = key.sign(stamp.encode() + b"|" + body)
    api.post("/telnyx", content=body, headers={
        "telnyx-timestamp": stamp, "telnyx-signature-ed25519": base64.b64encode(signature).decode(),
    }).raise_for_status()
    with patch("gallery.fetch", return_value=(BRAND / "cafe.jpg").read_bytes()):
        if not gallery.process():
            raise AssertionError("Expected one local guest photo")


def personal(page, owner):
    page.locator("#code").fill(owner)
    page.locator("#enter").click()
    expect(page.locator("#libraryTools")).to_be_visible()
    page.locator("#addPhotos").click()
    page.locator("#photoFiles").set_input_files(BRAND / "family.jpg")
    page.locator("#viewUploads").click()
    page.locator("#editCaption").click()
    page.locator("#captionText").fill("Family sample")
    page.locator("#saveCaption").click()
    expect(page.locator("#photoCaption")).to_have_text("Family sample")
    with page.expect_download() as saved:
        page.locator("#downloadPhoto").click()
    with Image.open(saved.value.path(), formats=["JPEG"]) as photo:
        photo.verify()

    page.locator("#peopleTab").click()
    page.locator("#name").fill("Test sender")
    page.locator("#phone").fill("+12025550192")
    page.locator("#submit").click()
    expect(page.locator("#senderInstructions")).to_contain_text(NUMBER)
    page.locator("#senderName").fill("Updated sender")
    page.locator("#saveSenderName").click()
    expect(page.locator("#list")).to_contain_text("Updated sender")


def pair_tv(page, api):
    challenge = api.post("/manage/pair/start").raise_for_status().json()
    page.locator("#tvTab").click()
    page.locator("#digits").fill(challenge["code"])
    page.once("dialog", lambda dialog: dialog.accept())
    page.locator("#pairForm button").click()
    expect(page.locator("#pairStatus")).to_contain_text("Approved")
    tv = api.post("/manage/pair/poll", headers=bearer(challenge["secret"])).raise_for_status().json()
    page.locator("#sampleStyle").click()
    expect(page.locator("#viewerImage")).to_have_js_property("naturalWidth", 1920)
    page.locator("#closePlayer").click()
    return bearer(tv["token"])


def switch_mode(page, mode):
    page.locator("#studioTab").click()
    page.once("dialog", lambda dialog: dialog.accept())
    page.locator("#switchMode").click()
    expect(page.locator("#currentMode")).to_have_text(mode + " mode")
    expect(page.locator("#switchMode")).to_be_enabled()


def design_slide(page, origin):
    page.goto(origin + "/designer")
    expect(page.locator("#artSave")).to_be_enabled()
    page.locator("#artExample").select_option("2")
    page.locator("#artHeadline").fill("Welcome to the office")
    page.locator("#artZoom").click()
    expect(page.locator("#artLarge")).to_have_attribute("aria-label", "Welcome. Welcome to the office. Please check in at the front desk.")
    page.locator("#artClose").click()
    assert not page.context.cookies(), "The public designer created a session"
    # Delay PNG completion. Typing a new headline must not lose a requested download.
    before = page.evaluate("""()=>{
      const canvas=document.getElementById('artSlide');
      const encode=canvas.toBlob.bind(canvas);
      canvas.toBlob=(done,type)=>encode(blob=>window.finishPNG=()=>done(blob),type);
      return canvas.toDataURL('image/png').split(',')[1];
    }""")
    page.locator("#artSave").click()
    page.locator("#artHeadline").fill("Tomorrow's message")
    page.wait_for_function("typeof window.finishPNG==='function'")
    with page.expect_download(timeout=4000) as saved:
        page.evaluate("window.finishPNG()")
    with Image.open(saved.value.path(), formats=["PNG"]) as art:
        assert art.size == (1920, 1080)
        with Image.open(io.BytesIO(base64.b64decode(before)), formats=["PNG"]) as expected:
            assert art.convert("RGBA").tobytes() == expected.convert("RGBA").tobytes()
    expect(page.locator("#artHeadline")).to_have_value("Tomorrow's message")
    expect(page.locator("#artSave")).to_be_enabled()


def privacy_support(page, origin):
    """A mobile privacy request should create a support ticket and nothing else."""
    page.set_viewport_size({"width": 360, "height": 780})
    page.goto(origin + "/contact?topic=privacy")
    topic = page.locator("#inquiryTopic")
    message = page.locator("#inquiryText")
    expect(topic).to_have_value("privacy")
    guide = page.get_by_role("note", name="Privacy and reporting")
    expect(guide).to_be_visible(timeout=1500)
    expect(message).to_have_attribute("aria-describedby", guide.get_attribute("id"))
    expect(message).to_have_accessible_name("Your request or report", timeout=1500)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    sample = "Please delete my test account and its associated data."
    message.fill(sample)
    topic.select_option("tv")
    expect(guide).to_be_hidden()
    expect(message).to_have_accessible_name("Your question")
    assert message.get_attribute("aria-describedby") is None
    topic.select_option("privacy")
    expect(guide).to_be_visible()
    expect(message).to_have_value(sample)
    page.locator('#inquiry input[name="name"]').fill("Sample reviewer")
    page.locator('#inquiry input[name="email"]').fill("review@example.org")
    page.locator('#inquiry input[name="consent"]').check()
    with page.expect_response(origin + "/manage/inquiries") as ticket:
        page.locator("#submitInquiry").click()
    assert ticket.value.status == 202
    body = ticket.value.request.post_data_json
    assert (body["kind"], body["topic"], body["message"]) == ("support", "privacy", sample)
    expect(page.locator("#reference")).to_contain_text(ticket.value.json()["reference"])
    assert not page.context.cookies()
    page.goto(origin + "/access?topic=privacy")
    expect(page.locator("#inquiry")).to_be_visible()
    expect(guide).to_be_hidden()
    expect(topic).to_have_value("personal")
    page.set_viewport_size({"width": 1280, "height": 720})


def review_screen(page, api):
    import hashlib
    import sqlite3
    from contextlib import closing
    from pilot import store_review
    access = secrets.token_urlsafe(32)
    db_path = Path(os.environ["FRAME_DIR"]) / "households-v2" / "pilot.sqlite"
    with closing(sqlite3.connect(db_path)) as db, db:
        store_review.provision(db,hashlib.sha256(access.encode()).hexdigest(),1)
    ch = api.post("/manage/pair/start",headers={"X-Framelee-Channel":"amazon"}).raise_for_status().json()
    page.goto(str(api.base_url).rstrip("/") + "/review")
    page.locator("#sampleReview input[name=login]").fill("amazon-review")
    page.locator("#sampleReview input[name=access]").fill(access)
    page.locator("#sampleReview input[name=code]").fill(ch["code"])
    page.locator("#sampleReview input[name=agree]").check()
    page.locator("#sampleReview button").click()
    expect(page.locator("#sampleDone")).to_be_visible()
    assert not page.locator("#sampleReview input[name=access]").input_value()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    token = api.post("/manage/pair/poll",headers=bearer(ch["secret"])).raise_for_status().json()["token"]
    assert len(api.get("/manage/slides",headers=bearer(token)).raise_for_status().json()["photos"]) == 3


def store_permissions(page,api):
    ch = api.post("/manage/pair/start",headers={"X-Framelee-Channel":"amazon"}).raise_for_status().json()
    page.locator("#tvTab").click()
    page.locator("#digits").fill(ch["code"])
    page.once("dialog", lambda dialog: dialog.accept())
    page.locator("#pairForm button").click()
    check = page.locator("#storePairAgree")
    expect(check).to_be_visible()
    expect(check).not_to_be_checked()
    check.check()
    page.once("dialog", lambda dialog: dialog.accept())
    page.locator("#pairForm button").click()
    expect(page.locator("#pairStatus")).to_contain_text("Approved")
    token = api.post("/manage/pair/poll",headers=bearer(ch["secret"])).raise_for_status().json()["token"]
    def available():
        return api.get("/manage/slides",headers=bearer(token)).raise_for_status().json()["photos"]
    assert not available()
    page.locator("#photosTab").click()
    expect(page.locator("#storeShare")).to_be_hidden()
    page.locator("#addPhotos").click()
    grant = page.locator("#familyUpload")
    expect(grant).to_be_enabled()
    expect(grant).not_to_be_checked()
    grant.check()
    page.locator("#photoFiles").set_input_files([BRAND / "friends.jpg", BRAND / "family.jpg"])
    page.locator("#viewUploads").click()
    assert len(available()) == 2
    page.locator("#addPhotos").click()
    expect(grant).to_be_enabled()
    expect(grant).not_to_be_checked()
    page.locator("#photoFiles").set_input_files(BRAND / "cafe.jpg")
    page.locator("#viewUploads").click()
    assert len(available()) == 2
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def plans_smoke(page, api):
    """Exercise the actual dashboard on the same disposable loopback server."""
    origin = str(api.base_url).rstrip("/")
    admin = bearer(os.environ["FRAME_PASSWORD"])
    page.set_default_timeout(8000)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))

    def fits(width):
        page.set_viewport_size({"width": width, "height": 900})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), f"Overflow at {width}"

    def login(code):
        page.locator("#code").fill(code)
        page.locator("#enter").click()
        expect(page.locator("#portal")).to_be_visible()

    def logout():
        with page.expect_response(origin + "/manage/profile") as fresh:
            page.locator("#exit").click()
        assert fresh.value.status == 401
        expect(page.locator("#login")).to_be_visible()
        expect(page.locator("#planRows")).to_be_empty()

    def household(name, number, mode):
        created = api.post("/manage/homes", headers=admin, json=dict(name=name, number=number, mode=mode))
        return bearer(created.raise_for_status().json()["code"])

    page.goto(origin + "/plans")
    for width in (1280, 835, 390, 320):
        fits(width)
        expect(page.locator(".planGrid h2")).to_have_text(["Free", "Family Plus", "Business"])
        expect(page.locator(".planIntro")).to_contain_text("Billing is off")
        expect(page.locator(".planGrid")).to_contain_text("1,000 photos")

    west = household("West <family>", "+12025550195", "personal")
    household("Cafe", "+12025550196", "business")
    for name in ("Living room", "Kitchen"):
        ch = api.post("/manage/pair/start").raise_for_status().json()
        api.post("/manage/pair/approve", headers=west, json=dict(code=ch["code"], name=name)).raise_for_status()
        api.post("/manage/pair/poll", headers=bearer(ch["secret"])).raise_for_status()

    page.goto(origin + "/manage/")
    login(os.environ["FRAME_PASSWORD"])
    panel = page.locator("#planAdmin")
    panel.locator("summary").click()
    rows = panel.locator("#planRows article")
    expect(rows).to_have_count(3)
    family = rows.filter(has_text="My family")
    west_row = rows.filter(has_text="West <family>")
    expect(family).to_contain_text("Grandfathered")
    expect(family).to_contain_text("Family Plus")
    expect(west_row).to_contain_text("Free")
    expect(west_row).to_contain_text("2 paired TVs")
    expect(rows.filter(has_text="Cafe")).to_contain_text("Business")
    for width in (1280, 320, 390):
        fits(width)

    dialog = page.locator("#grantDialog")
    confirm = page.locator("#confirmPlan")
    family.get_by_role("button", name="Change plan").click()
    expect(confirm).to_be_disabled()
    page.locator("#nextPlan").select_option("free")
    expect(dialog).to_contain_text("My family")
    expect(dialog).to_contain_text("permanent")
    expect(dialog).to_contain_text("No charge")
    page.locator("#cancelPlan").click()
    expect(dialog).to_be_hidden()
    assert api.get("/manage/plan", headers=admin).json()["plan"] == "family_plus"

    west_row.get_by_role("button", name="Change plan").click()
    page.locator("#nextPlan").select_option("family_plus")
    expect(dialog).to_contain_text("West <family>")
    # Another admin changes the plan while we're reading the confirmation.
    home = api.get("/manage/account", headers=admin).json()["homes"][1]["id"]
    api.put(f"/manage/homes/{home}/plan", headers=admin, json=dict(plan="business", revision=1)).raise_for_status()
    confirm.click()
    expect(dialog).to_be_hidden()
    expect(page.locator("#planStatus")).to_contain_text("changed")
    expect(west_row).to_contain_text("Business")
    west_row.get_by_role("button", name="Change plan").click()
    page.locator("#nextPlan").select_option("free")
    confirm.click()
    expect(page.locator("#planStatus")).to_contain_text("No charge")
    expect(west_row).to_contain_text("Free")
    assert api.get("/manage/plan", headers=west).json()["revision"] == 3

    page.locator("#mine").click()
    owner_panel = page.locator("#householdPlan")
    expect(owner_panel).to_contain_text("Family Plus")
    expect(owner_panel).to_contain_text("Grandfathered")
    expect(page.locator("#planRows")).to_be_empty()
    owner_panel.locator("summary").click()
    expect(owner_panel).to_contain_text("permanent")
    for width in (320, 1280):
        fits(width)
    page.locator("#organize").click()
    expect(owner_panel).to_be_hidden()
    expect(page.locator("#planRows article")).to_have_count(3)
    # Simulate an enrollment in another tab without reloading this dashboard.
    if panel.get_attribute("open") is None:
        panel.locator("summary").click()
    household("New venue", "+12025550197", "business")
    page.locator("#reloadPlans").click()
    expect(rows).to_have_count(4)
    added = rows.filter(has_text="New venue")
    expect(added).to_contain_text("Business")
    added.get_by_role("button", name="Change plan").click()
    expect(dialog).to_contain_text("New venue")
    page.locator("#cancelPlan").click()
    # A normal service health result alone cannot prove plan coverage.
    plans_url = origin + "/manage/plans"
    partial = api.get(plans_url, headers=admin).raise_for_status().json()
    partial["complete"] = False
    partial["homes"][-1] = dict(home=partial["homes"][-1]["home"], unavailable=True)
    page.route(plans_url, lambda route: route.fulfill(json=partial))
    page.locator("#reloadPlans").click()
    expect(added).to_contain_text("Plan unavailable")
    expect(panel.locator("#planStatus")).to_contain_text("verified backup")
    expect(panel.get_by_role("button", name="Change plan")).to_have_count(0)
    page.unroute(plans_url)
    page.locator("#reloadPlans").click()
    expect(added.get_by_role("button", name="Change plan")).to_be_visible()
    owner_code = west["Authorization"].split(" ", 1)[1]
    logout()

    # An optional plan lookup must never prevent gallery access.
    path = origin + "/manage/plan"
    page.route(path, lambda route: route.fulfill(status=503, json={"detail": "Unavailable"}))
    login(owner_code)
    expect(page.locator("#libraryTools")).to_be_visible()
    expect(owner_panel).to_contain_text("unavailable")
    expect(panel).to_be_hidden()
    page.unroute(path)
    owner_panel.locator("summary").click()
    page.locator("#refreshPlan").click()
    expect(owner_panel).to_contain_text("Free")
    expect(owner_panel).to_contain_text("2 paired TVs")
    expect(owner_panel).to_contain_text("above")
    expect(owner_panel).to_contain_text("No charge")
    expect(owner_panel.get_by_role("button", name="Change plan")).to_have_count(0)
    expect(page.locator("#planRows")).to_be_empty()
    fits(360)
    logout()
    assert not errors, errors


def exercise(page, api, owner, key, gallery):
    origin = str(api.base_url).rstrip("/")
    errors = []

    def local_only(route):
        if route.request.url.startswith((origin + "/", "blob:" + origin + "/", "data:")):
            route.continue_()
        else:
            errors.append("Blocked a request outside the smoke app")
            route.abort()

    def check_response(response):
        if response.status == 428 and response.url == origin + "/manage/pair/approve":
            return  # The store's additional consent step.
        if response.status == 401 and response.url == origin + "/manage/profile":
            return  # Expected before sign-in and after sign-out.
        if response.status >= 400:
            errors.append(f"HTTP {response.status} on {response.request.resource_type}")

    page.context.route("**/*", local_only)
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("response", check_response)
    page.set_default_timeout(10_000)
    privacy_support(page, origin)
    review_screen(page, api)
    page.goto(origin + "/")
    page.locator("#demoBusiness").click()
    page.locator("#approveDemo").click()
    expect(page.locator("#demoQueue")).to_contain_text("approved")
    page.locator("#demoPersonal").click()
    expect(page.locator("#demoHomeActions")).to_be_visible()
    design_slide(page, origin)

    with page.expect_response(origin + "/manage/profile") as initial:
        page.goto(origin + "/manage/")
    assert initial.value.status == 401, "Expected a fresh browser session"
    personal(page, owner)
    expect(page.locator("#householdPlan")).to_contain_text("1 active photo")
    expect(page.locator("#ownerProtection")).to_have_text("Grandfathered")
    expect(page.locator("#metrics")).to_contain_text("including legacy")
    expect(page.locator("#householdPlan")).to_contain_text("0 paired TVs")
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), "Sender UI overflows on mobile"
    tv = pair_tv(page, api)

    def slides():
        return api.get("/manage/slides", headers=tv).raise_for_status().json()["photos"]

    family, = slides()
    assert family["caption"] == "Family sample"
    family_slide = "/manage/slide/" + family["id"]
    api.get(family_slide, headers=tv).raise_for_status()
    switch_mode(page, "Business")
    # The separate promotion scheduler must open and close without a plan grant.
    page.locator("#studioTab").click()
    page.locator("#promoTitle").fill("Timing preview")
    page.locator("#promoFile").set_input_files(BRAND / "cafe.jpg")
    page.locator("#promoForm button").click()
    expect(page.locator("#planDialog")).to_be_visible()
    expect(page.locator("#grantDialog")).to_be_hidden()
    page.locator("#useSchedule").check()
    expect(page.locator("#planZone")).to_be_enabled()
    page.locator("#planCancel").click()
    expect(page.locator("#planDialog")).to_be_hidden()
    page.locator("#photosTab").click()
    expect(page.locator("#peopleTab")).to_be_hidden()
    expect(page.locator("#libraryTools")).to_be_hidden()
    assert api.get("/manage/library", headers=bearer(owner)).status_code == 409
    assert not slides(), "Personal photos appeared on a Business TV"
    assert api.get(family_slide, headers=tv).status_code == 404, "Cached Personal slide still available"
    submit_guest(api, key, gallery)
    page.locator("#reviewTab").click()
    caption = page.locator("#requests input")
    expect(caption).to_have_value("Guest sample")
    assert not slides(), "A guest photo appeared before approval"
    caption.fill("Approved sample")
    page.locator("#requests .approve").click()
    expect(page.locator("#requests article")).to_have_count(0)
    guest, = slides()
    assert guest["sender"] == "Guest" and guest["caption"] == "Approved sample"

    # Leave a second dashboard open on a Business screen. A mode change in
    # the owner's tab must not silently show private family photos there.
    other = page.context.new_page()
    other.on("pageerror", lambda error: errors.append(str(error)))
    other.goto(origin + "/manage/")
    expect(other.locator("#photoCaption")).to_have_text("Approved sample")
    other.wait_for_load_state("networkidle")
    watched = []
    other.on("request", lambda request: watched.append(request.url))
    switch_mode(page, "Personal")
    other.bring_to_front()
    other.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    expect(other.locator("#frameChanged")).to_be_visible()
    expect(other.locator("#portal")).to_be_hidden()
    assert not any(family["id"] in url or url.endswith("/manage/feed") for url in watched)
    assert "Family sample" not in other.content()
    other.locator("#continueFrame").click()
    expect(other.locator("#photoCaption")).to_have_text("Family sample")
    other.close()
    assert slides() == [family], "The original Personal slideshow did not return"
    expect(page.locator("#householdPlan")).to_contain_text("2 active photos")
    page.locator("#photosTab").click()
    expect(page.locator("#photoCaption")).to_have_text("Family sample")
    store_permissions(page,api)
    with page.expect_response(origin + "/manage/profile") as logged_out:
        page.locator("#exit").click()
    assert logged_out.value.status == 401, "Session remained active after sign-out"
    expect(page.locator("#login")).to_be_visible()
    expect(page.locator("#portal")).to_be_hidden()
    assert not errors, errors


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chrome", action="store_true", help="Use installed Chrome instead of Playwright Chromium")
    args = parser.parse_args()
    if not __debug__:
        parser.error("Run without Python optimization so all assertions execute")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            channel="chrome" if args.chrome else None, headless=True,
            args=["--no-proxy-server", "--disable-background-networking",
                  "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"],
        )
        try:
            with local_app() as fixture:
                context = browser.new_context(service_workers="block")
                exercise(context.new_page(), *fixture)
                plans_smoke(context.new_page(), fixture[0])
        finally:
            browser.close()
    print("PASS: privacy, reviewer, public pages, photos, senders, pairing, preview, moderation, consent, household usage, grants, sign out")

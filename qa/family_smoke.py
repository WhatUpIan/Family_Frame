"""Check Personal sharing in fresh, isolated browsers against synthetic loopback data."""

import argparse
import os
import re
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from web_smoke import BRAND, bearer, local_app, switch_mode

AMAZON = {"X-Framelee-Channel": "amazon"}
PREVIEW = AMAZON | {"X-Framelee-Family": "family-v1"}
PHONE = dict(width=390, height=844)


def local_page(browser, origin, errors):
    context = browser.new_context(service_workers="block", viewport=PHONE)
    page = context.new_page()
    page.set_default_timeout(10_000)

    def local_only(route):
        if route.request.url.startswith((origin + "/", "blob:" + origin + "/")):
            route.continue_()
        else:
            errors.append("Request outside the loopback fixture")
            route.abort()

    context.route("**/*", local_only)
    page.on("pageerror", lambda e: errors.append(str(e)))
    return page


def layouts(page, folder, name):
    for width, height in [(320, 700), (1280, 860), (390, 844)]:
        page.set_viewport_size(dict(width=width, height=height))
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (name, width)
        if folder and width != 320:
            page.screenshot(path=folder / f"{name}-{width}.png", full_page=True)


def sign_in(page, origin, password):
    page.goto(origin + "/manage/#sharing")
    page.locator("#code").fill(password)
    page.locator("#enter").click()
    expect(page.locator("#portal")).to_be_visible()
    expect(page.locator("#sharingTab")).to_have_attribute("aria-pressed", "true")
    expect(page.locator("#familyReview")).to_be_visible()
    expect(page.locator("#familyAgree")).to_be_in_viewport()


def add(api, owner, name, caption, *, amazon=False):
    headers = owner | ({"X-Framelee-Terms": "2026-12"} if amazon else {})
    result = api.post("/manage/library/upload", headers=headers, content=(BRAND / name).read_bytes())
    key = result.raise_for_status().json()["id"]
    api.patch("/manage/library/photos/" + key, headers=headers, json={"caption": caption}).raise_for_status()
    return key


def pair_form(page, api, channel):
    ch = api.post("/manage/pair/start", headers=channel).raise_for_status().json()
    page.locator("#tvTab").click()
    page.locator("#digits").fill(ch["code"])
    page.once("dialog", lambda dialog: dialog.accept())
    page.locator("#pairForm button").click()
    return bearer(ch["secret"]) | channel


def owner_choices(page, api, owner, folder):
    """Agreement and a saved pairing must not share even one earlier photo."""
    def listing():
        items = api.get("/manage/family", headers=owner).raise_for_status().json()["photos"]
        return {p["caption"]: p["scope"] for p in items}

    page.locator("#familyReview").click()
    grid = page.locator("#familyGrid")
    expect(grid.locator("input:checked")).to_have_count(0)
    expect(page.locator("#familyPermission")).not_to_be_checked()
    expect(page.locator("#familyApply")).to_be_disabled()
    expect(grid).to_contain_text("Amazon only")
    expect(grid.locator("img").first).to_have_js_property("complete", True)
    page.locator("#familyAgree").click()
    expect(page.locator("#familyAgree")).to_be_hidden()
    assert listing() == {"Amazon": "amazon", "Pasta": "private", "Party": "private", "Cafe": "private"}
    page.locator("#familySearch").fill("Pasta")
    page.locator("#familySelectAll").click()
    expect(grid.locator("input:checked")).to_have_count(1)
    expect(page.locator("#familyApply")).to_be_disabled()
    page.locator("#familyPermission").check()
    page.locator("#familySearch").fill("Pa")
    expect(grid.locator("input:checked")).to_have_count(0)
    expect(page.locator("#familyPermission")).not_to_be_checked()
    expect(grid.locator("input")).to_have_count(2)
    grid.locator("label").filter(has_text="Pasta").locator("input").check()
    expect(page.locator("#familyApply")).to_be_disabled()
    page.locator("#familyPermission").check()
    layouts(page, folder, "choose")
    page.locator("#familyApply").click()
    expect(grid).to_be_hidden()
    assert listing() == {"Amazon": "amazon", "Pasta": "family", "Party": "private", "Cafe": "private"}
    for channel in [PREVIEW, AMAZON]:
        secret = pair_form(page, api, channel)
        expect(page.locator("#pairStatus")).to_contain_text("Approved")
        expect(page.locator("#storePair")).to_be_hidden()
        tv = api.post("/manage/pair/poll", headers=secret).raise_for_status().json()["token"]
        slides = api.get("/manage/slides", headers=bearer(tv) | PREVIEW).raise_for_status().json()["photos"]
        assert {p["caption"] for p in slides} == {"Amazon", "Pasta"}
    page.locator("#sharingTab").click()
    expect(page.locator("#familyAgree")).to_be_hidden()
    page.locator("#familyManage").click()
    grid.locator("label").filter(has_text="Pasta").locator("input").check()
    expect(page.locator("#familyPermission")).to_be_hidden()
    page.locator("#familyApply").click()
    expect(grid).to_be_hidden()
    assert listing()["Pasta"] == "private"


def invite(page, count, confirm_number=False, search="Pa"):
    page.locator("#familyInvite").click()
    page.locator("#familyMember").select_option(index=1)
    page.locator("#familySearch").fill(search)
    expect(page.locator("#familyGrid input:checked")).to_have_count(0)
    expect(page.locator("#familyConfirmNumber")).not_to_be_checked()
    page.locator("#familySelectAll").click()
    expect(page.locator("#familyGrid input:checked")).to_have_count(count)
    if confirm_number:
        page.locator("#familyConfirmNumber").check()
    page.locator("#familyApply").click()
    expect(page.locator("#familyQR")).to_be_visible()
    expect(page.locator("#familyQR")).to_have_attribute("src", re.compile("^blob:"))
    expect(page.locator("#familyCopy")).to_be_visible()
    link = urlsplit(page.locator("#familyLink").input_value())
    assert (link.hostname, link.path, link.query) == ("localhost", "/manage/family-review", "")
    assert len(link.fragment) == 43
    return link


def handoff(page, guest, origin, link, first=False):
    """Only the matched selection can load. Never navigate to the deployment link."""
    seen = []
    def observe(request):
        seen.append(request.url)
    guest.on("request", observe)
    with patch("pilot.family_review.secrets.randbelow", return_value=34):
        response = guest.goto(origin + link.path + "#" + link.fragment)
        expect(guest.locator("#reviewOpen")).to_be_visible()
        assert guest.url == origin + link.path
        assert not any("/claim" in url for url in seen)
        guest.locator("#reviewOpen").click()
        expect(guest.locator("#reviewCode")).to_have_text("000034")
    if first:  # Subsequent links reuse this document, changing only the fragment.
        assert "no-store" in response.headers["cache-control"]
        assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
        assert response.headers["referrer-policy"] == "no-referrer"
    assert guest.url == origin + link.path
    assert not any("/thumbnail/" in url for url in seen)
    assert not guest.locator("#reviewGrid img").count()
    expect(page.locator("#familyQR")).to_be_hidden()
    expect(page.locator("#familyLink")).to_have_value("")
    form = page.locator("#familyRequests form")
    if first:
        form.locator("[name=code]").fill("000035")
        form.locator("button[type=submit]").click()
        expect(page.locator("#familyStatus")).to_contain_text("match")
        assert not guest.locator("#reviewGrid img").count()
    form.locator("[name=code]").fill("000034")
    form.locator("button[type=submit]").click()
    expect(guest.locator("#reviewGrid")).to_be_visible(timeout=10_000)
    expect(guest.locator("#reviewGrid img").first).to_have_attribute("src", re.compile("^blob:"))
    assert all(link.fragment not in url and not urlsplit(url).query for url in seen)
    guest.remove_listener("request", observe)
    assert not guest.context.cookies()
    assert guest.evaluate("localStorage.length === 0 && sessionStorage.length === 0")
    assert guest.locator("input:checked").count() == 0
    body = guest.locator("body").inner_text()
    assert "Cafe" not in body and "+12025550191" not in body and "Example" not in body


def submit_with_late_poll(guest, expires):
    """A save committed before expiry can arrive after both a denied poll and the deadline."""
    guest.locator("#reviewSubmit").click()
    status, decision = "**/family/review/status", "**/family/review/decide"
    polls, saves = [], []
    # Keep both routes installed while paused. Removing the last page route
    # can release its request to the browser before we deliver the receipt.
    guest.route(status, polls.append)
    guest.route(decision, saves.append)
    with guest.expect_request(status):
        pass  # Hold the next real poll until after the save commits.
    with guest.expect_request(decision):
        guest.locator("#reviewConfirm").click()
    expect(guest.locator("#reviewConfirmation")).to_be_hidden()
    saved = saves[0].fetch()
    assert saved.ok
    with guest.expect_response(status) as late:
        polls[0].continue_()
    assert late.value.status == 403
    expect(guest.locator("#reviewClosed")).to_be_hidden()
    guest.wait_for_function("expires => Date.now() > expires * 1000 + 100", arg=expires, timeout=20_000)
    expect(guest.locator("#reviewClosed")).to_be_hidden()
    saves[0].fulfill(response=saved)
    guest.unroute(status)
    guest.unroute(decision)
    expect(guest.locator("#reviewDone")).to_be_visible()
    expect(guest.locator("#reviewResult")).to_contain_text("Future sharing is off")
    expect(guest.locator("#reviewGrid img")).to_have_count(0)


def contributor_choices(page, guest, origin, api, owner, folder):
    def items():
        photos = api.get("/manage/family", headers=owner).raise_for_status().json()["photos"]
        return {p["caption"]: p for p in photos}

    link = invite(page, 2, True)
    assert items()["Party"]["reserved"]
    handoff(page, guest, origin, link, first=True)
    grid = guest.locator("#reviewGrid")
    expect(grid.locator("input")).to_have_count(2)
    layouts(guest, folder, "recipient")
    grid.locator("label").filter(has_text="Party").locator("input").check()
    expect(guest.locator("#reviewSubmit")).to_be_disabled()
    expect(guest.locator("#reviewFuture")).not_to_be_checked()
    guest.locator("#reviewFuture").check()
    guest.locator("#reviewAgree").check()
    expect(guest.locator("#reviewSubmit")).to_be_disabled()
    guest.locator("#reviewPermission").check()
    guest.locator("#reviewSubmit").click()
    expect(guest.locator("#reviewSummary")).to_contain_text(re.compile("decline 1", re.I))
    guest.locator("#reviewConfirm").click()
    expect(guest.locator("#reviewDone")).to_be_visible()
    expect(guest.locator("#reviewResult")).to_contain_text("1 newly shared")
    expect(guest.locator("#reviewResult")).to_contain_text("1 declined")
    expect(guest.locator("#reviewResult")).to_contain_text("Future sharing is on")
    expect(grid.locator("img")).to_have_count(0)
    result = items()
    assert result["Party"]["shared"] and not result["Pasta"]["shared"]
    assert not result["Pasta"]["can_share"] and not result["Party"]["can_withdraw"]
    expect(page.locator("#familyRequests article")).to_have_count(0, timeout=12_000)
    # Saving an unchanged, previously shared photo must acknowledge that it remains shared.
    handoff(page, guest, origin, invite(page, 1, search="Party"))
    guest.locator("#reviewSubmit").click()
    expect(guest.locator("#reviewSummary")).to_contain_text("Keep 1 shared")
    guest.locator("#reviewConfirm").click()
    expect(guest.locator("#reviewDone")).to_be_visible()
    expect(guest.locator("#reviewResult")).to_contain_text("1 kept shared")
    assert items()["Party"]["shared"]
    expect(page.locator("#familyRequests article")).to_have_count(0, timeout=12_000)
    link = invite(page, 2)
    with patch("pilot.family_review.REVIEW_LIFETIME", 16):
        handoff(page, guest, origin, link)
    status = api.get("/manage/family?status_only=true", headers=owner).raise_for_status().json()
    expect(guest.locator("#reviewAgree")).to_be_hidden()
    expect(guest.locator("#reviewFuture")).to_be_visible()
    grid.locator("label").filter(has_text="Party").locator("input").check()
    guest.locator("#reviewFuture").check()  # Stop future sharing without re-confirming the number.
    submit_with_late_poll(guest, status["invitations"][0]["expires"])
    assert not items()["Party"]["shared"]
    expect(page.locator("#familyRequests article")).to_have_count(0, timeout=12_000)

    # A canceled or expired review must drop every preview and disable decisions.
    for stop in ("cancel", "expire"):
        if stop == "expire":
            with patch("pilot.family_review.REVIEW_LIFETIME", 6):
                handoff(page, guest, origin, invite(page, 2))
        else:
            handoff(page, guest, origin, invite(page, 2))
            page.once("dialog", lambda dialog: dialog.accept())
            page.locator("#familyRequests [data-cancel]").click()
        expect(guest.locator("#reviewClosed")).to_be_visible(timeout=14_000)
        expect(grid.locator("img")).to_have_count(0)
        expect(guest.locator("#reviewSubmit")).to_be_hidden()
        expect(page.locator("#familyRequests article")).to_have_count(0, timeout=12_000)
        assert not items()["Pasta"]["reserved"]

    # Switching owner sections discards the private link but permits later
    # verification of that same invitation. Leaving a review clears its images.
    link = invite(page, 2)
    page.locator("#photosTab").click()
    expect(page.locator("#familyLink")).to_have_value("")
    assert page.locator("#familyQR").get_attribute("src") is None
    page.locator("#sharingTab").click()
    expect(page.locator("#familyRequests article")).to_have_count(1)
    expect(page.locator("#familyQR")).to_be_hidden()
    handoff(page, guest, origin, link)
    expect(guest.locator("#reviewFuture")).to_be_hidden()
    guest.evaluate("window.dispatchEvent(new PageTransitionEvent('pagehide', {persisted:true}))")
    expect(grid.locator("img")).to_have_count(0)
    expect(guest.locator("#reviewClosed")).to_be_visible()
    page.once("dialog", lambda dialog: dialog.accept())
    page.locator("#familyRequests [data-cancel]").click()
    expect(page.locator("#familyRequests article")).to_have_count(0)


def pairing(page, api, origin, folder):
    """Existing admin My family and a TV request remain separate from the original owner."""
    sign_in(page, origin, os.environ["FRAME_PASSWORD"])
    expect(page.locator("#mine")).to_have_attribute("aria-pressed", "true")
    expect(page.locator("#familyAgree")).to_be_visible()
    # Both already paired devices checked in as "Living room". No owner can
    # distinguish them yet. Renaming one should enable a targeted request.
    controls = page.locator("#familyScreens")
    expect(controls.locator("button:enabled")).to_have_count(0)
    expect(controls).to_contain_text("Living room")
    admin = bearer(os.environ["FRAME_PASSWORD"])
    displays = api.get("/manage/displays", headers=admin).raise_for_status().json()
    screen = next(s for s in displays["screens"] if s["name"] == "Living room")
    body = dict(name="Den", revision=screen["revision"], context=displays["context"])
    api.put("/manage/displays/" + screen["id"], headers=admin, json=body).raise_for_status()
    page.locator("#familyRefresh").click()
    old = controls.get_by_role("button", name=re.compile("Review on TV.*Den"))
    expect(old).to_be_visible()
    # A second window renames this TV before the original owner clicks.
    profile = api.get("/manage/displays", headers=admin).raise_for_status().json()
    updated = next(s for s in profile["screens"] if s["id"] == screen["id"])
    body.update(name="Kitchen", revision=updated["revision"])
    api.put("/manage/displays/" + screen["id"], headers=admin, json=body).raise_for_status()
    page.once("dialog", lambda dialog: dialog.accept())
    with page.expect_response(origin + "/manage/family/tv") as rejected:
        old.click()
    assert rejected.value.status == 409, rejected.value.status
    screens = api.get("/manage/family?status_only=true", headers=admin).raise_for_status().json()["screens"]
    assert not any(s["request"] for s in screens)
    page.once("dialog", lambda dialog: dialog.accept())
    controls.get_by_role("button", name=re.compile("Review on TV.*Kitchen")).click()
    cancel_tv = controls.get_by_role("button", name=re.compile("Cancel.*Kitchen"))
    expect(cancel_tv).to_be_visible()
    screens = api.get("/manage/family?status_only=true", headers=admin).raise_for_status().json()["screens"]
    assert [s["id"] for s in screens if s["request"]] == [screen["id"]]
    cancel_tv.click()
    expect(controls.get_by_role("button", name=re.compile("Review on TV.*Kitchen"))).to_be_visible()
    for event in ("cancel", "decline", "accept"):
        secret = pair_form(page, api, PREVIEW)
        expect(page.locator("#storePairAgree")).not_to_be_checked()
        page.once("dialog", lambda dialog: dialog.accept())
        page.locator("#pairOnTV").click()
        cancel = page.locator("#pairCancelTV")
        expect(cancel).to_be_visible()
        result = api.post("/manage/pair/poll", headers=secret).raise_for_status().json()
        request = result["familyAgreement"]["request"]
        if event == "cancel":
            cancel.click()
        else:
            api.post(f"/manage/family/tv/{request}/{event}", headers=secret).raise_for_status()
        expect(cancel).to_be_hidden(timeout=10_000)
        if event != "accept":
            assert api.post("/manage/pair/poll", headers=secret).status_code == 410
    result = api.post("/manage/pair/poll", headers=secret).raise_for_status().json()
    assert result["token"]
    page.locator("#sharingTab").click()
    expect(page.locator("#familyReview")).to_be_visible()
    expect(page.locator("#familyAgree")).to_be_hidden()
    layouts(page, folder, "dashboard")
    page.locator("#organize").click()
    expect(page.locator("#organize")).to_have_attribute("aria-pressed", "true")
    expect(page.locator("#sharing")).to_be_hidden()
    expect(page.locator("#familyRequests")).to_be_empty()
    page.goto(origin + "/manage/#sharing")
    expect(page.locator("#sharing")).to_be_visible()
    expect(page.locator("#mine")).to_have_attribute("aria-pressed", "true")


def stale_form(page, api, origin):
    """A loaded 4.0 tab can finish its legacy pair without granting family permission."""
    ch = api.post("/manage/pair/start", headers=AMAZON).raise_for_status().json()
    headers = {"X-Frame": "portal", "X-Frame-Mode": "personal"}
    url = origin + "/manage/pair/approve"
    form = {"code": ch["code"], "name": "Older player", "mode": "personal"}
    result = page.request.post(url, headers=headers, data=form)
    assert result.status == 428 and "refresh" in result.json()["detail"].lower()
    assert page.request.post(url, headers=headers, data=form | {"terms": "2026-12"}).ok
    assert not page.request.get(origin + "/manage/family", headers=headers).json()["agreed"]


def sender_warning(page):
    page.locator("#peopleTab").click()
    page.get_by_role("button", name="Manage sender Example").click()
    dialog = page.get_by_role("dialog", name="Example")
    dialog.locator("#senderName").fill("Updated sender")
    warning = dialog.get_by_text(re.compile("Renaming or removing", re.I))
    expect(warning).to_be_visible()
    for action in ("Save name", "Remove sender"):
        button = dialog.get_by_role("button", name=action)
        button.scroll_into_view_if_needed()
        expect(warning).to_be_in_viewport()
        expect(button).to_have_accessible_description(re.compile("earlier choices.*stay shared", re.I))
    dialog.get_by_role("button", name="Done").click()


def business_guidance(page, api, origin, owner):
    page.goto(origin + "/manage/#sharing")
    notice = page.locator("#sharingUnavailable")
    expect(notice).to_be_visible()
    expect(page.locator("#sharing")).to_be_hidden()
    expect(notice.get_by_text("Business mode", exact=False)).to_be_visible()
    notice.get_by_role("button", name="Review guest photos").click()
    expect(page.locator("#review")).to_be_visible()
    expect(page.locator("#storeShare")).not_to_be_checked()
    assert api.get("/manage/account", headers=owner).json()["mode"] == "business"


def run(browser, api, password, folder):
    origin = str(api.base_url).rstrip("/")
    errors = []
    page, guest, admin = (local_page(browser, origin, errors) for _ in range(3))
    owner = bearer(password)
    for name, caption in [("cafe.jpg", "Cafe"), ("friends.jpg", "Party"), ("family.jpg", "Pasta")]:
        add(api, owner, name, caption)
    add(api, owner, "frame.jpg", "Amazon", amazon=True)
    sign_in(page, origin, password)
    stale_form(page, api, origin)
    owner_choices(page, api, owner, folder)
    pairing(admin, api, origin, folder)
    contributor_choices(page, guest, origin, api, owner, folder)
    sender_warning(page)
    switch_mode(page, "Business")
    business_guidance(page, api, origin, owner)
    # Business keeps its existing terms handshake even for a current preview.
    secret = pair_form(page, api, PREVIEW)
    expect(page.locator("#storePairAgree")).to_be_visible()
    expect(page.locator("#storePairAgree")).not_to_be_checked()
    expect(page.locator("#pairOnTV")).to_be_hidden()
    page.locator("#storePairAgree").check()
    page.once("dialog", lambda dialog: dialog.accept())
    page.locator("#pairForm button").click()
    expect(page.locator("#pairStatus")).to_contain_text("Approved")
    assert api.post("/manage/pair/poll", headers=secret).raise_for_status().json()["token"]
    expect(page.locator("#storeShare")).to_be_visible()
    expect(page.locator("#storeShare")).not_to_be_checked()
    expect(page.locator("#pairSharing")).to_be_hidden()
    page.goto(origin + "/help#family-tv-sharing")
    expect(page.locator("#family-tv-sharing")).to_be_visible()
    assert not errors, errors


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chrome", action="store_true")
    parser.add_argument("--screenshots", type=Path, help="Optional synthetic layout snapshots")
    args = parser.parse_args()
    if not __debug__:
        parser.error("Run with Python assertions enabled")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            channel="chrome" if args.chrome else None, headless=True,
            args=["--no-proxy-server", "--disable-background-networking",
                  "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"],
        )
        try:
            with local_app() as (api, password, _, _):
                run(browser, api, password, args.screenshots)
        finally:
            browser.close()
    print("PASS: owner review, private handoff, code, partial sharing, withdrawal, expiry, saved rules, TV, mode")

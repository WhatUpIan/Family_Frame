"""Exercise the locked SMS release on a loopback server with fictional numbers."""
import base64
import json
import time
from unittest.mock import patch
import argparse
import os
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from web_smoke import bearer, local_app


def exercise(context, api, key, output=None):
    origin = str(api.base_url).rstrip("/")
    admin = bearer(os.environ["FRAME_PASSWORD"])
    errors = []
    page = context.new_page()
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.set_default_timeout(7000)
    page.set_viewport_size({"width": 1340, "height": 960})
    get = page.locator

    def save(name):
        if output:
            output.mkdir(exist_ok=True, parents=True)
            page.screenshot(path=str(output / (name + ".png")), full_page=True)

    def fits(name):
        for width in (1280, 848, 735, 705, 604, 390, 320):
            page.set_viewport_size({"width": width, "height": 960})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (name, width)
            if width in (1280, 390):
                save(name + str(width))

    page.goto(origin + "/sms")
    expect(get("article")).to_contain_text("Enrollment is paused")
    expect(get("article")).to_contain_text("RECEIPTS")
    assert not get('a[href^="sms:"], form').count()
    fits("public")
    page.goto(origin + "/manage/")
    get("#code").fill(os.environ["FRAME_PASSWORD"])
    get("#enter").click()
    expect(get("#admOverview")).to_be_visible()
    get("#admMessagingTab").click()
    expect(get("#smsBadge")).to_have_text("Release locked")
    expect(get("#smsHistory")).to_contain_text("No messaging activity")
    expect(get("#smsBudget")).to_have_value("2.00")
    expect(get("#smsPaused")).to_be_checked()
    expect(get("#smsExample")).to_contain_text("STOP")
    expect(get("#smsExampleNote")).to_contain_text("RECEIPTS")
    get("#smsTemplate").select_option(label="One-time invitation")
    expect(get("#smsExample")).to_contain_text("EXAMPLE-ONLY")
    assert not get("#smsExample a").count()
    fits("locked")
    get("#smsPaused").uncheck()
    get("#smsBudget").fill("1.23")
    get("#smsInvites").uncheck()
    get("#smsSave").click()
    expect(get("#smsSaved")).to_contain_text("Automatic texts are off")
    expect(get("#smsBadge")).to_have_text("Release locked")
    expect(get("#smsLimit")).to_contain_text("$1.23")
    path = "/manage/admin/messaging"
    info = api.get(path,headers=admin).raise_for_status().json()
    assert not info["ready"] and not info["released"] and not info["settings"]["paused"]
    assert not api.get("/manage/account",headers=admin).json()["sms"]
    api.put(path,headers=admin,json=dict(info["settings"],paused=True)).raise_for_status()
    get("#smsSave").click()
    expect(get("#smsSaved")).to_contain_text("Refresh status")
    expect(get("#smsSave")).to_be_disabled()
    cell = "+12025550191"
    p = {"from":{"phone_number":cell},"to":[{"phone_number":os.environ["TELNYX_NUMBER"]}],
         "text":"STOP","id":"synthetic-private-id"}
    body = json.dumps({"data":{"event_type":"message.received","payload":p}}).encode()
    stamp = str(int(time.time()))
    signature = base64.b64encode(key.sign(stamp.encode()+b"|"+body)).decode()
    api.post("/telnyx", content=body,headers={"telnyx-timestamp":stamp,"telnyx-signature-ed25519":signature}).raise_for_status()
    get("#smsRefresh").click()
    expect(get("#smsPaused")).to_be_checked()
    expect(get("#smsOptOuts")).to_have_text("1")
    expect(get("#smsHistory")).to_contain_text("0191")
    expect(get("#smsHistory")).not_to_contain_text(cell)
    expect(get("#smsHistory")).not_to_contain_text(p["id"])
    fits("messaging")
    get("#admEnrollTab").click()
    expect(get("#smsHistory")).to_be_empty()
    expect(get("#autoText")).to_be_disabled()
    get("#admMessagingTab").click()
    expect(get("#smsPaused")).to_be_checked()
    get("#mine").click()
    expect(get("#admDesk")).to_be_hidden()
    expect(get("#smsHistory")).to_be_empty()
    get("#smsOptions summary").click()
    expect(get("#smsChoice")).not_to_be_checked()
    expect(get("#smsChoice")).to_be_disabled()
    assert get("#smsOpen").get_attribute("href") is None
    expect(get("#smsInstructions")).to_contain_text("paused")
    fits("owner")
    get("#organize").click()
    expect(get("#admOverview")).to_be_visible()
    expect(get("#smsOptions")).to_be_hidden()
    assert not errors, errors


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chrome", action="store_true")
    parser.add_argument("--screens", type=Path, help="Optional synthetic evidence outside the repo")
    args = parser.parse_args()
    if not __debug__:
        parser.error("Run without Python optimization so all assertions execute")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            channel="chrome" if args.chrome else None, headless=True,
            args=["--no-proxy-server", "--disable-background-networking",
                  "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"])
        try:
            with local_app() as (api, _, key, _), patch("httpx.post",side_effect=AssertionError("SMS attempt")) as post:
                exercise(browser.new_context(service_workers="block"), api, key, args.screens)
                post.assert_not_called()
        finally:
            browser.close()
    print("PASS 4.2 public notice, locked messaging, masked activity, stale settings and role changes")

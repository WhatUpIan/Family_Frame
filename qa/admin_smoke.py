"""Use only a disposable local Framelee server and synthetic accounts for 4.1."""
import argparse
import os
import re
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from web_smoke import bearer, local_app


def exercise(context, api, output=None):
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
        for width in (1280, 848, 705, 390, 320):
            page.set_viewport_size({"width": width, "height": 960})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (name, width)
            if width in (1280, 390):
                save(name + str(width))

    def enroll(number, mode):
        resp = api.post("/manage/homes", headers=admin, json={
            "name": "West <sample>", "number": number, "mode": mode
        }).raise_for_status().json()
        return bearer(resp["code"])

    first = enroll("+12025550195", "business")
    second = enroll("+12025550196", "personal")
    challenge = api.post("/manage/pair/start").raise_for_status().json()
    api.post("/manage/pair/approve", headers=first,
             json=dict(code=challenge["code"], name="Lobby")).raise_for_status()
    screen = api.post("/manage/pair/poll", headers=bearer(challenge["secret"])).raise_for_status().json()
    tv = bearer(screen["token"])
    api.get("/manage/slides", headers=tv).raise_for_status()
    path = "/manage/admin/customers"
    homes = api.get(path, headers=admin).raise_for_status().json()["homes"]
    selected = path + "/" + homes[1]["id"]

    def details():
        return api.get(selected, headers=admin).raise_for_status().json()

    page.goto(origin + "/manage/")
    get("#code").fill(os.environ["FRAME_PASSWORD"])
    get("#enter").click()
    expect(get("#admOverview")).to_be_visible()
    expect(get("#admOverview")).to_contain_text("Billing is off")
    expect(get("#admOverview")).to_contain_text("$0")
    expect(get("#admAdoption")).to_contain_text("3")
    get("#admSession summary").click()
    expect(get("#admExpires")).to_contain_text("session ends")
    page.once("dialog", lambda prompt: prompt.accept())
    get("#admShorten").click()
    expect(get("#admShorten")).to_contain_text("Ends within")
    get("#admSession summary").click()
    fits("overview")
    get("#admCustomersTab").click()
    rows = get("#admList article")
    expect(rows).to_have_count(3)
    get("#admFind").fill("West")
    expect(rows).to_have_count(2)
    get("#admStatus").select_option("personal")
    expect(rows).to_have_count(1)
    expect(rows).to_contain_text("0196")
    get("#admStatus").select_option("all")
    get("#admFind").fill("0195")
    expect(rows).to_have_count(1)
    fits("directory")
    rows.get_by_role("button", name=re.compile("View")).click()
    expect(get("#admDetail")).to_contain_text("Lobby")
    expect(get("#admDetail")).to_contain_text("0195")
    assert not get("#admDetail sample").count()
    fits("customer")

    def change(action, cancel=False):
        get("#admDetail").get_by_role("button", name=action, exact=True).click()
        expect(get("#admConfirm")).to_contain_text("0195")
        get("#admCancel" if cancel else "#admApply").click()
        expect(get("#admConfirm")).to_be_hidden()

    change("Hold sign-in", cancel=True)
    assert not details()["held"]
    # Keep this household selected while the outcome of the write is unknown.
    pending = []
    page.route("**"+selected+"/hold", lambda route: pending.append(route), times=1)
    with page.expect_request("**"+selected+"/hold"):
        change("Hold sign-in")
    expect(get("#admReturn")).to_be_disabled()
    pending.pop().continue_()
    expect(get("#admDetail")).to_contain_text("Restore sign-in")
    expect(get("#admReturn")).to_be_enabled()
    assert details()["held"]
    get("#admEnrollTab").click()
    expect(get('#list [data-invite="'+homes[1]["id"]+'"]')).to_be_hidden()
    get("#admCustomersTab").click()
    assert api.get("/manage/account", headers=first).status_code == 403
    api.get("/manage/account", headers=second).raise_for_status()
    api.get("/manage/slides", headers=tv).raise_for_status()
    change("Restore sign-in")
    expect(get("#admDetail")).to_contain_text("Hold sign-in")
    api.get("/manage/account", headers=first).raise_for_status()
    change("Pause this TV")
    expect(get("#admDetail")).to_contain_text("Resume this TV")
    assert details()["screens"][0]["admin_paused"]
    change("Resume this TV")
    expect(get("#admDetail")).to_contain_text("Pause this TV")
    assert not details()["screens"][0]["admin_paused"]
    get("#admNote").fill("Test only <sample>")
    get("#admSaveNote").click()
    expect(get("#admNotes")).to_contain_text("Test only <sample>")
    assert details()["notes"][0]["text"] == "Test only <sample>"
    assert get("#admNotes sample").count() == 0
    # Another browser writes a note while the operator is typing.
    api.post(selected+"/notes", headers=admin,
             json=dict(text="Prior edit", revision=details()["revision"])).raise_for_status()
    get("#admNote").fill("Keep this draft")
    get("#admSaveNote").click()
    expect(get("#admFeedback")).to_contain_text("record changed")
    expect(get("#admNotes")).to_contain_text("Prior edit")
    expect(get("#admNote")).to_have_value("Keep this draft")
    # A network failure during a refresh must not destroy the only copy.
    page.route("**"+selected, lambda route: route.fulfill(status=503, json={}), times=1)
    get("#admReloadOne").click()
    expect(get("#admFeedback")).to_contain_text("Couldn’t read")
    get("#admReloadOne").click()
    expect(get("#admNote")).to_have_value("Keep this draft")
    get("#admNote").fill("")
    get("#admDetail").get_by_role("button", name="Manage plan").click()
    selected_plan = get('#planRows [data-home="'+homes[1]["id"]+'"] button')
    expect(selected_plan).to_be_focused()
    selected_plan.click()
    get("#nextPlan").select_option("family_plus")
    get("#confirmPlan").click()
    expect(get("#admDetail")).to_contain_text("Family Plus")
    get("#planAdmin summary").click()
    get("#admActivityTab").click()
    expect(get("#admHistory")).to_contain_text("TV resumed")
    expect(get("#admHistory")).not_to_contain_text("Test only")
    fits("activity")
    get("#admCostsTab").click()
    expect(get("#costReport")).to_be_visible()
    assert get(".costPanel").first.bounding_box()["width"] > 0
    fits("costs")
    page.set_viewport_size({"width": 1280, "height": 980})
    assert get(".costPanel").nth(0).bounding_box()["y"] == get(".costPanel").nth(1).bounding_box()["y"]
    get("#costRefresh").click()
    expect(get("#costAccount")).to_contain_text("Not configured")
    get("#costEdit").click()
    expect(get("#costDialog")).to_be_visible()
    get("#costBudget").fill("12.34")
    get("#costAdd").click()
    get("#costReceipts [name=amount]").fill("0.79")
    fits("receipt")
    get("#costSave").click()
    expect(get("#costDialog")).to_be_hidden()
    expect(get("#costReport")).to_contain_text("12.34")
    expect(get("#costLedger")).to_contain_text("$0.79")
    get("#admOverviewTab").click()
    expect(get("#admSpend")).to_contain_text("$12.34")
    get("#admLedger").click()
    get("#costEdit").click()
    # A stale cost form must not erase the other operator's receipt.
    live = api.get("/manage/admin/costs", headers=admin).raise_for_status().json()["months"][0]
    live["book"]["settings"]["budget"] = 13.45
    api.put("/manage/admin/costs/"+live["month"], headers=admin, json=live["book"]).raise_for_status()
    get("#costBudget").fill("22")
    get("#costSave").click()
    expect(get("#costProblem")).to_contain_text("changed")
    get("#costCancel").click()
    get("#costReload").click()
    expect(get("#costReport")).to_contain_text("$13.45")
    # A stalled save cannot trap the dashboard in the modal or trigger an automatic retry.
    page.clock.install()
    page.route("**/manage/admin/costs/"+live["month"], lambda route: pending.append(route), times=1)
    get("#costEdit").click()
    with page.expect_request("**/manage/admin/costs/"+live["month"]):
        get("#costSave").click()
    page.clock.fast_forward(30000)
    expect(get("#costProblem")).to_contain_text("unconfirmed")
    expect(get("#costSave")).to_be_disabled()
    page.keyboard.press("Escape")
    expect(get("#costDialog")).to_be_hidden()
    pending.pop().abort()
    get("#costReload").click()
    expect(get("#costReport")).to_contain_text("$13.45")
    get("#admOverviewTab").click()
    get("#admNumbers").click()
    expect(get("#inventory")).to_be_visible()
    expect(get("#reserve")).to_be_visible()
    get("#enrollJump").click()
    expect(get("#name")).to_be_focused()
    fits("enroll")
    get("#admCustomersTab").click()
    get("#mine").click()
    expect(get("#admDesk")).to_be_hidden()
    expect(get("#admDetail")).to_be_empty()
    expect(get("#admList")).to_be_empty()
    expect(get("#admHistory")).to_be_empty()
    expect(get("#planRows")).to_be_empty()
    get("#organize").click()
    expect(get("#admOverview")).to_be_visible()
    get("#admCustomersTab").click()
    expect(rows).to_have_count(3)
    expect(get("#admFind")).to_have_value("")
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
            with local_app() as (api, *_):
                exercise(browser.new_context(service_workers="block"), api, args.screens)
        finally:
            browser.close()
    print("PASS 4.1 overview, search, access, screen pause, notes, activity, costs and role switching")

"""Compare a Framelee upgrade to a named snapshot. Report counts, never customer data."""
import argparse
from collections import Counter
from contextlib import closing
import io
from itertools import zip_longest
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
from urllib.parse import quote

import httpx
from PIL import Image

from backup_tool import BackupError, GALLERY, REGISTRY, _inventory, _token
from upgrade import snapshot


class Mismatch(Exception):
    """Only fixed, operator-safe text belongs in these errors."""


def require(ok, problem):
    if not ok:
        raise Mismatch(problem)


def readonly(path):
    db = sqlite3.connect(path.as_uri()+"?mode=ro", uri=True, timeout=2)
    db.execute("PRAGMA query_only=ON")
    db.execute("PRAGMA trusted_schema=OFF")
    db.execute("BEGIN")
    return db


def required(db,file):
    names = {t for t, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    core = ({"homes","accounts","sessions","devices","senders","overrides","original_owner"}
            if file==REGISTRY else {"photos","inbox"})
    require(core.issubset(names), "An existing database lacks required tables.")
    return names


def tables(db,file):
    require(db.execute("PRAGMA integrity_check(1)").fetchall()==[("ok",)], "Database integrity check failed.")
    require(db.execute("PRAGMA foreign_key_check").fetchone() is None, "Database reference check failed.")
    names = required(db,file)
    require(all(re.fullmatch(r"[A-Za-z0-9_]+",t) for t in names), "Unexpected table name.")
    return names


def location(root, label):
    require(re.fullmatch(r"before-[a-zA-Z0-9._-]{1,90}",label), "Expected a snapshot folder name.")
    return root / label


def create(root, label):
    """Create a uniquely named local snapshot. Never reuse a compatibility backup."""
    saved = location(root,label)
    require(label not in ("before-portal","before-2.5") and not os.path.lexists(saved),
            "Choose a new snapshot name.")
    for file in _inventory(root):
        if file.endswith(".sqlite"):
            with closing(readonly(root/file)) as db:
                required(db,file)
    token = _token(root/"tv-token").strip().decode("ascii")
    try:
        snapshot(root,token,label.removeprefix("before-"))
    except RuntimeError:
        raise Mismatch("Snapshot failed. Check volume health, free space and active writes.") from None
    return compare(root,label)


def ordered_rows(db, table, layout):
    # WITHOUT ROWID tables use their declared primary key. Only use numeric
    # column positions from table_info so no identifier interpolation is needed.
    sql = db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()[0]
    if re.search(r"\bWITHOUT\s+ROWID\b",sql,re.I):
        keys = sorted((row[5],row[0]+1) for row in layout if row[5])
        require(keys,"No primary key for a table without a row number.")
        order = ",".join(str(column) for _,column in keys)
        return db.execute('SELECT * FROM "'+table+'" ORDER BY '+order)
    return db.execute('SELECT rowid,* FROM "'+table+'" ORDER BY rowid')


def compare(root, label, *, allow_checkins=False):
    """Additive tables are allowed. Compare all previous records including blobs and row order."""
    saved = location(root,label)
    require(not saved.is_symlink() and (saved/"complete").is_file(), "Missing or incomplete snapshot.")
    sources = set(_inventory(saved))
    require(sources==set(_inventory(root)), "Database inventory changed.")
    require(_token(root/"tv-token")==_token(saved/"tv-token"), "Original TV credential changed.")
    counts = Counter()
    added = total = advanced = 0
    for file in sorted(sources - {"tv-token"}):
        with closing(readonly(saved/file)) as old, closing(readonly(root/file)) as live:
            baseline, current = tables(old,file), tables(live,file)
            if file==REGISTRY:
                registered = {row[0] for row in old.execute("SELECT id FROM homes")}
                folders = {match[1] for name in sources if (match := GALLERY.fullmatch(name))}
                require(registered==folders, "A gallery folder does not match its registered household.")
                if "household_plans" not in baseline and "household_plans" in current:
                    # This is the first release with plans. Every previous household
                    # must be protected, including families awaiting activation.
                    protected = {row[0] for row in live.execute(
                        "SELECT home FROM household_plans WHERE grandfathered=1")}
                    require(protected == registered | {"original"},
                            "Existing household plan protection is incomplete.")
            require(baseline.issubset(current), "An existing table is missing.")
            added += len(current-baseline)
            total += len(baseline)
            for table in sorted(baseline):
                schema = 'PRAGMA table_info("'+table+'")'
                layout = old.execute(schema).fetchall()
                require(layout==live.execute(schema).fetchall(),
                        "An existing table layout changed.")
                checkins = (allow_checkins and file != REGISTRY and table == "screen_seen"
                            and [col[1] for col in layout] == ["id","seen","platform"])
                for before, after in zip_longest(ordered_rows(old,table,layout),ordered_rows(live,table,layout)):
                    if before != after:
                        # Keep rowid, screen ID and platform exact. New, removed
                        # or reordered rows must still stop this comparison.
                        require(checkins and before and after and len(before)==len(after)==4
                                and before[:2]==after[:2] and before[3]==after[3]
                                and type(before[2]) is type(after[2]) is int and before[2]<after[2],
                                "Existing records changed. Check for normal activity before taking action.")
                        advanced += 1
                    counts[table] += 1
    require(counts["homes"]+3==len(sources), "Registered household count does not match the volume.")
    return dict(databases=len(sources)-1, previous_tables=total, new_tables=added,
                previous_rows=sum(counts.values()), households=1+counts["homes"],
                photos=counts["photos"]+counts["business_photos"],
                removed=counts["removed"]+counts["business_removed"],
                pending=counts["review_queue"], accounts=counts["accounts"], sessions=counts["sessions"],
                pairings=counts["devices"], original_tv=True, advanced_checkins=advanced)


def check_plans(data, homes):
    """Verify household coverage and return only aggregate, non-customer information."""
    from pilot.plans import CATALOG

    rows = data["homes"]
    require(data.get("billing_enabled") is False and data.get("complete") is True and len(rows) == len(homes),
            "Billing or plan coverage requires review.")
    for plan, home in zip(rows, homes):
        require(plan.get("home") == home["id"] and not plan.get("unavailable")
                and plan.get("plan") in CATALOG and plan.get("billing_enabled") is False
                and type(plan.get("photos")) is int and plan["photos"] >= 0
                and plan.get("tvs") == home["paired"]
                and type(plan.get("grandfathered")) is bool
                and (home["id"] != "original" or plan["grandfathered"]),
                "A household plan or usage measurement could not be verified.")
    return dict(plans=len(rows), grandfathered=sum(p["grandfathered"] for p in rows),
                billing_enabled=False)


def check_admin(get, homes, plans):
    """Read only. Never refresh the provider, modify a customer or display private fields."""
    rows = get("/manage/admin/customers").json()["homes"]
    require(len(rows) == len(homes), "Dashboard and registry counts disagree.")
    held = pauses = 0
    for row, home, plan in zip(rows, homes, plans["homes"]):
        require(row["id"] == home["id"] and row["available"] and row["paired"] == home["paired"]
                and row["mode"] == home["mode"] and row["plan"] == plan["plan"]
                and row["grandfathered"] == plan["grandfathered"],
                "Customer details disagree with the household or plan.")
        detail = get("/manage/admin/customers/" + quote(home["id"],safe="")).json()
        require(detail["id"] == home["id"] and detail["available"] and detail["held"] == row["held"]
                and len(detail["screens"]) == row["screen_count"]
                and sum(s["can_pause"] for s in detail["screens"]) == row["paired"],
                "Could not verify customer TV coverage.")
        held += int(row["held"])
        pauses += sum(s["admin_paused"] for s in detail["screens"])
    costs = get("/manage/admin/costs").json()
    require(costs.get("billing_enabled") is False and len(costs["months"]) == 2
            and costs["summary"]["currency"] == "USD"
            and costs["summary"]["month"] == costs["months"][0]["month"]
            and all(len(month["usage"]["homes"]) == len(rows) for month in costs["months"]),
            "Cost tracking coverage or billing requires review.")
    require(isinstance(get("/manage/admin/history?limit=1").json()["events"], list),
            "Could not read activity.")
    return dict(admin_customers=len(rows), owner_holds=held, admin_pauses=pauses, cost_months=len(costs["months"]))


def check_sms(state, auto_invites):
    """The 4.2 release must remain unable to text, even if the admin pause changes."""
    require(auto_invites is False and all(state.get(name) is False for name in
            ("ready","released","configured","invitations")), "System SMS must stay locked.")
    return dict(sms_released=state["released"], sms_ready=state["ready"], sms_paused=state["settings"]["paused"],
                sms_attempts=state["month"]["attempted"], sms_reserved_cents=state["month"]["reserved_cents"],
                sms_subscriptions=state["subscribed"])


def cost_status(homes):
    """Exercise provider GETs without saving a snapshot, amounts or identifiers."""
    import asyncio
    from pilot import costs, links, operations

    _, domain = links.addresses(os.getenv("RAILWAY_PUBLIC_DOMAIN", "").strip(), integrated=True)
    stamp = costs.now()
    (current, _), (previous, _) = operations.reporting_months(stamp)
    results = asyncio.run(costs.check_provider(stamp, {h["number"] for h in homes}, domain))
    return dict(balance=results[current, "balance"].status, inventory=results[current, "inventory"].status,
                messaging_current=results[current, "messaging"].status,
                messaging_previous=results[previous, "messaging"].status)


def service(client, root, households, verify_messaging=False, verify_costs=False):
    """Only the local running app. Avoid feed requests, which count as real TV check-ins."""
    from pilot import business, slides

    admin = {"Authorization":"Bearer "+os.environ["FRAME_PASSWORD"].strip()}
    tv = {"Authorization":"Bearer "+(root/"tv-token").read_text().strip()}

    def get(path, headers=admin, method="GET"):
        result = client.request(method,path,headers=headers)
        require(result.status_code==200,"A local service check did not succeed.")
        return result

    def decode(result):
        require(result.headers.get("content-type")=="image/jpeg","Expected a JPEG response.")
        with Image.open(io.BytesIO(result.content), formats=["JPEG"]) as image:
            image.load()
            return image.size

    for path in ("/health","/manage/health"):
        health = get(path,{}).json()
        require(health["ok"] and health["edition"]==business.EDITION, "Unexpected running version.")
    account = get("/manage/account").json()
    homes = account["homes"]
    sms_report = check_sms(get("/manage/admin/messaging").json(), account["sms"])
    require(len(homes)==households and homes[0]["id"]=="original","Households unavailable.")
    plan_data = get("/manage/plans").json()
    plan_report = check_plans(plan_data, homes)
    admin_report = check_admin(get, homes, plan_data)
    require(dict(get("/manage/plan").json(), home="original") == plan_data["homes"][0],
            "The original family plan does not match the administrator view.")
    operations = get("/manage/operations").json()
    require(len(operations["frames"])==households and all(f["status"]=="ok" for f in operations["frames"]),
            "A frame is unavailable.")
    collection = get("/manage/archive").json()["photos"]
    require(len(collection)==homes[0]["photos"],"Original gallery size changed.")
    for item in collection:
        decode(get("/manage/archive/"+quote(item["id"],safe="")))
    screen = get("/manage/displays/preview?screen=legacy").json()["photos"]
    for item in screen:
        decode(get("/image/"+quote(item["id"],safe=""),tv))
    if screen:
        key = quote(screen[0]["id"],safe="")
        require(decode(get("/slide/"+key,tv))==slides.SIZE,"Unexpected TV render size.")
    report = dict(edition=business.EDITION, archive_verified=len(collection), tv_images=len(screen),
                  rendered=int(bool(screen)), frames_available=len(homes), **plan_report, **admin_report, **sms_report)
    if verify_messaging:
        result = get("/manage/inventory/check",method="POST").json()
        report.update(eligible=int(result["eligible"]),available=int(result["available"]))
    if verify_costs:
        report["cost_sources"] = cost_status(homes)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", help="A before-* folder inside FRAME_DIR")
    parser.add_argument("--create",action="store_true",help="Create and verify a new local snapshot")
    parser.add_argument("--allow-checkins",action="store_true",
                        help="On recheck, count newer timestamps for identical existing screens")
    parser.add_argument("--service",action="store_true",help="Check the running local service and original TV images")
    parser.add_argument("--telnyx",action="store_true",help="Also verify configured messaging inventory (read only)")
    parser.add_argument("--costs",action="store_true",help="Read Telnyx cost source statuses without saving data")
    args = parser.parse_args()
    if args.telnyx and not args.service:
        parser.error("--telnyx requires --service")
    if args.costs and not args.service:
        parser.error("--costs requires --service")
    if args.create and args.allow_checkins:
        parser.error("--create always requires an exact match")
    try:
        root = Path(os.environ["FRAME_DIR"]).resolve(strict=True)
        result = create(root,args.snapshot) if args.create else compare(root,args.snapshot,allow_checkins=args.allow_checkins)
        if args.service:
            port = int(os.environ.get("PORT","8787"))
            require(0<port<65536,"Unexpected service port.")
            with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False,
                              follow_redirects=False, timeout=25) as client:
                result.update(service(client,root,result["households"],args.telnyx,args.costs))
        print(json.dumps(result,sort_keys=True))
        return 0
    except (Mismatch,BackupError) as failure:
        print(str(failure),file=sys.stderr)
    except (OSError,sqlite3.Error,ValueError,KeyError,IndexError,TypeError,httpx.HTTPError,Image.DecompressionBombError):
        print("Release verification could not complete. Check the volume, service and configuration.",file=sys.stderr)
    return 1


if __name__=="__main__":
    sys.exit(main())

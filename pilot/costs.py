"""Private operating costs. No billing or changes to lines, plans or galleries."""
import asyncio
import os
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Annotated, Literal

import httpx
from fastapi import HTTPException, Request
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

if __package__:
    from . import admin_history, inventory, operations
else:
    import admin_history, inventory, operations


def now():
    return int(time.time())


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS cost_months(
        month TEXT PRIMARY KEY NOT NULL, saved_at INTEGER NOT NULL, book TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS cost_provider(
        month TEXT NOT NULL, kind TEXT NOT NULL, checked_at INTEGER NOT NULL, result TEXT NOT NULL,
        PRIMARY KEY(month, kind))""")


def money(value):
    # Exact addition for sub-cent rates. Convert to JSON numbers only at the edge.
    return Decimal(str(value))


def precision(value):
    if money(value).as_tuple().exponent < -6:
        raise ValueError("Use at most six decimal places.")
    return value


Amount = Annotated[float, Field(ge=0, le=1_000_000, allow_inf_nan=False), AfterValidator(precision)]
SERVICES = ("lines", "messaging", "hosting")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Settings(Strict):
    line: Amount
    part: Amount
    carrier: Amount | None
    hosting: Amount | None
    budget: Amount
    reserve: Amount


class Receipt(Strict):
    kind: Literal["lines", "messaging", "hosting", "one_off", "processing", "funding", "credit"]
    amount: Amount
    received: str = Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")

    @field_validator("received")
    @classmethod
    def check_date(cls, value):
        date.fromisoformat(value)
        return value


class Book(Strict):
    revision: int = Field(ge=0, lt=2**53)
    settings: Settings
    entries: list[Receipt] = Field(max_length=60)

    @model_validator(mode="after")
    def monthly_totals(self):
        for kind in SERVICES:
            if sum(e.kind == kind for e in self.entries) > 1:
                raise ValueError("Only one confirmed monthly total per service.")
        return self


def ledger(db, month):
    row = db.execute("SELECT saved_at, book FROM cost_months WHERE month=?", (month,)).fetchone()
    if row:
        return row[0], Book.model_validate_json(row[1])
    return None, Book(revision=0, entries=[], settings=Settings(
        line=1.10, part=.005, carrier=None, hosting=None, budget=10, reserve=0))


class Snapshot(Strict):
    """Only these aggregate fields may be saved or returned to the operator."""
    status: Literal["ok", "unconfigured", "unchecked", "timeout", "denied", "limited",
                    "unavailable", "mismatch", "invalid", "currency", "not_started"]
    amount: float | None = Field(default=None, allow_inf_nan=False)
    records: int | None = None
    start: int | None = None
    end: int | None = None
    eligible: int | None = None
    assigned: int | None = None
    spares: int | None = None


def provider_rows(db, month):
    rows = {k: dict(status="unchecked", checked_at=None) for k in ("balance", "inventory", "messaging")}
    for kind, checked_at, result in db.execute(
            "SELECT kind,checked_at,result FROM cost_provider WHERE month=?", (month,)):
        if kind in rows:
            rows[kind] = dict(Snapshot.model_validate_json(result).model_dump(exclude_none=True),
                              checked_at=checked_at)
    return rows


BASE = "https://api.telnyx.com/v2"
CHECK_SECONDS = 7


async def fetch(client, path, **params):
    response = await client.get(BASE + path, params=params)
    return response.raise_for_status().json(parse_float=Decimal)


async def bounded(check):
    # Never return exception text, raw response data or a profile URL.
    try:
        return await asyncio.wait_for(check, timeout=CHECK_SECONDS)
    except (TimeoutError, httpx.TimeoutException):
        return Snapshot(status="timeout")
    except httpx.HTTPStatusError as exc:
        return Snapshot(status={401: "denied", 403: "denied", 429: "limited"}.get(
            exc.response.status_code, "unavailable"))
    except httpx.HTTPError:
        return Snapshot(status="unavailable")
    except (ValueError, KeyError, TypeError, AttributeError, InvalidOperation, OverflowError):
        return Snapshot(status="invalid")


def usd(value, *, signed=False):
    amount = money(value)
    if not amount.is_finite() or abs(amount) > 10**9 or (amount < 0 and not signed):
        raise ValueError
    return float(amount.quantize(Decimal(".000001"), rounding=ROUND_HALF_UP))


async def balance(client):
    data = (await fetch(client, "/balance"))["data"]
    if data["currency"] != "USD":
        return Snapshot(status="currency")
    return Snapshot(status="ok", amount=usd(data["balance"], signed=True))


async def numbers(client, profile, domain, assigned):
    if not domain or not re.fullmatch(r"[a-zA-Z0-9-]{1,80}", profile):
        return Snapshot(status="unconfigured")
    path = "/messaging_profiles/" + profile
    info = (await fetch(client, path))["data"]
    if (info.get("enabled") is not True or info.get("webhook_url") != "https://" + domain + "/telnyx"
            or str(info.get("webhook_api_version")) != "2"):
        return Snapshot(status="mismatch")
    eligible = set()
    seen = set()
    total_pages = None
    for page in range(1, 26):
        body = await fetch(client, path + "/phone_numbers", **{"page[number]": page, "page[size]": 20})
        items, meta = body["data"], body["meta"]
        pages = meta["total_pages"]
        if (type(pages) is not int or not 0 <= pages <= 25 or not isinstance(items, list)
                or meta.get("page_number", page) != page or (pages == 0 and items)
                or (total_pages is not None and total_pages != pages) or (pages > 1 and not items)):
            raise ValueError
        total_pages = pages
        for item in items:
            # Missing eligibility fields or a changing page can make a spare
            # disappear. Fail this check instead of reporting a false zero.
            identifier = item["phone_number"]
            if (not isinstance(identifier, str) or not identifier or identifier in seen
                    or not isinstance(item["country_code"], str) or not isinstance(item["features"], dict)
                    or "mms" not in item["features"]):
                raise ValueError
            mms = item["features"]["mms"]
            if mms is not None and (not isinstance(mms, dict) or type(mms.get("domestic_two_way")) is not bool):
                raise ValueError
            seen.add(identifier)
            number = inventory.eligible_number(item, profile)
            if number:
                eligible.add(number)
        if page >= pages:
            if meta.get("total_results", len(seen)) != len(seen):
                raise ValueError
            return Snapshot(status="ok", eligible=len(eligible), spares=len(eligible - assigned),
                            assigned=len(assigned))
    raise ValueError


def iso(stamp):
    return datetime.fromtimestamp(stamp, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


async def messaging(client, start, end):
    if start == end:
        return Snapshot(status="not_started")
    body = await fetch(client, "/usage_reports/summary", start_date=iso(start), end_date=iso(end))
    meta, rows = body["meta"], body["data"]
    # Telnyx widens the exclusive end to a whole UTC hour. Check both
    # boundaries before ascribing anything to a particular month.
    rounded = ((end + 3599) // 3600) * 3600
    if (datetime.fromisoformat(meta["start_time"]) != datetime.fromtimestamp(start, timezone.utc)
            or datetime.fromisoformat(meta["end_time"]) != datetime.fromtimestamp(rounded, timezone.utc)
            or not isinstance(rows, list) or any(not isinstance(r["product"], str) for r in rows)):
        raise ValueError
    selected = [r for r in rows if r["product"] == "messaging"]
    if not selected:
        # The documented response omits products that had no usage.
        return Snapshot(status="ok", records=0, amount=0, start=start, end=rounded)
    row, = selected
    count = row["record_count"]
    if type(count) is not int or not 0 <= count < 2**53 or not row["costs"]:
        raise ValueError
    if any(c["currency"] != "USD" for c in row["costs"]):
        return Snapshot(status="currency")
    cost, = row["costs"]
    return Snapshot(status="ok", amount=usd(cost["amount"]), records=count, start=start, end=rounded)


async def check_provider(stamp, assigned, domain):
    (current, start), (previous, before) = operations.reporting_months(stamp)
    keys = [(current, "balance"), (current, "inventory"), (current, "messaging"), (previous, "messaging")]
    key = os.getenv("TELNYX_API_KEY", "").strip()
    profile = os.getenv("TELNYX_MESSAGING_PROFILE_ID", "").strip()
    if (not key or not key.isascii() or not key.isprintable() or " " in key or key.startswith(("'", '"'))
            or key == os.getenv("TELNYX_PUBLIC_KEY", "").strip()):
        return dict.fromkeys(keys, Snapshot(status="unconfigured"))
    async with httpx.AsyncClient(timeout=4, follow_redirects=False, trust_env=False,
                                 headers={"Authorization": "Bearer " + key}) as client:
        checks = (balance(client), numbers(client, profile, domain, assigned),
                  messaging(client, start, stamp), messaging(client, before, start))
        return dict(zip(keys, await asyncio.gather(*(bounded(c) for c in checks))))


def homes(db, original):
    result = [tuple(row) for row in db.execute("SELECT id,name,number FROM homes ORDER BY rowid")]
    if original is not None:
        result.insert(0, ("original", "My family", original.config["number"]))
    return result


def counters(gallery_for, home, stamp):
    try:
        with operations.reader(gallery_for(home).db, time.monotonic() + .4) as db:
            return operations.usage_history(db, stamp)
    except (OSError, sqlite3.Error, KeyError):
        return None


def activity(frames, month, start, settings):
    # A captured inbound message is a one-part planning proxy. Attachments,
    # photos and sender details have no place in this calculation.
    rate = money(settings.part) + money(settings.carrier or 0)
    rows = []
    for key, name, history in frames:
        counts = history and history["months"].get(month)
        messages = counts["personal_messages"] + counts["guest_messages"] if counts else None
        since = history["since"] if history else None
        rows.append(dict(home=key, name=name, messages=messages, since=since,
                         partial=messages is not None and since > start,
                         estimate=messages * rate if messages is not None else None))
    tracked = [r["messages"] for r in rows if r["messages"] is not None]
    return dict(homes=rows, reporting=len(tracked), partial=sum(r["partial"] for r in rows),
                messages=sum(tracked) if tracked else None, estimate=sum(tracked) * rate if tracked else None)


def subtotal(amounts):
    known = [a for a in amounts if a is not None]
    return sum(known) if known else None


def monthly(month, start, saved, book, provider, frames, local_spares, stamp, current_start):
    settings = book.settings
    usage = activity(frames, month, start, settings)
    current = start == current_start
    lines = provider["inventory"]
    meter = provider["messaging"]
    assigned = len(frames) if current else lines.get("assigned")
    if current and lines.get("assigned", assigned) != assigned:
        # A newly enrolled home could have consumed a previously available line.
        lines = provider["inventory"] = dict(status="mismatch", checked_at=lines["checked_at"])
    spares = lines.get("spares", local_spares if current and local_spares else None)
    count = (assigned or 0) + (spares or 0)
    renewal = count * money(settings.line) if count or lines["status"] == "ok" else None
    spare_cost = spares * money(settings.line) if spares is not None else None
    estimates = dict(lines=renewal, messaging=usage["estimate"],
                     hosting=money(settings.hosting) if settings.hosting is not None else None)
    totals = {}
    for entry in book.entries:
        totals[entry.kind] = totals.get(entry.kind, 0) + money(entry.amount)
    costs = {}
    for kind in SERVICES:
        amount, source = estimates[kind], "estimate"
        if kind in totals:
            amount, source = totals[kind], "receipt"
        elif kind == "messaging" and meter["status"] == "ok":
            amount, source = money(meter["amount"]), "telnyx"
        costs[kind] = dict(amount=amount, source=source if amount is not None else "unknown")
    # A deposit/credit changes a balance. It is neither revenue nor another
    # operating expense. The latest account balance already reflects postings.
    direct = [totals.get("one_off"), totals.get("processing")]
    total = subtotal(direct + [costs[k]["amount"] for k in SERVICES])
    confirmed = subtotal(direct + [totals.get(k) for k in SERVICES])
    unknown = [kind for kind in SERVICES if costs[kind]["source"] == "unknown"]
    if costs["lines"]["source"] == "estimate":
        if (lines["status"] != "ok" or lines["eligible"] != count
                or (stamp if current else current_start) - lines["checked_at"] > 86400):
            unknown.append("inventory")
    if costs["messaging"]["source"] == "estimate":
        if settings.carrier is None:
            unknown.append("carrier")
        if usage["partial"] or usage["reporting"] < len(frames):
            unknown.append("coverage")
    if costs["messaging"]["source"] == "telnyx":
        if (current and stamp - meter["checked_at"] > 86400) or (
                not current and meter["checked_at"] < current_start):
            unknown.append("stale")
    return dict(month=month, saved_at=saved, book=book, provider=provider, usage=usage, **costs,
                assigned=assigned, spares=spares, renewal=renewal, spare_cost=spare_cost,
                confirmed=confirmed, total=total, remaining=money(settings.budget)-total if total is not None else None,
                partial=bool(unknown), gaps=unknown, estimated=any(v["source"] == "estimate" for v in costs.values()),
                **{kind: totals.get(kind) for kind in ("one_off", "processing", "funding", "credit")})


def summary(current, stamp):
    provider = current["provider"]
    settings = current["book"].settings
    balance = provider["balance"].get("amount")
    lines = provider["inventory"]
    renewal = current["renewal"]
    headroom = None
    alerts = []
    if current["remaining"] is not None and current["remaining"] <= 0:
        alerts.append("Tracked costs have reached the monthly budget.")
    balance_fresh = balance is not None and 0 <= stamp - provider["balance"]["checked_at"] <= 86400
    lines_fresh = lines["status"] == "ok" and 0 <= stamp - lines["checked_at"] <= 86400
    if (balance is not None and not balance_fresh) or (lines["status"] == "ok" and not lines_fresh):
        alerts.append("Refresh Telnyx to check the balance and renewal estimate.")
    if lines["status"] == "ok" and lines["eligible"] != current["assigned"] + lines["spares"]:
        alerts.append("Some assigned lines are missing from the eligible Telnyx numbers.")
    elif balance_fresh and lines_fresh:
        headroom = money(balance) - renewal
        if headroom < money(settings.reserve):
            alerts.append("The estimated line renewal would leave less than your reserve.")
    if current["partial"]:
        alerts.append("Costs are incomplete. Review the missing amounts.")
    return dict(month=current["month"], currency="USD", total=current["total"],
                budget=settings.budget, remaining=current["remaining"], balance=balance,
                renewal=renewal, headroom=headroom, updated_at=provider["balance"]["checked_at"],
                eligible=lines.get("eligible"), spares=lines.get("spares"), partial=current["partial"],
                estimated=current["estimated"], alerts=alerts)


def mount(app, registry, operator, identify, gallery_for, original, webhook_domain):
    checking = threading.Lock()

    @contextmanager
    def records(request, write=False):
        try:
            with registry() as db:
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                if identify(db, request)[0] != "admin":
                    raise HTTPException(403)
                yield db
        except (sqlite3.Error, ValidationError):
            raise HTTPException(503, "Costs are temporarily unavailable.") from None

    def report(request):
        stamp = now()
        periods = operations.reporting_months(stamp)
        with records(request) as db:
            registered = homes(db, original)
            reserved = original.config["number"] if original is not None else None
            local_spares = len(inventory.available(db, reserved))
            data = [(month, start, *ledger(db, month), provider_rows(db, month)) for month, start in periods]
        # Release the registry before any gallery read or external request.
        frames = [(key, name, counters(gallery_for, key, stamp)) for key, name, _ in registered]
        months = [monthly(*row, frames, local_spares, stamp, periods[0][1]) for row in data]
        # A login can be replaced while waiting for a gallery. Recheck against
        # a fresh registry snapshot before returning private account figures.
        with records(request):
            return dict(months=months, sampled_at=stamp, summary=summary(months[0], stamp), billing_enabled=False)

    @app.get("/admin/costs")
    def read(request: Request, _=operator):
        return report(request)

    @app.put("/admin/costs/{month}")
    def save(request: Request, month: str, body: Book, _=operator):
        with records(request, write=True) as db:
            stamp = now()
            if month not in dict(operations.reporting_months(stamp)):
                raise HTTPException(422, "Choose this month or the previous UTC month.")
            if any(e.received > iso(stamp)[:10] for e in body.entries):
                raise HTTPException(422, "Check the receipt date.")
            _, previous = ledger(db, month)
            if previous.revision != body.revision:
                raise HTTPException(409, "Costs changed. Reload and review the saved month.")
            if body != previous:
                body.revision += 1
                db.execute("""INSERT INTO cost_months VALUES(?,?,?)
                              ON CONFLICT(month) DO UPDATE SET saved_at=excluded.saved_at,book=excluded.book""",
                           (month, stamp, body.model_dump_json()))
                admin_history.record(db, None, "Updated cost records", month)
        return report(request)

    @app.post("/admin/costs/refresh")
    def refresh(request: Request, _=operator):
        if not checking.acquire(blocking=False):
            raise HTTPException(429, "A Telnyx check is already running.")
        try:
            with records(request) as db:
                assigned = {row[2] for row in homes(db, original)}
            stamp = now()
            results = asyncio.run(check_provider(stamp, assigned, webhook_domain))
            with records(request, write=True) as db:
                if assigned != {row[2] for row in homes(db, original)}:
                    raise HTTPException(409, "Line assignments changed. Check Telnyx again.")
                for (month, kind), result in results.items():
                    db.execute("""INSERT INTO cost_provider VALUES(?,?,?,?)
                                  ON CONFLICT(month,kind) DO UPDATE SET
                                  checked_at=excluded.checked_at,result=excluded.result""",
                               (month, kind, stamp, result.model_dump_json(exclude_none=True)))
                admin_history.record(db, None, "Checked Telnyx costs", iso(stamp)[:7])
            return report(request)
        finally:
            checking.release()

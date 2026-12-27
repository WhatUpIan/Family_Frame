"""Read-only Telnyx discovery and transaction-safe local allocation."""
import os
import re

import httpx
from fastapi import HTTPException


def configured():
    return bool(os.getenv("TELNYX_API_KEY","").strip() and os.getenv("TELNYX_MESSAGING_PROFILE_ID","").strip())


def discover(domain):
    profile = os.environ["TELNYX_MESSAGING_PROFILE_ID"].strip()
    if not domain or not re.fullmatch(r"[a-zA-Z0-9-]{1,80}",profile):
        raise HTTPException(409,"Check the messaging profile ID and Railway domain.")
    base = "https://api.telnyx.com/v2/messaging_profiles/"+profile
    result = set()
    try:
        with httpx.Client(timeout=6,headers={"Authorization":"Bearer "+os.environ["TELNYX_API_KEY"].strip()}) as client:
            info = client.get(base).raise_for_status().json()["data"]
            if (info.get("enabled") is not True or info.get("webhook_url") != "https://"+domain+"/telnyx"
                    or str(info.get("webhook_api_version")) != "2"):
                raise HTTPException(409,"Choose an enabled profile with this server’s v2 /telnyx webhook.")
            for page in range(1,11):
                body = client.get(base+"/phone_numbers",params={"page[number]":page,"page[size]":50}).raise_for_status().json()
                for item in body["data"]:
                    number = item.get("phone_number") or ""
                    mms = (item.get("features") or {}).get("mms") or {}
                    if (item.get("country_code")=="US" and re.fullmatch(r"\+1[2-9][0-9]{9}",number)
                            and item.get("messaging_profile_id",profile)==profile
                            and mms.get("domestic_two_way") is True):
                        result.add(number)
                if page >= int(body.get("meta",{}).get("total_pages",1)):
                    break
    except (httpx.HTTPError, KeyError, ValueError, AttributeError, TypeError):
        raise HTTPException(502,"Could not verify Telnyx inventory. Check the API key and messaging profile.")
    return result


def available(db, reserved, candidates=None):
    pool = {r[0] for r in db.execute("SELECT number FROM spare_numbers")} if candidates is None else set(candidates)
    pool.discard(reserved)
    pool.difference_update(r[0] for r in db.execute("SELECT number FROM homes"))
    return sorted(pool)

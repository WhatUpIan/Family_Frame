"""Read-only Telnyx discovery and transaction-safe local allocation."""
import os
import re

import httpx
from fastapi import HTTPException


def configured():
    return bool(os.getenv("TELNYX_API_KEY","").strip() and os.getenv("TELNYX_MESSAGING_PROFILE_ID","").strip())


def eligible_number(item, profile):
    """Use exactly the same two-way US MMS criteria for costs and enrollment."""
    number = item.get("phone_number") or ""
    mms = (item.get("features") or {}).get("mms") or {}
    if (item.get("country_code") == "US" and re.fullmatch(r"\+1[2-9][0-9]{9}", number)
            and item.get("messaging_profile_id", profile) == profile
            and mms.get("domestic_two_way") is True):
        return number
    return None


def discover(domain):
    if not configured():
        raise HTTPException(409,"Set TELNYX_API_KEY and TELNYX_MESSAGING_PROFILE_ID in Railway and deploy.")
    key = os.environ["TELNYX_API_KEY"].strip()
    if key == os.getenv("TELNYX_PUBLIC_KEY","").strip():
        raise HTTPException(409,"The API key matches the webhook public key. Set TELNYX_API_KEY to a private Telnyx v2 API key.")
    if not key.isascii() or not key.isprintable() or " " in key or key.startswith(('"', "'")):
        raise HTTPException(409,"Paste only the private v2 key into TELNYX_API_KEY, without quotes, spaces or a Bearer prefix.")
    profile = os.environ["TELNYX_MESSAGING_PROFILE_ID"].strip()
    if not domain or not re.fullmatch(r"[a-zA-Z0-9-]{1,80}",profile):
        raise HTTPException(409,"Check the messaging profile ID and Railway domain.")
    base = "https://api.telnyx.com/v2/messaging_profiles/"+profile
    result = set()
    step = "messaging profile"
    try:
        with httpx.Client(timeout=12,headers={"Authorization":"Bearer "+key}) as client:
            info = client.get(base).raise_for_status().json()["data"]
            if info.get("enabled") is not True:
                raise HTTPException(409,"Telnyx reports the selected messaging profile is disabled. Check its ID and status.")
            if info.get("webhook_url") != "https://"+domain+"/telnyx":
                raise HTTPException(409,"The profile’s inbound webhook does not match https://"+domain+"/telnyx. Verify the profile ID first.")
            if str(info.get("webhook_api_version")) != "2":
                raise HTTPException(409,"Check the profile’s webhook API version. Family Frame uses v2.")
            step = "phone number list"
            for page in range(1,26):
                body = client.get(base+"/phone_numbers",params={"page[number]":page,"page[size]":20}).raise_for_status().json()
                for item in body["data"]:
                    number = eligible_number(item, profile)
                    if number:
                        result.add(number)
                if page >= int(body.get("meta",{}).get("total_pages",1)):
                    break
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        reason = {
            401: "Telnyx rejected authentication. Check that TELNYX_API_KEY is an active private v2 API key.",
            403: "Telnyx denied access. Check the key’s account, permissions and IP restrictions.",
            404: "Check TELNYX_MESSAGING_PROFILE_ID and confirm the key belongs to the same account.",
            429: "Telnyx rate limit reached. Wait a minute and retry.",
        }.get(status, "Retry later." if status >= 500 else "Check the messaging profile ID and request settings.")
        raise HTTPException(502,f"Telnyx {step} (HTTP {status}). {reason}") from None
    except httpx.TimeoutException:
        raise HTTPException(502,f"Telnyx timed out while reading the {step}. Retry in a minute.") from None
    except httpx.HTTPError:
        raise HTTPException(502,f"Could not reach Telnyx for the {step}. Check Railway outbound connectivity.") from None
    except (KeyError,ValueError,AttributeError,TypeError):
        raise HTTPException(502,f"Unexpected Telnyx response for the {step}. Check the API response format.") from None
    return result


def available(db, reserved, candidates=None):
    pool = {r[0] for r in db.execute("SELECT number FROM spare_numbers")} if candidates is None else set(candidates)
    pool.discard(reserved)
    pool.difference_update(r[0] for r in db.execute("SELECT number FROM homes"))
    return sorted(pool)

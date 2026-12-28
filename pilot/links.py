"""Public links for the integrated Framelee service and isolated test deployments."""
import re

from fastapi.responses import HTMLResponse


RAILWAY_HOST = "perceptive-courage-production-fc507ba8.up.railway.app"
FRAMELEE_HOST = "framelee.com"


def addresses(domain, *, integrated):
    """Return the public app origin and the expected Telnyx webhook host."""
    # Never send another installation's credentials or invitations to production.
    # Only trust the deployment's configured domain, never a request Host header.
    if not re.fullmatch(r"[A-Za-z0-9.-]+", domain):
        return "", ""
    # Railway can advertise either hostname after a restart. Telnyx still
    # delivers to the original one and must match that exact webhook.
    if integrated and domain.lower() in (RAILWAY_HOST, FRAMELEE_HOST):
        return "https://" + FRAMELEE_HOST, RAILWAY_HOST
    return "https://" + domain, domain


def page(path, origin, prefix, **kwargs):
    html = path.read_text(encoding="utf-8")
    html = html.replace("{{site}}", origin).replace("{{portal}}", origin + prefix)
    return HTMLResponse(html, **kwargs)

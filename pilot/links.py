"""Public links for the integrated Framelee service and isolated test deployments."""
import re

from fastapi.responses import HTMLResponse


def public_origin(domain, *, integrated):
    # Never send another installation's credentials or invitations to production.
    # Only trust the deployment's configured domain, never a request Host header.
    if not re.fullmatch(r"[A-Za-z0-9.-]+", domain):
        return ""
    if integrated and domain.lower() == "perceptive-courage-production-fc507ba8.up.railway.app":
        return "https://framelee.com"
    return "https://" + domain


def page(path, origin, prefix, **kwargs):
    html = path.read_text(encoding="utf-8")
    html = html.replace("{{site}}", origin).replace("{{portal}}", origin + prefix)
    return HTMLResponse(html, **kwargs)

"""Public links for the integrated Framelee service and isolated test deployments."""
import io
import re

import qrcode
from fastapi.responses import HTMLResponse, JSONResponse, Response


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


def mount_phone(app, base):
    """Launch the current site's dashboard without inheriting single-use URL fragments."""
    @app.get("/dashboard.webmanifest")
    def manifest():
        return JSONResponse({
            "name": "Framelee", "short_name": "Framelee",
            "description": "Manage your Framelee photos and TVs.",
            "id": "./", "scope": "./", "start_url": "./", "display": "standalone",
            "theme_color": "#101010", "background_color": "#101010",
            "icons": [
                {"src":"./brand/icon-orange.png", "sizes":"1024x1024", "type":"image/png"},
                {"src":"./brand/icon-orange.svg", "sizes":"any", "type":"image/svg+xml"},
            ],
        }, media_type="application/manifest+json")

    if base:
        # One public URL for the entire deployment, never a pairing or sign-in token.
        data = io.BytesIO()
        qrcode.make(base+"/", box_size=8, border=4).convert("RGB").save(data, format="PNG")
        png = data.getvalue()

        @app.get("/phone-qr.png")
        def phone_qr():
            return Response(png, media_type="image/png")


def page(path, origin, prefix, *, fragments=(), **kwargs):
    html = path.read_text(encoding="utf-8")
    for name in fragments:
        fragment = path.parent / (name+".html")
        html = html.replace("{{"+name+"}}",fragment.read_text(encoding="utf-8"))
    html = html.replace("{{site}}", origin).replace("{{portal}}", origin + prefix)
    html = html.replace("{{publicOnly}}", "" if prefix == "/manage" else "hidden")
    html = html.replace("{{phoneOnly}}", "" if origin else "hidden")
    return HTMLResponse(html, **kwargs)

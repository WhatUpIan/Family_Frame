"""Railway entry point. Set variables in Railway only."""
import io
import json
import os
import re
import secrets
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

from fastapi import FastAPI, Depends, HTTPException, Request, Response
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from gallery import create_app
from pilot import links, slides, public_site


def build():
    required = ("FRAME_PASSWORD", "TELNYX_PUBLIC_KEY", "TELNYX_NUMBER", "FAMILY")
    if not all(os.getenv(k, "").strip() for k in required):
        waiting = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

        @waiting.get("/")
        @waiting.get("/health")
        def status():
            return {"status": "Family Frame is waiting for server settings."}
        return waiting

    password = os.environ["FRAME_PASSWORD"].strip().encode()
    if len(password) < 16:
        raise ValueError("Set FRAME_PASSWORD to a unique random password of 16+ characters")
    number = os.environ["TELNYX_NUMBER"].strip()
    family = {}
    for entry in os.environ["FAMILY"].split(","):
        phone, _, name = entry.partition("=")
        if not re.fullmatch(r"\+[1-9]\d{7,14}", phone.strip()) or not name.strip():
            raise ValueError("FAMILY format is +12025550101=Mom,+12025550102=Dad")
        family[phone.strip()] = name.strip()[:32]
    if not re.fullmatch(r"\+[1-9]\d{7,14}", number):
        raise ValueError("TELNYX_NUMBER needs country code with leading +")
    root = Path(os.environ.get("FRAME_DIR", "/data"))
    if not root.is_dir():
        raise ValueError("Mount the persistent volume at FRAME_DIR")
    path = root / "tv-token"
    if not path.exists() and (root / "family.sqlite").exists():
        raise RuntimeError("Original TV credential missing. Check the volume before starting.")
    if path.exists() and not (root / "family.sqlite").exists():
        raise RuntimeError("Original gallery missing. Check the volume before starting.")
    if not path.exists():
        # An old volume can lose both live files at once. Do not give its
        # existing households a different original gallery or TV credential.
        if any(item.name == "households-v2" or (item.name.startswith("before-") and item.is_dir())
               for item in root.iterdir()):
            raise RuntimeError("Original gallery and TV credential missing. Check the volume before starting.")
        with path.open("x") as f:
            f.write(secrets.token_urlsafe(36))
        path.chmod(0o600)
    token = path.read_text().strip()
    app = create_app(root, dict(number=number, token=token, family=family,
                                public_key=os.environ["TELNYX_PUBLIC_KEY"].strip()))
    auth = HTTPBasic()
    origin, _ = links.addresses(os.getenv("RAILWAY_PUBLIC_DOMAIN", "").strip(), integrated=True)

    @app.get("/")
    def home(request: Request, response: Response):
        # Keep the 2.5 JSON probe for clients that don't explicitly request HTML.
        response.headers["Vary"] = "Accept"
        if hasattr(app.state, "portal") and "text/html" in request.headers.get("accept", "").lower():
            return public_site.page("",origin)
        return {"status": "Family Frame is online."}

    @app.get("/roku")
    def roku(login: HTTPBasicCredentials = Depends(auth), classic: bool = False):
        if not secrets.compare_digest(login.password.encode(), password) or login.username != "family":
            raise HTTPException(401, headers={"WWW-Authenticate": "Basic"})
        if not origin:
            raise HTTPException(503, "Generate a public domain in Railway and redeploy.")
        config = dict(url=origin, token=token, number=number)
        if not classic:
            body = slides.package(config, original=True)
            return Response(body, media_type="application/zip", headers={
                "Cache-Control":"private, no-store",
                "Content-Disposition":f'attachment; filename="FamilyFrame-{slides.VERSION}.zip"'})
        archive = io.BytesIO()
        with ZipFile("channel.zip") as src, ZipFile(archive, "w", ZIP_DEFLATED) as out:
            for name in src.namelist():
                out.writestr(name, src.read(name))
            out.writestr("config.json", json.dumps(config))
        return Response(archive.getvalue(), media_type="application/zip", headers={
            "Cache-Control":"private, no-store",
            "Content-Disposition":'attachment; filename="FamilyFrame-Live.zip"'})
    from upgrade import attach
    attach(app, root, password)
    if hasattr(app.state,"portal"):
        public_site.mount(app,origin)
    return app


app = build()

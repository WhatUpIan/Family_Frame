"""Server-rendered public pages. All examples are bundled, synthetic sample content."""
from html import escape
from pathlib import Path

from fastapi.responses import HTMLResponse, PlainTextResponse, Response

from .plans import CATALOG

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"
PAGES = {
    "": ("Framelee · Photos from your people, right on your TV",
         "Text photos to a private family slideshow or review guest photos for your business. Try Framelee with a Roku TV or player."),
    "personal": ("Framelee Personal · A photo frame for the whole family",
                 "Turn a Roku TV into a family slideshow. Choose who can text photos, upload from your phone, build albums and set each screen’s schedule."),
    "business": ("Framelee Business · Guest photos and promotions",
                 "Review guest photos, add your logo and schedule special offers on your venue’s TV. Try the Business demo."),
    "designer": ("Design a TV slide · Framelee Business",
                 "Create a welcome slide, daily special or event announcement. Save a 1920 × 1080 PNG in your browser without signing in."),
    "devices": ("TV compatibility and setup · Framelee",
                "Check which TVs work with the Framelee pilot and follow the steps to pair your Roku."),
    "help": ("Help and frequently asked questions · Framelee",
             "Get help with your login, photo messages, albums, TV pairing, guest review and promotions."),
    "access": ("Request early access · Framelee",
               "Tell us where you’d like to use Framelee. Join the list for an invitation to the pilot."),
    "contact": ("Contact support · Framelee",
                "Send a question about setup, your account, your gallery or privacy to the Framelee team."),
    "sms": ("Photo receipts by text · Framelee",
            "Learn how optional Framelee service texts work, how to opt in and how to stop."),
    "privacy": ("Privacy at Framelee", "How Framelee handles photos, messages, account information and support requests."),
    "review": ("Pair a review screen · Framelee", "Display sample pictures using a temporary reviewer login."),
    "terms": ("Framelee pilot terms", "Guidelines for participating in the Framelee pilot and sharing photos responsibly."),
    "plans": ("Free, Family Plus and Business plans · Framelee",
              "Compare plans for your household’s paired TVs and photos. Billing is off during the Framelee pilot."),
}
HEADERS = {
    "Content-Security-Policy":"default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'",
    "Referrer-Policy":"no-referrer",
    "X-Content-Type-Options":"nosniff",
    "Permissions-Policy":"camera=(), microphone=(), geolocation=()",
    "Cache-Control":"public, max-age=0, must-revalidate"
}


def page(slug, origin):
    title, description = PAGES[slug]
    url = origin + "/" + slug
    source = WEB / (slug+".html") if slug else ROOT/"home.html"
    html = (WEB/"layout.html").read_text(encoding="utf-8").replace("{{body}}",source.read_text(encoding="utf-8"))
    for fragment in ("demo","faq","request"):
        token = "{{"+fragment+"}}"
        if token in html:
            html = html.replace(token,(WEB/(fragment+".html")).read_text(encoding="utf-8"))
    fields = dict(title=title, description=description, url=url, site=origin, portal=origin+"/manage",
                  slug=slug or "home", image="cafe" if slug in ("business","designer") else "family" if slug=="personal" else "frame")
    if slug == "plans":
        for code, entry in CATALOG.items():
            tvs = entry["proposed_tvs"]
            fields[code+"_name"] = entry["name"]
            fields[code+"_tvs"] = "1 TV" if tvs == 1 else f"{tvs:,} TVs"
            fields[code+"_photos"] = f"{entry['proposed_photos']:,} photos"
    for key,value in fields.items():
        html = html.replace("{{"+key+"}}",escape(value,quote=True))
    headers = dict(HEADERS)
    if slug=="review":
        headers["Cache-Control"] = "private, no-store"
        headers["X-Robots-Tag"] = "noindex, nofollow"
        headers["Content-Security-Policy"] = headers["Content-Security-Policy"].replace(
            "form-action 'self'", "form-action 'none'")
    if slug=="designer":
        # The public editor can render and download local artwork, never publish.
        headers["Content-Security-Policy"] = HEADERS["Content-Security-Policy"].replace(
            "form-action 'self'", "form-action 'none'") + "; connect-src 'none'"
    if not slug:
        headers["Vary"] = "Accept"
    if slug in ("","personal","business"):
        headers["Content-Security-Policy"] += "; img-src 'self' blob:"
    return HTMLResponse(html,headers=headers)


def mount(app,origin):
    def add(slug):
        @app.get("/"+slug)
        def public_page():
            return page(slug,origin)
    for slug in PAGES:
        if slug:
            add(slug)

    @app.get("/robots.txt")
    def robots():
        text = "User-agent: *\nAllow: /\nDisallow: /manage/\nDisallow: /roku\n"
        if origin:
            text += "Sitemap: "+origin+"/sitemap.xml\n"
        return PlainTextResponse(text,headers=HEADERS)

    @app.get("/sitemap.xml")
    def sitemap():
        urls = "".join(f"<url><loc>{origin}/{slug}</loc></url>" for slug in PAGES if slug!="review") if origin else ""
        return Response('<?xml version="1.0" encoding="UTF-8"?>\n'
                        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'+urls+'</urlset>',
                        media_type="application/xml",headers=HEADERS)

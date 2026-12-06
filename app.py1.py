#!/usr/bin/env python3
"""Entrepreneur Idea Vault - a paid, members-only club for entrepreneurs, inventors and investors.

Runs on Python 3.9+ with no extra packages. Data lives in a SQLite file.

    python3 app.py               start the site (http://localhost:8000)
    python3 app.py seed          add example ideas so the board is not empty
    python3 app.py make-admin EMAIL   give an existing member admin rights

Settings come from environment variables (see README.md):
    PORT, DATABASE_PATH, BASE_URL, SECURE_COOKIES,
    ADMIN_EMAIL, ADMIN_PASSWORD,
    STRIPE_SECRET_KEY, STRIPE_WEBHOOK_SECRET,
    STRIPE_PRICE_INSIDER, STRIPE_PRICE_FOUNDER, STRIPE_PRICE_INVESTOR
"""
import base64
import hashlib
import hmac
import html
import json
import os
import re
import secrets
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("DATABASE_PATH", os.path.join(HERE, "vault.db"))
PORT = int(os.environ.get("PORT", "8000"))
BASE_URL = os.environ.get("BASE_URL", "").rstrip("/")
SECURE_COOKIES = os.environ.get("SECURE_COOKIES", "") == "1"
STRIPE_KEY = os.environ.get("STRIPE_SECRET_KEY", "")
STRIPE_WEBHOOK_SECRET = os.environ.get("STRIPE_WEBHOOK_SECRET", "")
STRIPE_APP_TAG = "entrepreneur-idea-vault"  # marks this club's checkouts in a shared Stripe account
DEMO_PAYMENTS = not STRIPE_KEY
CLUB_NAME = os.environ.get("CLUB_NAME", "Entrepreneur Idea Vault")

# The club mark: a vault dial with a lightbulb (an idea) at its center.
LOGO_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" role="img" aria-label="Entrepreneur Idea Vault logo">'
    '<circle cx="32" cy="32" r="29.5" fill="#1B2A4E" stroke="#E0B25A" stroke-width="3"/>'
    '<circle cx="32" cy="32" r="23.5" fill="none" stroke="#E0B25A" stroke-width="4" stroke-dasharray="2.2 16.26" transform="rotate(-91 32 32)"/>'
    '<circle cx="32" cy="27" r="9.5" fill="#E0B25A"/>'
    '<path d="M26.5 33 h11 l-1.6 6.5 h-7.8 z" fill="#E0B25A"/>'
    '<rect x="27.5" y="41" width="9" height="2.6" rx="1.3" fill="#E0B25A"/>'
    '<rect x="28.8" y="45" width="6.4" height="2.6" rx="1.3" fill="#E0B25A"/>'
    '<path d="M29 25.5 a3.5 3.5 0 0 1 3 -3.2" fill="none" stroke="#1B2A4E" stroke-width="1.8" stroke-linecap="round"/>'
    '</svg>'
)
LOGO_URI = "data:image/svg+xml;base64," + base64.b64encode(LOGO_SVG.encode()).decode()
FOUNDING_LIMIT = 100

# Landing page photos: free Unsplash License photos (commercial use allowed), served from Unsplash's image CDN.
def _ux(pid, w=1200):
    return f"https://images.unsplash.com/photo-{pid}?auto=format&fit=crop&w={w}&q=70"
LP_PHOTOS = {
    "hero": ("1731458769726-cef60c792665", "Business team in suits meeting in a high-rise office above the city"),
    "skyline": ("1510266420529-eabc63cdd46d", "Professionals in blazers looking out over the city skyline"),
    "entrepreneurs": ("1758518731706-be5d5230e5a5", "Business team in suits talking around a table in a bright office"),
    "inventors": ("1564069114553-7215e1ff1890", "People working in a high-rise office with floor-to-ceiling windows"),
    "investors": ("1565894898040-71a94b203239", "Two men in suits standing at an office window high above the city"),
    "cta": ("1519090846590-90696b6a0af4", "Two well-dressed professionals talking on a city rooftop"),
}
# ----- search engines (Google, Bing, ChatGPT search)
SITE_URL = BASE_URL or "https://entrepreneurideavault.com"
SEO_PAGES = {  # public pages search engines may list, with their search-result descriptions
    "/": "A private, paid club where entrepreneurs and inventors share business ideas, get honest feedback, find partners and meet investors. Every member is vetted.",
    "/help": "Answers about membership, pricing, the NDA Vault, Pitch Night, crowdfunding and investing at Entrepreneur Idea Vault, plus step-by-step tutorials.",
    "/rules": "The club rules that keep Entrepreneur Idea Vault safe, respectful and spam-free for entrepreneurs, inventors and investors.",
    "/apply": "Apply to join Entrepreneur Idea Vault. Applying is free; you are only charged after an admin approves you. Insider, Founder and Investor tiers.",
    "/contact": "Contact Entrepreneur Idea Vault about membership, billing, partnerships, investors or press.",
    "/privacy": "How Entrepreneur Idea Vault collects, uses and protects member information. No ads, no tracking cookies, and we never sell your data.",
    "/terms": "The Terms of Service for Entrepreneur Idea Vault membership: billing, cancellation, idea ownership, the NDA Vault and member conduct.",
}
SEO_ALIASES = {"/about": "/"}  # same content as another page: point search engines to the main one
ROBOTS_TXT = f"""User-agent: *
Allow: /
Disallow: /admin
Disallow: /ideas
Disallow: /categories
Disallow: /crowdfund
Disallow: /pitch
Disallow: /members
Disallow: /inbox
Disallow: /profile
Disallow: /account
Disallow: /checkout
Disallow: /billing
Disallow: /stripe/
Disallow: /nda
Disallow: /logout
Disallow: /comments/

Sitemap: {SITE_URL}/sitemap.xml
"""


def sitemap_xml():
    urls = "".join(f"<url><loc>{SITE_URL}{p}</loc><changefreq>weekly</changefreq><priority>{'1.0' if p == '/' else '0.6'}</priority></url>"
                   for p in SEO_PAGES)
    return f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>'


def seo_head(path, title):
    main = SEO_ALIASES.get(path, path)
    if main not in SEO_PAGES:
        return '<meta name="robots" content="noindex">'
    desc = e(SEO_PAGES[main])
    url = SITE_URL + main
    img = _ux(LP_PHOTOS["hero"][0], 1200)
    full = e(f"{CLUB_NAME}: members-only club for entrepreneurs, inventors and investors" if main == "/" else f"{title} · {CLUB_NAME}")
    head = f"""<meta name="description" content="{desc}">
<link rel="canonical" href="{url}">
<meta property="og:type" content="website"><meta property="og:site_name" content="{e(CLUB_NAME)}">
<meta property="og:title" content="{full}"><meta property="og:description" content="{desc}">
<meta property="og:url" content="{url}"><meta property="og:image" content="{e(img)}">
<meta name="twitter:card" content="summary_large_image"><meta name="twitter:title" content="{full}">
<meta name="twitter:description" content="{desc}"><meta name="twitter:image" content="{e(img)}">"""
    if main == "/":
        data = {"@context": "https://schema.org", "@graph": [
            {"@type": "Organization", "name": CLUB_NAME, "url": SITE_URL + "/", "logo": SITE_URL + "/logo.svg",
             "description": SEO_PAGES["/"]},
            {"@type": "WebSite", "name": CLUB_NAME, "url": SITE_URL + "/"}]}
        head += '\n<script type="application/ld+json">' + json.dumps(data).replace("<", "\\u003c") + "</script>"
    return head


LP_CSS = """<style>
.lp-hero.photo{position:relative;overflow:hidden;min-height:min(78vh,640px);display:flex;align-items:center;
 background:linear-gradient(90deg,rgba(14,21,40,.94) 0%,rgba(14,21,40,.82) 45%,rgba(14,21,40,.35) 100%),var(--hero) center/cover no-repeat}
.lp-hero.photo .lp-hero-in{max-width:640px}
.lp-hero.photo .hero-mark{width:64px;height:64px}
.lp-split{display:grid;grid-template-columns:1.1fr .9fr;gap:2.5rem;align-items:center}
.lp-split figure{margin:0}
.lp-photo{width:100%;height:100%;min-height:320px;object-fit:cover;border-radius:14px;display:block;box-shadow:0 18px 40px -18px rgba(14,21,40,.45)}
.who-photo{width:calc(100% + 2.8rem);margin:-1.4rem -1.4rem 1.1rem;height:190px;object-fit:cover;display:block;border-radius:10px 10px 0 0}
.card.who{overflow:hidden}
.lp-cta.photo{background:linear-gradient(rgba(14,21,40,.66),rgba(14,21,40,.78)),var(--cta) center/cover no-repeat;padding-block:clamp(3rem,8vw,5.5rem)}
@media (max-width:860px){.lp-split{grid-template-columns:1fr}.lp-hero.photo{background:linear-gradient(rgba(14,21,40,.88),rgba(14,21,40,.88)),var(--hero) center/cover no-repeat}}
</style>"""

TIERS = {
    "insider": {"name": "Insider", "price": 19, "env": "STRIPE_PRICE_INSIDER",
                "perks": ["Read and comment in every room", "Vote on ideas", "Member directory", "Weekly live calls"]},
    "founder": {"name": "Founder", "price": 49, "env": "STRIPE_PRICE_FOUNDER",
                "perks": ["Everything in Insider", "Post ideas and inventions", "NDA Vault posts", "Apply to Pitch Night", "Crowdfund Corner listing", "Message any member"]},
    "investor": {"name": "Investor", "price": 149, "env": "STRIPE_PRICE_INVESTOR",
                 "perks": ["Full deal flow by category and stage", "Mark interest on ideas", "Message any founder", "Verified investor badge", "Reserved Pitch Night seats"]},
}
ROLES = {"entrepreneur": "Entrepreneur", "inventor": "Inventor", "investor": "Investor"}
STAGES = {"idea": "Idea", "prototype": "Prototype", "launched": "Launched", "scaling": "Scaling"}
CATEGORIES = [
    ("tech", "Technology & Software", "Apps, SaaS, cybersecurity, IT services"),
    ("ai", "AI & Data", "AI tools, automation, analytics, robotics"),
    ("inventions", "Consumer Products & Inventions", "Gadgets, household products, tools, patents"),
    ("fashion", "Fashion & Apparel", "Clothing lines, streetwear, accessories, footwear"),
    ("beauty", "Beauty & Personal Care", "Skincare, hair care, cosmetics, grooming"),
    ("food", "Food & Beverage", "Restaurants, packaged foods, drinks, food trucks"),
    ("wellness", "Health & Wellness", "Supplements, mental health, wellness services"),
    ("medical", "Healthcare & Medical Devices", "Clinics, medical devices, health tech, home care"),
    ("realestate", "Real Estate & Construction", "Property investing, development, contracting"),
    ("finance", "Finance & Fintech", "Payments, lending, insurance, tax services"),
    ("ecommerce", "E-commerce & Retail", "Online stores, Amazon brands, boutiques"),
    ("media", "Media, Music & Entertainment", "Film, music labels, podcasts, events"),
    ("education", "Education & Training", "Tutoring, online courses, trade schools"),
    ("sports", "Sports & Fitness", "Gyms, training, sports gear, leagues"),
    ("auto", "Automotive & Transportation", "Dealerships, detailing, EVs, fleet services"),
    ("energy", "Energy & Green Tech", "Solar, recycling, clean energy"),
    ("agriculture", "Agriculture & Food Tech", "Farming, hydroponics, ag-tech"),
    ("manufacturing", "Manufacturing & Industrial", "Contract manufacturing, 3D printing, machinery"),
    ("homeservices", "Home Services & Trades", "Cleaning, landscaping, plumbing, HVAC, roofing"),
    ("hospitality", "Hospitality & Travel", "Hotels, short-term rentals, tours"),
    ("pets", "Pets & Animal Care", "Pet products, grooming, boarding, vet services"),
    ("gaming", "Gaming & Esports", "Game studios, esports teams, streaming"),
    ("impact", "Social Impact & Nonprofit", "Community programs, social enterprises"),
    ("services", "Professional Services", "Consulting, legal, accounting, staffing, agencies"),
    ("logistics", "Logistics & Delivery", "Trucking, courier, warehousing, last-mile"),
    ("family", "Kids, Family & Senior Care", "Childcare, toys, senior living"),
    ("community", "Faith & Community", "Faith-based businesses, community media, events"),
    ("franchise", "Franchise & Small Business", "Franchises, Main Street businesses, acquisitions"),
]
CAT = {slug: (name, desc) for slug, name, desc in CATEGORIES}

MESSAGES = {
    "applied": "Application received. We review every application, usually within 48 hours.",
    "loggedin": "Welcome back.",
    "loggedout": "You are logged out.",
    "posted": "Your idea is live on the board.",
    "saved": "Saved.",
    "deleted": "Deleted.",
    "nda": "NDA accepted. You can now open Vault ideas.",
    "sent": "Message sent.",
    "paid": "Payment received. Your membership is active.",
    "canceled": "Checkout canceled. You have not been charged.",
    "activated": "Membership activated.",
    "contacted": "Thanks, your message was sent. We usually reply within 2 business days.",
}

CONTACT_TOPICS = [
    ("general", "General question"),
    ("membership", "Membership or applying"),
    ("billing", "Billing or payments"),
    ("partnership", "Partnership or sponsorship"),
    ("investor", "Investor inquiry"),
    ("press", "Press or media"),
    ("problem", "Report a problem with the site"),
    ("other", "Something else"),
]
CONTACT_TOPIC = dict(CONTACT_TOPICS)


# ---------------------------------------------------------------- database

def db():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY,
  email TEXT UNIQUE NOT NULL,
  pw_hash TEXT NOT NULL,
  name TEXT NOT NULL,
  role TEXT NOT NULL,
  tier TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',
  is_admin INTEGER NOT NULL DEFAULT 0,
  founding INTEGER NOT NULL DEFAULT 0,
  bio TEXT DEFAULT '', location TEXT DEFAULT '', skills TEXT DEFAULT '', website TEXT DEFAULT '',
  nda_accepted_at TEXT,
  stripe_customer_id TEXT, stripe_subscription_id TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
  token TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS ideas (
  id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  title TEXT NOT NULL, category TEXT NOT NULL, stage TEXT NOT NULL,
  problem TEXT NOT NULL, solution TEXT NOT NULL, customer TEXT DEFAULT '', ask TEXT DEFAULT '',
  nda INTEGER NOT NULL DEFAULT 0,
  campaign_url TEXT DEFAULT '', campaign_goal TEXT DEFAULT '',
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS votes (
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  idea_id INTEGER NOT NULL REFERENCES ideas(id) ON DELETE CASCADE,
  PRIMARY KEY (user_id, idea_id)
);
CREATE TABLE IF NOT EXISTS comments (
  id INTEGER PRIMARY KEY,
  idea_id INTEGER NOT NULL REFERENCES ideas(id) ON DELETE CASCADE,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  body TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS interests (
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  idea_id INTEGER NOT NULL REFERENCES ideas(id) ON DELETE CASCADE,
  created_at TEXT NOT NULL,
  PRIMARY KEY (user_id, idea_id)
);
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY,
  from_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  to_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  body TEXT NOT NULL, created_at TEXT NOT NULL, read_at TEXT
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS contact_messages (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL, business TEXT DEFAULT '', email TEXT NOT NULL,
  topic TEXT NOT NULL, body TEXT NOT NULL,
  created_at TEXT NOT NULL, handled INTEGER NOT NULL DEFAULT 0
);
"""


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def sync_admin_from_env(c):
    """Make ADMIN_EMAIL / ADMIN_PASSWORD (as saved on the host) always work as the admin login."""
    email = os.environ.get("ADMIN_EMAIL", "").strip().lower()
    pw = os.environ.get("ADMIN_PASSWORD", "").strip()
    if not email or not pw:
        return
    row = c.execute("SELECT id FROM users WHERE email=?", (email,)).fetchone()
    if row:
        c.execute("UPDATE users SET pw_hash=?, is_admin=1, status='active' WHERE id=?", (hash_pw(pw), row["id"]))
    else:
        c.execute("INSERT INTO users(email,pw_hash,name,role,tier,status,is_admin,created_at) VALUES(?,?,?,?,?,?,1,?)",
                  (email, hash_pw(pw), "Club Admin", "entrepreneur", "founder", "active", now()))


def init_db():
    with db() as c:
        c.executescript(SCHEMA)
        sync_admin_from_env(c)
        if not c.execute("SELECT 1 FROM users WHERE is_admin=1").fetchone():
            email = os.environ.get("ADMIN_EMAIL", "admin@example.test").strip().lower()
            pw = os.environ.get("ADMIN_PASSWORD", "").strip()
            generated = not pw
            if generated:
                pw = secrets.token_urlsafe(12)
            existing = c.execute("SELECT id FROM users WHERE email=?", (email,)).fetchone()
            if existing:
                c.execute("UPDATE users SET is_admin=1, status='active' WHERE id=?", (existing["id"],))
            else:
                c.execute("INSERT INTO users(email,pw_hash,name,role,tier,status,is_admin,created_at) VALUES(?,?,?,?,?,?,1,?)",
                          (email, hash_pw(pw), "Club Admin", "entrepreneur", "founder", "active", now()))
            if generated:
                path = os.path.join(HERE, "admin-login.txt")
                with open(path, "w") as f:
                    f.write(f"Admin login for {CLUB_NAME}\nEmail: {email}\nPassword: {pw}\n"
                            "Change this by setting ADMIN_EMAIL and ADMIN_PASSWORD before first launch on a new database.\n")
                os.chmod(path, 0o600)
                print(f"Created an admin account. Login details saved to {path}")


# ---------------------------------------------------------------- security helpers

def hash_pw(pw):
    salt = secrets.token_bytes(16)
    it = 310000
    h = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, it)
    return f"pbkdf2${it}${salt.hex()}${h.hex()}"


def check_pw(pw, stored):
    try:
        _, it, salt, h = stored.split("$")
        test = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), int(it))
        return hmac.compare_digest(test.hex(), h)
    except Exception:
        return False


LOGIN_ATTEMPTS = {}


def too_many_attempts(ip):
    t = time.time()
    hits = [x for x in LOGIN_ATTEMPTS.get(ip, []) if t - x < 600]
    LOGIN_ATTEMPTS[ip] = hits
    return len(hits) >= 10


CONTACT_HITS = {}


def contact_limited(ip):
    """At most 5 messages per hour from one address, and 200 a day in total."""
    t = time.time()
    for k in list(CONTACT_HITS):
        CONTACT_HITS[k] = [x for x in CONTACT_HITS[k] if t - x < 86400]
    mine = [x for x in CONTACT_HITS.get(ip, []) if t - x < 3600]
    total = sum(len(v) for v in CONTACT_HITS.values())
    return len(mine) >= 5 or total >= 200


def e(s):
    return html.escape("" if s is None else str(s), quote=True)


def para(s):
    return "".join(f"<p>{e(p)}</p>" for p in str(s or "").split("\n") if p.strip())


def safe_url(u):
    u = (u or "").strip()
    return u if u.startswith("https://") and len(u) < 500 and not re.search(r"[\s<>\"']", u) else ""


def ago(ts):
    try:
        d = datetime.strptime(ts, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except Exception:
        return ""
    s = (datetime.now(timezone.utc) - d).total_seconds()
    if s < 60: return "just now"
    if s < 3600: return f"{int(s // 60)} min ago"
    if s < 86400: return f"{int(s // 3600)} h ago"
    if s < 86400 * 30: return f"{int(s // 86400)} d ago"
    return d.strftime("%b %d, %Y")


# ---------------------------------------------------------------- permissions

def is_active(u):
    return bool(u) and (u["status"] == "active" or u["is_admin"])


def can_post(u):
    return is_active(u) and (u["tier"] == "founder" or u["is_admin"])


def can_message(u):
    return is_active(u) and (u["tier"] in ("founder", "investor") or u["is_admin"])


def is_investor(u):
    return is_active(u) and u["tier"] == "investor"


# ---------------------------------------------------------------- layout

def badge(u):
    out = f'<span class="role">{e(ROLES.get(u["role"], ""))}</span>'
    if u["tier"] == "investor" and u["status"] == "active":
        out += '<span class="badge inv" title="Verified investor member">Verified investor</span>'
    if u["founding"]:
        out += '<span class="badge fnd">Founding member</span>'
    if u["is_admin"]:
        out += '<span class="badge adm">Admin</span>'
    return out


def avatar(u, size="md"):
    initials = "".join(w[0] for w in (u["name"] or "?").split()[:2]).upper()
    hue = (u["id"] * 47) % 360
    return f'<span class="av av-{size}" style="--h:{hue}" aria-hidden="true">{e(initials)}</span>'


def layout(title, body, user=None, csrf="", msg="", wide=False, path=""):
    nav = ""
    if user and is_active(user):
        unread = 0
        with db() as c:
            unread = c.execute("SELECT COUNT(*) FROM messages WHERE to_id=? AND read_at IS NULL", (user["id"],)).fetchone()[0]
        dot = f' <span class="count-dot">{unread}</span>' if unread else ""
        admin = '<a href="/admin">Admin</a>' if user["is_admin"] else ""
        nav = f'''<nav class="links" aria-label="Main">
          <a href="/ideas">Idea Board</a><a href="/categories">Categories</a><a href="/crowdfund">Crowdfund</a>
          <a href="/pitch">Pitch Night</a><a href="/members">Members</a><a href="/inbox">Inbox{dot}</a><a href="/help">Help</a><a href="/contact">Contact</a>{admin}
        </nav>
        <div class="me"><a href="/profile" class="me-link">{avatar(user, "sm")}<span>{e(user["name"].split()[0])}</span></a>
        <form method="post" action="/logout"><input type="hidden" name="csrf" value="{e(csrf)}"><button class="linkbtn">Log out</button></form></div>'''
    elif user:
        nav = f'''<nav class="links"><a href="/account">My application</a><a href="/help">Help</a><a href="/contact">Contact</a></nav>
        <div class="me"><form method="post" action="/logout"><input type="hidden" name="csrf" value="{e(csrf)}"><button class="linkbtn">Log out</button></form></div>'''
    else:
        nav = '<nav class="links"><a href="/#tiers">Membership</a><a href="/rules">Club rules</a><a href="/help">FAQ &amp; Help</a><a href="/contact">Contact</a></nav><div class="me"><a href="/login">Log in</a><a class="btn btn-sm" href="/apply">Apply</a></div>'
    flash = f'<div class="flash" role="status">{e(MESSAGES[msg])}</div>' if msg in MESSAGES else ""
    demo = ('<div class="demo-bar">Demo mode: payments are off until Stripe keys are added. '
            'See README.md.</div>') if DEMO_PAYMENTS else ""
    return f'''<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{e(title)} · {e(CLUB_NAME)}</title>
{seo_head(path, title)}
<link rel="icon" type="image/svg+xml" href="/logo.svg">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Bricolage+Grotesque:opsz,wght@12..96,600;12..96,800&family=Inter:wght@400;500;600&family=IBM+Plex+Mono:wght@400;500&display=swap">
<link rel="stylesheet" href="/static/style.css"></head><body>
{demo}
<header class="top"><div class="wrap top-in"><a class="logo" href="/"><img src="/logo.svg" alt="" width="34" height="34"><span>{e(CLUB_NAME)}</span></a>{nav}</div></header>
<main class="wrap {'wide' if wide else ''}">{flash}{body}</main>
<footer class="foot"><div class="wrap">{e(CLUB_NAME)} is a private membership club. It does not sell securities, hold investor funds or give investment advice. <a href="/about">About the club</a> · <a href="/rules">Club rules</a> · <a href="/help">FAQ, Help and Tutorials</a> · <a href="/contact">Contact us</a> · <a href="/terms">Terms</a> · <a href="/privacy">Privacy</a></div></footer>
</body></html>'''


def field(label, name, value="", kind="text", required=False, hint="", attrs=""):
    req = " required" if required else ""
    h = f'<span class="hint">{e(hint)}</span>' if hint else ""
    if kind == "textarea":
        inp = f'<textarea id="f-{name}" name="{name}" rows="4"{req} {attrs}>{e(value)}</textarea>'
    else:
        inp = f'<input id="f-{name}" type="{kind}" name="{name}" value="{e(value)}"{req} {attrs}>'
    return f'<label class="fld" for="f-{name}"><span>{e(label)}</span>{inp}{h}</label>'


def select(label, name, options, value="", required=True):
    opts = "".join(f'<option value="{e(k)}"{" selected" if k == value else ""}>{e(v)}</option>' for k, v in options)
    return f'<label class="fld" for="f-{name}"><span>{e(label)}</span><select id="f-{name}" name="{name}"{" required" if required else ""}>{opts}</select></label>'


def csrf_input(csrf):
    return f'<input type="hidden" name="csrf" value="{e(csrf)}">'


# ---------------------------------------------------------------- stripe

def stripe_call(path, params):
    data = urllib.parse.urlencode(params).encode()
    req = urllib.request.Request("https://api.stripe.com/v1/" + path, data=data, method="POST")
    token = base64.b64encode((STRIPE_KEY + ":").encode()).decode()
    req.add_header("Authorization", "Basic " + token)
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read())


def verify_stripe_signature(payload, header):
    if not STRIPE_WEBHOOK_SECRET or not header:
        return False
    parts = dict(p.split("=", 1) for p in header.split(",") if "=" in p)
    sigs = [p.split("=", 1)[1] for p in header.split(",") if p.startswith("v1=")]
    t = parts.get("t", "")
    if not t.isdigit() or abs(time.time() - int(t)) > 300:
        return False
    expected = hmac.new(STRIPE_WEBHOOK_SECRET.encode(), f"{t}.".encode() + payload, hashlib.sha256).hexdigest()
    return any(hmac.compare_digest(expected, s) for s in sigs)


def activate(c, user_id):
    row = c.execute("SELECT founding FROM users WHERE id=?", (user_id,)).fetchone()
    founding = row["founding"] if row else 0
    if not founding:
        n = c.execute("SELECT COUNT(*) FROM users WHERE founding=1").fetchone()[0]
        founding = 1 if n < FOUNDING_LIMIT else 0
    c.execute("UPDATE users SET status='active', founding=? WHERE id=?", (founding, user_id))


# ---------------------------------------------------------------- request handler

class Handler(BaseHTTPRequestHandler):
    server_version = "Vault/1.0"

    # ----- plumbing
    def log_message(self, fmt, *args):
        sys.stderr.write("%s %s\n" % (self.command, self.path))

    def cookies(self):
        c = SimpleCookie()
        try:
            c.load(self.headers.get("Cookie", ""))
        except Exception:
            pass
        return {k: v.value for k, v in c.items()}

    def setup_request(self):
        self.out_cookies = []
        ck = self.cookies()
        self.csrf = ck.get("csrf") or ""
        if not re.fullmatch(r"[A-Za-z0-9_-]{20,64}", self.csrf):
            self.csrf = secrets.token_urlsafe(24)
            self.out_cookies.append(self.cookie_header("csrf", self.csrf, 60 * 60 * 24 * 30))
        self.user = None
        tok = ck.get("sid", "")
        if tok:
            with db() as c:
                row = c.execute("SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token=? AND s.created_at>?",
                                (hashlib.sha256(tok.encode()).hexdigest(), time.time() - 60 * 60 * 24 * 30)).fetchone()
                if row and row["status"] != "suspended":
                    self.user = row
        parsed = urllib.parse.urlparse(self.path)
        self.route = parsed.path
        self.query = {k: v[0] for k, v in urllib.parse.parse_qs(parsed.query).items()}

    def cookie_header(self, name, value, max_age):
        sec = "; Secure" if SECURE_COOKIES else ""
        return f"{name}={value}; Path=/; Max-Age={max_age}; HttpOnly; SameSite=Lax{sec}"

    def send(self, body, status=200, ctype="text/html; charset=utf-8"):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "same-origin")
        for ck in self.out_cookies:
            self.send_header("Set-Cookie", ck)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def redirect(self, to, msg=""):
        if msg:
            to += ("&" if "?" in to else "?") + "msg=" + msg
        self.send_response(303)
        self.send_header("Location", to)
        for ck in self.out_cookies:
            self.send_header("Set-Cookie", ck)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def page(self, title, body, status=200, wide=False):
        self.send(layout(title, body, self.user, self.csrf, self.query.get("msg", ""), wide, self.route if status == 200 else ""), status)

    def not_found(self):
        self.page("Not found", '<section class="narrow"><h1>Page not found</h1><p>That page does not exist or you do not have access to it.</p><p><a href="/">Go to the home page</a></p></section>', 404)

    def base_url(self):
        if BASE_URL:
            return BASE_URL
        host = self.headers.get("Host", f"localhost:{PORT}")
        return ("https://" if SECURE_COOKIES else "http://") + host

    def read_body(self, limit=200_000):
        n = int(self.headers.get("Content-Length") or 0)
        if n > limit:
            return None
        return self.rfile.read(n) if n else b""

    def form(self, raw):
        return {k: v[0].strip() for k, v in urllib.parse.parse_qs(raw.decode("utf-8", "replace"), keep_blank_values=True).items()}

    def login_session(self, user_id):
        tok = secrets.token_urlsafe(32)
        with db() as c:
            c.execute("INSERT INTO sessions(token,user_id,created_at) VALUES(?,?,?)",
                      (hashlib.sha256(tok.encode()).hexdigest(), user_id, time.time()))
        self.out_cookies.append(self.cookie_header("sid", tok, 60 * 60 * 24 * 30))

    def need_member(self):
        if not self.user:
            self.redirect("/login?next=" + urllib.parse.quote(self.route))
            return False
        if not is_active(self.user):
            self.redirect("/account")
            return False
        return True

    # ----- dispatch
    GET_ROUTES = []
    POST_ROUTES = []

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        self.setup_request()
        if self.route in ("/logo.svg", "/favicon.ico"):
            self.out_cookies = []
            return self.send(LOGO_SVG, ctype="image/svg+xml")
        if self.route == "/robots.txt":
            self.out_cookies = []
            return self.send(ROBOTS_TXT, ctype="text/plain; charset=utf-8")
        if self.route == "/sitemap.xml":
            self.out_cookies = []
            return self.send(sitemap_xml(), ctype="application/xml; charset=utf-8")
        if self.route == "/static/style.css":
            css = os.path.join(HERE, "static", "style.css")
            if not os.path.exists(css):
                css = os.path.join(HERE, "style.css")
            with open(css, "rb") as f:
                self.out_cookies = []
                return self.send(f.read(), ctype="text/css; charset=utf-8")
        for pattern, fn in self.GET_ROUTES:
            m = re.fullmatch(pattern, self.route)
            if m:
                return fn(self, *m.groups())
        self.not_found()

    def do_POST(self):
        self.setup_request()
        raw = self.read_body()
        if raw is None:
            return self.send("Request too large", 413, "text/plain")
        if self.route == "/stripe/webhook":
            return self.stripe_webhook(raw)
        f = self.form(raw)
        if not hmac.compare_digest(f.get("csrf", ""), self.cookies().get("csrf", "")) or not f.get("csrf"):
            return self.page("Form expired", '<section class="narrow"><h1>That form expired</h1><p>Go back, reload the page and try again.</p></section>', 400)
        for pattern, fn in self.POST_ROUTES:
            m = re.fullmatch(pattern, self.route)
            if m:
                return fn(self, f, *m.groups())
        self.not_found()

    # ================================================================ public pages
    def home(self):
        # Everyone, members included, sees the landing page at the home address.
        # Members still land on the Idea Board right after logging in.
        self.landing()

    def landing(self):
        """The public landing page: a full description of the club. Also served at /about for members."""
        ins, fnd, inv = (TIERS[k] for k in ("insider", "founder", "investor"))
        with db() as c:
            members = c.execute("SELECT COUNT(*) FROM users WHERE status='active'").fetchone()[0]
            ideas = c.execute("SELECT COUNT(*) FROM ideas").fetchone()[0]
            founding_left = max(0, FOUNDING_LIMIT - c.execute("SELECT COUNT(*) FROM users WHERE founding=1").fetchone()[0])
        member_view = is_active(self.user)

        def _img(key, cls, w):
            pid, alt = LP_PHOTOS[key]
            return f'<img class="{cls}" src="{_ux(pid, w)}" alt="{e(alt)}" loading="lazy" decoding="async">'
        cta = ('<a class="btn" href="/ideas">Go to the Idea Board</a>' if member_view else
               '<a class="btn" href="/apply">Apply for membership</a><a class="btn btn-ghost on-dark" href="/login">Member log in</a>')

        steps = [
            ("Apply", "Tell us who you are, what you are building and which tier you want. Applying is free and takes about five minutes."),
            ("Get approved", "A club admin reviews every application, usually within 48 hours. This is what keeps the club serious and spam-free."),
            ("Join", "Once approved, activate your membership with a secure card payment through Stripe. Cancel any time."),
            ("Post and get feedback", "Share your idea on an Idea Card in the right industry room. Members vote, comment and offer to help."),
            ("Pitch and grow", "Top-voted ideas pitch live to investor members each month. From there you find partners, backers or customers."),
        ]
        steps_html = "".join(f'<li><h3>{e(t)}</h3><p>{e(d)}</p></li>' for t, d in steps)

        features = [
            ("Idea Board", "The main feed of every idea in the club. Search it, filter by industry and stage, and sort by newest or most votes."),
            (f"{len(CATEGORIES)} industry rooms", "Every idea lives in a room for its industry, from fashion and food to AI, real estate, medical devices and franchises."),
            ("NDA Vault", "A locked area for sensitive ideas and inventions. Members must accept the club non-disclosure agreement before they can read the details."),
            ("Pitch Night", "A monthly live video event. The five ideas with the most votes from the last 45 days pitch to investor members."),
            ("Crowdfund Corner", "Members list their Kickstarter, Indiegogo or equity crowdfunding campaigns so the club can back them early."),
            ("Investor interest", "Investors tap I am interested on any idea. The founder sees who is interested and can reach out straight away."),
            ("Private messages", "Talk one to one with any member to swap details, set up calls or work out a partnership."),
            ("Member directory", "Find people by role, skill or city: designers, engineers, marketers, manufacturers and investors."),
            ("Help and tutorials", "A full FAQ and step-by-step guides for entrepreneurs, inventors and investors, so nobody gets lost."),
        ]
        feat_html = "".join(f'<article class="feat"><h3>{e(t)}</h3><p>{e(d)}</p></article>' for t, d in features)

        def tick(on):
            return '<td class="yes">✓</td>' if on is True else (f'<td class="part">{e(on)}</td>' if on else '<td class="no">–</td>')
        compare_rows = [
            ("Read every idea and industry room", True, True, True),
            ("Vote and give feedback", True, True, True),
            ("Member directory and profiles", True, True, True),
            ("Pitch Night leaderboard and live calls", True, True, True),
            ("Post your own ideas and inventions", False, True, False),
            ("Post to the NDA Vault", False, True, False),
            ("List a crowdfunding campaign", False, True, False),
            ("Start private conversations", "Reply only", True, True),
            ("Mark interest on ideas", False, False, True),
            ("Verified Investor badge", False, False, True),
        ]
        compare = "".join(f'<tr><th scope="row">{e(r[0])}</th>{tick(r[1])}{tick(r[2])}{tick(r[3])}</tr>' for r in compare_rows)
        tiers = "".join(f'''<article class="tier{' feature' if k == 'founder' else ''}">
            <h3>{e(t["name"])}</h3><p class="price">${t["price"]}<small> / month</small></p>
            <p class="muted">{e({"insider": "For people who want to learn, vote and give feedback.", "founder": "For entrepreneurs and inventors with ideas to share.", "investor": "For people looking for businesses to back."}[k])}</p>
            <ul>{"".join(f"<li>{e(p)}</li>" for p in t["perks"])}</ul>
            {"" if member_view else f'<a class="btn" href="/apply?tier={k}">Apply as {e(t["name"])}</a>'}</article>''' for k, t in TIERS.items())
        cats = "".join(f'<div class="room"><span class="code">{i + 1:02d}</span><div><h4>{e(n)}</h4><p>{e(d)}</p></div></div>' for i, (_, n, d) in enumerate(CATEGORIES))
        teaser = [
            ("When am I charged?", "Only after an admin approves your application. Applying is free."),
            ("Can someone steal my idea?", "Only approved, paying members can see ideas, and sensitive work can go in the NDA Vault. Share only what you need to, and file a provisional patent before sharing the details of an invention."),
            ("Does the club handle investment money?", "No. The club is a meeting place. Investors and founders make their own agreements with their own lawyers, and crowdfunding runs on outside platforms."),
            ("Can I cancel?", "Yes, any time from your profile. You keep access until the end of the month you paid for."),
            ("I have an idea but no business yet. Can I join?", "Yes. Many members start at the Idea stage. The club exists to help you take the next step."),
        ]
        teaser_html = "".join(f'<details class="faq"><summary>{e(q)}</summary><p>{e(a)}</p></details>' for q, a in teaser)

        body = f'''
{LP_CSS}
<section class="lp-hero photo" style="--hero:url('{_ux(LP_PHOTOS["hero"][0], 1800)}')" role="img" aria-label="{e(LP_PHOTOS["hero"][1])}">
  <div class="lp-hero-in">
    <img class="hero-mark" src="/logo.svg" alt="{e(CLUB_NAME)} logo" width="64" height="64">
    <p class="eyebrow">Members only · Paid entry · Every member vetted</p>
    <h1>Where ideas become <span>companies</span></h1>
    <p class="lede">{e(CLUB_NAME)} is a private, paid club where entrepreneurs and inventors share business ideas, get honest feedback, find partners, and meet investors who are here to back new companies.</p>
    <div class="row">{cta}</div>
    <dl class="facts"><div><dt>Members</dt><dd>{members}</dd></div><div><dt>Ideas posted</dt><dd>{ideas}</dd></div><div><dt>Industry rooms</dt><dd>{len(CATEGORIES)}</dd></div><div><dt>Founding spots left</dt><dd>{founding_left}</dd></div></dl>
  </div>
</section>

<section class="block lp-intro">
  <div class="lp-split"><div>
  <p class="eyebrow">What it is</p>
  <h2>A private room for people who build things</h2>
  <p>Most good ideas die because the person who had them never found the right feedback, partner or backer. Public social media is noisy, and nobody wants to post a real idea where anyone can copy it.</p>
  <p>{e(CLUB_NAME)} fixes that. Every member applies, is approved by a club admin, and pays to be here. Inside, you post ideas in the room for your industry, get feedback from people who take it seriously, and connect directly with investors who pay to see new opportunities.</p>
  </div><figure>{_img("skyline", "lp-photo", 1000)}</figure></div>
  <div class="pillars">
    <div><h3>Share</h3><p>Post your idea on a simple Idea Card and lock sensitive inventions in the NDA Vault.</p></div>
    <div><h3>Connect</h3><p>Find co-founders, makers, marketers and mentors in the member directory.</p></div>
    <div><h3>Fund</h3><p>Pitch to investor members and promote your crowdfunding campaign to the club.</p></div>
  </div>
</section>

<section class="block"><p class="eyebrow">How it works</p><h2>From application to Pitch Night</h2><ol class="lp-steps">{steps_html}</ol></section>

<section class="block"><p class="eyebrow">Who it is for</p><h2>Three kinds of members</h2>
<div class="grid3">
 <article class="card who">{_img("entrepreneurs", "who-photo", 700)}<h3>Entrepreneurs</h3><p>You have a business idea, or a business you want to grow.</p><ul><li>Post ideas and get real feedback</li><li>Find a co-founder or team</li><li>Climb the votes to pitch at Pitch Night</li><li>Promote your crowdfunding campaign</li></ul><p class="tierhint">Best tier: Founder, ${fnd["price"]}/month</p></article>
 <article class="card who">{_img("inventors", "who-photo", 700)}<h3>Inventors</h3><p>You have a product, prototype or patent and need a path to market.</p><ul><li>Share safely in the NDA Vault</li><li>Meet manufacturers and licensing partners</li><li>Team up with entrepreneurs who can sell it</li><li>Pitch to investors</li></ul><p class="tierhint">Best tier: Founder, ${fnd["price"]}/month</p></article>
 <article class="card who">{_img("investors", "who-photo", 700)}<h3>Investors</h3><p>You want early access to new businesses and the people behind them.</p><ul><li>Browse ideas by industry and stage</li><li>Mark interest and message founders</li><li>Reserved seats at Pitch Night</li><li>Verified Investor badge</li></ul><p class="tierhint">Best tier: Investor, ${inv["price"]}/month</p></article>
</div>
<p class="muted">Not ready to post yet? The Insider tier, ${ins["price"]}/month, lets you read, vote and give feedback.</p></section>

<section class="block"><p class="eyebrow">Inside the club</p><h2>Everything you get as a member</h2><div class="feats">{feat_html}</div></section>

<section class="block lp-sample"><div class="lp-sample-text"><p class="eyebrow">The Idea Card</p><h2>Every idea, in the same clear format</h2>
<p>Members post ideas on a simple card, so feedback and investor reviews are quick and fair. Each card has a title, an industry room, a stage, the problem, the solution, the customer and what the founder needs.</p>
<p class="muted">Stages: <strong>Idea</strong> (on paper), <strong>Prototype</strong> (built, not selling), <strong>Launched</strong> (first customers), <strong>Scaling</strong> (revenue, ready to grow).</p></div>
<article class="idea sample" aria-label="Example Idea Card"><div class="idea-meta"><span class="cat">Consumer Products &amp; Inventions</span><span class="chip stage-prototype">Prototype</span><span class="chip vault">NDA Vault</span></div>
<h3>One-hand jar opener for people with arthritis</h3>
<dl class="sample-dl"><dt>Problem</dt><dd>Millions of people with arthritis struggle with sealed jars every day.</dd><dt>Solution</dt><dd>A wall-mounted gripper that opens any lid with a push. Provisional patent filed.</dd><dt>Customer</dt><dd>Seniors, caregivers, pharmacies</dd><dt>Needs</dt><dd>A licensing partner or $40,000 for tooling</dd></dl>
<p class="by">Example card · ▲ 18 votes · 7 comments · 2 investors interested</p></article></section>

<section class="block" id="tiers"><p class="eyebrow">Membership</p><h2>Simple monthly pricing</h2><div class="grid3">{tiers}</div>
<div class="tablewrap lp-compare"><table><thead><tr><th>Compare tiers</th><th>Insider<br>${ins["price"]}</th><th>Founder<br>${fnd["price"]}</th><th>Investor<br>${inv["price"]}</th></tr></thead><tbody>{compare}</tbody></table></div>
<p class="muted">The first {FOUNDING_LIMIT} members get a permanent Founding Member badge. You are only charged after your application is approved. Cancel any time.</p></section>

<section class="block"><p class="eyebrow">{len(CATEGORIES)} industry rooms</p><h2>A room for every kind of business</h2><div class="rooms">{cats}</div></section>

<section class="block"><p class="eyebrow">Trust and safety</p><h2>Built to protect members and their ideas</h2>
<div class="feats">
 <article class="feat"><h3>Every member is vetted</h3><p>No one gets in without an approved application and a paid membership.</p></article>
 <article class="feat"><h3>NDA Vault</h3><p>Sensitive ideas stay locked until a member accepts the club NDA.</p></article>
 <article class="feat"><h3>No money held by the club</h3><p>The club never collects or holds investment money. Deals are made directly, with your own lawyer.</p></article>
 <article class="feat"><h3>Secure payments</h3><p>Membership payments are handled by Stripe. The club never sees your card number.</p></article>
 <article class="feat"><h3>Active moderation</h3><p>Admins remove spam and suspend members who break the <a href="/rules">club rules</a>.</p></article>
 <article class="feat"><h3>Cancel any time</h3><p>No contracts. Manage or cancel your membership from your profile.</p></article>
</div></section>

<section class="block"><p class="eyebrow">Questions</p><h2>Common questions</h2><div class="faqs">{teaser_html}</div>
<p><a href="/help">See all questions, help and tutorials</a></p></section>

<section class="lp-cta photo" style="--cta:url('{_ux(LP_PHOTOS["cta"][0], 1800)}')"><h2>Your next company could start here</h2>
<p>Apply today. Founding Member spots left: {founding_left} of {FOUNDING_LIMIT}.</p><div class="row">{cta}</div></section>'''
        self.page("Members-only club for entrepreneurs, inventors and investors", body)

    def help(self):
        with db() as c:
            s = dict(c.execute("SELECT key, value FROM settings").fetchall())
        ins, fnd, inv = (TIERS[k] for k in ("insider", "founder", "investor"))
        support = s.get("support_email", "").strip()
        contact = (f'<a href="/contact">Send us a message</a>, or email <strong class="selectable">{e(support)}</strong>.' if support
                   else '<a href="/contact">Send us a message</a> and the club admin will reply by email.')
        faq = [
            ("Membership", [
                ("What is " + CLUB_NAME + "?",
                 "A private, paid club where entrepreneurs and inventors share business ideas, get feedback, find partners and meet investors. Every member is approved before they join."),
                ("Why is it paid?",
                 "Paid entry keeps the club small and serious. It keeps out spam, people selling courses, and anyone just looking to copy ideas."),
                ("How much does it cost?",
                 f'Insider is ${ins["price"]} a month, Founder is ${fnd["price"]} a month and Investor is ${inv["price"]} a month. You can cancel any time.'),
                ("Which tier should I choose?",
                 "Choose Insider if you want to read, vote and give feedback. Choose Founder if you want to post your own ideas or inventions. Choose Investor if you want to find businesses to back and talk to founders directly."),
                ("When am I charged?",
                 "Only after an admin approves your application. Applying is free."),
                ("How long does approval take?",
                 "Usually within 48 hours. Log in and open My application to check your status."),
                ("What is a Founding Member?",
                 f"The first {FOUNDING_LIMIT} members get a permanent Founding Member badge on their profile."),
                ("How do I cancel or change my card?",
                 "Open your profile and choose Manage billing or cancel. You keep access until the end of the month you paid for."),
                ("Can I change my tier?",
                 "Yes. Ask the club admin and they will move you to a different tier."),
            ]),
            ("Ideas and privacy", [
                ("Who can see my idea?",
                 "Only paying, approved members. Ideas are never shown to the public."),
                ("What is the NDA Vault?",
                 "A locked area for sensitive ideas and inventions. Members must accept the club non-disclosure agreement before they can open a Vault idea. Everyone else sees only the title and category."),
                ("Is my idea fully protected?",
                 "No system can fully stop someone copying an idea. Use the NDA Vault for sensitive work, share only what you need to, and file a provisional patent before sharing the details of an invention."),
                ("Which category should I pick?",
                 f"Pick the industry your customers are in. There are {len(CATEGORIES)} rooms. If nothing fits, use Professional Services and tell the admin which room you would like added."),
                ("What do the stages mean?",
                 "Idea: still on paper. Prototype: built, not selling yet. Launched: you have first customers. Scaling: you have revenue and want to grow."),
                ("Can I edit or delete my idea?",
                 "Yes. Open your idea and choose Edit or Delete."),
            ]),
            ("Investing and crowdfunding", [
                ("Does the club invest money or hold money?",
                 "No. The club is a meeting place. It does not collect, hold or move investment money, sell shares, or take a cut of money raised."),
                ("How do I raise money from members?",
                 "Talk with investor members through private messages and work out any deal with your own lawyer. For crowdfunding, run the campaign on Kickstarter, Indiegogo or a registered equity crowdfunding portal, then add the link to your idea so it shows in Crowdfund Corner."),
                ("What does the Verified Investor badge mean?",
                 "It means the member pays for the Investor tier. It is not a check of their wealth or experience. Always do your own homework before any deal."),
                ("How do I get picked for Pitch Night?",
                 "The ideas with the most member votes from the last 45 days are invited to pitch live to investor members each month. See the Pitch Night page for the date and leaderboard."),
            ]),
            ("Account", [
                ("I forgot my password.",
                 "Contact the club admin. They can give you a temporary password, and you can then log in and keep using your account."),
                ("Can I change my name or profile?",
                 "Yes. Open your profile from your name at the top of any page."),
                ("Why can't I start a conversation?",
                 "Starting new conversations is part of the Founder and Investor tiers. Insider members can reply to anyone who messages them."),
                ("How do I report a member or a post?",
                 "Message the club admin with a link to the post. Admins can remove posts and suspend members who break the club rules."),
            ]),
        ]
        faq_html = "".join(
            f'<h3 class="faq-group">{e(group)}</h3>' + "".join(
                f'<details class="faq"><summary>{e(q)}</summary><p>{e(a)}</p></details>' for q, a in items)
            for group, items in faq)

        def tut(tid, title, who, steps):
            lis = "".join(f'<li><h4>{e(h)}</h4><p>{body}</p></li>' for h, body in steps)
            return f'<article class="tut" id="{tid}"><p class="eyebrow">{e(who)}</p><h3>{e(title)}</h3><ol class="tsteps">{lis}</ol></article>'

        tutorials = [
            tut("start", "Join the club", "Everyone", [
                ("Apply", 'Open <a href="/apply">Apply</a>, fill in your details, pick a tier and agree to the club rules. Applying is free.'),
                ("Wait for approval", "An admin reviews your application, usually within 48 hours. Log in any time to check My application."),
                ("Activate your membership", "Once approved, log in and choose Pay and join. Payment is handled securely by Stripe."),
                ("Finish your profile", 'Open <a href="/profile">your profile</a> and add your city, a short bio and your skills, so other members know what you bring.'),
                ("Look around", 'Browse the <a href="/ideas">Idea Board</a>, vote for ideas you like and leave helpful feedback.'),
            ]),
            tut("entrepreneurs", "Post your first business idea", "Entrepreneurs (Founder tier)", [
                ("Open the form", 'Choose <a href="/ideas/new">Post an idea</a> at the top of the Idea Board.'),
                ("Fill in the Idea Card", "Give it a clear title, then describe the problem, your solution, who the customer is and what you need from the club, such as a partner, feedback or funding."),
                ("Pick a category and stage", "The category puts your idea in the right industry room. The stage tells investors how far along you are."),
                ("Post it", "Your idea goes live on the board right away."),
                ("Reply to feedback", "Answer comments, update the idea as it improves, and message members who offer to help."),
                ("Aim for Pitch Night", 'The most-voted ideas each month are invited to pitch to investors. Watch your rank on <a href="/pitch">Pitch Night</a>.'),
            ]),
            tut("inventors", "Share an invention safely", "Inventors (Founder tier)", [
                ("Protect it first", "Before sharing details, consider filing a provisional patent application. It is low cost and gives you a filing date."),
                ("Post to the NDA Vault", "When you post your idea, tick Put this in the NDA Vault. Only members who accept the club NDA can read the details."),
                ("Share only what you need", "Describe what it does and who it helps. Keep exact designs and formulas for private conversations."),
                ("Find partners", 'Search the <a href="/members">member directory</a> for manufacturers, marketers and investors, and message them directly.'),
                ("Add a crowdfunding link", "If you launch a pre-order campaign on Kickstarter or Indiegogo, edit your idea and add the link. It will appear in Crowdfund Corner."),
            ]),
            tut("investors", "Find and back ideas", "Investors (Investor tier)", [
                ("Filter the board", 'On the <a href="/ideas">Idea Board</a>, choose the categories and stages you invest in and sort by most votes.'),
                ("Open the NDA Vault", "Accept the club NDA once to read Vault inventions."),
                ("Mark interest", "Choose I am interested on any idea. The founder sees your name and can reach out."),
                ("Message founders", "Use Message on any idea or profile to ask questions privately."),
                ("Join Pitch Night", "Attend the monthly live pitches. The date and call link are on the Pitch Night page."),
                ("Do your own homework", "The club does not check deals. Use your own lawyer and accountant before investing."),
            ]),
        ]
        if self.user and self.user["is_admin"]:
            tutorials.append(tut("admins", "Run the club", "Admins only", [
                ("Review applications", 'Open <a href="/admin">Admin</a>. Approve asks the member to pay. Approve free activates them without payment, which works well for your first investors.'),
                ("Manage members", "Change a member's tier, suspend someone who breaks the rules, or give a member a temporary password if they forget theirs."),
                ("Set up Pitch Night", "Enter the next date and the video call link. Members see it on the Pitch Night page."),
                ("Add your support email", "Enter it in the Admin settings so it shows on this Help page."),
                ("Keep the club active", "Post weekly, welcome new members, and feature good ideas. An active club keeps members paying."),
            ]))
        jump = "".join(f'<a class="tab" href="#{tid}">{e(lbl)}</a>' for tid, lbl in
                       [("start", "Join the club"), ("entrepreneurs", "Entrepreneurs"), ("inventors", "Inventors"), ("investors", "Investors")]
                       + ([("admins", "Admins")] if self.user and self.user["is_admin"] else []))
        problems = [
            ("I can't log in", "Check the email address you applied with. After 10 wrong tries the site pauses logins for 10 minutes. If you forgot your password, contact the club admin."),
            ("The site keeps sending me to My application", "Your membership is not active yet. Either your application is still being reviewed, or you were approved and still need to pay."),
            ("A form says it expired", "Go back, reload the page and send the form again. This protects your account from fake forms on other websites."),
            ("I can't read an idea", "It is in the NDA Vault. Open it and accept the club NDA."),
            ("I can't post an idea", "Posting ideas is part of the Founder tier. Ask the admin to change your tier."),
            ("My payment failed or my access stopped", "Open your profile and choose Manage billing or cancel to update your card. Access comes back once the payment goes through."),
        ]
        prob_html = "".join(f'<div class="prob"><h4>{e(t)}</h4><p>{e(d)}</p></div>' for t, d in problems)
        body = f'''<section class="helphead"><p class="eyebrow">FAQ, Help and Tutorials</p><h1>How can we help?</h1>
<p class="muted narrowp">Answers to common questions, fixes for common problems, and step-by-step guides for every kind of member.</p>
<div class="tabs"><a class="tab on" href="#faq">FAQ</a><a class="tab" href="#help">Help</a><a class="tab" href="#tutorials">Tutorials</a></div></section>
<section class="block" id="faq"><h2>Frequently asked questions</h2><div class="faqs">{faq_html}</div></section>
<section class="block" id="help"><h2>Help with common problems</h2><div class="probs">{prob_html}</div>
<div class="cfbox"><h3>Still stuck?</h3><p>{contact}</p></div></section>
<section class="block" id="tutorials"><h2>Tutorials</h2><p class="muted">Pick the guide that matches you.</p><div class="tabs">{jump}</div><div class="tuts">{"".join(tutorials)}</div></section>'''
        self.page("FAQ, Help and Tutorials", body)

    def contact(self, f=None, error=""):
        f = f or {}
        if not f and self.user:
            f = {"name": self.user["name"], "email": self.user["email"]}
        with db() as c:
            row = c.execute("SELECT value FROM settings WHERE key='support_email'").fetchone()
        support = (row["value"] if row else "").strip()
        err = f'<p class="error" role="alert">{e(error)}</p>' if error else ""
        direct = f'<p class="muted">Prefer email? Write to <strong class="selectable">{e(support)}</strong>.</p>' if support else ""
        topics = [("", "Choose a topic")] + CONTACT_TOPICS
        body = f'''<section class="narrow"><p class="eyebrow">Contact us</p><h1>Send us a message</h1>
<p class="muted">Questions about membership, partnerships, investing or anything else. We usually reply within 2 business days.</p>{direct}{err}
<form method="post" action="/contact" class="stack">{csrf_input(self.csrf)}
<div class="two">{field("Your name", "name", f.get("name"), required=True, attrs='maxlength="80" autocomplete="name"')}{field("Business name", "business", f.get("business"), hint="Optional", attrs='maxlength="120" autocomplete="organization"')}</div>
{field("Email", "email", f.get("email"), "email", True, "So we can reply to you", 'maxlength="200" autocomplete="email"')}
{select("What is this about?", "topic", topics, f.get("topic", ""))}
{field("Message", "body", f.get("body"), "textarea", True, attrs='maxlength="3000" rows="6"')}
<label aria-hidden="true" style="position:absolute;left:-9999px;width:1px;height:1px;overflow:hidden">Leave this empty <input type="text" name="company_site" tabindex="-1" autocomplete="off"></label>
<button class="btn">Send message</button></form></section>'''
        self.page("Contact us", body)

    def contact_post(self, f):
        if f.get("company_site"):
            return self.redirect("/contact", "contacted")
        name = f.get("name", "").strip()[:80]
        email = f.get("email", "").strip().lower()[:200]
        body = f.get("body", "").strip()[:3000]
        if not name or not body:
            return self.contact(f, "Fill in your name and a message.")
        if not re.fullmatch(r"[^@\s<>]+@[^@\s<>]+\.[^@\s<>]+", email):
            return self.contact(f, "Enter a valid email address so we can reply.")
        if f.get("topic") not in CONTACT_TOPIC:
            return self.contact(f, "Choose what your message is about.")
        ip = (self.headers.get("X-Forwarded-For", "").split(",")[0].strip() or self.client_address[0])[:64]
        if contact_limited(ip):
            return self.contact(f, "Too many messages for now. Please try again later or email us.")
        CONTACT_HITS.setdefault(ip, []).append(time.time())
        with db() as c:
            c.execute("INSERT INTO contact_messages(name,business,email,topic,body,created_at) VALUES(?,?,?,?,?,?)",
                      (name, f.get("business", "").strip()[:120], email, f["topic"], body, now()))
        self.redirect("/contact", "contacted")

    def rules(self):
        body = '''<section class="narrow prose"><p class="eyebrow">Club rules</p><h1>How the club works</h1>
<h2>Membership</h2><p>Membership is by application and paid monthly. We approve every member before they are charged. You can cancel any time from your profile.</p>
<h2>Sharing ideas</h2><p>Ideas on the main board can be read by every member. Ideas marked for the NDA Vault can only be opened by members who have accepted the club NDA. Even so, do not post anything you could not afford to have copied. Inventors should file a provisional patent application before sharing details of an invention.</p>
<h2>Respect</h2><p>Give honest, useful feedback. No spam, no selling courses or services in idea threads, no harassment. Admins may remove posts and suspend members who break these rules.</p>
<h2>Money and investing</h2><p>The club is a meeting place. It does not sell securities, hold or move investor money, take a share of funds raised, or give investment advice. Investors and founders make their own agreements with their own lawyers. Equity crowdfunding must run through a registered funding portal. Rewards and pre-order campaigns (such as Kickstarter or Indiegogo) can be listed in Crowdfund Corner.</p>
<h2>Investors</h2><p>The Verified Investor badge means a member pays for the Investor tier. It is not a check of their wealth or accreditation. Do your own due diligence.</p></section>'''
        self.page("Club rules", body)

    def legal_contact(self):
        with db() as c:
            row = c.execute("SELECT value FROM settings WHERE key='support_email'").fetchone()
        return (row["value"] if row and row["value"].strip() else "support@entrepreneurideavault.com").strip()

    def privacy(self):
        em = e(self.legal_contact())
        body = f"""<section class="narrow prose"><p class="eyebrow">Legal</p><h1>Privacy Policy</h1>
<p class="muted">Effective December 5, 2026</p>
<p>This policy explains what information {e(CLUB_NAME)} ("the club", "we", "us") collects when you visit entrepreneurideavault.com or become a member, how we use it, who we share it with, and the choices you have.</p>

<h2>Information we collect</h2>
<p><strong>When you apply or become a member:</strong> your name, email address, a password (stored only as a secure one-way hash, never in readable form), your role (entrepreneur, inventor or investor), your membership tier, and anything you choose to add to your profile, such as a bio, location, skills and website.</p>
<p><strong>What you post in the club:</strong> ideas, comments, votes, investor interest, private messages between members, and the date you accepted the club NDA.</p>
<p><strong>When you contact us:</strong> your name, business name, email address, topic and message.</p>
<p><strong>Payments:</strong> membership payments are handled by Stripe. We never see or store your full card number. We keep only the Stripe customer and subscription references needed to link your payment to your membership.</p>
<p><strong>Technical information:</strong> our hosting provider keeps standard server logs, which include IP addresses, browser type and the pages requested. We use IP addresses briefly to limit repeated login attempts and contact-form spam.</p>

<h2>Cookies</h2>
<p>We use only the cookies the site needs to work: one that keeps you logged in and one that protects forms against forgery. We do not use advertising or tracking cookies, and we do not run analytics that profile you.</p>

<h2>How we use your information</h2>
<ul><li>To review applications and run your membership</li><li>To show your profile, ideas and comments to other approved members</li><li>To process payments and manage subscriptions through Stripe</li><li>To reply to messages and give support</li><li>To keep the club safe, prevent spam and abuse, and enforce the club rules</li><li>To meet legal, tax and accounting obligations</li></ul>
<p>We do not sell your personal information, and we do not share it for advertising.</p>

<h2>Who can see what</h2>
<p>Ideas, comments, profiles and the member directory are visible only to approved, paying members, never to the public. Ideas in the NDA Vault can be opened only by members who have accepted the club NDA. Private messages are visible to the sender and the recipient. Club admins can see member information and content when needed to run and moderate the club.</p>

<h2>Service providers we share information with</h2>
<ul><li><strong>Stripe</strong>, for payments and billing</li><li><strong>Render</strong>, which hosts the website and its database</li><li><strong>Namecheap</strong>, which forwards email sent to our support address</li><li><strong>Google Fonts</strong> and <strong>Unsplash</strong>, which serve the site's fonts and photos; your browser contacts them directly, so they receive your IP address</li></ul>
<p>Each provider handles information under its own privacy policy. We may also disclose information if the law requires it, or to protect the rights and safety of the club and its members.</p>

<h2>How long we keep it</h2>
<p>We keep your account information while you are a member. If you ask us to delete your account, we delete your profile, ideas, comments, votes and messages, except for records we must keep for legal, tax or accounting reasons, such as payment records held by Stripe. Server logs are kept for a limited time by our hosting provider.</p>

<h2>Your choices and rights</h2>
<p>You can view and update your profile at any time. You can ask us for a copy of your information, ask us to correct it, or ask us to delete your account by writing to <strong class="selectable">{em}</strong> or using the <a href="/contact">contact form</a>. Depending on where you live, you may have additional rights under local law; we will honor them.</p>

<h2>Security</h2>
<p>We use encrypted connections (HTTPS), hashed passwords, protected cookies and limits on login attempts. No system is perfectly secure, so please use a strong, unique password.</p>

<h2>Children</h2>
<p>The club is for adults. You must be at least 18 years old to apply, and we do not knowingly collect information from anyone under 18.</p>

<h2>Changes to this policy</h2>
<p>If we change this policy, we will update the date at the top of this page. For significant changes, we will tell members by email or on the site.</p>

<h2>Contact</h2>
<p>Questions about privacy: <strong class="selectable">{em}</strong> or the <a href="/contact">contact form</a>.</p></section>"""
        self.page("Privacy Policy", body)

    def terms(self):
        em = e(self.legal_contact())
        prices = ", ".join(f'{e(t["name"])} ${t["price"]}' for t in TIERS.values())
        body = f"""<section class="narrow prose"><p class="eyebrow">Legal</p><h1>Terms of Service</h1>
<p class="muted">Effective December 5, 2026</p>
<p>These terms are an agreement between you and {e(CLUB_NAME)} ("the club", "we", "us") for using entrepreneurideavault.com and club membership. By applying, joining or using the site, you agree to these terms, the <a href="/rules">club rules</a> and the <a href="/privacy">Privacy Policy</a>.</p>

<h2>1. Who can join</h2>
<p>You must be at least 18 years old and able to enter a binding agreement. Membership is by application. We may approve or decline any application at our discretion. Give accurate information and keep your password private; you are responsible for activity on your account.</p>

<h2>2. Membership, billing and cancellation</h2>
<ul><li>Membership is a monthly subscription. Current prices: {prices} per month, in US dollars, plus any applicable taxes.</li>
<li>You are charged only after your application is approved, then automatically each month until you cancel.</li>
<li>You can cancel any time from your profile (Manage billing). Your access continues until the end of the month you paid for, and you will not be charged again.</li>
<li>Payments are generally non-refundable, except where the law requires a refund or we choose to give one.</li>
<li>If we change prices, we will tell you before the change applies to your next billing period.</li>
<li>Payments are processed by Stripe under Stripe's own terms.</li></ul>

<h2>3. Your content and ideas</h2>
<p>You keep ownership of everything you post, including your ideas, inventions, comments and messages. You give the club a limited permission to store and display your content to other members so the club can work. This permission ends when you delete the content or your account, except for copies other members already received in messages.</p>
<p>Only post content you have the right to share. Do not post anything illegal, infringing, misleading, hateful or harassing.</p>

<h2>4. Confidentiality and the NDA Vault</h2>
<p>Ideas in the NDA Vault can be opened only by members who accept the club non-disclosure agreement. Members who accept it agree not to share, copy or use a Vault idea without the inventor's written permission. All members agree not to copy or misuse ideas posted anywhere in the club.</p>
<p>We cannot guarantee that no one will misuse an idea. Share only what you need to, and protect inventions with a patent filing before you share details. The club is not responsible for how other members use information you choose to share.</p>

<h2>5. Not an investment platform</h2>
<p>The club is a meeting place. It does not sell or offer securities, act as a broker, dealer or funding portal, hold or move investment money, take a share of money raised, or give investment, legal or tax advice. Any agreement between members is solely between those members, who should use their own lawyers and advisers. The Verified Investor badge means a member pays for the Investor tier; it is not a check of wealth, experience or accreditation. Do your own due diligence.</p>

<h2>6. Conduct and moderation</h2>
<p>Follow the <a href="/rules">club rules</a>. We may remove content and suspend or end any membership that breaks these terms or the rules, or that puts the club or its members at risk. If we end a membership for a serious breach, no refund is due for the remaining period.</p>

<h2>7. Changes to the service and these terms</h2>
<p>We may change or improve the club's features. If we change these terms, we will update the date at the top of this page and tell members about significant changes. Continuing to use the club after a change means you accept the new terms.</p>

<h2>8. Disclaimers</h2>
<p>The club is provided "as is" and "as available". We do not promise that the site will always be available or error-free, or that membership will lead to any partnership, investment, customer or result. Feedback and opinions from members are their own, not ours.</p>

<h2>9. Limitation of liability</h2>
<p>To the fullest extent the law allows, the club is not liable for indirect, incidental or consequential losses, lost profits, or losses caused by other members. Our total liability for any claim is limited to the membership fees you paid in the three months before the claim.</p>

<h2>10. Governing law</h2>
<p>These terms are governed by the laws of the State of Florida, USA. Any dispute will be handled in the state or federal courts located in Florida, unless the law where you live gives you the right to bring a claim locally.</p>

<h2>11. Contact</h2>
<p>Questions about these terms: <strong class="selectable">{em}</strong> or the <a href="/contact">contact form</a>.</p></section>"""
        self.page("Terms of Service", body)

    # ----- apply / login
    def apply_form(self, f=None, error=""):
        f = f or {"tier": self.query.get("tier", "founder")}
        err = f'<p class="error" role="alert">{e(error)}</p>' if error else ""
        tier_opts = [(k, f'{t["name"]} · ${t["price"]}/month') for k, t in TIERS.items()]
        body = f'''<section class="narrow"><p class="eyebrow">Membership application</p><h1>Apply to join</h1>
<p class="muted">We review every application. You are only charged after you are approved.</p>{err}
<form method="post" action="/apply" class="stack">{csrf_input(self.csrf)}
{field("Full name", "name", f.get("name"), required=True, attrs='maxlength="80" autocomplete="name"')}
{field("Email", "email", f.get("email"), "email", True, attrs='autocomplete="email"')}
{field("Password", "password", "", "password", True, "At least 10 characters", 'minlength="10" autocomplete="new-password"')}
<div class="two">{select("I am mainly", "role", list(ROLES.items()), f.get("role", "entrepreneur"))}{select("Membership tier", "tier", tier_opts, f.get("tier", "founder"))}</div>
{field("City and state", "location", f.get("location"), attrs='maxlength="80"')}
{field("Tell us about you and what you are building", "bio", f.get("bio"), "textarea", True, attrs='maxlength="1500"')}
{field("Website or LinkedIn", "website", f.get("website"), "url", hint="Must start with https://", attrs='placeholder="https://"')}
<label class="check"><input type="checkbox" name="agree" value="1" required> I am 18 or older and agree to the <a href="/terms" target="_blank">Terms of Service</a>, <a href="/privacy" target="_blank">Privacy Policy</a> and <a href="/rules" target="_blank">club rules</a>, and I understand the club does not hold investor money or sell securities.</label>
<button class="btn">Submit application</button></form>
<p class="muted">Already a member? <a href="/login">Log in</a></p></section>'''
        self.page("Apply", body)

    def apply_post(self, f):
        email = f.get("email", "").lower()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) or len(email) > 200:
            return self.apply_form(f, "Enter a valid email address.")
        if len(f.get("password", "")) < 10:
            return self.apply_form(f, "Use a password of at least 10 characters.")
        if not f.get("name") or not f.get("bio"):
            return self.apply_form(f, "Fill in your name and a short description.")
        if f.get("role") not in ROLES or f.get("tier") not in TIERS:
            return self.apply_form(f, "Choose a role and a tier.")
        if f.get("website") and not safe_url(f["website"]):
            return self.apply_form(f, "Your website must start with https://")
        if f.get("agree") != "1":
            return self.apply_form(f, "Please accept the club rules.")
        with db() as c:
            if c.execute("SELECT 1 FROM users WHERE email=?", (email,)).fetchone():
                return self.apply_form(f, "That email already has an account. Log in instead.")
            cur = c.execute("INSERT INTO users(email,pw_hash,name,role,tier,status,bio,location,website,created_at) VALUES(?,?,?,?,?,'pending',?,?,?,?)",
                            (email, hash_pw(f["password"]), f["name"][:80], f["role"], f["tier"], f["bio"][:1500],
                             f.get("location", "")[:80], safe_url(f.get("website")), now()))
            uid = cur.lastrowid
        self.login_session(uid)
        self.redirect("/account", "applied")

    def login_form(self, error=""):
        err = f'<p class="error" role="alert">{e(error)}</p>' if error else ""
        nxt = self.query.get("next", "/ideas")
        body = f'''<section class="narrow"><h1>Member log in</h1>{err}
<form method="post" action="/login" class="stack">{csrf_input(self.csrf)}<input type="hidden" name="next" value="{e(nxt)}">
{field("Email", "email", "", "email", True, attrs='autocomplete="email"')}
{field("Password", "password", "", "password", True, attrs='autocomplete="current-password"')}
<button class="btn">Log in</button></form><p class="muted">Not a member yet? <a href="/apply">Apply to join</a></p></section>'''
        self.page("Log in", body)

    def login_post(self, f):
        ip = self.client_address[0]
        if too_many_attempts(ip):
            return self.login_form("Too many attempts. Wait 10 minutes and try again.")
        with db() as c:
            u = c.execute("SELECT * FROM users WHERE email=?", (f.get("email", "").lower(),)).fetchone()
        if not u or not check_pw(f.get("password", ""), u["pw_hash"]):
            LOGIN_ATTEMPTS.setdefault(ip, []).append(time.time())
            return self.login_form("That email and password do not match.")
        if u["status"] == "suspended":
            return self.login_form("This account is suspended. Contact the club admin.")
        self.login_session(u["id"])
        nxt = f.get("next", "/ideas")
        if not nxt.startswith("/") or nxt.startswith("//"):
            nxt = "/ideas"
        self.redirect(nxt if is_active(u) else "/account", "loggedin")

    def logout_post(self, f):
        tok = self.cookies().get("sid", "")
        if tok:
            with db() as c:
                c.execute("DELETE FROM sessions WHERE token=?", (hashlib.sha256(tok.encode()).hexdigest(),))
        self.out_cookies.append(self.cookie_header("sid", "", 0))
        self.redirect("/", "loggedout")

    # ----- account status & payment
    def account(self):
        if not self.user:
            return self.redirect("/login")
        u = self.user
        t = TIERS[u["tier"]]
        if u["status"] == "pending":
            inner = '<h1>Application under review</h1><p>Thanks for applying. An admin will review your application, usually within 48 hours. Come back and log in to check your status.</p>'
        elif u["status"] == "rejected":
            inner = '<h1>Application not approved</h1><p>Your application was not approved this time. Contact the club admin if you think this is a mistake.</p>'
        elif u["status"] in ("approved", "lapsed"):
            head = "You are approved" if u["status"] == "approved" else "Your membership has lapsed"
            if DEMO_PAYMENTS:
                pay = f'''<form method="post" action="/checkout">{csrf_input(self.csrf)}<button class="btn">Activate membership (demo, no charge)</button></form>
<p class="muted">Demo mode: Stripe is not connected yet, so no payment is taken.</p>'''
            else:
                pay = f'<form method="post" action="/checkout">{csrf_input(self.csrf)}<button class="btn">Pay ${t["price"]}/month and join</button></form><p class="muted">Secure checkout by Stripe. Cancel any time.</p>'
            inner = f'<h1>{head}</h1><p>Your tier: <strong>{e(t["name"])}</strong>, ${t["price"]} per month.</p>{pay}'
        else:
            return self.redirect("/ideas")
        self.page("My application", f'<section class="narrow">{inner}</section>')

    def checkout_post(self, f):
        u = self.user
        if not u or u["status"] not in ("approved", "lapsed"):
            return self.redirect("/account")
        if DEMO_PAYMENTS:
            with db() as c:
                activate(c, u["id"])
            return self.redirect("/ideas", "activated")
        price = os.environ.get(TIERS[u["tier"]]["env"], "")
        if not price:
            return self.page("Payments not set up", '<section class="narrow"><h1>Payments are not set up for this tier yet</h1><p>The club admin needs to add the Stripe price for this tier.</p></section>', 500)
        params = {"mode": "subscription", "line_items[0][price]": price, "line_items[0][quantity]": "1",
                  "client_reference_id": str(u["id"]), "success_url": self.base_url() + "/ideas?msg=paid",
                  "cancel_url": self.base_url() + "/account?msg=canceled", "metadata[user_id]": str(u["id"]),
                  "metadata[app]": STRIPE_APP_TAG, "subscription_data[metadata][app]": STRIPE_APP_TAG}
        if u["stripe_customer_id"]:
            params["customer"] = u["stripe_customer_id"]
        else:
            params["customer_email"] = u["email"]
        try:
            try:
                s = stripe_call("checkout/sessions", params)
            except urllib.error.HTTPError:
                if "customer" not in params:
                    raise
                # saved customer may belong to a different Stripe account: start fresh by email
                params.pop("customer"); params["customer_email"] = u["email"]
                s = stripe_call("checkout/sessions", params)
        except urllib.error.HTTPError as ex:
            sys.stderr.write("Stripe error: %s\n" % ex.read()[:500])
            return self.page("Checkout problem", '<section class="narrow"><h1>Checkout could not start</h1><p>Stripe returned an error. Try again in a minute, or contact the club admin.</p></section>', 502)
        self.send_response(303)
        self.send_header("Location", s["url"])
        self.send_header("Content-Length", "0")
        self.end_headers()

    def billing_post(self, f):
        u = self.user
        if not u:
            return self.redirect("/login")
        if DEMO_PAYMENTS or not u["stripe_customer_id"]:
            return self.page("Billing", '<section class="narrow"><h1>Billing</h1><p>There is no card on file for this account. In demo mode, nobody is charged.</p></section>')
        s = stripe_call("billing_portal/sessions", {"customer": u["stripe_customer_id"], "return_url": self.base_url() + "/profile"})
        self.send_response(303)
        self.send_header("Location", s["url"])
        self.send_header("Content-Length", "0")
        self.end_headers()

    def stripe_webhook(self, raw):
        if not verify_stripe_signature(raw, self.headers.get("Stripe-Signature", "")):
            return self.send("bad signature", 400, "text/plain")
        ev = json.loads(raw)
        obj = ev.get("data", {}).get("object", {})
        typ = ev.get("type")
        with db() as c:
            if typ == "checkout.session.completed":
                uid = obj.get("client_reference_id")
                mine = (obj.get("metadata") or {}).get("app") == STRIPE_APP_TAG
                if mine and uid and str(uid).isdigit():
                    c.execute("UPDATE users SET stripe_customer_id=?, stripe_subscription_id=? WHERE id=?",
                              (obj.get("customer"), obj.get("subscription"), int(uid)))
                    activate(c, int(uid))
            elif typ in ("customer.subscription.updated", "customer.subscription.deleted"):
                status = obj.get("status")
                row = c.execute("SELECT id FROM users WHERE stripe_subscription_id=?", (obj.get("id"),)).fetchone()
                if row:
                    if typ == "customer.subscription.deleted" or status in ("canceled", "unpaid", "past_due", "incomplete_expired"):
                        c.execute("UPDATE users SET status='lapsed' WHERE id=? AND is_admin=0", (row["id"],))
                    elif status == "active":
                        activate(c, row["id"])
        self.send("ok", 200, "text/plain")

    # ================================================================ member pages
    def ideas(self):
        if not self.need_member():
            return
        q = self.query
        where, args = [], []
        if q.get("category") in CAT:
            where.append("i.category=?"); args.append(q["category"])
        if q.get("stage") in STAGES:
            where.append("i.stage=?"); args.append(q["stage"])
        if q.get("vault") == "1":
            where.append("i.nda=1")
        if q.get("q"):
            where.append("(i.title LIKE ? OR (i.nda=0 AND (i.problem LIKE ? OR i.solution LIKE ?)))")
            like = "%" + q["q"][:80] + "%"; args += [like, like, like]
        order = "votes DESC, i.created_at DESC" if q.get("sort") == "top" else "i.created_at DESC"
        sql = f'''SELECT i.*, u.name AS author, u.id AS author_id,
                  (SELECT COUNT(*) FROM votes v WHERE v.idea_id=i.id) AS votes,
                  (SELECT COUNT(*) FROM comments m WHERE m.idea_id=i.id) AS ncomments,
                  (SELECT COUNT(*) FROM interests t WHERE t.idea_id=i.id) AS ninterest
                  FROM ideas i JOIN users u ON u.id=i.user_id {"WHERE " + " AND ".join(where) if where else ""}
                  ORDER BY {order} LIMIT 60'''
        with db() as c:
            rows = c.execute(sql, args).fetchall()
        cat_opts = [("", "All 28 categories")] + [(s, n) for s, n, _ in CATEGORIES]
        stage_opts = [("", "Any stage")] + list(STAGES.items())
        filters = f'''<form class="filters" method="get" action="/ideas">
          <label class="sr" for="f-q">Search</label><input id="f-q" name="q" type="search" value="{e(q.get("q"))}" placeholder="Search ideas">
          {select("Category", "category", cat_opts, q.get("category", ""), False)}
          {select("Stage", "stage", stage_opts, q.get("stage", ""), False)}
          {select("Sort", "sort", [("new", "Newest"), ("top", "Most votes")], q.get("sort", "new"), False)}
          <label class="check"><input type="checkbox" name="vault" value="1"{" checked" if q.get("vault") == "1" else ""}> NDA Vault only</label>
          <button class="btn btn-sm">Filter</button></form>'''
        cards = "".join(self.idea_card(r) for r in rows) or '<p class="empty">No ideas match these filters yet. Try another category, or be the first to post one.</p>'
        post = '<a class="btn" href="/ideas/new">Post an idea</a>' if can_post(self.user) else ""
        title = CAT[q["category"]][0] if q.get("category") in CAT else "Idea Board"
        body = f'<div class="pagehead"><div><p class="eyebrow">{len(rows)} ideas shown</p><h1>{e(title)}</h1></div>{post}</div>{filters}<div class="ideas">{cards}</div>'
        self.page(title, body, wide=True)

    def idea_card(self, r):
        locked = r["nda"] and not self.user["nda_accepted_at"] and r["user_id"] != self.user["id"]
        teaser = '<p class="locked">NDA Vault idea. Accept the club NDA to read it.</p>' if locked else f'<p>{e(r["problem"][:180])}{"…" if len(r["problem"]) > 180 else ""}</p>'
        flags = ('<span class="chip vault">NDA Vault</span>' if r["nda"] else "") + ('<span class="chip cf">Crowdfunding</span>' if r["campaign_url"] else "")
        inv = f' · {r["ninterest"]} investor{"s" if r["ninterest"] != 1 else ""} interested' if r["ninterest"] else ""
        return f'''<article class="idea"><div class="idea-meta"><a href="/ideas?category={e(r["category"])}" class="cat">{e(CAT.get(r["category"], ("",))[0])}</a><span class="chip stage-{e(r["stage"])}">{e(STAGES.get(r["stage"], ""))}</span>{flags}</div>
<h3><a href="/ideas/{r["id"]}">{e(r["title"])}</a></h3>{teaser}
<p class="by">by <a href="/members/{r["author_id"]}">{e(r["author"])}</a> · {ago(r["created_at"])} · ▲ {r["votes"]} · {r["ncomments"]} comments{inv}</p></article>'''

    def idea_form(self, idea=None, error=""):
        if not self.need_member():
            return
        if not can_post(self.user):
            return self.page("Founder tier needed", '<section class="narrow"><h1>Posting ideas needs the Founder tier</h1><p>Your tier can read, vote and comment. Ask the club admin to move you to Founder.</p></section>', 403)
        d = idea or {"category": self.query.get("category", ""), "stage": "idea"}
        action = f'/ideas/{d["id"]}/edit' if d.get("id") else "/ideas/new"
        err = f'<p class="error" role="alert">{e(error)}</p>' if error else ""
        body = f'''<section class="narrow"><p class="eyebrow">Idea card</p><h1>{"Edit idea" if d.get("id") else "Post an idea"}</h1>{err}
<form method="post" action="{action}" class="stack">{csrf_input(self.csrf)}
{field("Idea title", "title", d.get("title"), required=True, attrs='maxlength="120"')}
<div class="two">{select("Category", "category", [("", "Choose a category")] + [(s, n) for s, n, _ in CATEGORIES], d.get("category", ""))}
{select("Stage", "stage", list(STAGES.items()), d.get("stage", "idea"))}</div>
{field("The problem", "problem", d.get("problem"), "textarea", True, "Who has this problem and why it matters", 'maxlength="3000"')}
{field("Your solution", "solution", d.get("solution"), "textarea", True, attrs='maxlength="3000"')}
{field("Who the customer is", "customer", d.get("customer"), "textarea", attrs='maxlength="1500"')}
{field("What you need from the club", "ask", d.get("ask"), "textarea", hint="For example: a co-founder, a manufacturer, feedback, or investment", attrs='maxlength="1500"')}
<label class="check"><input type="checkbox" name="nda" value="1"{" checked" if d.get("nda") else ""}> Put this in the NDA Vault (only members who accepted the NDA can read the details)</label>
<fieldset><legend>Crowdfunding campaign (optional)</legend>
{field("Campaign link", "campaign_url", d.get("campaign_url"), "url", hint="Kickstarter, Indiegogo, or a registered equity portal. Must start with https://", attrs='placeholder="https://"')}
{field("Goal", "campaign_goal", d.get("campaign_goal"), hint="For example: $25,000 pre-orders by March 1", attrs='maxlength="120"')}</fieldset>
<button class="btn">{"Save changes" if d.get("id") else "Post to the board"}</button></form></section>'''
        self.page("Post an idea", body)

    def clean_idea(self, f):
        if not f.get("title") or not f.get("problem") or not f.get("solution"):
            return None, "Fill in the title, problem and solution."
        if f.get("category") not in CAT or f.get("stage") not in STAGES:
            return None, "Choose a category and a stage."
        if f.get("campaign_url") and not safe_url(f["campaign_url"]):
            return None, "The campaign link must start with https://"
        return (f["title"][:120], f["category"], f["stage"], f["problem"][:3000], f["solution"][:3000],
                f.get("customer", "")[:1500], f.get("ask", "")[:1500], 1 if f.get("nda") == "1" else 0,
                safe_url(f.get("campaign_url")), f.get("campaign_goal", "")[:120]), ""

    def idea_new_post(self, f):
        if not self.need_member():
            return
        if not can_post(self.user):
            return self.redirect("/ideas/new")
        vals, err = self.clean_idea(f)
        if err:
            return self.idea_form(f, err)
        with db() as c:
            cur = c.execute("INSERT INTO ideas(title,category,stage,problem,solution,customer,ask,nda,campaign_url,campaign_goal,user_id,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                            vals + (self.user["id"], now(), now()))
        self.redirect(f"/ideas/{cur.lastrowid}", "posted")

    def get_idea(self, iid):
        with db() as c:
            return c.execute("SELECT i.*, u.name AS author FROM ideas i JOIN users u ON u.id=i.user_id WHERE i.id=?", (int(iid),)).fetchone()

    def idea_edit(self, iid):
        if not self.need_member():
            return
        idea = self.get_idea(iid)
        if not idea or (idea["user_id"] != self.user["id"] and not self.user["is_admin"]):
            return self.not_found()
        self.idea_form(dict(idea))

    def idea_edit_post(self, f, iid):
        if not self.need_member():
            return
        idea = self.get_idea(iid)
        if not idea or (idea["user_id"] != self.user["id"] and not self.user["is_admin"]):
            return self.not_found()
        vals, err = self.clean_idea(f)
        if err:
            f["id"] = iid
            return self.idea_form(f, err)
        with db() as c:
            c.execute("UPDATE ideas SET title=?,category=?,stage=?,problem=?,solution=?,customer=?,ask=?,nda=?,campaign_url=?,campaign_goal=?,updated_at=? WHERE id=?",
                      vals + (now(), int(iid)))
        self.redirect(f"/ideas/{iid}", "saved")

    def idea_view(self, iid):
        if not self.need_member():
            return
        idea = self.get_idea(iid)
        if not idea:
            return self.not_found()
        u = self.user
        mine = idea["user_id"] == u["id"]
        with db() as c:
            author = c.execute("SELECT * FROM users WHERE id=?", (idea["user_id"],)).fetchone()
            votes = c.execute("SELECT COUNT(*) FROM votes WHERE idea_id=?", (idea["id"],)).fetchone()[0]
            voted = c.execute("SELECT 1 FROM votes WHERE idea_id=? AND user_id=?", (idea["id"], u["id"])).fetchone()
            comments = c.execute("SELECT m.*, u.name, u.role, u.tier, u.status, u.founding, u.is_admin, u.id AS uid FROM comments m JOIN users u ON u.id=m.user_id WHERE idea_id=? ORDER BY m.created_at", (idea["id"],)).fetchall()
            interested = c.execute("SELECT u.id, u.name FROM interests t JOIN users u ON u.id=t.user_id WHERE t.idea_id=?", (idea["id"],)).fetchall()
            i_am_interested = any(r["id"] == u["id"] for r in interested)
        meta = f'<div class="idea-meta"><a class="cat" href="/ideas?category={e(idea["category"])}">{e(CAT[idea["category"]][0])}</a><span class="chip stage-{e(idea["stage"])}">{e(STAGES[idea["stage"]])}</span>{"<span class=\"chip vault\">NDA Vault</span>" if idea["nda"] else ""}</div>'
        head = f'''{meta}<h1>{e(idea["title"])}</h1>
<p class="by">{avatar(author, "sm")} <a href="/members/{author["id"]}">{e(author["name"])}</a> {badge(author)} · posted {ago(idea["created_at"])}</p>'''
        if idea["nda"] and not u["nda_accepted_at"] and not mine:
            body = f'''<section class="narrow">{head}<div class="ndabox"><h2>This idea is in the NDA Vault</h2>
<p>To read Vault ideas you must accept the club non-disclosure agreement: you agree not to share, copy or use any Vault idea without the inventor's written permission.</p>
<form method="post" action="/nda">{csrf_input(self.csrf)}<input type="hidden" name="next" value="/ideas/{idea["id"]}"><button class="btn">I accept the club NDA</button></form></div></section>'''
            return self.page(idea["title"], body)
        sections = "".join(f'<h2>{lbl}</h2>{para(idea[k])}' for lbl, k in
                           (("The problem", "problem"), ("The solution", "solution"), ("The customer", "customer"), ("What they need", "ask")) if idea[k])
        cf = ""
        if idea["campaign_url"]:
            cf = f'<div class="cfbox"><h2>Crowdfunding campaign</h2><p>{e(idea["campaign_goal"])}</p><p><a class="btn btn-sm" href="{e(idea["campaign_url"])}" target="_blank" rel="noopener noreferrer">Open the campaign</a></p><p class="muted">Campaigns run on outside sites. The club does not collect or hold any money.</p></div>'
        vote_btn = f'<form method="post" action="/ideas/{idea["id"]}/vote">{csrf_input(self.csrf)}<button class="vote{" on" if voted else ""}" aria-pressed="{"true" if voted else "false"}">▲ {votes} {"Voted" if voted else "Upvote"}</button></form>'
        actions = [vote_btn]
        if is_investor(u) and not mine:
            actions.append(f'<form method="post" action="/ideas/{idea["id"]}/interest">{csrf_input(self.csrf)}<button class="btn btn-sm{" btn-ghost" if i_am_interested else ""}">{"Interested ✓ (undo)" if i_am_interested else "I am interested"}</button></form>')
        if can_message(u) and not mine:
            actions.append(f'<a class="btn btn-sm btn-ghost" href="/inbox/{author["id"]}">Message {e(author["name"].split()[0])}</a>')
        if mine or u["is_admin"]:
            actions.append(f'<a class="btn btn-sm btn-ghost" href="/ideas/{idea["id"]}/edit">Edit</a>')
            actions.append(f'<form method="post" action="/ideas/{idea["id"]}/delete" class="confirm-del">{csrf_input(self.csrf)}<details><summary class="linkbtn danger">Delete</summary><button class="btn btn-sm danger">Yes, delete this idea</button></details></form>')
        inv_list = ""
        if (mine or u["is_admin"]) and interested:
            inv_list = '<div class="cfbox"><h2>Investors interested</h2><ul>' + "".join(f'<li><a href="/members/{r["id"]}">{e(r["name"])}</a> · <a href="/inbox/{r["id"]}">message</a></li>' for r in interested) + "</ul></div>"
        elif interested:
            inv_list = f'<p class="muted">{len(interested)} investor member{"s" if len(interested) != 1 else ""} marked interest.</p>'
        cms = "".join(f'''<li class="comment">{avatar({"id": m["uid"], "name": m["name"]}, "sm")}<div><p class="by"><a href="/members/{m["uid"]}">{e(m["name"])}</a> {badge(m)} · {ago(m["created_at"])}</p>{para(m["body"])}
{f'<form method="post" action="/comments/{m["id"]}/delete">{csrf_input(self.csrf)}<button class="linkbtn danger">Remove</button></form>' if (u["is_admin"] or m["uid"] == u["id"]) else ""}</div></li>''' for m in comments)
        body = f'''<article class="narrow">{head}<div class="actions">{"".join(actions)}</div>{sections}{cf}{inv_list}
<section class="comments"><h2>Feedback ({len(comments)})</h2><ul>{cms or '<li class="empty">No feedback yet. Be the first to help.</li>'}</ul>
<form method="post" action="/ideas/{idea["id"]}/comment" class="stack">{csrf_input(self.csrf)}{field("Add your feedback", "body", "", "textarea", True, attrs='maxlength="3000"')}<button class="btn btn-sm">Post feedback</button></form></section></article>'''
        self.page(idea["title"], body)

    def idea_vote(self, f, iid):
        if not self.need_member():
            return
        with db() as c:
            if not c.execute("SELECT 1 FROM ideas WHERE id=?", (int(iid),)).fetchone():
                return self.not_found()
            if c.execute("SELECT 1 FROM votes WHERE idea_id=? AND user_id=?", (int(iid), self.user["id"])).fetchone():
                c.execute("DELETE FROM votes WHERE idea_id=? AND user_id=?", (int(iid), self.user["id"]))
            else:
                c.execute("INSERT INTO votes(idea_id,user_id) VALUES(?,?)", (int(iid), self.user["id"]))
        self.redirect(f"/ideas/{iid}")

    def idea_interest(self, f, iid):
        if not self.need_member():
            return
        if not is_investor(self.user):
            return self.redirect(f"/ideas/{iid}")
        with db() as c:
            if not c.execute("SELECT 1 FROM ideas WHERE id=?", (int(iid),)).fetchone():
                return self.not_found()
            if c.execute("SELECT 1 FROM interests WHERE idea_id=? AND user_id=?", (int(iid), self.user["id"])).fetchone():
                c.execute("DELETE FROM interests WHERE idea_id=? AND user_id=?", (int(iid), self.user["id"]))
            else:
                c.execute("INSERT INTO interests(idea_id,user_id,created_at) VALUES(?,?,?)", (int(iid), self.user["id"], now()))
        self.redirect(f"/ideas/{iid}")

    def idea_comment(self, f, iid):
        if not self.need_member():
            return
        body = f.get("body", "")[:3000]
        if body:
            with db() as c:
                if not c.execute("SELECT 1 FROM ideas WHERE id=?", (int(iid),)).fetchone():
                    return self.not_found()
                c.execute("INSERT INTO comments(idea_id,user_id,body,created_at) VALUES(?,?,?,?)", (int(iid), self.user["id"], body, now()))
        self.redirect(f"/ideas/{iid}")

    def idea_delete(self, f, iid):
        if not self.need_member():
            return
        idea = self.get_idea(iid)
        if not idea or (idea["user_id"] != self.user["id"] and not self.user["is_admin"]):
            return self.not_found()
        with db() as c:
            c.execute("DELETE FROM ideas WHERE id=?", (int(iid),))
        self.redirect("/ideas", "deleted")

    def comment_delete(self, f, cid):
        if not self.need_member():
            return
        with db() as c:
            m = c.execute("SELECT * FROM comments WHERE id=?", (int(cid),)).fetchone()
            if not m or (m["user_id"] != self.user["id"] and not self.user["is_admin"]):
                return self.not_found()
            c.execute("DELETE FROM comments WHERE id=?", (int(cid),))
        self.redirect(f"/ideas/{m['idea_id']}", "deleted")

    def nda_post(self, f):
        if not self.need_member():
            return
        with db() as c:
            c.execute("UPDATE users SET nda_accepted_at=? WHERE id=?", (now(), self.user["id"]))
        nxt = f.get("next", "/ideas")
        self.redirect(nxt if re.fullmatch(r"/ideas(/\d+)?", nxt) else "/ideas", "nda")

    def categories(self):
        if not self.need_member():
            return
        with db() as c:
            counts = dict(c.execute("SELECT category, COUNT(*) FROM ideas GROUP BY category").fetchall())
        cards = "".join(f'''<a class="catcard" href="/ideas?category={s}"><span class="code">ROOM {i + 1:02d}</span><h3>{e(n)}</h3><p>{e(d)}</p><span class="n">{counts.get(s, 0)} idea{"s" if counts.get(s, 0) != 1 else ""}</span></a>'''
                        for i, (s, n, d) in enumerate(CATEGORIES))
        self.page("Categories", f'<div class="pagehead"><div><p class="eyebrow">{len(CATEGORIES)} industry rooms</p><h1>Categories</h1></div></div><div class="catgrid">{cards}</div>', wide=True)

    def crowdfund(self):
        if not self.need_member():
            return
        with db() as c:
            rows = c.execute('''SELECT i.*, u.name AS author, u.id AS author_id,
                  (SELECT COUNT(*) FROM votes v WHERE v.idea_id=i.id) AS votes,
                  (SELECT COUNT(*) FROM comments m WHERE m.idea_id=i.id) AS ncomments,
                  (SELECT COUNT(*) FROM interests t WHERE t.idea_id=i.id) AS ninterest
                  FROM ideas i JOIN users u ON u.id=i.user_id WHERE i.campaign_url != '' ORDER BY i.updated_at DESC''').fetchall()
        cards = "".join(self.idea_card(r) for r in rows) or '<p class="empty">No live campaigns yet. Founders can add a campaign link when they post or edit an idea.</p>'
        body = f'''<div class="pagehead"><div><p class="eyebrow">Crowdfund Corner</p><h1>Live campaigns from members</h1></div></div>
<p class="muted narrowp">Back fellow members' campaigns on Kickstarter, Indiegogo or registered equity crowdfunding portals. The club links to campaigns only. It never collects or holds money.</p><div class="ideas">{cards}</div>'''
        self.page("Crowdfund Corner", body, wide=True)

    def pitch(self):
        if not self.need_member():
            return
        with db() as c:
            s = dict(c.execute("SELECT key, value FROM settings").fetchall())
            rows = c.execute('''SELECT i.id, i.title, i.category, i.stage, u.name AS author, u.id AS author_id,
                  (SELECT COUNT(*) FROM votes v WHERE v.idea_id=i.id) AS votes
                  FROM ideas i JOIN users u ON u.id=i.user_id WHERE i.created_at > datetime('now','-45 days')
                  ORDER BY votes DESC, i.created_at DESC LIMIT 10''').fetchall()
        when = e(s.get("pitch_date") or "Date coming soon")
        link = safe_url(s.get("pitch_link"))
        join = f'<p><a class="btn" href="{e(link)}" target="_blank" rel="noopener noreferrer">Join the live call</a></p>' if link else '<p class="muted">The call link appears here before the event.</p>'
        lst = "".join(f'<li><span class="rank">{n}</span><div><a href="/ideas/{r["id"]}">{e(r["title"])}</a><p class="by">{e(CAT[r["category"]][0])} · {e(STAGES[r["stage"]])} · by {e(r["author"])}</p></div><span class="votes">▲ {r["votes"]}</span></li>' for n, r in enumerate(rows, 1))
        body = f'''<section class="narrow"><p class="eyebrow">Monthly Pitch Night</p><h1>Next Pitch Night: {when}</h1>
<p>The five ideas with the most member votes from the last 45 days are invited to pitch live to investor members. Five minutes each, then questions.</p>{join}
<h2>Current leaderboard</h2><ol class="board">{lst or '<li class="empty">No ideas in the last 45 days yet.</li>'}</ol></section>'''
        self.page("Pitch Night", body)

    def members(self):
        if not self.need_member():
            return
        role = self.query.get("role", "")
        q = self.query.get("q", "")[:80]
        where, args = ["status='active'"], []
        if role in ROLES:
            where.append("role=?"); args.append(role)
        if q:
            where.append("(name LIKE ? OR skills LIKE ? OR location LIKE ? OR bio LIKE ?)"); args += ["%" + q + "%"] * 4
        with db() as c:
            rows = c.execute(f"SELECT * FROM users WHERE {' AND '.join(where)} ORDER BY founding DESC, created_at LIMIT 200", args).fetchall()
        tabs = "".join(f'<a class="tab{" on" if role == k else ""}" href="/members?role={k}">{v}s</a>' for k, v in [("", "All member")] + list(ROLES.items()))
        cards = "".join(f'''<a class="mcard" href="/members/{m["id"]}">{avatar(m)}<div><h3>{e(m["name"])}</h3><p class="badges">{badge(m)}</p><p class="muted">{e(m["location"])}</p><p>{e((m["skills"] or m["bio"])[:110])}</p></div></a>''' for m in rows)
        body = f'''<div class="pagehead"><div><p class="eyebrow">{len(rows)} members</p><h1>Member directory</h1></div></div>
<div class="tabs">{tabs}</div><form class="filters" method="get" action="/members"><input type="hidden" name="role" value="{e(role)}"><label class="sr" for="f-mq">Search members</label><input id="f-mq" type="search" name="q" value="{e(q)}" placeholder="Search by name, skill or city"><button class="btn btn-sm">Search</button></form>
<div class="mgrid">{cards or '<p class="empty">No members match.</p>'}</div>'''
        self.page("Members", body, wide=True)

    def member_view(self, mid):
        if not self.need_member():
            return
        with db() as c:
            m = c.execute("SELECT * FROM users WHERE id=? AND (status='active' OR is_admin=1)", (int(mid),)).fetchone()
            if not m:
                return self.not_found()
            ideas = c.execute('''SELECT i.*, u.name AS author, u.id AS author_id,
                  (SELECT COUNT(*) FROM votes v WHERE v.idea_id=i.id) AS votes,
                  (SELECT COUNT(*) FROM comments x WHERE x.idea_id=i.id) AS ncomments,
                  (SELECT COUNT(*) FROM interests t WHERE t.idea_id=i.id) AS ninterest
                  FROM ideas i JOIN users u ON u.id=i.user_id WHERE i.user_id=? ORDER BY i.created_at DESC''', (m["id"],)).fetchall()
        site = safe_url(m["website"])
        msg = f'<a class="btn btn-sm" href="/inbox/{m["id"]}">Send a message</a>' if can_message(self.user) and m["id"] != self.user["id"] else ""
        body = f'''<section class="narrow"><div class="profile">{avatar(m, "lg")}<div><h1>{e(m["name"])}</h1><p class="badges">{badge(m)}</p>
<p class="muted">{e(m["location"])}{" · " if m["location"] and site else ""}{f'<a href="{e(site)}" target="_blank" rel="noopener noreferrer">Website</a>' if site else ""}</p>{msg}</div></div>
{para(m["bio"])}{f'<h2>Skills and interests</h2>{para(m["skills"])}' if m["skills"] else ""}
<h2>Ideas ({len(ideas)})</h2><div class="ideas">{"".join(self.idea_card(r) for r in ideas) or '<p class="empty">No ideas posted yet.</p>'}</div></section>'''
        self.page(m["name"], body)

    def profile(self, error=""):
        if not self.need_member():
            return
        u = self.user
        t = TIERS[u["tier"]]
        err = f'<p class="error" role="alert">{e(error)}</p>' if error else ""
        billing = f'<form method="post" action="/billing">{csrf_input(self.csrf)}<button class="btn btn-sm btn-ghost">Manage billing or cancel</button></form>'
        body = f'''<section class="narrow"><h1>Your profile</h1><p class="muted">Tier: <strong>{e(t["name"])}</strong> (${t["price"]}/month){" · Founding member" if u["founding"] else ""} · <a href="/members/{u["id"]}">See your public profile</a></p>{billing}{err}
<form method="post" action="/profile" class="stack">{csrf_input(self.csrf)}
{field("Name", "name", u["name"], required=True, attrs='maxlength="80"')}
{select("I am mainly", "role", list(ROLES.items()), u["role"])}
{field("City and state", "location", u["location"], attrs='maxlength="80"')}
{field("About you", "bio", u["bio"], "textarea", attrs='maxlength="1500"')}
{field("Skills and what you are looking for", "skills", u["skills"], "textarea", hint="For example: Marketing, looking for a technical co-founder", attrs='maxlength="600"')}
{field("Website or LinkedIn", "website", u["website"], "url", attrs='placeholder="https://"')}
<button class="btn">Save profile</button></form></section>'''
        self.page("Your profile", body)

    def profile_post(self, f):
        if not self.need_member():
            return
        if not f.get("name") or f.get("role") not in ROLES:
            return self.profile("Your name is required.")
        if f.get("website") and not safe_url(f["website"]):
            return self.profile("Your website must start with https://")
        with db() as c:
            c.execute("UPDATE users SET name=?, role=?, location=?, bio=?, skills=?, website=? WHERE id=?",
                      (f["name"][:80], f["role"], f.get("location", "")[:80], f.get("bio", "")[:1500], f.get("skills", "")[:600], safe_url(f.get("website")), self.user["id"]))
        self.redirect("/profile", "saved")

    # ----- inbox
    def inbox(self):
        if not self.need_member():
            return
        uid = self.user["id"]
        with db() as c:
            rows = c.execute('''SELECT other, MAX(created_at) AS last, SUM(unread) AS unread FROM (
                SELECT CASE WHEN from_id=? THEN to_id ELSE from_id END AS other, created_at,
                       CASE WHEN to_id=? AND read_at IS NULL THEN 1 ELSE 0 END AS unread
                FROM messages WHERE from_id=? OR to_id=?) GROUP BY other ORDER BY last DESC''', (uid, uid, uid, uid)).fetchall()
            people = {r["id"]: r for r in c.execute(f"SELECT * FROM users WHERE id IN ({','.join('?' * len(rows)) or 'NULL'})", [r["other"] for r in rows]).fetchall()}
        items = "".join(f'<li><a href="/inbox/{r["other"]}">{avatar(people[r["other"]], "sm")}<span>{e(people[r["other"]]["name"])}</span>{f"<span class=count-dot>{r["unread"]}</span>" if r["unread"] else ""}<span class="muted">{ago(r["last"])}</span></a></li>' for r in rows if r["other"] in people)
        note = "" if can_message(self.user) else '<p class="muted">Your tier can reply to messages. Founder and Investor members can start new conversations.</p>'
        body = f'<section class="narrow"><h1>Inbox</h1>{note}<ul class="convos">{items or "<li class=empty>No messages yet. Open a member profile to start a conversation.</li>"}</ul></section>'
        self.page("Inbox", body)

    def thread(self, oid):
        if not self.need_member():
            return
        uid, oid = self.user["id"], int(oid)
        with db() as c:
            other = c.execute("SELECT * FROM users WHERE id=?", (oid,)).fetchone()
            if not other or oid == uid:
                return self.not_found()
            msgs = c.execute("SELECT * FROM messages WHERE (from_id=? AND to_id=?) OR (from_id=? AND to_id=?) ORDER BY created_at, id", (uid, oid, oid, uid)).fetchall()
            c.execute("UPDATE messages SET read_at=? WHERE to_id=? AND from_id=? AND read_at IS NULL", (now(), uid, oid))
        can_send = can_message(self.user) or any(m["from_id"] == oid for m in msgs)
        bubbles = "".join(f'<li class="msg{" mine" if m["from_id"] == uid else ""}">{para(m["body"])}<span class="muted">{ago(m["created_at"])}</span></li>' for m in msgs)
        form = (f'<form method="post" action="/inbox/{oid}" class="stack">{csrf_input(self.csrf)}{field("Message", "body", "", "textarea", True, attrs="maxlength=3000")}<button class="btn btn-sm">Send</button></form>'
                if can_send else '<p class="muted">Upgrade to Founder or Investor to start conversations.</p>')
        body = f'<section class="narrow"><p><a href="/inbox">← Inbox</a></p><h1>{e(other["name"])}</h1><p class="badges">{badge(other)}</p><ul class="thread">{bubbles or "<li class=empty>Say hello.</li>"}</ul>{form}</section>'
        self.page("Messages", body)

    def thread_post(self, f, oid):
        if not self.need_member():
            return
        uid, oid = self.user["id"], int(oid)
        body = f.get("body", "")[:3000]
        with db() as c:
            other = c.execute("SELECT id FROM users WHERE id=? AND status='active'", (oid,)).fetchone()
            replied = c.execute("SELECT 1 FROM messages WHERE from_id=? AND to_id=?", (oid, uid)).fetchone()
            if not other or oid == uid or not (can_message(self.user) or replied):
                return self.not_found()
            if body:
                c.execute("INSERT INTO messages(from_id,to_id,body,created_at) VALUES(?,?,?,?)", (uid, oid, body, now()))
        self.redirect(f"/inbox/{oid}", "sent")

    # ================================================================ admin
    def admin(self):
        if not self.need_member():
            return
        if not self.user["is_admin"]:
            return self.not_found()
        with db() as c:
            pending = c.execute("SELECT * FROM users WHERE status='pending' ORDER BY created_at").fetchall()
            everyone = c.execute("SELECT * FROM users WHERE status!='pending' ORDER BY created_at DESC LIMIT 500").fetchall()
            s = dict(c.execute("SELECT key, value FROM settings").fetchall())
            inbox = c.execute("SELECT * FROM contact_messages ORDER BY handled, created_at DESC LIMIT 100").fetchall()
            stats = c.execute('''SELECT
                (SELECT COUNT(*) FROM users WHERE status='active') a,
                (SELECT COUNT(*) FROM users WHERE status='pending') p,
                (SELECT COUNT(*) FROM ideas) i,
                (SELECT COUNT(*) FROM comments) m''').fetchone()
            mrr = sum(TIERS[r["tier"]]["price"] for r in everyone if r["status"] == "active" and not r["is_admin"])
        cs = csrf_input(self.csrf)

        def btn(uid, action, label, cls=""):
            return f'<form method="post" action="/admin/user/{uid}">{cs}<input type="hidden" name="action" value="{action}"><button class="btn btn-sm {cls}">{label}</button></form>'

        pend = "".join(f'''<li class="app"><div><h3>{e(p["name"])}</h3><p class="muted">{e(p["email"])} · {e(ROLES[p["role"]])} · applying for {e(TIERS[p["tier"]]["name"])} · {e(p["location"])} · {ago(p["created_at"])}</p>{para(p["bio"])}{f'<p><a href="{e(safe_url(p["website"]))}" target="_blank" rel="noopener noreferrer">{e(p["website"])}</a></p>' if safe_url(p["website"]) else ""}</div>
<div class="row">{btn(p["id"], "approve", "Approve")}{btn(p["id"], "comp", "Approve free (comp)", "btn-ghost")}{btn(p["id"], "reject", "Reject", "btn-ghost danger")}</div></li>''' for p in pending)
        def contact_item(m):
            subj = urllib.parse.quote(f'Re: your message to {CLUB_NAME}')
            reply = f'mailto:{urllib.parse.quote(m["email"], safe="@")}?subject={subj}'
            biz = f' · {e(m["business"])}' if m["business"] else ""
            done = ('<span class="status st-active">handled</span>' if m["handled"] else
                    f'<form method="post" action="/admin/contact/{m["id"]}">{cs}<button class="btn btn-sm btn-ghost">Mark handled</button></form>')
            return f'''<li class="app"{' style="opacity:.6"' if m["handled"] else ""}><div><h3>{e(CONTACT_TOPIC.get(m["topic"], m["topic"]))}</h3>
<p class="muted">{e(m["name"])}{biz} · <span class="selectable">{e(m["email"])}</span> · {ago(m["created_at"])}</p>{para(m["body"])}</div>
<div class="row"><a class="btn btn-sm" href="{e(reply)}">Reply by email</a>{done}</div></li>'''
        new_msgs = sum(1 for m in inbox if not m["handled"])
        msgs = "".join(contact_item(m) for m in inbox)
        tier_sel = lambda r: f'<form method="post" action="/admin/user/{r["id"]}" class="inline">{cs}<input type="hidden" name="action" value="tier"><label class="sr" for="t{r["id"]}">Tier</label><select id="t{r["id"]}" name="tier">{"".join(f"<option value={k}{chr(32) + "selected" if k == r["tier"] else ""}>{v["name"]}</option>" for k, v in TIERS.items())}</select><button class="linkbtn">Set</button></form>'
        rows = "".join(f'''<tr><td><a href="/members/{r["id"]}">{e(r["name"])}</a>{" ★" if r["founding"] else ""}</td><td>{e(r["email"])}</td><td>{e(ROLES[r["role"]])}</td><td>{tier_sel(r)}</td>
<td><span class="status st-{e(r["status"])}">{e(r["status"])}</span></td><td class="row">{"" if r["is_admin"] else (btn(r["id"], "suspend", "Suspend", "btn-ghost danger") if r["status"] != "suspended" else btn(r["id"], "comp", "Restore", "btn-ghost"))}{"" if r["status"] == "active" or r["is_admin"] or r["status"] == "suspended" else btn(r["id"], "comp", "Activate free", "btn-ghost")}{"" if r["id"] == self.user["id"] else btn(r["id"], "resetpw", "Reset password", "btn-ghost")}</td></tr>''' for r in everyone)
        body = f'''<div class="pagehead"><div><p class="eyebrow">Club admin</p><h1>Run the club</h1></div></div>
<dl class="facts dark"><div><dt>Active members</dt><dd>{stats["a"]}</dd></div><div><dt>Waiting for review</dt><dd>{stats["p"]}</dd></div><div><dt>Ideas</dt><dd>{stats["i"]}</dd></div><div><dt>Comments</dt><dd>{stats["m"]}</dd></div><div><dt>Monthly revenue (list price)</dt><dd>${mrr:,}</dd></div></dl>
<section class="block"><h2>Applications ({len(pending)})</h2><p class="muted">"Approve" asks the member to pay. "Approve free" activates them without payment, for example the first investors you invite.</p><ul class="apps">{pend or '<li class="empty">No applications waiting.</li>'}</ul></section>
<section class="block" id="messages"><h2>Contact messages ({new_msgs} new)</h2><p class="muted">Messages sent from the <a href="/contact">Contact us</a> page. Reply by email, then mark them handled.</p><ul class="apps">{msgs or '<li class="empty">No messages yet.</li>'}</ul></section>
<section class="block"><h2>Pitch Night and support</h2><form method="post" action="/admin/settings" class="stack narrowp">{cs}
{field("Next Pitch Night (shown to members)", "pitch_date", s.get("pitch_date", ""), hint="For example: Thursday, January 15 at 7 pm Eastern", attrs='maxlength="120"')}
{field("Video call link", "pitch_link", s.get("pitch_link", ""), "url", hint="Zoom, Google Meet or similar. Must start with https://", attrs='placeholder="https://"')}
{field("Support email (shown on the Help page)", "support_email", s.get("support_email", ""), "email", attrs='maxlength="200"')}
<button class="btn btn-sm">Save</button></form></section>
<section class="block"><h2>Members</h2><div class="tablewrap"><table><thead><tr><th>Name</th><th>Email</th><th>Role</th><th>Tier</th><th>Status</th><th>Actions</th></tr></thead><tbody>{rows}</tbody></table></div></section>'''
        self.page("Admin", body, wide=True)

    def admin_user(self, f, uid):
        if not self.need_member() or not self.user["is_admin"]:
            return self.not_found()
        uid = int(uid)
        act = f.get("action")
        with db() as c:
            target = c.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
            if not target:
                return self.not_found()
            if act == "approve":
                c.execute("UPDATE users SET status='approved' WHERE id=? AND status='pending'", (uid,))
            elif act == "comp":
                activate(c, uid)
            elif act == "reject":
                c.execute("UPDATE users SET status='rejected' WHERE id=? AND status='pending'", (uid,))
            elif act == "suspend" and not target["is_admin"]:
                c.execute("UPDATE users SET status='suspended' WHERE id=?", (uid,))
                c.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
            elif act == "resetpw":
                temp = secrets.token_urlsafe(9)
                c.execute("UPDATE users SET pw_hash=? WHERE id=?", (hash_pw(temp), uid))
                c.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
                return self.page("Temporary password", f'''<section class="narrow"><h1>Temporary password for {e(target["name"])}</h1>
<p>Give this password to the member privately. It is shown only once. They can log in with it straight away.</p>
<p class="temppw selectable">{e(temp)}</p><p class="muted">Login email: {e(target["email"])}</p><p><a href="/admin">Back to Admin</a></p></section>''')
            elif act == "tier" and f.get("tier") in TIERS:
                c.execute("UPDATE users SET tier=? WHERE id=?", (f["tier"], uid))
        self.redirect("/admin", "saved")

    def admin_contact(self, f, mid):
        if not self.need_member() or not self.user["is_admin"]:
            return self.not_found()
        with db() as c:
            c.execute("UPDATE contact_messages SET handled=1 WHERE id=?", (int(mid),))
        self.redirect("/admin#messages", "saved")

    def admin_settings(self, f):
        if not self.need_member() or not self.user["is_admin"]:
            return self.not_found()
        with db() as c:
            c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('pitch_date',?)", (f.get("pitch_date", "")[:120],))
            c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('pitch_link',?)", (safe_url(f.get("pitch_link")),))
            sup = f.get("support_email", "")[:200]
            c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('support_email',?)", (sup if re.fullmatch(r"[^@\s<>]+@[^@\s<>]+\.[^@\s<>]+", sup) else "",))
        self.redirect("/admin", "saved")


Handler.GET_ROUTES = [
    (r"/", Handler.home), (r"/about", Handler.landing), (r"/rules", Handler.rules), (r"/privacy", Handler.privacy), (r"/terms", Handler.terms), (r"/help", Handler.help),
    (r"/apply", lambda h: h.apply_form()), (r"/login", lambda h: h.login_form()),
    (r"/contact", lambda h: h.contact()),
    (r"/account", Handler.account),
    (r"/ideas", Handler.ideas), (r"/ideas/new", lambda h: h.idea_form()),
    (r"/ideas/(\d+)", Handler.idea_view), (r"/ideas/(\d+)/edit", Handler.idea_edit),
    (r"/categories", Handler.categories), (r"/crowdfund", Handler.crowdfund), (r"/pitch", Handler.pitch),
    (r"/members", Handler.members), (r"/members/(\d+)", Handler.member_view),
    (r"/profile", lambda h: h.profile()), (r"/inbox", Handler.inbox), (r"/inbox/(\d+)", Handler.thread),
    (r"/admin", Handler.admin),
    (r"/health", lambda h: h.send("ok", 200, "text/plain")),
]
Handler.POST_ROUTES = [
    (r"/apply", Handler.apply_post), (r"/login", Handler.login_post), (r"/logout", Handler.logout_post),
    (r"/contact", Handler.contact_post), (r"/admin/contact/(\d+)", Handler.admin_contact),
    (r"/checkout", Handler.checkout_post), (r"/billing", Handler.billing_post),
    (r"/ideas/new", Handler.idea_new_post), (r"/ideas/(\d+)/edit", Handler.idea_edit_post),
    (r"/ideas/(\d+)/vote", Handler.idea_vote), (r"/ideas/(\d+)/interest", Handler.idea_interest),
    (r"/ideas/(\d+)/comment", Handler.idea_comment), (r"/ideas/(\d+)/delete", Handler.idea_delete),
    (r"/comments/(\d+)/delete", Handler.comment_delete), (r"/nda", Handler.nda_post),
    (r"/profile", Handler.profile_post), (r"/inbox/(\d+)", Handler.thread_post),
    (r"/admin/user/(\d+)", Handler.admin_user), (r"/admin/settings", Handler.admin_settings),
]


# ---------------------------------------------------------------- seed data

def seed():
    """Adds clearly labeled example members and ideas so a new club does not look empty."""
    init_db()
    people = [
        ("Example: Dana Reyes", "dana@example.test", "entrepreneur", "founder", "Atlanta, GA", "Marketing, retail, looking for a manufacturing partner"),
        ("Example: Marcus Hill", "marcus@example.test", "inventor", "founder", "Dayton, OH", "Mechanical engineer, 3 patents"),
        ("Example: Priya Shah", "priya@example.test", "investor", "investor", "Charlotte, NC", "Angel investor: food, consumer products, health"),
        ("Example: Leon Carter", "leon@example.test", "entrepreneur", "insider", "Houston, TX", "Logistics, operations"),
    ]
    ids = {}
    with db() as c:
        for name, email, role, tier, loc, skills in people:
            row = c.execute("SELECT id FROM users WHERE email=?", (email,)).fetchone()
            if row:
                ids[email] = row["id"]; continue
            cur = c.execute("INSERT INTO users(email,pw_hash,name,role,tier,status,location,skills,bio,created_at) VALUES(?,?,?,?,?,'active',?,?,?,?)",
                            (email, hash_pw(secrets.token_urlsafe(16)), name, role, tier, loc, skills, "Example member added by the seed script. Delete when real members join.", now()))
            ids[email] = cur.lastrowid
        if c.execute("SELECT COUNT(*) FROM ideas").fetchone()[0]:
            print("Ideas already exist; skipped example ideas."); return
        ideas = [
            ("dana@example.test", "Heat-reactive streetwear that changes color in the sun", "fashion", "prototype",
             "Teens want clothing that stands out on social media, but most graphic tees look the same.",
             "A line of tees and hoodies printed with UV-reactive ink that reveals a hidden design outdoors.", "Ages 14 to 28, buying online", "A screen printer who can run UV inks at volume", 0,
             "https://www.kickstarter.com/", "$15,000 in pre-orders"),
            ("marcus@example.test", "One-hand jar opener for people with arthritis", "inventions", "prototype",
             "Millions of people with arthritis struggle with sealed jars every day.",
             "A wall-mounted gripper that opens any lid with a push, no twisting. Provisional patent filed.", "Seniors, caregivers, pharmacies", "A licensing partner or $40,000 for tooling", 1, "", ""),
            ("dana@example.test", "Meal-prep delivery for night-shift nurses", "food", "idea",
             "Night-shift healthcare workers eat from vending machines because nothing is open.",
             "Weekly prepped meals delivered to hospital break rooms on a subscription.", "Hospital staff on nights", "Feedback, and a partner with a commercial kitchen", 0, "", ""),
            ("marcus@example.test", "Solar-powered cooler for food trucks", "energy", "idea",
             "Food trucks burn fuel running generators just to keep ingredients cold.",
             "A roof-mounted solar panel paired with a battery cooler that runs eight hours.", "Food truck owners", "An electrical engineer co-founder", 0, "", ""),
        ]
        for email, *rest in ideas:
            c.execute("INSERT INTO ideas(user_id,title,category,stage,problem,solution,customer,ask,nda,campaign_url,campaign_goal,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (ids[email], *rest, now(), now()))
        c.execute("INSERT INTO comments(idea_id,user_id,body,created_at) VALUES(1,?,?,?)", (ids["priya@example.test"], "Love the concept. What does each shirt cost to make at 500 units?", now()))
        c.execute("INSERT OR IGNORE INTO interests(idea_id,user_id,created_at) VALUES(1,?,?)", (ids["priya@example.test"], now()))
        for uid in ids.values():
            c.execute("INSERT OR IGNORE INTO votes(idea_id,user_id) VALUES(1,?)", (uid,))
    print("Added example members and ideas.")


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "seed":
        return seed()
    if len(sys.argv) > 2 and sys.argv[1] == "make-admin":
        init_db()
        with db() as c:
            n = c.execute("UPDATE users SET is_admin=1, status='active' WHERE email=?", (sys.argv[2].lower(),)).rowcount
        return print("Done." if n else "No member with that email.")
    init_db()
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"{CLUB_NAME} is running at http://localhost:{PORT}  (payments: {'demo mode' if DEMO_PAYMENTS else 'Stripe'})")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()

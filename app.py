import json
import os
import re
import secrets
import time
import uuid
from collections import defaultdict, deque
from datetime import datetime
from urllib.parse import urlparse

from flask import (Flask, render_template, redirect, url_for, flash, request, abort,
                   send_from_directory, Response, current_app, has_request_context, session, jsonify)
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, logout_user, login_required, current_user
from werkzeug.exceptions import RequestEntityTooLarge
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import generate_password_hash, check_password_hash
from cryptography.fernet import Fernet, InvalidToken
import base64
import hashlib
import io
import qrcode
from qrcode.image.svg import SvgPathImage
from PIL import Image, ImageOps
from sqlalchemy import inspect, text
from dotenv import load_dotenv

import helpbot

load_dotenv()

PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
DEFAULT_SECRET = "change-this-secret-key-before-deployment"

app = Flask(__name__)
IS_PRODUCTION = bool(os.getenv("RENDER") or os.getenv("FLY_APP_NAME") or os.getenv("DYNO")) \
    or os.getenv("FLASK_ENV", "").lower() == "production"
app.config["SECRET_KEY"] = os.getenv("SECRET_KEY", DEFAULT_SECRET)
app.config["SQLALCHEMY_DATABASE_URI"] = os.getenv("DATABASE_URL", "sqlite:///vycard.db")
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024  # 5 MB uploads (profile pics + card photos)
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = IS_PRODUCTION
app.config["PREFERRED_URL_SCHEME"] = "https" if IS_PRODUCTION else "http"
app.config["WTF_CSRF_ENABLED"] = True  # our own lightweight CSRF check, see check_csrf()
# Static files must never be cached indefinitely: otherwise a stale app.js or
# style.css keeps being served to people after a deploy. (Cache-busted via ?v=.)
app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 0 if not IS_PRODUCTION else 3600

if IS_PRODUCTION:
    # Render/Fly/Heroku terminate TLS in front of the app.
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

if os.getenv("SECRET_KEY", DEFAULT_SECRET) == DEFAULT_SECRET:
    print("! SECRET_KEY is still the default — set a long random SECRET_KEY before going live.")


def resolve_upload_folder():
    """Keep uploads beside the SQLite file, or inside the project for other databases."""
    uri = app.config["SQLALCHEMY_DATABASE_URI"]
    if uri.startswith("sqlite:///") and ":memory:" not in uri:
        db_path = uri[len("sqlite:///"):]
        if not os.path.isabs(db_path):
            db_path = os.path.join(PROJECT_ROOT, "instance", db_path)
        return os.path.join(os.path.dirname(os.path.abspath(db_path)), "uploads")
    return os.path.join(PROJECT_ROOT, "uploads")


UPLOAD_FOLDER = resolve_upload_folder()
AVATAR_SUBFOLDER = "avatars"
AVATAR_URL_PREFIX = f"/uploads/{AVATAR_SUBFOLDER}/"
ALLOWED_IMAGE_EXTENSIONS = {"png", "jpg", "jpeg", "gif", "webp"}
AVATAR_PIXELS = 480          # uploaded pictures are cropped to this square
MAX_UPLOAD_EDGE = 2400       # protect the crop from 40-megapixel phone photos

RESERVED_USERNAMES = {
    "login", "register", "dashboard", "profile", "static", "logout", "go", "uploads",
    "inbox", "card", "cards", "api", "favicon.ico", "robots.txt", "sitemap.xml",
    "healthz", "help", "about", "terms", "privacy", "admin", "support", "error",
    "search", "people", "contacts", "saved", "qr", "share", "vcf",
    "app", "get-app", "offline", "download", "manifest.webmanifest", "sw.js",
}

CARD_ACCENTS = ("lime", "ink", "sky", "peach", "rose")
CARD_STYLES = ("classic", "bold", "minimal", "split", "noir", "ivory", "emerald")


def _asset_version():
    """Cache-busting token for style.css / app.js: their newest mtime."""
    newest = 0
    for name in ("style.css", "app.js"):
        path = os.path.join(PROJECT_ROOT, "static", name)
        try:
            newest = max(newest, int(os.path.getmtime(path)))
        except OSError:
            pass
    return str(newest or 1)


ASSET_VERSION = _asset_version()
PAGE_THEMES = ("midnight", "light", "sunset", "forest", "mono", "gold", "blue", "purple", "green")
# Social networks with a brand icon in templates/_icons.html
NETWORKS = ("instagram", "tiktok", "facebook", "x", "youtube", "linkedin",
            "whatsapp", "telegram", "snapchat")

app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER

db = SQLAlchemy(app)
login_manager = LoginManager(app)
login_manager.login_view = "login"
login_manager.login_message_category = "info"


class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), nullable=False)
    username = db.Column(db.String(30), unique=True, nullable=False, index=True)
    email = db.Column(db.String(120), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    bio = db.Column(db.String(180), default="")
    avatar_url = db.Column(db.String(500), default="")
    theme = db.Column(db.String(20), default="midnight")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    links = db.relationship("Link", backref="owner", cascade="all, delete-orphan",
                            order_by="Link.position, Link.id")
    card = db.relationship("BusinessCard", backref="owner", uselist=False,
                           cascade="all, delete-orphan")
    share_token = db.Column(db.String(64), unique=True, index=True)
    saved_contacts = db.relationship("SavedContact", backref="owner", lazy="dynamic",
                                     cascade="all, delete-orphan",
                                     foreign_keys="SavedContact.owner_id")

    def ensure_share_token(self):
        """A public, unguessable link to this card — created on first use."""
        if not self.share_token:
            self.share_token = secrets.token_urlsafe(12)
        return self.share_token

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    @property
    def initials(self):
        return self.name[:1].upper() if self.name else "?"


class Link(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    title = db.Column(db.Text, nullable=False)  # no character limit
    url = db.Column(db.String(1000), nullable=False)
    position = db.Column(db.Integer, default=0)
    clicks = db.Column(db.Integer, default=0)
    active = db.Column(db.Boolean, default=True)


class BusinessCard(db.Model):
    """A user's I-card (digital business card). Created on first save."""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), unique=True, nullable=False)
    headline = db.Column(db.String(80), default="")
    job_title = db.Column(db.String(120), default="")
    company = db.Column(db.String(120), default="")
    phone = db.Column(db.String(40), default="")
    email = db.Column(db.String(120), default="")
    website = db.Column(db.String(500), default="")
    location = db.Column(db.String(120), default="")
    tagline = db.Column(db.String(180), default="")
    accent = db.Column(db.String(20), default="lime")
    style = db.Column(db.String(20), default="classic")
    custom_color = db.Column(db.String(20), default="")
    photo_url = db.Column(db.String(500), default="")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    FIELDS = ("headline", "job_title", "company", "phone", "email", "website",
              "location", "tagline", "accent", "style", "custom_color", "photo_url")

    def to_dict(self):
        return {field: getattr(self, field) or "" for field in self.FIELDS}

    def apply_dict(self, data):
        for field in self.FIELDS:
            setattr(self, field, data.get(field) or "")


class CardMessage(db.Model):
    """A business card delivered from one user to another, kept as a snapshot."""
    id = db.Column(db.Integer, primary_key=True)
    sender_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True, index=True)
    recipient_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    snapshot_json = db.Column(db.Text, default="{}")
    note = db.Column(db.String(300), default="")
    is_read = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    sender = db.relationship("User", foreign_keys=[sender_id])
    recipient = db.relationship("User", foreign_keys=[recipient_id], backref=db.backref(
        "received_cards", cascade="all, delete-orphan",
        order_by="CardMessage.created_at.desc()"))

    @property
    def snapshot(self):
        try:
            return json.loads(self.snapshot_json or "{}")
        except ValueError:
            return {}


class SavedContact(db.Model):
    """A card someone kept in their contacts, stored encrypted at rest.

    The card fields contain phone numbers and emails, so the payload is sealed
    with Fernet (derived from SECRET_KEY). Only a non-sensitive ``summary`` is
    kept in the clear for listing.
    """
    id = db.Column(db.Integer, primary_key=True)
    owner_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    source_user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)
    summary = db.Column(db.String(200), default="")
    payload = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    source = db.relationship("User", foreign_keys=[source_user_id])

    @property
    def data(self):
        try:
            raw = decrypt_json(self.payload)
        except Exception:  # noqa: BLE001 - corrupt or key changed
            return {}
        return raw if isinstance(raw, dict) else {}


@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))


def valid_url(value):
    value = value.strip()
    if not value:
        return None
    if not re.match(r"^https?://", value, re.I):
        value = "https://" + value
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or not parsed.netloc or "." not in parsed.netloc:
        return None
    return value


# --------------------------------------------------------------------------- #
# Production hardening: CSRF tokens, rate limits, safe redirects, security headers
# --------------------------------------------------------------------------- #
RATE_LIMITS = {}  # route name -> (max requests, window seconds)
RATE_BUCKETS = defaultdict(deque)


def get_csrf_token():
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_urlsafe(32)
    return session["csrf_token"]


CSRF_EXEMPT_ENDPOINTS = {"chat"}  # read-only JSON API, no state change


def check_csrf():
    """Reject cross-site form posts before they reach any POST route."""
    if request.method != "POST" or request.endpoint in (None, "static") \
            or request.endpoint in CSRF_EXEMPT_ENDPOINTS:
        return
    sent = request.form.get("csrf_token", "") or request.headers.get("X-CSRF-Token", "")
    if not sent and request.is_json:
        sent = str((request.get_json(silent=True) or {}).get("csrf_token", ""))
    expected = session.get("csrf_token", "")
    if not sent or not expected or not secrets.compare_digest(sent, expected):
        abort(400, description="Your session expired. Reload the page and try again.")


def rate_limited():
    """Small in-memory limiter — enough for a single-instance deployment."""
    if os.getenv("RATE_LIMIT_DISABLED", "").lower() == "true":
        return
    limit = RATE_LIMITS.get(request.endpoint)
    if not limit:
        return
    maximum, window = limit
    key = (request.endpoint, request.remote_addr or "unknown")
    now = time.monotonic()
    bucket = RATE_BUCKETS[key]
    while bucket and now - bucket[0] > window:
        bucket.popleft()
    if len(bucket) >= maximum:
        abort(429)
    bucket.append(now)
    if len(RATE_BUCKETS) > 5000:  # keep memory bounded on a busy day
        for stale in [k for k, b in RATE_BUCKETS.items() if not b or now - b[-1] > window]:
            RATE_BUCKETS.pop(stale, None)


RATE_LIMITS.update({
    "login": (12, 300),
    "register": (8, 3600),
    "update_profile": (30, 3600),
    "save_icard": (40, 3600),
    "add_link": (60, 3600),
    "send_card": (30, 3600),
    "chat": (40, 600),
    "search": (60, 600),
    "save_card": (60, 3600),
    "save_card_message": (60, 3600),
})


@app.before_request
def protect_request():
    check_csrf()
    rate_limited()


@app.after_request
def security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    response.headers.setdefault("Content-Security-Policy",
        "default-src 'self'; img-src 'self' data: https:; media-src 'self' https:; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com; "
        "script-src 'self' 'unsafe-inline'; connect-src 'self'; form-action 'self'; "
        "frame-ancestors 'self'; base-uri 'self'; manifest-src 'self'; worker-src 'self'",
    )
    if IS_PRODUCTION:
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    if request.path.startswith(("/login", "/register", "/dashboard", "/card", "/inbox", "/logout")):
        response.headers.setdefault("Cache-Control", "no-store")
    return response


@app.context_processor
def inject_globals():
    unread = 0
    if has_request_context() and current_user.is_authenticated:
        unread = CardMessage.query.filter_by(recipient_id=current_user.id, is_read=False).count()
    return {
        "unread_cards": unread,
        "card_accents": CARD_ACCENTS,
        "card_face_data": card_face_data,
        "page_themes": PAGE_THEMES,
        "networks": NETWORKS,
        "network_for": network_for,
        "csrf_token": get_csrf_token(),
        "asset_version": ASSET_VERSION,
        "public_base_url": os.getenv("PUBLIC_BASE_URL", "").rstrip("/"),
    }


def absolute_url(path):
    """A full URL for sharing/QR codes, honouring PUBLIC_BASE_URL when set."""
    base = os.getenv("PUBLIC_BASE_URL", "").rstrip("/")
    if base:
        return base + path
    return (request.url_root.rstrip("/") if has_request_context() else "") + path


def card_payload(user, card):
    """The snapshot stored/sent/shared for a user's card."""
    return {"name": user.name, "username": user.username, "number": user.id, **card.to_dict()}


def card_vcf(card):
    """Build a vCard 3.0 body from a card snapshot dict."""
    def clean(value):
        return str(value or "").replace("\r", " ").replace("\n", " ")

    name = clean(card.get("name")) or "Contact"
    lines = [
        "BEGIN:VCARD",
        "VERSION:3.0",
        f"N:{name}",
        f"FN:{name}",
        f"ORG:{clean(card.get('company'))}",
        f"TITLE:{clean(card.get('job_title'))}",
        f"TEL;TYPE=CELL:{clean(card.get('phone'))}",
        f"EMAIL;TYPE=WORK:{clean(card.get('email'))}",
        f"URL:{clean(card.get('website'))}",
        f"ADR;TYPE=WORK:;;{clean(card.get('location'))};;;;",
        f"NOTE:{clean(card.get('tagline')) or clean(card.get('headline'))}",
    ]
    if card.get("photo_url", "").startswith(("http://", "https://")):
        lines.append(f"PHOTO;VALUE=URI:{clean(card.get('photo_url'))}")
    lines.append("END:VCARD")
    return "\r\n".join(lines) + "\r\n"


def vcf_response(card, filename_base="contact"):
    slug = re.sub(r"[^a-z0-9]+", "-", (card.get("username") or filename_base).lower()).strip("-") or "contact"
    return Response(card_vcf(card), mimetype="text/vcard",
                    headers={"Content-Disposition": f"attachment; filename={slug}-icard.vcf"})


def qr_svg(data, box_size=10, border=2):
    """An inline SVG QR code — no external service, no tracking."""
    qr = qrcode.QRCode(version=None, error_correction=qrcode.constants.ERROR_CORRECT_M,
                       box_size=box_size, border=border)
    qr.add_data(data)
    qr.make(fit=True)
    return qr.make_image(image_factory=SvgPathImage).to_string(encoding="unicode")


def card_face_data(user, card):
    """Everything templates need to draw a card, including its QR code."""
    if not card:
        return {}
    token = user.ensure_share_token()
    share_url = absolute_url(url_for("shared_card", token=token))
    words = [part for part in (user.name or "").split() if part]
    monogram = (words[0][0] + (words[-1][0] if len(words) > 1 else "")) if words else "B"
    data = card_payload(user, card)
    data.update({
        "share_url": share_url,
        "card_share_url": share_url,
        "card_qr": qr_svg(share_url, box_size=6, border=1),
        "monogram": monogram.upper(),
    })
    return data


# --------------------------------------------------------------------------- #
# Saved contacts: encrypted at rest with a key derived from SECRET_KEY
# --------------------------------------------------------------------------- #
def _fernet():
    key = hashlib.sha256((app.config["SECRET_KEY"] + "|saved-contacts").encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt_json(payload):
    return _fernet().encrypt(json.dumps(payload).encode("utf-8")).decode("ascii")


def decrypt_json(token):
    return json.loads(_fernet().decrypt(token.encode("ascii")).decode("utf-8"))


def contact_summary(card):
    bits = [card.get("name") or "Contact"]
    if card.get("job_title"):
        bits.append(card["job_title"])
    if card.get("company"):
        bits.append(card["company"])
    text = " · ".join(bits)
    return text[:200]


def save_contact_for(user, card, source_user_id=None):
    """Keep a card in ``user``'s contacts (idempotent per source person)."""
    if source_user_id:
        existing = SavedContact.query.filter_by(owner_id=user.id, source_user_id=source_user_id).first()
        if existing:
            existing.payload = encrypt_json(card)
            existing.summary = contact_summary(card)
            return existing, False
    contact = SavedContact(owner_id=user.id, source_user_id=source_user_id,
                           summary=contact_summary(card), payload=encrypt_json(card))
    db.session.add(contact)
    return contact, True


@app.template_filter("datetime_label")
def datetime_label(value):
    return value.strftime("%d %b %Y, %H:%M") if value else ""


@app.template_filter("host_of")
def host_of(url):
    """Display an external URL without its scheme."""
    return re.sub(r"^https?://", "", url or "")


# --------------------------------------------------------------------------- #
# Image uploads
# --------------------------------------------------------------------------- #
def image_extension(filename):
    ext = os.path.splitext(filename or "")[1].lower().lstrip(".")
    return ext if ext in ALLOWED_IMAGE_EXTENSIONS else None


def read_image(file_storage):
    """Load an upload safely: downscale huge photos first so the crop stays cheap."""
    image = Image.open(file_storage.stream)
    image = ImageOps.exif_transpose(image)
    if image.width > MAX_UPLOAD_EDGE or image.height > MAX_UPLOAD_EDGE:
        image.thumbnail((MAX_UPLOAD_EDGE, MAX_UPLOAD_EDGE))
    return image


def square_crop(image, size):
    """Crop to the largest centred square, resize to size x size, keep transparency."""
    has_alpha = image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info)
    if image.mode not in ("RGB", "RGBA", "L"):
        image = image.convert("RGBA" if has_alpha else "RGB")
        has_alpha = image.mode == "RGBA"
    side = min(image.width, image.height)
    left = (image.width - side) // 2
    top = (image.height - side) // 2
    image = image.crop((left, top, left + side, top + side))
    image = image.resize((size, size), Image.LANCZOS)
    if image.mode == "RGBA" and not has_alpha:
        image = image.convert("RGB")
    return image


def ensure_schema():
    """Add columns/tables introduced after an older vycard.db was created."""
    inspector = inspect(db.engine)
    existing = {column["name"] for column in inspector.get_columns("business_card")}
    for column in BusinessCard.__table__.columns:
        if column.name in existing:
            continue
        if column.name == "user_id":
            continue
        ddl_type = column.type.compile(dialect=db.engine.dialect)
        default = "''" if isinstance(column.type, (db.String, db.Text)) or column.name == "style" else None
        clause = f" DEFAULT {default}" if default is not None else ""
        db.session.execute(text(f"ALTER TABLE business_card ADD COLUMN {column.name} {ddl_type}{clause}"))

    user_columns = {column["name"] for column in inspector.get_columns("user")}
    if "share_token" not in user_columns:
        db.session.execute(text("ALTER TABLE user ADD COLUMN share_token VARCHAR(64)"))
        db.session.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_user_share_token ON user (share_token)"))
    db.session.commit()
    db.create_all()  # adds any brand-new tables (e.g. saved_contact)
    # Give existing members a share link so old cards can be shared straight away.
    for user in User.query.filter(User.share_token.is_(None)).all():
        user.share_token = secrets.token_urlsafe(12)
    db.session.commit()


def remove_uploaded_file(url):
    """Delete a previously uploaded avatar file, never a remote URL."""
    if not url or not url.startswith(AVATAR_URL_PREFIX):
        return
    filename = os.path.basename(url)
    path = os.path.join(current_app.config["UPLOAD_FOLDER"], AVATAR_SUBFOLDER, filename)
    if os.path.isfile(path):
        try:
            os.remove(path)
        except OSError:
            pass


def image_from_request(field_name, old_url=None):
    """Prefer a freshly picked file, otherwise fall back to the pasted URL.

    Returns (url, error). `url` is "" when the user removed their picture.
    Uploaded pictures are cropped to a square (centred on the middle, resized
    down to AVATAR_PIXELS) so they fill a circular avatar without stretching.
    """
    if request.files.get(field_name) and request.files[field_name].filename:
        file_storage = request.files[field_name]
        ext = image_extension(file_storage.filename)
        if not ext:
            return None, "That file type is not supported. Use a PNG, JPG, GIF or WEBP image."
        try:
            cropped = square_crop(read_image(file_storage), AVATAR_PIXELS)
        except Exception:  # noqa: BLE001 - any decoder failure means "not an image"
            return None, "That image could not be read. Please try another picture."
        folder = os.path.join(current_app.config["UPLOAD_FOLDER"], AVATAR_SUBFOLDER)
        os.makedirs(folder, exist_ok=True)
        save_format = "JPEG" if cropped.mode == "RGB" else "PNG"
        ext = "jpg" if save_format == "JPEG" else "png"
        filename = f"{uuid.uuid4().hex}.{ext}"
        cropped.save(os.path.join(folder, filename), save_format, quality=90 if save_format == "JPEG" else None)
        remove_uploaded_file(old_url)
        return f"{AVATAR_URL_PREFIX}{filename}", None

    typed = request.form.get(f"{field_name}_url")
    if typed is not None:
        typed = typed.strip()
        if not typed:
            remove_uploaded_file(old_url)
            return "", None
        if typed == old_url:
            return old_url, None
        if not valid_url(typed):
            return None, "Enter a valid image URL starting with http:// or https://."
        remove_uploaded_file(old_url)
        return typed, None

    else:
        # Nothing picked and nothing pasted: honour an explicit "remove" tick.
        if request.form.get(f"{field_name}_remove") == "1":
            remove_uploaded_file(old_url)
            return "", None
        return old_url or "", None


@app.route("/uploads/<path:filename>")
def uploaded_file(filename):
    folder = os.path.abspath(current_app.config["UPLOAD_FOLDER"])
    target = os.path.abspath(os.path.join(folder, filename))
    if not target.startswith(folder + os.sep) or not os.path.isfile(target):
        abort(404)
    response = send_from_directory(folder, filename)
    response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.errorhandler(413)
def file_too_large(_error):
    flash("That image is too large. Please upload a picture under 5 MB.", "error")
    return redirect(request.referrer or url_for("dashboard"))


# --------------------------------------------------------------------------- #
# Auth
# --------------------------------------------------------------------------- #
@app.route("/")
def index():
    return render_template("index.html")


@app.route("/register", methods=["GET", "POST"])
def register():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard"))
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        username = request.form.get("username", "").strip().lower()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        if not name or not username or not email or not password:
            flash("Please complete every field.", "error")
        elif not re.fullmatch(r"[a-z0-9_]{3,30}", username):
            flash("Username must be 3–30 characters using letters, numbers or underscores.", "error")
        elif username in RESERVED_USERNAMES:
            flash("That username is reserved. Please choose another one.", "error")
        elif len(password) < 8:
            flash("Use a password with at least 8 characters.", "error")
        elif User.query.filter((User.username == username) | (User.email == email)).first():
            flash("That username or email is already registered.", "error")
        else:
            user = User(name=name, username=username, email=email)
            user.set_password(password)
            db.session.add(user)
            db.session.commit()
            login_user(user)
            flash("Your account is ready. Start building your page!", "success")
            return redirect(url_for("dashboard"))
    return render_template("auth.html", mode="register")


@app.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard"))
    if request.method == "POST":
        identity = request.form.get("identity", "").strip().lower()
        password = request.form.get("password", "")
        user = User.query.filter((User.email == identity) | (User.username == identity)).first()
        if user and user.check_password(password):
            login_user(user)
            target = request.args.get("next", "")
            if target.startswith("/") and not target.startswith("//"):
                return redirect(target)
            return redirect(url_for("dashboard"))
        flash("Incorrect username/email or password.", "error")
    return render_template("auth.html", mode="login")


@app.route("/logout")
@login_required
def logout():
    logout_user()
    flash("You have been logged out.", "success")
    return redirect(url_for("index"))


# --------------------------------------------------------------------------- #
# Dashboard, profile and links
# --------------------------------------------------------------------------- #
@app.route("/dashboard")
@login_required
def dashboard():
    total_clicks = sum(link.clicks for link in current_user.links)
    received = CardMessage.query.filter_by(recipient_id=current_user.id) \
        .order_by(CardMessage.created_at.desc()).limit(4).all()
    return render_template("dashboard.html", total_clicks=total_clicks, received_cards=received,
                           saved_count=current_user.saved_contacts.count())


@app.route("/profile", methods=["POST"])
@login_required
def update_profile():
    name = request.form.get("name", "").strip()
    bio = request.form.get("bio", "").strip()
    theme = request.form.get("theme", "midnight")

    if not name:
        flash("Your display name cannot be empty.", "error")
        return redirect(url_for("dashboard"))
    if len(bio) > 180:
        flash("Your bio must be 180 characters or fewer.", "error")
        return redirect(url_for("dashboard"))
    if theme not in PAGE_THEMES:
        flash("Choose a valid theme.", "error")
        return redirect(url_for("dashboard"))

    avatar_url, avatar_error = image_from_request("avatar", current_user.avatar_url)
    if avatar_error:
        flash(avatar_error, "error")
        return redirect(url_for("dashboard"))

    current_user.name = name
    current_user.bio = bio
    current_user.theme = theme
    if avatar_url != current_user.avatar_url:
        current_user.avatar_url = avatar_url
        if current_user.card:
            # The I-card photo follows the profile picture.
            current_user.card.photo_url = avatar_url
    db.session.commit()
    flash("Profile updated.", "success")
    return redirect(url_for("dashboard"))


@app.route("/links/add", methods=["POST"])
@login_required
def add_link():
    title = request.form.get("title", "").strip()
    url = valid_url(request.form.get("url", ""))
    if not title or not url:
        flash("Add a title and a valid website URL.", "error")
    elif len(current_user.links) >= 30:
        flash("You have reached the 30-link limit for this starter version.", "error")
    else:
        link = Link(owner=current_user, title=title, url=url, position=len(current_user.links))
        db.session.add(link)
        db.session.commit()
        flash("Link added to your page.", "success")
    return redirect(url_for("dashboard"))


@app.route("/links/<int:link_id>/title", methods=["POST"])
@login_required
def rename_link(link_id):
    link = Link.query.filter_by(id=link_id, user_id=current_user.id).first_or_404()
    title = request.form.get("title", "").strip()
    if not title:
        flash("A link needs a title.", "error")
    else:
        link.title = title
        db.session.commit()
        flash("Link title updated.", "success")
    return redirect(url_for("dashboard"))


@app.route("/links/<int:link_id>/delete", methods=["POST"])
@login_required
def delete_link(link_id):
    link = Link.query.filter_by(id=link_id, user_id=current_user.id).first_or_404()
    db.session.delete(link)
    db.session.commit()
    flash("Link deleted.", "success")
    return redirect(url_for("dashboard"))


@app.route("/links/<int:link_id>/toggle", methods=["POST"])
@login_required
def toggle_link(link_id):
    link = Link.query.filter_by(id=link_id, user_id=current_user.id).first_or_404()
    link.active = not link.active
    db.session.commit()
    flash("Link visibility updated.", "success")
    return redirect(url_for("dashboard"))


@app.route("/links/reorder", methods=["POST"])
@login_required
def reorder_links():
    """Persist a drag-and-drop order. Accepts ids from a form or JSON."""
    if request.is_json:
        raw = (request.get_json(silent=True) or {}).get("order", [])
    else:
        raw = request.form.getlist("order")
    try:
        ordered = [int(value) for value in raw]
    except (TypeError, ValueError):
        ordered = []
    links = {link.id: link for link in current_user.links}
    position = 0
    for link_id in ordered:
        link = links.get(link_id)
        if link is not None:
            link.position = position
            position += 1
    # Anything the client did not mention keeps a stable place at the end.
    for link in links.values():
        if link.id not in ordered:
            link.position = position
            position += 1
    db.session.commit()
    if request.is_json:
        return jsonify(ok=True, order=[link.id for link in sorted(links.values(), key=lambda l: l.position)])
    flash("Link order saved.", "success")
    return redirect(url_for("dashboard"))


@app.route("/go/<int:link_id>")
def go_link(link_id):
    link = Link.query.filter_by(id=link_id, active=True).first_or_404()
    link.clicks += 1
    db.session.commit()
    return redirect(link.url)


NETWORK_HOSTS = (
    ("instagram", ("instagram.com",)),
    ("tiktok", ("tiktok.com",)),
    ("facebook", ("facebook.com", "fb.com", "fb.me")),
    ("x", ("twitter.com", "x.com")),
    ("youtube", ("youtube.com", "youtu.be")),
    ("linkedin", ("linkedin.com", "lnkd.in")),
    ("whatsapp", ("wa.me", "whatsapp.com")),
    ("telegram", ("t.me", "telegram.me", "telegram.org")),
    ("snapchat", ("snapchat.com",)),
)


def network_for(url):
    """Which social network a link points at, for the brand icon."""
    host = (urlparse(url or "").netloc or "").lower()
    host = host[4:] if host.startswith("www.") else host
    for name, hosts in NETWORK_HOSTS:
        if any(host == h or host.endswith("." + h) for h in hosts):
            return name
    return "web" 


# --------------------------------------------------------------------------- #
# I-card (digital business cards)
# --------------------------------------------------------------------------- #
@app.route("/card")
@login_required
def icard():
    return render_template("icard.html", card=current_user.card, style_options=CARD_STYLES)


@app.route("/card", methods=["POST"])
@login_required
def save_icard():
    card = current_user.card or BusinessCard(owner=current_user)
    accent = request.form.get("accent", "lime")
    style = request.form.get("style", "classic")
    custom_color = (request.form.get("custom_color") or "").strip().lower()
    fields = {
        "headline": request.form.get("headline", "").strip(),
        "job_title": request.form.get("job_title", "").strip(),
        "company": request.form.get("company", "").strip(),
        "phone": request.form.get("phone", "").strip(),
        "email": request.form.get("email", "").strip(),
        "location": request.form.get("location", "").strip(),
        "tagline": request.form.get("tagline", "").strip(),
    }
    website_raw = request.form.get("website", "").strip()

    if len(fields["headline"]) > 80:
        flash("Keep the card headline under 80 characters.", "error")
        return redirect(url_for("icard"))
    if len(fields["tagline"]) > 180:
        flash("Keep the card tagline under 180 characters.", "error")
        return redirect(url_for("icard"))
    if website_raw and not valid_url(website_raw):
        flash("Enter a valid website URL for your card.", "error")
        return redirect(url_for("icard"))
    if custom_color and not re.fullmatch(r"#[0-9a-f]{6}", custom_color):
        flash("Pick a card colour with the colour wheel.", "error")
        return redirect(url_for("icard"))

    photo_url, photo_error = image_from_request("photo", current_user.avatar_url)
    if photo_error:
        flash(photo_error, "error")
        return redirect(url_for("icard"))

    card.apply_dict({
        **fields,
        "website": valid_url(website_raw) if website_raw else "",
        "accent": accent if accent in CARD_ACCENTS else "lime",
        "style": style if style in CARD_STYLES else "classic",
        "custom_color": custom_color,
        "photo_url": photo_url or "",
    })
    current_user.avatar_url = photo_url or ""
    db.session.add(card)
    db.session.commit()
    flash("Business card saved.", "success")
    return redirect(url_for("icard"))


@app.route("/card/<username>")
@login_required
def view_icard(username):
    user = User.query.filter_by(username=username.lower()).first_or_404()
    if user.id == current_user.id:
        return redirect(url_for("icard"))
    if not user.card:
        abort(404)
    return render_template("icard_view.html", card_owner=user, card=user.card)


@app.route("/inbox")
@login_required
def inbox():
    messages = CardMessage.query.filter_by(recipient_id=current_user.id) \
        .order_by(CardMessage.created_at.desc()).all()
    sent_count = CardMessage.query.filter_by(sender_id=current_user.id).count()
    return render_template("inbox.html", messages=messages, sent_count=sent_count,
                           saved_count=current_user.saved_contacts.count())


def deliver_card(recipient, note, redirect_to="inbox"):
    """Shared by the inbox form, the corner swap button and the card page."""
    if len(note) > 300:
        flash("Keep your message under 300 characters.", "error")
        return redirect(url_for(redirect_to if redirect_to != "public" else "dashboard"))
    if recipient is None:
        flash("We couldn't find that person on Vycard.", "error")
        return redirect(url_for("inbox" if redirect_to != "public" else "dashboard"))
    if recipient.id == current_user.id:
        flash("You cannot send a business card to yourself.", "error")
        return redirect(url_for("inbox"))
    if not current_user.card:
        flash("Create your I-card first, then you can send it.", "error")
        return redirect(url_for("icard"))
    db.session.add(CardMessage(sender_id=current_user.id, recipient_id=recipient.id,
                               snapshot_json=json.dumps(card_payload(current_user, current_user.card)),
                               note=note))
    db.session.commit()
    flash(f"Your I-card was sent to @{recipient.username}.", "success")
    if redirect_to == "public":
        return redirect(url_for("public_page", username=recipient.username))
    if redirect_to == "card_public":
        return redirect(url_for("shared_card", token=recipient.ensure_share_token()))
    return redirect(url_for("inbox"))


@app.route("/inbox/send", methods=["POST"])
@login_required
def send_card():
    username = request.form.get("recipient", "").strip().lstrip("@").lower()
    note = request.form.get("note", "").strip()
    back = "public" if request.form.get("back") == "public" else \
        "card_public" if request.form.get("back") == "card" else "inbox"

    if not username:
        flash("Enter the username of the person you want to send your card to.", "error")
        return redirect(url_for("inbox"))
    recipient = User.query.filter_by(username=username).first()
    if not recipient:
        flash(f"No Vycard user found with the username @{username}.", "error")
        return redirect(url_for("search", q=username))
    return deliver_card(recipient, note, back)


@app.route("/inbox/cards/<int:message_id>")
@login_required
def open_card_message(message_id):
    message = CardMessage.query.filter_by(id=message_id, recipient_id=current_user.id).first_or_404()
    if not message.is_read:
        message.is_read = True
        db.session.commit()
    return render_template("icard_message.html", message=message)


@app.route("/inbox/cards/<int:message_id>/delete", methods=["POST"])
@login_required
def delete_card_message(message_id):
    message = CardMessage.query.filter_by(id=message_id, recipient_id=current_user.id).first_or_404()
    db.session.delete(message)
    db.session.commit()
    flash("Card removed from your inbox.", "success")
    return redirect(url_for("inbox"))


@app.route("/inbox/cards/<int:message_id>/save", methods=["POST"])
@login_required
def save_card_message(message_id):
    message = CardMessage.query.filter_by(id=message_id, recipient_id=current_user.id).first_or_404()
    contact, created = save_contact_for(current_user, message.snapshot, message.sender_id)
    db.session.commit()
    flash(f"@{contact.source.username if contact.source else 'That contact'} saved to your contacts."
          if created else "Contact updated with the latest card.", "success")
    if request.form.get("next") == "contacts":
        return redirect(url_for("contacts"))
    return redirect(url_for("open_card_message", message_id=message.id))


@app.route("/inbox/cards/<int:message_id>/vcard")
@login_required
def download_vcard(message_id):
    message = CardMessage.query.filter_by(id=message_id, recipient_id=current_user.id).first_or_404()
    return vcf_response(message.snapshot)


# --------------------------------------------------------------------------- #
# Card sharing: public link, QR code, search and saved contacts
# --------------------------------------------------------------------------- #
@app.route("/card/share")
@login_required
def share_my_card():
    if not current_user.card:
        flash("Create your I-card first — then you can share it.", "error")
        return redirect(url_for("icard"))
    current_user.ensure_share_token()
    db.session.commit()
    return redirect(url_for("shared_card", token=current_user.share_token))


@app.route("/c/<token>")
def shared_card(token):
    user = User.query.filter_by(share_token=(token or "").strip()).first()
    if not user or not user.card:
        abort(404)
    return render_template("card_public.html", card_owner=user, card=user.card,
                           view=card_face_data(user, user.card),
                           share_url=absolute_url(url_for("shared_card", token=user.share_token)))


@app.route("/c/<token>/qr.svg")
def shared_card_qr(token):
    path = url_for("shared_card", token=(token or "").strip())
    try:
        svg = qr_svg(absolute_url(path))
    except Exception:  # noqa: BLE001 - qrcode rejects anything too long
        abort(404)
    return Response(svg, mimetype="image/svg+xml",
                    headers={"Cache-Control": "public, max-age=86400"})


@app.route("/card/qr.svg")
@login_required
def my_card_qr():
    current_user.ensure_share_token()
    db.session.commit()
    return redirect(url_for("shared_card_qr", token=current_user.share_token))


@app.route("/c/<token>/vcf")
def shared_card_vcf(token):
    user = User.query.filter_by(share_token=(token or "").strip()).first()
    if not user or not user.card:
        abort(404)
    return vcf_response(card_payload(user, user.card))


@app.route("/card/<username>/vcard")
@login_required
def card_vcard(username):
    user = User.query.filter_by(username=(username or "").lower()).first_or_404()
    if not user.card:
        abort(404)
    return vcf_response(card_payload(user, user.card))


@app.route("/card/<username>/save", methods=["POST"])
@login_required
def save_card(username):
    user = User.query.filter_by(username=(username or "").lower()).first_or_404()
    if not user.card:
        abort(404)
    if user.id == current_user.id:
        flash("That's your own card.", "info")
        return redirect(url_for("icard"))
    contact, created = save_contact_for(current_user, card_payload(user, user.card), user.id)
    db.session.commit()
    flash(f"@{user.username} saved to your contacts." if created
          else f"@{user.username} is already in your contacts — refreshed it.", "success")
    return redirect(request.form.get("next") or url_for("view_icard", username=user.username))


@app.route("/search")
@login_required
def search():
    query = (request.args.get("q", "") or "").strip().lstrip("@")[:60]
    results = []
    cards = []
    if query:
        lowered = query.lower()
        like = f"%{lowered}%"
        results = User.query.filter(db.func.lower(User.username).like(like)
                                    | db.func.lower(User.name).like(like)) \
            .order_by(User.username).limit(24).all()
        cards = User.query.join(BusinessCard).filter(
            db.func.lower(User.name).like(like) | db.func.lower(User.username).like(like)
            | db.func.lower(BusinessCard.headline).like(like)
            | db.func.lower(BusinessCard.company).like(like)
            | db.func.lower(BusinessCard.job_title).like(like)) \
            .order_by(User.username).limit(12).all()
        if not results:
            results = [u for u in cards if u not in results]
    return render_template("search.html", query=query, results=results, cards=cards)


@app.route("/contacts")
@login_required
def contacts():
    contacts_query = SavedContact.query.filter_by(owner_id=current_user.id) \
        .order_by(SavedContact.created_at.desc()).all()
    entries = [{"contact": c, "data": c.data} for c in contacts_query]
    return render_template("contacts.html", entries=entries)


@app.route("/contacts/<int:contact_id>.vcf")
@login_required
def contact_vcf(contact_id):
    contact = SavedContact.query.filter_by(id=contact_id, owner_id=current_user.id).first_or_404()
    return vcf_response(contact.data)


@app.route("/contacts/<int:contact_id>/delete", methods=["POST"])
@login_required
def delete_contact(contact_id):
    contact = SavedContact.query.filter_by(id=contact_id, owner_id=current_user.id).first_or_404()
    db.session.delete(contact)
    db.session.commit()
    flash("Contact removed.", "success")
    return redirect(url_for("contacts"))


# --------------------------------------------------------------------------- #
# Public pages, help bot, errors and ops
# --------------------------------------------------------------------------- #
@app.route("/<username>")
def public_page(username):
    if username.lower() in RESERVED_USERNAMES:
        abort(404)
    user = User.query.filter_by(username=username.lower()).first_or_404()
    links = [link for link in user.links if link.active]
    if user.card and not user.share_token:
        user.ensure_share_token()
        db.session.commit()
    return render_template("public.html", profile=user, links=links,
                           network_for=network_for,
                           share_link=absolute_url(url_for("public_page", username=user.username)))


@app.post("/api/chat")
def chat():
    """Answer a help-bot question. Works for visitors and members alike."""
    payload = request.get_json(silent=True) or {}
    question = str(payload.get("message", ""))[:400]
    result = helpbot.answer(question)
    result["suggestions"] = helpbot.SUGGESTIONS
    return jsonify(result)


@app.route("/healthz")
def healthz():
    db.session.execute(text("SELECT 1"))
    return jsonify(status="ok")


# --------------------------------------------------------------------------- #
# Installable app (PWA) and data downloads
# --------------------------------------------------------------------------- #
@app.route("/app")
def app_launcher():
    """The PWA start_url: jump straight into the signed-in area."""
    if current_user.is_authenticated:
        return redirect(url_for("dashboard"))
    return redirect(url_for("get_app"))


@app.route("/get-app")
def get_app():
    return render_template("get_app.html")


@app.route("/offline")
def offline():
    return render_template("offline.html"), 200


@app.route("/manifest.webmanifest")
def manifest():
    return redirect(url_for("static", filename="manifest.webmanifest"), code=302)


@app.route("/sw.js")
def service_worker():
    """Serve the service worker from / so it can control the whole origin."""
    response = send_from_directory(os.path.join(PROJECT_ROOT, "static"), "sw.js", mimetype="application/javascript")
    response.headers["Service-Worker-Allowed"] = "/"
    response.headers["Cache-Control"] = "no-cache"
    return response


@app.route("/download/my-data")
@login_required
def download_my_data():
    """Everything the signed-in person has, as one portable JSON file."""
    payload = {
        "app": "Vycard",
        "exported_at": datetime.utcnow().isoformat(timespec="seconds") + "Z",
        "profile": {
            "name": current_user.name,
            "username": current_user.username,
            "email": current_user.email,
            "bio": current_user.bio,
            "theme": current_user.theme,
            "avatar_url": current_user.avatar_url,
            "page": absolute_url(url_for("public_page", username=current_user.username)),
            "card_link": absolute_url(url_for("shared_card", token=current_user.ensure_share_token())),
        },
        "card": card_payload(current_user, current_user.card) if current_user.card else None,
        "links": [{"title": l.title, "url": l.url, "clicks": l.clicks, "active": l.active,
                   "position": l.position} for l in current_user.links],
        "saved_contacts": [{"summary": c.summary, "card": c.data} for c in
                           SavedContact.query.filter_by(owner_id=current_user.id).all()],
        "received_cards": [{"from": m.sender.username if m.sender else None, "note": m.note,
                            "card": m.snapshot, "received_at": m.created_at.isoformat(timespec="seconds")}
                           for m in CardMessage.query.filter_by(recipient_id=current_user.id).all()],
    }
    if current_user.card:
        db.session.commit()  # persist a freshly created share token
    body = json.dumps(payload, indent=2, ensure_ascii=False)
    filename = f"vycard-{current_user.username}-{datetime.utcnow():%Y%m%d}.json"
    return Response(body, mimetype="application/json",
                    headers={"Content-Disposition": f"attachment; filename={filename}"})


@app.route("/robots.txt")
def robots():
    base = request.url_root.rstrip("/")
    body = "User-agent: *\nAllow: /\nDisallow: /dashboard\nDisallow: /card\nDisallow: /inbox\n" \
           f"Disallow: /uploads\nSitemap: {base}/sitemap.xml\n"
    return Response(body, mimetype="text/plain")


@app.route("/sitemap.xml")
def sitemap():
    base = request.url_root.rstrip("/")
    urls = [f"{base}{url_for('index')}"]
    for (username,) in db.session.query(User.username).order_by(User.username).limit(5000):
        urls.append(f"{base}{url_for('public_page', username=username)}")
    body = '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' \
        + "".join(f"  <url><loc>{u}</loc></url>\n" for u in urls) + "</urlset>\n"
    return Response(body, mimetype="application/xml")


FAVICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
    '<rect width="32" height="32" rx="9" fill="#c9f36a"/>'
    '<text x="16" y="23" font-family="Arial,Helvetica,sans-serif" font-size="20" font-weight="700" '
    'text-anchor="middle" fill="#17201f">b</text></svg>'
)


@app.route("/favicon.ico")
def favicon():
    return Response(FAVICON_SVG, mimetype="image/svg+xml",
                    headers={"Cache-Control": "public, max-age=604800"})


@app.errorhandler(400)
def bad_request(error):
    message = getattr(error, "description", "Something in that request didn't look right.")
    return render_template("error.html", code=400, title="That request didn't go through",
                           message=message), 400


@app.errorhandler(404)
def not_found(_error):
    return render_template("404.html"), 404


@app.errorhandler(413)
def upload_too_large(_error):
    flash("That image is too large. Please upload a picture under 5 MB.", "error")
    return redirect(request.referrer or url_for("dashboard"))


@app.errorhandler(429)
def too_many_requests(_error):
    return render_template("error.html", code=429, title="Slow down for a moment",
                           message="You've made a lot of requests in a short time. Try again in a few minutes."), 429


@app.errorhandler(500)
def server_error(_error):
    db.session.rollback()
    return render_template("error.html", code=500, title="Something broke on our side",
                           message="Sorry — that's on us. The problem has been logged; try again in a moment."), 500


with app.app_context():
    db.create_all()
    ensure_schema()
    os.makedirs(os.path.join(app.config["UPLOAD_FOLDER"], AVATAR_SUBFOLDER), exist_ok=True)


if __name__ == "__main__":
    debug = os.getenv("FLASK_DEBUG", "false").lower() == "true"
    app.run(debug=debug, host=os.getenv("HOST", "127.0.0.1"), port=int(os.getenv("PORT", "5000")))

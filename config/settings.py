"""Django settings for the addisbeauty backend. Values come from the .env file."""
import os
from pathlib import Path

import dj_database_url
from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

DEBUG = os.environ.get("DEBUG", "0") == "1"

SECRET_KEY = os.environ.get("SECRET_KEY", "")
if not SECRET_KEY:
    if DEBUG:
        SECRET_KEY = "dev-only-insecure-key-do-not-use-in-production"
    else:
        raise ImproperlyConfigured("Set SECRET_KEY in the .env file.")

ALLOWED_HOSTS = [h.strip() for h in os.environ.get("ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if h.strip()]

# Render sets RENDER_EXTERNAL_HOSTNAME (e.g. bid-care-backend.onrender.com): allow it automatically, and
# trust it for the admin login form, which Django checks over https. Render's proxy speaks http to us and
# tells us the original scheme in X-Forwarded-Proto.
RENDER_HOST = os.environ.get("RENDER_EXTERNAL_HOSTNAME", "")
if RENDER_HOST:
    if RENDER_HOST not in ALLOWED_HOSTS:
        ALLOWED_HOSTS.append(RENDER_HOST)
    CSRF_TRUSTED_ORIGINS = [f"https://{RENDER_HOST}"]
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# Shared secret that the Telegram bot sends with every request. If it is empty,
# the API refuses every request (it never runs unprotected).
BOT_API_KEY = os.environ.get("BOT_API_KEY", "")

# When nobody has a unique bid, the draw is extended by this many hours.
# The website's "Log in with Telegram" checks Telegram's signature with the SAME bot's token (from @BotFather).
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
# Websites allowed to call /api/v1/web/ from a browser (comma separated), e.g. https://bidcare.example.com
WEB_ORIGINS = [o.strip().rstrip("/") for o in os.environ.get("WEB_ORIGINS", "").split(",") if o.strip()]
# Local testing only: a fake website sign-in, because Telegram's login button refuses localhost.
WEB_DEV_LOGIN = DEBUG and os.environ.get("WEB_DEV_LOGIN", "0") == "1"
DRAW_EXTENSION_HOURS = int(os.environ.get("DRAW_EXTENSION_HOURS", "24"))
# Bidding closes this many minutes BEFORE the draw time; the bot then sends everyone the list of bidders (PDF).
BID_CUTOFF_MINUTES = int(os.environ.get("BID_CUTOFF_MINUTES", "30"))
# How many bids one person may place on one draw. The fee is charged for every bid.
MAX_BIDS_PER_DRAW = int(os.environ.get("MAX_BIDS_PER_DRAW", "5"))
# "Buy it for less": customers who bid and did not win may buy the item at this discount, for this many hours.
SECOND_CHANCE_DISCOUNT_PERCENT = int(os.environ.get("SECOND_CHANCE_DISCOUNT_PERCENT", "10"))
SECOND_CHANCE_HOURS = int(os.environ.get("SECOND_CHANCE_HOURS", "168"))

# `runserver` also settles due draws (development convenience). On by default only while DEBUG=1.
# In production run `python manage.py settle_draws` from cron or a timer instead.
RUN_SETTLER_WITH_SERVER = os.environ.get("RUN_SETTLER_WITH_SERVER", "1" if DEBUG else "0") == "1"
SETTLER_INTERVAL = int(os.environ.get("SETTLER_INTERVAL", "30"))

# Test money for demos (the bot's "Add 500 ETB test funds" button). On by default only while DEBUG=1.
# Real deposits come from the payment provider. Keep this OFF in production.
ALLOW_DEMO_DEPOSITS = os.environ.get("ALLOW_DEMO_DEPOSITS", "1" if DEBUG else "0") == "1"

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "accounts",
    "draws",
    "wallet",
]

MIDDLEWARE = [
    "config.cors.WebCorsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",  # serves the admin's CSS, JS and logo when DEBUG=0
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],  # our admin theme overrides Django's base_site.html
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

# Database: PostgreSQL when DATABASE_URL is set, otherwise a local SQLite file.
if os.environ.get("DATABASE_URL"):
    DATABASES = {"default": dj_database_url.parse(os.environ["DATABASE_URL"], conn_max_age=600)}
else:
    DATABASES = {"default": {
        "ENGINE": "django.db.backends.sqlite3", "NAME": BASE_DIR / "db.sqlite3",
        # Take the write lock at the start of every transaction, so two bids can't interleave.
        "OPTIONS": {"transaction_mode": "IMMEDIATE"},
    }}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en"
TIME_ZONE = "Africa/Addis_Ababa"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
# Find static files inside the installed apps, so deploying needs no "collectstatic" step.
WHITENOISE_USE_FINDERS = True

# Uploaded photos (items). In production serve /media/ with nginx or use cloud storage.
MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"

# Optional: the public address used to build photo links sent to the bot,
# e.g. https://api.yourdomain.com. Leave empty in development.
PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "")

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Show our own INFO messages (settlement, etc.) in the console.
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"plain": {"format": "%(asctime)s %(name)s %(levelname)s: %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "plain"}},
    "loggers": {"bidcare": {"handlers": ["console"], "level": "INFO"}},
}

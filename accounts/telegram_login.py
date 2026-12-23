""""Log in with Telegram" for the website, and the website's login token.

Telegram signs the user's details with a key made from the bot token. Anyone can type `{"id": 123}`, so a
login is accepted ONLY when the signature matches and is recent.
https://core.telegram.org/widgets/login#checking-authorization
"""
import hashlib
import hmac
import time

from django.core import signing

MAX_AGE_SECONDS = 24 * 60 * 60          # Telegram's login data must be fresh
TOKEN_AGE_SECONDS = 7 * 24 * 60 * 60    # how long the website stays signed in
SALT = "bidcare-web-login"


class LoginError(Exception):
    """The login data is missing, forged or too old. `reason` is for the log, not for the visitor."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def sign(data: dict, bot_token: str) -> str:
    """The signature Telegram would produce for `data` (every field except `hash`)."""
    check = "\n".join(f"{k}={data[k]}" for k in sorted(data) if k != "hash")
    secret = hashlib.sha256(bot_token.encode()).digest()
    return hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()


def verify(data: dict, bot_token: str, now: float | None = None) -> dict:
    """Return {id, first_name, username, photo_url} for a genuine, fresh login, or raise LoginError."""
    if not bot_token:
        raise LoginError("TELEGRAM_BOT_TOKEN is not set on the backend")
    data = {k: str(v) for k, v in data.items() if v is not None}
    given = data.get("hash", "")
    if not given or not data.get("id", "").isdigit() or not data.get("auth_date", "").isdigit():
        raise LoginError("missing fields")
    if not hmac.compare_digest(sign(data, bot_token), given.lower()):
        raise LoginError("bad signature")
    age = (time.time() if now is None else now) - int(data["auth_date"])
    if age > MAX_AGE_SECONDS or age < -60:
        raise LoginError("login data is too old")
    photo = data.get("photo_url", "")
    return {"id": int(data["id"]), "first_name": data.get("first_name", "")[:64],
            "username": data.get("username", "")[:64], "photo_url": photo if photo.startswith("https://") else ""}


def make_token(user: dict) -> str:
    return signing.dumps(user, salt=SALT)


def read_token(token: str) -> dict | None:
    try:
        user = signing.loads(token, salt=SALT, max_age=TOKEN_AGE_SECONDS)
    except signing.BadSignature:
        return None
    return user if isinstance(user, dict) and isinstance(user.get("id"), int) else None

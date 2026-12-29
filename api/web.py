"""Endpoints for the public addisbeauty website (the React landing page). No bot key: a visitor's browser
cannot keep a secret, so these only ever expose public information or the signed-in person's OWN data.

    POST /web/telegram-login   "Log in with Telegram": checks Telegram's signature, returns a login token
    GET  /web/me               who is signed in + their addisbeauty account (needs the token)
    GET  /web/draws            the draws open now (public, same as the bot shows)
    POST /web/waitlist         "tell me when the mobile app launches"
"""
import json
import logging
from datetime import datetime, timedelta
from typing import List, Optional

from django.conf import settings
from django.core.cache import cache
from django.core.validators import validate_email
from django.core.exceptions import ValidationError
from django.utils import timezone
from ninja import Router, Schema
from ninja.security import HttpBearer

from accounts import telegram_login
from accounts.models import AppWaitlistEntry, Customer
from django.db.models import Count
from draws.models import Bid, Delivery, Draw, Order, SecondChanceOffer
from draws.ranking import ranking
from draws.utils import mask_name
from wallet.models import DepositRequest, Transaction
from wallet.services import get_balance

from .errors import ApiError
from .schemas import ErrorOut
from .serializers import image_url, money

log = logging.getLogger("bidcare.web")
router = Router(tags=["Website"])


class WebToken(HttpBearer):
    """`Authorization: Bearer <token from /web/telegram-login>`. Gives the signed-in Telegram user."""

    def authenticate(self, request, token):
        return telegram_login.read_token(token)  # None -> 401


class SessionOut(Schema):
    token: str
    telegram_id: int
    first_name: str
    username: str
    photo_url: str
    registered: bool


class CustomerBrief(Schema):
    name: str
    phone: str
    language: str
    balance: str
    bids_count: int
    is_blocked: bool
    username: str
    created_at: datetime


class MeOut(Schema):
    telegram_id: int
    first_name: str
    username: str
    photo_url: str
    registered: bool
    customer: Optional[CustomerBrief]


class DevLoginIn(Schema):
    telegram_id: int


class WebDrawOut(Schema):
    id: int
    title_en: str
    title_am: str
    image: Optional[str]
    fee: str
    draw_date: str
    bidding_closes_at: str


class WaitlistIn(Schema):
    email: str
    platform: str = "any"
    language: str = "en"


def _session(user: dict) -> dict:
    return {"token": telegram_login.make_token(user), "telegram_id": user["id"], "first_name": user["first_name"],
            "username": user["username"], "photo_url": user["photo_url"],
            "registered": Customer.objects.filter(telegram_id=user["id"]).exists()}


@router.post("/telegram-login", auth=None, response={200: SessionOut, 401: ErrorOut},
             summary="Log in with Telegram (website)")
def telegram_login_view(request):
    """Send exactly what Telegram's login widget gave the page: `id`, `first_name`, `last_name`, `username`,
    `photo_url`, `auth_date` and `hash` (every field, unchanged). The signature is checked with the bot token.

    * `registered: true`: this Telegram account already has a addisbeauty account (made in the bot).
    * `registered: false`: the person is signed in but has not registered yet. Registration needs a phone
      number, which only the bot can ask for, so the website sends them to the bot.

    Errors: `401 LOGIN_FAILED`."""
    try:
        data = json.loads(request.body or b"{}")
        if not isinstance(data, dict):
            raise ValueError
        user = telegram_login.verify(data, settings.TELEGRAM_BOT_TOKEN)
    except (ValueError, telegram_login.LoginError) as e:
        log.warning("Website login refused: %s", getattr(e, "reason", "unreadable request"))
        raise ApiError("LOGIN_FAILED", "The Telegram login could not be verified. Please try again.", 401)
    return _session(user)


@router.post("/dev-login", auth=None, response={200: SessionOut, 404: ErrorOut},
             summary="Fake sign-in for local testing (off unless WEB_DEV_LOGIN=1 and DEBUG=1)")
def dev_login(request, payload: DevLoginIn):
    if not settings.WEB_DEV_LOGIN:
        raise ApiError("NOT_FOUND", "Not found.", 404)
    customer = Customer.objects.filter(telegram_id=payload.telegram_id).first()
    return _session({"id": payload.telegram_id, "first_name": customer.name.split()[0] if customer else "Test",
                     "username": customer.username if customer else "", "photo_url": ""})


@router.get("/me", auth=WebToken(), response={200: MeOut, 401: ErrorOut}, summary="The signed-in person")
def me(request):
    user = request.auth
    c = Customer.objects.filter(telegram_id=user["id"]).first()
    return {"telegram_id": user["id"], "first_name": user["first_name"], "username": user["username"],
            "photo_url": user["photo_url"], "registered": c is not None,
            "customer": {"name": c.name, "phone": c.phone, "language": c.language, "balance": money(get_balance(c)),
                         "bids_count": c.bids.count(), "is_blocked": c.is_blocked, "username": c.username,
                         "created_at": c.created_at} if c else None}


# ---------------------------------------------------------------------------------------------
# Read-only history of the signed-in person. The website never changes money, bids or orders:
# to bid or deposit, the person goes to the Telegram bot. Everything below is limited to THEIR OWN rows.
# ---------------------------------------------------------------------------------------------
HISTORY_LIMIT = 100


class MyBidOut(Schema):
    id: int
    draw_id: int
    title_en: str
    title_am: str
    image: Optional[str]
    amount: str
    fee: str
    placed_at: datetime
    draw_date: datetime
    status: str      # open, closed (waiting for the result) or announced
    won: bool
    winning_bid: Optional[str]   # only once the result is announced


class MyDepositOut(Schema):
    id: int
    amount: str
    status: str      # pending, approved or rejected
    reject_reason: str
    created_at: datetime
    reviewed_at: Optional[datetime]


class MyTransactionOut(Schema):
    id: int
    kind: str        # deposit, bid_fee, purchase or adjustment
    amount: str      # negative = money out
    note: str
    created_at: datetime


class MyOrderOut(Schema):
    id: int
    draw_id: int
    title_en: str
    title_am: str
    image: Optional[str]
    amount_due: str
    status: str      # pending, paid or cancelled
    created_at: datetime


class MyOfferOut(Schema):
    id: int
    draw_id: int
    title_en: str
    title_am: str
    image: Optional[str]
    list_price: str
    discount_percent: int
    price: str
    state: str       # open, expired, purchased or delivered
    expires_at: datetime


def _mine(request):
    """The signed-in person's customer record, or None if they have not registered in the bot yet."""
    return Customer.objects.filter(telegram_id=request.auth["id"]).first()


@router.get("/me/bids", auth=WebToken(), response={200: List[MyBidOut], 401: ErrorOut}, summary="My bids")
def my_bids(request):
    c = _mine(request)
    bids = Bid.objects.filter(customer=c).select_related("draw__item")[:HISTORY_LIMIT] if c else []
    out = []
    for b in bids:
        d, phase = b.draw, b.draw.phase
        out.append({"id": b.id, "draw_id": d.id, "title_en": d.item.name_en, "title_am": d.item.name_for("am"),
                    "image": image_url(request, d.item), "amount": money(b.amount), "fee": money(b.fee),
                    "placed_at": b.created_at, "draw_date": d.draw_date, "status": phase,
                    "won": phase == "announced" and d.winner_id == b.customer_id and b.amount == d.winning_bid,
                    "winning_bid": money(d.winning_bid) if phase == "announced" and d.winning_bid is not None else None})
    return out


@router.get("/me/deposits", auth=WebToken(), response={200: List[MyDepositOut], 401: ErrorOut}, summary="My deposit history")
def my_deposits(request):
    c = _mine(request)
    rows = DepositRequest.objects.filter(customer=c)[:HISTORY_LIMIT] if c else []
    return [{"id": d.id, "amount": money(d.amount), "status": d.status, "reject_reason": d.reject_reason,
             "created_at": d.created_at, "reviewed_at": d.reviewed_at} for d in rows]


@router.get("/me/transactions", auth=WebToken(), response={200: List[MyTransactionOut], 401: ErrorOut},
            summary="My wallet history (every deposit and fee)")
def my_transactions(request):
    c = _mine(request)
    rows = Transaction.objects.filter(customer=c)[:HISTORY_LIMIT] if c else []
    return [{"id": t.id, "kind": t.kind, "amount": money(t.amount), "note": t.note, "created_at": t.created_at}
            for t in rows]


@router.get("/me/orders", auth=WebToken(), response={200: List[MyOrderOut], 401: ErrorOut}, summary="What I won")
def my_orders(request):
    c = _mine(request)
    rows = Order.objects.filter(customer=c).select_related("draw__item")[:HISTORY_LIMIT] if c else []
    return [{"id": o.id, "draw_id": o.draw_id, "title_en": o.draw.item.name_en, "title_am": o.draw.item.name_for("am"),
             "image": image_url(request, o.draw.item), "amount_due": money(o.amount_due), "status": o.status,
             "created_at": o.created_at} for o in rows]


@router.get("/me/offers", auth=WebToken(), response={200: List[MyOfferOut], 401: ErrorOut},
            summary="My Buy it for less offers (buying happens in the bot)")
def my_offers(request):
    c = _mine(request)
    rows = SecondChanceOffer.objects.filter(customer=c).select_related("draw__item")[:HISTORY_LIMIT] if c else []
    return [{"id": o.id, "draw_id": o.draw_id, "title_en": o.draw.item.name_en, "title_am": o.draw.item.name_for("am"),
             "image": image_url(request, o.draw.item), "list_price": money(o.list_price),
             "discount_percent": o.discount_percent, "price": money(o.price), "state": o.state,
             "expires_at": o.expires_at} for o in rows]


@router.get("/draws", auth=None, response=List[WebDrawOut], summary="Draws open now (public)")
def open_draws(request):
    draws = (Draw.objects.select_related("item")
             .filter(is_published=True, announced_at__isnull=True,
                     draw_date__gt=timezone.now() + timedelta(minutes=settings.BID_CUTOFF_MINUTES))
             .order_by("draw_date")[:12])
    return [{"id": d.id, "title_en": d.item.name_en, "title_am": d.item.name_for("am"),
             "image": image_url(request, d.item), "fee": money(d.fee),
             "draw_date": d.draw_date.isoformat(), "bidding_closes_at": d.bidding_closes_at.isoformat()}
            for d in draws]


def _client_ip(request) -> str:
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    return (forwarded.split(",")[0].strip() if forwarded else request.META.get("REMOTE_ADDR", "")) or "?"


@router.post("/waitlist", auth=None, response={200: dict, 422: ErrorOut, 429: ErrorOut},
             summary="Tell me when the mobile app launches")
def join_waitlist(request, payload: WaitlistIn):
    """Saves an email address. Answers the same whether or not it was already on the list.

    Errors: `422 INVALID_EMAIL`, `429 TOO_MANY_REQUESTS` (5 per 10 minutes per visitor)."""
    key = f"waitlist:{_client_ip(request)}"
    tries = cache.get(key, 0)
    if tries >= 5:
        raise ApiError("TOO_MANY_REQUESTS", "Please wait a few minutes and try again.", 429)
    cache.set(key, tries + 1, 600)
    email = payload.email.strip().lower()
    try:
        validate_email(email)
    except ValidationError:
        raise ApiError("INVALID_EMAIL", "That email address does not look right.", 422)
    platform = payload.platform if payload.platform in AppWaitlistEntry.Platform.values else "any"
    language = payload.language if payload.language in ("en", "am") else "en"
    AppWaitlistEntry.objects.get_or_create(email=email[:254], defaults={"platform": platform, "language": language})
    return {"ok": True}


# ---------------------------------------------------------------------------------------------
# Public past results: anyone may read them, no sign-in. Names and phones are shortened.
# ---------------------------------------------------------------------------------------------
class ResultOut(Schema):
    id: int
    title_en: str
    title_am: str
    image: Optional[str]
    winner: str
    winning_bid: str
    bids_count: int
    announced_at: datetime


class RankRowOut(Schema):
    rank: int
    name: str
    phone: str
    amount: str
    status: str     # winner, unique or shared


class ResultDetailOut(ResultOut):
    rows: List[RankRowOut]


def _result(request, d: Draw, bids_count: int) -> dict:
    return {"id": d.id, "title_en": d.item.name_en, "title_am": d.item.name_for("am"),
            "image": image_url(request, d.item), "winner": mask_name(d.winner.name),
            "winning_bid": money(d.winning_bid), "bids_count": bids_count, "announced_at": d.announced_at}


def _announced():
    return Draw.objects.filter(is_published=True, announced_at__isnull=False, winner__isnull=False,
                               winning_bid__isnull=False)


@router.get("/results", auth=None, response=List[ResultOut], summary="Past results (public)")
def results(request, limit: int = 30):
    """Announced draws, newest first. No sign-in needed. Query: `limit` (1 to 100)."""
    rows = (_announced().select_related("item", "winner").annotate(n=Count("bids"))
            .order_by("-announced_at")[: max(1, min(limit, 100))])
    return [_result(request, d, d.n) for d in rows]


@router.get("/results/{draw_id}", auth=None, response={200: ResultDetailOut, 404: ErrorOut},
            summary="One past result with every bid ranked (public)")
def result_detail(request, draw_id: int):
    """All bids ranked best first: bids nobody else made come first (lowest = winner), then shared amounts.
    Names are first name + last initial and phones are hidden in the middle.

    Errors: `404 RESULT_NOT_FOUND`."""
    d = _announced().select_related("item", "winner").filter(pk=draw_id).first()
    if d is None:
        raise ApiError("RESULT_NOT_FOUND", "No announced result for this draw.", 404)
    rows = ranking(d)
    return {**_result(request, d, len(rows)), "rows": rows}


# ---------------------------------------------------------------------------------------------
# Delivery tracking: the signed-in person's own deliveries, in detail. Read-only, like the rest.
# ---------------------------------------------------------------------------------------------
class MyDeliveryOut(Schema):
    id: int
    title_en: str
    title_am: str
    image: Optional[str]
    source: str      # order (a won prize) or offer (Buy it for less)
    amount: str
    status: str      # awaiting_address, preparing, out_for_delivery or delivered
    address_text: str
    map_url: str
    instructions: str
    has_photo: bool
    courier_note: str
    paid_at: datetime
    address_at: Optional[datetime]
    out_at: Optional[datetime]
    delivered_at: Optional[datetime]


@router.get("/me/deliveries", auth=WebToken(), response={200: List[MyDeliveryOut], 401: ErrorOut},
            summary="Track my deliveries")
def my_deliveries(request):
    c = _mine(request)
    rows = (Delivery.objects.filter(customer=c).select_related("order__draw__item", "offer__draw__item")[:HISTORY_LIMIT]
            if c else [])
    return [{"id": d.id, "title_en": d.item.name_en, "title_am": d.item.name_for("am"), "image": image_url(request, d.item),
             "source": d.source, "amount": money(d.amount), "status": d.status, "address_text": d.address_text,
             "map_url": d.maps_url if d.maps_url.startswith(("https://", "http://")) else "",
             "instructions": d.instructions, "has_photo": bool(d.photo), "courier_note": d.courier_note,
             "paid_at": d.created_at, "address_at": d.address_at, "out_at": d.out_at, "delivered_at": d.delivered_at}
            for d in rows]

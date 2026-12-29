from typing import List, Optional

from django.db import IntegrityError
from django.conf import settings
from ninja import Router

from accounts.models import Customer
from accounts.phone import normalize_phone
from draws.models import Bid, Order
from draws.utils import pick_language
from wallet.services import get_balance

from .errors import ApiError
from .schemas import (CustomerOut, CustomerPatchIn, ErrorOut, BidSlotsOut, MyBidOut, OrderOut, RegisterIn, RegisterOut,
                      UnauthorizedOut, ValidationErrorOut)
from .serializers import bid_out, image_url, money, delivery_fields

router = Router(tags=["Customers"])
AUTH = {401: UnauthorizedOut}


def _serialize(c: Customer) -> dict:
    return {
        "telegram_id": c.telegram_id, "name": c.name, "phone": c.phone, "username": c.username,
        "language": c.language, "is_blocked": c.is_blocked, "created_at": c.created_at,
        "balance": money(get_balance(c)), "bids_count": c.bids.count(),
    }


def get_customer_or_404(telegram_id: int) -> Customer:
    customer = Customer.objects.filter(telegram_id=telegram_id).first()
    if not customer:
        raise ApiError("CUSTOMER_NOT_FOUND", "No customer with this Telegram id.", 404)
    return customer


@router.post("/register",
             response={200: RegisterOut, 201: RegisterOut, 403: ErrorOut, 409: ErrorOut, 422: ValidationErrorOut, **AUTH},
             summary="Register a customer (safe to call twice)")
def register(request, payload: RegisterIn):
    """Called when a user shares their contact in the bot.

    * **201**: the customer was created.
    * **200**: this Telegram user was already registered. The existing customer is returned and
      **nothing changes**, so calling it twice is safe.

    **Errors**

    | Status | `code` | Meaning |
    |---|---|---|
    | 403 | `CUSTOMER_BLOCKED` | An admin blocked this account |
    | 409 | `PHONE_TAKEN` | The phone number belongs to another Telegram account |
    | 422 | `INVALID_PHONE`, `INVALID_NAME` | Not a plausible phone number, or an empty name |
    | 422 | `VALIDATION_ERROR` | A field is missing or has the wrong type (see `details`) |
    """
    existing = Customer.objects.filter(telegram_id=payload.telegram_id).first()
    if existing:
        if existing.is_blocked:
            raise ApiError("CUSTOMER_BLOCKED", "This account is blocked.", 403)
        return 200, {"created": False, "customer": _serialize(existing)}

    phone = normalize_phone(payload.phone)
    if not phone:
        raise ApiError("INVALID_PHONE", "The phone number is not valid.", 422)
    name = " ".join(payload.name.split())
    if not name:
        raise ApiError("INVALID_NAME", "The name is empty.", 422)
    if Customer.objects.filter(phone=phone).exists():
        raise ApiError("PHONE_TAKEN", "This phone number belongs to another Telegram account.", 409)

    try:
        customer = Customer.objects.create(
            telegram_id=payload.telegram_id, name=name, phone=phone,
            username=(payload.username or "").lstrip("@"), language=payload.language,
        )
    except IntegrityError:
        # Two requests raced. Return whichever one won.
        again = Customer.objects.filter(telegram_id=payload.telegram_id).first()
        if again:
            return 200, {"created": False, "customer": _serialize(again)}
        raise ApiError("PHONE_TAKEN", "This phone number belongs to another Telegram account.", 409)
    return 201, {"created": True, "customer": _serialize(customer)}


@router.get("/{telegram_id}", response={200: CustomerOut, 404: ErrorOut, **AUTH}, summary="Get a customer")
def get_customer(request, telegram_id: int):
    """The customer's profile with their current **balance** and number of bids.

    Errors: `404 CUSTOMER_NOT_FOUND`."""
    return _serialize(get_customer_or_404(telegram_id))


@router.patch("/{telegram_id}", response={200: CustomerOut, 404: ErrorOut, 422: ValidationErrorOut, **AUTH},
              summary="Change a customer's language")
def update_customer(request, telegram_id: int, payload: CustomerPatchIn):
    """Send `{"language": "am"}` or `{"language": "en"}`.

    Errors: `404 CUSTOMER_NOT_FOUND`, `422 NOTHING_TO_UPDATE` (empty body) or `422 VALIDATION_ERROR` (unknown language)."""
    customer = get_customer_or_404(telegram_id)
    if payload.language is None:
        raise ApiError("NOTHING_TO_UPDATE", "Send at least one field to change.", 422)
    customer.language = payload.language
    customer.save(update_fields=["language", "updated_at"])
    return _serialize(customer)


@router.get("/{telegram_id}/bids", response={200: List[MyBidOut], 404: ErrorOut, **AUTH},
            summary="A customer's own bids (newest first)")
def my_bids(request, telegram_id: int, lang: Optional[str] = None):
    """Only the customer's **own** bids are ever returned. Other people's amounts are never exposed.

    Query: `lang` = `en` or `am` (item titles are translated). Errors: `404 CUSTOMER_NOT_FOUND`."""
    customer = get_customer_or_404(telegram_id)
    lang = pick_language(lang, request.headers.get("Accept-Language", ""))
    bids = (Bid.objects.filter(customer=customer).select_related("draw__item").order_by("-created_at", "-id"))
    return [bid_out(request, b, lang) for b in bids]


@router.get("/{telegram_id}/bids/{draw_id}", response={200: MyBidOut, 404: ErrorOut, **AUTH},
            summary="The customer's bid on one draw")
def my_bid_on_draw(request, telegram_id: int, draw_id: int, lang: Optional[str] = None):
    """Used before asking for an amount: if this returns 200 the customer already bid and cannot bid again.

    Errors: `404 CUSTOMER_NOT_FOUND`, `404 BID_NOT_FOUND` (no bid on this draw yet)."""
    customer = get_customer_or_404(telegram_id)
    lang = pick_language(lang, request.headers.get("Accept-Language", ""))
    bid = Bid.objects.filter(customer=customer, draw_id=draw_id).select_related("draw__item").first()
    if not bid:
        raise ApiError("BID_NOT_FOUND", "No bid by this customer on this draw.", 404)
    return bid_out(request, bid, lang)


@router.get("/{telegram_id}/bid-slots/{draw_id}", response={200: BidSlotsOut, 404: ErrorOut, **AUTH},
            summary="The customer's amounts on one draw and how many more they may place")
def bid_slots(request, telegram_id: int, draw_id: int):
    """Errors: `404 CUSTOMER_NOT_FOUND`."""
    customer = get_customer_or_404(telegram_id)
    amounts = Bid.objects.filter(customer=customer, draw_id=draw_id).order_by("amount").values_list("amount", flat=True)
    rows = [money(a) for a in amounts]
    return {"amounts": rows, "max": settings.MAX_BIDS_PER_DRAW, "remaining": max(0, settings.MAX_BIDS_PER_DRAW - len(rows))}


@router.get("/{telegram_id}/orders", response={200: List[OrderOut], 404: ErrorOut, **AUTH},
            summary="What the customer won (and owes)")
def my_orders(request, telegram_id: int, lang: Optional[str] = None):
    """One order per draw the customer won, newest first. `amount_due` is exactly their winning bid.

    Query: `lang` = `en` or `am`. Errors: `404 CUSTOMER_NOT_FOUND`."""
    customer = get_customer_or_404(telegram_id)
    lang = pick_language(lang, request.headers.get("Accept-Language", ""))
    orders = Order.objects.filter(customer=customer).select_related("draw__item", "delivery").order_by("-created_at", "-id")
    return [{"id": o.id, "draw_id": o.draw_id, "title": o.draw.item.name_for(lang),
             "image": image_url(request, o.draw.item), "amount_due": money(o.amount_due),
             "status": o.status, "created_at": o.created_at, **delivery_fields(o)} for o in orders]

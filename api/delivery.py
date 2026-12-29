from typing import List, Optional

from ninja import File, Form, Router, UploadedFile
from PIL import Image

from draws.delivery import pay_order, set_address
from draws.models import Delivery
from draws.utils import pick_language

from .customers import get_customer_or_404
from .errors import ApiError
from .schemas import DeliveryOut, ErrorOut, InsufficientFundsOut, PayOrderIn, PayOrderOut, UnauthorizedOut
from .serializers import money

router = Router(tags=["Payment and delivery"])
MAX_PHOTO_BYTES = 8 * 1024 * 1024


def _out(d: Delivery, lang: str) -> dict:
    return {"id": d.id, "title": d.item.name_for(lang), "source": d.source, "status": d.status,
            "address_text": d.address_text, "map_url": d.maps_url, "instructions": d.instructions,
            "courier_note": d.courier_note}


@router.post("/orders/{order_id}/pay",
             response={200: PayOrderOut, 402: InsufficientFundsOut, 403: ErrorOut, 404: ErrorOut, 409: ErrorOut,
                       401: UnauthorizedOut},
             summary="The winner pays from the wallet")
def pay(request, order_id: int, payload: PayOrderIn):
    """Takes `amount_due` from the wallet, marks the order paid and opens its delivery, in one transaction.

    Errors: `402 INSUFFICIENT_FUNDS`, `403 CUSTOMER_BLOCKED`, `404 CUSTOMER_NOT_FOUND` / `ORDER_NOT_FOUND`,
    `409 ORDER_ALREADY_PAID` / `ORDER_CANCELLED`."""
    order, delivery, balance = pay_order(telegram_id=payload.telegram_id, order_id=order_id)
    return {"order_id": order.id, "delivery_id": delivery.id, "amount": money(order.amount_due), "balance": money(balance)}


@router.get("/deliveries/{telegram_id}", response={200: List[DeliveryOut], 404: ErrorOut, 401: UnauthorizedOut},
            summary="The customer's deliveries, newest first")
def deliveries(request, telegram_id: int, lang: Optional[str] = None):
    customer = get_customer_or_404(telegram_id)
    lang = pick_language(lang, request.headers.get("Accept-Language", ""))
    rows = Delivery.objects.filter(customer=customer).select_related("order__draw__item", "offer__draw__item")
    return [_out(d, lang) for d in rows]


@router.post("/deliveries/{delivery_id}/address",
             response={200: DeliveryOut, 403: ErrorOut, 404: ErrorOut, 409: ErrorOut, 422: ErrorOut, 401: UnauthorizedOut},
             summary="Where and how to deliver")
def address(request, delivery_id: int, telegram_id: Form[int], latitude: Form[Optional[float]] = None,
            longitude: Form[Optional[float]] = None, map_link: Form[str] = "", address_text: Form[str] = "",
            instructions: Form[str] = "", photo: File[Optional[UploadedFile]] = None):
    """`multipart/form-data`. Needs a location (`latitude` + `longitude`), a `map_link` or an `address_text`.
    Can be sent again until the item is out for delivery.

    Errors: `404 DELIVERY_NOT_FOUND`, `409 DELIVERY_LOCKED`, `422 ADDRESS_REQUIRED` / `INVALID_LOCATION` /
    `INVALID_PHOTO`."""
    if photo is not None:
        if photo.size > MAX_PHOTO_BYTES:
            raise ApiError("INVALID_PHOTO", "The photo is too large.", 422)
        try:
            Image.open(photo).verify()
        except Exception:
            raise ApiError("INVALID_PHOTO", "That file is not a picture.", 422)
        photo.seek(0)
    d = set_address(telegram_id=telegram_id, delivery_id=delivery_id, latitude=latitude, longitude=longitude,
                    map_link=map_link, address_text=address_text, instructions=instructions, photo=photo)
    return _out(d, pick_language(None, request.headers.get("Accept-Language", "")))

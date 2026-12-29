from typing import List, Optional

from ninja import Router

from draws.models import SecondChanceOffer
from draws.offers import buy_offer
from draws.utils import pick_language

from .customers import get_customer_or_404
from .schemas import (BuyOfferIn, BuyOfferOut, ErrorOut, InsufficientFundsOut, OfferOut, UnauthorizedOut)
from .serializers import delivery_fields, image_url, money

router = Router(tags=["Buy it for less"])
AUTH = {401: UnauthorizedOut}


def offer_out(request, o: SecondChanceOffer, lang: str) -> dict:
    return {"id": o.id, "draw_id": o.draw_id, "title": o.draw.item.name_for(lang),
            "image": image_url(request, o.draw.item), "list_price": money(o.list_price),
            "discount_percent": o.discount_percent, "price": money(o.price), "state": o.state,
            "expires_at": o.expires_at, **delivery_fields(o)}


@router.get("/{telegram_id}", response={200: List[OfferOut], 404: ErrorOut, **AUTH},
            summary="Items the customer can buy at a discount (and ones already bought)")
def my_offers(request, telegram_id: int, lang: Optional[str] = None):
    """Created when a draw the customer bid on is settled and they did not win. Open offers come first
    (soonest to expire first); expired ones are not listed.

    Query: `lang` = `en` or `am`. Errors: `404 CUSTOMER_NOT_FOUND`."""
    customer = get_customer_or_404(telegram_id)
    lang = pick_language(lang, request.headers.get("Accept-Language", ""))
    rows = list(SecondChanceOffer.objects.filter(customer=customer).select_related("draw__item"))
    open_ = sorted((o for o in rows if o.state == "open"), key=lambda o: o.expires_at)
    done = sorted((o for o in rows if o.state in ("purchased", "delivered")), key=lambda o: o.created_at, reverse=True)
    rows = open_ + done
    return [offer_out(request, o, lang) for o in rows]


@router.post("/{offer_id}/buy",
             response={200: BuyOfferOut, 402: InsufficientFundsOut, 403: ErrorOut, 404: ErrorOut, 409: ErrorOut, **AUTH},
             summary="Buy the item from the wallet balance")
def buy(request, offer_id: int, payload: BuyOfferIn, lang: Optional[str] = None):
    """Takes the offer price from the wallet and marks the offer bought, in one database transaction.
    Staff then deliver the item.

    Errors: `402 INSUFFICIENT_FUNDS` (`balance`, `required`), `403 CUSTOMER_BLOCKED`,
    `404 CUSTOMER_NOT_FOUND` / `OFFER_NOT_FOUND`, `409 OFFER_ALREADY_BOUGHT` / `OFFER_EXPIRED`."""
    lang = pick_language(lang, request.headers.get("Accept-Language", ""))
    offer, balance = buy_offer(telegram_id=payload.telegram_id, offer_id=offer_id)
    return {"offer": offer_out(request, offer, lang), "balance": money(balance)}

""""Buy it for less": customers who did not win can buy the item from us at a discount.

Offers are created when a draw is settled. Buying is one database transaction: the wallet is charged
and the offer is marked bought together, or nothing changes."""
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from accounts.models import Customer
from wallet.models import Transaction
from wallet.services import CENT, get_balance

from .models import Draw, SecondChanceOffer
from .services import BidError


def offer_price(list_price: Decimal, percent: int) -> Decimal:
    return (list_price * (Decimal(100) - percent) / Decimal(100)).quantize(CENT)


def make_offers(draw: Draw, customers, expires_at=None) -> dict:
    """One offer per customer. Returns {customer_id: offer}; empty if the item has no regular price."""
    list_price = draw.item.price
    if not list_price or list_price <= 0 or not customers:
        return {}
    pct = settings.SECOND_CHANCE_DISCOUNT_PERCENT
    expires = expires_at or timezone.now() + timedelta(hours=settings.SECOND_CHANCE_HOURS)
    price = offer_price(list_price, pct)
    SecondChanceOffer.objects.bulk_create(
        [SecondChanceOffer(draw=draw, customer=c, list_price=list_price, discount_percent=pct, price=price,
                           expires_at=expires) for c in customers], ignore_conflicts=True)
    return {o.customer_id: o for o in SecondChanceOffer.objects.filter(draw=draw)}


@transaction.atomic
def open_missing_offers(item) -> int:
    """For draws of this item that were settled while it had no regular price: give the losers their offer now.
    The window still counts from the result, so draws announced more than SECOND_CHANCE_HOURS ago are left alone.
    Existing offers are never changed. Returns how many offers were created."""
    window = timedelta(hours=settings.SECOND_CHANCE_HOURS)
    created = 0
    draws = Draw.objects.select_for_update(of=("self",)).filter(
        item=item, winner__isnull=False, announced_at__gt=timezone.now() - window)
    for draw in draws.select_related("item"):
        have = set(SecondChanceOffer.objects.filter(draw=draw).values_list("customer_id", flat=True))
        losers = list(Customer.objects.filter(bids__draw=draw).exclude(pk=draw.winner_id).exclude(pk__in=have).distinct())
        if losers and make_offers(draw, losers, draw.announced_at + window):
            created += len(losers)
    return created


@transaction.atomic
def buy_offer(*, telegram_id: int, offer_id: int) -> tuple[SecondChanceOffer, Decimal]:
    """Charge the wallet and mark the offer bought. Returns (offer, new_balance)."""
    customer = Customer.objects.select_for_update().filter(telegram_id=telegram_id).first()
    if not customer:
        raise BidError("CUSTOMER_NOT_FOUND", "No customer with this Telegram id.", 404)
    if customer.is_blocked:
        raise BidError("CUSTOMER_BLOCKED", "This account is blocked.", 403)
    offer = (SecondChanceOffer.objects.select_for_update(of=("self",)).select_related("draw__item")
             .filter(pk=offer_id, customer=customer).first())
    if not offer:
        raise BidError("OFFER_NOT_FOUND", "No such offer for this customer.", 404)
    if offer.status != SecondChanceOffer.Status.OPEN:
        raise BidError("OFFER_ALREADY_BOUGHT", "This offer was already bought.", 409)
    if offer.expires_at <= timezone.now():
        raise BidError("OFFER_EXPIRED", "This offer has expired.", 409)
    balance = get_balance(customer)
    if balance < offer.price:
        raise BidError("INSUFFICIENT_FUNDS", "The balance is lower than the offer price.", 402,
                       {"balance": f"{balance:.2f}", "required": f"{offer.price:.2f}"})
    entry = Transaction.objects.create(
        customer=customer, kind=Transaction.Kind.PURCHASE, amount=-offer.price,
        note=f"Buy it for less · {offer.draw.item.name_en} (draw #{offer.draw_id})")
    offer.status, offer.purchase_transaction, offer.purchased_at = SecondChanceOffer.Status.PURCHASED, entry, timezone.now()
    offer.save(update_fields=["status", "purchase_transaction", "purchased_at"])
    from .delivery import ensure_delivery  # here: delivery.py imports from this package too
    ensure_delivery(offer=offer)
    return offer, balance - offer.price

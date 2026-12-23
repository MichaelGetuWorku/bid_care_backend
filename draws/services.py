"""Placing a bid: everything that must happen together, in one database transaction."""
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.utils import timezone

from accounts.models import Customer
from wallet.models import Transaction
from wallet.services import get_balance

from .constants import BID_MAX, BID_MIN
from .models import Bid, Draw
from .utils import parse_amount

MIN_BID = BID_MIN  # kept for older imports


class BidError(Exception):
    """An expected failure. `code` is translated by the bot; `extra` carries values to show."""

    def __init__(self, code: str, message: str, status: int = 400, extra: dict | None = None):
        super().__init__(message)
        self.code, self.message, self.status, self.extra = code, message, status, extra or {}


@transaction.atomic
def place_bid(*, telegram_id: int, draw_id: int, amount_text: str):
    """Charge the fee and save the bid, or change nothing. Returns (bid, new_balance)."""
    amount = parse_amount(amount_text)
    if amount is None:
        raise BidError("INVALID_AMOUNT", "The amount must be a number with at most 2 decimals.", 422)

    # Lock the customer row: two bids from the same person are handled one after the other
    # (PostgreSQL). This makes "check balance, then charge" safe.
    customer = Customer.objects.select_for_update().filter(telegram_id=telegram_id).first()
    if not customer:
        raise BidError("CUSTOMER_NOT_FOUND", "No customer with this Telegram id.", 404)
    if customer.is_blocked:
        raise BidError("CUSTOMER_BLOCKED", "This account is blocked.", 403)

    # Lock the draw too: a bid and the settlement of the same draw can never overlap, so a bid
    # is either counted in the result or refused as closed.
    draw = Draw.objects.select_for_update(of=("self",)).filter(pk=draw_id, is_published=True).first()
    if not draw:
        raise BidError("DRAW_NOT_FOUND", "This draw does not exist.", 404)
    if draw.announced_at is not None or draw.bidding_closes_at <= timezone.now():
        raise BidError("DRAW_CLOSED", "Bidding on this draw has closed.", 409)

    if amount < BID_MIN or amount > BID_MAX:
        raise BidError("INVALID_AMOUNT", "The amount is outside the allowed range.", 422,
                       {"min": f"{BID_MIN:.2f}", "max": f"{BID_MAX:.2f}"})

    existing = Bid.objects.filter(customer=customer, draw=draw).first()
    if existing:
        raise BidError("ALREADY_BID", "You already placed a bid on this draw.", 409, {"amount": f"{existing.amount:.2f}"})

    balance = get_balance(customer)
    if balance < draw.fee:
        raise BidError("INSUFFICIENT_FUNDS", "The balance is lower than the bid fee.", 402,
                       {"balance": f"{balance:.2f}", "required": f"{draw.fee:.2f}"})

    try:
        with transaction.atomic():  # fee entry and bid are saved together or not at all
            fee_entry = None
            if draw.fee > 0:
                fee_entry = Transaction.objects.create(
                    customer=customer, kind=Transaction.Kind.BID_FEE, amount=-draw.fee,
                    note=f"Bid fee · {draw.item.name_en} (draw #{draw.id})")
            bid = Bid.objects.create(customer=customer, draw=draw, amount=amount, fee=draw.fee,
                                     fee_transaction=fee_entry)
    except IntegrityError:  # the database's unique rule caught a duplicate that slipped through
        existing = Bid.objects.filter(customer=customer, draw=draw).first()
        raise BidError("ALREADY_BID", "You already placed a bid on this draw.", 409,
                       {"amount": f"{existing.amount:.2f}" if existing else ""})
    return bid, balance - draw.fee

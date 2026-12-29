"""Closing a draw: find the lowest UNIQUE bid, or extend the draw when there is none.

Safe to run any number of times, even from two places at once: the draw row is locked and its
state is re-checked inside the transaction, so a draw is settled exactly once.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.db.models import Count
from django.utils import timezone

from accounts.models import Customer

from .models import Bid, Draw, Notification, Order
from .offers import make_offers


@dataclass
class Settlement:
    draw_id: int
    outcome: str                      # "won", "extended" or "skipped" (not due / already done / draft)
    winner: Customer | None = None
    amount: Decimal | None = None
    new_date: datetime | None = None
    notified: int = 0


def _bidders(bids) -> list[tuple[Customer, str]]:
    """[(customer, "2.00, 5.00")]: each person once, with all their amounts, lowest first."""
    people: dict = {}
    for b in bids.select_related("customer").order_by("amount"):
        people.setdefault(b.customer, []).append(f"{b.amount:.2f}")
    return [(c, ", ".join(a)) for c, a in people.items()]


def settle_draw(draw_id: int) -> Settlement:
    now = timezone.now()
    with transaction.atomic():
        draw = (Draw.objects.select_for_update(of=("self",)).select_related("item").filter(pk=draw_id).first())
        if draw is None or not draw.is_published or draw.announced_at is not None or draw.draw_date > now:
            return Settlement(draw_id, "skipped")

        bids = Bid.objects.filter(draw=draw)
        # The lowest amount that exactly ONE bidder entered.
        unique = bids.values("amount").annotate(n=Count("id")).filter(n=1).order_by("amount").first()
        titles = {"title_en": draw.item.name_en, "title_am": draw.item.name_am}

        if unique:
            amount = unique["amount"]
            winning = bids.select_related("customer").get(amount=amount)
            draw.winner, draw.winning_bid, draw.announced_at = winning.customer, amount, now
            draw.save(update_fields=["winner", "winning_bid", "announced_at", "updated_at"])
            order = Order.objects.create(draw=draw, customer=winning.customer, amount_due=amount)
            result_pdf = {"draw_id": draw.id, "pdf": "result"}  # the bot also sends the ranking PDF
            notes = [Notification(customer=winning.customer, draw=draw, kind=Notification.Kind.WON,
                                  payload={**titles, "amount": f"{amount:.2f}", "order_id": order.id, **result_pdf})]
            # One message per person, however many bids they placed. The winner gets no "lost" message.
            losers = _bidders(bids.exclude(customer=winning.customer))
            offers = make_offers(draw, [c for c, _ in losers])  # {customer_id: offer}, empty without a price
            for customer, amounts in losers:
                extra = {}
                offer = offers.get(customer.id)
                if offer:
                    extra = {"offer_id": offer.id, "offer_price": f"{offer.price:.2f}",
                             "list_price": f"{offer.list_price:.2f}", "discount": offer.discount_percent,
                             "offer_expires": offer.expires_at.isoformat()}
                notes.append(Notification(customer=customer, draw=draw, kind=Notification.Kind.LOST,
                                          payload={**titles, "your_bid": amounts,
                                                   "winning_bid": f"{amount:.2f}", **result_pdf, **extra}))
            Notification.objects.bulk_create(notes)
            return Settlement(draw.id, "won", winning.customer, amount, None, len(notes))

        # No unique bid (or no bids at all): extend. Keep the original time of day.
        step = timedelta(hours=settings.DRAW_EXTENSION_HOURS)
        new_date = draw.draw_date + step
        while new_date <= now:  # the job was down for a while: skip the missed rounds
            new_date += step
        draw.draw_date = new_date
        draw.extensions += 1
        draw.lock_notified_at = None  # the next round gets its own "bidding closed" list
        draw.save(update_fields=["draw_date", "extensions", "lock_notified_at", "updated_at"])
        notified = 0
        if draw.extensions == 1:  # tell bidders once, not on every extension
            notes = [Notification(customer=c, draw=draw, kind=Notification.Kind.EXTENDED,
                                  payload={**titles, "your_bid": amounts, "new_date": new_date.isoformat()})
                     for c, amounts in _bidders(bids)]
            Notification.objects.bulk_create(notes)
            notified = len(notes)
        return Settlement(draw.id, "extended", None, None, new_date, notified)


def settle_due_draws() -> list[Settlement]:
    """Settle every published draw whose time has come."""
    ids = list(Draw.objects.filter(is_published=True, announced_at__isnull=True, draw_date__lte=timezone.now())
               .order_by("draw_date").values_list("id", flat=True))
    return [r for r in (settle_draw(i) for i in ids) if r.outcome != "skipped"]

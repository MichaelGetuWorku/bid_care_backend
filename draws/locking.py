"""Bidding closes BID_CUTOFF_MINUTES before the draw time. At that moment every bidder is sent the list of
participants (a PDF, by the bot). This runs next to the settlement job and is safe to run any number of times:
each draw is announced once per round."""
from django.db import transaction
from django.utils import timezone

from .models import Bid, Draw, Notification


def lock_draw(draw_id: int) -> int:
    """Queue the 'bidding closed' message for every bidder of one draw. Returns how many were queued."""
    now = timezone.now()
    with transaction.atomic():
        draw = Draw.objects.select_for_update(of=("self",)).select_related("item").filter(pk=draw_id).first()
        if (draw is None or not draw.is_published or draw.announced_at is not None or draw.lock_notified_at is not None
                or draw.bidding_closes_at > now):
            return 0
        people = {b.customer_id: b.customer for b in Bid.objects.filter(draw=draw).select_related("customer")}
        payload = {"title_en": draw.item.name_en, "title_am": draw.item.name_for("am"), "draw_id": draw.id,
                   "pdf": "locked", "draw_date": draw.draw_date.isoformat(), "bidders": len(people)}
        Notification.objects.bulk_create([Notification(customer=c, draw=draw, kind=Notification.Kind.BIDS_CLOSED,
                                                       payload=payload) for c in people.values()])
        draw.lock_notified_at = now
        draw.save(update_fields=["lock_notified_at", "updated_at"])
        return len(people)


def announce_locked_draws() -> dict[int, int]:
    """For every draw whose bidding just closed: {draw_id: messages queued}."""
    ids = list(Draw.objects.filter(is_published=True, announced_at__isnull=True, lock_notified_at__isnull=True)
               .values_list("id", flat=True))
    done = {}
    for i in ids:
        n = lock_draw(i)
        if n or Draw.objects.filter(pk=i, lock_notified_at__isnull=False).exists():
            done[i] = n
    return done

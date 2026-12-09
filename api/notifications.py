"""The bot's outbox: fetch messages to send, then report what happened.

    GET  /notifications/pending            -> messages waiting to be sent (they are "claimed" for 5 minutes)
    POST /notifications/{id}/result        -> {"outcome": "delivered" | "failed" | "retry", "error": "..."}
"""
from datetime import timedelta
from typing import List

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from ninja import Router

from draws.models import Notification

from .errors import ApiError
from .serializers import media_url
from .schemas import ErrorOut, NotificationOut, NotificationResultIn, OkOut, UnauthorizedOut, ValidationErrorOut

router = Router(tags=["Notifications"])
CLAIM_MINUTES = 5  # a claimed message that was never reported is offered again after this long


@router.get("/pending", response={200: List[NotificationOut], 401: UnauthorizedOut}, summary="Messages the bot should send now")
def pending(request, limit: int = 50):
    """The bot's outbox. Returns messages waiting to be sent and **claims** them for 5 minutes, so a second call
    does not return the same ones. If the bot never reports back, they are offered again after 5 minutes.

    Query: `limit` (1 to 200, default 50). `payload` depends on `kind`:

    | `kind` | Sent to | `payload` |
    |---|---|---|
    | `won` | the winner | `title_en`, `title_am`, `amount` |
    | `lost` | every other bidder | `title_en`, `title_am`, `your_bid`, `winning_bid` |
    | `extended` | every bidder, once | `title_en`, `title_am`, `your_bid`, `new_date` (ISO 8601) |
    | `announcement` | all or selected customers (sent by staff) | `title_en`, `title_am`, `text_en`, `text_am` (Amharic already falls back to English), `image` (full link or `null`), `button` (`null` or `{action, label_en, label_am, url}`) |

    `button.action` is `url` (open `button.url`) or one of `open_draws`, `open_bids`, `open_wallet`,
    `open_orders` (the bot opens that screen). Text is at most 1000 characters, so it fits a photo caption.
    """
    limit = max(1, min(limit, 200))
    now = timezone.now()
    with transaction.atomic():
        rows = list(
            Notification.objects.select_for_update(skip_locked=True, of=("self",)).select_related("customer")
            .filter(delivered_at__isnull=True, failed_at__isnull=True)
            .filter(Q(claimed_at__isnull=True) | Q(claimed_at__lt=now - timedelta(minutes=CLAIM_MINUTES)))
            .order_by("id")[:limit])
        Notification.objects.filter(pk__in=[r.pk for r in rows]).update(claimed_at=now)
    return [{"id": n.id, "telegram_id": n.customer.telegram_id, "language": n.customer.language,
             "kind": n.kind, "payload": _payload(request, n)} for n in rows]


def _payload(request, n: Notification) -> dict:
    """The stored payload; for announcements the photo's file name becomes a full link."""
    if n.kind != Notification.Kind.ANNOUNCEMENT or not n.payload.get("image"):
        return n.payload
    return {**n.payload, "image": media_url(request, n.payload["image"])}


@router.post("/{notification_id}/result", response={200: OkOut, 404: ErrorOut, 422: ValidationErrorOut, 401: UnauthorizedOut},
             summary="Report what happened to a message")
def result(request, notification_id: int, payload: NotificationResultIn):
    """After trying to send a message, tell the backend what happened.

    * `delivered`: it was sent. Final.
    * `failed`: give up (for example the customer blocked the bot). Final.
    * `retry`: try again later. After 5 attempts the message is marked failed.

    Reporting a message that is already final is harmless. Errors: `404 NOTIFICATION_NOT_FOUND`."""
    n = Notification.objects.filter(pk=notification_id).first()
    if not n:
        raise ApiError("NOTIFICATION_NOT_FOUND", "No such notification.", 404)
    if n.delivered_at or n.failed_at:  # already final: reporting twice is harmless
        return {"ok": True}
    now = timezone.now()
    if payload.outcome == "delivered":
        n.delivered_at = now
    elif payload.outcome == "failed":  # e.g. the customer blocked the bot: never retry
        n.failed_at, n.last_error = now, payload.error[:255]
    else:  # retry: try again later, up to MAX_ATTEMPTS
        n.attempts += 1
        n.claimed_at, n.last_error = None, payload.error[:255]
        if n.attempts >= Notification.MAX_ATTEMPTS:
            n.failed_at = now
    n.save()
    return {"ok": True}

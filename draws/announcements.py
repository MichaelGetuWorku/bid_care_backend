"""Sending an announcement: copy it into the outbox, one Notification per customer.

Safe to call twice (double click, two admins): the announcement row is locked and a sent
announcement is never sent again."""
from django.db import transaction
from django.utils import timezone

from accounts.models import Customer

from .models import Announcement, Notification


class AnnouncementError(Exception):
    pass


def build_payload(a: Announcement) -> dict:
    """What the bot needs to write the message. Amharic falls back to English here, so the bot
    can simply pick the customer's language."""
    button = None
    if a.button != Announcement.Button.NONE:
        button = {"action": a.button, "label_en": a.button_label_en,
                  "label_am": a.button_label_am or a.button_label_en,
                  "url": a.button_url or None}
    return {
        "title_en": a.title_en, "title_am": a.title_am or a.title_en,
        "text_en": a.text_en, "text_am": a.text_am or a.text_en,
        "image": a.image.name or None,   # a file name; the API turns it into a full link
        "button": button,
    }


def recipients_of(a: Announcement):
    customers = Customer.objects.filter(is_blocked=False)
    if a.audience == Announcement.Audience.SELECTED:
        customers = customers.filter(announcements=a)
    return customers


def send_announcement(announcement_id: int) -> int:
    """Queue the announcement for every recipient. Returns how many customers will get it."""
    with transaction.atomic():
        a = Announcement.objects.select_for_update().get(pk=announcement_id)
        if a.is_sent:
            raise AnnouncementError("This announcement was already sent.")
        customers = list(recipients_of(a).only("id"))
        if not customers:
            raise AnnouncementError("There is nobody to send it to (no customers, or none selected).")
        payload = build_payload(a)
        Notification.objects.bulk_create(
            [Notification(customer_id=c.id, announcement=a, kind=Notification.Kind.ANNOUNCEMENT, payload=payload)
             for c in customers], batch_size=500)
        a.sent_at, a.recipient_count = timezone.now(), len(customers)
        a.save(update_fields=["sent_at", "recipient_count"])
        return len(customers)

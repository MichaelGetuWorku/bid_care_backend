from typing import Optional

from django.conf import settings
from django.core.files.storage import default_storage


def money(value) -> str:
    return f"{value:.2f}"


def media_url(request, name: str) -> str:
    """Full link to a stored file, given its name inside the media folder."""
    url = default_storage.url(name)
    if settings.PUBLIC_BASE_URL:
        return settings.PUBLIC_BASE_URL.rstrip("/") + url
    return request.build_absolute_uri(url)


def image_url(request, item) -> Optional[str]:
    if not item.image:
        return None
    return media_url(request, item.image.name)


def bid_out(request, bid, lang: str) -> dict:
    """A customer's own bid together with the state of its draw."""
    draw = bid.draw
    phase = draw.phase
    return {
        "id": bid.id, "draw_id": draw.id, "title": draw.item.name_for(lang),
        "image": image_url(request, draw.item), "amount": money(bid.amount), "fee": money(bid.fee),
        "placed_at": bid.created_at, "draw_date": draw.draw_date, "status": phase,
        "winning_bid": money(draw.winning_bid) if phase == "announced" and draw.winning_bid is not None else None,
        "won": phase == "announced" and draw.winner_id == bid.customer_id and bid.amount == draw.winning_bid,
    }


def delivery_fields(source) -> dict:
    """{delivery_id, delivery_status} of an order or an offer (None until it is paid for)."""
    d = getattr(source, "delivery", None)
    return {"delivery_id": d.id if d else None, "delivery_status": d.status if d else None}

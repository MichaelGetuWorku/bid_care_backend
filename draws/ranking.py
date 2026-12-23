"""Who bid on a draw, as shown to OTHER people (the PDF and the website).

Privacy rules: the phone is hidden in the middle (+251940****0), the name is shortened to first name +
last initial, and the amounts stay hidden (**.**) until the result is announced.
"""
from collections import Counter

from .models import Bid, Draw
from .utils import mask_name


def mask_phone(phone: str) -> str:
    """"+251940123450" -> "+251940****0": the country code and operator digits and the last digit stay."""
    p = (phone or "").strip()
    return p if len(p) < 9 else f"{p[:7]}****{p[-1]}"


def participants(draw: Draw) -> list[dict]:
    """While bidding is closed and the result is not out: everyone who bid, in the order they bid. No amounts."""
    bids = Bid.objects.filter(draw=draw).select_related("customer").order_by("created_at", "id")
    return [{"number": i, "name": mask_name(b.customer.name), "phone": mask_phone(b.customer.phone), "amount": "**.**"}
            for i, b in enumerate(bids, 1)]


def ranking(draw: Draw) -> list[dict]:
    """After the result: best first. A bid nobody else made ranks above shared ones, lowest first, so the winner is
    row 1. Shared amounts follow, lowest first."""
    bids = list(Bid.objects.filter(draw=draw).select_related("customer").order_by("amount", "created_at", "id"))
    counts = Counter(b.amount for b in bids)
    ordered = sorted(bids, key=lambda b: (counts[b.amount] > 1, b.amount, b.created_at, b.id))
    rows = []
    for i, b in enumerate(ordered, 1):
        unique = counts[b.amount] == 1
        won = draw.winner_id == b.customer_id and b.amount == draw.winning_bid  # only the winning bid itself
        status = "winner" if won else ("unique" if unique else "shared")
        rows.append({"rank": i, "name": mask_name(b.customer.name), "phone": mask_phone(b.customer.phone),
                     "amount": f"{b.amount:.2f}", "status": status})
    return rows

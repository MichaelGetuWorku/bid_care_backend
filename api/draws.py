from typing import List, Optional

from django.db.models import Count
from django.utils import timezone
from ninja import Router

from draws.constants import BID_MAX, BID_MIN
from draws.models import Draw
from draws.utils import mask_name, pick_language

from .schemas import OpenDrawOut, PastDrawOut, UnauthorizedOut
from .serializers import image_url as _image_url
from .serializers import money as _money

router = Router(tags=["Draws"])


@router.get("/open", response={200: List[OpenDrawOut], 401: UnauthorizedOut}, summary="Draws users can bid on now")
def open_draws(request, lang: Optional[str] = None):
    """Published draws that have not reached their draw date, **soonest first**. A draw that was extended
    (nobody had a unique bid) appears here again with its new `draw_date`.

    Query: `lang` = `en` or `am` (falls back to the `Accept-Language` header, then English). A missing
    Amharic translation falls back to English. The bid range is the same for every draw (`min_bid`, `max_bid`)."""
    lang = pick_language(lang, request.headers.get("Accept-Language", ""))
    draws = (Draw.objects.select_related("item")
             .filter(is_published=True, announced_at__isnull=True, draw_date__gt=timezone.now())
             .order_by("draw_date"))
    return [{
        "id": d.id, "title": d.item.name_for(lang), "description": d.item.description_for(lang),
        "image": _image_url(request, d.item), "fee": _money(d.fee), "draw_date": d.draw_date,
        "min_bid": _money(BID_MIN), "max_bid": _money(BID_MAX),
    } for d in draws]


@router.get("/past", response={200: List[PastDrawOut], 401: UnauthorizedOut}, summary="Completed draws with winners")
def past_draws(request, lang: Optional[str] = None):
    """Announced draws, **newest first**. The winner's name is shortened to first name + last initial.

    Query: `lang` = `en` or `am`. `bids_count` is how many bids the draw had."""
    lang = pick_language(lang, request.headers.get("Accept-Language", ""))
    draws = (Draw.objects.select_related("item", "winner").annotate(n_bids=Count("bids"))
             .filter(is_published=True, announced_at__isnull=False,
                     winner__isnull=False, winning_bid__isnull=False)
             .order_by("-announced_at"))
    return [{
        "id": d.id, "title": d.item.name_for(lang), "description": d.item.description_for(lang),
        "image": _image_url(request, d.item), "winner": mask_name(d.winner.name),
        "winning_bid": _money(d.winning_bid), "announced_at": d.announced_at,
        "bids_count": d.n_bids,
    } for d in draws]

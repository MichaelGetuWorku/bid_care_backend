from typing import List, Optional

from datetime import timedelta

from django.conf import settings
from django.http import HttpResponse
from django.db.models import Count
from django.utils import timezone
from ninja import Router

from draws.constants import BID_MAX, BID_MIN
from draws.models import Draw
from draws.pdfs import build_pdf
from draws.utils import mask_name, pick_language

from .errors import ApiError
from .schemas import ErrorOut, OpenDrawOut, PastDrawOut, UnauthorizedOut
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
             .filter(is_published=True, announced_at__isnull=True,
                     draw_date__gt=timezone.now() + timedelta(minutes=settings.BID_CUTOFF_MINUTES))
             .order_by("draw_date"))
    return [{
        "id": d.id, "title": d.item.name_for(lang), "description": d.item.description_for(lang),
        "image": _image_url(request, d.item), "fee": _money(d.fee), "draw_date": d.draw_date,
        "bidding_closes_at": d.bidding_closes_at, "min_bid": _money(BID_MIN), "max_bid": _money(BID_MAX),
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


@router.get("/{draw_id}/bids-pdf", response={200: bytes, 404: ErrorOut, 409: ErrorOut, 401: UnauthorizedOut},
            summary="The bidders PDF the bot sends (stage: locked or result)")
def bids_pdf(request, draw_id: int, stage: str = "locked", lang: Optional[str] = None):
    """A PDF styled like the addisbeauty website. Query: `stage` and `lang` (`en` or `am`).

    * `locked`: bidding is closed. Lists every bidder, phone hidden in the middle (+251940****0) and every bid
      shown as `**.**`. Only available once bidding has closed (30 minutes before the draw time).
    * `result`: the result is announced. All bids ranked, best first, winner highlighted.

    Errors: `404 DRAW_NOT_FOUND`, `409 NOT_READY` (bidding is still open / result not announced yet), `422`-style
    `404 UNKNOWN_STAGE`."""
    draw = Draw.objects.select_related("item", "winner").filter(pk=draw_id, is_published=True).first()
    if draw is None:
        raise ApiError("DRAW_NOT_FOUND", "This draw does not exist.", 404)
    if stage not in ("locked", "result"):
        raise ApiError("UNKNOWN_STAGE", "stage must be 'locked' or 'result'.", 404)
    if stage == "locked" and draw.bidding_open:
        raise ApiError("NOT_READY", "Bidding is still open.", 409)
    if stage == "result" and draw.announced_at is None:
        raise ApiError("NOT_READY", "The result is not announced yet.", 409)
    lang = pick_language(lang, request.headers.get("Accept-Language", ""))
    resp = HttpResponse(build_pdf(draw, stage, lang), content_type="application/pdf")
    resp["Content-Disposition"] = f'inline; filename="addisbeauty-draw-{draw.id}-{stage}.pdf"'
    return resp

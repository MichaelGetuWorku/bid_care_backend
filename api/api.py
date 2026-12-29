from django.conf import settings
from ninja import NinjaAPI
from ninja.errors import ValidationError

from draws.services import BidError

from .auth import BotApiKey
from .bids import router as bids_router
from .delivery import router as delivery_router
from .customers import router as customers_router
from .draws import router as draws_router
from .errors import ApiError
from .offers import router as offers_router
from .web import router as web_router
from .notifications import router as notifications_router
from .schemas import HealthOut
from .wallet import router as wallet_router

try:  # the Swagger page object lives in different places in different django-ninja versions
    from ninja import Swagger
except ImportError:
    try:
        from ninja.openapi.docs import Swagger
    except ImportError:
        Swagger = None

DESCRIPTION = """
The API behind the **addisbeauty Telegram bot**: customers, draws, bids, the wallet, winner notifications.

### Try it here
1. Click **Authorize** (top right) and paste the value of `BOT_API_KEY` from the backend's `.env`. It is remembered in this browser.
2. Open an endpoint, click **Try it out**, edit the example and press **Execute**.
3. Every endpoint lists its possible error responses; the example shown for each is a real response body.

### Conventions
* **Authentication:** every endpoint except `GET /health` needs `Authorization: Bearer <BOT_API_KEY>`. A missing or wrong key gives `401`.
* **Money** is text with two decimals, in ETB: `"30.00"`. Never a number, so nothing is lost to rounding.
* **Bid range:** `0.01` to `100.00` for every draw. Up to 5 bids per customer per draw, each a different amount and each charged the fee (`bids/place-many` pays for a list at once).
* **Dates** are ISO 8601 in UTC, for example `2026-12-05T15:00:00Z`.
* **Language:** `?lang=am` or `?lang=en` (or the `Accept-Language` header). Missing Amharic text falls back to English.
* **Errors** are JSON: `{"code": "DUPLICATE_AMOUNT", "message": "...", ...extra fields}`. The bot translates the **code**; the message is English for developers.

### Typical flow
`register` → `wallet/payment-info` → `wallet/{id}/deposits` *(staff approve the receipt)* → `draws/open` → `bids/place` → *(the draw closes, the winner is picked, messages are queued)* → `notifications/pending` → `notifications/{id}/result` → `customers/{id}/orders`, `offers/{id}` ("Buy it for less": 10% off for one week for those who did not win)

The lowest amount that **exactly one** customer entered wins (bids 2, 2, 4, 5, 5 → **4** wins). If nobody is unique the draw is extended.
"""

extra = {}
if Swagger is not None:
    try:  # remember the key after a page refresh, show how long each call took
        extra["docs"] = Swagger(settings={"persistAuthorization": True, "displayRequestDuration": True,
                                          "tryItOutEnabled": True})
    except TypeError:
        extra["docs"] = Swagger()

api = NinjaAPI(
    title="addisbeauty Bot API",
    version="1.0.0",
    description=DESCRIPTION,
    auth=BotApiKey(),
    docs_url="/docs" if settings.DEBUG else None,            # interactive docs only while developing
    openapi_url="/openapi.json" if settings.DEBUG else None,  # and the raw spec too
    **extra,
)
api.add_router("/customers", customers_router)
api.add_router("/draws", draws_router)
api.add_router("/wallet", wallet_router)
api.add_router("/bids", bids_router)
api.add_router("/notifications", notifications_router)
api.add_router("/offers", offers_router)
api.add_router("", delivery_router)
api.add_router("/web", web_router)


@api.exception_handler(ApiError)
def on_api_error(request, exc: ApiError):
    return api.create_response(request, {"code": exc.code, "message": exc.message, **exc.extra}, status=exc.status)


@api.exception_handler(BidError)
def on_bid_error(request, exc: BidError):
    return api.create_response(request, {"code": exc.code, "message": exc.message, **exc.extra}, status=exc.status)


@api.exception_handler(ValidationError)
def on_validation_error(request, exc: ValidationError):
    return api.create_response(
        request, {"code": "VALIDATION_ERROR", "message": "Invalid request data.", "details": exc.errors}, status=422)


@api.get("/health", auth=None, response=HealthOut, tags=["System"], summary="Is the backend running?")
def health(request):
    """No key needed. Returns `{"status": "ok"}` when the server is up."""
    return {"status": "ok"}

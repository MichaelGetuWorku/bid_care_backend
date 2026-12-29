"""Request and response shapes. Everything here also feeds Swagger: each class has an example."""
from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from ninja import Schema
from pydantic import ConfigDict, Field


def example(data: dict) -> ConfigDict:
    """Use `data` as the example value shown in Swagger."""
    return ConfigDict(json_schema_extra={"examples": [data]})


CUSTOMER_EXAMPLE = {
    "telegram_id": 123456789, "name": "Abebe Kebede", "phone": "+251911000000", "username": "abebe",
    "language": "am", "is_blocked": False, "created_at": "2026-12-03T07:15:30Z", "balance": "70.00", "bids_count": 1,
}
BID_EXAMPLE = {
    "id": 41, "draw_id": 3, "title": "Luxury Perfume 100 ml", "image": "http://127.0.0.1:8000/media/items/2026/12/1001.jpg",
    "amount": "5.25", "fee": "30.00", "placed_at": "2026-12-03T07:20:00Z", "draw_date": "2026-12-05T15:00:00Z",
    "status": "open", "winning_bid": None, "won": False,
}


# ----------------------------------------------------------------------------- errors
class UnauthorizedOut(Schema):
    """Missing or wrong key. Send `Authorization: Bearer <BOT_API_KEY>`."""
    detail: str
    model_config = example({"detail": "Unauthorized"})


class ErrorOut(Schema):
    """Every error has a stable `code` (the bot translates it into English or Amharic) and an English
    `message` for developers. Some errors carry extra values (see the specific error schemas)."""
    code: str = Field(..., description="Stable error code, e.g. DUPLICATE_AMOUNT")
    message: str = Field(..., description="English text for developers and logs")
    model_config = example({"code": "CUSTOMER_NOT_FOUND", "message": "No customer with this Telegram id."})


class ValidationErrorOut(ErrorOut):
    """The request body or query was invalid (HTTP 422)."""
    details: List[Any] = Field(..., description="What was wrong, per field")
    model_config = example({
        "code": "VALIDATION_ERROR", "message": "Invalid request data.",
        "details": [{"type": "literal_error", "loc": ["body", "payload", "language"],
                     "msg": "Input should be 'en' or 'am'"}],
    })


class InsufficientFundsOut(ErrorOut):
    """The wallet balance is lower than the bid fee."""
    balance: str = Field(..., description="Current balance")
    required: str = Field(..., description="The bid fee")
    model_config = example({"code": "INSUFFICIENT_FUNDS", "message": "The balance is lower than the bid fee.",
                            "balance": "10.00", "required": "30.00"})


class InvalidAmountOut(ErrorOut):
    """The amount is not a number with at most 2 decimals, or is outside the allowed range."""
    min: Optional[str] = Field(None, description="Lowest allowed bid")
    max: Optional[str] = Field(None, description="Highest allowed bid")
    model_config = example({"code": "INVALID_AMOUNT", "message": "The amount is outside the allowed range.",
                            "min": "0.01", "max": "100.00"})


# ----------------------------------------------------------------------------- customers
class RegisterIn(Schema):
    """Sent by the bot when a user shares their contact."""
    telegram_id: int = Field(..., gt=0, description="The user's Telegram id")
    name: str = Field(..., min_length=1, max_length=150, description="Full name from the shared contact")
    phone: str = Field(..., min_length=5, max_length=30,
                       description="Any common format. 251911000000, 0911000000 and +251 91 100 0000 are all stored as +251911000000")
    username: Optional[str] = Field(None, max_length=64, description="Telegram username, with or without the @")
    language: Literal["en", "am"] = Field("en", description="en = English, am = Amharic")
    model_config = example({"telegram_id": 123456789, "name": "Abebe Kebede", "phone": "251911000000",
                            "username": "abebe", "language": "am"})


class CustomerPatchIn(Schema):
    """Fields to change. Today only the language can be changed."""
    language: Optional[Literal["en", "am"]] = Field(None, description="en = English, am = Amharic")
    model_config = example({"language": "am"})


class CustomerOut(Schema):
    """A registered customer, with their current balance."""
    telegram_id: int
    name: str
    phone: str = Field(..., description="International format")
    username: str
    language: str = Field(..., description="en or am")
    is_blocked: bool
    created_at: datetime
    balance: str = Field(..., description="Wallet balance in ETB, two decimals")
    bids_count: int = Field(..., description="How many bids they placed")
    model_config = example(CUSTOMER_EXAMPLE)


class RegisterOut(Schema):
    """`created` is false when this Telegram user was already registered (nothing changes)."""
    created: bool
    customer: CustomerOut
    model_config = example({"created": True, "customer": CUSTOMER_EXAMPLE})


class HealthOut(Schema):
    status: str
    model_config = example({"status": "ok"})


# ----------------------------------------------------------------------------- draws
class OpenDrawOut(Schema):
    """A draw people can bid on now. Text is in the requested language (English if no translation)."""
    id: int = Field(..., description="Draw id (use it to place a bid)")
    title: str
    description: str
    image: Optional[str] = Field(None, description="Absolute photo URL, or null")
    fee: str = Field(..., description="Bid fee in ETB, charged once, never refunded")
    draw_date: datetime = Field(..., description="The result is drawn at this time (UTC). It moves forward if the draw is extended")
    bidding_closes_at: datetime = Field(..., description="New bids stop here: 30 minutes before `draw_date` (BID_CUTOFF_MINUTES)")
    min_bid: str = Field(..., description="Lowest allowed bid, the same for every draw")
    max_bid: str = Field(..., description="Highest allowed bid, the same for every draw")
    model_config = example({
        "id": 3, "title": "Luxury Perfume 100 ml", "description": "Eau de parfum with floral and woody notes.",
        "image": "http://127.0.0.1:8000/media/items/2026/12/1001.jpg", "fee": "30.00",
        "draw_date": "2026-12-05T15:00:00Z", "bidding_closes_at": "2026-12-05T14:30:00Z", "min_bid": "0.01", "max_bid": "100.00",
    })


class PastDrawOut(Schema):
    """A finished draw with its winner."""
    id: int
    title: str
    description: str
    image: Optional[str]
    winner: str = Field(..., description="First name and last initial only, e.g. Selam M.")
    winning_bid: str = Field(..., description="The lowest unique bid, in ETB")
    announced_at: datetime
    bids_count: Optional[int] = Field(None, description="How many bids the draw had")
    model_config = example({
        "id": 1, "title": "Nail Polish Collection", "description": "8 gel-finish nail polishes in trending colors.",
        "image": "http://127.0.0.1:8000/media/items/2026/12/2001.jpg", "winner": "Selam M.",
        "winning_bid": "3.47", "announced_at": "2026-12-01T15:00:00Z", "bids_count": 412,
    })


# ----------------------------------------------------------------------------- wallet
class BalanceOut(Schema):
    balance: str = Field(..., description="ETB with two decimals")
    model_config = example({"balance": "120.50"})


class DemoDepositIn(Schema):
    """Test money. Refused unless demo deposits are turned on (DEBUG, or ALLOW_DEMO_DEPOSITS=1)."""
    amount: str = Field(..., min_length=1, max_length=20, description="Between 0.01 and 100000")
    model_config = example({"amount": "500"})


class TransactionOut(Schema):
    """One line of the wallet ledger. Negative amounts are money leaving (fees)."""
    id: int
    kind: str = Field(..., description="deposit, bid_fee, purchase or adjustment")
    amount: str
    note: str
    created_at: datetime
    model_config = example({"id": 12, "kind": "bid_fee", "amount": "-30.00",
                            "note": "Bid fee · Luxury Perfume 100 ml (draw #3)", "created_at": "2026-12-03T07:20:00Z"})


# ----------------------------------------------------------------------------- bids
class PlaceBidIn(Schema):
    """Place a bid. The fee is charged at the same moment."""
    telegram_id: int = Field(..., gt=0, description="The bidder's Telegram id")
    draw_id: int = Field(..., gt=0, description="The draw to bid on")
    amount: str = Field(..., min_length=1, max_length=20,
                        description="Text between 0.01 and 100 with at most 2 decimals: 5, 12.5, 0.33")
    model_config = example({"telegram_id": 123456789, "draw_id": 3, "amount": "5.25"})


class PlaceBidOut(Schema):
    bid_id: int
    draw_id: int
    amount: str = Field(..., description="Always two decimals: 5 becomes 5.00")
    fee: str = Field(..., description="The fee that was charged")
    placed_at: datetime
    balance: str = Field(..., description="Wallet balance after the fee")
    model_config = example({"bid_id": 41, "draw_id": 3, "amount": "5.25", "fee": "30.00",
                            "placed_at": "2026-12-03T07:20:00Z", "balance": "70.00"})


class PlaceBidsIn(Schema):
    """Pay for several bids on one draw at once. One fee per bid."""
    telegram_id: int = Field(..., gt=0, description="The bidder's Telegram id")
    draw_id: int = Field(..., gt=0, description="The draw to bid on")
    amounts: List[str] = Field(..., min_length=1, max_length=20, description="Different amounts, each 0.01 to 100")
    model_config = example({"telegram_id": 123456789, "draw_id": 3, "amounts": ["5.25", "7"]})


class PlacedBidRow(Schema):
    bid_id: int
    amount: str


class PlaceBidsOut(Schema):
    draw_id: int
    bids: List[PlacedBidRow]
    total_fee: str
    balance: str = Field(..., description="Wallet balance after the fees")


class BidSlotsOut(Schema):
    """What this customer already placed on a draw and how many more they may place."""
    amounts: List[str] = Field(..., description="Their bids on this draw, lowest first")
    max: int
    remaining: int


class MyBidOut(Schema):
    """A customer's OWN bid plus the state of its draw. Other people's bids are never exposed."""
    id: int
    draw_id: int
    title: str
    image: Optional[str]
    amount: str
    fee: str
    placed_at: datetime
    draw_date: datetime
    status: str = Field(..., description="open, closed (waiting for the result) or announced")
    winning_bid: Optional[str] = Field(None, description="Only once announced")
    won: bool = Field(..., description="True if this customer won the draw")
    model_config = example(BID_EXAMPLE)


class OrderOut(Schema):
    """What a winner owes: exactly their winning bid."""
    id: int
    draw_id: int
    title: str
    image: Optional[str]
    amount_due: str
    status: str = Field(..., description="pending (awaiting payment), paid or cancelled")
    created_at: datetime
    delivery_id: Optional[int] = Field(None, description="Once paid")
    delivery_status: Optional[str] = Field(None, description="awaiting_address, preparing, out_for_delivery or delivered")
    model_config = example({"id": 7, "draw_id": 1, "title": "Nail Polish Collection",
                            "image": "http://127.0.0.1:8000/media/items/2026/12/2001.jpg",
                            "amount_due": "3.47", "status": "pending", "created_at": "2026-12-01T15:00:00Z"})


# ----------------------------------------------------------------------------- notifications
class NotificationOut(Schema):
    """A message the bot should send. `payload` depends on `kind` (see the endpoint description)."""
    id: int
    telegram_id: int
    language: str = Field(..., description="The customer's language: en or am")
    kind: str = Field(..., description="won, lost, extended, announcement, bids_closed, deposit_approved, deposit_rejected, delivery_out or delivery_done")
    payload: Dict[str, Any]
    model_config = example({"id": 55, "telegram_id": 123456789, "language": "am", "kind": "won",
                            "payload": {"title_en": "Luxury Perfume 100 ml", "title_am": "ቅንጡ ሽቶ 100 ሚሊ", "amount": "3.47"}})


class NotificationResultIn(Schema):
    outcome: Literal["delivered", "failed", "retry"] = Field(
        ..., description="delivered = sent; failed = give up (e.g. user blocked the bot); retry = try again later")
    error: str = Field("", max_length=500, description="Why it failed, for the admin's Notifications list")
    model_config = example({"outcome": "delivered", "error": ""})


class OkOut(Schema):
    ok: bool
    model_config = example({"ok": True})


# ----------------------------------------------------------------------------- deposits (Telebirr + receipt)
class PaymentInfoOut(Schema):
    """Where the customer sends money. `telebirr_number` is empty until staff fill it in."""
    telebirr_number: str
    account_name: str
    note: str = Field(..., description="Extra instruction in the requested language (may be empty)")
    model_config = example({"telebirr_number": "0911000000", "account_name": "addisbeauty", "note": ""})


class DepositOut(Schema):
    id: int
    amount: str
    status: str = Field(..., description="pending, approved or rejected")
    reject_reason: str
    created_at: datetime
    reviewed_at: Optional[datetime]
    model_config = example({"id": 4, "amount": "200.00", "status": "pending", "reject_reason": "",
                            "created_at": "2026-12-03T07:20:00Z", "reviewed_at": None})


# ----------------------------------------------------------------------------- second-chance offers
class OfferOut(Schema):
    """A discounted chance to buy an item the customer bid on and did not win."""
    id: int
    draw_id: int
    title: str
    image: Optional[str]
    list_price: str
    discount_percent: int
    price: str = Field(..., description="What the customer pays (list price minus the discount)")
    state: str = Field(..., description="open, expired, purchased (bought, waiting for delivery) or delivered")
    expires_at: datetime
    delivery_id: Optional[int] = None
    delivery_status: Optional[str] = None
    model_config = example({"id": 9, "draw_id": 3, "title": "Luxury Perfume 100 ml", "image": None,
                            "list_price": "2000.00", "discount_percent": 10, "price": "1800.00", "state": "open",
                            "expires_at": "2026-12-06T15:00:00Z"})


class BuyOfferIn(Schema):
    telegram_id: int = Field(..., gt=0)
    model_config = example({"telegram_id": 123456789})


class BuyOfferOut(Schema):
    offer: OfferOut
    balance: str = Field(..., description="Wallet balance after paying")


# ----------------------------------------------------------------------------- payment and delivery
class PayOrderIn(Schema):
    telegram_id: int = Field(..., gt=0)


class PayOrderOut(Schema):
    order_id: int
    delivery_id: int
    amount: str
    balance: str


class DeliveryOut(Schema):
    id: int
    title: str
    source: str = Field(..., description="order (a won prize) or offer (Buy it for less)")
    status: str
    address_text: str
    map_url: str
    instructions: str
    courier_note: str

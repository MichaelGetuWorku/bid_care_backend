from ninja import Router

from draws.services import place_bid, place_bids

from .schemas import (ErrorOut, InsufficientFundsOut, InvalidAmountOut, PlaceBidIn, PlaceBidOut,
                      PlaceBidsIn, PlaceBidsOut, UnauthorizedOut)
from .serializers import money

router = Router(tags=["Bids"])


@router.post("/place",
             response={201: PlaceBidOut, 402: InsufficientFundsOut, 403: ErrorOut, 404: ErrorOut, 409: ErrorOut,
                       422: InvalidAmountOut, 401: UnauthorizedOut},
             summary="Place a bid (charges the fee)")
def place(request, payload: PlaceBidIn):
    """Checks everything, **charges the bid fee** and saves the bid in **one database transaction**:
    either both happen or neither does.

    **Rules**

    * The amount is between **0.01 and 100** ETB with at most 2 decimals (`5`, `12.5`, `0.33`).
    * Up to **5 bids** per customer per draw, each a different amount; **every bid is charged the fee**. The same
      amount as someone else is allowed (that is how duplicates lose: only the lowest amount nobody else chose wins).
    * The customer's balance must cover the fee, and the draw must be published and not past its date.

    **Errors**

    | Status | `code` | Extra fields | Meaning |
    |---|---|---|---|
    | 402 | `INSUFFICIENT_FUNDS` | `balance`, `required` | Balance is lower than the fee |
    | 403 | `CUSTOMER_BLOCKED` | | An admin blocked this account |
    | 404 | `CUSTOMER_NOT_FOUND`, `DRAW_NOT_FOUND` | | Unknown customer, or the draw is missing or unpublished |
    | 409 | `DUPLICATE_AMOUNT` | `amount` | The customer already has a bid with this amount |
    | 409 | `TOO_MANY_BIDS` | `max`, `placed`, `remaining` | The limit of bids on this draw |
    | 409 | `DRAW_CLOSED` | | The draw date passed or the result is announced |
    | 422 | `INVALID_AMOUNT` | `min`, `max` | Not a number with at most 2 decimals, or out of range |
    | 422 | `VALIDATION_ERROR` | `details` | A field is missing or has the wrong type |

    When any error happens, **nothing is charged and nothing is saved**.
    """
    bid, balance = place_bid(telegram_id=payload.telegram_id, draw_id=payload.draw_id, amount_text=payload.amount)
    return 201, {"bid_id": bid.id, "draw_id": bid.draw_id, "amount": money(bid.amount), "fee": money(bid.fee),
                 "placed_at": bid.created_at, "balance": money(balance)}


@router.post("/place-many",
             response={201: PlaceBidsOut, 402: InsufficientFundsOut, 403: ErrorOut, 404: ErrorOut, 409: ErrorOut,
                       422: InvalidAmountOut, 401: UnauthorizedOut},
             summary="Pay for a list of bids at once (one fee each)")
def place_many(request, payload: PlaceBidsIn):
    """Same rules and errors as `bids/place`, for a list of amounts. **All or nothing**: if any amount is refused or
    the balance does not cover every fee, nothing is charged and nothing is saved."""
    bids, balance = place_bids(telegram_id=payload.telegram_id, draw_id=payload.draw_id, amount_texts=payload.amounts)
    return 201, {"draw_id": payload.draw_id, "bids": [{"bid_id": b.id, "amount": money(b.amount)} for b in bids],
                 "total_fee": money(sum(b.fee for b in bids)), "balance": money(balance)}

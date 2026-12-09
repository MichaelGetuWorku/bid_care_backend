from ninja import Router

from draws.services import place_bid

from .schemas import (AlreadyBidOut, ErrorOut, InsufficientFundsOut, InvalidAmountOut, PlaceBidIn, PlaceBidOut,
                      UnauthorizedOut)
from .serializers import money

router = Router(tags=["Bids"])


@router.post("/place",
             response={201: PlaceBidOut, 402: InsufficientFundsOut, 403: ErrorOut, 404: ErrorOut, 409: AlreadyBidOut,
                       422: InvalidAmountOut, 401: UnauthorizedOut},
             summary="Place a bid (charges the fee)")
def place(request, payload: PlaceBidIn):
    """Checks everything, **charges the bid fee** and saves the bid in **one database transaction**:
    either both happen or neither does.

    **Rules**

    * The amount is between **0.01 and 100** ETB with at most 2 decimals (`5`, `12.5`, `0.33`).
    * One bid per customer per draw. The same amount as someone else is allowed (that is how duplicates
      lose: only the lowest amount nobody else chose wins).
    * The customer's balance must cover the fee, and the draw must be published and not past its date.

    **Errors**

    | Status | `code` | Extra fields | Meaning |
    |---|---|---|---|
    | 402 | `INSUFFICIENT_FUNDS` | `balance`, `required` | Balance is lower than the fee |
    | 403 | `CUSTOMER_BLOCKED` | | An admin blocked this account |
    | 404 | `CUSTOMER_NOT_FOUND`, `DRAW_NOT_FOUND` | | Unknown customer, or the draw is missing or unpublished |
    | 409 | `ALREADY_BID` | `amount` | The customer already bid on this draw |
    | 409 | `DRAW_CLOSED` | | The draw date passed or the result is announced |
    | 422 | `INVALID_AMOUNT` | `min`, `max` | Not a number with at most 2 decimals, or out of range |
    | 422 | `VALIDATION_ERROR` | `details` | A field is missing or has the wrong type |

    When any error happens, **nothing is charged and nothing is saved**.
    """
    bid, balance = place_bid(telegram_id=payload.telegram_id, draw_id=payload.draw_id, amount_text=payload.amount)
    return 201, {"bid_id": bid.id, "draw_id": bid.draw_id, "amount": money(bid.amount), "fee": money(bid.fee),
                 "placed_at": bid.created_at, "balance": money(balance)}

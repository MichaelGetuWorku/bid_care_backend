from typing import List

from django.conf import settings
from ninja import Router

from draws.utils import parse_amount
from wallet.models import Transaction
from wallet.services import credit, get_balance

from .customers import get_customer_or_404
from .errors import ApiError
from .schemas import BalanceOut, DemoDepositIn, ErrorOut, TransactionOut, UnauthorizedOut
from .serializers import money

router = Router(tags=["Wallet"])
AUTH = {401: UnauthorizedOut}


@router.get("/{telegram_id}", response={200: BalanceOut, 404: ErrorOut, **AUTH}, summary="A customer's balance")
def balance(request, telegram_id: int):
    """The balance is the sum of the customer's ledger entries (deposits minus bid fees), in ETB.

    Errors: `404 CUSTOMER_NOT_FOUND`."""
    return {"balance": money(get_balance(get_customer_or_404(telegram_id)))}


@router.get("/{telegram_id}/transactions", response={200: List[TransactionOut], 404: ErrorOut, **AUTH},
            summary="Ledger entries, newest first")
def transactions(request, telegram_id: int, limit: int = 20):
    """Every change to the balance. Query: `limit` (1 to 100, default 20).

    Errors: `404 CUSTOMER_NOT_FOUND`."""
    customer = get_customer_or_404(telegram_id)
    rows = Transaction.objects.filter(customer=customer)[: max(1, min(limit, 100))]
    return [{"id": t.id, "kind": t.kind, "amount": money(t.amount), "note": t.note, "created_at": t.created_at}
            for t in rows]


@router.post("/{telegram_id}/demo-deposit", response={200: BalanceOut, 403: ErrorOut, 404: ErrorOut, 422: ErrorOut, **AUTH},
             summary="Add test money (demo mode only)")
def demo_deposit(request, telegram_id: int, payload: DemoDepositIn):
    """Adds test money to the wallet. Only works while demo deposits are allowed
    (`DEBUG=1`, or `ALLOW_DEMO_DEPOSITS=1`). Real deposits come from the payment provider.

    Errors: `403 DEMO_DEPOSITS_DISABLED`, `404 CUSTOMER_NOT_FOUND`, `422 INVALID_AMOUNT` (not 0.01 to 100000)."""
    if not settings.ALLOW_DEMO_DEPOSITS:
        raise ApiError("DEMO_DEPOSITS_DISABLED", "Demo deposits are turned off.", 403)
    customer = get_customer_or_404(telegram_id)
    amount = parse_amount(payload.amount)
    if amount is None or amount <= 0 or amount > 100_000:
        raise ApiError("INVALID_AMOUNT", "Amount must be between 0.01 and 100000.", 422)
    credit(customer, amount, note="Demo deposit (test funds)")
    return {"balance": money(get_balance(customer))}

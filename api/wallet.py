from decimal import Decimal
from typing import List, Optional

from django.conf import settings
from ninja import File, Form, Router, UploadedFile
from PIL import Image, UnidentifiedImageError

from draws.utils import parse_amount
from draws.utils import pick_language
from wallet.models import DepositRequest, PaymentSettings, Transaction
from wallet.services import credit, get_balance

from .customers import get_customer_or_404
from .errors import ApiError
from .schemas import (BalanceOut, DemoDepositIn, DepositOut, ErrorOut, PaymentInfoOut, TransactionOut,
                      UnauthorizedOut)
from .serializers import money

router = Router(tags=["Wallet"])
AUTH = {401: UnauthorizedOut}


MAX_RECEIPT_BYTES = 8 * 1024 * 1024
MAX_PENDING_DEPOSITS = 5


@router.get("/payment-info", response={200: PaymentInfoOut, **AUTH}, summary="The Telebirr account to send money to")
def payment_info(request, lang: Optional[str] = None):
    """Shown to the customer when they choose to deposit. Staff change the number in the admin, so always
    ask for it fresh instead of storing it. `telebirr_number` is empty if staff did not set one yet.

    Query: `lang` = `en` or `am`."""
    lang = pick_language(lang, request.headers.get("Accept-Language", ""))
    p = PaymentSettings.get()
    note = p.note_am if lang == "am" and p.note_am else p.note_en
    return {"telebirr_number": p.telebirr_number, "account_name": p.account_name, "note": note}


def _deposit(d: DepositRequest) -> dict:
    return {"id": d.id, "amount": money(d.amount), "status": d.status, "reject_reason": d.reject_reason,
            "created_at": d.created_at, "reviewed_at": d.reviewed_at}


@router.post("/{telegram_id}/deposits",
             response={201: DepositOut, 403: ErrorOut, 404: ErrorOut, 409: ErrorOut, 422: ErrorOut, **AUTH},
             summary="Send a deposit for approval (amount + receipt photo)")
def create_deposit(request, telegram_id: int, amount: Form[str], receipt: File[UploadedFile]):
    """`multipart/form-data` with `amount` (text, 0.01 to 100000) and `receipt` (the photo of the Telebirr receipt).

    The money is **not** in the wallet yet: staff compare the receipt with the amount and approve it. The customer
    gets a `deposit_approved` or `deposit_rejected` notification.

    Errors: `403 CUSTOMER_BLOCKED`, `404 CUSTOMER_NOT_FOUND`, `409 TOO_MANY_PENDING` (5 waiting already),
    `422 INVALID_AMOUNT`, `422 INVALID_RECEIPT` (not an image, or over 8 MB), `422 PAYMENT_NOT_CONFIGURED`."""
    customer = get_customer_or_404(telegram_id)
    if customer.is_blocked:
        raise ApiError("CUSTOMER_BLOCKED", "This account is blocked.", 403)
    value = parse_amount(amount)
    if value is None or value <= 0 or value > Decimal("100000"):
        raise ApiError("INVALID_AMOUNT", "Amount must be between 0.01 and 100000.", 422)
    if not PaymentSettings.get().telebirr_number:
        raise ApiError("PAYMENT_NOT_CONFIGURED", "No Telebirr number is set yet.", 422)
    if receipt.size > MAX_RECEIPT_BYTES:
        raise ApiError("INVALID_RECEIPT", "The photo is too large.", 422)
    try:
        Image.open(receipt).verify()
    except (UnidentifiedImageError, OSError, SyntaxError):
        raise ApiError("INVALID_RECEIPT", "The receipt must be an image.", 422)
    receipt.seek(0)
    if DepositRequest.objects.filter(customer=customer, status=DepositRequest.Status.PENDING).count() >= MAX_PENDING_DEPOSITS:
        raise ApiError("TOO_MANY_PENDING", "Too many deposits are waiting for approval.", 409)
    return 201, _deposit(DepositRequest.objects.create(customer=customer, amount=value, receipt=receipt))


@router.get("/{telegram_id}/deposits", response={200: List[DepositOut], 404: ErrorOut, **AUTH},
            summary="The customer's deposit requests, newest first")
def deposits(request, telegram_id: int, limit: int = 10):
    """Query: `limit` (1 to 50, default 10). Errors: `404 CUSTOMER_NOT_FOUND`."""
    rows = DepositRequest.objects.filter(customer=get_customer_or_404(telegram_id))[: max(1, min(limit, 50))]
    return [_deposit(d) for d in rows]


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

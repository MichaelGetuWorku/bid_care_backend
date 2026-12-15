from decimal import Decimal

from django.db import transaction as db
from django.db.models import Sum
from django.utils import timezone

from .models import DepositRequest, Transaction

CENT = Decimal("0.01")


def get_balance(customer) -> Decimal:
    """Balance = sum of all ledger entries."""
    total = Transaction.objects.filter(customer=customer).aggregate(total=Sum("amount"))["total"]
    return (total or Decimal("0")).quantize(CENT)


def credit(customer, amount: Decimal, kind: str = Transaction.Kind.DEPOSIT, note: str = "", created_by=None):
    """Add money to a customer (amount > 0). Used by deposits."""
    return Transaction.objects.create(customer=customer, kind=kind, amount=amount, note=note, created_by=created_by)


class DepositError(Exception):
    def __init__(self, code: str, message: str, status: int = 409, extra: dict | None = None):
        super().__init__(message)
        self.code, self.message, self.status, self.extra = code, message, status, extra or {}


def _tell_customer(req, kind: str, payload: dict):
    from draws.models import Notification  # local import: draws imports the wallet
    Notification.objects.create(customer=req.customer, kind=kind, payload=payload)


def approve_deposit(request_id: int, by=None, amount: Decimal | None = None) -> DepositRequest:
    """Add the money to the wallet (once) and tell the customer. `amount` overrides what they typed."""
    with db.atomic():
        req = DepositRequest.objects.select_for_update().select_related("customer").filter(pk=request_id).first()
        if req is None:
            raise DepositError("DEPOSIT_NOT_FOUND", "No such deposit.", 404)
        if req.status != DepositRequest.Status.PENDING:
            raise DepositError("DEPOSIT_ALREADY_REVIEWED", f"This deposit is already {req.status}.")
        final = (amount if amount is not None else req.amount).quantize(CENT)
        if final <= 0:
            raise DepositError("INVALID_AMOUNT", "The amount must be above zero.", 422)
        entry = credit(req.customer, final, note=f"Telebirr deposit #{req.pk}", created_by=by)
        req.amount, req.transaction, req.status = final, entry, DepositRequest.Status.APPROVED
        req.reviewed_by, req.reviewed_at = by, timezone.now()
        req.save()
        _tell_customer(req, "deposit_approved", {"amount": f"{final:.2f}", "balance": f"{get_balance(req.customer):.2f}"})
    return req


def reject_deposit(request_id: int, by=None, reason: str = "") -> DepositRequest:
    with db.atomic():
        req = DepositRequest.objects.select_for_update().select_related("customer").filter(pk=request_id).first()
        if req is None:
            raise DepositError("DEPOSIT_NOT_FOUND", "No such deposit.", 404)
        if req.status != DepositRequest.Status.PENDING:
            raise DepositError("DEPOSIT_ALREADY_REVIEWED", f"This deposit is already {req.status}.")
        req.status, req.reject_reason = DepositRequest.Status.REJECTED, reason.strip()[:255]
        req.reviewed_by, req.reviewed_at = by, timezone.now()
        req.save()
        _tell_customer(req, "deposit_rejected", {"amount": f"{req.amount:.2f}", "reason": req.reject_reason})
    return req

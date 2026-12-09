from decimal import Decimal

from django.db.models import Sum

from .models import Transaction

CENT = Decimal("0.01")


def get_balance(customer) -> Decimal:
    """Balance = sum of all ledger entries."""
    total = Transaction.objects.filter(customer=customer).aggregate(total=Sum("amount"))["total"]
    return (total or Decimal("0")).quantize(CENT)


def credit(customer, amount: Decimal, kind: str = Transaction.Kind.DEPOSIT, note: str = "", created_by=None):
    """Add money to a customer (amount > 0). Used by deposits."""
    return Transaction.objects.create(customer=customer, kind=kind, amount=amount, note=note, created_by=created_by)

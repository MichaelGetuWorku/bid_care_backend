from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from accounts.models import Customer


class Transaction(models.Model):
    """One line of the money ledger.

    A customer's balance is the SUM of their entries. Entries are never edited or
    deleted: a mistake is fixed by adding a correcting entry, so every change to a
    balance can be traced.
    """

    class Kind(models.TextChoices):
        DEPOSIT = "deposit", "Deposit"
        BID_FEE = "bid_fee", "Bid fee"
        ADJUSTMENT = "adjustment", "Manual adjustment"

    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="transactions")
    kind = models.CharField(max_length=20, choices=Kind.choices)
    amount = models.DecimalField(max_digits=14, decimal_places=2,
                                 help_text="Positive adds money, negative removes it (ETB)")
    note = models.CharField(max_length=255, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                   on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["customer", "created_at"])]
        constraints = [models.CheckConstraint(condition=~models.Q(amount=0), name="transaction_amount_not_zero")]

    def __str__(self) -> str:
        return f"{self.get_kind_display()} {self.amount:+.2f} · {self.customer}"

    def clean(self):
        if self.amount is None:
            return
        if self.amount == 0:
            raise ValidationError({"amount": "The amount cannot be zero."})
        if self.kind == self.Kind.DEPOSIT and self.amount < 0:
            raise ValidationError({"amount": "A deposit must be positive. Use 'Manual adjustment' to remove money."})
        if self.kind == self.Kind.BID_FEE and self.amount > 0:
            raise ValidationError({"amount": "A bid fee must be negative."})
        if self.amount < 0 and self.customer_id:
            from .services import get_balance  # local import: services imports this module
            if get_balance(self.customer) + self.amount < 0:
                raise ValidationError({"amount": "This would make the customer's balance negative."})

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise RuntimeError("Ledger entries cannot be changed. Add a correcting entry instead.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise RuntimeError("Ledger entries cannot be deleted. Add a correcting entry instead.")

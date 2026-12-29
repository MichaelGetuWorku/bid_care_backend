import re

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
        PURCHASE = "purchase", "Buy it for less purchase"
        PRIZE_PAYMENT = "prize_payment", "Prize payment"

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
        if self.kind in (self.Kind.BID_FEE, self.Kind.PURCHASE) and self.amount > 0:
            raise ValidationError({"amount": "A bid fee or a purchase must be negative."})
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


class PaymentSettings(models.Model):
    """Where customers send their money. One row only: staff edit it in the admin, the bot shows it."""

    telebirr_number = models.CharField("Telebirr account number", max_length=30, blank=True,
                                       help_text="Ethiopian mobile number with the country code, e.g. +251911000000. "
                                                 "Shown to customers in the bot when they deposit.")
    account_name = models.CharField("Account holder name", max_length=100, blank=True)
    note_en = models.CharField("Extra instruction (English)", max_length=300, blank=True,
                               help_text="Optional, shown under the number.")
    note_am = models.CharField("Extra instruction (አማርኛ)", max_length=300, blank=True,
                               help_text="Optional. Empty: English is shown.")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Payment settings"
        verbose_name_plural = "Payment settings"

    def __str__(self) -> str:
        return "Payment settings"

    def clean(self):
        """The Telebirr number must be an Ethiopian mobile number WITH the country code: +251 9XXXXXXXX."""
        if not self.telebirr_number:
            return
        digits = re.sub(r"[\s\-().]", "", self.telebirr_number)
        if not re.fullmatch(r"\+2519\d{8}", digits):
            raise ValidationError({"telebirr_number": "Enter a valid Ethiopian Telebirr number with the country "
                                                      "code, for example +251911000000 (+251 then 9 and 8 more digits)."})
        self.telebirr_number = digits  # saved without spaces

    def save(self, *args, **kwargs):
        self.pk = 1  # there is only ever one row
        super().save(*args, **kwargs)

    @classmethod
    def get(cls) -> "PaymentSettings":
        return cls.objects.get_or_create(pk=1)[0]


class DepositRequest(models.Model):
    """A customer says "I sent money to the Telebirr account" and attaches the receipt photo.

    Nothing reaches the wallet until staff approve it: approving adds one DEPOSIT ledger entry."""

    class Status(models.TextChoices):
        PENDING = "pending", "Waiting for approval"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"

    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="deposit_requests")
    amount = models.DecimalField("Amount (ETB)", max_digits=12, decimal_places=2,
                                 help_text="What the customer says they sent. Check it against the receipt; "
                                           "you can correct it before approving.")
    receipt = models.ImageField(upload_to="receipts/%Y/%m/")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    reject_reason = models.CharField(max_length=255, blank=True, help_text="Shown to the customer if rejected.")
    transaction = models.OneToOneField(Transaction, null=True, blank=True, on_delete=models.PROTECT,
                                       related_name="deposit_request", editable=False)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="+", editable=False)
    reviewed_at = models.DateTimeField(null=True, blank=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [models.CheckConstraint(condition=models.Q(amount__gt=0), name="deposit_request_amount_positive")]

    def __str__(self) -> str:
        return f"{self.customer} · {self.amount} ETB · {self.get_status_display()}"

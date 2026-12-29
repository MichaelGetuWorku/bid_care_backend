from datetime import timedelta
from decimal import Decimal

from django.conf import settings

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import models
from django.utils import timezone

from accounts.models import Customer
from wallet.models import Transaction

from .constants import BID_MAX, BID_MIN

from .images import optimize_image


class Item(models.Model):
    """A prize/product (e.g. a perfume). The same item can be used in many draws."""

    name_en = models.CharField("Name (English)", max_length=200)
    name_am = models.CharField("Name (አማርኛ)", max_length=200, blank=True,
                               help_text="Optional. If empty, the English name is shown.")
    description_en = models.TextField("Description (English)", blank=True)
    description_am = models.TextField("Description (አማርኛ)", blank=True,
                                      help_text="Optional. If empty, the English description is shown.")
    image = models.ImageField(upload_to="items/%Y/%m/", help_text="Product photo. It is resized automatically.")
    price = models.DecimalField("Regular price (ETB)", max_digits=12, decimal_places=2, null=True, blank=True,
                                help_text="What the item normally costs. Customers who do not win a draw can buy "
                                          "it at a discount of this price. Leave empty to turn 'Buy it for less' off.")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name_en"]

    def __str__(self) -> str:
        return self.name_en

    def name_for(self, lang: str) -> str:
        return self.name_am if lang == "am" and self.name_am else self.name_en

    def description_for(self, lang: str) -> str:
        return self.description_am if lang == "am" and self.description_am else self.description_en

    def save(self, *args, **kwargs):
        if self.image and not self.image._committed:  # a new upload: shrink it first
            data, name = optimize_image(self.image)
            self.image = ContentFile(data, name=name)
        super().save(*args, **kwargs)


class Draw(models.Model):
    """One bidding round for an item."""

    item = models.ForeignKey(Item, on_delete=models.PROTECT, related_name="draws")
    fee = models.DecimalField("Bid fee (ETB)", max_digits=10, decimal_places=2,
                              help_text="Charged once per bid. Non-refundable.")
    draw_date = models.DateTimeField("Draw date & time", help_text="Bidding closes at this time.")
    is_published = models.BooleanField(default=False, help_text="Untick to hide it from the bot (draft).")
    extensions = models.PositiveIntegerField(default=0, editable=False,
                                             help_text="How many times the draw was extended (no unique bid)")

    # Result: filled in automatically when the draw is settled (see settle_draws)
    winner = models.ForeignKey(Customer, null=True, blank=True, on_delete=models.SET_NULL, related_name="wins")
    winning_bid = models.DecimalField("Winning bid (ETB)", max_digits=12, decimal_places=2, null=True, blank=True)
    announced_at = models.DateTimeField("Announced at", null=True, blank=True)
    lock_notified_at = models.DateTimeField(null=True, blank=True, editable=False,
                                            help_text="When the 'bidding closed' list was sent to the bidders")

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-draw_date"]

    def __str__(self) -> str:
        return f"{self.item.name_en} · {timezone.localtime(self.draw_date):%Y-%m-%d %H:%M}"

    @property
    def bidding_closes_at(self):
        """New bids stop BID_CUTOFF_MINUTES before the draw time."""
        return self.draw_date - timedelta(minutes=settings.BID_CUTOFF_MINUTES)

    @property
    def bidding_open(self) -> bool:
        return self.announced_at is None and self.bidding_closes_at > timezone.now()

    @property
    def phase(self) -> str:
        """announced / open (people can bid) / closed (bids locked, waiting for the result) (used by the API)."""
        if self.announced_at:
            return "announced"
        return "open" if self.bidding_closes_at > timezone.now() else "closed"

    @property
    def status(self) -> str:
        if self.announced_at:
            return "Announced"
        if not self.is_published:
            return "Draft"
        if self.bidding_closes_at > timezone.now():
            return "Open"
        return "Closed (awaiting result)"

    def clean(self):
        errors = {}
        if self.fee is not None and self.fee < 0:
            errors["fee"] = "The fee cannot be negative."
        filled = [self.winner_id is not None, self.winning_bid is not None, self.announced_at is not None]
        if any(filled) and not all(filled):
            errors["announced_at"] = "Winner, winning bid and announcement time must be filled in together."
        if self.winning_bid is not None and not (BID_MIN <= self.winning_bid <= BID_MAX):
            errors["winning_bid"] = f"The winning bid must be between {BID_MIN} and {BID_MAX}."
        if errors:
            raise ValidationError(errors)


class Bid(models.Model):
    """A customer's sealed bid on a draw. A customer may place up to MAX_BIDS_PER_DRAW bids, each a different amount."""

    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="bids")
    draw = models.ForeignKey(Draw, on_delete=models.PROTECT, related_name="bids")
    amount = models.DecimalField("Bid amount (ETB)", max_digits=12, decimal_places=2)
    fee = models.DecimalField("Fee charged (ETB)", max_digits=10, decimal_places=2)
    fee_transaction = models.OneToOneField(Transaction, null=True, blank=True, on_delete=models.PROTECT,
                                           related_name="bid", help_text="Empty only for zero-fee draws")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["customer", "draw", "amount"], name="one_bid_per_amount_per_customer"),
            models.CheckConstraint(condition=models.Q(amount__gte=Decimal("0.01")), name="bid_amount_min_0_01"),
        ]
        indexes = [models.Index(fields=["draw", "amount"])]  # for finding the lowest unique bid

    def __str__(self) -> str:
        return f"{self.customer} → {self.draw}: {self.amount}"


class Order(models.Model):
    """What a winner owes: created when a draw is settled. The winner pays exactly their winning bid."""

    class Status(models.TextChoices):
        PENDING = "pending", "Awaiting payment"
        PAID = "paid", "Paid"
        CANCELLED = "cancelled", "Cancelled"

    draw = models.OneToOneField(Draw, on_delete=models.PROTECT, related_name="order")
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="orders")
    amount_due = models.DecimalField("Amount due (ETB)", max_digits=12, decimal_places=2)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)
    paid_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.customer} owes {self.amount_due} for {self.draw}"


class SecondChanceOffer(models.Model):
    """After a draw is settled, everyone who bid and did not win may buy the item at a discount.

    Created by settlement for each losing bidder (only when the item has a regular price). The price is
    frozen at that moment. Buying takes the price from the wallet (one PURCHASE ledger entry)."""

    class Status(models.TextChoices):
        OPEN = "open", "Available"
        PURCHASED = "purchased", "Bought - to deliver"
        DELIVERED = "delivered", "Delivered"

    draw = models.ForeignKey(Draw, on_delete=models.PROTECT, related_name="offers")
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="offers")
    list_price = models.DecimalField("Regular price (ETB)", max_digits=12, decimal_places=2)
    discount_percent = models.PositiveSmallIntegerField(default=10)
    price = models.DecimalField("Offer price (ETB)", max_digits=12, decimal_places=2)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OPEN)
    expires_at = models.DateTimeField()
    purchase_transaction = models.OneToOneField(Transaction, null=True, blank=True, on_delete=models.PROTECT,
                                                related_name="offer", editable=False)
    purchased_at = models.DateTimeField(null=True, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name, verbose_name_plural = "Buy it for less offer", "Buy it for less"
        ordering = ["-created_at", "-id"]
        constraints = [models.UniqueConstraint(fields=["draw", "customer"], name="one_offer_per_customer_per_draw")]

    def __str__(self) -> str:
        return f"{self.customer} can buy {self.draw.item.name_en} for {self.price}"

    @property
    def is_expired(self) -> bool:
        return self.status == self.Status.OPEN and self.expires_at <= timezone.now()

    @property
    def state(self) -> str:
        """open, expired, purchased or delivered."""
        return "expired" if self.is_expired else self.status


class Delivery(models.Model):
    """Getting a paid-for item to the customer: a won prize (order) or a "Buy it for less" purchase (offer)."""

    class Status(models.TextChoices):
        AWAITING_ADDRESS = "awaiting_address", "Waiting for the address"
        PREPARING = "preparing", "Preparing"
        OUT = "out_for_delivery", "Out for delivery"
        DELIVERED = "delivered", "Delivered"

    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="deliveries")
    order = models.OneToOneField(Order, null=True, blank=True, on_delete=models.PROTECT, related_name="delivery")
    offer = models.OneToOneField(SecondChanceOffer, null=True, blank=True, on_delete=models.PROTECT,
                                 related_name="delivery")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.AWAITING_ADDRESS)
    latitude = models.FloatField(null=True, blank=True)
    longitude = models.FloatField(null=True, blank=True)
    map_link = models.CharField("Map link", max_length=500, blank=True)
    address_text = models.TextField("Place described by the customer", blank=True)
    instructions = models.TextField("Extra instructions", blank=True)
    photo = models.ImageField("Attached photo", upload_to="delivery/%Y/%m/", blank=True)
    courier_note = models.CharField("Message to the customer", max_length=300, blank=True,
                                    help_text="Shown to the customer, e.g. the courier's name and phone or the "
                                              "expected time. Fill it in BEFORE sending the item out.")
    created_at = models.DateTimeField("Paid at", auto_now_add=True)
    address_at = models.DateTimeField("Address received", null=True, blank=True)
    out_at = models.DateTimeField("Sent out", null=True, blank=True)
    delivered_at = models.DateTimeField("Delivered at", null=True, blank=True)

    class Meta:
        verbose_name_plural = "Deliveries"
        ordering = ["-created_at", "-id"]
        constraints = [models.CheckConstraint(
            condition=models.Q(order__isnull=False, offer__isnull=True) | models.Q(order__isnull=True, offer__isnull=False),
            name="delivery_has_one_source")]

    def __str__(self) -> str:
        return f"{self.item.name_en} → {self.customer}"

    @property
    def draw(self):
        return self.order.draw if self.order_id else self.offer.draw

    @property
    def item(self):
        return self.draw.item

    @property
    def source(self) -> str:
        return "order" if self.order_id else "offer"

    @property
    def amount(self):
        return self.order.amount_due if self.order_id else self.offer.price

    @property
    def maps_url(self) -> str:
        """A Google Maps link for the shared location, else the link the customer sent."""
        if self.latitude is not None and self.longitude is not None:
            return f"https://www.google.com/maps?q={self.latitude:.6f},{self.longitude:.6f}"
        return self.map_link


class Notification(models.Model):
    """A message waiting to be sent to a customer through the bot (an outbox).

    The bot fetches pending notifications, sends them and reports back, so a message is
    never lost if the bot is offline: it simply stays pending until it is delivered."""

    class Kind(models.TextChoices):
        WON = "won", "You won"
        LOST = "lost", "Result announced (not won)"
        EXTENDED = "extended", "Draw extended"
        ANNOUNCEMENT = "announcement", "Announcement (message from staff)"
        BIDS_CLOSED = "bids_closed", "Bidding closed (list of bidders)"
        DEPOSIT_APPROVED = "deposit_approved", "Deposit approved"
        DEPOSIT_REJECTED = "deposit_rejected", "Deposit rejected"
        DELIVERY_OUT = "delivery_out", "Out for delivery"
        DELIVERY_DONE = "delivery_done", "Delivered"

    MAX_ATTEMPTS = 5

    customer = models.ForeignKey(Customer, on_delete=models.CASCADE, related_name="notifications")
    draw = models.ForeignKey(Draw, null=True, blank=True, on_delete=models.CASCADE, related_name="notifications",
                             help_text="Empty for announcements")
    announcement = models.ForeignKey("Announcement", null=True, blank=True, on_delete=models.SET_NULL,
                                     related_name="notifications")
    kind = models.CharField(max_length=20, choices=Kind.choices)
    payload = models.JSONField(default=dict, help_text="Values used to write the message")
    created_at = models.DateTimeField(auto_now_add=True)
    claimed_at = models.DateTimeField(null=True, blank=True, help_text="When the bot last picked it up")
    delivered_at = models.DateTimeField(null=True, blank=True)
    failed_at = models.DateTimeField(null=True, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    last_error = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["id"]
        indexes = [models.Index(fields=["delivered_at", "failed_at"])]

    def __str__(self) -> str:
        return f"{self.get_kind_display()} → {self.customer} ({self.status})"

    @property
    def status(self) -> str:
        if self.delivered_at:
            return "delivered"
        return "failed" if self.failed_at else "pending"


class Announcement(models.Model):
    """A message from staff to ALL customers or to selected ones, with an optional photo and button.

    Sending it (admin action) copies it into one Notification per customer, so the bot delivers it
    through the same outbox as the draw results. After sending, the announcement is frozen."""

    class Audience(models.TextChoices):
        ALL = "all", "All customers"
        SELECTED = "selected", "Selected customers only"

    class Button(models.TextChoices):
        NONE = "none", "No button"
        URL = "url", "Open a web link"
        DRAWS = "open_draws", "Open the open draws (New Bids)"
        BIDS = "open_bids", "Open the customer's bids"
        WALLET = "open_wallet", "Open the wallet"
        ORDERS = "open_orders", "Open the customer's orders"

    # Telegram allows 1024 characters in a photo caption
    TEXT_MAX = 1000

    title_en = models.CharField("Title (English)", max_length=100, blank=True, help_text="Optional bold first line.")
    title_am = models.CharField("Title (አማርኛ)", max_length=100, blank=True, help_text="Optional. Empty: English is used.")
    text_en = models.TextField("Message (English)", max_length=TEXT_MAX)
    text_am = models.TextField("Message (አማርኛ)", max_length=TEXT_MAX, blank=True,
                               help_text="Optional. Empty: the English message is sent to Amharic customers too.")
    image = models.ImageField(upload_to="announcements/%Y/%m/", blank=True,
                              help_text="Optional photo. It is resized automatically.")

    button = models.CharField(max_length=15, choices=Button.choices, default=Button.NONE)
    button_label_en = models.CharField("Button text (English)", max_length=40, blank=True)
    button_label_am = models.CharField("Button text (አማርኛ)", max_length=40, blank=True,
                                       help_text="Optional. Empty: English is used.")
    button_url = models.URLField("Web link", blank=True, help_text="Only for 'Open a web link'. Must start with https://")

    audience = models.CharField(max_length=10, choices=Audience.choices, default=Audience.ALL)
    recipients = models.ManyToManyField(Customer, blank=True, related_name="announcements",
                                        help_text="Only used when the audience is 'Selected customers only'.")

    created_by = models.ForeignKey("auth.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    recipient_count = models.PositiveIntegerField(default=0, editable=False)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.title_en or self.text_en[:40]} ({'sent' if self.sent_at else 'draft'})"

    @property
    def is_sent(self) -> bool:
        return self.sent_at is not None

    def clean(self):
        errors = {}
        if self.button == self.Button.NONE:
            pass
        else:
            if not self.button_label_en:
                errors["button_label_en"] = "Write the button text."
            if self.button == self.Button.URL:
                if not self.button_url.lower().startswith("https://"):
                    errors["button_url"] = "A web link starting with https:// is required for this button."
            elif self.button_url:
                errors["button_url"] = "Leave empty: this button does not open a web link."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.image and not self.image._committed:
            data, name = optimize_image(self.image)
            self.image = ContentFile(data, name=name)
        super().save(*args, **kwargs)

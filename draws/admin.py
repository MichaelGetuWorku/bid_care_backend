from django.contrib import admin
from django.db.models import Count
from django.http import HttpResponseRedirect
from django.urls import reverse
from django.utils.html import format_html

from .delivery import ensure_delivery, mark_delivered as deliver, send_out
from .announcements import AnnouncementError, send_announcement
from django.utils import timezone

from .offers import open_missing_offers
from .models import Announcement, Bid, Delivery, Draw, Item, Notification, Order, SecondChanceOffer
from .settlement import settle_draw


@admin.register(Item)
class ItemAdmin(admin.ModelAdmin):
    list_display = ("photo", "name_en", "name_am", "price", "has_amharic", "created_at")
    list_display_links = ("photo", "name_en")
    search_fields = ("name_en", "name_am")
    readonly_fields = ("preview", "created_at", "updated_at")
    fieldsets = (
        ("English", {"fields": ("name_en", "description_en")}),
        ("አማርኛ (Amharic)", {"fields": ("name_am", "description_am")}),
        ("Photo", {"fields": ("image", "preview")}),
        ("Buy it for less", {"fields": ("price",), "description":
            "Regular price. After a draw, customers who bid and did not win can buy this item at a discount "
            "(10% by default) of this price, for one week. Leave empty to offer nothing."}),
    )

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        n = open_missing_offers(obj)
        if n:
            self.message_user(request, f'"Buy it for less" is now open for {n} bidder(s) who did not win.')

    @admin.display(description="Photo")
    def photo(self, obj):
        if not obj.image:
            return "—"
        return format_html('<img src="{}" style="height:48px;border-radius:6px">', obj.image.url)

    @admin.display(description="Current photo")
    def preview(self, obj):
        if not obj.image:
            return "—"
        return format_html('<img src="{}" style="max-height:220px;border-radius:8px">', obj.image.url)

    @admin.display(boolean=True, description="Amharic")
    def has_amharic(self, obj):
        return bool(obj.name_am)


@admin.register(Draw)
class DrawAdmin(admin.ModelAdmin):
    list_display = ("item", "draw_date", "fee", "status_label", "bid_count", "extensions", "winner", "is_published")
    list_editable = ("is_published",)
    list_filter = ("is_published", "draw_date")
    search_fields = ("item__name_en", "item__name_am")
    autocomplete_fields = ("item",)
    date_hierarchy = "draw_date"
    readonly_fields = ("winner", "winning_bid", "announced_at", "extensions", "created_at", "updated_at")
    actions = ["publish_selected", "unpublish_selected", "settle_now"]
    fieldsets = (
        (None, {"fields": ("item", "fee", "draw_date", "is_published")}),
        ("Result (set automatically when the draw is settled)", {
            "fields": ("winner", "winning_bid", "announced_at", "extensions"),
            "description": "The bid range is fixed for every draw: 0.01 – 100 ETB.",
        }),
        ("Info", {"classes": ("collapse",), "fields": ("created_at", "updated_at")}),
    )

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(n_bids=Count("bids"))

    @admin.display(description="Bids", ordering="n_bids")
    def bid_count(self, obj):
        return obj.n_bids

    @admin.display(description="Status")
    def status_label(self, obj):
        return obj.status

    @admin.action(description="Publish selected draws (visible in the bot)")
    def publish_selected(self, request, queryset):
        self.message_user(request, f"{queryset.update(is_published=True)} draw(s) published.")

    @admin.action(description="Unpublish selected draws (hide from the bot)")
    def unpublish_selected(self, request, queryset):
        self.message_user(request, f"{queryset.update(is_published=False)} draw(s) unpublished.")

    @admin.action(description="Settle selected draws now (only those whose time has passed)")
    def settle_now(self, request, queryset):
        won = extended = skipped = 0
        for draw_id in queryset.values_list("id", flat=True):
            outcome = settle_draw(draw_id).outcome
            won, extended, skipped = won + (outcome == "won"), extended + (outcome == "extended"), skipped + (outcome == "skipped")
        self.message_user(request, f"{won} settled with a winner, {extended} extended, {skipped} skipped (not due yet or already done).")


@admin.register(Bid)
class BidAdmin(admin.ModelAdmin):
    """Sealed bids. Read-only: visible to staff only, never to other customers."""

    list_display = ("draw", "customer", "amount", "fee", "created_at")
    list_filter = ("draw", "created_at")
    search_fields = ("customer__name", "customer__phone", "draw__item__name_en")
    date_hierarchy = "created_at"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    """What winners owe. Staff can mark an order paid or cancelled; nothing else is editable."""

    list_display = ("draw", "customer", "amount_due", "status", "created_at", "paid_at")
    list_filter = ("status", "created_at")
    search_fields = ("customer__name", "customer__phone", "draw__item__name_en")
    readonly_fields = ("draw", "customer", "amount_due", "created_at", "paid_at")

    def save_model(self, request, obj, form, change):
        if obj.status == Order.Status.PAID and not obj.paid_at:  # paid outside the bot, marked by staff
            obj.paid_at = timezone.now()
        super().save_model(request, obj, form, change)
        if obj.status == Order.Status.PAID:
            ensure_delivery(order=obj)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    """The outbox: use it to see whether winners were told."""

    list_display = ("created_at", "customer", "kind", "draw", "announcement", "status_label", "attempts", "last_error")
    list_filter = ("kind", "created_at")
    search_fields = ("customer__name", "customer__phone", "draw__item__name_en")

    @admin.display(description="Status")
    def status_label(self, obj):
        return obj.status

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Announcement)
class AnnouncementAdmin(admin.ModelAdmin):
    """Messages to all customers or to selected ones. Save as a draft, check it, then use the action
    **Send selected announcements now**. A sent announcement can no longer be changed."""

    list_display = ("created_at", "headline", "audience", "has_image", "button", "state", "recipient_count")
    list_filter = ("audience", "created_at")
    search_fields = ("title_en", "text_en", "title_am", "text_am")
    autocomplete_fields = ("recipients",)
    actions = ["send_now"]
    fieldsets = (
        ("English", {"fields": ("title_en", "text_en")}),
        ("አማርኛ (Amharic)", {"fields": ("title_am", "text_am")}),
        ("Photo", {"fields": ("image", "preview")}),
        ("Button (optional)", {"fields": ("button", "button_label_en", "button_label_am", "button_url")}),
        ("Who gets it", {"fields": ("audience", "recipients")}),
        ("Status", {"fields": ("sent_at", "recipient_count", "created_by", "created_at")}),
    )

    def get_readonly_fields(self, request, obj=None):
        base = ("preview", "sent_at", "recipient_count", "created_by", "created_at")
        if obj is not None and obj.is_sent:  # frozen: what was sent stays visible and unchanged
            return base + ("title_en", "text_en", "title_am", "text_am", "image", "button", "button_label_en",
                           "button_label_am", "button_url", "audience", "recipients")
        return base

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)

    def has_delete_permission(self, request, obj=None):
        return obj is None or not obj.is_sent  # keep the record of what was sent

    def _send_if_asked(self, request, obj):
        """The "Save and SEND now" button on the edit page: the announcement is already saved, now send it."""
        if "_send" not in request.POST:
            return False
        try:
            people = send_announcement(obj.pk)
            self.message_user(request, f"Sent: queued for {people} customer(s). The bot delivers it within seconds; "
                                       "follow progress under Notifications.")
        except AnnouncementError as e:
            self.message_user(request, f"Saved as a draft, NOT sent: {e}", level="error")
        return True

    def response_add(self, request, obj, post_url_continue=None):
        if self._send_if_asked(request, obj):
            return HttpResponseRedirect(reverse("admin:draws_announcement_changelist"))
        return super().response_add(request, obj, post_url_continue)

    def response_change(self, request, obj):
        if self._send_if_asked(request, obj):
            return HttpResponseRedirect(reverse("admin:draws_announcement_changelist"))
        return super().response_change(request, obj)

    @admin.display(description="Message")
    def headline(self, obj):
        return obj.title_en or obj.text_en[:60]

    @admin.display(boolean=True, description="Photo")
    def has_image(self, obj):
        return bool(obj.image)

    @admin.display(description="State")
    def state(self, obj):
        return f"Sent {obj.sent_at:%Y-%m-%d %H:%M}" if obj.is_sent else "Draft"

    @admin.display(description="Current photo")
    def preview(self, obj):
        if not obj or not obj.image:
            return "—"
        return format_html('<img src="{}" style="max-height:220px;border-radius:8px">', obj.image.url)

    @admin.action(description="Send selected announcements now (cannot be undone)")
    def send_now(self, request, queryset):
        sent = people = 0
        for a in queryset:
            try:
                people += send_announcement(a.pk)
                sent += 1
            except AnnouncementError as e:
                self.message_user(request, f"“{a}”: {e}", level="warning")
        if sent:
            self.message_user(request, f"{sent} announcement(s) queued for {people} customer(s). "
                                       "The bot delivers them within seconds; follow progress under Notifications.")


@admin.register(SecondChanceOffer)
class SecondChanceOfferAdmin(admin.ModelAdmin):
    """Discounted offers to people who did not win. When one is bought, deliver the item and mark it delivered."""

    list_display = ("created_at", "customer", "draw", "list_price", "price", "state_label", "expires_at", "purchased_at")
    list_filter = ("status", "created_at")
    search_fields = ("customer__name", "customer__phone", "draw__item__name_en")
    actions = ["mark_delivered"]
    date_hierarchy = "created_at"

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("customer", "draw__item")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False  # view-only; use the action to mark delivery

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.display(description="State")
    def state_label(self, obj):
        return obj.state.capitalize()

    @admin.action(description="Mark selected bought offers as delivered")
    def mark_delivered(self, request, queryset):
        bought = queryset.filter(status=SecondChanceOffer.Status.PURCHASED)
        n = sum(deliver(ensure_delivery(offer=o).id) for o in bought)
        self.message_user(request, f"{n} offer(s) marked as delivered.")


@admin.register(Delivery)
class DeliveryAdmin(admin.ModelAdmin):
    """What to deliver and where. 1) Wait for the address. 2) Write a message for the customer if useful, save.
    3) Select it and "Send out for delivery". 4) "Mark delivered". The customer is told at steps 3 and 4."""

    list_display = ("created_at", "item_name", "customer", "phone", "status", "place", "map", "out_at", "delivered_at")
    list_filter = ("status", "created_at")
    search_fields = ("customer__name", "customer__phone", "address_text")
    actions = ["send_out_selected", "mark_delivered_selected"]
    fields = ("customer", "phone", "item_name", "paid", "status", "map", "address_text", "instructions", "photo_preview",
              "courier_note", "created_at", "address_at", "out_at", "delivered_at")
    readonly_fields = tuple(f for f in fields if f != "courier_note")

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("customer", "order__draw__item", "offer__draw__item")

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.display(description="Item")
    def item_name(self, obj):
        kind = "prize" if obj.source == "order" else "buy it for less"
        return f"{obj.item.name_en} ({kind})"

    @admin.display(description="Phone")
    def phone(self, obj):
        return obj.customer.phone

    @admin.display(description="Amount paid")
    def paid(self, obj):
        return f"{obj.amount:.2f} ETB"

    @admin.display(description="Place")
    def place(self, obj):
        return obj.address_text[:60] or "—"

    @admin.display(description="Map")
    def map(self, obj):
        url = obj.maps_url
        if not url.startswith(("https://", "http://")):
            return "—"
        return format_html('<a href="{}" target="_blank" rel="noopener noreferrer">Open map</a>', url)

    @admin.display(description="Attached photo")
    def photo_preview(self, obj):
        if not obj.photo:
            return "—"
        return format_html('<a href="{0}" target="_blank"><img src="{0}" style="max-height:220px;border-radius:8px"></a>', obj.photo.url)

    @admin.action(description="Send out for delivery (tells the customer)")
    def send_out_selected(self, request, queryset):
        n = sum(send_out(d.id) for d in queryset)
        skipped = queryset.count() - n
        self.message_user(request, f"{n} sent out." + (f" {skipped} skipped: no address yet, or already sent." if skipped else ""))

    @admin.action(description="Mark delivered (tells the customer)")
    def mark_delivered_selected(self, request, queryset):
        self.message_user(request, f"{sum(deliver(d.id) for d in queryset)} marked delivered.")

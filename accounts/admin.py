from django.contrib import admin
from django.db.models import Sum

from .models import AppWaitlistEntry, Customer

admin.site.site_header = "addisbeauty Admin"
admin.site.site_title = "addisbeauty Admin"
admin.site.index_title = "Dashboard"


@admin.register(Customer)
class CustomerAdmin(admin.ModelAdmin):
    list_display = ("name", "phone", "telegram_id", "username", "language", "balance", "is_blocked", "created_at")
    list_filter = ("language", "is_blocked", "created_at")
    list_editable = ("is_blocked",)
    search_fields = ("name", "phone", "username", "telegram_id")
    readonly_fields = ("telegram_id", "created_at", "updated_at")
    date_hierarchy = "created_at"
    actions = ["block_selected", "unblock_selected"]

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(balance_sum=Sum("transactions__amount"))

    @admin.display(description="Balance (ETB)", ordering="balance_sum")
    def balance(self, obj):
        return f"{(obj.balance_sum or 0):.2f}"

    @admin.action(description="Block selected customers")
    def block_selected(self, request, queryset):
        count = queryset.update(is_blocked=True)
        self.message_user(request, f"{count} customer(s) blocked.")

    @admin.action(description="Unblock selected customers")
    def unblock_selected(self, request, queryset):
        count = queryset.update(is_blocked=False)
        self.message_user(request, f"{count} customer(s) unblocked.")


@admin.register(AppWaitlistEntry)
class AppWaitlistEntryAdmin(admin.ModelAdmin):
    """People waiting for the mobile app. Read-only: they sign up on the website."""

    list_display = ("email", "platform", "language", "created_at")
    list_filter = ("platform", "language", "created_at")
    search_fields = ("email",)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

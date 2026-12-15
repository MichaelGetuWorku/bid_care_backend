from django.contrib import admin
from django.http import HttpResponseRedirect
from django.urls import reverse
from django.utils.html import format_html

from .models import DepositRequest, PaymentSettings, Transaction
from .services import DepositError, approve_deposit, reject_deposit


@admin.register(Transaction)
class TransactionAdmin(admin.ModelAdmin):
    """Read-only ledger. Staff can ADD a manual deposit or adjustment; nothing can be edited or deleted."""

    list_display = ("created_at", "customer", "kind", "amount", "note", "created_by")
    list_filter = ("kind", "created_at")
    search_fields = ("customer__name", "customer__phone", "note")
    autocomplete_fields = ("customer",)
    date_hierarchy = "created_at"
    fields = ("customer", "kind", "amount", "note", "created_by", "created_at")
    readonly_fields = ("created_by", "created_at")

    def has_change_permission(self, request, obj=None):
        return False  # existing entries are view-only

    def has_delete_permission(self, request, obj=None):
        return False

    def formfield_for_choice_field(self, db_field, request, **kwargs):
        if db_field.name == "kind":  # bid fees are created by the system only
            kwargs["choices"] = [(Transaction.Kind.DEPOSIT.value, "Deposit"),
                                 (Transaction.Kind.ADJUSTMENT.value, "Manual adjustment")]
        return super().formfield_for_choice_field(db_field, request, **kwargs)

    def save_model(self, request, obj, form, change):
        obj.created_by = request.user
        super().save_model(request, obj, form, change)


@admin.register(PaymentSettings)
class PaymentSettingsAdmin(admin.ModelAdmin):
    """The Telebirr number customers see in the bot. Change it here any time; the bot shows the new one at once."""

    fields = ("telebirr_number", "account_name", "note_en", "note_am", "updated_at")
    readonly_fields = ("updated_at",)

    def has_add_permission(self, request):
        return not PaymentSettings.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False

    def changelist_view(self, request, extra_context=None):
        obj = PaymentSettings.get()  # one row only: go straight to it
        return HttpResponseRedirect(reverse("admin:wallet_paymentsettings_change", args=[obj.pk]))


@admin.register(DepositRequest)
class DepositRequestAdmin(admin.ModelAdmin):
    """Receipts waiting for approval. Check the photo against the amount, then Approve or Reject."""

    list_display = ("created_at", "customer", "amount", "status", "receipt_thumb", "reviewed_by")
    list_filter = ("status", "created_at")
    search_fields = ("customer__name", "customer__phone")
    actions = ["approve_selected", "reject_selected"]
    fields = ("customer", "amount", "receipt_big", "status", "reject_reason", "transaction", "reviewed_by",
              "reviewed_at", "created_at")
    change_form_template = "admin/wallet/depositrequest/change_form.html"

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("customer", "reviewed_by")

    def get_readonly_fields(self, request, obj=None):
        base = ("customer", "receipt_big", "status", "transaction", "reviewed_by", "reviewed_at", "created_at")
        if obj is not None and obj.status != DepositRequest.Status.PENDING:
            return base + ("amount", "reject_reason")  # decided: frozen
        return base

    def has_add_permission(self, request):
        return False  # requests come from the bot

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.display(description="Receipt")
    def receipt_thumb(self, obj):
        return format_html('<a href="{0}" target="_blank"><img src="{0}" style="height:48px;border-radius:6px"></a>',
                           obj.receipt.url) if obj.receipt else "—"

    @admin.display(description="Receipt (click to open full size)")
    def receipt_big(self, obj):
        return format_html('<a href="{0}" target="_blank"><img src="{0}" style="max-height:520px;border-radius:8px"></a>',
                           obj.receipt.url) if obj and obj.receipt else "—"

    def response_change(self, request, obj):
        """The Approve / Reject buttons on the edit page. The amount typed in the form is used when approving."""
        if "_approve" in request.POST or "_reject" in request.POST:
            try:
                if "_approve" in request.POST:
                    approve_deposit(obj.pk, request.user, obj.amount)
                    self.message_user(request, f"Approved: {obj.amount} ETB added to {obj.customer}'s wallet.")
                else:
                    reject_deposit(obj.pk, request.user, obj.reject_reason)
                    self.message_user(request, "Rejected. The customer was told.")
            except DepositError as e:
                self.message_user(request, str(e), level="error")
            return HttpResponseRedirect(reverse("admin:wallet_depositrequest_changelist"))
        return super().response_change(request, obj)

    @admin.action(description="Approve selected deposits (adds the money to the wallets)")
    def approve_selected(self, request, queryset):
        done = 0
        for d in queryset:
            try:
                approve_deposit(d.pk, request.user)
                done += 1
            except DepositError as e:
                self.message_user(request, f"{d}: {e}", level="warning")
        if done:
            self.message_user(request, f"{done} deposit(s) approved.")

    @admin.action(description="Reject selected deposits")
    def reject_selected(self, request, queryset):
        done = 0
        for d in queryset:
            try:
                reject_deposit(d.pk, request.user, "The receipt could not be verified.")
                done += 1
            except DepositError as e:
                self.message_user(request, f"{d}: {e}", level="warning")
        if done:
            self.message_user(request, f"{done} deposit(s) rejected.")

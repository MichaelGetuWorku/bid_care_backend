from django.contrib import admin

from .models import Transaction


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

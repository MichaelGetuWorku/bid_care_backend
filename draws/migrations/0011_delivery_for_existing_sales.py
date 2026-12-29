from django.db import migrations


def create(apps, schema_editor):
    """Give everything already paid for a delivery, so it shows up for staff and the customer."""
    Delivery = apps.get_model("draws", "Delivery")
    for order in apps.get_model("draws", "Order").objects.filter(status="paid"):
        Delivery.objects.get_or_create(order=order, defaults={"customer_id": order.customer_id})
    for offer in apps.get_model("draws", "SecondChanceOffer").objects.filter(status__in=["purchased", "delivered"]):
        Delivery.objects.get_or_create(offer=offer, defaults={
            "customer_id": offer.customer_id, "delivered_at": offer.delivered_at,
            "status": "delivered" if offer.status == "delivered" else "awaiting_address"})


class Migration(migrations.Migration):
    dependencies = [("draws", "0010_alter_notification_kind_delivery")]
    operations = [migrations.RunPython(create, migrations.RunPython.noop)]

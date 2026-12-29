"""Paying for a prize and getting it to the customer.

A Delivery is created when something is paid for: the winner pays their winning bid ("order"), or someone buys
with "Buy it for less" ("offer"). The customer then gives the address in the bot; staff send it out and mark it
delivered in the admin. The customer is told at each of those two steps."""
from django.db import transaction
from django.utils import timezone

from accounts.models import Customer
from wallet.models import Transaction
from wallet.services import get_balance

from .models import Delivery, Notification, Order, SecondChanceOffer
from .services import BidError

EDITABLE = (Delivery.Status.AWAITING_ADDRESS, Delivery.Status.PREPARING)  # the address can still change


def ensure_delivery(*, order: Order | None = None, offer: SecondChanceOffer | None = None) -> Delivery:
    """The delivery of a paid order or a bought offer, creating it the first time."""
    source = order or offer
    lookup = {"order": order} if order else {"offer": offer}
    return Delivery.objects.get_or_create(**lookup, defaults={"customer": source.customer})[0]


def _customer(telegram_id: int) -> Customer:
    customer = Customer.objects.select_for_update().filter(telegram_id=telegram_id).first()
    if not customer:
        raise BidError("CUSTOMER_NOT_FOUND", "No customer with this Telegram id.", 404)
    if customer.is_blocked:
        raise BidError("CUSTOMER_BLOCKED", "This account is blocked.", 403)
    return customer


@transaction.atomic
def pay_order(*, telegram_id: int, order_id: int):
    """The winner pays from the wallet. Returns (order, delivery, new_balance)."""
    customer = _customer(telegram_id)
    order = (Order.objects.select_for_update(of=("self",)).select_related("draw__item")
             .filter(pk=order_id, customer=customer).first())
    if not order:
        raise BidError("ORDER_NOT_FOUND", "No such order for this customer.", 404)
    if order.status == Order.Status.PAID:
        raise BidError("ORDER_ALREADY_PAID", "This order is already paid.", 409)
    if order.status == Order.Status.CANCELLED:
        raise BidError("ORDER_CANCELLED", "This order was cancelled.", 409)
    balance = get_balance(customer)
    if balance < order.amount_due:
        raise BidError("INSUFFICIENT_FUNDS", "The balance is lower than the amount due.", 402,
                       {"balance": f"{balance:.2f}", "required": f"{order.amount_due:.2f}"})
    Transaction.objects.create(customer=customer, kind=Transaction.Kind.PRIZE_PAYMENT, amount=-order.amount_due,
                               note=f"Prize · {order.draw.item.name_en} (draw #{order.draw_id})")
    order.status, order.paid_at = Order.Status.PAID, timezone.now()
    order.save(update_fields=["status", "paid_at"])
    return order, ensure_delivery(order=order), balance - order.amount_due


@transaction.atomic
def set_address(*, telegram_id: int, delivery_id: int, latitude=None, longitude=None, map_link: str = "",
                address_text: str = "", instructions: str = "", photo=None) -> Delivery:
    """Save (or replace) where and how to deliver. Needs a location, a map link or a description."""
    customer = _customer(telegram_id)
    delivery = Delivery.objects.select_for_update().filter(pk=delivery_id, customer=customer).first()
    if not delivery:
        raise BidError("DELIVERY_NOT_FOUND", "No such delivery for this customer.", 404)
    if delivery.status not in EDITABLE:
        raise BidError("DELIVERY_LOCKED", "The item is already on its way; the address can't be changed.", 409)
    address_text, map_link = address_text.strip(), map_link.strip()
    has_point = latitude is not None and longitude is not None
    if has_point and not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        raise BidError("INVALID_LOCATION", "That is not a valid location.", 422)
    if not (has_point or map_link or address_text):
        raise BidError("ADDRESS_REQUIRED", "Share a location or describe the place.", 422)
    delivery.latitude, delivery.longitude = (latitude, longitude) if has_point else (None, None)
    delivery.map_link, delivery.address_text = map_link[:500], address_text[:1000]
    delivery.instructions = instructions.strip()[:1000]
    if photo is not None:
        delivery.photo = photo
    else:
        delivery.photo = ""
    delivery.status, delivery.address_at = Delivery.Status.PREPARING, timezone.now()
    delivery.save()
    return delivery


def _tell(delivery: Delivery, kind: str) -> None:
    item = delivery.item
    Notification.objects.create(customer=delivery.customer, draw=delivery.draw, kind=kind,
                                payload={"title_en": item.name_en, "title_am": item.name_for("am"),
                                         "delivery_id": delivery.id, "courier_note": delivery.courier_note})


@transaction.atomic
def send_out(delivery_id: int) -> bool:
    """Staff: the item left. False (nothing changes) unless an address is in and it has not left yet."""
    delivery = Delivery.objects.select_for_update().get(pk=delivery_id)
    if delivery.status != Delivery.Status.PREPARING:
        return False
    delivery.status, delivery.out_at = Delivery.Status.OUT, timezone.now()
    delivery.save(update_fields=["status", "out_at"])
    _tell(delivery, Notification.Kind.DELIVERY_OUT)
    return True


@transaction.atomic
def mark_delivered(delivery_id: int) -> bool:
    """Staff: the customer has the item (also allowed for a pickup that never went "out")."""
    delivery = Delivery.objects.select_for_update().get(pk=delivery_id)
    if delivery.status == Delivery.Status.DELIVERED:
        return False
    delivery.status, delivery.delivered_at = Delivery.Status.DELIVERED, timezone.now()
    delivery.save(update_fields=["status", "delivered_at"])
    if delivery.offer_id:
        SecondChanceOffer.objects.filter(pk=delivery.offer_id).update(
            status=SecondChanceOffer.Status.DELIVERED, delivered_at=delivery.delivered_at)
    _tell(delivery, Notification.Kind.DELIVERY_DONE)
    return True

import io
import tempfile
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from PIL import Image

from accounts.models import Customer
from accounts.telegram_login import make_token
from draws.delivery import mark_delivered, send_out
from draws.models import Bid, Delivery, Draw, Item, Notification, Order, SecondChanceOffer
from draws.offers import buy_offer
from draws.settlement import settle_draw
from draws.test_settlement import AUTH, KEY
from wallet.models import Transaction
from wallet.services import credit, get_balance


def picture():
    buf = io.BytesIO()
    Image.new("RGB", (4, 4), "red").save(buf, "PNG")
    return SimpleUploadedFile("door.png", buf.getvalue(), content_type="image/png")


@override_settings(BOT_API_KEY=KEY, MEDIA_ROOT=tempfile.mkdtemp())
class DeliveryTests(TestCase):
    def setUp(self):
        self.item = Item.objects.create(name_en="Perfume", name_am="ሽቶ", price=Decimal("1000"))
        self.draw = Draw.objects.create(item=self.item, fee=Decimal("0"), is_published=True,
                                        draw_date=timezone.now() - timedelta(minutes=1))
        self.winner = Customer.objects.create(telegram_id=1, name="Win Ner", phone="+251911000001")
        self.loser = Customer.objects.create(telegram_id=2, name="Lo Ser", phone="+251911000002")
        Bid.objects.create(customer=self.winner, draw=self.draw, amount=Decimal("3"), fee=Decimal("0"))
        Bid.objects.create(customer=self.loser, draw=self.draw, amount=Decimal("5"), fee=Decimal("0"))
        settle_draw(self.draw.id)
        self.order = Order.objects.get()

    def pay(self, who=1):
        return self.client.post(f"/api/v1/orders/{self.order.id}/pay", {"telegram_id": who},
                                content_type="application/json", **AUTH)

    def address(self, delivery, who=1, **data):
        return self.client.post(f"/api/v1/deliveries/{delivery}/address", {"telegram_id": who, **data}, **AUTH)

    def paid(self):
        credit(self.winner, Decimal("10"))
        return self.pay().json()["delivery_id"]

    def test_won_message_carries_the_order(self):
        self.assertEqual(Notification.objects.get(kind="won").payload["order_id"], self.order.id)

    def test_winner_pays_once_from_the_wallet(self):
        r = self.pay()
        self.assertEqual((r.status_code, r.json()["code"], Delivery.objects.count()), (402, "INSUFFICIENT_FUNDS", 0))
        credit(self.winner, Decimal("10"))
        r = self.pay()
        self.assertEqual((r.status_code, r.json()["amount"], r.json()["balance"]), (200, "3.00", "7.00"))
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "paid")
        self.assertEqual(Transaction.objects.get(kind="prize_payment").amount, Decimal("-3.00"))
        self.assertEqual(self.pay().json()["code"], "ORDER_ALREADY_PAID")
        self.assertEqual((get_balance(self.winner), Delivery.objects.count()), (Decimal("7.00"), 1))

    def test_nobody_else_can_pay_it_or_set_its_address(self):
        self.assertEqual(self.pay(who=2).json()["code"], "ORDER_NOT_FOUND")
        d = self.paid()
        self.assertEqual(self.address(d, who=2, address_text="mine").json()["code"], "DELIVERY_NOT_FOUND")

    def test_address_by_location_description_or_link_with_a_photo(self):
        d = self.paid()
        self.assertEqual(self.address(d, instructions="x").json()["code"], "ADDRESS_REQUIRED")
        self.assertEqual(self.address(d, latitude=99, longitude=1).json()["code"], "INVALID_LOCATION")
        r = self.address(d, latitude=9.0108, longitude=38.7613, instructions="call first", photo=picture())
        self.assertEqual((r.status_code, r.json()["status"]), (200, "preparing"))
        self.assertEqual(r.json()["map_url"], "https://www.google.com/maps?q=9.010800,38.761300")
        self.assertTrue(Delivery.objects.get().photo)
        r = self.address(d, address_text="Bole, next to the bank")
        self.assertEqual((r.json()["address_text"], r.json()["map_url"]), ("Bole, next to the bank", ""))

    def test_out_and_delivered_tell_the_customer_once(self):
        d = self.paid()
        self.assertFalse(send_out(d))  # no address yet
        self.address(d, address_text="Bole")
        Delivery.objects.filter(pk=d).update(courier_note="Abel 0911")
        self.assertTrue(send_out(d))
        self.assertFalse(send_out(d))
        self.assertEqual(Notification.objects.get(kind="delivery_out").payload["courier_note"], "Abel 0911")
        self.assertEqual(self.address(d, address_text="elsewhere").json()["code"], "DELIVERY_LOCKED")
        self.assertTrue(mark_delivered(d))
        self.assertFalse(mark_delivered(d))
        self.assertEqual(Notification.objects.filter(kind="delivery_done").count(), 1)

    def test_buy_it_for_less_gets_a_delivery_too(self):
        offer = SecondChanceOffer.objects.get(customer=self.loser)
        credit(self.loser, Decimal("2000"))
        buy_offer(telegram_id=2, offer_id=offer.id)
        d = Delivery.objects.get(offer=offer)
        rows = self.client.get("/api/v1/offers/2", **AUTH).json()
        self.assertEqual((rows[0]["delivery_id"], rows[0]["delivery_status"]), (d.id, "awaiting_address"))
        self.address(d.id, who=2, map_link="https://maps.app.goo.gl/abc")
        send_out(d.id)
        mark_delivered(d.id)
        offer.refresh_from_db()
        self.assertEqual(offer.status, "delivered")

    def test_web_shows_only_my_deliveries(self):
        d = self.paid()
        self.address(d, address_text="Bole")
        get = lambda uid: self.client.get("/api/v1/web/me/deliveries", HTTP_AUTHORIZATION="Bearer " + make_token(
            {"id": uid, "first_name": "x", "username": "", "photo_url": ""})).json()
        self.assertEqual([(r["id"], r["status"], r["address_text"], r["amount"]) for r in get(1)],
                         [(d, "preparing", "Bole", "3.00")])
        self.assertEqual(get(2), [])

    def test_admin_pages_and_actions(self):
        d = self.paid()
        self.address(d, address_text="Bole", latitude=9, longitude=38)
        self.client.force_login(get_user_model().objects.create_superuser("boss", "b@example.com", "x-pass-123"))
        for url in ("/admin/draws/delivery/", f"/admin/draws/delivery/{d}/change/"):
            self.assertContains(self.client.get(url), "Open map")
        self.client.post("/admin/draws/delivery/", {"action": "send_out_selected", "_selected_action": [d]})
        self.assertEqual(Delivery.objects.get().status, "out_for_delivery")
        self.client.post("/admin/draws/delivery/", {"action": "mark_delivered_selected", "_selected_action": [d]})
        self.assertEqual(Delivery.objects.get().status, "delivered")

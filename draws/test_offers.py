from datetime import timedelta
from decimal import Decimal

from django.test import TestCase, override_settings
from django.utils import timezone

from accounts.models import Customer
from draws.models import Bid, Draw, Item, Notification, SecondChanceOffer
from draws.offers import buy_offer, open_missing_offers
from draws.services import BidError
from draws.settlement import settle_draw
from draws.test_settlement import AUTH, KEY, SettlementBase
from wallet.models import Transaction
from wallet.services import credit, get_balance


@override_settings(BOT_API_KEY=KEY)
class OfferTests(SettlementBase):
    def setUp(self):
        super().setUp()
        self.item.price = Decimal("2000")
        self.item.save()
        self.people = self.bidders([2, 2, 4, 5, 5])  # person 2 wins; 0, 1, 3, 4 lose
        settle_draw(self.draw.id)

    def test_losers_get_an_offer_at_ten_percent_off_winner_does_not(self):
        offers = SecondChanceOffer.objects.all()
        self.assertEqual(offers.count(), 4)
        self.assertFalse(offers.filter(customer=self.people[2]).exists())
        o = offers.first()
        self.assertEqual((o.list_price, o.price, o.discount_percent), (Decimal("2000"), Decimal("1800.00"), 10))

    def test_lost_message_carries_the_offer(self):
        n = Notification.objects.filter(kind="lost", customer=self.people[0]).get()
        offer = SecondChanceOffer.objects.get(customer=self.people[0])
        self.assertEqual((n.payload["offer_id"], n.payload["offer_price"], n.payload["discount"]),
                         (offer.id, "1800.00", 10))

    def test_no_price_means_no_offers(self):
        item2 = type(self.item).objects.create(name_en="Soap")
        self.item = item2
        d = self.make_draw()
        self.bidders([1, 1, 3], draw=d)
        settle_draw(d.id)
        self.assertEqual(SecondChanceOffer.objects.filter(draw=d).count(), 0)
        self.assertNotIn("offer_id", Notification.objects.filter(draw=d, kind="lost").first().payload)

    def test_buy_charges_the_wallet_once(self):
        c = self.people[0]
        credit(c, Decimal("2000"))
        offer = SecondChanceOffer.objects.get(customer=c)
        _, bal = buy_offer(telegram_id=c.telegram_id, offer_id=offer.id)
        self.assertEqual((bal, get_balance(c)), (Decimal("200.00"), Decimal("200.00")))
        offer.refresh_from_db()
        self.assertEqual((offer.status, offer.purchase_transaction.kind), ("purchased", Transaction.Kind.PURCHASE))
        with self.assertRaises(BidError) as e:
            buy_offer(telegram_id=c.telegram_id, offer_id=offer.id)
        self.assertEqual(e.exception.code, "OFFER_ALREADY_BOUGHT")
        self.assertEqual(get_balance(c), Decimal("200.00"))

    def test_buy_needs_money_and_a_live_offer(self):
        c = self.people[0]
        offer = SecondChanceOffer.objects.get(customer=c)
        with self.assertRaises(BidError) as e:
            buy_offer(telegram_id=c.telegram_id, offer_id=offer.id)
        self.assertEqual((e.exception.code, e.exception.extra["required"]), ("INSUFFICIENT_FUNDS", "1800.00"))
        credit(c, Decimal("5000"))
        SecondChanceOffer.objects.update(expires_at=offer.created_at)
        with self.assertRaises(BidError) as e:
            buy_offer(telegram_id=c.telegram_id, offer_id=offer.id)
        self.assertEqual(e.exception.code, "OFFER_EXPIRED")

    def test_nobody_can_buy_someone_elses_offer(self):
        offer = SecondChanceOffer.objects.get(customer=self.people[0])
        with self.assertRaises(BidError) as e:
            buy_offer(telegram_id=self.people[1].telegram_id, offer_id=offer.id)
        self.assertEqual(e.exception.code, "OFFER_NOT_FOUND")

    def test_api_list_and_buy(self):
        c = self.people[0]
        credit(c, Decimal("2000"))
        rows = self.client.get(f"/api/v1/offers/{c.telegram_id}", **AUTH).json()
        self.assertEqual((len(rows), rows[0]["price"], rows[0]["state"], rows[0]["title"]), (1, "1800.00", "open", "Perfume"))
        r = self.client.post(f"/api/v1/offers/{rows[0]['id']}/buy", {"telegram_id": c.telegram_id},
                             content_type="application/json", **AUTH)
        self.assertEqual((r.status_code, r.json()["balance"], r.json()["offer"]["state"]), (200, "200.00", "purchased"))
        r = self.client.post(f"/api/v1/offers/{rows[0]['id']}/buy", {"telegram_id": c.telegram_id},
                             content_type="application/json", **AUTH)
        self.assertEqual((r.status_code, r.json()["code"]), (409, "OFFER_ALREADY_BOUGHT"))

    def test_api_insufficient_funds(self):
        c = self.people[3]
        o = SecondChanceOffer.objects.get(customer=c)
        r = self.client.post(f"/api/v1/offers/{o.id}/buy", {"telegram_id": c.telegram_id},
                             content_type="application/json", **AUTH)
        self.assertEqual((r.status_code, r.json()["code"]), (402, "INSUFFICIENT_FUNDS"))


class LatePriceTests(TestCase):
    """The price is added after the draw was already settled."""

    def setUp(self):
        self.item = Item.objects.create(name_en="Late", name_am="ዘግይቶ")
        self.draw = Draw.objects.create(item=self.item, fee=Decimal("0"), is_published=True,
                                        draw_date=timezone.now() - timedelta(minutes=1))
        self.people = [Customer.objects.create(telegram_id=7000 + i, name=f"P{i}", phone=f"+25191100700{i}") for i in range(3)]
        for c, amount in zip(self.people, ["1", "2", "3"]):
            Bid.objects.create(customer=c, draw=self.draw, amount=Decimal(amount), fee=Decimal("0"))
        settle_draw(self.draw.id)

    def add_price(self):
        self.item.price = Decimal("1000")
        self.item.save()
        return open_missing_offers(self.item)

    def test_losers_get_the_offer_once_and_the_winner_never(self):
        self.assertEqual(SecondChanceOffer.objects.count(), 0)
        self.assertEqual(self.add_price(), 2)
        self.assertEqual(self.add_price(), 0)
        self.assertEqual(set(SecondChanceOffer.objects.values_list("customer_id", flat=True)),
                         {self.people[1].id, self.people[2].id})
        offer = SecondChanceOffer.objects.first()
        self.draw.refresh_from_db()
        self.assertEqual((offer.price, offer.expires_at), (Decimal("900.00"), self.draw.announced_at + timedelta(days=7)))

    def test_nothing_after_the_week_is_over(self):
        Draw.objects.filter(pk=self.draw.pk).update(announced_at=timezone.now() - timedelta(days=8))
        self.assertEqual(self.add_price(), 0)

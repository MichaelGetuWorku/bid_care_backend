from decimal import Decimal

from django.test import TestCase, override_settings

from accounts.models import Customer
from draws.models import Notification, SecondChanceOffer
from draws.offers import buy_offer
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

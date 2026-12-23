import json
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from accounts.models import Customer
from draws.models import Bid, Draw, Item
from draws.utils import parse_amount
from wallet.models import Transaction
from wallet.services import credit, get_balance

KEY = "test-key"
AUTH = {"HTTP_AUTHORIZATION": f"Bearer {KEY}"}


class ParseAmountTests(SimpleTestCase):
    def test_accepts(self):
        for raw, expected in [("1", "1.00"), ("11", "11.00"), ("12.5", "12.50"), ("0.33", "0.33"), (" 7 ", "7.00")]:
            self.assertEqual(str(parse_amount(raw)), expected, raw)
        self.assertEqual(parse_amount("0.00"), Decimal("0.00"))  # parsed; the service rejects it as below the minimum

    def test_rejects(self):
        for raw in ["1.222", "0.001", "abc", "-5", "1,5", "", ".5", "5.", "1e3"]:
            self.assertIsNone(parse_amount(raw), raw)


@override_settings(BOT_API_KEY=KEY)
class BidApiTests(TestCase):
    def setUp(self):
        self.customer = Customer.objects.create(telegram_id=1, name="Abebe Kebede", phone="+251911000001")
        self.other = Customer.objects.create(telegram_id=2, name="Sara Tesfaye", phone="+251911000002")
        self.item = Item.objects.create(name_en="Perfume", name_am="ሽቶ")
        self.draw = Draw.objects.create(item=self.item, fee=Decimal("30"),
                                        draw_date=timezone.now() + timedelta(days=2), is_published=True)
        credit(self.customer, Decimal("100"))

    def place(self, amount="5", telegram_id=1, draw_id=None):
        return self.client.post("/api/v1/bids/place", content_type="application/json", **AUTH,
                                data=json.dumps({"telegram_id": telegram_id, "draw_id": draw_id or self.draw.id,
                                                 "amount": amount}))

    def get(self, path):
        return self.client.get(f"/api/v1{path}", **AUTH)

    # ---- success ----
    def test_place_bid_charges_fee_and_saves_bid(self):
        r = self.place("5")
        self.assertEqual(r.status_code, 201)
        body = r.json()
        self.assertEqual((body["amount"], body["fee"], body["balance"]), ("5.00", "30.00", "70.00"))
        bid = Bid.objects.get()
        self.assertEqual((bid.customer, bid.amount, bid.fee), (self.customer, Decimal("5.00"), Decimal("30.00")))
        entry = bid.fee_transaction
        self.assertEqual((entry.kind, entry.amount), ("bid_fee", Decimal("-30.00")))
        self.assertIn("Perfume", entry.note)
        self.assertEqual(get_balance(self.customer), Decimal("70.00"))

    def test_fixed_range_for_every_draw_is_0_01_to_100(self):
        credit(self.customer, Decimal("400"))
        d2, d3 = [Draw.objects.create(item=self.item, fee=Decimal("1"), draw_date=timezone.now() + timedelta(days=1),
                                      is_published=True) for _ in range(2)]
        self.assertEqual(self.place("100").status_code, 201)                     # the top of the range
        self.assertEqual(self.place("0.01", draw_id=d2.id).status_code, 201)     # the bottom of the range
        r = self.place("100.01", draw_id=d3.id)
        self.assertEqual((r.status_code, r.json()["code"], r.json()["max"]), (422, "INVALID_AMOUNT", "100.00"))
        self.assertEqual(self.client.get("/api/v1/draws/open", **AUTH).json()[0]["max_bid"], "100.00")

    def test_decimal_amounts_are_stored_with_two_places(self):
        self.assertEqual(self.place("12.5").json()["amount"], "12.50")

    def test_zero_fee_draw_creates_no_ledger_entry(self):
        free = Draw.objects.create(item=self.item, fee=Decimal("0"),
                                   draw_date=timezone.now() + timedelta(days=1), is_published=True)
        before = Transaction.objects.count()
        self.assertEqual(self.place("1", draw_id=free.id).status_code, 201)
        self.assertEqual(Transaction.objects.count(), before)
        self.assertEqual(get_balance(self.customer), Decimal("100.00"))

    # ---- up to 5 bids per customer per draw, each charged ----
    def place_many(self, amounts, telegram_id=1):
        return self.client.post("/api/v1/bids/place-many", content_type="application/json", **AUTH,
                                data=json.dumps({"telegram_id": telegram_id, "draw_id": self.draw.id, "amounts": amounts}))

    def test_every_bid_is_charged_the_fee(self):
        for n, amount in enumerate(["5", "7", "9"], 1):
            self.assertEqual(self.place(amount).status_code, 201)
            self.assertEqual(get_balance(self.customer), Decimal("100") - 30 * n)
        self.assertEqual(Bid.objects.count(), 3)

    def test_the_same_amount_twice_is_refused_and_not_charged(self):
        self.place("5")
        r = self.place("5.00")
        self.assertEqual((r.status_code, r.json()["code"], r.json()["amount"]), (409, "DUPLICATE_AMOUNT", "5.00"))
        self.assertEqual(get_balance(self.customer), Decimal("70.00"))

    def test_pay_for_several_bids_at_once(self):
        r = self.place_many(["1", "2", "3"])
        self.assertEqual((r.status_code, r.json()["total_fee"], r.json()["balance"]), (201, "90.00", "10.00"))
        self.assertEqual(Bid.objects.count(), 3)
        self.assertEqual(Transaction.objects.filter(kind="bid_fee").count(), 3)
        slots = self.get(f"/customers/1/bid-slots/{self.draw.id}").json()
        self.assertEqual(slots, {"amounts": ["1.00", "2.00", "3.00"], "max": 5, "remaining": 2})

    def test_a_refused_list_charges_nothing(self):
        credit(self.customer, Decimal("500"))
        self.place("9")
        for amounts, code in [(["1", "2", "3", "4", "5"], "TOO_MANY_BIDS"), (["1", "1"], "DUPLICATE_AMOUNT"),
                              (["1", "9"], "DUPLICATE_AMOUNT"), (["1", "200"], "INVALID_AMOUNT")]:
            self.assertEqual(self.place_many(amounts).json()["code"], code, amounts)
        self.assertEqual((Bid.objects.count(), get_balance(self.customer)), (1, Decimal("570.00")))
        self.assertEqual(self.place_many(["1", "2", "3", "4"]).status_code, 201)
        self.assertEqual(self.place("6").json()["code"], "TOO_MANY_BIDS")

    def test_balance_must_cover_every_fee(self):
        r = self.place_many(["1", "2", "3", "4"])
        self.assertEqual((r.status_code, r.json()["code"], r.json()["required"]), (402, "INSUFFICIENT_FUNDS", "120.00"))
        self.assertEqual((Bid.objects.count(), get_balance(self.customer)), (0, Decimal("100.00")))

    def test_database_itself_blocks_duplicates_and_tiny_amounts(self):
        Bid.objects.create(customer=self.customer, draw=self.draw, amount=Decimal("5"), fee=Decimal("30"))
        with self.assertRaises(IntegrityError), transaction.atomic():
            Bid.objects.create(customer=self.customer, draw=self.draw, amount=Decimal("5"), fee=Decimal("30"))
        with self.assertRaises(IntegrityError), transaction.atomic():
            Bid.objects.create(customer=self.other, draw=self.draw, amount=Decimal("0"), fee=Decimal("30"))

    def test_different_customers_can_bid_the_same_amount(self):
        credit(self.other, Decimal("50"))
        self.assertEqual(self.place("5").status_code, 201)
        self.assertEqual(self.place("5", telegram_id=2).status_code, 201)

    # ---- refusals change nothing ----
    def test_insufficient_funds(self):
        poor = Customer.objects.create(telegram_id=3, name="Poor Person", phone="+251911000003")
        credit(poor, Decimal("10"))
        r = self.place("5", telegram_id=3)
        self.assertEqual((r.status_code, r.json()["code"]), (402, "INSUFFICIENT_FUNDS"))
        self.assertEqual((r.json()["balance"], r.json()["required"]), ("10.00", "30.00"))
        self.assertEqual(Bid.objects.count(), 0)
        self.assertEqual(get_balance(poor), Decimal("10.00"))

    def test_invalid_amounts(self):
        for amount in ["1.222", "0.001", "0", "0.00", "abc", "-5", "100.01", "101", "5000"]:
            r = self.place(amount)
            self.assertEqual((r.status_code, r.json()["code"]), (422, "INVALID_AMOUNT"), amount)
        self.assertEqual((Bid.objects.count(), get_balance(self.customer)), (0, Decimal("100.00")))

    def test_closed_draft_and_announced_draws(self):
        mk = lambda **kw: Draw.objects.create(item=self.item, fee=Decimal("1"),
                                              draw_date=kw.pop("date", timezone.now() + timedelta(days=1)), **kw)
        past_date = mk(is_published=True, date=timezone.now() - timedelta(minutes=1))
        draft = mk(is_published=False)
        announced = mk(is_published=True, winner=self.other, winning_bid=Decimal("2"), announced_at=timezone.now())
        for d, code, status in [(past_date, "DRAW_CLOSED", 409), (announced, "DRAW_CLOSED", 409), (draft, "DRAW_NOT_FOUND", 404)]:
            r = self.place("1", draw_id=d.id)
            self.assertEqual((r.status_code, r.json()["code"]), (status, code))
        self.assertEqual(self.place("1", draw_id=999999).json()["code"], "DRAW_NOT_FOUND")
        self.assertEqual(Bid.objects.count(), 0)

    def test_blocked_and_unknown_customers(self):
        Customer.objects.filter(pk=self.customer.pk).update(is_blocked=True)
        self.assertEqual(self.place("5").json()["code"], "CUSTOMER_BLOCKED")
        self.assertEqual(self.place("5", telegram_id=999).json()["code"], "CUSTOMER_NOT_FOUND")

    def test_requires_key(self):
        r = self.client.post("/api/v1/bids/place", content_type="application/json",
                             data=json.dumps({"telegram_id": 1, "draw_id": self.draw.id, "amount": "5"}))
        self.assertEqual(r.status_code, 401)

    # ---- reading ----
    def test_my_bids_only_returns_own_bids(self):
        self.place("5")
        mine = self.get("/customers/1/bids?lang=am").json()
        self.assertEqual(len(mine), 1)
        self.assertEqual((mine[0]["title"], mine[0]["amount"], mine[0]["status"], mine[0]["won"]),
                         ("ሽቶ", "5.00", "open", False))
        self.assertEqual(self.get("/customers/2/bids").json(), [])  # another customer never sees it
        one = self.get(f"/customers/1/bids/{self.draw.id}")
        self.assertEqual((one.status_code, one.json()["amount"]), (200, "5.00"))
        self.assertEqual(self.get("/customers/2/bids/%d" % self.draw.id).json()["code"], "BID_NOT_FOUND")

    def test_my_bids_shows_result_after_announcement(self):
        self.place("5")
        Draw.objects.filter(pk=self.draw.pk).update(announced_at=timezone.now(), winner=self.customer,
                                                    winning_bid=Decimal("5.00"),
                                                    draw_date=timezone.now() - timedelta(days=1))
        row = self.get("/customers/1/bids").json()[0]
        self.assertEqual((row["status"], row["won"], row["winning_bid"]), ("announced", True, "5.00"))
        past = self.get("/draws/past").json()
        self.assertEqual((past[0]["winner"], past[0]["bids_count"]), ("Abebe K.", 1))

    def test_customer_profile_has_balance_and_bid_count(self):
        self.assertEqual((self.get("/customers/1").json()["balance"], self.get("/customers/1").json()["bids_count"]),
                         ("100.00", 0))
        self.place("5")
        c = self.get("/customers/1").json()
        self.assertEqual((c["balance"], c["bids_count"]), ("70.00", 1))


@override_settings(BOT_API_KEY=KEY)
class WalletTests(TestCase):
    def setUp(self):
        self.customer = Customer.objects.create(telegram_id=1, name="Abebe Kebede", phone="+251911000001")

    def post(self, path, data):
        return self.client.post(f"/api/v1{path}", data=json.dumps(data), content_type="application/json", **AUTH)

    def test_balance_and_transactions(self):
        self.assertEqual(self.client.get("/api/v1/wallet/1", **AUTH).json(), {"balance": "0.00"})
        credit(self.customer, Decimal("40.50"), note="first")
        credit(self.customer, Decimal("10"), note="second")
        self.assertEqual(self.client.get("/api/v1/wallet/1", **AUTH).json(), {"balance": "50.50"})
        rows = self.client.get("/api/v1/wallet/1/transactions", **AUTH).json()
        self.assertEqual([r["note"] for r in rows], ["second", "first"])  # newest first
        self.assertEqual(self.client.get("/api/v1/wallet/99", **AUTH).json()["code"], "CUSTOMER_NOT_FOUND")

    @override_settings(ALLOW_DEMO_DEPOSITS=True)
    def test_demo_deposit_when_enabled(self):
        r = self.post("/wallet/1/demo-deposit", {"amount": "500"})
        self.assertEqual((r.status_code, r.json()["balance"]), (200, "500.00"))
        self.assertEqual(Transaction.objects.get().kind, "deposit")
        self.assertEqual(self.post("/wallet/1/demo-deposit", {"amount": "-5"}).json()["code"], "INVALID_AMOUNT")

    @override_settings(ALLOW_DEMO_DEPOSITS=False)
    def test_demo_deposit_refused_when_disabled(self):
        r = self.post("/wallet/1/demo-deposit", {"amount": "500"})
        self.assertEqual((r.status_code, r.json()["code"]), (403, "DEMO_DEPOSITS_DISABLED"))
        self.assertEqual(Transaction.objects.count(), 0)

    def test_ledger_entries_cannot_be_changed_or_deleted(self):
        entry = credit(self.customer, Decimal("10"))
        entry.note = "tampered"
        with self.assertRaises(RuntimeError):
            entry.save()
        with self.assertRaises(RuntimeError):
            entry.delete()
        with self.assertRaises(IntegrityError), transaction.atomic():
            Transaction.objects.create(customer=self.customer, kind="adjustment", amount=Decimal("0"))

    def test_manual_entry_validation(self):
        credit(self.customer, Decimal("20"))
        T = lambda kind, amount: Transaction(customer=self.customer, kind=kind, amount=Decimal(amount))
        T("deposit", "5").full_clean()
        T("adjustment", "-20").full_clean()          # exactly the balance is fine
        for kind, amount in [("deposit", "-5"), ("bid_fee", "5"), ("adjustment", "0"), ("adjustment", "-20.01")]:
            with self.assertRaises(ValidationError, msg=f"{kind} {amount}"):
                T(kind, amount).full_clean()

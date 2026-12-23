import json
import time
from datetime import timedelta
from decimal import Decimal

from django.test import TestCase, override_settings
from django.core.cache import cache
from django.utils import timezone

from accounts import telegram_login as tl
from accounts.models import AppWaitlistEntry, Customer
from draws.models import Draw, Item
from draws.models import Bid, Order, SecondChanceOffer
from wallet.models import DepositRequest
from wallet.services import credit

TOKEN = "123456:TEST-bot-token"
BASE = "/api/v1/web"


def login_data(tid=555, age=0, **extra):
    data = {"id": tid, "first_name": "Abebe", "username": "abebe", "auth_date": int(time.time()) - age, **extra}
    data["hash"] = tl.sign({k: str(v) for k, v in data.items()}, TOKEN)
    return data


@override_settings(TELEGRAM_BOT_TOKEN=TOKEN)
class VerifyTests(TestCase):
    def test_a_genuine_login_is_accepted(self):
        user = tl.verify(login_data(photo_url="https://t.me/i/u.jpg"), TOKEN)
        self.assertEqual((user["id"], user["username"], user["photo_url"]), (555, "abebe", "https://t.me/i/u.jpg"))

    def test_forged_or_changed_data_is_refused(self):
        data = login_data()
        data["id"] = 999  # pretend to be someone else
        with self.assertRaises(tl.LoginError):
            tl.verify(data, TOKEN)
        with self.assertRaises(tl.LoginError):
            tl.verify({**login_data(), "hash": "0" * 64}, TOKEN)
        with self.assertRaises(tl.LoginError):
            tl.verify(login_data(), "another:token")

    def test_old_or_incomplete_data_is_refused(self):
        with self.assertRaises(tl.LoginError):
            tl.verify(login_data(age=2 * 24 * 3600), TOKEN)
        with self.assertRaises(tl.LoginError):
            tl.verify({"id": 5}, TOKEN)
        with self.assertRaises(tl.LoginError):
            tl.verify(login_data(), "")

    def test_token_round_trip_and_tampering(self):
        token = tl.make_token({"id": 7, "first_name": "A", "username": "", "photo_url": ""})
        self.assertEqual(tl.read_token(token)["id"], 7)
        self.assertIsNone(tl.read_token(token[:-2] + "xx"))
        self.assertIsNone(tl.read_token("nonsense"))


@override_settings(TELEGRAM_BOT_TOKEN=TOKEN)
class WebApiTests(TestCase):
    def setUp(self):
        cache.clear()

    def login(self, **kw):
        return self.client.post(f"{BASE}/telegram-login", json.dumps(login_data(**kw)), content_type="application/json")

    def test_login_of_a_registered_customer(self):
        Customer.objects.create(telegram_id=555, name="Abebe Kebede", phone="+251911000555")
        r = self.login()
        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(r.json()["registered"])
        me = self.client.get(f"{BASE}/me", HTTP_AUTHORIZATION=f"Bearer {r.json()['token']}").json()
        self.assertEqual((me["customer"]["name"], me["customer"]["balance"]), ("Abebe Kebede", "0.00"))

    def test_login_works_for_someone_not_registered_yet(self):
        r = self.login(tid=777).json()
        self.assertFalse(r["registered"])
        me = self.client.get(f"{BASE}/me", HTTP_AUTHORIZATION=f"Bearer {r['token']}").json()
        self.assertEqual((me["registered"], me["customer"]), (False, None))

    def test_balance_is_the_signed_in_persons_own(self):
        a = Customer.objects.create(telegram_id=555, name="A", phone="+251911000555")
        Customer.objects.create(telegram_id=556, name="B", phone="+251911000556")
        credit(a, Decimal("120"))
        token = self.login().json()["token"]
        self.assertEqual(self.client.get(f"{BASE}/me", HTTP_AUTHORIZATION=f"Bearer {token}").json()["customer"]["balance"], "120.00")

    def test_forged_login_is_rejected(self):
        data = login_data()
        data["id"] = 1
        r = self.client.post(f"{BASE}/telegram-login", json.dumps(data), content_type="application/json")
        self.assertEqual((r.status_code, r.json()["code"]), (401, "LOGIN_FAILED"))
        self.assertEqual(self.client.post(f"{BASE}/telegram-login", "[1]", content_type="application/json").status_code, 401)

    def test_me_needs_a_valid_token(self):
        self.assertEqual(self.client.get(f"{BASE}/me").status_code, 401)
        self.assertEqual(self.client.get(f"{BASE}/me", HTTP_AUTHORIZATION="Bearer junk").status_code, 401)

    def test_bot_endpoints_stay_closed_to_a_website_token(self):
        token = self.login().json()["token"]
        self.assertEqual(self.client.get("/api/v1/customers/555", HTTP_AUTHORIZATION=f"Bearer {token}").status_code, 401)

    def test_public_draws(self):
        item = Item.objects.create(name_en="Perfume", name_am="ሽቶ")
        Draw.objects.create(item=item, fee=Decimal("30"), is_published=True, draw_date=timezone.now() + timedelta(days=1))
        Draw.objects.create(item=item, fee=Decimal("30"), is_published=False, draw_date=timezone.now() + timedelta(days=1))
        rows = self.client.get(f"{BASE}/draws").json()
        self.assertEqual([(r["title_en"], r["title_am"], r["fee"]) for r in rows], [("Perfume", "ሽቶ", "30.00")])

    def test_waitlist(self):
        post = lambda email, **kw: self.client.post(f"{BASE}/waitlist", json.dumps({"email": email, **kw}),
                                                    content_type="application/json")
        self.assertEqual(post("Me@Example.com", platform="android").status_code, 200)
        self.assertEqual(post("me@example.com").status_code, 200)  # again: same answer, no duplicate
        self.assertEqual(AppWaitlistEntry.objects.get().email, "me@example.com")
        self.assertEqual(post("not-an-email").json()["code"], "INVALID_EMAIL")

    def test_waitlist_rate_limit(self):
        for _ in range(5):
            self.client.post(f"{BASE}/waitlist", json.dumps({"email": "a@b.co"}), content_type="application/json")
        r = self.client.post(f"{BASE}/waitlist", json.dumps({"email": "a@b.co"}), content_type="application/json")
        self.assertEqual(r.status_code, 429)

    @override_settings(WEB_DEV_LOGIN=False)
    def test_dev_login_is_off_by_default(self):
        r = self.client.post(f"{BASE}/dev-login", json.dumps({"telegram_id": 1}), content_type="application/json")
        self.assertEqual(r.status_code, 404)

    @override_settings(WEB_DEV_LOGIN=True)
    def test_dev_login_when_enabled(self):
        r = self.client.post(f"{BASE}/dev-login", json.dumps({"telegram_id": 1}), content_type="application/json")
        self.assertEqual(r.status_code, 200)


@override_settings(WEB_ORIGINS=["https://bidcare.example.com"])
class CorsTests(TestCase):
    def test_listed_site_may_call_the_web_endpoints(self):
        r = self.client.get(f"{BASE}/draws", HTTP_ORIGIN="https://bidcare.example.com")
        self.assertEqual(r["Access-Control-Allow-Origin"], "https://bidcare.example.com")
        pre = self.client.options(f"{BASE}/waitlist", HTTP_ORIGIN="https://bidcare.example.com")
        self.assertEqual(pre.status_code, 204)

    def test_other_sites_and_bot_endpoints_get_no_permission(self):
        self.assertNotIn("Access-Control-Allow-Origin", self.client.get(f"{BASE}/draws", HTTP_ORIGIN="https://evil.example"))
        self.assertNotIn("Access-Control-Allow-Origin",
                         self.client.get("/api/v1/health", HTTP_ORIGIN="https://bidcare.example.com"))


@override_settings(TELEGRAM_BOT_TOKEN=TOKEN)
class HistoryTests(TestCase):
    def setUp(self):
        cache.clear()
        self.me = Customer.objects.create(telegram_id=555, name="Abebe Kebede", phone="+251911000555")
        self.other = Customer.objects.create(telegram_id=556, name="Other", phone="+251911000556")
        self.item = Item.objects.create(name_en="Perfume", name_am="ሽቶ", price=Decimal("2000"))
        self.draw = Draw.objects.create(item=self.item, fee=Decimal("30"), is_published=True,
                                        draw_date=timezone.now() + timedelta(days=1))
        credit(self.me, Decimal("100"))
        credit(self.other, Decimal("999"))
        Bid.objects.create(customer=self.me, draw=self.draw, amount=Decimal("3.47"), fee=Decimal("30"))
        Bid.objects.create(customer=self.other, draw=self.draw, amount=Decimal("1.11"), fee=Decimal("30"))
        self.auth = {"HTTP_AUTHORIZATION": "Bearer " + tl.make_token(
            {"id": 555, "first_name": "Abebe", "username": "", "photo_url": ""})}

    def get(self, path):
        r = self.client.get(f"{BASE}/me/{path}", **self.auth)
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()

    def test_bids_are_only_my_own(self):
        rows = self.get("bids")
        self.assertEqual([(r["amount"], r["status"], r["won"], r["winning_bid"]) for r in rows], [("3.47", "open", False, None)])

    def test_wallet_history_and_balance_are_my_own(self):
        rows = self.get("transactions")
        self.assertEqual([(r["kind"], r["amount"]) for r in rows], [("deposit", "100.00")])

    def test_deposits_orders_offers(self):
        import io
        from django.core.files.uploadedfile import SimpleUploadedFile
        from PIL import Image
        buf = io.BytesIO()
        Image.new("RGB", (4, 4)).save(buf, "PNG")
        with override_settings(MEDIA_ROOT=__import__("tempfile").mkdtemp()):
            DepositRequest.objects.create(customer=self.me, amount=Decimal("200"),
                                          receipt=SimpleUploadedFile("r.png", buf.getvalue(), content_type="image/png"))
            DepositRequest.objects.create(customer=self.other, amount=Decimal("5"),
                                          receipt=SimpleUploadedFile("r2.png", buf.getvalue(), content_type="image/png"))
        Order.objects.create(draw=self.draw, customer=self.me, amount_due=Decimal("3.47"))
        SecondChanceOffer.objects.create(draw=self.draw, customer=self.me, list_price=Decimal("2000"), price=Decimal("1800"),
                                         expires_at=timezone.now() + timedelta(hours=5))
        self.assertEqual([(d["amount"], d["status"]) for d in self.get("deposits")], [("200.00", "pending")])
        self.assertEqual([(o["amount_due"], o["title_am"]) for o in self.get("orders")], [("3.47", "ሽቶ")])
        self.assertEqual([(o["price"], o["state"]) for o in self.get("offers")], [("1800.00", "open")])

    def test_history_needs_a_token_and_is_empty_when_not_registered(self):
        for part in ("bids", "deposits", "transactions", "orders", "offers"):
            self.assertEqual(self.client.get(f"{BASE}/me/{part}").status_code, 401)
        stranger = {"HTTP_AUTHORIZATION": "Bearer " + tl.make_token({"id": 1, "first_name": "X", "username": "", "photo_url": ""})}
        for part in ("bids", "deposits", "transactions", "orders", "offers"):
            self.assertEqual(self.client.get(f"{BASE}/me/{part}", **stranger).json(), [])

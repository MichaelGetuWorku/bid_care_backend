import json

from django.test import SimpleTestCase, TestCase, override_settings

from accounts.models import Customer
from accounts.phone import normalize_phone

KEY = "test-key"
AUTH = {"HTTP_AUTHORIZATION": f"Bearer {KEY}"}
BASE = "/api/v1/customers"


class PhoneTests(SimpleTestCase):
    def test_normalize(self):
        for raw in ["251911000000", "+251 91 100 0000", "0911000000", "00251911000000", "+251-911-000-000"]:
            self.assertEqual(normalize_phone(raw), "+251911000000", raw)

    def test_rejects_garbage(self):
        for raw in ["abc", "", "123", "+0911000000", "+" + "1" * 20]:
            self.assertIsNone(normalize_phone(raw), raw)


@override_settings(BOT_API_KEY=KEY)
class CustomerApiTests(TestCase):
    def post(self, data, **extra):
        return self.client.post(f"{BASE}/register", data=json.dumps(data),
                                content_type="application/json", **extra)

    def patch(self, telegram_id, data):
        return self.client.patch(f"{BASE}/{telegram_id}", data=json.dumps(data),
                                 content_type="application/json", **AUTH)

    def payload(self, **kw):
        base = {"telegram_id": 1001, "name": "Abebe Kebede", "phone": "251911000000", "language": "am"}
        base.update(kw)
        return base

    def test_health_needs_no_key(self):
        self.assertEqual(self.client.get("/api/v1/health").status_code, 200)

    def test_register_requires_key(self):
        self.assertEqual(self.post(self.payload()).status_code, 401)
        self.assertEqual(self.post(self.payload(), HTTP_AUTHORIZATION="Bearer wrong").status_code, 401)

    def test_register_creates_customer(self):
        r = self.post(self.payload(username="@abebe"), **AUTH)
        self.assertEqual(r.status_code, 201)
        body = r.json()
        self.assertTrue(body["created"])
        self.assertEqual(body["customer"]["phone"], "+251911000000")
        self.assertEqual(body["customer"]["language"], "am")
        self.assertEqual(body["customer"]["username"], "abebe")
        self.assertEqual(Customer.objects.count(), 1)

    def test_register_twice_is_safe(self):
        self.post(self.payload(), **AUTH)
        r = self.post(self.payload(name="Someone Else"), **AUTH)
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.json()["created"])
        self.assertEqual(r.json()["customer"]["name"], "Abebe Kebede")  # unchanged
        self.assertEqual(Customer.objects.count(), 1)

    def test_phone_taken_by_another_account(self):
        self.post(self.payload(), **AUTH)
        r = self.post(self.payload(telegram_id=2002), **AUTH)
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()["code"], "PHONE_TAKEN")

    def test_invalid_phone_and_language(self):
        r = self.post(self.payload(phone="abcdef"), **AUTH)
        self.assertEqual((r.status_code, r.json()["code"]), (422, "INVALID_PHONE"))
        r = self.post(self.payload(language="fr"), **AUTH)
        self.assertEqual((r.status_code, r.json()["code"]), (422, "VALIDATION_ERROR"))

    def test_blocked_customer(self):
        self.post(self.payload(), **AUTH)
        Customer.objects.update(is_blocked=True)
        r = self.post(self.payload(), **AUTH)
        self.assertEqual((r.status_code, r.json()["code"]), (403, "CUSTOMER_BLOCKED"))

    def test_get_customer(self):
        self.post(self.payload(), **AUTH)
        self.assertEqual(self.client.get(f"{BASE}/1001", **AUTH).json()["name"], "Abebe Kebede")
        r = self.client.get(f"{BASE}/9999", **AUTH)
        self.assertEqual((r.status_code, r.json()["code"]), (404, "CUSTOMER_NOT_FOUND"))

    def test_change_language(self):
        self.post(self.payload(language="en"), **AUTH)
        r = self.patch(1001, {"language": "am"})
        self.assertEqual((r.status_code, r.json()["language"]), (200, "am"))
        self.assertEqual(Customer.objects.get(telegram_id=1001).language, "am")
        self.assertEqual(self.patch(1001, {"language": "fr"}).status_code, 422)
        self.assertEqual(self.patch(1001, {}).json()["code"], "NOTHING_TO_UPDATE")

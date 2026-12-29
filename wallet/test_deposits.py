import io
import tempfile
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from PIL import Image

from accounts.models import Customer
from draws.models import Notification
from wallet.models import DepositRequest, PaymentSettings, Transaction
from wallet.services import DepositError, approve_deposit, get_balance, reject_deposit

KEY = "test-key"
AUTH = {"HTTP_AUTHORIZATION": f"Bearer {KEY}"}


def png(name="r.png"):
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), "white").save(buf, "PNG")
    return SimpleUploadedFile(name, buf.getvalue(), content_type="image/png")


@override_settings(BOT_API_KEY=KEY, MEDIA_ROOT=tempfile.mkdtemp())
class DepositApiTests(TestCase):
    def setUp(self):
        self.c = Customer.objects.create(telegram_id=11, name="Abebe Kebede", phone="+251900000011")
        p = PaymentSettings.get()
        p.telebirr_number, p.account_name, p.note_am = "0911000000", "addisbeauty", "ከላኩ በኋላ ደረሰኝ ይላኩ"
        p.save()

    def post(self, amount="200", receipt=None, tid=11):
        return self.client.post(f"/api/v1/wallet/{tid}/deposits", {"amount": amount, "receipt": receipt or png()}, **AUTH)

    def test_payment_info_follows_what_the_admin_saved(self):
        r = self.client.get("/api/v1/wallet/payment-info", **AUTH).json()
        self.assertEqual((r["telebirr_number"], r["account_name"]), ("0911000000", "addisbeauty"))
        p = PaymentSettings.get()
        p.telebirr_number = "0922000000"
        p.save()
        self.assertEqual(self.client.get("/api/v1/wallet/payment-info", **AUTH).json()["telebirr_number"], "0922000000")
        self.assertEqual(self.client.get("/api/v1/wallet/payment-info?lang=am", **AUTH).json()["note"], "ከላኩ በኋላ ደረሰኝ ይላኩ")
        self.assertEqual(PaymentSettings.objects.count(), 1)

    def test_deposit_is_pending_and_does_not_touch_the_balance(self):
        r = self.post()
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.json()["status"], "pending")
        self.assertEqual(get_balance(self.c), Decimal("0"))

    def test_bad_inputs(self):
        self.assertEqual(self.post(amount="abc").json()["code"], "INVALID_AMOUNT")
        self.assertEqual(self.post(amount="0").json()["code"], "INVALID_AMOUNT")
        bad = SimpleUploadedFile("x.png", b"not an image", content_type="image/png")
        self.assertEqual(self.post(receipt=bad).json()["code"], "INVALID_RECEIPT")
        self.assertEqual(self.post(tid=999).status_code, 404)
        self.assertEqual(DepositRequest.objects.count(), 0)

    def test_needs_a_configured_number(self):
        PaymentSettings.objects.update(telebirr_number="")
        self.assertEqual(self.post().json()["code"], "PAYMENT_NOT_CONFIGURED")

    def test_blocked_and_too_many_pending(self):
        for _ in range(5):
            self.assertEqual(self.post().status_code, 201)
        self.assertEqual(self.post().json()["code"], "TOO_MANY_PENDING")
        self.c.is_blocked = True
        self.c.save()
        self.assertEqual(self.post().status_code, 403)

    def test_list_deposits(self):
        self.post("100")
        self.post("300")
        rows = self.client.get("/api/v1/wallet/11/deposits", **AUTH).json()
        self.assertEqual([r["amount"] for r in rows], ["300.00", "100.00"])


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class ApprovalTests(TestCase):
    def setUp(self):
        self.c = Customer.objects.create(telegram_id=12, name="Sara", phone="+251900000012")
        self.staff = User.objects.create_superuser("boss", password="x")
        self.req = DepositRequest.objects.create(customer=self.c, amount=Decimal("200"), receipt=png())

    def test_approve_credits_once_and_notifies(self):
        approve_deposit(self.req.pk, self.staff)
        self.assertEqual(get_balance(self.c), Decimal("200.00"))
        self.req.refresh_from_db()
        self.assertEqual((self.req.status, self.req.transaction.kind), ("approved", Transaction.Kind.DEPOSIT))
        n = Notification.objects.get(kind="deposit_approved")
        self.assertEqual((n.payload["amount"], n.payload["balance"]), ("200.00", "200.00"))
        with self.assertRaises(DepositError):  # a second click must not pay twice
            approve_deposit(self.req.pk, self.staff)
        self.assertEqual(get_balance(self.c), Decimal("200.00"))

    def test_admin_can_correct_the_amount(self):
        approve_deposit(self.req.pk, self.staff, Decimal("150"))
        self.assertEqual(get_balance(self.c), Decimal("150.00"))

    def test_reject_gives_no_money_and_tells_the_reason(self):
        reject_deposit(self.req.pk, self.staff, "Receipt unreadable")
        self.assertEqual(get_balance(self.c), Decimal("0"))
        self.assertEqual(Notification.objects.get(kind="deposit_rejected").payload["reason"], "Receipt unreadable")
        with self.assertRaises(DepositError):
            approve_deposit(self.req.pk, self.staff)

    def test_admin_buttons(self):
        self.client.force_login(self.staff)
        url = f"/admin/wallet/depositrequest/{self.req.pk}/change/"
        self.assertContains(self.client.get(url), "Approve and add to wallet")
        r = self.client.post(url, {"amount": "175", "reject_reason": "", "_approve": "1"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(get_balance(self.c), Decimal("175.00"))

    def test_payment_settings_page_opens(self):
        self.client.force_login(self.staff)
        r = self.client.get("/admin/wallet/paymentsettings/", follow=True)
        self.assertContains(r, "Telebirr account number")


class TelebirrNumberValidationTests(TestCase):
    def check(self, number):
        p = PaymentSettings(telebirr_number=number)
        p.full_clean()
        return p.telebirr_number

    def test_valid_numbers_are_saved_without_spaces(self):
        self.assertEqual(self.check("+251911000000"), "+251911000000")
        self.assertEqual(self.check("+251 91 100 0000"), "+251911000000")
        self.assertEqual(self.check(""), "")  # not set yet is allowed

    def test_invalid_numbers_are_refused(self):
        from django.core.exceptions import ValidationError
        for bad in ["0911000000", "251911000000", "+25191100000", "+2519110000000", "+251811000000",
                    "+254711000000", "+251abc1000000", "0911 000 000"]:
            with self.assertRaises(ValidationError, msg=bad):
                self.check(bad)

    def test_admin_page_rejects_a_bad_number(self):
        self.client.force_login(User.objects.create_superuser("boss", password="x"))
        PaymentSettings.get()
        r = self.client.post("/admin/wallet/paymentsettings/1/change/", {"telebirr_number": "0911000000",
                             "account_name": "", "note_en": "", "note_am": ""})
        self.assertContains(r, "country code")
        self.assertEqual(PaymentSettings.get().telebirr_number, "")

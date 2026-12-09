import tempfile

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings

from accounts.models import Customer
from draws.announcements import AnnouncementError, send_announcement
from draws.models import Announcement, Notification

KEY = "test-key"
AUTH = {"HTTP_AUTHORIZATION": f"Bearer {KEY}"}


def make_customers(n=3, blocked=0):
    return [Customer.objects.create(telegram_id=500 + i, name=f"Person {i}", phone=f"+2519000000{i:02d}",
                                    language="am" if i == 0 else "en", is_blocked=i < blocked) for i in range(n)]


class SendTests(TestCase):
    def test_all_sends_to_every_unblocked_customer(self):
        make_customers(4, blocked=1)
        a = Announcement.objects.create(text_en="Hello", title_en="News")
        self.assertEqual(send_announcement(a.pk), 3)
        self.assertEqual(Notification.objects.filter(kind="announcement").count(), 3)
        a.refresh_from_db()
        self.assertEqual((a.is_sent, a.recipient_count), (True, 3))

    def test_selected_sends_only_to_chosen_customers(self):
        people = make_customers(3)
        a = Announcement.objects.create(text_en="Just you", audience="selected")
        a.recipients.add(people[1])
        send_announcement(a.pk)
        self.assertEqual(list(Notification.objects.values_list("customer_id", flat=True)), [people[1].id])

    def test_selected_with_nobody_is_refused(self):
        make_customers(2)
        a = Announcement.objects.create(text_en="x", audience="selected")
        with self.assertRaises(AnnouncementError):
            send_announcement(a.pk)
        self.assertFalse(Announcement.objects.get(pk=a.pk).is_sent)

    def test_cannot_be_sent_twice(self):
        make_customers(2)
        a = Announcement.objects.create(text_en="Hello")
        send_announcement(a.pk)
        with self.assertRaises(AnnouncementError):
            send_announcement(a.pk)
        self.assertEqual(Notification.objects.count(), 2)

    def test_amharic_falls_back_to_english(self):
        make_customers(1)
        a = Announcement.objects.create(text_en="Hello", title_en="Hi")
        send_announcement(a.pk)
        p = Notification.objects.get().payload
        self.assertEqual((p["text_am"], p["title_am"], p["image"], p["button"]), ("Hello", "Hi", None, None))


class ButtonValidationTests(TestCase):
    def check(self, **kw):
        Announcement(text_en="x", **kw).full_clean(exclude=["image"])

    def test_no_button_needs_nothing(self):
        self.check()

    def test_button_needs_a_label(self):
        with self.assertRaises(ValidationError):
            self.check(button="open_wallet")

    def test_url_button_needs_https_link(self):
        with self.assertRaises(ValidationError):
            self.check(button="url", button_label_en="Go", button_url="http://example.com")
        self.check(button="url", button_label_en="Go", button_url="https://example.com")

    def test_screen_button_must_not_have_a_link(self):
        with self.assertRaises(ValidationError):
            self.check(button="open_draws", button_label_en="Bid", button_url="https://example.com")


@override_settings(BOT_API_KEY=KEY, PUBLIC_BASE_URL="", MEDIA_ROOT=tempfile.mkdtemp())  # uploads go to a temp folder
class AnnouncementApiTests(TestCase):
    def test_bot_gets_photo_link_and_button(self):
        make_customers(1)
        photo = SimpleUploadedFile("promo.png", _png(), content_type="image/png")
        a = Announcement.objects.create(text_en="Sale", text_am="ቅናሽ", image=photo, button="open_draws",
                                        button_label_en="Bid now", button_label_am="ይጫረቱ")
        send_announcement(a.pk)
        row = self.client.get("/api/v1/notifications/pending", **AUTH).json()[0]
        self.assertEqual(row["kind"], "announcement")
        self.assertRegex(row["payload"]["image"], r"^http://testserver/media/announcements/.+\.jpg$")
        self.assertEqual(row["payload"]["button"], {"action": "open_draws", "label_en": "Bid now",
                                                    "label_am": "ይጫረቱ", "url": None})
        self.assertEqual((row["payload"]["text_en"], row["payload"]["text_am"]), ("Sale", "ቅናሽ"))

    def test_result_reporting_works_for_announcements(self):
        make_customers(1)
        a = Announcement.objects.create(text_en="Hello")
        send_announcement(a.pk)
        nid = self.client.get("/api/v1/notifications/pending", **AUTH).json()[0]["id"]
        r = self.client.post(f"/api/v1/notifications/{nid}/result", content_type="application/json",
                             data='{"outcome": "delivered"}', **AUTH)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(Notification.objects.get(pk=nid).status, "delivered")


def _png() -> bytes:
    from io import BytesIO

    from PIL import Image
    buf = BytesIO()
    Image.new("RGB", (4, 4), "red").save(buf, "PNG")
    return buf.getvalue()

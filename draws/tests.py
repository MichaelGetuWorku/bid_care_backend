import json
import tempfile
from datetime import timedelta
from decimal import Decimal
from io import BytesIO

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from PIL import Image

from accounts.models import Customer
from draws.images import optimize_image
from draws.models import Draw, Item
from draws.utils import mask_name, pick_language

KEY = "test-key"
AUTH = {"HTTP_AUTHORIZATION": f"Bearer {KEY}"}


def png_bytes(size=(3000, 2000), mode="RGBA"):
    buf = BytesIO()
    Image.new(mode, size, (200, 30, 90, 128) if mode == "RGBA" else (200, 30, 90)).save(buf, "PNG")
    return buf.getvalue()


class HelperTests(SimpleTestCase):
    def test_mask_name(self):
        self.assertEqual(mask_name("Selam Mekonnen"), "Selam M.")
        self.assertEqual(mask_name("Selam Mekonnen Tesfaye"), "Selam T.")
        self.assertEqual(mask_name("Selam"), "Selam")
        self.assertEqual(mask_name(""), "—")

    def test_pick_language(self):
        self.assertEqual(pick_language("am"), "am")
        self.assertEqual(pick_language("AM"), "am")
        self.assertEqual(pick_language(None, "am-ET,am;q=0.9"), "am")
        self.assertEqual(pick_language("fr", "fr-FR"), "en")
        self.assertEqual(pick_language(None, ""), "en")

    def test_optimize_image(self):
        data, name = optimize_image(SimpleUploadedFile("big.png", png_bytes(), "image/png"))
        img = Image.open(BytesIO(data))
        self.assertEqual((img.format, img.mode, max(img.size)), ("JPEG", "RGB", 1280))
        self.assertEqual(name, "big.jpg")


@override_settings(BOT_API_KEY=KEY)
class DrawApiTests(TestCase):
    def setUp(self):
        now = timezone.now()
        self.perfume = Item.objects.create(name_en="Perfume", name_am="ሽቶ", description_en="Nice", description_am="ጥሩ")
        self.lipstick = Item.objects.create(name_en="Lipstick", description_en="Red")  # no Amharic
        self.brush = Item.objects.create(name_en="Brush")
        mk = lambda item, **kw: Draw.objects.create(
            item=item, fee=Decimal("30"), draw_date=now + timedelta(days=2),
            is_published=True, **kw)
        self.later = mk(self.perfume)
        self.sooner = Draw.objects.create(item=self.lipstick, fee=Decimal("20"),
                                          draw_date=now + timedelta(days=1), is_published=True)
        self.draft = Draw.objects.create(item=self.brush, fee=Decimal("10"),
                                         draw_date=now + timedelta(days=3), is_published=False)
        self.expired = Draw.objects.create(item=self.brush, fee=Decimal("10"),
                                           draw_date=now - timedelta(hours=1), is_published=True)
        winner = Customer.objects.create(telegram_id=5, name="Selam Mekonnen", phone="+251911000005")
        self.old = Draw.objects.create(item=self.perfume, fee=Decimal("30"),
                                       draw_date=now - timedelta(days=3), is_published=True, winner=winner,
                                       winning_bid=Decimal("3.4"), announced_at=now - timedelta(days=2))
        self.older = Draw.objects.create(item=self.lipstick, fee=Decimal("20"),
                                         draw_date=now - timedelta(days=6), is_published=True, winner=winner,
                                         winning_bid=Decimal("1.93"), announced_at=now - timedelta(days=5))

    def get(self, path, **extra):
        return self.client.get(f"/api/v1/draws{path}", **{**AUTH, **extra})

    def test_requires_key(self):
        self.assertEqual(self.client.get("/api/v1/draws/open").status_code, 401)
        self.assertEqual(self.client.get("/api/v1/draws/past").status_code, 401)

    def test_open_lists_only_published_future_unannounced_soonest_first(self):
        data = self.get("/open").json()
        self.assertEqual([d["id"] for d in data], [self.sooner.id, self.later.id])
        first = data[0]
        self.assertEqual((first["title"], first["fee"], first["max_bid"]), ("Lipstick", "20.00", "100.00"))
        self.assertIsNone(first["image"])
        self.assertTrue(first["draw_date"])

    def test_language_and_fallback(self):
        en = {d["id"]: d for d in self.get("/open").json()}
        am = {d["id"]: d for d in self.get("/open?lang=am").json()}
        hdr = {d["id"]: d for d in self.get("/open", HTTP_ACCEPT_LANGUAGE="am").json()}
        self.assertEqual((en[self.later.id]["title"], en[self.later.id]["description"]), ("Perfume", "Nice"))
        self.assertEqual((am[self.later.id]["title"], am[self.later.id]["description"]), ("ሽቶ", "ጥሩ"))
        self.assertEqual(hdr[self.later.id]["title"], "ሽቶ")
        self.assertEqual(am[self.sooner.id]["title"], "Lipstick")  # no Amharic -> English

    def test_past_lists_announced_newest_first_with_masked_winner(self):
        data = self.get("/past").json()
        self.assertEqual([d["id"] for d in data], [self.old.id, self.older.id])
        self.assertEqual((data[0]["winner"], data[0]["winning_bid"], data[0]["bids_count"]), ("Selam M.", "3.40", 0))
        self.assertEqual(self.get("/past?lang=am").json()[0]["title"], "ሽቶ")

    def test_photo_upload_is_resized_and_url_is_absolute(self):
        with tempfile.TemporaryDirectory() as tmp, override_settings(MEDIA_ROOT=tmp):
            item = Item.objects.create(name_en="With photo",
                                       image=SimpleUploadedFile("photo.png", png_bytes(), "image/png"))
            self.assertTrue(item.image.name.endswith(".jpg"))
            self.assertLessEqual(max(Image.open(item.image.path).size), 1280)
            Draw.objects.create(item=item, fee=Decimal("5"),
                                draw_date=timezone.now() + timedelta(hours=5), is_published=True)
            urls = [d["image"] for d in self.get("/open").json() if d["title"] == "With photo"]
            self.assertTrue(urls[0].startswith("http://testserver/media/items/"))


class DrawValidationTests(TestCase):
    def test_result_fields_must_be_filled_together(self):
        item = Item.objects.create(name_en="X")
        draw = Draw(item=item, fee=Decimal("1"), draw_date=timezone.now(),
                    winning_bid=Decimal("2"))
        with self.assertRaises(ValidationError):
            draw.full_clean()

    def test_negative_fee_and_winning_bid_above_max(self):
        item = Item.objects.create(name_en="Y")
        with self.assertRaises(ValidationError):
            Draw(item=item, fee=Decimal("-1"), draw_date=timezone.now()).full_clean()
        winner = Customer.objects.create(telegram_id=9, name="A B", phone="+251911000009")
        with self.assertRaises(ValidationError):
            Draw(item=item, fee=Decimal("1"), draw_date=timezone.now(), winner=winner,
                 winning_bid=Decimal("101"), announced_at=timezone.now()).full_clean()

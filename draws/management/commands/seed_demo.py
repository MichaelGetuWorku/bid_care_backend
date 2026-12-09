"""Fill the database with demo cosmetics items and draws (with photos).

    python manage.py seed_demo            # add the demo data (safe to run twice)
    python manage.py seed_demo --clear    # remove it again

Amharic texts are drafts: have a native speaker review them.
"""
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from django.core.files import File
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from accounts.models import Customer
from draws.models import Draw, Item

TZ = ZoneInfo("Africa/Addis_Ababa")
IMAGES = Path(__file__).resolve().parents[2] / "demo_images"
DEMO_ID_BASE = 9_000_000_000  # demo customers use Telegram ids from here up

# (image, English name, Amharic name, English description, Amharic description)
ITEMS = {
    "1001": ("Luxury Perfume 100 ml", "ቅንጡ ሽቶ 100 ሚሊ",
             "Eau de parfum with floral and woody notes. Long-lasting, 100 ml bottle.",
             "የአበባና የእንጨት መዓዛ ያለው ዘላቂ ሽቶ፣ 100 ሚሊ ጠርሙስ።"),
    "1002": ("Lipstick Collection", "የከንፈር ቀለም ስብስብ",
             "Set of 6 long-wear matte lipsticks in everyday and statement shades.",
             "ለዕለት ተዕለትና ለልዩ ጊዜ የሚሆኑ 6 ዘላቂ ማት የከንፈር ቀለሞች።"),
    "1003": ("Eyeshadow Palette Pro", "የዓይን ቀለም ፓሌት",
             "12 highly pigmented matte and shimmer shades.",
             "12 ደማቅ ማት እና ብልጭልጭ የዓይን ቀለሞች።"),
    "1004": ("Skincare Glow Set", "የቆዳ እንክብካቤ ስብስብ",
             "Cleanser, brightening serum and moisturizer for glowing skin.",
             "ቆዳን የሚያበራ ማጽጃ፣ ሴረም እና እርጥበት ክሬም።"),
    "1005": ("Makeup Brush Set", "የሜካፕ ብሩሽ ስብስብ",
             "12 soft synthetic brushes for face and eyes, with travel case.",
             "ለፊትና ለዓይን የሚሆኑ 12 ለስላሳ ብሩሾች፣ ከመያዣ ቦርሳ ጋር።"),
    "2001": ("Nail Polish Collection", "የጥፍር ቀለም ስብስብ",
             "8 gel-finish nail polishes in trending colors.", "በወቅታዊ ቀለሞች የተዘጋጁ 8 የጥፍር ቀለሞች።"),
    "2002": ("Vitamin C Face Serum", "ቫይታሚን ሲ የፊት ሴረም",
             "30 ml brightening serum duo.", "30 ሚሊ ፊትን የሚያበራ ሴረም።"),
    "2003": ("Beauty Gift Hamper", "የውበት ስጦታ ሳጥን",
             "Makeup and skincare essentials in a gift box.", "የሜካፕና የቆዳ እንክብካቤ ምርቶች በስጦታ ሳጥን።"),
    "2004": ("Compact Powder & Mirror", "የፊት ፓውደር ከመስታወት ጋር",
             "Matte finish compact powder, travel size.", "ማት ፓውደር ከመስታወት ጋር፣ ለጉዞ የሚሆን።"),
}
# image, days from now, hour (Addis time), fee, (unused: the bid range is fixed 0.01-100)
OPEN = [("1001", 2, 18, 30, 12000), ("1002", 1, 20, 20, 4500), ("1003", 5, 15, 25, 6000),
        ("1004", 12, 12, 40, 15000), ("1005", 1, 9, 15, 3500)]
# image, days ago, hour, fee, highest bid, winner name, winning bid
PAST = [("2001", 2, 18, 20, 5000, "Selam Mekonnen", "3.47"), ("2002", 5, 20, 25, 6000, "Hanna Tesfaye", "1.93"),
        ("2003", 9, 15, 50, 25000, "Meron Alemu", "8.25"), ("2004", 14, 12, 15, 4000, "Rahel Bekele", "5.61")]


def at(days: int, hour: int):
    return (timezone.now() + timedelta(days=days)).astimezone(TZ).replace(hour=hour, minute=0, second=0, microsecond=0)


class Command(BaseCommand):
    help = "Add (or --clear) demo cosmetics items and draws."

    def add_arguments(self, parser):
        parser.add_argument("--clear", action="store_true", help="Remove the demo data instead of adding it.")

    @transaction.atomic
    def handle(self, *args, **opts):
        names = [v[0] for v in ITEMS.values()]
        if opts["clear"]:
            Draw.objects.filter(item__name_en__in=names).delete()
            Item.objects.filter(name_en__in=names).delete()
            Customer.objects.filter(telegram_id__gte=DEMO_ID_BASE).delete()
            self.stdout.write(self.style.SUCCESS("Demo data removed."))
            return

        items = {}
        for key, (en, am, desc_en, desc_am) in ITEMS.items():
            item, created = Item.objects.get_or_create(
                name_en=en, defaults={"name_am": am, "description_en": desc_en, "description_am": desc_am})
            if created:
                with open(IMAGES / f"{key}.jpg", "rb") as f:
                    item.image.save(f"{key}.jpg", File(f), save=True)
            items[key] = item

        made = 0
        for key, days, hour, fee, top in OPEN:
            if not items[key].draws.exists():
                Draw.objects.create(item=items[key], fee=Decimal(fee),
                                    draw_date=at(days, hour), is_published=True)
                made += 1
        for n, (key, ago, hour, fee, top, winner, bid) in enumerate(PAST, start=1):
            if not items[key].draws.exists():
                customer, _ = Customer.objects.get_or_create(
                    telegram_id=DEMO_ID_BASE + n,
                    defaults={"name": winner, "phone": f"+2519000000{n:02d}", "username": f"demo{n}"})
                announced = at(-ago, hour)
                Draw.objects.create(item=items[key], fee=Decimal(fee),
                                    draw_date=announced - timedelta(hours=1), is_published=True,
                                    winner=customer, winning_bid=Decimal(bid), announced_at=announced)
                made += 1
        self.stdout.write(self.style.SUCCESS(f"Demo data ready ({len(items)} items, {made} new draws)."))

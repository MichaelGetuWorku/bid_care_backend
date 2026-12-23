import tempfile
from datetime import timedelta
from decimal import Decimal

from django.test import TestCase, override_settings
from django.utils import timezone

from accounts.models import Customer
from draws.locking import announce_locked_draws, lock_draw
from draws.models import Bid, Draw, Item, Notification
from draws.pdfs import build_pdf
from draws.ranking import mask_phone, participants, ranking
from draws.services import BidError, place_bid
from draws.settlement import settle_draw
from draws.test_settlement import AUTH, KEY
from wallet.services import credit


class Base(TestCase):
    def make(self, minutes_to_draw, **kw):
        item = Item.objects.get_or_create(name_en="Perfume", name_am="ሽቶ")[0]
        return Draw.objects.create(item=item, fee=Decimal("30"), is_published=True,
                                   draw_date=timezone.now() + timedelta(minutes=minutes_to_draw), **kw)

    def person(self, n, name=None):
        return Customer.objects.create(telegram_id=3000 + n, name=name or f"Person{n} Family", phone=f"+25191234567{n}")

    def bid(self, draw, who, amount):
        return Bid.objects.create(customer=who, draw=draw, amount=Decimal(str(amount)), fee=Decimal("0"))


class CutoffTests(Base):
    def test_bidding_stops_30_minutes_before_the_draw(self):
        c = self.person(1)
        credit(c, Decimal("500"))
        late, early = self.make(29), self.make(31)
        with self.assertRaises(BidError) as e:
            place_bid(telegram_id=c.telegram_id, draw_id=late.id, amount_text="5")
        self.assertEqual(e.exception.code, "DRAW_CLOSED")
        place_bid(telegram_id=c.telegram_id, draw_id=early.id, amount_text="5")

    def test_phase_and_listing_follow_the_cutoff(self):
        late, early = self.make(29), self.make(31)
        self.assertEqual((late.phase, early.phase), ("closed", "open"))
        with override_settings(BOT_API_KEY=KEY):
            ids = [d["id"] for d in self.client.get("/api/v1/draws/open", **AUTH).json()]
        self.assertEqual(ids, [early.id])

    def test_the_cutoff_can_be_changed(self):
        draw = self.make(45)
        with override_settings(BID_CUTOFF_MINUTES=60):
            self.assertFalse(draw.bidding_open)
        self.assertTrue(draw.bidding_open)


class LockTests(Base):
    def test_everyone_who_bid_is_told_once(self):
        draw = self.make(20)
        people = [self.person(i) for i in range(3)]
        for i, p in enumerate(people):
            self.bid(draw, p, i + 1)
        self.person(9)  # did not bid: gets nothing
        self.assertEqual(announce_locked_draws(), {draw.id: 3})
        self.assertEqual(Notification.objects.filter(kind="bids_closed").count(), 3)
        n = Notification.objects.filter(kind="bids_closed").first()
        self.assertEqual((n.payload["pdf"], n.payload["draw_id"], n.payload["bidders"]), ("locked", draw.id, 3))
        self.assertEqual(announce_locked_draws(), {})  # a second run sends nothing
        self.assertEqual(Notification.objects.count(), 3)

    def test_not_before_the_cutoff(self):
        draw = self.make(120)
        self.bid(draw, self.person(1), 5)
        self.assertEqual(lock_draw(draw.id), 0)
        self.assertEqual(Notification.objects.count(), 0)

    def test_an_extended_draw_announces_again_next_round(self):
        draw = self.make(20)
        self.bid(draw, self.person(1), 5)
        self.bid(draw, self.person(2), 5)  # nobody unique
        announce_locked_draws()
        Draw.objects.filter(pk=draw.pk).update(draw_date=timezone.now() - timedelta(minutes=1))
        self.assertEqual(settle_draw(draw.id).outcome, "extended")
        draw.refresh_from_db()
        self.assertIsNone(draw.lock_notified_at)
        self.assertTrue(draw.bidding_open)

    def test_result_messages_carry_the_ranking_pdf(self):
        draw = self.make(-5)
        for i, a in enumerate([2, 2, 4]):
            self.bid(draw, self.person(i), a)
        settle_draw(draw.id)
        for n in Notification.objects.filter(kind__in=["won", "lost"]):
            self.assertEqual((n.payload["pdf"], n.payload["draw_id"]), ("result", draw.id))


class RankingTests(Base):
    def test_phone_is_hidden_in_the_middle(self):
        self.assertEqual(mask_phone("+251940123450"), "+251940****0")
        self.assertEqual(mask_phone("123"), "123")

    def test_participants_hide_amounts(self):
        draw = self.make(20)
        self.bid(draw, self.person(1, "Selam Mekonnen"), 7)
        row = participants(draw)[0]
        self.assertEqual((row["name"], row["phone"], row["amount"]), ("Selam M.", "+251912****1", "**.**"))

    def test_ranking_puts_the_winner_first_then_other_unique_then_shared(self):
        draw = self.make(-5)
        for i, a in enumerate([2, 2, 4, 5, 5, 9]):
            self.bid(draw, self.person(i), a)
        settle_draw(draw.id)
        draw.refresh_from_db()
        rows = ranking(draw)
        self.assertEqual([(r["amount"], r["status"]) for r in rows],
                         [("4.00", "winner"), ("9.00", "unique"), ("2.00", "shared"), ("2.00", "shared"),
                          ("5.00", "shared"), ("5.00", "shared")])
        self.assertEqual([r["rank"] for r in rows], [1, 2, 3, 4, 5, 6])


@override_settings(BOT_API_KEY=KEY, MEDIA_ROOT=tempfile.mkdtemp())
class PdfTests(Base):
    def test_pdfs_are_valid_and_hide_what_they_should(self):
        draw = self.make(20)
        self.bid(draw, self.person(1, "Selam Mekonnen"), 7)
        for lang in ("en", "am"):
            self.assertTrue(build_pdf(draw, "locked", lang).startswith(b"%PDF"))
        Draw.objects.filter(pk=draw.pk).update(draw_date=timezone.now() - timedelta(minutes=1))
        settle_draw(draw.id)
        draw.refresh_from_db()
        self.assertTrue(build_pdf(draw, "result", "en").startswith(b"%PDF"))

    def test_endpoint_rules(self):
        open_draw, locked = self.make(120), self.make(20)
        self.bid(locked, self.person(1), 5)
        get = lambda i, stage: self.client.get(f"/api/v1/draws/{i}/bids-pdf?stage={stage}", **AUTH)
        self.assertEqual(get(open_draw.id, "locked").status_code, 409)   # bidding still open
        self.assertEqual(get(locked.id, "result").status_code, 409)      # no result yet
        r = get(locked.id, "locked")
        self.assertEqual((r.status_code, r["Content-Type"]), (200, "application/pdf"))
        self.assertEqual(get(999, "locked").status_code, 404)
        self.assertEqual(self.client.get(f"/api/v1/draws/{locked.id}/bids-pdf").status_code, 401)  # needs the bot key


class PublicResultsTests(Base):
    def test_anyone_can_read_results_without_signing_in(self):
        draw = self.make(-5)
        for i, a in enumerate([2, 2, 4]):
            self.bid(draw, self.person(i, f"Name{i} Family"), a)
        pending = self.make(120)
        settle_draw(draw.id)
        rows = self.client.get("/api/v1/web/results").json()
        self.assertEqual([(r["id"], r["winner"], r["winning_bid"], r["bids_count"]) for r in rows], [(draw.id, "Name2 F.", "4.00", 3)])
        detail = self.client.get(f"/api/v1/web/results/{draw.id}").json()
        self.assertEqual([(r["rank"], r["amount"], r["status"]) for r in detail["rows"]],
                         [(1, "4.00", "winner"), (2, "2.00", "shared"), (3, "2.00", "shared")])
        self.assertEqual(detail["rows"][0]["phone"], "+251912****2")
        self.assertEqual(self.client.get(f"/api/v1/web/results/{pending.id}").status_code, 404)


class MultiBidResultTests(Base):
    def test_one_message_per_person_and_only_the_winning_bid_wins(self):
        draw = self.make(-5)
        a, b = self.person(1), self.person(2)
        for who, amounts in ((a, [2, 4, 7]), (b, [2, 9])):
            for x in amounts:
                self.bid(draw, who, x)
        settle_draw(draw.id)
        draw.refresh_from_db()
        self.assertEqual((draw.winner, draw.winning_bid), (a, Decimal("4.00")))
        notes = list(Notification.objects.order_by("kind").values_list("kind", "customer_id"))
        self.assertEqual(notes, [("lost", b.id), ("won", a.id)])
        self.assertEqual(Notification.objects.get(kind="lost").payload["your_bid"], "2.00, 9.00")
        self.assertEqual([r["status"] for r in ranking(draw)], ["winner", "unique", "unique", "shared", "shared"])

    def test_the_closing_list_is_sent_once_per_person(self):
        draw = self.make(20)
        who = self.person(1)
        for x in (1, 2, 3):
            self.bid(draw, who, x)
        self.assertEqual(announce_locked_draws(), {draw.id: 1})
        self.assertEqual(Notification.objects.get().payload["bidders"], 1)
        self.assertEqual(len(participants(draw)), 3)  # but the list shows every bid

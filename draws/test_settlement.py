import json
from datetime import timedelta
from decimal import Decimal
from io import StringIO

from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from accounts.models import Customer
from draws.models import Bid, Draw, Item, Notification, Order
from draws.settlement import settle_draw, settle_due_draws

KEY = "test-key"
AUTH = {"HTTP_AUTHORIZATION": f"Bearer {KEY}"}


class SettlementBase(TestCase):
    def setUp(self):
        self.item = Item.objects.create(name_en="Perfume", name_am="ሽቶ")
        self.draw = self.make_draw()

    def make_draw(self, hours_ago=1, **kw):
        return Draw.objects.create(item=self.item, fee=Decimal("30"), is_published=True,
                                   draw_date=timezone.now() - timedelta(hours=hours_ago), **kw)

    def bidders(self, amounts, draw=None):
        draw = draw or self.draw
        made = []
        for n, amount in enumerate(amounts):
            c = Customer.objects.create(telegram_id=1000 + Customer.objects.count(), name=f"Person {n} Name",
                                        phone=f"+2519{Customer.objects.count():08d}", language="am" if n == 0 else "en")
            Bid.objects.create(customer=c, draw=draw, amount=Decimal(str(amount)), fee=Decimal("0"))
            made.append(c)
        return made


class SettleTests(SettlementBase):
    def test_how_it_works_example_2_2_4_5_5_means_4_wins(self):
        people = self.bidders([2, 2, 4, 5, 5])
        r = settle_draw(self.draw.id)
        self.assertEqual((r.outcome, r.winner, r.amount), ("won", people[2], Decimal("4.00")))
        self.draw.refresh_from_db()
        self.assertEqual((self.draw.winner, self.draw.winning_bid), (people[2], Decimal("4.00")))
        self.assertIsNotNone(self.draw.announced_at)

    def test_lowest_unique_ignores_lower_duplicates(self):
        people = self.bidders(["0.01", "0.01", "0.02", "0.02", "0.03"])
        self.assertEqual(settle_draw(self.draw.id).winner, people[4])

    def test_winner_gets_an_order_and_everyone_a_message(self):
        people = self.bidders([2, 2, 4, 5, 5])
        settle_draw(self.draw.id)
        order = Order.objects.get()
        self.assertEqual((order.customer, order.amount_due, order.status), (people[2], Decimal("4.00"), "pending"))
        won = Notification.objects.get(kind="won")
        self.assertEqual((won.customer, won.payload["amount"], won.payload["title_am"]), (people[2], "4.00", "ሽቶ"))
        lost = Notification.objects.filter(kind="lost")
        self.assertEqual(lost.count(), 4)
        self.assertEqual({n.payload["winning_bid"] for n in lost}, {"4.00"})
        self.assertEqual({n.customer_id for n in Notification.objects.all()}, {p.id for p in people})

    def test_no_unique_bid_extends_the_draw_keeping_bids(self):
        self.bidders([2, 2, 3, 3])
        before = self.draw.draw_date
        r = settle_draw(self.draw.id)
        self.assertEqual(r.outcome, "extended")
        self.draw.refresh_from_db()
        self.assertEqual(self.draw.draw_date, before + timedelta(hours=24))
        self.assertEqual((self.draw.extensions, self.draw.announced_at, self.draw.winner), (1, None, None))
        self.assertEqual(Bid.objects.count(), 4)
        self.assertEqual(Order.objects.count(), 0)
        self.assertEqual(Notification.objects.filter(kind="extended").count(), 4)
        self.assertEqual(Notification.objects.first().payload["new_date"], self.draw.draw_date.isoformat())

    def test_no_bids_at_all_extends_without_messages(self):
        self.assertEqual(settle_draw(self.draw.id).outcome, "extended")
        self.draw.refresh_from_db()
        self.assertEqual(self.draw.extensions, 1)
        self.assertEqual(Notification.objects.count(), 0)

    def test_extension_message_is_sent_only_the_first_time(self):
        self.bidders([2, 2])
        settle_draw(self.draw.id)
        Draw.objects.filter(pk=self.draw.pk).update(draw_date=timezone.now() - timedelta(minutes=1))
        self.assertEqual(settle_draw(self.draw.id).outcome, "extended")
        self.assertEqual(Draw.objects.get(pk=self.draw.pk).extensions, 2)
        self.assertEqual(Notification.objects.filter(kind="extended").count(), 2)  # not 4

    def test_extended_draw_can_be_won_by_a_late_bidder(self):
        self.bidders([2, 2])
        settle_draw(self.draw.id)
        late = Customer.objects.create(telegram_id=7777, name="Late Comer", phone="+251977777777")
        Bid.objects.create(customer=late, draw=self.draw, amount=Decimal("7"), fee=Decimal("0"))
        Draw.objects.filter(pk=self.draw.pk).update(draw_date=timezone.now() - timedelta(minutes=1))
        r = settle_draw(self.draw.id)
        self.assertEqual((r.outcome, r.winner, r.amount), ("won", late, Decimal("7.00")))

    def test_missed_rounds_are_skipped_when_the_job_was_down(self):
        Draw.objects.filter(pk=self.draw.pk).update(draw_date=timezone.now() - timedelta(days=3, hours=2))
        settle_draw(self.draw.id)
        self.draw.refresh_from_db()
        self.assertGreater(self.draw.draw_date, timezone.now())
        self.assertLessEqual(self.draw.draw_date, timezone.now() + timedelta(hours=24))
        self.assertEqual(self.draw.extensions, 1)  # one extension, not one per missed day

    def test_settling_twice_changes_nothing(self):
        self.bidders([2, 2, 4])
        settle_draw(self.draw.id)
        self.assertEqual(settle_draw(self.draw.id).outcome, "skipped")
        self.assertEqual((Order.objects.count(), Notification.objects.count()), (1, 3))

    def test_not_due_draft_and_missing_draws_are_skipped(self):
        future = Draw.objects.create(item=self.item, fee=Decimal("1"), is_published=True,
                                     draw_date=timezone.now() + timedelta(hours=1))
        draft = Draw.objects.create(item=self.item, fee=Decimal("1"), is_published=False,
                                    draw_date=timezone.now() - timedelta(hours=1))
        for draw_id in (future.id, draft.id, 99999):
            self.assertEqual(settle_draw(draw_id).outcome, "skipped")

    def test_settle_due_draws_and_the_command(self):
        self.bidders([5])
        other = self.make_draw(hours_ago=2)
        self.assertEqual({r.outcome for r in settle_due_draws()}, {"won", "extended"})
        out = StringIO()
        call_command("settle_draws", stdout=out)
        self.assertIn("Nothing to settle", out.getvalue())
        self.assertIsNotNone(Draw.objects.get(pk=self.draw.pk).announced_at)
        self.assertEqual(Draw.objects.get(pk=other.pk).extensions, 1)

    @override_settings(DRAW_EXTENSION_HOURS=6)
    def test_extension_length_is_configurable(self):
        before = self.draw.draw_date
        settle_draw(self.draw.id)
        self.assertEqual(Draw.objects.get(pk=self.draw.pk).draw_date, before + timedelta(hours=6))


@override_settings(BOT_API_KEY=KEY)
class NotificationApiTests(SettlementBase):
    def setUp(self):
        super().setUp()
        self.people = self.bidders([2, 2, 4])
        settle_draw(self.draw.id)

    def get(self, path):
        return self.client.get(f"/api/v1{path}", **AUTH)

    def result(self, notification_id, outcome, error=""):
        return self.client.post(f"/api/v1/notifications/{notification_id}/result", content_type="application/json",
                                data=json.dumps({"outcome": outcome, "error": error}), **AUTH)

    def test_requires_key(self):
        self.assertEqual(self.client.get("/api/v1/notifications/pending").status_code, 401)

    def test_pending_returns_messages_with_language_and_is_claimed(self):
        rows = self.get("/notifications/pending").json()
        self.assertEqual(len(rows), 3)
        won = next(r for r in rows if r["kind"] == "won")
        self.assertEqual((won["telegram_id"], won["language"], won["payload"]["amount"]),
                         (self.people[2].telegram_id, "en", "4.00"))
        self.assertEqual({r["language"] for r in rows}, {"am", "en"})
        self.assertEqual(self.get("/notifications/pending").json(), [])     # claimed: not offered again yet

    def test_claim_expires_so_a_lost_report_is_retried(self):
        self.get("/notifications/pending")
        Notification.objects.update(claimed_at=timezone.now() - timedelta(minutes=6))
        self.assertEqual(len(self.get("/notifications/pending").json()), 3)

    def test_delivered_is_final_and_idempotent(self):
        first = self.get("/notifications/pending").json()[0]["id"]
        self.assertEqual(self.result(first, "delivered").json(), {"ok": True})
        self.assertEqual(self.result(first, "failed", "late").json(), {"ok": True})   # ignored
        n = Notification.objects.get(pk=first)
        self.assertEqual((n.status, n.failed_at), ("delivered", None))
        Notification.objects.update(claimed_at=None)
        self.assertEqual(len(self.get("/notifications/pending").json()), 2)

    def test_failed_is_never_retried(self):
        first = self.get("/notifications/pending").json()[0]["id"]
        self.result(first, "failed", "Forbidden: bot was blocked by the user")
        n = Notification.objects.get(pk=first)
        self.assertEqual((n.status, n.last_error), ("failed", "Forbidden: bot was blocked by the user"))
        Notification.objects.update(claimed_at=None)
        self.assertNotIn(first, [r["id"] for r in self.get("/notifications/pending").json()])

    def test_retry_comes_back_then_gives_up_after_five_attempts(self):
        nid = self.get("/notifications/pending").json()[0]["id"]
        for attempt in range(1, 5):
            self.result(nid, "retry", "network")
            self.assertEqual(Notification.objects.get(pk=nid).status, "pending")
            self.assertIn(nid, [r["id"] for r in self.get("/notifications/pending").json()])
        self.result(nid, "retry", "network")                                           # the 5th
        self.assertEqual(Notification.objects.get(pk=nid).status, "failed")

    def test_unknown_notification(self):
        self.assertEqual(self.result(99999, "delivered").json()["code"], "NOTIFICATION_NOT_FOUND")

    def test_my_orders_endpoint(self):
        winner = self.people[2]
        rows = self.get(f"/customers/{winner.telegram_id}/orders?lang=am").json()
        self.assertEqual((len(rows), rows[0]["title"], rows[0]["amount_due"], rows[0]["status"]),
                         (1, "ሽቶ", "4.00", "pending"))
        self.assertEqual(self.get(f"/customers/{self.people[0].telegram_id}/orders").json(), [])

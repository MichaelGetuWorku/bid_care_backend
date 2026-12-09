"""Simulate OTHER bidders on a draw, so you can test settlement with just your own Telegram account.

    python manage.py demo_bids 3 2 2 4 5 5     # draw #3 gets five fake bidders: 2, 2, 4, 5, 5 ETB
    python manage.py demo_bids --clear         # remove all fake bidders and their bids

Then bid yourself from the bot (say 3 or 4) and settle the draw. Fake bidders pay no fee.
"""
from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from accounts.models import Customer
from draws.constants import BID_MAX, BID_MIN
from draws.models import Bid, Draw
from draws.utils import parse_amount

BASE = 9_100_000_000  # fake bidders use Telegram ids from here up


class Command(BaseCommand):
    help = "Add fake bidders to a draw (for testing), or remove them all with --clear."

    def add_arguments(self, parser):
        parser.add_argument("draw_id", nargs="?", type=int)
        parser.add_argument("amounts", nargs="*", help="One fake bidder per amount, e.g. 2 2 4 5 5")
        parser.add_argument("--clear", action="store_true", help="Remove every fake bidder and their bids.")

    @transaction.atomic
    def handle(self, *args, **opts):
        fakes = Customer.objects.filter(telegram_id__gte=BASE)
        if opts["clear"]:
            bids = Bid.objects.filter(customer__in=fakes).delete()[0]
            people = fakes.delete()[0]
            self.stdout.write(self.style.SUCCESS(f"Removed {people} fake bidder(s) and their bids ({bids})."))
            return
        if not opts["draw_id"] or not opts["amounts"]:
            raise CommandError("Usage: demo_bids <draw_id> <amount> [<amount> ...]   or   demo_bids --clear")
        draw = Draw.objects.filter(pk=opts["draw_id"]).first()
        if not draw:
            raise CommandError(f"There is no draw #{opts['draw_id']}.")
        for raw in opts["amounts"]:
            amount = parse_amount(raw)
            if amount is None or not (BID_MIN <= amount <= BID_MAX):
                raise CommandError(f"Bad amount {raw!r}: use 0.01 to 100 with at most 2 decimals.")
            n = Customer.objects.filter(telegram_id__gte=BASE).count() + 1
            customer = Customer.objects.create(telegram_id=BASE + n, name=f"Demo Bidder{n}", phone=f"+2519100{n:05d}",
                                               username=f"demobidder{n}")
            Bid.objects.create(customer=customer, draw=draw, amount=amount, fee=Decimal("0"))
            self.stdout.write(f"  {customer.name} bid {amount}")
        self.stdout.write(self.style.SUCCESS(f"Added {len(opts['amounts'])} fake bidder(s) to: {draw}"))

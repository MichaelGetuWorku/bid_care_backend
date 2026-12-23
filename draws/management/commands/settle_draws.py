"""Close draws whose time has come: pick the lowest unique bid, or extend the draw.

    python manage.py settle_draws              # once
    python manage.py settle_draws --loop 30    # keep running, check every 30 seconds

In production run it every minute (cron / systemd timer / process manager).
"""
import logging
import time

from django.core.management.base import BaseCommand
from django.utils import timezone

from draws.locking import announce_locked_draws
from draws.settlement import settle_draw
from draws.models import Draw

log = logging.getLogger("bidcare.settle")


class Command(BaseCommand):
    help = "Settle draws that have reached their draw date."

    def add_arguments(self, parser):
        parser.add_argument("--loop", type=int, metavar="SECONDS", default=0,
                            help="Keep running and check again every SECONDS seconds.")

    def run_once(self) -> int:
        for draw_id, n in announce_locked_draws().items():  # bidding closed: queue the bidders list
            self.stdout.write(f"Draw {draw_id}: bidding closed, list queued for {n} bidder(s)")
        ids = list(Draw.objects.filter(is_published=True, announced_at__isnull=True, draw_date__lte=timezone.now())
                   .order_by("draw_date").values_list("id", flat=True))
        done = 0
        for draw_id in ids:
            try:  # one broken draw must not stop the others
                r = settle_draw(draw_id)
            except Exception:
                log.exception("Could not settle draw %s", draw_id)
                self.stderr.write(self.style.ERROR(f"Draw {draw_id}: failed (see log)"))
                continue
            if r.outcome == "won":
                done += 1
                self.stdout.write(self.style.SUCCESS(
                    f"Draw {r.draw_id}: WON by {r.winner} with {r.amount} ETB ({r.notified} message(s) queued)"))
            elif r.outcome == "extended":
                done += 1
                self.stdout.write(self.style.WARNING(
                    f"Draw {r.draw_id}: no unique bid, extended to {timezone.localtime(r.new_date):%Y-%m-%d %H:%M} "
                    f"({r.notified} message(s) queued)"))
        return done

    def handle(self, *args, **opts):
        if not opts["loop"]:
            n = self.run_once()
            if not n:
                self.stdout.write("Nothing to settle.")
            return
        self.stdout.write(f"Checking every {opts['loop']}s. Press Ctrl+C to stop.")
        try:
            while True:
                self.run_once()
                time.sleep(opts["loop"])
        except KeyboardInterrupt:
            self.stdout.write("Stopped.")

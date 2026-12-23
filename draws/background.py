"""Runs the draw-settlement job inside `runserver`, for development.

With DEBUG=1, `python manage.py runserver` also settles due draws every SETTLER_INTERVAL seconds, so
you only need ONE terminal (or one PyCharm "Django server" button). In production run
`python manage.py settle_draws` from cron/a timer instead (a web server may have several workers).
Settling is safe to run from several places at once: each draw is settled exactly once.
"""
import logging
import threading

log = logging.getLogger("bidcare.settler")


def should_start(argv: list, environ: dict, enabled: bool) -> bool:
    """Start only for `runserver`, and only once. The auto-reloader runs the server twice (a watcher
    and the real server, marked RUN_MAIN=true); we start in the real one."""
    if not enabled or "runserver" not in argv:
        return False
    return environ.get("RUN_MAIN") == "true" or "--noreload" in argv


def run_loop(settle, interval: float, stop: threading.Event, close=lambda: None) -> None:
    """Call settle() every `interval` seconds until `stop` is set. An error never ends the loop
    (for example the tables don't exist yet before the first `migrate`)."""
    while not stop.is_set():
        try:
            for r in settle():
                log.info("Draw %s: %s%s", r.draw_id, r.outcome.upper(),
                         f" (winner {r.winner}, {r.amount} ETB)" if r.outcome == "won" else "")
        except Exception as e:
            log.warning("Draw settlement could not run yet: %s", e)
        finally:
            close()
        stop.wait(interval)


def start(interval: float) -> threading.Event:
    """Start the background thread. Returns the Event that stops it."""
    stop = threading.Event()

    def settle():
        from .locking import announce_locked_draws  # imported late: Django must be fully loaded
        from .settlement import settle_due_draws
        for draw_id, n in announce_locked_draws().items():  # bidding just closed: send the bidders list
            log.info("Draw %s: bidding closed, list queued for %s bidder(s)", draw_id, n)
        return settle_due_draws()

    def close():
        from django.db import close_old_connections
        close_old_connections()  # each thread has its own database connection

    def work():
        if not stop.wait(3):  # let the server finish starting first
            run_loop(settle, interval, stop, close)

    threading.Thread(target=work, daemon=True, name="draw-settler").start()
    log.info("Draw settlement runs inside this server, every %ss (set RUN_SETTLER_WITH_SERVER=0 to turn off).", interval)
    return stop

import threading
from types import SimpleNamespace

from django.test import SimpleTestCase

from draws.background import run_loop, should_start


class BackgroundSettlerTests(SimpleTestCase):
    def test_starts_only_for_runserver_and_only_once(self):
        run = ["manage.py", "runserver"]
        self.assertTrue(should_start(run, {"RUN_MAIN": "true"}, True))        # the real server process
        self.assertFalse(should_start(run, {}, True))                         # the auto-reload watcher
        self.assertTrue(should_start(run + ["--noreload"], {}, True))
        self.assertFalse(should_start(["manage.py", "migrate"], {"RUN_MAIN": "true"}, True))
        self.assertFalse(should_start(["manage.py", "test"], {}, True))
        self.assertFalse(should_start(run, {"RUN_MAIN": "true"}, False))      # switched off

    def test_loop_keeps_going_after_errors_and_stops_on_request(self):
        stop = threading.Event()
        calls = {"settle": 0, "closed": 0}

        def settle():
            calls["settle"] += 1
            if calls["settle"] == 1:
                raise RuntimeError("tables are not created yet")
            if calls["settle"] == 3:
                stop.set()
            return [SimpleNamespace(draw_id=1, outcome="won", winner="A", amount="4.00")]

        def close():
            calls["closed"] += 1

        run_loop(settle, 0.01, stop, close=close)
        self.assertEqual(calls["settle"], 3)                 # survived the first error and kept going
        self.assertEqual(calls["closed"], 3)                 # closes the DB connection every round

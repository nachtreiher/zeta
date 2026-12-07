"""Coupons: redeem 700 (Lobby_Static_Coupon), the coupon-menu window 213, coupons in events.json."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lz.app import App  # noqa: E402
from lz.db import DB  # noqa: E402
from lz.events import Events  # noqa: E402
from tests.test_events import MONDAY_EVENING, at_kst, col  # noqa: E402
from tests.test_flow import GD, Client, create_character  # noqa: E402

COUPONS = {"coupons": [
    {"code": "WELCOME26", "reward": [3, 10], "always": True},
    {"code": "ROBOTGIFT1", "reward": [5, 2, 9, 5], "always": True},
    {"code": "ONEPERSON1", "reward": [1, 500], "uses": 1, "always": True},
    {"code": "OLDCODE123", "reward": [3, 5], "start": "2026-01-01", "end": "2026-01-31"},
]}


def setup(data=COUPONS, now=MONDAY_EVENING):
    app = App(DB(":memory:"), GD, log=lambda *_: None, events=Events(data=data), clock=lambda: now)
    c = Client(app)
    create_character(c)
    return app, c


def redeem(c, code):
    return c.send("/static_coupon/coupon/murodem/", "700", f"code={code}")


class Redeem(unittest.TestCase):
    def test_gems(self):
        app, c = setup()
        gem = col(app, c, "gem")
        r = redeem(c, "WELCOME26")
        self.assertEqual(r["cmderr"], 0)
        self.assertEqual(r["22"], {"gem": gem + 10})
        self.assertEqual(col(app, c, "gem"), gem + 10)

    def test_code_is_not_case_sensitive(self):
        app, c = setup()
        self.assertEqual(redeem(c, "welcome26")["cmderr"], 0)

    def test_robots(self):
        app, c = setup()
        before = app.db.one("SELECT COUNT(*) AS n FROM monsters WHERE uid=?", int(c.uid))["n"]
        r = redeem(c, "ROBOTGIFT1")
        self.assertEqual(r["cmderr"], 0)
        self.assertEqual(len(r["41"]["list"]), before + 2)

    def test_unknown_code(self):
        app, c = setup()
        self.assertEqual(redeem(c, "NOSUCHCODE")["cmderr"], 500)

    def test_expired_code(self):
        app, c = setup()
        gem = col(app, c, "gem")
        self.assertEqual(redeem(c, "OLDCODE123")["cmderr"], 501)
        self.assertEqual(col(app, c, "gem"), gem)

    def test_once_per_player(self):
        app, c = setup()
        redeem(c, "WELCOME26")
        gem = col(app, c, "gem")
        self.assertEqual(redeem(c, "WELCOME26")["cmderr"], 503)
        self.assertEqual(col(app, c, "gem"), gem)

    def test_use_limit(self):
        app, first = setup()
        second = Client(app)
        create_character(second, nick="Second")
        self.assertEqual(redeem(first, "ONEPERSON1")["cmderr"], 0)
        self.assertEqual(redeem(second, "ONEPERSON1")["cmderr"], 502)


class Window(unittest.TestCase):
    def login(self, c):
        return c.send("/login/murodem/", "103", "key=&platform=android")

    def test_menu_shown_while_a_coupon_is_open(self):
        app, c = setup()
        w = self.login(c)["213"]
        self.assertTrue(w["enabled"])
        self.assertLessEqual(w["start_ts"], MONDAY_EVENING)
        self.assertGreaterEqual(w["end_ts"], MONDAY_EVENING)

    def test_menu_hidden_without_coupons(self):
        app, c = setup({})
        self.assertFalse(self.login(c)["213"]["enabled"])

    def test_menu_hidden_when_all_coupons_ended(self):
        app, c = setup({"coupons": [COUPONS["coupons"][3]]}, now=at_kst(2026, 12, 7))
        self.assertFalse(self.login(c)["213"]["enabled"])


if __name__ == "__main__":
    unittest.main()

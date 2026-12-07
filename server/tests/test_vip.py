"""VIP / VVIP service: buy 65, info block 240, reward types 6/7 and the perks (Lobby_VIP_Info)."""
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lz import handlers  # noqa: E402
from lz.app import App  # noqa: E402
from lz.db import DB  # noqa: E402
from tests.test_flow import GD, Client, create_character  # noqa: E402
from tests.test_units import give, reinforce  # noqa: E402

NOW = 1_800_000_000_000
DAY = 86_400_000


def setup(gem=100):
    app = App(DB(":memory:"), GD, log=lambda *_: None, clock=lambda: NOW)
    c = Client(app)
    init = create_character(c)
    app.db.run("UPDATE users SET gem=? WHERE uid=?", gem, int(c.uid))
    return app, c, init


def buy(c, vip_type, days):
    return c.send("/consume_gem/vip/murodem/", "65", f"type={vip_type}&period={days}")


def ends(app, c):
    row = app.db.one("SELECT vip_end_ts, vvip_end_ts FROM users WHERE uid=?", int(c.uid))
    return row["vip_end_ts"], row["vvip_end_ts"]


class Buy(unittest.TestCase):
    def test_vip_prices_and_reply(self):
        for days, price in ((7, 7), (30, 25), (90, 55)):
            app, c, _ = setup(gem=100)
            r = buy(c, 1, days)
            self.assertEqual(r["cmderr"], 0)
            self.assertEqual(r["22"]["gem"], 100 - price)
            self.assertEqual(r["240"], {"vip_end_ts": NOW + days * DAY, "vvip_end_ts": 0})

    def test_vvip_prices(self):
        for days, price in ((7, 10), (30, 35), (90, 70)):
            app, c, _ = setup(gem=100)
            r = buy(c, 2, days)
            self.assertEqual(r["22"]["gem"], 100 - price)
            self.assertEqual(r["240"]["vvip_end_ts"], NOW + days * DAY)

    def test_not_enough_gems(self):
        app, c, _ = setup(gem=6)
        self.assertEqual(buy(c, 1, 7)["cmderr"], 3)
        self.assertEqual(ends(app, c), (0, 0))

    def test_unknown_offer(self):
        app, c, _ = setup()
        self.assertEqual(buy(c, 1, 14)["cmderr"], 1)
        self.assertEqual(buy(c, 3, 7)["cmderr"], 1)

    def test_vip_extends_vip(self):
        app, c, _ = setup()
        buy(c, 1, 7)
        self.assertEqual(buy(c, 1, 30)["240"]["vip_end_ts"], NOW + 37 * DAY)

    def test_vvip_pauses_running_vip(self):
        # In VVIP the client shows "VIP left" = vip_end - vvip_end, so VIP time waits behind VVIP.
        app, c, _ = setup()
        buy(c, 1, 30)
        r = buy(c, 2, 7)["240"]
        self.assertEqual(r["vvip_end_ts"], NOW + 7 * DAY)
        self.assertEqual(r["vip_end_ts"], NOW + 37 * DAY)

    def test_vip_bought_in_vvip_starts_after_it(self):
        app, c, _ = setup()
        buy(c, 2, 7)
        self.assertEqual(buy(c, 1, 7)["240"]["vip_end_ts"], NOW + 14 * DAY)

    def test_expired_times_start_from_now(self):
        app, c, _ = setup()
        app.db.run("UPDATE users SET vip_end_ts=?, vvip_end_ts=? WHERE uid=?", NOW - DAY, NOW - DAY, int(c.uid))
        r = buy(c, 2, 7)["240"]
        self.assertEqual(r, {"vip_end_ts": NOW - DAY, "vvip_end_ts": NOW + 7 * DAY})


class InfoBlock(unittest.TestCase):
    def test_login_and_snapshots_carry_240(self):
        app, c, init = setup()
        self.assertEqual(init["info"]["240"], {"vip_end_ts": 0, "vvip_end_ts": 0})
        buy(c, 1, 7)
        expect = {"vip_end_ts": NOW + 7 * DAY, "vvip_end_ts": 0}
        self.assertEqual(c.send("/login/murodem/", "103", "key=&platform=android")["240"], expect)
        self.assertEqual(c.send("/info_all/united/murodem/", "601")["240"], expect)
        self.assertEqual(c.send("/info/vip/murodem/", "240"), {"cmderr": 0, **expect})


class Rewards(unittest.TestCase):
    def test_mail_attachment_adds_days(self):
        app, c, _ = setup()
        mid = handlers.send_mail(app.db, int(c.uid), "gift", attach=(7, 3))
        r = c.send("/read/mail/murodem/", "85", f"mail_id={mid}")
        self.assertEqual(r["240"], {"vip_end_ts": 0, "vvip_end_ts": NOW + 3 * DAY})

    def test_vip_reward_type_6(self):
        app, c, _ = setup()
        mid = handlers.send_mail(app.db, int(c.uid), "gift", attach=(6, 2))
        r = c.send("/read/mail/murodem/", "85", f"mail_id={mid}")
        self.assertEqual(r["240"]["vip_end_ts"], NOW + 2 * DAY)


class Perks(unittest.TestCase):
    def run_rewards(self, vip_type):
        app, c, _ = setup()
        if vip_type:
            buy(c, vip_type, 7)
        random.seed(7)
        r = c.send("/start/dungeon/murodem/", "52", "dungeon_id=11&team_id=1&friend_id=0")
        return r["info"]["56"]["exp"], r["info"]["56"]["gold"]

    def test_mission_exp_and_gold(self):
        exp, gold = self.run_rewards(0)
        for vip_type in (1, 2):
            self.assertEqual(self.run_rewards(vip_type), (exp * 115 // 100, gold * 110 // 100))

    def test_vvip_power_up_exp(self):
        app, c, init = setup()
        buy(c, 2, 7)
        base = init["info"]["41"]["list"][0]["slot_index"]
        r = reinforce(c, base, [give(app, c, 42)])          # 1 * 52 EXP, x1.1 rounded (Mathf.RoundToInt)
        self.assertEqual(r["26"]["total_exp"], 57)

    def test_vip_power_up_exp_unchanged(self):
        app, c, init = setup()
        buy(c, 1, 7)
        base = init["info"]["41"]["list"][0]["slot_index"]
        self.assertEqual(reinforce(c, base, [give(app, c, 42)])["26"]["total_exp"], 52)

    def test_level_follows_end_times(self):
        app, c, _ = setup()
        u = app.db.one("SELECT * FROM users WHERE uid=?", int(c.uid))
        self.assertEqual(handlers.vip_level(u, NOW), 0)
        buy(c, 2, 7)
        u = app.db.one("SELECT * FROM users WHERE uid=?", int(c.uid))
        self.assertEqual(handlers.vip_level(u, NOW), 2)
        self.assertEqual(handlers.vip_level(u, NOW + 7 * DAY), 0)


if __name__ == "__main__":
    unittest.main()

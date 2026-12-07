"""Events: 602 list times, 75/302/304/301/310/303 lists, and their effects on the server (energy cost, run
rewards, skill-ups, gem packs, special capsule, login calendar). The clock is fixed per test."""
import datetime
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lz import handlers  # noqa: E402
from lz.app import App  # noqa: E402
from lz.db import DB  # noqa: E402
from lz.events import KST, Events, occurrences  # noqa: E402
from tests.test_flow import GD, Client, create_character  # noqa: E402


def at_kst(y, mo, d, h=12, mi=0):
    return int(datetime.datetime(y, mo, d, h, mi, tzinfo=KST).timestamp() * 1000)


MONDAY_NOON = at_kst(2026, 12, 7, 12)       # Monday 12:00 Korean time
MONDAY_EVENING = at_kst(2026, 12, 7, 20)


def setup(data=None, now=MONDAY_EVENING):
    clock = [now]
    app = App(DB(":memory:"), GD, log=lambda *_: None, events=Events(data=data or {}), clock=lambda: clock[0])
    c = Client(app)
    create_character(c)
    return app, c, clock


def col(app, c, name):
    return app.db.one(f"SELECT {name} FROM users WHERE uid=?", int(c.uid))[name]


def energy_cost(app, c, dungeon):
    u = app.db.one("SELECT * FROM users WHERE uid=?", int(c.uid))
    ctx = type("C", (), {"gd": app.gd, "now": app.clock(), "events": app.events, "uid": int(c.uid), "db": app.db})
    return sum(handlers.dungeon_cost(ctx, dungeon, u))


class Schedule(unittest.TestCase):
    def test_kinds_of_entries(self):
        now = MONDAY_EVENING
        self.assertEqual(len(occurrences({"always": True}, now)), 1)
        weekend = occurrences({"days": [6, 7]}, now)
        self.assertEqual(len(weekend), 2)
        s, e = weekend[0]
        self.assertEqual(datetime.datetime.fromtimestamp(s / 1000).isoweekday(), 6)
        self.assertGreater(e - s, 23 * 3600 * 1000)
        self.assertEqual(occurrences({"start": "2020-01-01", "end": "2020-01-02"}, now), [])
        evening = occurrences({"days": [1, 2, 3, 4, 5, 6, 7], "from": "22:00", "to": "02:00"}, now)
        self.assertEqual(evening[0][1] - evening[0][0], 4 * 3600 * 1000)


class Lists(unittest.TestCase):
    DATA = {
        "special_dungeons": [{"planets": [1350, 1360], "always": True}],
        "dungeon_events": [{"planet": 10000, "type": 3, "value": 200, "always": True}],
        "skillup_events": [{"value": 200, "always": True}],
        "gacha_events": [{"gacha_type": 3, "event_sub_type": 31, "always": True}],
        "gem_events": [{"bonus": [1, 2, 3, 4, 5, 6], "always": True}],
        "login_calendar": {"default": {"1": [1, 1000], "2": [3, 2]}},
    }

    def test_times_are_sent_before_login(self):
        app, c, _ = setup(self.DATA)
        r = c.send("/event_ts_all/united/murodem/", "602")
        self.assertEqual(set(r) - {"cmderr"}, set(handlers.EVENT_STAMPS))
        self.assertGreater(r["204"]["timestamp"], 0)

    def test_lists(self):
        app, c, _ = setup(self.DATA)
        special = c.send("/list_period_dungeon/dungeon/murodem/", "75")["list"][:-1]   # last: time attack
        self.assertEqual([x["dungeon_id"] for x in special], [1350, 1360])
        self.assertLess(special[0]["start_ts"], MONDAY_EVENING)
        self.assertGreater(special[0]["end_ts"], MONDAY_EVENING)
        (ev,) = c.send("/list_dungeon_event/event/murodem/", "302")["list"]
        self.assertEqual((ev["dungeon_id"], ev["event_type"], ev["event_value"]), (10000, 3, 200))
        self.assertEqual(c.send("/list_skillup_event/event/murodem/", "304")["list"][0]["event_value"], 200)
        self.assertEqual(c.send("/list_gacha_event/event/murodem/", "301")["list"][0]["event_sub_type"], 31)
        self.assertEqual(c.send("/list_payback_event/event/murodem/", "310")["list"][0]["bonus_list"],
                         [1, 2, 3, 4, 5, 6])
        (month,) = c.send("/list_login_event/event/murodem/", "303")["list"]
        self.assertEqual((month["year"], month["month"]), (2026, 12))
        self.assertEqual(month["reward_list"][0], {"date": 1, "type": 1, "number": 1000, "id": 0, "level": 0})

    def test_empty_schedule(self):
        app, c, _ = setup()
        lst = c.send("/list_period_dungeon/dungeon/murodem/", "75")["list"]
        self.assertEqual([x["dungeon_id"] >= 1000000 for x in lst], [True])   # only the time-attack planet


class Energy(unittest.TestCase):
    def test_weekly_half_energy_bonus(self):
        # NormalDungeonBonus planet 20: half energy on Monday 08:00-16:00 Korean time
        full = GD.dungeon.dungeons[21]
        total = max(full["energy"], full["enter_energy"])
        app, c, clock = setup(now=MONDAY_EVENING)
        self.assertEqual(energy_cost(app, c, 21), total)
        clock[0] = MONDAY_NOON
        self.assertEqual(energy_cost(app, c, 21), -(-total // 2))

    def test_energy_event(self):
        d = GD.dungeon.dungeons[11]
        app, c, _ = setup({"dungeon_events": [{"planet": 10, "type": 4, "value": 50, "always": True}]})
        self.assertEqual(energy_cost(app, c, 11),
                         max(1, -(-d["energy"] * 50 // 100), -(-d["enter_energy"] * 50 // 100)))

    def test_pilot_energy_skill(self):
        app, c, _ = setup()
        before = energy_cost(app, c, 31)
        app.db.run("UPDATE users SET pilot=2 WHERE uid=?", int(c.uid))   # pilot 2: energy -2
        self.assertEqual(energy_cost(app, c, 31), max(1, before - 2))


class Rewards(unittest.TestCase):
    def test_gold_event_doubles_run_gold(self):
        import random
        app, c, _ = setup({"dungeon_events": [{"planet": 10000, "type": 3, "value": 200, "always": True}]})
        ctx = type("C", (), {"gd": app.gd, "now": app.clock(), "events": app.events})
        bonus = handlers.run_bonuses(ctx, 11)
        self.assertEqual(bonus["gold"], 2.0)
        plain = GD.dungeon.roll(11, random.Random(5))
        doubled = GD.dungeon.roll(11, random.Random(5), **bonus)
        self.assertEqual(doubled["gold"], plain["gold"] * 2)

    def test_gem_pack_event_bonus(self):
        app, c, _ = setup({"gem_events": [{"bonus": [1, 2, 3, 4, 5, 6], "always": True}]})
        gem = col(app, c, "gem")
        c.send("/buy_gem/pay/murodem/", "90", "market=tstore&txid=x&appid=0910004886&signdata=")   # 6-gem pack
        self.assertEqual(col(app, c, "gem"), gem + 6 + handlers.FIRST_PURCHASE_BONUS[6] + 2)

    def test_special_capsule_pool(self):
        app, c, _ = setup({"gacha_events": [{"gacha_type": 3, "event_sub_type": 31, "pool": [177],
                                             "always": True}]})
        app.db.run("UPDATE users SET gem=50 WHERE uid=?", int(c.uid))
        r = c.send("/consume_gem/gacha/murodem/", "63", "gacha_type=3&gacha_num=1")
        self.assertEqual(r["26"]["mon_index"], 177)


class Calendar(unittest.TestCase):
    DATA = {"login_calendar": {"default": {"1": [1, 1000], "2": [3, 2]}, "2027-01": {"1": [2, 300]}}}

    def login(self, c):
        return c.send("/login/murodem/", "103", "key=&platform=android")

    def test_reward_per_login_day(self):
        app, c, clock = setup(self.DATA, now=at_kst(2026, 12, 30))
        self.assertEqual(col(app, c, "month_login"), 1)                     # created and logged in today
        self.assertEqual(self.login(c)["300"]["sum"], 1)                    # same day: nothing more
        gem = col(app, c, "gem")
        clock[0] = at_kst(2026, 12, 31)
        self.assertEqual(self.login(c)["300"]["sum"], 2)
        self.assertEqual(col(app, c, "gem"), gem + 2)                        # day 2: 2 gems
        clock[0] = at_kst(2027, 1, 2)                                        # new month, own calendar
        hp = col(app, c, "helper_point")
        self.assertEqual(self.login(c)["300"]["sum"], 1)
        self.assertEqual(col(app, c, "helper_point"), hp + 300)


if __name__ == "__main__":
    unittest.main()

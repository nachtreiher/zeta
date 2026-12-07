"""League (181-183) and time attack (186-188): points, records, ranks, season rewards."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lz import ranking  # noqa: E402
from lz.app import App  # noqa: E402
from lz.db import DB  # noqa: E402
from lz.events import Events  # noqa: E402
from tests.test_dungeon import done_option  # noqa: E402
from tests.test_events import at_kst  # noqa: E402
from tests.test_flow import GD, Client, create_character  # noqa: E402

WEDNESDAY = at_kst(2026, 12, 9, 12)        # inside a league and a time-attack season
WEEK = ranking.WEEK_MS


class World:
    def __init__(self, now=WEDNESDAY):
        self.clock = [now]
        self.app = App(DB(":memory:"), GD, log=lambda *_: None, events=Events(data={}), clock=lambda: self.clock[0])

    def player(self, nick):
        c = Client(self.app)
        create_character(c, nick=nick, udid=nick)
        self.app.db.run("UPDATE users SET energy=999 WHERE uid=?", int(c.uid))
        return c

    def play(self, c, dungeon, seconds=60, clear=True):
        r = c.send("/start/dungeon/murodem/", "52", f"dungeon_id={dungeon}&team_id=1&friend_id=0")
        assert r["cmderr"] == 0, r
        self.clock[0] += round(seconds * 1000)
        if clear:
            return c.send("/done/dungeon/murodem/", "53", done_option(dungeon))
        return c.send("/cancel/dungeon/murodem/", "54", f"dungeon_id={dungeon}&team_id=1&friend_id=0")

    def col(self, c, name):
        return self.app.db.one(f"SELECT {name} FROM users WHERE uid=?", int(c.uid))[name]


def league_info(c):
    return c.send("/get_rank/league/murodem/", "181")


def ta_info(c, t):
    return c.send("/get_rank/time_attack/murodem/", "186", f"index={t}")


class League(unittest.TestCase):
    def test_points_for_entering_and_clearing(self):
        w = World()
        a = w.player("Alpha")
        w.play(a, 8011, clear=False)                      # entering: 1 LP
        self.assertEqual(league_info(a)["point"], 1)
        w.play(a, 8011)                                   # entering + clear (energy 10)
        r = league_info(a)
        self.assertEqual((r["point"], r["rank"], r["tier"], r["has_reward"]), (12, 1, 0, False))

    def test_normal_missions_give_no_points(self):
        w = World()
        a = w.player("Alpha")
        w.play(a, 11)
        self.assertEqual((league_info(a)["point"], league_info(a)["rank"]), (0, 0))

    def test_top_list(self):
        w = World()
        a, b = w.player("Alpha"), w.player("Bravo")
        w.play(a, 8011)
        w.play(b, 8015)
        top = b.send("/get_top_rank/league/murodem/", "182")["top_rank"]
        self.assertEqual([(t["nick"], t["point"], t["ranking"]) for t in top], [("Bravo", 51, 1), ("Alpha", 11, 2)])
        for key in ("uid", "rank", "type", "monster_id", "monster_exp", "skill_level", "inc_hp", "tier"):
            self.assertIn(key, top[0])
        self.assertEqual(league_info(a)["rank"], 2)

    def test_season_reward(self):
        w = World()
        a, b = w.player("Alpha"), w.player("Bravo")
        w.play(a, 8011)
        w.play(b, 8015)
        w.clock[0] += WEEK
        r = league_info(a)
        self.assertEqual((r["point"], r["rank"], r["tier"], r["has_reward"]), (0, 0, 5, True))
        robots = lambda: w.app.db.one("SELECT COUNT(*) AS n FROM monsters WHERE uid=?", int(a.uid))["n"]  # noqa: E731
        n = robots()
        r = a.send("/get_reward/league/murodem/", "183")
        self.assertEqual(r["cmderr"], 0)
        self.assertEqual((r["rank"], r["point"], r["tier"]), (2, 11, 5))
        self.assertEqual(robots(), n + 4)                 # League_Rewards rank 2: four robots
        self.assertFalse(league_info(a)["has_reward"])
        self.assertNotEqual(a.send("/get_reward/league/murodem/", "183")["cmderr"], 0)

    def test_no_reward_without_points(self):
        w = World()
        a = w.player("Alpha")
        w.clock[0] += WEEK
        self.assertFalse(league_info(a)["has_reward"])
        self.assertNotEqual(a.send("/get_reward/league/murodem/", "183")["cmderr"], 0)


class TimeAttack(unittest.TestCase):
    def setUp(self):
        self.w = World()
        self.planet = ranking.ta_planet(GD, WEDNESDAY)

    def test_planet_is_offered(self):
        a = self.w.player("Alpha")
        lst = a.send("/list_period_dungeon/dungeon/murodem/", "75")["list"]
        self.assertIn(self.planet, [e["dungeon_id"] for e in lst])

    def test_planet_changes_every_season(self):
        self.assertNotEqual(ranking.ta_planet(GD, WEDNESDAY), ranking.ta_planet(GD, WEDNESDAY + WEEK))

    def test_best_time_counts(self):
        a = self.w.player("Alpha")
        r = self.w.play(a, self.planet + 1, seconds=65.43)
        self.assertEqual(r["info"]["189"]["clear_time"], 6543)
        self.w.play(a, self.planet + 1, seconds=90)
        r = ta_info(a, 1)
        self.assertEqual((r["index"], r["clear_time"], r["rank"], r["has_reward"]), (1, 6543, 1, False))
        self.assertEqual(ta_info(a, 2)["rank"], 0)

    def test_ignored_runs(self):
        a = self.w.player("Alpha")
        self.w.play(a, self.planet + 3, seconds=31 * 60)                       # over 30 minutes
        other = next(p for p in ranking.ta_planets(GD) if p != self.planet)
        self.w.play(a, other + 3, seconds=30)                                  # not this week's planet
        self.assertEqual(ta_info(a, 3)["rank"], 0)
        self.w.app.db.run("UPDATE users SET exp=? WHERE uid=?", next(t for lv, *_, t in GD.levels if lv == 51), int(a.uid))
        self.w.play(a, self.planet + 1, seconds=30)                            # above the Rank 50 limit
        self.assertEqual(ta_info(a, 1)["rank"], 0)

    def test_top_list_and_reward(self):
        a, b = self.w.player("Alpha"), self.w.player("Bravo")
        self.w.play(a, self.planet + 1, seconds=80)
        self.w.play(b, self.planet + 1, seconds=70)
        r = a.send("/get_top_rank/time_attack/murodem/", "187", "index=1")
        self.assertEqual(r["index"], 1)
        self.assertEqual([(t["nick"], t["clear_time"], t["ranking"]) for t in r["top_rank"]],
                         [("Bravo", 7000, 1), ("Alpha", 8000, 2)])
        self.w.clock[0] += WEEK
        self.assertTrue(ta_info(b, 1)["has_reward"])
        gem = self.w.col(b, "gem")
        r = b.send("/get_reward/time_attack/murodem/", "188", "index=1")
        self.assertEqual((r["cmderr"], r["index"], r["rank"], r["clear_time"]), (0, 1, 1, 7000))
        self.assertEqual(r["22"], {"gem": gem + 10})        # TimeAttack_Rewards_0 rank 1: 10 gems
        self.assertNotEqual(b.send("/get_reward/time_attack/murodem/", "188", "index=1")["cmderr"], 0)
        self.assertNotEqual(b.send("/get_reward/time_attack/murodem/", "188", "index=2")["cmderr"], 0)


if __name__ == "__main__":
    unittest.main()

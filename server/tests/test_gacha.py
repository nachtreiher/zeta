"""Gacha (packets 63/67/68/69) as Lobby_GachaMessageBox_v2 sends them."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lz import handlers  # noqa: E402
from tests.test_flow import GD, Client, create_character, new_app  # noqa: E402


def player(**cols):
    app = new_app()
    c = Client(app)
    create_character(c)
    if cols:
        sets = ", ".join(f"{k}=?" for k in cols)
        app.db.run(f"UPDATE users SET {sets} WHERE uid=?", *cols.values(), int(c.uid))
    return app, c


def inventory(c):
    return c.send("/info/inven/murodem/", "41")["list"]


class GachaPools(unittest.TestCase):
    def test_pools_follow_capsule_descriptions(self):
        g = GD.gacha
        self.assertGreater(len(g.pools["rare"]), 50)
        self.assertTrue(all(GD.monster(i)["rare"] >= 4 for i, _ in g.pools["rare"]))      # string 122: 4★+
        self.assertTrue(all(GD.monster(i)["rare"] >= 3 for i, _ in g.pools["zeta"]))      # string 91: 3★+
        self.assertTrue(all(GD.monster(i)["rare"] >= 6 for i, _ in g.pools["star"]))      # string 132: ★6/★7
        self.assertTrue(g.pools["star"])
        self.assertGreater(len(g.pools["helper"]), 30)


class RareCapsule(unittest.TestCase):
    def test_single_costs_5_gems_and_adds_robot(self):
        app, c = player(gem=12)
        before = len(inventory(c))
        r = c.send("/consume_gem/gacha/murodem/", "63", "gacha_type=2&gacha_num=1")
        self.assertEqual(r["cmderr"], 0)
        self.assertEqual(r["22"]["gem"], 7)
        robot = r["26"]
        self.assertGreaterEqual(GD.monster(robot["mon_index"])["rare"], 4)
        inv = inventory(c)
        self.assertEqual(len(inv), before + 1)
        self.assertIn(robot["slot_index"], [m["slot_index"] for m in inv])
        self.assertEqual(robot["total_exp"], 0)

    def test_ten_plus_one_costs_50_and_gives_11(self):
        app, c = player(gem=55)
        before = len(inventory(c))
        r = c.send("/consume_gem/gacha/murodem/", "63", "gacha_type=2&gacha_num=10")
        self.assertEqual(r["22"]["gem"], 5)
        self.assertEqual(len(r["31"]["list"]), 11)                # Lobby_Gacha shows indices 0..10
        self.assertEqual(len(inventory(c)), before + 11)
        self.assertNotIn("26", r)

    def test_not_enough_gems_is_refused_without_charge(self):
        app, c = player(gem=4)
        r = c.send("/consume_gem/gacha/murodem/", "63", "gacha_type=2&gacha_num=1")
        self.assertNotEqual(r["cmderr"], 0)
        self.assertEqual(c.send("/info/gem/murodem/", "22")["gem"], 4)
        self.assertEqual(len(inventory(c)), 1 + len(handlers.STARTER_EXTRAS))

    def test_special_capsule_type_3_also_costs_5(self):
        app, c = player(gem=5)
        r = c.send("/consume_gem/gacha/murodem/", "63", "gacha_type=3&gacha_num=1")
        self.assertEqual(r["cmderr"], 0)
        self.assertEqual(r["22"]["gem"], 0)


class OtherCapsules(unittest.TestCase):
    def test_helper_single_and_ten(self):
        app, c = player(helper_point=2300)
        r = c.send("/gacha/helper/murodem/", "68", "gacha_num=1")
        self.assertEqual(r["27"]["point"], 2100)
        self.assertLessEqual(GD.monster(r["26"]["mon_index"])["rare"], 3)
        r = c.send("/gacha/helper/murodem/", "68", "gacha_num=10")
        self.assertEqual(r["27"]["point"], 100)
        self.assertEqual(len(r["31"]["list"]), 11)
        r = c.send("/gacha/helper/murodem/", "68", "gacha_num=1")
        self.assertNotEqual(r["cmderr"], 0)

    def test_shooting_star_ticket(self):
        app, c = player(ticket=1)
        r = c.send("/gacha/ticket/murodem/", "69")
        self.assertEqual(r["29"]["ticket"], 0)
        self.assertGreaterEqual(GD.monster(r["26"]["mon_index"])["rare"], 6)
        self.assertNotEqual(c.send("/gacha/ticket/murodem/", "69")["cmderr"], 0)

    def test_zeta_ticket(self):
        app, c = player(zeta_ticket=2)
        r = c.send("/gacha/zeta_ticket/murodem/", "67")
        self.assertEqual(r["30"]["zeta_ticket"], 1)
        self.assertGreaterEqual(GD.monster(r["26"]["mon_index"])["rare"], 3)


class CapsuleCounters(unittest.TestCase):
    """160 cond_list: the client ends the tutorial for good once type 8 (rare capsules) > 0
    (RUtil.GetTutorial), and counts one per capsule session, 10+1 included (Lobby_Gacha._Show)."""

    def conds(self, c):
        return {d["type"]: d["count"] for d in c.send("/info/achievement/murodem/", "160")["cond_list"]}

    def test_rare_count_ends_tutorial(self):
        app, c = player(gem=60, helper_point=200)
        self.assertEqual(self.conds(c).get(8, 0), 0)
        c.send("/consume_gem/gacha/murodem/", "63", "gacha_type=2&gacha_num=1")
        c.send("/consume_gem/gacha/murodem/", "63", "gacha_type=2&gacha_num=10")
        c.send("/gacha/helper/murodem/", "68", "gacha_num=1")
        conds = self.conds(c)
        self.assertEqual(conds[8], 2)
        self.assertEqual(conds[7], 1)
        self.assertEqual(conds[11], 1)   # total logins
        self.assertTrue(c.send("/info_all/united/murodem/", "601")["15"]["clear"])

    def test_failed_pull_is_not_counted(self):
        app, c = player(gem=0)
        c.send("/consume_gem/gacha/murodem/", "63", "gacha_type=2&gacha_num=1")
        self.assertEqual(self.conds(c).get(8, 0), 0)


if __name__ == "__main__":
    unittest.main()

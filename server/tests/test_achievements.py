"""Achievements: 160 list + cond_list, 161 complete (server checks the condition), 162 claim reward."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lz import handlers  # noqa: E402
from tests.test_flow import GD, Client, create_character, new_app  # noqa: E402


def setup():
    app = new_app()
    c = Client(app)
    create_character(c)
    return app, c


def complete(c, idx):
    return c.send("/complete/achievement/murodem/", "161", f"index={idx}")


def claim(c, idx):
    return c.send("/get_reward/achievement/murodem/", "162", f"index={idx}")


def listed(r):
    return {a["index"]: a for a in r["160"]["list"]}


def col(app, c, name):
    return app.db.one(f"SELECT {name} FROM users WHERE uid=?", int(c.uid))[name]


class Table(unittest.TestCase):
    def test_loaded_from_client_data(self):
        a = GD.achievements
        self.assertEqual(len(a), 76)
        self.assertEqual(a[14]["cond"], (3, 25))                  # First Hanger Expansion: 25 hangar slots
        self.assertEqual(a[5]["rewards"], [(5, 155), (5, 156), (5, 157), (5, 158), (5, 159)])


class Complete(unittest.TestCase):
    def test_complete_marks_it_and_answers_the_list(self):
        app, c = setup()                                          # a new pilot has 30 slots
        r = complete(c, 14)
        self.assertEqual(r["cmderr"], 0)
        entry = listed(r)[14]
        self.assertGreater(entry["achv_ts"], 0)
        self.assertEqual(entry["get_ts"], 0)
        self.assertIn(14, [a["index"] for a in c.send("/info/achievement/murodem/", "160")["list"]])

    def test_list_endpoint_keeps_cond_list(self):
        app, c = setup()
        r = c.send("/info/achievement/murodem/", "160")
        self.assertIn({"type": 11, "count": 1}, r["cond_list"])

    def test_condition_not_met_is_refused(self):
        app, c = setup()
        self.assertEqual(complete(c, 16)["cmderr"], 107)          # 50 slots
        self.assertEqual(complete(c, 13)["cmderr"], 107)          # rank 200
        self.assertEqual(complete(c, 22)["cmderr"], 107)          # Lunar planet (13) not cleared
        self.assertEqual(complete(c, 66)["cmderr"], 107)          # 2 login days
        self.assertEqual(complete(c, 999)["cmderr"], 104)

    def test_conditions_from_server_state(self):
        app, c = setup()
        uid = int(c.uid)
        app.db.run("UPDATE users SET inven_max=50, gold=500000, helper_point=0, login_sum=2 WHERE uid=?", uid)
        app.db.run("INSERT INTO dungeons (uid, dungeon_id, clear_state) VALUES (?, 15, 2)", uid)
        app.db.run("INSERT INTO counters (uid, type, count) VALUES (?, 8, 2), (?, 7, 1)", uid, uid)
        for idx in (16, 45, 66, 22, 55, 49):
            self.assertEqual(complete(c, idx)["cmderr"], 0, idx)
        # a later normal planet cleared means the earlier one was too (the client compares the last one)
        self.assertEqual(complete(c, 75)["cmderr"], 107)          # Saturn = 53

    def test_rank(self):
        app, c = setup()
        exp = next(total for lv, _c, _s, _f, total in GD.levels if lv == 7)
        app.db.run("UPDATE users SET exp=? WHERE uid=?", exp, int(c.uid))
        self.assertEqual(complete(c, 1)["cmderr"], 0)

    def test_completing_twice_is_harmless(self):
        app, c = setup()
        first = listed(complete(c, 14))[14]["achv_ts"]
        r = complete(c, 14)
        self.assertEqual(r["cmderr"], 0)
        self.assertEqual(listed(r)[14]["achv_ts"], first)


class Reward(unittest.TestCase):
    def test_claim_gem_reward_once(self):
        app, c = setup()
        gem = col(app, c, "gem")
        complete(c, 14)                                           # reward: 1 gem
        r = claim(c, 14)
        self.assertEqual(r["cmderr"], 0)
        self.assertEqual(r["22"]["gem"], gem + 1)
        self.assertGreater(listed(r)[14]["get_ts"], 0)
        self.assertEqual(claim(c, 14)["cmderr"], 109)             # already received
        self.assertEqual(col(app, c, "gem"), gem + 1)

    def test_claim_before_complete_is_refused(self):
        app, c = setup()
        self.assertEqual(claim(c, 14)["cmderr"], 107)

    def test_claim_gold_and_robots(self):
        app, c = setup()
        app.db.run("UPDATE users SET inven_max=30 WHERE uid=?", int(c.uid))
        gold = col(app, c, "gold")
        complete(c, 15)                                           # 30 slots: 5000 gold
        self.assertEqual(claim(c, 15)["23"]["gold"], gold + 5000)
        exp = next(total for lv, _c, _s, _f, total in GD.levels if lv == 20)
        app.db.run("UPDATE users SET exp=? WHERE uid=?", exp, int(c.uid))
        before = len(c.send("/info/inven/murodem/", "41")["list"])
        complete(c, 5)                                            # rank 20: robots 155-159
        inv = claim(c, 5)["41"]["list"]
        self.assertEqual(len(inv), before + 5)
        self.assertEqual([m["mon_index"] for m in inv[-5:]], [155, 156, 157, 158, 159])


if __name__ == "__main__":
    unittest.main()

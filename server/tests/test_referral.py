"""Referral (Lobby_Recommendation): info 250, enter a referrer 251, claim a count reward 252."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lz import handlers  # noqa: E402
from tests.test_flow import Client, create_character, new_app  # noqa: E402


def player(app, nick, udid):
    c = Client(app)
    create_character(c, nick=nick, udid=udid)
    return c


def col(app, c, name):
    return app.db.one(f"SELECT {name} FROM users WHERE uid=?", int(c.uid))[name]


def info(c):
    return c.send("/info/recommend/murodem/", "250")


def refer(c, to):
    return c.send("/recommend_user/recommend/murodem/", "251", f"to_uid={to.uid if hasattr(to, 'uid') else to}")


def claim(c, num):
    return c.send("/get_user_reward/recommend/murodem/", "252", f"num={num}")


class Enter(unittest.TestCase):
    def setUp(self):
        self.app = new_app()
        self.a = player(self.app, "Alpha", "devA")
        self.b = player(self.app, "Bravo", "devB")

    def test_new_player_info(self):
        r = info(self.a)   # the reply body is the 250 block itself
        self.assertEqual((r["did_recommend"], r["get_recommend_count"], r["get_reward_list"]), (False, 0, []))

    def test_entering_a_referrer_gives_the_row_0_reward(self):
        gold, gem, hp = (col(self.app, self.b, k) for k in ("gold", "gem", "helper_point"))
        r = refer(self.b, self.a)
        self.assertEqual(r["cmderr"], 0)
        self.assertEqual(r["23"], {"gold": gold + 50000})       # Recommend row 0: 50000 gold, 2000 helper points, 5 gems
        self.assertEqual(r["22"], {"gem": gem + 5})
        self.assertEqual(col(self.app, self.b, "helper_point"), hp + 2000)
        self.assertTrue(info(self.b)["did_recommend"])
        self.assertEqual(info(self.a)["get_recommend_count"], 1)

    def test_only_once_per_device(self):
        refer(self.b, self.a)
        c = player(self.app, "Charlie", "devC")
        self.assertEqual(refer(self.b, c)["cmderr"], handlers.REFER_ALREADY)
        other_account_same_phone = player(self.app, "Delta", "devB")
        self.assertEqual(refer(other_account_same_phone, c)["cmderr"], handlers.REFER_ALREADY)

    def test_bad_ids(self):
        self.assertNotEqual(refer(self.a, self.a)["cmderr"], 0)
        self.assertNotEqual(refer(self.a, 1999999999)["cmderr"], 0)
        self.assertFalse(info(self.a)["did_recommend"])


class Claim(unittest.TestCase):
    def setUp(self):
        self.app = new_app()
        self.a = player(self.app, "Alpha", "devA")
        refer(player(self.app, "Bravo", "devB"), self.a)

    def test_claim_count_reward_once(self):
        gem = col(self.app, self.a, "gem")
        r = claim(self.a, 1)                                     # row 1: 3 gems
        self.assertEqual(r["cmderr"], 0)
        self.assertEqual(r["22"], {"gem": gem + 3})
        self.assertEqual(info(self.a)["get_reward_list"], [1])
        self.assertNotEqual(claim(self.a, 1)["cmderr"], 0)
        self.assertEqual(col(self.app, self.a, "gem"), gem + 3)

    def test_cannot_claim_beyond_count(self):
        self.assertNotEqual(claim(self.a, 2)["cmderr"], 0)
        self.assertNotEqual(claim(self.a, 0)["cmderr"], 0)

    def test_robot_rewards_and_rows_past_21(self):
        for i in range(30):
            refer(player(self.app, f"P{i}", f"dev{i}"), self.a)
        robots = lambda: self.app.db.one("SELECT COUNT(*) AS n FROM monsters WHERE uid=?", int(self.a.uid))["n"]  # noqa: E731
        n = robots()
        r = claim(self.a, 3)                                     # row 3: robots 254, 257, 260
        self.assertEqual(r["cmderr"], 0)
        self.assertEqual(robots(), n + 3)
        self.assertEqual(claim(self.a, 25)["cmderr"], 0)         # past 20 the client shows row 21: robot 645
        self.assertEqual(robots(), n + 4)
        self.assertEqual(info(self.a)["get_reward_list"], [3, 25])


if __name__ == "__main__":
    unittest.main()

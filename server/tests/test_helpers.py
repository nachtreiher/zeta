"""Helper (adventurer) list, packet 50, and helper points from dungeon clears."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lz import handlers  # noqa: E402
from tests.test_dungeon import done_option  # noqa: E402
from tests.test_flow import Client, create_character, new_app  # noqa: E402

FIELDS = {"uid", "nick", "rank", "type", "monster_id", "monster_exp", "skill_level",
          "inc_hp", "inc_attack", "inc_reg"}


class AdventurerList(unittest.TestCase):
    def test_new_server_still_offers_npc_helpers(self):
        c = Client(new_app())
        create_character(c)
        lst = c.send("/list/adventurer/murodem/", "50")["list"]
        self.assertGreaterEqual(len(lst), handlers.MIN_ADVENTURERS)  # the tutorial needs one to pick
        for a in lst:
            self.assertTrue(FIELDS <= set(a), a)
            self.assertNotEqual(str(a["uid"]), c.uid)

    def test_other_players_leaders_are_listed(self):
        app = new_app()
        other, me = Client(app), Client(app)
        create_character(other, nick="Other", base=9)
        create_character(me, nick="Me")
        lst = me.send("/list/adventurer/murodem/", "50")["list"]
        theirs = [a for a in lst if str(a["uid"]) == other.uid]
        self.assertEqual(len(theirs), 1)
        self.assertEqual(theirs[0]["monster_id"], 9)
        self.assertEqual(theirs[0]["nick"], "Other")


class HelperPoints(unittest.TestCase):
    def clear_with(self, friend):
        c = Client(new_app())
        create_character(c)
        c.send("/start/dungeon/murodem/", "52", f"dungeon_id=11&team_id=1&friend_id={friend}")
        c.send("/done/dungeon/murodem/", "53", done_option(11, friend=friend))
        return c.send("/info/helper/murodem/", "27")["point"]

    def test_clear_with_adventurer_gives_points(self):
        self.assertEqual(self.clear_with(handlers.NPC_UID_BASE + 1), handlers.ADVENTURER_POINTS)

    def test_clear_without_helper_gives_none(self):
        self.assertEqual(self.clear_with(0), 0)


if __name__ == "__main__":
    unittest.main()

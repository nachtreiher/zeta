import os
import random
import sys
import unittest
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lz import handlers  # noqa: E402
from lz.dungeon import decode_done, encode_done, robot_level_to_exp  # noqa: E402
from tests.test_flow import GD, Client, create_character, new_app  # noqa: E402


def done_option(dungeon, team=1, friend=0, turn=12):
    # same field set and shuffling as PacketParser.Send_CompelteDungeon
    parts = [f"passxyzw=se", f"dungeon={dungeon}", f"team={team}", f"friend={friend}", f"turn={turn}",
             "hack=0", "qq=1234"]
    random.shuffle(parts)
    return "data=" + urllib.parse.quote_plus(encode_done("&".join(parts)))


class DungeonData(unittest.TestCase):
    def test_every_playable_dungeon_rolls(self):
        rng = random.Random(1)
        d = GD.dungeon
        playable = [i for i in d.dungeons if d.is_playable(i)]
        self.assertGreater(len(playable), 700)  # 943 rows minus chapter-title rows (id % 10 == 0)
        missing = set()
        for i in playable:
            run = d.roll(i, rng)
            n = len(run["monster_list"])
            self.assertTrue(1 <= n <= 10, i)
            for key in ("monster_index_list", "monster_level_list", "drop_list", "chestbox_list", "plus_list"):
                self.assertEqual(len(run[key]), n, (i, key))
            for k, pos in enumerate(run["drop_list"]):
                self.assertLessEqual(pos, len(run["monster_list"][k]))
            missing.update(m for wave in run["monster_list"] for m in wave if m not in d.monsters)
        self.assertEqual(missing, set())

    def test_done_payload_round_trip(self):
        raw = urllib.parse.parse_qs(done_option(9011))["data"][0]
        self.assertEqual(decode_done(raw)["dungeon"], "9011")

    def test_robot_exp_round_trips_client_formula(self):
        for t in (15, 20, 30):
            for lv in range(1, 100):
                e = robot_level_to_exp(lv, t)
                self.assertEqual(int(((e + 0.5) / t) ** 0.4 * 99 / 100 + 1), lv)


class DungeonFlow(unittest.TestCase):
    def setUp(self):
        self.c = Client(new_app())
        create_character(self.c)

    def start(self, dungeon, team=1):
        return self.c.send("/start/dungeon/murodem/", "52", f"dungeon_id={dungeon}&team_id={team}&friend_id=0")

    def test_start_charges_entry_energy_and_sends_run(self):
        res = self.start(11)
        self.assertEqual(res["cmderr"], 0)
        run = res["info"]["56"]
        self.assertEqual(run["dungeon_id"], 11)
        self.assertIn("monster_index_list", run)
        self.assertEqual(res["info"]["25"]["energy"], 20 - 1)  # enter_ENE of dungeon 11

    def test_clear_awards_and_marks_dungeon(self):
        run = self.start(11)["info"]["56"]
        res = self.c.send("/done/dungeon/murodem/", "53", done_option(11))
        self.assertEqual(res["cmderr"], 0)
        info = res["info"]
        self.assertNotIn("40", info)  # the result screen adds 56's exp/gold itself
        self.assertNotIn("23", info)
        after = self.c.send("/info_all/united/murodem/", "601")
        self.assertEqual(after["40"]["exp"], run["exp"])
        self.assertEqual(after["23"]["gold"], 2000 + run["gold"])
        drops = sum(1 for k, p in enumerate(run["drop_list"]) if p and not run["chestbox_list"][k])
        self.assertEqual(len(info["41"]["list"]), 1 + len(handlers.STARTER_EXTRAS) + drops)
        self.assertIn({"dungeon_id": 11, "clear_state": 2}, info["51"]["list"])
        self.assertEqual(info["51"]["normal"], 11)
        # no run is pending any more
        info_all = self.c.send("/info_all/united/murodem/", "601")
        self.assertNotIn("56", info_all)

    def test_pending_run_is_offered_on_login(self):
        self.start(11)
        self.assertTrue(self.c.send("/info_all/united/murodem/", "601")["56"]["playing_state"])
        self.assertEqual(self.c.send("/restart/dungeon/murodem/", "110")["info"]["56"]["dungeon_id"], 11)

    def test_done_without_start_fails(self):
        self.assertEqual(self.c.send("/done/dungeon/murodem/", "53", done_option(11))["cmderr"], 1)

    def test_cancel_clears_run(self):
        self.start(11)
        self.c.send("/cancel/dungeon/murodem/", "54", "dungeon_id=11&team_id=1&friend_id=0")
        self.assertNotIn("56", self.c.send("/info_all/united/murodem/", "601"))

    def test_tutorial_dungeon_is_free(self):
        res = self.start(9011)
        self.assertEqual(res["info"]["25"]["energy"], 20)

    def test_not_enough_energy(self):
        for _ in range(20):
            res = self.start(5011)  # ENE 15
            if res["cmderr"]:
                break
            self.c.send("/done/dungeon/murodem/", "53", done_option(5011))
        self.assertEqual(res["cmderr"], 2)

    def test_first_planet_clear_gives_one_gem(self):
        self.start(9011)  # tutorial planet 9011 has a single stage
        self.c.send("/done/dungeon/murodem/", "53", done_option(9011))
        self.assertEqual(self.c.send("/info/gem/murodem/", "22")["gem"], 5 + 1)
        self.start(9011)  # replays give nothing
        self.c.send("/done/dungeon/murodem/", "53", done_option(9011))
        self.assertEqual(self.c.send("/info/gem/murodem/", "22")["gem"], 6)

    def test_partial_planet_gives_no_gem(self):
        self.start(11)  # planet 11..1x has several stages
        self.c.send("/done/dungeon/murodem/", "53", done_option(11))
        self.assertEqual(self.c.send("/info/gem/murodem/", "22")["gem"], 5)

    def test_title_rows_are_not_playable(self):
        self.assertEqual(self.start(10)["cmderr"], 1)


if __name__ == "__main__":
    unittest.main()

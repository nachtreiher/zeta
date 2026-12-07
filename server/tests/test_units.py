"""Starting inventory and Power-Up Fusion (packet 58, Lobby_Inventory_PowerUp)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lz import handlers  # noqa: E402
from lz.dungeon import robot_level_to_exp  # noqa: E402
from tests.test_flow import GD, Client, create_character, new_app  # noqa: E402


def setup(base=5):
    app = new_app()
    c = Client(app)
    init = create_character(c, base=base)
    return app, c, init


def give(app, c, mon_index, level=1, **cols):
    info = GD.monster(mon_index)
    cur = app.db.run("INSERT INTO monsters (uid, mon_index, total_exp) VALUES (?,?,?)",
                     int(c.uid), mon_index, robot_level_to_exp(level, info["exp_type"]))
    slot = cur.lastrowid
    for k, v in cols.items():
        app.db.run(f"UPDATE monsters SET {k}=? WHERE slot_index=?", v, slot)
    return slot


def reinforce(c, base, used, **extra):
    opt = f"base_monster={base}&used_monster={';'.join(map(str, used))}&gold=0&exp=0&skill_max=8&leader=1"
    opt += "".join(f"&{k}={v}" for k, v in extra.items())
    return c.send("/reinforce/user_monster/murodem/", "58", opt)


class StartingInventory(unittest.TestCase):
    def test_tutorial_slots_line_up(self):
        # The tutorial picks box 3 (squad edit, after mission 2's drop) and box 4 (power-up material,
        # "the ZM you just acquired" after mission 3), so a new pilot starts with three robots.
        app, c, init = setup(base=9)
        inv = init["info"]["41"]["list"]
        self.assertEqual([m["mon_index"] for m in inv], [9] + handlers.STARTER_EXTRAS)
        self.assertEqual(init["info"]["43"]["list"][0]["leader"], inv[0]["slot_index"])
        self.assertEqual(init["info"]["43"]["list"][0]["sub_1"], 0)


class PowerUp(unittest.TestCase):
    def test_fusion_adds_exp_charges_gold_and_consumes_material(self):
        app, c, init = setup(base=5)        # starter 5 is Color 1 = 1
        base = init["info"]["41"]["list"][0]["slot_index"]
        mat = give(app, c, 42, level=3)     # 42: Color 3, EXP Base 52
        r = reinforce(c, base, [mat])
        self.assertEqual(r["cmderr"], 0)
        robot = r["26"]
        self.assertEqual(robot["slot_index"], base)
        self.assertEqual(robot["total_exp"], 3 * 52)       # level * EXP Base, no colour bonus
        self.assertGreaterEqual(robot["ns_level"], 1)      # client spins until ns_level != 0
        self.assertEqual(r["23"]["gold"], 2000 - 1 * 100 * 1)  # base level 1 * 100 * one material
        slots = [m["slot_index"] for m in c.send("/info/inven/murodem/", "41")["list"]]
        self.assertNotIn(mat, slots)
        self.assertIn(base, slots)

    def test_same_colour_bonus_and_multiple_materials(self):
        app, c, init = setup(base=5)
        base = init["info"]["41"]["list"][0]["slot_index"]
        a = give(app, c, 38)   # Color 1 like the base: x1.5 (EXP Base 52)
        b = give(app, c, 42)
        r = reinforce(c, base, [a, b])
        self.assertEqual(r["26"]["total_exp"], int(1 * 52 * 1.5) + 52)
        self.assertEqual(r["23"]["gold"], 2000 - 200)

    def test_exp_is_capped_at_max_level(self):
        app, c, init = setup(base=5)    # starter max level 5
        base = init["info"]["41"]["list"][0]["slot_index"]
        mats = [give(app, c, 42, level=10) for _ in range(5)]
        r = reinforce(c, base, mats)
        info = GD.monster(5)
        self.assertEqual(r["26"]["total_exp"], robot_level_to_exp(info["max_lv"], info["exp_type"]))

    def test_plus_values_carry_over(self):
        app, c, init = setup()
        base = init["info"]["41"]["list"][0]["slot_index"]
        app.db.run("UPDATE users SET gold=5000 WHERE uid=?", int(c.uid))
        mat = give(app, c, 42, reinforce_atk=2)
        r = reinforce(c, base, [mat])
        self.assertEqual(r["26"]["reinforce_atk"], 2)
        self.assertEqual(r["23"]["gold"], 5000 - 100 - 2 * 1000)   # plus * 1000 in GetCoin

    def test_rejects_bad_materials(self):
        app, c, init = setup()
        base = init["info"]["41"]["list"][0]["slot_index"]
        self.assertNotEqual(reinforce(c, base, [0])["cmderr"], 0)          # empty box
        self.assertNotEqual(reinforce(c, base, [base])["cmderr"], 0)       # itself
        other, oc = Client(app), None
        create_character(other, nick="Other")
        theirs = other.send("/info/inven/murodem/", "41")["list"][1]["slot_index"]
        self.assertNotEqual(reinforce(c, base, [theirs])["cmderr"], 0)     # someone else's
        squad = give(app, c, 42)
        app.db.run("UPDATE teams SET sub_1=? WHERE uid=? AND idx=1", squad, int(c.uid))
        self.assertNotEqual(reinforce(c, base, [squad])["cmderr"], 0)      # in a squad (string 3010)

    def test_not_enough_gold(self):
        app, c, init = setup()
        base = init["info"]["41"]["list"][0]["slot_index"]
        app.db.run("UPDATE users SET gold=50 WHERE uid=?", int(c.uid))
        mat = give(app, c, 42)
        self.assertNotEqual(reinforce(c, base, [mat])["cmderr"], 0)
        self.assertIn(mat, [m["slot_index"] for m in c.send("/info/inven/murodem/", "41")["list"]])

    def test_tutorial_index_is_saved(self):
        app, c, init = setup()
        base = init["info"]["41"]["list"][0]["slot_index"]
        mat = give(app, c, 42)
        reinforce(c, base, [mat], tutorial_index=40013)
        self.assertEqual(c.send("/info_all/united/murodem/", "601")["15"]["tutorial_index"], 40013)


def sell(c, slots):
    return c.send("/sell/user_monster/murodem/", "57", f"slot_index={';'.join(map(str, slots))}&gold=0")


def evolve(c, base, used, target):
    opt = f"base_monster={base}&used_monster={';'.join(map(str, used))}&evolved_monster={target}&gold=0&leader=0"
    return c.send("/evolve/user_monster/murodem/", "59", opt)


class Sell(unittest.TestCase):
    def test_sell_pays_level_times_price_plus_bonus(self):
        app, c, init = setup()
        a = give(app, c, 42, level=3)                    # Price 50
        b = give(app, c, 36, level=1, reinforce_hp=1)    # Price 50, one "+"
        r = sell(c, [a, b])
        self.assertEqual(r["cmderr"], 0)
        info = r["info"]
        self.assertEqual(info["23"]["gold"], 2000 + 3 * 50 + 1 * 50 + 10000)
        slots = [m["slot_index"] for m in info["41"]["list"]]
        self.assertNotIn(a, slots)
        self.assertNotIn(b, slots)
        self.assertLess(list(info).index("41"), list(info).index("43"))

    def test_cannot_sell_leader_squad_or_foreign(self):
        app, c, init = setup()
        leader = init["info"]["41"]["list"][0]["slot_index"]
        self.assertNotEqual(sell(c, [leader])["cmderr"], 0)
        self.assertNotEqual(sell(c, [987654])["cmderr"], 0)
        self.assertEqual(len(c.send("/info/inven/murodem/", "41")["list"]), 1 + len(handlers.STARTER_EXTRAS))


class Evolve(unittest.TestCase):
    def maxed(self, app, c, mon):
        return give(app, c, mon, level=GD.monster(mon)["max_lv"])

    def test_evolve_consumes_materials_and_resets_level(self):
        app, c, init = setup()
        base = self.maxed(app, c, 1)                     # 1 -> 2 needs [152]
        mat = give(app, c, 152)
        r = evolve(c, base, [mat], 2)
        self.assertEqual(r["cmderr"], 0)
        robot = r["info"]["26"]
        self.assertEqual((robot["slot_index"], robot["mon_index"], robot["total_exp"]), (base, 2, 0))
        self.assertEqual(r["info"]["23"]["gold"], 2000 - GD.monster(1)["max_lv"] * 1 * 100)
        self.assertNotIn("41", r["info"])                # Recv 59 ignores 41; the client edits its list itself
        slots = [m["slot_index"] for m in c.send("/info/inven/murodem/", "41")["list"]]
        self.assertNotIn(mat, slots)

    def test_skill_level_kept_when_skill_is_shared(self):
        app, c, init = setup()
        base = self.maxed(app, c, 1)
        app.db.run("UPDATE monsters SET ns_level=3 WHERE slot_index=?", base)
        r = evolve(c, base, [give(app, c, 152)], 2)      # 1 and 2 share normal skill 189
        self.assertEqual(r["info"]["26"]["ns_level"], 3)

    def test_rejects_wrong_target_level_or_materials(self):
        app, c, init = setup()
        low = give(app, c, 1, level=1)
        self.assertNotEqual(evolve(c, low, [give(app, c, 152)], 2)["cmderr"], 0)          # not max level
        base = self.maxed(app, c, 1)
        self.assertNotEqual(evolve(c, base, [give(app, c, 152)], 3)["cmderr"], 0)         # not its evolution
        self.assertNotEqual(evolve(c, base, [give(app, c, 42)], 2)["cmderr"], 0)          # wrong material
        self.assertNotEqual(evolve(c, base, [], 2)["cmderr"], 0)                          # missing material


if __name__ == "__main__":
    unittest.main()

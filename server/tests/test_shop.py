"""Gem shop: consume_gem 60/61/62/64, free gem packs 90, purchase history 91 (Lobby_Use_Gem, Lobby_List)."""
import base64
import json
import os
import sys
import unittest
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.test_flow import Client, create_character, new_app  # noqa: E402


def setup(gem=10):
    app = new_app()
    c = Client(app)
    create_character(c)
    app.db.run("UPDATE users SET gem=? WHERE uid=?", gem, int(c.uid))
    return app, c


def col(app, c, name):
    return app.db.one(f"SELECT {name} FROM users WHERE uid=?", int(c.uid))[name]


def buy_pack(c, product, market="android"):
    data = base64.b64encode(json.dumps({"productId": product, "orderId": "free"}).encode()).decode()
    opt = f"market={market}&data={urllib.parse.quote(data, safe='')}&sign="
    return c.send("/buy_gem/pay/murodem/", "90", opt)


class EnergyRefill(unittest.TestCase):
    def test_one_gem_fills_energy(self):
        app, c = setup(gem=10)
        app.db.run("UPDATE users SET energy=1 WHERE uid=?", int(c.uid))
        r = c.send("/consume_gem/energy/murodem/", "61")
        self.assertEqual(r["cmderr"], 0)
        self.assertEqual(r["22"]["gem"], 9)
        self.assertEqual(r["25"]["energy"], r["25"]["energy_max"])
        self.assertEqual(col(app, c, "gem"), 9)

    def test_full_energy_is_refused_and_free(self):
        app, c = setup(gem=10)
        r = c.send("/consume_gem/energy/murodem/", "61")
        self.assertNotEqual(r["cmderr"], 0)
        self.assertEqual(col(app, c, "gem"), 10)

    def test_no_gems(self):
        app, c = setup(gem=0)
        app.db.run("UPDATE users SET energy=1 WHERE uid=?", int(c.uid))
        r = c.send("/consume_gem/energy/murodem/", "61")
        self.assertNotEqual(r["cmderr"], 0)
        self.assertEqual(col(app, c, "energy"), 1)


class HangarSlots(unittest.TestCase):
    def test_one_gem_adds_five_slots(self):
        app, c = setup(gem=2)
        r = c.send("/consume_gem/inven_max/murodem/", "60")
        self.assertEqual(r["cmderr"], 0)
        self.assertEqual(r["42"]["inven_max"], 35)
        self.assertEqual(r["22"]["gem"], 1)

    def test_capped_at_500(self):
        app, c = setup(gem=2)
        app.db.run("UPDATE users SET inven_max=500 WHERE uid=?", int(c.uid))
        r = c.send("/consume_gem/inven_max/murodem/", "60")
        self.assertNotEqual(r["cmderr"], 0)
        self.assertEqual(col(app, c, "gem"), 2)

    def test_never_passes_500(self):
        app, c = setup(gem=2)
        app.db.run("UPDATE users SET inven_max=498 WHERE uid=?", int(c.uid))
        r = c.send("/consume_gem/inven_max/murodem/", "60")
        self.assertEqual(r["42"]["inven_max"], 500)


class FriendSlots(unittest.TestCase):
    def test_one_gem_adds_one_slot(self):
        app, c = setup(gem=2)
        before = c.send("/info_all/united/murodem/", "601")["46"]["friend_max"]
        r = c.send("/consume_gem/friend_max/murodem/", "62")
        self.assertEqual(r["cmderr"], 0)
        self.assertEqual(r["46"]["friend_max"], before + 1)
        self.assertEqual(r["22"]["gem"], 1)

    def test_capped_at_100(self):
        app, c = setup(gem=2)
        base = c.send("/info_all/united/murodem/", "601")["46"]["friend_max"]
        app.db.run("UPDATE users SET friend_max_buy=? WHERE uid=?", 100 - base, int(c.uid))
        r = c.send("/consume_gem/friend_max/murodem/", "62")
        self.assertNotEqual(r["cmderr"], 0)
        self.assertEqual(col(app, c, "gem"), 2)


class BuyPilot(unittest.TestCase):
    def test_pilot_costs_its_price(self):
        app, c = setup(gem=30)
        r = c.send("/consume_gem/pilot/murodem/", "64", "index=2")
        self.assertEqual(r["cmderr"], 0)
        self.assertEqual(r["22"]["gem"], 4)                 # OperatorData price 26
        self.assertIn(2, r["95"]["list"])
        self.assertEqual(r["95"]["pilot"], 1)               # buying does not switch pilots

    def test_owned_unknown_or_unaffordable_is_refused(self):
        app, c = setup(gem=30)
        for idx in (1, 99):
            self.assertNotEqual(c.send("/consume_gem/pilot/murodem/", "64", f"index={idx}")["cmderr"], 0)
        app.db.run("UPDATE users SET gem=25 WHERE uid=?", int(c.uid))
        self.assertNotEqual(c.send("/consume_gem/pilot/murodem/", "64", "index=3")["cmderr"], 0)
        self.assertEqual(col(app, c, "gem"), 25)


class GemPacks(unittest.TestCase):
    def test_pack_grants_its_gems_for_free_with_a_first_purchase_bonus(self):
        app, c = setup(gem=0)
        r = buy_pack(c, "gem12")
        self.assertEqual(r["cmderr"], 0)
        self.assertEqual(r["22"]["gem"], 12 + 5)            # Lobby_List: first purchase of 12 shows "+ 5"
        self.assertEqual(r["91"]["count"], 1)               # client hides the bonus once count >= 1
        r = buy_pack(c, "gem85")
        self.assertEqual(r["22"]["gem"], 17 + 85)           # no bonus after the first purchase
        self.assertEqual(r["91"]["count"], 2)

    def test_first_purchase_bonus_per_pack(self):
        for product, gems in (("gem01", 1 + 1), ("gem06", 6 + 3), ("gem30", 30 + 10), ("gem60", 60 + 22),
                              ("gem85", 85 + 35)):
            app, c = setup(gem=0)
            self.assertEqual(buy_pack(c, product)["22"]["gem"], gems, product)

    def test_login_and_snapshot_carry_purchase_count(self):
        app, c = setup(gem=0)
        buy_pack(c, "gem06")
        self.assertEqual(c.send("/login/murodem/", "103", "key=&platform=android")["91"]["count"], 1)
        self.assertEqual(c.send("/info_all/united/murodem/", "601")["91"]["count"], 1)

    def test_tstore_product_ids(self):
        app, c = setup(gem=0)
        r = c.send("/buy_gem/pay/murodem/", "90", "market=tstore&txid=x&appid=0910004886&signdata=")
        self.assertEqual(r["22"]["gem"], 6 + 3)             # first purchase bonus

    def test_unknown_product_is_refused(self):
        app, c = setup(gem=0)
        self.assertNotEqual(buy_pack(c, "gem999")["cmderr"], 0)
        self.assertNotEqual(c.send("/buy_gem/pay/murodem/", "90", "market=android&data=%%%&sign=")["cmderr"], 0)
        self.assertEqual(col(app, c, "gem"), 0)

    def test_purchase_history(self):
        app, c = setup(gem=0)
        empty = c.send("/info/pay/murodem/", "91")
        self.assertEqual((empty["sum"], empty["count"]), (0, 0))
        buy_pack(c, "gem06")
        buy_pack(c, "gem30")
        info = c.send("/info/pay/murodem/", "91")
        self.assertEqual((info["sum"], info["count"]), (6 + 3 + 30, 2))
        self.assertGreater(info["last_ts"], 0)


if __name__ == "__main__":
    unittest.main()

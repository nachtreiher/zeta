"""Replays the 1.5.2.0 client's request sequences (GameManager._CreateNewChar / GetPlayerInfo)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lz import handlers  # noqa: E402
from lz.app import App  # noqa: E402
from lz.db import DB  # noqa: E402
from lz.gamedata import GameData  # noqa: E402

GD = GameData()


class Client:
    """Builds URLs the way PacketParser.PacketLoad does."""

    def __init__(self, app):
        self.app, self.uid, self.token = app, "", "0"

    def send(self, command, pkt, option="", login=False, use_token=True, use_uid=None):
        url = command
        if use_uid if use_uid is not None else not login:
            url += self.uid or "000000000"
        if use_token:
            url += "?token=" + self.token + ("&" + option if option else "")
        elif option:
            url += "?" + option
        status, body = self.app.handle(url)
        assert status == 200, (url, status)
        if "syserr" in body:
            return body
        data = body[pkt]
        if data.get("cmderr", 0) == 0:
            if "2" in data:
                self.uid = data["2"]["uid"]
            if "3" in data:
                self.token = data["3"]["token"]
        return data


def new_app():
    return App(DB(":memory:"), GD, log=lambda *_: None)


def create_character(c, nick="Pilot", base=5, udid="dev1"):
    assert c.send("/new/murodel/", "101", f"password=abcDEF123&udid={udid}&lang_index=1",
                  login=True, use_token=False)["cmderr"] == 0
    c.send("/login/murodel/" + c.uid, "102", f"password=abcDEF123&udid={udid}", login=True, use_token=False)
    c.send("/login/murodem/", "103", "key=&platform=android")
    init = c.send("/init/user/murodem/", "10", f"nick={nick}&base_type={base}")
    c.send("/set_ship/pilot/murodem/", "97", "index=10000")
    leader = init["info"]["41"]["list"][0]["slot_index"]
    c.send("/set/leader/murodem/", "70", f"slot_index={leader}")
    return init


class NewPlayerFlow(unittest.TestCase):
    def test_account_creation_returns_uid_and_token(self):
        c = Client(new_app())
        create_character(c)
        self.assertEqual(c.uid, "1000000001")
        self.assertEqual(len(c.token), 32)

    def test_init_gives_starter_in_team_one(self):
        c = Client(new_app())
        init = create_character(c, base=9)
        info = init["info"]
        inv = info["41"]["list"]
        self.assertEqual([m["mon_index"] for m in inv], [9] + handlers.STARTER_EXTRAS)
        self.assertEqual(info["43"]["list"][0]["leader"], inv[0]["slot_index"])
        self.assertEqual(info["40"]["nick"], "Pilot")
        self.assertEqual(info["25"]["energy"], 20)
        self.assertEqual(list(info).index("41") < list(info).index("43"), True)

    def test_returning_login_sees_same_state(self):
        app = new_app()
        c = Client(app)
        create_character(c, nick="Zeta")
        # app restart on the device: token flow again, then info_all
        c2 = Client(app)
        c2.uid = c.uid
        c2.send("/login/murodel/" + c.uid, "102", "password=abcDEF123&udid=dev1", login=True, use_token=False)
        c2.send("/login/murodem/", "103", "key=&platform=android")
        info = c2.send("/info_all/united/murodem/", "601")
        self.assertEqual(info["40"]["nick"], "Zeta")
        self.assertEqual(len(info["41"]["list"]), 1 + len(handlers.STARTER_EXTRAS))
        self.assertEqual(c2.send("/get/leader/murodem/", "72")["slot_index"], info["41"]["list"][0]["slot_index"])

    def test_wrong_password_is_rejected(self):
        app = new_app()
        c = Client(app)
        create_character(c)
        bad = c.send("/login/murodel/" + c.uid, "102", "password=nope&udid=dev1", login=True, use_token=False)
        self.assertEqual(bad["cmderr"], 104)

    def test_bad_token_is_syserr(self):
        c = Client(new_app())
        create_character(c)
        c.token = "forged"
        self.assertEqual(c.send("/info_all/united/murodem/", "601"), {"syserr": 4})

    def test_unimplemented_endpoint_still_answers(self):
        c = Client(new_app())
        create_character(c)
        self.assertEqual(c.send("/ping/common/murodem/", "203"), {"cmderr": 0})

    def test_set_team_rejects_unowned_slots(self):
        c = Client(new_app())
        init = create_character(c)
        mine = init["info"]["41"]["list"][0]["slot_index"]
        opts = "&".join([f"leader_1={mine}", "sub_1_1=999"] + [f"leader_{i}=0" for i in range(2, 6)])
        res = c.send("/set/team/murodem/", "49", opts + "&tutorial_index=20003")
        team1 = res["43"]["list"][0]
        self.assertEqual((team1["leader"], team1["sub_1"]), (mine, 0))
        self.assertEqual(res["15"]["tutorial_index"], 20003)

    def test_first_login_grants_newcomer_day1_and_join_date(self):
        c = Client(new_app())
        assert c.send("/new/murodel/", "101", "password=pw&udid=d", login=True, use_token=False)["cmderr"] == 0
        c.send("/login/murodel/" + c.uid, "102", "password=pw&udid=d", login=True, use_token=False)
        res = c.send("/login/murodem/", "103", "key=&platform=android")
        self.assertEqual(res["309"]["sum"], 1)
        self.assertRegex(res["309"]["join_date"], r"^\d{8}$")
        rtype, num = GD.newcomer[1]
        self.assertEqual(rtype, 9)  # zeta ticket
        self.assertEqual(res["30"]["zeta_ticket"], num)
        again = c.send("/login/murodem/", "103", "key=&platform=android")  # same day: no second grant
        self.assertEqual(again["30"]["zeta_ticket"], num)

    def test_version_needs_no_token(self):
        c = Client(new_app())
        res = c.send("/version_info/common/murodem/", "210", use_token=False)
        self.assertEqual(res["202"]["version_android"], "1.5.2.0")


if __name__ == "__main__":
    unittest.main()

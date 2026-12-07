"""Admin panel API (lz/admin.py): player edits, robots, pilots, VIP, mail, events.json, rankings, chat."""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lz import admin, handlers, ranking  # noqa: E402
from lz.chat import ChatHub  # noqa: E402
from lz.events import Events  # noqa: E402
from tests.test_flow import GD, Client, create_character, new_app  # noqa: E402


def setup(events=None):
    app = new_app()
    if events is not None:
        app.events = events
    c = Client(app)
    create_character(c, nick="Alpha")
    api = admin.AdminApi(app.db, GD, app.events, log=lambda *_: None)
    return app, c, api, int(c.uid)


class Players(unittest.TestCase):
    def test_list_and_detail(self):
        _, _, api, uid = setup()
        st, out = api.handle("GET", "/api/players")
        self.assertEqual(st, 200)
        self.assertEqual([p["nick"] for p in out["players"]], ["Alpha"])
        st, p = api.handle("GET", f"/api/players/{uid}")
        self.assertEqual(len(p["robot_list"]), 3)
        self.assertEqual(p["robot_list"][0]["squad"], "Friend leader, Squad 1 leader")   # the starter
        self.assertEqual(p["pilots_owned"], [1])
        self.assertEqual(api.handle("GET", "/api/players/1")[0], 404)

    def test_edit_balances_is_seen_by_the_game(self):
        _, c, api, uid = setup()
        st, p = api.handle("POST", f"/api/players/{uid}", {"gem": 500, "gold": "12345", "nick": "Beta"})
        self.assertEqual(st, 200, p)
        info = c.send("/info_all/united/murodem/", "601")
        self.assertEqual(info["22"]["gem"], 500)
        self.assertEqual(info["23"]["gold"], 12345)

    def test_level_sets_exp_and_limits_are_checked(self):
        _, _, api, uid = setup()
        st, p = api.handle("POST", f"/api/players/{uid}", {"level": 10})
        self.assertEqual(p["level"], 10)
        st, err = api.handle("POST", f"/api/players/{uid}", {"gem": -1})
        self.assertEqual(st, 400)
        st, err = api.handle("POST", f"/api/players/{uid}", {"inven_max": 10_000})
        self.assertEqual(st, 400)
        st, err = api.handle("POST", f"/api/players/{uid}", {"nick": "  "})
        self.assertEqual(st, 400)


class Robots(unittest.TestCase):
    def test_add_edit_delete(self):
        _, c, api, uid = setup()
        st, p = api.handle("POST", f"/api/players/{uid}/robots", {"id": 44, "level": 5, "count": 2, "hp": 3})
        self.assertEqual(st, 200, p)
        new = [r for r in p["robot_list"] if r["id"] == 44]
        self.assertEqual([(r["level"], r["hp"]) for r in new], [(5, 3), (5, 3)])
        inv = c.send("/info_all/united/murodem/", "601")["41"]["list"]
        self.assertEqual(len(inv), 5)
        slot = new[0]["slot"]
        st, p = api.handle("POST", f"/api/robots/{slot}", {"level": 999})
        self.assertEqual(st, 400)
        max_lv = GD.monster(44)["max_lv"]
        st, p = api.handle("POST", f"/api/robots/{slot}", {"level": max_lv, "atk": 99, "locked": True})
        r = next(r for r in p["robot_list"] if r["slot"] == slot)
        self.assertEqual((r["level"], r["atk"], r["locked"]), (max_lv, 99, True))
        st, p = api.handle("DELETE", f"/api/robots/{slot}", {})
        self.assertNotIn(slot, [r["slot"] for r in p["robot_list"]])

    def test_squad_leader_cannot_be_deleted_but_members_are_unlinked(self):
        app, c, api, uid = setup()
        robots = api.handle("GET", f"/api/players/{uid}")[1]["robot_list"]
        leader, member = robots[0]["slot"], robots[1]["slot"]
        c.send("/set/team/murodem/", "49", f"leader_1={leader}&sub_1_1={member}")
        self.assertEqual(api.handle("DELETE", f"/api/robots/{leader}", {})[0], 409)
        self.assertEqual(api.handle("DELETE", f"/api/robots/{member}", {})[0], 200)
        team = app.db.one("SELECT sub_1 FROM teams WHERE uid=? AND idx=1", uid)
        self.assertEqual(team["sub_1"], 0)

    def test_unknown_robot(self):
        _, _, api, uid = setup()
        self.assertEqual(api.handle("POST", f"/api/players/{uid}/robots", {"id": 999999})[0], 400)


class Pilots(unittest.TestCase):
    def test_give_select_remove(self):
        _, _, api, uid = setup()
        st, p = api.handle("POST", f"/api/players/{uid}/pilots", {"pilot": 3, "owned": True})
        self.assertEqual(sorted(p["pilots_owned"]), [1, 3])
        st, p = api.handle("POST", f"/api/players/{uid}/pilots", {"pilot": 3, "select": True})
        self.assertEqual(p["pilot"], 3)
        self.assertEqual(api.handle("POST", f"/api/players/{uid}/pilots", {"pilot": 3, "owned": False})[0], 409)
        self.assertEqual(api.handle("POST", f"/api/players/{uid}/pilots", {"pilot": 1, "owned": False})[0], 400)


class Mail(unittest.TestCase):
    def test_send_with_robot_attachment_and_claim_in_game(self):
        _, c, api, uid = setup()
        st, out = api.handle("POST", "/api/mail", {"uids": [uid], "text": "hi",
                                                  "attach": {"type": 5, "id": 44, "level": 3, "number": 1}})
        self.assertEqual((st, out), (200, {"sent": 1}))
        mail = c.send("/receive/mail/murodem/", "81")["84"]["list"]
        self.assertEqual(mail[0]["attach_list"][0]["id"], 44)
        got = c.send("/read/mail/murodem/", "85", f"mail_id={mail[0]['id']}")
        self.assertIn(44, [m["mon_index"] for m in got["41"]["list"]])

    def test_send_to_all_and_delete(self):
        app, _, api, uid = setup()
        other = Client(app)
        create_character(other, nick="Other")
        st, out = api.handle("POST", "/api/mail", {"all": True, "text": "x", "attach": {"type": 3, "number": 10}})
        self.assertEqual(out["sent"], 2)
        mail_id = api.handle("GET", f"/api/players/{uid}")[1]["mail"][0]["id"]
        st, p = api.handle("DELETE", f"/api/mail/{mail_id}", {})
        self.assertEqual(p["mail"], [])

    def test_validation(self):
        _, _, api, uid = setup()
        self.assertEqual(api.handle("POST", "/api/mail", {"uids": [uid], "text": ""})[0], 400)
        self.assertEqual(api.handle("POST", "/api/mail", {"uids": [], "text": "x"})[0], 400)
        self.assertEqual(api.handle("POST", "/api/mail", {"uids": [uid], "text": "x",
                                                          "attach": {"type": 4, "number": 1}})[0], 400)


class EventsFile(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "events.json")
        with open(self.path, "w", encoding="utf-8") as fh:
            json.dump({"skillup_events": []}, fh)

    def tearDown(self):
        self.dir.cleanup()

    def test_save_valid_file_and_game_sees_it(self):
        _, c, api, _ = setup(Events(self.path))
        text = json.dumps({"skillup_events": [{"value": 300, "always": True}]})
        st, out = api.handle("PUT", "/api/events", {"text": text})
        self.assertEqual(st, 200, out)
        self.assertEqual(out["active"]["skillup"][0]["event_value"], 300)
        self.assertEqual(api.handle("GET", "/api/events")[1]["text"].strip(), text)

    def test_bad_json_or_bad_entries_are_refused_and_file_kept(self):
        _, _, api, _ = setup(Events(self.path))
        self.assertEqual(api.handle("PUT", "/api/events", {"text": "{oops"})[0], 400)
        st, out = api.handle("PUT", "/api/events", {"text": json.dumps({"gem_events": [{"always": True}]})})
        self.assertEqual(st, 400)   # missing "bonus"
        st, out = api.handle("PUT", "/api/events", {"text": json.dumps({"dungeon_events": [
            {"planet": 20, "type": 1, "value": 200, "start": "tomorrow", "end": "x"}]})})
        self.assertEqual(st, 400)
        with open(self.path, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh), {"skillup_events": []})

    def test_news_reaches_the_game_and_pipe_is_refused(self):
        _, c, api, _ = setup(Events(self.path))
        news = lambda: c.send("/notice/common/murodem/", "201", "lang_index=1")["notice"]  # noqa: E731
        self.assertEqual(news(), "Welcome to the ZETA server.|")   # no "news" key: the default text
        st, out = api.handle("PUT", "/api/events", {"text": json.dumps({"news": "Line 1\n[FF0000]Line 2"})})
        self.assertEqual(st, 200, out)
        self.assertEqual(news(), "Line 1\n[FF0000]Line 2|")
        self.assertEqual(api.handle("PUT", "/api/events", {"text": json.dumps({"news": "a|b"})})[0], 400)
        self.assertEqual(api.handle("PUT", "/api/events", {"text": json.dumps({"news": 5})})[0], 400)
        self.assertEqual(news(), "Line 1\n[FF0000]Line 2|")   # the refused files changed nothing

    def test_coupons_are_checked_and_listed(self):
        _, c, api, _ = setup(Events(self.path))

        def put(coupons):
            return api.handle("PUT", "/api/events", {"text": json.dumps({"coupons": coupons})})
        good = {"code": "welcome26", "reward": [3, 10], "always": True}
        for bad in ({**good, "code": "SHORT"}, {**good, "code": "TOOLONGCODE1"}, {**good, "code": "BAD-CODE1"},
                    {**good, "reward": [4, 1]}, {**good, "reward": [5, 1, 999999, 1]}, {**good, "reward": []},
                    {**good, "uses": -1}, {"code": "WELCOME26", "reward": [3, 10]}):
            self.assertEqual(put([bad])[0], 400, bad)
        self.assertEqual(put([good, {**good, "code": "WELCOME26"}])[0], 400)   # the same code twice
        st, out = put([good])
        self.assertEqual(st, 200, out)
        self.assertEqual(c.send("/static_coupon/coupon/murodem/", "700", "code=WELCOME26")["cmderr"], 0)
        live = api.handle("GET", "/api/events")[1]["active"]["coupons"]
        self.assertEqual(live, [{"code": "WELCOME26", "reward": [3, 10, 0, 0], "uses": 0, "used": 1,
                                 "end_ts": live[0]["end_ts"]}])


class NewFeatures(unittest.TestCase):
    def test_vip_add_and_end(self):
        app, c, api, uid = setup()
        day = handlers.DAY_MS
        st, p = api.handle("POST", f"/api/players/{uid}/vip", {"type": 1, "days": 7})
        self.assertEqual(st, 200, p)
        self.assertLess(abs(p["vip_end"] - api.clock() - 7 * day), 60_000)
        p = api.handle("POST", f"/api/players/{uid}/vip", {"type": 2, "days": 3})[1]
        self.assertEqual(p["vip"], 2)
        self.assertGreater(p["vip_end"], p["vvip_end"])   # VIP waits behind VVIP
        p = api.handle("POST", f"/api/players/{uid}/vip", {"type": 2, "days": 0})[1]
        self.assertEqual((p["vip"], p["vvip_end"]), (1, 0))
        self.assertLessEqual(p["vip_end"] - api.clock(), 7 * day)   # the waiting part is given back
        p = api.handle("POST", f"/api/players/{uid}/vip", {"type": 1, "days": 0})[1]
        self.assertEqual(p["vip"], 0)
        self.assertEqual(api.handle("POST", f"/api/players/{uid}/vip", {"type": 3, "days": 1})[0], 400)

    def test_player_extras_and_rankings(self):
        app, c, api, uid = setup()
        c.send("/youtube_event/event/murodem/", "308")
        ranking.add_points(app.db, uid, ranking.season(ranking.LEAGUE, api.clock()), 25)
        p = api.handle("GET", f"/api/players/{uid}")[1]
        self.assertEqual(p["social"], ["Video"])
        self.assertEqual(p["league"], {"points": 25, "rank": 1})
        self.assertEqual((p["referred_by"], p["referrals"], p["coupons"]), (None, [], []))
        r = api.handle("GET", "/api/rankings")[1]
        self.assertEqual(r["league"][0]["top"], [{"uid": uid, "nick": "Alpha", "value": 25, "rank": 1}])
        self.assertEqual(r["league"][1]["top"], [])
        self.assertNotIn(r["time_attack"][0]["planet"], ("", "Time Attack"))

    def test_chat_broadcast(self):
        app = setup()
        api = admin.AdminApi(app[0].db, GD, app[0].events, log=lambda *_: None, chat=ChatHub(log=lambda *_: None))
        self.assertEqual(api.handle("POST", "/api/chat", {"text": " "})[0], 400)
        self.assertEqual(api.handle("POST", "/api/chat", {"text": "x" * 256})[0], 400)
        st, out = api.handle("POST", "/api/chat", {"text": "Server restart in 5 minutes"})
        self.assertEqual((st, out), (200, {"sent": 0}))
        recent = api.handle("GET", "/api/chat")[1]["recent"]
        self.assertEqual((recent[0]["nick"], recent[0]["text"], recent[0]["channel"]),
                         ("GM", "Server restart in 5 minutes", 0))
        self.assertEqual(setup()[2].handle("POST", "/api/chat", {"text": "x"})[0], 400)   # no chat server


class Meta(unittest.TestCase):
    def test_names(self):
        _, _, api, _ = setup()
        meta = api.handle("GET", "/api/meta")[1]
        robots = {r["id"]: r for r in meta["robots"]}
        self.assertEqual(robots[1]["name"], "Victo")
        self.assertEqual(meta["pilots"][0]["name"], "Mai Lynn")
        planets = {p["id"]: p for p in meta["planets"]}
        self.assertEqual(planets[20]["name"], "Mars")
        self.assertEqual(planets[1010]["category"], 1)
        self.assertNotIn(1000110, planets)   # time attack is not a planet for events
        self.assertEqual(api.handle("GET", "/api/overview")[1]["pilots"], 1)


if __name__ == "__main__":
    unittest.main()

"""Friends: request (/add_friend/mail/ -> type-2 mail), accept 47, remove 48, list 45, search 71 (reply 190),
friend helpers (10 helper points once a day)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lz import handlers  # noqa: E402
from tests.test_dungeon import done_option  # noqa: E402
from tests.test_flow import Client, create_character, new_app  # noqa: E402


def two_players():
    app = new_app()
    a, b = Client(app), Client(app)
    create_character(a, nick="Alice")
    create_character(b, nick="Bob")
    return app, a, b


def request(src, dst):
    return src.send("/add_friend/mail/murodem/", "None", f"to_uid={dst.uid}")


def requests_of(c):
    return [m for m in c.send("/receive/mail/murodem/", "81")["84"]["list"] if m["type"] == handlers.MAIL_FRIEND_REQUEST]


def accept(c, other):
    return c.send("/add/friend/murodem/", "47", f"friend_id={other.uid}")


def friends_of(c):
    return c.send("/info/friend/murodem/", "45")["list"]


def befriend(a, b):
    request(a, b)
    accept(b, a)


class Requests(unittest.TestCase):
    def test_request_arrives_as_type_2_mail_from_the_sender(self):
        app, a, b = two_players()
        self.assertEqual(request(a, b)["cmderr"], 0)
        (m,) = requests_of(b)
        self.assertEqual(m["from_user"]["uid"], int(a.uid))
        self.assertEqual(m["from_user"]["nick"], "Alice")
        request(a, b)                                          # asking twice does not pile up mails
        self.assertEqual(len(requests_of(b)), 1)

    def test_request_to_nobody_or_self_or_friend_is_refused(self):
        app, a, b = two_players()
        self.assertEqual(a.send("/add_friend/mail/murodem/", "None", "to_uid=1999999999")["cmderr"], 104)
        self.assertNotEqual(request(a, a)["cmderr"], 0)
        befriend(a, b)
        self.assertNotEqual(request(a, b)["cmderr"], 0)


class Accept(unittest.TestCase):
    def test_accept_makes_both_friends(self):
        app, a, b = two_players()
        request(a, b)
        r = accept(b, a)
        self.assertEqual(r["cmderr"], 0)
        self.assertEqual([f["uid"] for f in r["45"]["list"]], [int(a.uid)])
        self.assertEqual([f["uid"] for f in friends_of(a)], [int(b.uid)])
        entry = friends_of(a)[0]
        self.assertEqual(entry["nick"], "Bob")
        self.assertGreater(entry["add_ts"], 0)
        self.assertIn("monster_id", entry)

    def test_accept_without_request_is_refused(self):
        app, a, b = two_players()
        self.assertNotEqual(accept(b, a)["cmderr"], 0)
        self.assertEqual(friends_of(b), [])

    def test_crossed_requests_are_cleared(self):
        app, a, b = two_players()
        request(a, b)
        request(b, a)
        accept(b, a)
        self.assertEqual(requests_of(a), [])                   # b's request to a is settled too

    def test_full_friend_list_is_refused(self):
        app, a, b = two_players()
        request(a, b)
        app.db.run("UPDATE users SET friend_max_buy=-1000 WHERE uid=?", int(b.uid))   # no room left
        self.assertNotEqual(accept(b, a)["cmderr"], 0)


class RemoveAndSearch(unittest.TestCase):
    def test_remove_ends_it_for_both(self):
        app, a, b = two_players()
        befriend(a, b)
        r = a.send("/remove/friend/murodem/", "48", f"friend_id={b.uid}")
        self.assertEqual(r["cmderr"], 0)
        self.assertEqual(r["45"]["list"], [])
        self.assertEqual(friends_of(b), [])

    def test_search(self):
        app, a, b = two_players()
        r = a.send("/search/friend/murodem/", "71", f"friend_id={b.uid}")
        self.assertEqual(r["cmderr"], 0)
        self.assertEqual(r["190"]["uid"], int(b.uid))
        self.assertEqual(r["190"]["nick"], "Bob")
        self.assertGreater(r["190"]["friend_max"], 0)
        self.assertEqual(r["info"]["friend_num"], 0)
        self.assertEqual(a.send("/search/friend/murodem/", "71", "friend_id=1999999999")["cmderr"], 104)


class FriendHelpers(unittest.TestCase):
    def clear_with(self, c, friend):
        c.send("/start/dungeon/murodem/", "52", f"dungeon_id=11&team_id=1&friend_id={friend}")
        c.send("/done/dungeon/murodem/", "53", done_option(11, friend=friend))
        return c.send("/info/helper/murodem/", "27")["point"]

    def test_friend_helper_gives_10_points_once_a_day(self):
        app, a, b = two_players()
        befriend(a, b)
        self.assertEqual(self.clear_with(a, b.uid), 10)
        self.assertEqual(self.clear_with(a, b.uid), 10)        # used today: nothing more
        self.assertGreater(friends_of(a)[0]["used_ts"], 0)

    def test_friends_are_not_listed_as_adventurers(self):
        app, a, b = two_players()
        befriend(a, b)
        uids = [x["uid"] for x in a.send("/list/adventurer/murodem/", "50")["list"]]
        self.assertNotIn(int(b.uid), uids)


if __name__ == "__main__":
    unittest.main()

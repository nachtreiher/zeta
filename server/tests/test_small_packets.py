"""Game data transfer (150/151), ping (203), skill-up time (208), image notices (216), social rewards (306-308)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lz.app import App  # noqa: E402
from lz.db import DB  # noqa: E402
from lz.events import Events  # noqa: E402
from tests.test_flow import GD, Client, create_character  # noqa: E402

PASSWORD = "abcDEF123"    # tests.test_flow.create_character


def world(events=None):
    app = App(DB(":memory:"), GD, log=lambda *_: None, events=Events(data=events or {}))
    c = Client(app)
    create_character(c)
    return app, c


class TransferTest(unittest.TestCase):
    def setUp(self):
        self.app, self.c = world()

    def setting(self, value, password=PASSWORD):
        return self.c.send("/set_relocate/data_relocate/murodel/", "150", f"password={password}&udid=dev1&set={value}")

    def transfer(self, password=PASSWORD):
        other = Client(self.app)          # the new device: uid in the path, no token
        return other.send("/relocate/data_relocate/murodel/" + self.c.uid, "151",
                          f"password={password}&udid=dev2&new_password=NEWPASS", login=True, use_token=False)

    def test_transfer_needs_the_setting(self):
        self.assertEqual(self.transfer()["cmderr"], 107)

    def test_setting_needs_the_passcode(self):
        self.assertEqual(self.setting(1, password="wrong")["cmderr"], 104)

    def test_transfer_moves_the_account_once(self):
        self.assertIs(self.setting(1)["set"], True)
        self.assertEqual(self.transfer()["cmderr"], 0)
        # the old device is logged out, the new passcode logs in, and the setting is off again
        self.assertEqual(self.c.send("/ping/common/murodem/", "203").get("syserr"), 4)
        new = Client(self.app)
        r = new.send("/login/murodel/" + self.c.uid, "102", "password=NEWPASS&udid=dev2", login=True, use_token=False)
        self.assertEqual(r["cmderr"], 0)
        self.assertEqual(self.transfer(password="NEWPASS")["cmderr"], 107)

    def test_setting_can_be_turned_off(self):
        self.setting(1)
        self.assertIs(self.setting(0)["set"], False)
        self.assertEqual(self.transfer()["cmderr"], 107)


class SmallPacketsTest(unittest.TestCase):
    def test_ping_marks_the_player_seen(self):
        app, c = world()
        app.db.run("UPDATE users SET last_seen_ts=0 WHERE uid=?", int(c.uid))
        self.assertEqual(c.send("/ping/common/murodem/", "203")["cmderr"], 0)
        self.assertGreater(app.db.one("SELECT last_seen_ts FROM users WHERE uid=?", int(c.uid))["last_seen_ts"], 0)

    def test_skillup_time_matches_the_602_list(self):
        app, c = world()
        times = c.send("/event_ts_all/united/murodem/", "602")
        self.assertEqual(c.send("/skillup_event_ts/common/murodem/", "208")["timestamp"], times["208"]["timestamp"])

    def test_no_image_notice_closes_the_popup(self):
        app, c = world()
        self.assertEqual(c.send("/notice_xml/common/murodem/", "216", "lang_index=1")["notice_xml"], "<Notices></Notices>")

    def test_image_notices(self):
        app, c = world({"image_notices": [
            {"image": "http://h/n/1.png", "link": "http://h/a?x=1&y=2", "always": True},
            {"image": "http://h/n/2.png", "always": True},
            {"image": "http://h/n/old.png", "start": "2001-01-01", "end": "2001-01-02"}]})
        xml = c.send("/notice_xml/common/murodem/", "216", "lang_index=1")["notice_xml"]
        self.assertEqual(xml, "<Notices>"
                         "<Notice><FileName>http://h/n/1.png</FileName><LinkUrl>http://h/a?x=1&amp;amp;y=2</LinkUrl></Notice>"
                         "<Notice><FileName>http://h/n/2.png</FileName><LinkUrl>http://h/n/2.png</LinkUrl></Notice>"
                         "</Notices>")

    def test_social_rewards_give_one_gem_each_once(self):
        app, c = world()
        gems = lambda: app.db.one("SELECT gem FROM users WHERE uid=?", int(c.uid))["gem"]  # noqa: E731
        start = gems()
        for path, pkt in (("/facebook_event/event/murodem/", "306"), ("/twitter_event/event/murodem/", "307"),
                          ("/youtube_event/event/murodem/", "308"), ("/review_event/event/murodem/", "305")):
            r = c.send(path, pkt)
            self.assertEqual(r["22"]["gem"], gems())
            self.assertNotIn("22", c.send(path, pkt))
        self.assertEqual(gems(), start + 4)


if __name__ == "__main__":
    unittest.main()

"""Mailbox: 81 list (reply 84), 85 read + claim attachment, 83 delete, /send/mail/ friend mail."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lz import handlers  # noqa: E402
from tests.test_flow import Client, create_character, new_app  # noqa: E402


def setup():
    app = new_app()
    c = Client(app)
    create_character(c)
    return app, c


def mails(c):
    return c.send("/receive/mail/murodem/", "81")["84"]["list"]


def col(app, c, name):
    return app.db.one(f"SELECT {name} FROM users WHERE uid=?", int(c.uid))[name]


class RewardMail(unittest.TestCase):
    def test_list_shows_reward_mail(self):
        app, c = setup()
        handlers.send_mail(app.db, int(c.uid), "Thanks for testing", attach=(3, 10))
        (m,) = mails(c)
        self.assertEqual(m["type"], handlers.MAIL_REWARD)
        self.assertEqual(m["from_user"], "GM")
        self.assertEqual(m["content"], "Thanks for testing")
        self.assertFalse(m["read"])
        self.assertEqual(m["attach_list"], [{"type": 3, "number": 10, "id": 0, "level": 0}])

    def test_read_claims_gems_once(self):
        app, c = setup()
        gem = col(app, c, "gem")
        mid = handlers.send_mail(app.db, int(c.uid), "10 gems", attach=(3, 10))
        r = c.send("/read/mail/murodem/", "85", f"mail_id={mid}")
        self.assertEqual(r["cmderr"], 0)
        self.assertEqual(r["22"]["gem"], gem + 10)
        self.assertTrue(r["84"]["list"][0]["read"])
        c.send("/read/mail/murodem/", "85", f"mail_id={mid}")      # already read: nothing more
        self.assertEqual(col(app, c, "gem"), gem + 10)

    def test_read_claims_robot(self):
        app, c = setup()
        before = len(c.send("/info/inven/murodem/", "41")["list"])
        mid = handlers.send_mail(app.db, int(c.uid), "A robot", attach=(5, 1, 44, 5))
        r = c.send("/read/mail/murodem/", "85", f"mail_id={mid}")
        inv = r["41"]["list"]
        self.assertEqual(len(inv), before + 1)
        self.assertEqual(inv[-1]["mon_index"], 44)
        self.assertGreater(inv[-1]["total_exp"], 0)                 # level 5

    def test_other_rewards(self):
        app, c = setup()
        for rtype, key, column in ((1, "23", "gold"), (2, "27", "helper_point"), (8, "29", "ticket"),
                                   (9, "30", "zeta_ticket")):
            before = col(app, c, column)
            mid = handlers.send_mail(app.db, int(c.uid), "x", attach=(rtype, 7))
            r = c.send("/read/mail/murodem/", "85", f"mail_id={mid}")
            self.assertEqual(col(app, c, column), before + 7, column)
            self.assertIn(key, r)

    def test_delete(self):
        app, c = setup()
        mid = handlers.send_mail(app.db, int(c.uid), "bye")
        r = c.send("/remove/mail/murodem/", "83", f"mail_id={mid}")
        self.assertEqual(r["cmderr"], 0)
        self.assertEqual(r["84"]["list"], [])
        self.assertEqual(mails(c), [])

    def test_someone_elses_mail_is_refused(self):
        app, c = setup()
        other = Client(app)
        create_character(other, nick="Other")
        mid = handlers.send_mail(app.db, int(other.uid), "not yours", attach=(3, 10))
        self.assertNotEqual(c.send("/read/mail/murodem/", "85", f"mail_id={mid}")["cmderr"], 0)
        self.assertNotEqual(c.send("/remove/mail/murodem/", "83", f"mail_id={mid}")["cmderr"], 0)
        self.assertEqual(len(mails(other)), 1)


class FriendMail(unittest.TestCase):
    def test_send_mail_to_another_player(self):
        app, c = setup()
        other = Client(app)
        create_character(other, nick="Other")
        self.assertNotEqual(c.send("/send/mail/murodem/", "None", f"subject=A&content=Hi&fid={other.uid}")["cmderr"], 0)
        c.send("/add_friend/mail/murodem/", "None", f"to_uid={other.uid}")
        other.send("/add/friend/murodem/", "47", f"friend_id={c.uid}")
        other.send("/remove/mail/murodem/", "83", f"mail_id={mails(other)[0]['id']}")   # the request mail
        r = c.send("/send/mail/murodem/", "None", f"subject=A&content=Hello%20there&fid={other.uid}")
        self.assertEqual(r["cmderr"], 0)
        (m,) = mails(other)
        self.assertEqual(m["type"], handlers.MAIL_FRIEND)
        self.assertEqual(m["content"], "Hello there")
        self.assertEqual(m["from_user"]["uid"], int(c.uid))
        self.assertEqual(m["from_user"]["nick"], "Pilot")
        self.assertNotIn("attach_list", m)

    def test_unknown_recipient_or_empty_text_is_refused(self):
        app, c = setup()
        self.assertNotEqual(c.send("/send/mail/murodem/", "None", "subject=A&content=Hi&fid=1999999999")["cmderr"], 0)
        self.assertNotEqual(c.send("/send/mail/murodem/", "None", f"subject=A&content=&fid={c.uid}")["cmderr"], 0)


if __name__ == "__main__":
    unittest.main()

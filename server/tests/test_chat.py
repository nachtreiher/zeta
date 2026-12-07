"""Chat: 400 send_chat, 401 update_channel and the TCP chat socket (lz/chat.py)."""
import os
import socket
import struct
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lz import chat  # noqa: E402
from lz.app import App  # noqa: E402
from lz.db import DB  # noqa: E402
from lz.events import Events  # noqa: E402
from tests.test_flow import GD, Client, create_character  # noqa: E402


def join_frame(uid, channel, nick):
    """What Chat_Manager._TChatJoin sends."""
    return chat.JOIN_KEY + struct.pack(">QH", uid, channel) + nick.encode("utf-8")


def recv_exact(sock, size):
    data = b""
    while len(data) < size:
        part = sock.recv(size - len(data))
        if not part:
            raise ConnectionError("closed")
        data += part
    return data


def read_frame(sock):
    """Parse one frame the way Chat_Manager.ReceiveComplete does: (type, uid, nick, message)."""
    kind, length = struct.unpack(">BH", recv_exact(sock, 3))
    body = recv_exact(sock, length)
    uid, n = struct.unpack(">IB", body[:5])
    nick = body[5:5 + n].decode("utf-8")
    m = body[5 + n]
    return kind, uid, nick, body[6 + n:6 + n + m].decode("utf-8")


def read_capsule(sock):
    """Parse a type 2 frame the way Chat_Manager.ReceiveComplete does: [(nick, robot index)]."""
    kind, length = struct.unpack(">BH", recv_exact(sock, 3))
    body = recv_exact(sock, length)
    assert kind == chat.TYPE_CAPSULE, kind
    _, gap, count = struct.unpack(">qIH", body[:14])
    out, at = [], 14
    for _ in range(count):
        n = body[at]
        nick = body[at + 1:at + 1 + n].decode("utf-8")
        robot, = struct.unpack(">H", body[at + 1 + n:at + 3 + n])
        out.append((nick, robot))
        at += 3 + n
    return out


def robot_with_stars(stars):
    return next(i for i, _ in GD.gacha.pools["rare"] if GD.monster(i)["rare"] == stars)


class ChatTest(unittest.TestCase):
    def setUp(self):
        self.hub = chat.ChatHub(log=lambda *_: None)
        self.port = self.hub.serve(port=0, host="127.0.0.1")
        self.app = App(DB(":memory:"), GD, log=lambda *_: None, events=Events(data={}), chat=self.hub)
        self.socks = []

    def tearDown(self):
        for s in self.socks:
            s.close()
        self.hub.stop()

    def player(self, nick):
        c = Client(self.app)
        create_character(c, nick=nick, udid=nick)
        return c

    def connect(self, c, channel=chat.DEFAULT_CHANNEL):
        s = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        self.socks.append(s)
        s.sendall(join_frame(int(c.uid), channel, "ignored"))
        for _ in range(100):                     # wait until the hub has the connection
            if any(x.uid == int(c.uid) for x in self.hub.conns):
                break
            time.sleep(0.01)
        return s

    def test_message_reaches_the_channel_and_the_sender(self):
        a, b = self.player("Alice"), self.player("Bob")
        sa, sb = self.connect(a), self.connect(b)
        self.assertEqual(a.send("/send_chat/chat/murodem/", "400", "msg=Hello+there%21")["cmderr"], 0)
        for s in (sa, sb):
            self.assertEqual(read_frame(s), (chat.TYPE_CHAT, int(a.uid), "Alice", "Hello there!"))

    def test_frames_in_a_row_arrive_one_by_one(self):
        a = self.player("Alice")
        s = self.connect(a)
        a.send("/send_chat/chat/murodem/", "400", "msg=one")
        a.send("/send_chat/chat/murodem/", "400", "msg=two")
        self.assertEqual(read_frame(s)[3], "one")
        self.assertEqual(read_frame(s)[3], "two")

    def test_other_channels_do_not_get_the_message(self):
        a, b = self.player("Alice"), self.player("Bob")
        self.connect(a)
        sb = self.connect(b)
        self.assertEqual(b.send("/update_channel/chat/murodem/", "401", "channel=7")["channel"], 7)
        a.send("/send_chat/chat/murodem/", "400", "msg=hi")
        b.send("/send_chat/chat/murodem/", "400", "msg=only+seven")
        self.assertEqual(read_frame(sb)[3], "only seven")   # "hi" was never sent to channel 7

    def test_bad_channel_is_refused(self):
        a = self.player("Alice")
        for value in ("0", "1000", "abc"):
            self.assertEqual(a.send("/update_channel/chat/murodem/", "401", f"channel={value}")["channel"], "-")
        self.assertEqual(self.hub.channel_of(int(a.uid)), chat.DEFAULT_CHANNEL)

    def test_long_text_is_cut_on_a_character_boundary(self):
        self.assertEqual(len(chat.cut("a" * 300)), 255)
        self.assertEqual(chat.cut("é" * 200).decode("utf-8"), "é" * 127)

    def pull(self, c, robots, ten=False):
        self.app.db.run("UPDATE users SET gem=100 WHERE uid=?", int(c.uid))
        rolls = iter(robots)
        with mock.patch.object(GD.gacha, "roll", lambda pool, rng: next(rolls)):
            r = c.send("/consume_gem/gacha/murodem/", "63", "gacha_type=2" + ("&gacha_num=10" if ten else ""))
        self.assertEqual(r["cmderr"], 0, r)

    def test_rare_capsule_pull_is_announced_in_every_channel(self):
        a, b = self.player("Alice"), self.player("Bob")
        sa, sb = self.connect(a), self.connect(b, channel=7)
        five, four = robot_with_stars(5), robot_with_stars(4)
        self.pull(a, [five, four] * 5 + [five], ten=True)
        for s in (sa, sb):
            self.assertEqual(read_capsule(s), [("Alice", five)] * 6)

    def test_low_stars_are_not_announced(self):
        a = self.player("Alice")
        s = self.connect(a)
        self.pull(a, [robot_with_stars(4)])
        a.send("/send_chat/chat/murodem/", "400", "msg=next")
        self.assertEqual(read_frame(s)[3], "next")        # no capsule frame came before it

    def test_bad_join_is_closed(self):
        s = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        self.socks.append(s)
        s.sendall(b"\x00" * 14)
        self.assertEqual(s.recv(10), b"")


if __name__ == "__main__":
    unittest.main()

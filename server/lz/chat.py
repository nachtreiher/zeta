"""Chat server (client: Chat_Manager, Lobby_Chatting).

The client sends messages over HTTP (400 send_chat, 401 update_channel) and receives them on a TCP
socket to port 6060 of the game server host. All numbers are big-endian.

join (client -> server, once per connection):
    4 bytes key 01 03 05 07, 8 bytes uid, 2 bytes channel, then the nick (UTF-8, no length)
frame (server -> client):
    1 byte type, 2 bytes payload length, then the payload
    type 99: move to channel <length field>, no payload
    type 2 : capsule announcements: 8 bytes (not used by the client, sent as 0), 4 bytes display time in s,
             2 bytes count, then per entry 1 byte nick length, nick, 2 bytes robot index (MONSTER_INFO)
    other  : 4 bytes uid, 1 byte nick length, nick, 1 byte message length, message

The client reads one frame per socket read and drops the rest of that read, so each connection
sends its frames with a short pause between them.
"""
import collections
import queue
import socket
import struct
import threading
import time

PORT = 6060
DEFAULT_CHANNEL = 10        # Chat_Manager.StartChatting
MAX_CHANNEL = 999           # the channel field takes 3 digits
JOIN_KEY = b"\x01\x03\x05\x07"
TYPE_CHAT = 1
TYPE_CAPSULE = 2
FRAME_GAP_S = 0.15
RECENT = 100                # messages kept for the admin panel


def cut(text, limit=255):
    """UTF-8 bytes of text, at most limit bytes, cut on a character boundary."""
    data = text.encode("utf-8")[:limit]
    return data.decode("utf-8", "ignore").encode("utf-8")


def chat_frame(uid, nick, message, kind=TYPE_CHAT):
    n, m = cut(nick), cut(message)
    payload = struct.pack(">IB", uid & 0xFFFFFFFF, len(n)) + n + struct.pack(">B", len(m)) + m
    return struct.pack(">BH", kind, len(payload)) + payload


def capsule_frame(entries):
    """entries: [(nick, robot index)]. Display time 0: the client adds all lines at once. With a longer time,
    a second list that comes in while the first is shown makes the first one read the new names."""
    payload = struct.pack(">qIH", 0, 0, len(entries))
    for nick, robot in entries:
        n = cut(nick)
        payload += struct.pack(">B", len(n)) + n + struct.pack(">H", robot)
    return struct.pack(">BH", TYPE_CAPSULE, len(payload)) + payload


def parse_join(data):
    """(uid, channel) from a join frame, or None."""
    if len(data) < 14 or data[:4] != JOIN_KEY:
        return None
    uid, channel = struct.unpack(">QH", data[4:14])
    return uid, channel


class Conn:
    def __init__(self, sock, uid, channel):
        self.sock, self.uid, self.channel = sock, uid, channel
        self.out = queue.Queue()
        self.open = True

    def send(self, frame):
        if self.open:
            self.out.put(frame)

    def close(self):
        self.open = False
        self.out.put(None)

    def write_loop(self):
        while True:
            frame = self.out.get()
            if frame is None:
                break
            try:
                self.sock.sendall(frame)
            except OSError:
                break
            threading.Event().wait(FRAME_GAP_S)
        self.open = False
        try:
            self.sock.close()
        except OSError:
            pass


class ChatHub:
    def __init__(self, log=print):
        self.log = log
        self.lock = threading.Lock()
        self.conns = set()
        self.channels = {}          # uid -> channel
        self.recent = collections.deque(maxlen=RECENT)   # (ms, channel or 0 = all, uid, nick, message)
        self.sock = None

    # ------------------------------------------------------------------ state
    def channel_of(self, uid):
        with self.lock:
            return self.channels.get(uid, DEFAULT_CHANNEL)

    def set_channel(self, uid, channel):
        with self.lock:
            self.channels[uid] = channel
            for c in self.conns:
                if c.uid == uid:
                    c.channel = channel

    def say(self, uid, nick, message):
        """Send a message to every connection in the sender's channel, the sender included."""
        channel = self.channel_of(uid)
        frame = chat_frame(uid, nick, message)
        with self.lock:
            targets = [c for c in self.conns if c.channel == channel]
        for c in targets:
            c.send(frame)
        self.recent.append((int(time.time() * 1000), channel, uid, nick, message))
        self.log(f"chat [{channel}] {nick}: {message}")
        return channel

    def broadcast(self, nick, message):
        """A message to every channel (admin panel). The client reads the sender uid only for a debug log."""
        frame = chat_frame(0, nick, message)
        with self.lock:
            targets = list(self.conns)
        for c in targets:
            c.send(frame)
        self.recent.append((int(time.time() * 1000), 0, 0, nick, message))
        self.log(f"chat [all] {nick}: {message}")
        return len(targets)

    def online(self):
        """{channel: connections}."""
        with self.lock:
            out = {}
            for c in self.conns:
                out[c.channel] = out.get(c.channel, 0) + 1
            return out

    def announce(self, entries):
        """Capsule announcements ("{0} acquired {1}* {2} from Rare Capsule.") to every channel."""
        frame = capsule_frame(entries)
        with self.lock:
            targets = list(self.conns)
        for c in targets:
            c.send(frame)
        self.log(f"chat capsule {entries}")

    # ------------------------------------------------------------------ network
    def serve(self, port=PORT, host="0.0.0.0"):
        """Listen in a background thread; return the bound port."""
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind((host, port))
        self.sock.listen()
        threading.Thread(target=self._accept_loop, daemon=True).start()
        return self.sock.getsockname()[1]

    def stop(self):
        if self.sock:
            self.sock.close()
        with self.lock:
            conns = list(self.conns)
        for c in conns:
            c.close()

    def _accept_loop(self):
        while True:
            try:
                sock, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._client, args=(sock,), daemon=True).start()

    def _client(self, sock):
        sock.settimeout(10)
        data = b""
        try:
            while len(data) < 14:
                part = sock.recv(1024)
                if not part:
                    break
                data += part
        except OSError:
            pass
        join = parse_join(data)
        if join is None:
            sock.close()
            return
        uid, channel = join
        sock.settimeout(None)
        conn = Conn(sock, uid, channel)
        with self.lock:
            self.channels[uid] = channel
            self.conns.add(conn)
        threading.Thread(target=conn.write_loop, daemon=True).start()
        try:
            while sock.recv(1024):      # the client sends nothing more; wait for it to close
                pass
        except OSError:
            pass
        with self.lock:
            self.conns.discard(conn)
        conn.close()

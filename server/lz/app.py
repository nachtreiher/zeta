"""Request dispatch, independent of the HTTP transport so it can be tested directly."""
import json
import traceback
import urllib.parse
from dataclasses import dataclass, field

from . import handlers
from .events import Events
from .handlers import CmdErr, SysErr


@dataclass
class Ctx:
    db: object
    gd: object
    uid: int
    q: dict
    now: int
    path: str = ""
    extra: dict = field(default_factory=dict)
    events: object = None
    chat: object = None


def _parse_query(raw):
    # Client sends e.g. "token=x&&gacha_num=1"; values are not always escaped.
    out = {}
    for k, v in urllib.parse.parse_qsl(raw, keep_blank_values=True):
        out.setdefault(k, v)
    return out


def _match(path):
    best = None
    for table in (handlers.ROUTES, handlers.KNOWN_IDS):
        for prefix in table:
            if path.startswith(prefix) and (best is None or len(prefix) > len(best)):
                best = prefix
    return best


class App:
    def __init__(self, db, gd, log=print, events=None, clock=None, chat=None):
        self.db, self.gd, self.log, self.chat = db, gd, log, chat
        self.events = events if events is not None else Events()
        self.clock = clock or handlers.now_ms

    def handle(self, raw_path):
        """Return (http_status, response_dict_or_None)."""
        path, _, raw_q = raw_path.partition("?")
        path = urllib.parse.unquote(path)
        q = _parse_query(raw_q)
        prefix = _match(path)
        if prefix is None:
            return 404, None
        rest = path[len(prefix):].strip("/")
        uid = int(rest) if rest.isdigit() else 0

        if prefix in handlers.ROUTES:
            pkt, fn, needs_token = handlers.ROUTES[prefix]
        else:
            pkt, fn, needs_token = handlers.KNOWN_IDS[prefix], handlers.h_ok, False  # no-op answers

        ctx = Ctx(db=self.db, gd=self.gd, uid=uid, q=q, now=self.clock(), path=path,
                  events=self.events, chat=self.chat)
        try:
            with self.db:
                if needs_token:
                    row = self.db.one("SELECT token FROM users WHERE uid=?", uid)
                    if row is None or not row["token"] or row["token"] != q.get("token"):
                        raise SysErr(4)
                payload = fn(ctx)
        except CmdErr as e:
            return 200, {pkt: {"cmderr": e.code}}
        except SysErr as e:
            return 200, {"syserr": e.code}
        except Exception:
            self.log("!! handler error for " + raw_path + "\n" + traceback.format_exc())
            return 200, {pkt: {"cmderr": 1}}
        body = {"cmderr": 0}
        body.update(payload or {})
        return 200, {pkt: body}

    def handle_bytes(self, raw_path):
        status, obj = self.handle(raw_path)
        return status, (json.dumps(obj).encode("utf-8") if obj is not None else b"")

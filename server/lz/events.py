"""Server-driven events, read from server/events.json (re-read whenever the file changes).

The client asks for the time each event list last changed (602 -> 204-208, 217) and only re-downloads a
list whose time differs from the one it saved. Lists: 75 special planets, 302 planet bonuses, 304 skill-up
bonuses, 301 capsule events, 310 gem-pack bonuses, 303 the monthly login calendar. "news" is the text of
the in-game NEWS popup (201). "coupons" are the codes for 700; while one is open, 213 shows the shop's
coupon menu. "image_notices" are the picture popups (216) shown when the lobby opens.

Every timed entry has one of:
  "always": true                              open for the whole visible window (the next 7 days)
  "start": "2026-12-24 00:00", "end": "..."   once, in the server machine's local time
  "days": [6, 7] (1 = Monday ... 7 = Sunday)  every week on those days, optionally "from": "HH:MM",
                                              "to": "HH:MM" (local time; whole day when left out)
Event start/end times are sent as epoch milliseconds, so the client's countdowns are right in any time
zone. The client's own clock runs in Korean time (RUtil.GetDateTime adds 9 hours to the epoch), which
matters only for its built-in weekly planet bonuses (NormalDungeonBonus), see kst().
"""
import datetime
import json
import os

KST = datetime.timezone(datetime.timedelta(hours=9))
DAY_MS = 24 * 3600 * 1000
WINDOW_DAYS = 7

# 302 event_type (Select_List_Context.SetBonusPercentEvent); event_value is a percentage
BONUS_DROP, BONUS_PLUS, BONUS_GOLD, BONUS_ENERGY = 1, 2, 3, 4
CATEGORY_KEY = 10000  # a 302 dungeon_id of 10000 + category applies to every planet of that category


def kst(ms):
    return datetime.datetime.fromtimestamp(ms / 1000, KST)


def _local_ms(dt):
    return int(dt.timestamp() * 1000)


def _parse(text):
    return datetime.datetime.strptime(text.strip(), "%Y-%m-%d %H:%M" if " " in text.strip() else "%Y-%m-%d")


def _hm(text, default):
    if not text:
        return default
    h, m = text.split(":")
    return datetime.time(int(h), int(m))


def occurrences(entry, now_ms):
    """[(start_ms, end_ms)] of an entry that are not over yet and start within WINDOW_DAYS."""
    lo, hi = now_ms, now_ms + WINDOW_DAYS * DAY_MS
    out = []
    if entry.get("always"):
        today = datetime.datetime.fromtimestamp(now_ms / 1000).replace(hour=0, minute=0, second=0, microsecond=0)
        out.append((_local_ms(today), hi))
    elif "start" in entry:
        start = _local_ms(_parse(entry["start"]))
        end_dt = _parse(entry["end"])
        if " " not in entry["end"].strip():               # a bare end date means the end of that day
            end_dt = end_dt.replace(hour=23, minute=59, second=59)
        out.append((start, _local_ms(end_dt)))
    elif "days" in entry:
        t_from = _hm(entry.get("from"), datetime.time(0, 0))
        t_to = _hm(entry.get("to"), datetime.time(23, 59, 59))
        first = datetime.date.fromtimestamp(now_ms / 1000) - datetime.timedelta(days=1)
        for k in range(WINDOW_DAYS + 2):
            day = first + datetime.timedelta(days=k)
            if day.isoweekday() not in entry["days"]:
                continue
            start = datetime.datetime.combine(day, t_from)
            end = datetime.datetime.combine(day, t_to)
            if end <= start:                                   # e.g. 22:00-02:00 ends the next day
                end += datetime.timedelta(days=1)
            out.append((_local_ms(start), _local_ms(end)))
    return [(s, e) for s, e in out if e >= lo and s < hi]


def _active(entry, now_ms):
    return any(s <= now_ms <= e for s, e in occurrences(entry, now_ms))


class Events:
    def __init__(self, path=None, data=None):
        self.path, self._mtime, self._fixed = path, None, data
        self.data = data or {}

    def _load(self):
        if self._fixed is not None or not self.path:
            return
        try:
            mtime = os.path.getmtime(self.path)
        except OSError:
            self.data, self._mtime = {}, None
            return
        if mtime != self._mtime:
            with open(self.path, encoding="utf-8") as fh:
                self.data = json.load(fh)
            self._mtime = mtime

    def get(self, key):
        self._load()
        return self.data.get(key) or []

    def stamp(self, now_ms):
        """Changes when the file changes and once a day (the visible window moves)."""
        self._load()
        midnight = datetime.datetime.fromtimestamp(now_ms / 1000).replace(hour=0, minute=0, second=0, microsecond=0)
        return max(int((self._mtime or 0) * 1000), _local_ms(midnight))

    # ------------------------------------------------------------------ lists sent to the client
    def _timed(self, key, now_ms, make):
        out = []
        for e in self.get(key):
            for s, t in occurrences(e, now_ms):
                out.append(dict(make(e), start_ts=s, end_ts=t))
        return out

    def special_dungeons(self, now_ms):  # 75
        out = []
        for e in self.get("special_dungeons"):
            for planet in e.get("planets") or [e["planet"]]:
                for s, t in occurrences(e, now_ms):
                    out.append({"dungeon_id": planet, "start_ts": s, "end_ts": t, "user_sort": 0, "event_type": -1})
        return sorted(out, key=lambda x: (x["dungeon_id"], x["start_ts"]))

    def dungeon_events(self, now_ms):  # 302
        out = []
        for e in self.get("dungeon_events"):
            for target in e.get("planets") or [e["planet"]]:
                for s, t in occurrences(e, now_ms):
                    out.append({"dungeon_id": target, "start_ts": s, "end_ts": t,
                                "event_type": e["type"], "event_value": e["value"]})
        return out

    def skillup_events(self, now_ms):  # 304
        return self._timed("skillup_events", now_ms, lambda e: {"event_value": e["value"]})

    def gacha_events(self, now_ms):  # 301
        return self._timed("gacha_events", now_ms, lambda e: {
            "gacha_type": e.get("gacha_type", 3), "event_type": e.get("event_type", 0),
            "event_sub_type": e.get("event_sub_type", 0)})

    def gem_events(self, now_ms):  # 310: bonus gems per pack, in shop order 1, 6, 12, 30, 60, 85
        return self._timed("gem_events", now_ms, lambda e: {"bonus_list": e["bonus"]})

    def image_notices(self, now_ms):  # 216
        """[(image URL, link URL)] of the open entries."""
        return [(e["image"], e.get("link") or e["image"]) for e in self.get("image_notices") if _active(e, now_ms)]

    def news(self):
        self._load()
        return self.data.get("news") or ""

    def calendar(self, month_key):
        """{day: (type, number, id, level)} for 'YYYY-MM'; a month of its own replaces the default."""
        self._load()
        cal = self.data.get("login_calendar") or {}
        days = cal.get(month_key) or cal.get("default") or {}
        return {int(d): tuple(r) + (0,) * (4 - len(r)) for d, r in days.items()}

    # ------------------------------------------------------------------ effects on the server side
    def planet_bonuses(self, dungeon_id, now_ms):
        """Active 302 events of a dungeon: (type, value) for its planet and its whole category."""
        planet = dungeon_id // 10 * 10
        keys = {planet: "planet", CATEGORY_KEY + planet // 1000: "category"}
        out = []
        for e in self.get("dungeon_events"):
            for target in e.get("planets") or [e["planet"]]:
                if target in keys and _active(e, now_ms):
                    out.append((keys[target], e["type"], e["value"]))
        return out

    def skillup_multiplier(self, now_ms):
        vals = [e["value"] for e in self.get("skillup_events") if _active(e, now_ms)]
        return max(vals) / 100 if vals else 1.0

    def gem_bonus(self, pack_index, now_ms):
        for e in self.get("gem_events"):  # the client shows the first active one (Lobby_List.CreateNewContextGem)
            if _active(e, now_ms):
                bonus = e["bonus"]
                return bonus[pack_index] if pack_index < len(bonus) else 0
        return 0

    def coupon(self, code):
        """The coupons entry with this code (any case), or None."""
        code = code.strip().upper()
        for e in self.get("coupons"):
            if str(e.get("code", "")).upper() == code:
                return e
        return None

    def coupon_open(self, entry, now_ms):
        return _active(entry, now_ms)

    def coupon_window(self, now_ms):  # 213: the shop shows the coupon menu only inside this window
        spans = [(s, t) for e in self.get("coupons") for s, t in occurrences(e, now_ms) if s <= now_ms <= t]
        if not spans:
            return {"enabled": False, "start_ts": 0, "end_ts": 0}
        return {"enabled": True, "start_ts": min(s for s, _ in spans), "end_ts": max(t for _, t in spans)}

    def special_capsule(self, now_ms):
        for e in self.get("gacha_events"):
            if e.get("gacha_type", 3) == 3 and _active(e, now_ms):
                return e
        return None

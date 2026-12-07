"""Admin panel: a local web UI for players, robots (ZMs), pilots, VIP, mail, events.json, rankings and chat.

Served by run_server.py on http://127.0.0.1:8190/ (or standalone: python server/admin.py).
AdminApi.handle() is transport independent so it can be tested directly; serve() adds HTTP.

Changes go straight into the database, inside the same transaction lock the game server uses.
The client only re-reads balances and the hangar when the server sends them (login, lobby
refreshes), so a player may need to reopen the game to see an edit.
"""
import glob
import http.server
import json
import os
import re
import socketserver
import threading
import urllib.parse

from . import handlers, ranking
from .app import Ctx
from .dungeon import robot_level_to_exp
from .events import Events, kst, occurrences
from .gamedata import TEXTASSETS

STATIC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "admin")

COLORS = {0: "red", 1: "blue", 2: "green", 3: "yellow", 4: "violet"}   # MONSTER_INFO Color 1
REWARD_TYPES = {1: "Gold", 2: "Helper points", 3: "Gems", 5: "Robot (ZM)", 6: "VIP days", 7: "VVIP days",
                8: "Shooting-star tickets", 9: "Zeta tickets"}
# users columns the panel may set directly, with their limits
EDITABLE = {"gold": (0, 2_000_000_000), "gem": (0, 1_000_000), "helper_point": (0, 2_000_000_000),
            "ticket": (0, 100_000), "zeta_ticket": (0, 100_000), "energy": (0, 10_000),
            "exp": (0, 2_000_000_000), "inven_max": (1, handlers.MAX_INVENTORY),
            "friend_max_buy": (0, handlers.MAX_FRIENDS)}
PLANET_CATEGORIES = {0: "Normal", 1: "Special", 5: "Normal 2", 6: "Normal 3"}   # planet id // 1000
PLUS_KEYS = ("reinforce_hp", "reinforce_atk", "reinforce_rec")
MAX_BATCH = 50
COUPON_CODE = re.compile(r"[A-Z0-9]{9,10}")   # Lobby_Static_Coupon: upper case, sent only when longer than 8, cut at 10
SOCIAL_NAMES = {"facebook": "Facebook", "twitter": "Twitter", "youtube": "Video", "review": "Store review"}
CHAT_NICK = 16


class ApiError(Exception):
    def __init__(self, msg, status=400):
        super().__init__(msg)
        self.status = status


def load_strings(lang="01", directory=TEXTASSETS):
    """LangaugePack_<lang>: id<TAB>text (01 = English)."""
    out = {}
    for path in glob.glob(os.path.join(directory, f"LangaugePack_{lang}__*.txt")):
        with open(path, encoding="utf-8-sig", errors="replace") as fh:
            for line in fh:
                k, _, v = line.rstrip("\r\n").partition("\t")
                if k.isdigit():
                    out[int(k)] = v
    return out


def plain(text):
    return re.sub(r"\[[0-9a-fA-F]{6}\]|\[-\]", "", text or "").replace("\\n", " ").strip()


def _int(value, name, lo=None, hi=None):
    try:
        v = int(value)
    except (TypeError, ValueError):
        raise ApiError(f"{name} must be a whole number")
    if lo is not None and v < lo or hi is not None and v > hi:
        raise ApiError(f"{name} must be between {lo:,} and {hi:,}")
    return v


class AdminApi:
    def __init__(self, db, gd, events, log=print, clock=None, chat=None):
        self.db, self.gd, self.events, self.log, self.chat = db, gd, events, log, chat
        self.clock = clock or handlers.now_ms
        s = load_strings()
        self.robots = {i: {"id": i, "name": plain(s.get(1000000 + i)) or f"#{i}", "rare": m["rare"],
                           "color": COLORS.get(m["color1"], "red"), "max_lv": max(1, m["max_lv"]),
                           "skill_max": max(1, gd.skill_max.get(m["ns_index"], 1)),
                           "icon": os.path.isfile(os.path.join(STATIC, "robots", f"{i}.png"))}
                       for i, m in gd.monsters.items()}
        self.pilots = {i: {"id": i, "name": plain(s.get(1710000 + i)) or f"Pilot {i}", "price": price,
                           "skill": plain(s.get(1720000 + i))}
                       for i, price in gd.pilot_price.items()}
        self.ta_names = {d: plain(s.get(1500000 + d - ranking.TA_BASE)) or f"Planet {d - ranking.TA_BASE}"
                         for d in ranking.ta_planets(gd)}   # 1500000 + d itself is only "Time Attack"
        self.planets = [{"id": d, "name": plain(s.get(1500000 + d)) or f"Planet {d}", "category": d // 1000}
                        for d in sorted(gd.dungeon.dungeons) if d % 10 == 0 and d // 1000 in PLANET_CATEGORIES]

    # ------------------------------------------------------------------ plumbing
    def ctx(self, uid=0):
        return Ctx(db=self.db, gd=self.gd, uid=uid, q={}, now=self.clock(), events=self.events)

    def handle(self, method, path, body=None):
        """Return (status, json-able object)."""
        routes = [
            ("GET", r"/api/meta", self.meta),
            ("GET", r"/api/overview", self.overview),
            ("GET", r"/api/players", self.players),
            ("GET", r"/api/players/(\d+)", self.player),
            ("POST", r"/api/players/(\d+)", self.update_player),
            ("POST", r"/api/players/(\d+)/robots", self.add_robots),
            ("POST", r"/api/players/(\d+)/pilots", self.set_pilot),
            ("POST", r"/api/players/(\d+)/vip", self.set_vip),
            ("POST", r"/api/robots/(\d+)", self.update_robot),
            ("DELETE", r"/api/robots/(\d+)", self.delete_robot),
            ("POST", r"/api/mail", self.send_mail),
            ("DELETE", r"/api/mail/(\d+)", self.delete_mail),
            ("GET", r"/api/events", self.get_events),
            ("PUT", r"/api/events", self.put_events),
            ("GET", r"/api/rankings", self.rankings),
            ("GET", r"/api/chat", self.get_chat),
            ("POST", r"/api/chat", self.send_chat),
        ]
        for m, pattern, fn in routes:
            hit = re.fullmatch(pattern, path)
            if hit and m == method:
                args = [int(g) for g in hit.groups()]
                try:
                    if method == "GET":
                        with self.db:
                            return 200, fn(*args)
                    with self.db:
                        return 200, fn(*args, body if isinstance(body, dict) else {})
                except ApiError as e:
                    return e.status, {"error": str(e)}
        return 404, {"error": "no such endpoint"}

    def _user(self, uid):
        u = self.db.one("SELECT * FROM users WHERE uid=?", uid)
        if u is None:
            raise ApiError("no such player", 404)
        return u

    def _robot_json(self, m, locked):
        info = self.robots.get(m["mon_index"], {"name": f"#{m['mon_index']}", "rare": 0, "max_lv": 1,
                                                 "skill_max": 1, "color": "red", "icon": False})
        return {"slot": m["slot_index"], "id": m["mon_index"], "name": info["name"], "rare": info["rare"],
                "color": info["color"], "icon": info["icon"],
                "level": self.gd.robot_level(m["mon_index"], m["total_exp"]) if m["mon_index"] in self.gd.monsters
                else 1, "max_lv": info["max_lv"], "skill": m["ns_level"], "skill_max": info["skill_max"],
                "hp": m["reinforce_hp"] % 1000, "atk": m["reinforce_atk"] % 1000, "rec": m["reinforce_rec"] % 1000,
                "locked": bool(m["like"]), "squad": locked.get(m["slot_index"], "")}

    def _squads(self, u):
        """{slot: label} for robots in a squad or shown as the friend leader."""
        out = {}
        for t in self.db.all("SELECT * FROM teams WHERE uid=? ORDER BY idx", u["uid"]):
            for k in ("leader", "sub_1", "sub_2", "sub_3", "sub_4"):
                if t[k]:
                    out.setdefault(t[k], f"Squad {t['idx']}" + (" leader" if k == "leader" else ""))
        if u["leader_slot"]:
            out[u["leader_slot"]] = "Friend leader" + (f", {out[u['leader_slot']]}" if u["leader_slot"] in out
                                                       else "")
        return out

    # ------------------------------------------------------------------ reads
    def meta(self):
        return {"robots": sorted(self.robots.values(), key=lambda r: r["id"]),
                "pilots": sorted(self.pilots.values(), key=lambda p: p["id"]),
                "reward_types": REWARD_TYPES, "limits": EDITABLE, "planets": self.planets,
                "planet_categories": PLANET_CATEGORIES,
                "levels": [{"level": lv, "exp": total, "energy": sta, "friends": fr}
                           for lv, _c, sta, fr, total in self.gd.levels]}

    def _summary(self, u, ctx):
        energy, emax, _ = handlers.settle_energy(ctx, u)
        counts = self.db.one("SELECT (SELECT COUNT(*) FROM monsters WHERE uid=?) AS robots, "
                             "(SELECT COUNT(*) FROM mail WHERE uid=? AND read=0) AS unread", u["uid"], u["uid"])
        return {"uid": u["uid"], "nick": u["nick"], "initialized": bool(u["initialized"]),
                "level": self.gd.player_level(u["exp"]), "exp": u["exp"], "gold": u["gold"], "gem": u["gem"],
                "energy": energy, "energy_max": emax, "helper_point": u["helper_point"], "ticket": u["ticket"],
                "zeta_ticket": u["zeta_ticket"], "robots": counts["robots"], "inven_max": u["inven_max"],
                "unread": counts["unread"], "last_seen": u["last_seen_ts"], "created": u["created_ts"],
                "pilot": u["pilot"], "vip": handlers.vip_level(u, ctx.now)}

    def players(self):
        ctx = self.ctx()
        rows = self.db.all("SELECT * FROM users ORDER BY uid")
        return {"players": [self._summary(u, ctx) for u in rows]}

    def player(self, uid):
        u = self._user(uid)
        out = self._summary(u, self.ctx(uid))
        squads = self._squads(u)
        out["robot_list"] = [self._robot_json(m, squads) for m in
                             self.db.all("SELECT * FROM monsters WHERE uid=? ORDER BY slot_index", uid)]
        out["pilots_owned"] = [r["pilot"] for r in self.db.all("SELECT pilot FROM pilots WHERE uid=?", uid)]
        out["friend_max_buy"] = u["friend_max_buy"]
        out["friends"] = [dict(uid=r["fid"], nick=r["nick"] or "?") for r in self.db.all(
            "SELECT f.fid, u.nick FROM friends f LEFT JOIN users u ON u.uid=f.fid WHERE f.uid=? ORDER BY f.add_ts",
            uid)]
        out["tutorial_clear"] = bool(u["tutorial_clear"])
        out["login_days"] = u["login_sum"]
        out["mail"] = [{"id": m["id"], "type": m["type"], "from": m["from_user"], "text": m["content"],
                        "read": bool(m["read"]), "sent": m["send_ts"],
                        "attach": [m["attach_type"], m["attach_number"], m["attach_id"], m["attach_level"]]
                        if m["attach_type"] else None}
                       for m in self.db.all("SELECT * FROM mail WHERE uid=? ORDER BY id DESC", uid)]
        out["achievements"] = self.db.one("SELECT COUNT(*) AS n FROM achievements WHERE uid=?",
                                          uid)["n"]
        out["vip_end"], out["vvip_end"] = u["vip_end_ts"], u["vvip_end_ts"]
        ref = self.db.one("SELECT uid, nick FROM users WHERE uid=?", u["referred_by"]) if u["referred_by"] else None
        out["referred_by"] = dict(uid=ref["uid"], nick=ref["nick"]) if ref else None
        out["referrals"] = [dict(uid=r["uid"], nick=r["nick"]) for r in self.db.all(
            "SELECT uid, nick FROM users WHERE referred_by=? ORDER BY uid", uid)]
        out["referral_rewards"] = [r["num"] for r in self.db.all(
            "SELECT num FROM referral_claims WHERE uid=? ORDER BY num", uid)]
        out["coupons"] = [dict(code=r["code"], ts=r["ts"]) for r in self.db.all(
            "SELECT code, ts FROM coupon_uses WHERE uid=? ORDER BY ts", uid)]
        out["social"] = [SOCIAL_NAMES.get(r["kind"], r["kind"]) for r in self.db.all(
            "SELECT kind FROM social_claims WHERE uid=? ORDER BY ts", uid)]
        out["transfer_open"] = bool(u["transfer_open"])
        now = self.clock()
        points, rank = ranking.league_standing(self.db, ranking.season(ranking.LEAGUE, now), uid)
        out["league"] = {"points": points, "rank": rank}
        number = ranking.season(ranking.TIME_ATTACK, now)
        out["time_attack"] = {t: dict(zip(("time_cs", "rank"), ranking.ta_standing(self.db, number, t, uid)))
                              for t in ranking.TA_TYPES}
        return out

    def overview(self):
        now = self.clock()
        tot = self.db.one("SELECT COUNT(*) AS players, SUM(initialized) AS pilots, SUM(gem) AS gems, "
                          "SUM(gold) AS gold, SUM(last_seen_ts>?) AS today FROM users", now - 86_400_000)
        mails = self.db.one("SELECT COUNT(*) AS n FROM mail WHERE read=0")["n"]
        robots = self.db.one("SELECT COUNT(*) AS n FROM monsters")["n"]
        vip = self.db.one("SELECT COUNT(*) AS n FROM users WHERE vip_end_ts>? OR vvip_end_ts>?", now, now)["n"]
        return {"server_time": now, "kst": kst(now).strftime("%Y-%m-%d %H:%M"),
                "players": tot["players"] or 0, "pilots": tot["pilots"] or 0, "active_today": tot["today"] or 0,
                "gems": tot["gems"] or 0, "gold": tot["gold"] or 0, "unread_mail": mails, "robots": robots,
                "vip": vip, "chat_online": sum(self.chat.online().values()) if self.chat else None,
                "events": self._active_events(self.events, now)}

    def _active_events(self, ev, now):
        def live(items):
            return [i for i in items if i["start_ts"] <= now <= i["end_ts"]]

        def soon(items):
            return [i for i in items if i["start_ts"] > now]
        planets = ev.special_dungeons(now)
        return {
            "special_planets": len({p["dungeon_id"] for p in live(planets)}),
            "planet_bonuses": [dict(i) for i in live(ev.dungeon_events(now))],
            "planet_bonuses_soon": [dict(i) for i in soon(ev.dungeon_events(now))][:6],
            "skillup": [dict(i) for i in live(ev.skillup_events(now))],
            "gacha": [dict(i) for i in live(ev.gacha_events(now))],
            "gem": [dict(i) for i in live(ev.gem_events(now))],
            "calendar_today": ev.calendar(kst(now).strftime("%Y-%m")).get(kst(now).day),
            "coupons": self._live_coupons(ev, now),
        }

    def _live_coupons(self, ev, now):
        out = []
        for e in ev.get("coupons"):
            spans = [t for s, t in occurrences(e, now) if s <= now <= t]
            if spans:
                code = str(e["code"]).upper()
                used = self.db.one("SELECT COUNT(*) AS n FROM coupon_uses WHERE code=?", code)["n"]
                out.append({"code": code, "reward": list(e["reward"]) + [0] * (4 - len(e["reward"])),
                            "uses": int(e.get("uses", 0)), "used": used, "end_ts": max(spans)})
        return out

    def _check_coupons(self, coupons):
        if not isinstance(coupons, list):
            raise ApiError("coupons must be a list")
        seen = set()
        for e in coupons:
            if not isinstance(e, dict):
                raise ApiError("each coupon must be an object { ... }")
            code = str(e.get("code", "")).upper()
            if not COUPON_CODE.fullmatch(code):
                raise ApiError(f"coupon code {code!r}: use 9 or 10 letters and digits (the game needs at least 9)")
            if code in seen:
                raise ApiError(f"coupon code {code} is listed twice")
            seen.add(code)
            r = e.get("reward")
            if not isinstance(r, list) or len(r) < 2 or r[0] not in REWARD_TYPES or not isinstance(r[1], int) or r[1] < 1:
                raise ApiError(f"coupon {code}: reward must be [type, number] with a known type")
            if r[0] == handlers.REWARD_ZM and (len(r) < 3 or r[2] not in self.robots):
                raise ApiError(f"coupon {code}: a robot reward is [5, copies, robot id, level] with a known robot id")
            if not isinstance(e.get("uses", 0), int) or e.get("uses", 0) < 0:
                raise ApiError(f"coupon {code}: uses must be 0 (no limit) or more")
            if not any(k in e for k in ("always", "start", "days")):
                raise ApiError(f"coupon {code}: give \"always\": true, \"start\"/\"end\" or \"days\"")

    # ------------------------------------------------------------------ player edits
    def update_player(self, uid, body):
        u = self._user(uid)
        sets = {}
        for key, (lo, hi) in EDITABLE.items():
            if key in body and body[key] is not None and body[key] != "":
                sets[key] = _int(body[key], key, lo, hi)
        if "level" in body and body["level"] not in (None, ""):
            lv = _int(body["level"], "level", 1, self.gd.levels[-1][0])
            sets["exp"] = next(total for level, _c, _s, _f, total in self.gd.levels if level == lv)
        if "nick" in body:
            nick = str(body["nick"]).strip()[:16]
            if not nick:
                raise ApiError("the nickname can't be empty")
            sets["nick"] = nick
        if not sets:
            raise ApiError("nothing to change")
        if "energy" in sets:
            sets["energy_ts"] = self.clock()   # regeneration counts from now
        cols = ", ".join(f"{k}=?" for k in sets)
        self.db.run(f"UPDATE users SET {cols} WHERE uid=?", *sets.values(), uid)
        self.log(f"admin: player {uid} set {sets}")
        return self.player(u["uid"])

    def add_robots(self, uid, body):
        self._user(uid)
        mon = _int(body.get("id"), "robot")
        info = self.robots.get(mon)
        if info is None:
            raise ApiError("unknown robot id")
        level = _int(body.get("level", 1), "level", 1, info["max_lv"])
        count = _int(body.get("count", 1), "count", 1, MAX_BATCH)
        skill = _int(body.get("skill", 1), "skill level", 1, info["skill_max"])
        plus = [_int(body.get(k, 0), k, 0, handlers.PLUS_CAP) for k in ("hp", "atk", "rec")]
        exp = robot_level_to_exp(level, self.gd.monster(mon)["exp_type"])
        for _ in range(count):
            m = handlers.add_monster(self.ctx(uid), uid, mon, exp, skill)
            self.db.run("UPDATE monsters SET reinforce_hp=?, reinforce_atk=?, reinforce_rec=? WHERE slot_index=?",
                        *plus, m["slot_index"])
        self.log(f"admin: player {uid} +{count}x robot {mon} Lv{level}")
        return self.player(uid)

    def _robot(self, slot):
        m = self.db.one("SELECT * FROM monsters WHERE slot_index=?", slot)
        if m is None:
            raise ApiError("no such robot", 404)
        return m

    def update_robot(self, slot, body):
        m = self._robot(slot)
        info = self.robots[m["mon_index"]]
        sets = {}
        if "level" in body:
            lv = _int(body["level"], "level", 1, info["max_lv"])
            sets["total_exp"] = robot_level_to_exp(lv, self.gd.monster(m["mon_index"])["exp_type"])
        if "skill" in body:
            sets["ns_level"] = _int(body["skill"], "skill level", 1, info["skill_max"])
        for short, col in zip(("hp", "atk", "rec"), PLUS_KEYS):
            if short in body:   # keep the "parts" count (value // 1000), set the "+" part
                sets[col] = m[col] // 1000 * 1000 + _int(body[short], f"+{short}", 0, handlers.PLUS_CAP)
        if "locked" in body:
            sets["like"] = 1 if body["locked"] else 0
        if not sets:
            raise ApiError("nothing to change")
        self.db.run(f"UPDATE monsters SET {', '.join(f'{k}=?' for k in sets)} WHERE slot_index=?",
                    *sets.values(), slot)
        self.log(f"admin: robot {slot} of {m['uid']} set {sets}")
        return self.player(m["uid"])

    def delete_robot(self, slot, body):
        m = self._robot(slot)
        u = self._user(m["uid"])
        if u["leader_slot"] == slot:
            raise ApiError("this robot is the player's friend leader; pick another leader in game first", 409)
        if self.db.one("SELECT idx FROM teams WHERE uid=? AND leader=?", u["uid"], slot):
            raise ApiError("this robot leads a squad; change the squad in game first", 409)
        for k in ("sub_1", "sub_2", "sub_3", "sub_4"):
            self.db.run(f"UPDATE teams SET {k}=0 WHERE uid=? AND {k}=?", u["uid"], slot)
        self.db.run("DELETE FROM monsters WHERE slot_index=?", slot)
        self.log(f"admin: robot {slot} ({m['mon_index']}) of {u['uid']} deleted")
        return self.player(u["uid"])

    def set_pilot(self, uid, body):
        u = self._user(uid)
        pilot = _int(body.get("pilot"), "pilot")
        if pilot not in self.pilots:
            raise ApiError("unknown pilot")
        if body.get("select"):
            self.db.run("INSERT OR IGNORE INTO pilots (uid, pilot) VALUES (?,?)", uid, pilot)
            self.db.run("UPDATE users SET pilot=? WHERE uid=?", pilot, uid)
        elif body.get("owned"):
            self.db.run("INSERT OR IGNORE INTO pilots (uid, pilot) VALUES (?,?)", uid, pilot)
        else:
            if pilot == 1:
                raise ApiError("everyone owns the first pilot")
            if u["pilot"] == pilot:
                raise ApiError("this pilot is selected; select another one first", 409)
            self.db.run("DELETE FROM pilots WHERE uid=? AND pilot=?", uid, pilot)
        self.log(f"admin: player {uid} pilot {pilot} {body}")
        return self.player(uid)

    def set_vip(self, uid, body):
        """{type: 1 VIP / 2 VVIP, days: N}: add N days; days 0 ends that service now."""
        u = self._user(uid)
        vtype = _int(body.get("type"), "type", handlers.VIP, handlers.VVIP)
        days = _int(body.get("days"), "days", 0, 3650)
        now = self.clock()
        if days:
            handlers.add_vip(self.ctx(uid), uid, vtype, days)
        elif vtype == handlers.VVIP:
            # VIP time waits behind VVIP (handlers.add_vip), so give the waiting part back
            left = max(0, u["vvip_end_ts"] - now)
            vip = u["vip_end_ts"] - left if u["vip_end_ts"] > u["vvip_end_ts"] else u["vip_end_ts"]
            self.db.run("UPDATE users SET vip_end_ts=?, vvip_end_ts=0 WHERE uid=?", vip, uid)
        else:
            self.db.run("UPDATE users SET vip_end_ts=0 WHERE uid=?", uid)
        self.log(f"admin: player {uid} vip {body}")
        return self.player(uid)

    # ------------------------------------------------------------------ mail
    def _attachment(self, body):
        att = body.get("attach")
        if not att:
            return None
        atype = _int(att.get("type"), "attachment type")
        if atype not in REWARD_TYPES:
            raise ApiError("unknown attachment type")
        if atype == handlers.REWARD_ZM:
            mon = _int(att.get("id"), "robot")
            if mon not in self.robots:
                raise ApiError("unknown robot id")
            return (atype, _int(att.get("number", 1), "copies", 1, MAX_BATCH), mon,
                    _int(att.get("level", 1), "level", 1, self.robots[mon]["max_lv"]))
        return atype, _int(att.get("number"), "amount", 1, 1_000_000_000)

    def send_mail(self, body):
        text = str(body.get("text") or "").strip()
        if not text:
            raise ApiError("write a message")
        if len(text) > 1000:
            raise ApiError("the message is too long (1000 characters at most)")
        attach = self._attachment(body)
        if body.get("all"):
            uids = [r["uid"] for r in self.db.all("SELECT uid FROM users WHERE initialized=1")]
        else:
            uids = [_int(x, "player") for x in body.get("uids") or []]
            for uid in uids:
                self._user(uid)
        if not uids:
            raise ApiError("choose at least one player")
        sender = str(body.get("from") or "GM").strip()[:16] or "GM"
        ids = [handlers.send_mail(self.db, uid, text, attach=attach, from_user=sender) for uid in uids]
        self.log(f"admin: mail to {uids} attach={attach}")
        return {"sent": len(ids)}

    def delete_mail(self, mail_id, body):
        m = self.db.one("SELECT uid FROM mail WHERE id=?", mail_id)
        if m is None:
            raise ApiError("no such mail", 404)
        self.db.run("DELETE FROM mail WHERE id=?", mail_id)
        return self.player(m["uid"])

    # ------------------------------------------------------------------ events.json
    def get_events(self):
        path = self.events.path
        text = ""
        if path and os.path.isfile(path):
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
        uses = {r["code"]: r["n"] for r in self.db.all("SELECT code, COUNT(*) AS n FROM coupon_uses GROUP BY code")}
        return {"path": path, "text": text, "active": self._active_events(self.events, self.clock()),
                "coupon_uses": uses}

    def put_events(self, body):
        if not self.events.path:
            raise ApiError("the server was started without an events file")
        text = body.get("text")
        if not isinstance(text, str):
            raise ApiError("missing text")
        try:
            data = json.loads(text)
        except json.JSONDecodeError as e:
            raise ApiError(f"not valid JSON: line {e.lineno}, column {e.colno}: {e.msg}")
        if not isinstance(data, dict):
            raise ApiError("the file must be one JSON object { ... }")
        self._check_coupons(data.get("coupons", []))
        trial = Events(data=data)
        try:   # build every list the client asks for, so a bad entry fails here and not in game
            now = self.clock()
            active = self._active_events(trial, now)
            trial.special_capsule(now)
            for key in ("special_dungeons", "dungeon_events", "skillup_events", "gacha_events", "gem_events"):
                if not isinstance(trial.get(key), list):
                    raise ValueError(f"{key} must be a list")
            for d in range(1, 13):
                trial.calendar(f"{kst(now).year}-{d:02d}")
            for e in trial.get("image_notices"):
                if not isinstance(e.get("image"), str) or not e["image"].startswith(("http://", "https://")):
                    raise ValueError("each image notice needs an \"image\" address that starts with http://")
                if e.get("link") and not e["link"].startswith("http://"):
                    raise ValueError("an image notice \"link\" must start with http:// (the game breaks https:// links)")
            trial.image_notices(now)
            if not isinstance(data.get("news", ""), str):
                raise ValueError("news must be text")
        except Exception as e:  # noqa: BLE001 - report any shape problem to the editor
            raise ApiError(f"the events don't work: {type(e).__name__}: {e}")
        if "|" in data.get("news", ""):
            raise ApiError("the news can't contain the | character (the game cuts the text there)")
        tmp = self.events.path + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text if text.endswith("\n") else text + "\n")
        os.replace(tmp, self.events.path)
        self.log("admin: events.json saved")
        return {"saved": True, "active": active}


    # ------------------------------------------------------------------ rankings
    def _nicks(self, uids):
        if not uids:
            return {}
        rows = self.db.all(f"SELECT uid, nick FROM users WHERE uid IN ({','.join('?' * len(uids))})", *uids)
        return {r["uid"]: r["nick"] for r in rows}

    def rankings(self):
        """League and time attack, this season and the last one (its rank decides the reward)."""
        now = self.clock()

        def season(kind, number, rows):
            start, end = ranking.bounds(kind, number)
            nicks = self._nicks([r[0] for r in rows])
            return {"number": number, "start": start, "end": end,
                    "top": [{"uid": uid, "nick": nicks.get(uid, "?"), "value": v, "rank": rank} for uid, v, rank in rows]}
        league = ranking.season(ranking.LEAGUE, now)
        ta = ranking.season(ranking.TIME_ATTACK, now)
        planets = ranking.ta_planets(self.gd)

        def ta_season(number):
            planet = planets[number % len(planets)] if planets else 0
            return {"planet": self.ta_names.get(planet, ""), "types": {
                t: season(ranking.TIME_ATTACK, number, ranking.ta_top(self.db, number, t)) for t in ranking.TA_TYPES}}
        return {"league": [season(ranking.LEAGUE, n, ranking.league_top(self.db, n)) for n in (league, league - 1)],
                "time_attack": [ta_season(ta), ta_season(ta - 1)],
                "ta_limits": ranking.TA_LEVEL_LIMIT}

    # ------------------------------------------------------------------ chat
    def get_chat(self):
        if self.chat is None:
            return {"running": False, "channels": {}, "recent": []}
        return {"running": True, "channels": self.chat.online(),
                "recent": [{"ts": ts, "channel": ch, "uid": uid, "nick": nick, "text": msg}
                           for ts, ch, uid, nick, msg in reversed(self.chat.recent)]}

    def send_chat(self, body):
        if self.chat is None:
            raise ApiError("the chat server is not running")
        text = str(body.get("text") or "").strip()
        if not text:
            raise ApiError("write a message")
        if len(text.encode("utf-8")) > 255:
            raise ApiError("the message is too long (255 bytes at most)")
        nick = str(body.get("from") or "GM").strip()[:CHAT_NICK] or "GM"
        sent = self.chat.broadcast(nick, text)
        self.log(f"admin: chat to all: {text}")
        return {"sent": sent}


# ---------------------------------------------------------------------- HTTP
CONTENT_TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
                 ".css": "text/css; charset=utf-8", ".png": "image/png", ".svg": "image/svg+xml"}


def make_handler(api, port):
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    class Handler(http.server.BaseHTTPRequestHandler):
        def _send(self, status, data, ctype):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "max-age=3600" if ctype == "image/png" else "no-cache")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            self.wfile.write(data)

        def _json(self, status, obj):
            self._send(status, json.dumps(obj).encode("utf-8"), "application/json")

        def _dispatch(self, method):
            # Only this machine's browser: a page elsewhere can't name this host (DNS rebinding) and
            # can't send the custom header without a CORS preflight, which is never granted.
            if self.headers.get("Host", "") not in allowed_hosts:
                return self._json(403, {"error": "forbidden host"})
            path = urllib.parse.urlsplit(self.path).path
            if path.startswith("/api/"):
                body = None
                if method != "GET":
                    if self.headers.get("X-Admin") != "1":
                        return self._json(403, {"error": "missing X-Admin header"})
                    length = int(self.headers.get("Content-Length") or 0)
                    if length > 2_000_000:
                        return self._json(413, {"error": "too large"})
                    raw = self.rfile.read(length) if length else b"{}"
                    try:
                        body = json.loads(raw or b"{}")
                    except ValueError:
                        return self._json(400, {"error": "body is not JSON"})
                try:
                    status, obj = api.handle(method, path, body)
                except Exception as e:  # noqa: BLE001
                    api.log(f"admin: error on {method} {path}: {e!r}")
                    status, obj = 500, {"error": f"server error: {e}"}
                return self._json(status, obj)
            if method != "GET":
                return self._json(405, {"error": "method not allowed"})
            rel = "index.html" if path in ("", "/") else path.lstrip("/")
            full = os.path.normpath(os.path.join(STATIC, rel))
            if not full.startswith(os.path.normpath(STATIC) + os.sep) or not os.path.isfile(full):
                return self._send(404, b"not found", "text/plain")
            with open(full, "rb") as fh:
                data = fh.read()
            self._send(200, data, CONTENT_TYPES.get(os.path.splitext(full)[1], "application/octet-stream"))

        def do_GET(self):
            self._dispatch("GET")

        def do_POST(self):
            self._dispatch("POST")

        def do_PUT(self):
            self._dispatch("PUT")

        def do_DELETE(self):
            self._dispatch("DELETE")

        def log_message(self, *args):
            pass

    return Handler


class _Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def serve(api, port=8190, host="127.0.0.1"):
    """Start the admin UI in a background thread; returns the server."""
    srv = _Server((host, port), make_handler(api, port))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv

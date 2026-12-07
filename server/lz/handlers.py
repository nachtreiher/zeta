"""Endpoint handlers for the Linezeta login (:8181) and game (:8182) servers.

Wire format (client: PacketParser.PacketLoad):
  request : GET <host>:<port><command><uid>?token=..&args
  response: {"<packetId>": {"cmderr": 0, "<subPacketId>": {...}, ...}}
Every numeric sub-key is dispatched by the client's CheckPacket, so a response
can refresh several pieces of client state at once. Insertion order matters:
inventory (41) must come before teams (43), whose slots refer to inventory.
Any HTTP error makes the client retry forever, so unknown/unsupported calls
still answer {"cmderr": 0}.
"""
import base64
import binascii
import datetime
import json
import random
import secrets
import time

from .dungeon import decode_done, drops_of, dumps, robot_level_to_exp
from . import chat, ranking
from .events import BONUS_DROP, BONUS_ENERGY, BONUS_GOLD, BONUS_PLUS, kst

ENERGY_INTERVAL_MS = 5 * 60 * 1000  # Lobby_MyInfo_EnergyText adds 5 minutes per point

CONFIG = {
    "start_gold": 2000,       # InfoMyChar.ClearMyInfo default
    "start_gem": 5,           # one rare capsule (5 gems) for the tutorial
    "start_inven_max": 30,
    "server_version": "1.5.2.0",
    "notice": "Welcome to the ZETA server.",   # when events.json has no "news"
}


class CmdErr(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


class SysErr(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def now_ms():
    return int(time.time() * 1000)


# --------------------------------------------------------------------------- blocks
# Each block_* returns the dict the client's Recv_* for that packet id expects.

def settle_energy(ctx, u):
    """Apply passive regeneration; returns (energy, energy_max, next_tick_ms)."""
    emax = ctx.gd.max_energy(u["exp"])
    energy, ts, now = u["energy"], u["energy_ts"] or now_ms(), ctx.now
    if energy >= emax:
        ts = now
    else:
        ticks = (now - ts) // ENERGY_INTERVAL_MS
        if ticks > 0:
            energy = min(emax, energy + ticks)
            ts = now if energy >= emax else ts + ticks * ENERGY_INTERVAL_MS
    if energy != u["energy"] or ts != u["energy_ts"]:
        ctx.db.run("UPDATE users SET energy=?, energy_ts=? WHERE uid=?", energy, ts, u["uid"])
    return energy, emax, ts + ENERGY_INTERVAL_MS


def block_user(ctx, u):
    return {"exp": u["exp"], "nick": u["nick"], "type": u["base_type"]}


def monster_json(m):
    return {
        "slot_index": m["slot_index"], "mon_index": m["mon_index"], "total_exp": m["total_exp"],
        "ns_level": m["ns_level"], "reinforce_hp": m["reinforce_hp"], "reinforce_atk": m["reinforce_atk"],
        "reinforce_rec": m["reinforce_rec"], "like": bool(m["like"]),
    }


def block_inven(ctx, u):
    rows = ctx.db.all("SELECT * FROM monsters WHERE uid=? ORDER BY slot_index", u["uid"])
    return {"inven_max": u["inven_max"], "list": [monster_json(m) for m in rows]}


def block_team(ctx, u):
    rows = ctx.db.all("SELECT * FROM teams WHERE uid=? ORDER BY idx", u["uid"])
    return {"list": [{"index": t["idx"], "leader": t["leader"], "sub_1": t["sub_1"], "sub_2": t["sub_2"],
                      "sub_3": t["sub_3"], "sub_4": t["sub_4"]} for t in rows]}


def block_energy(ctx, u):
    energy, emax, next_tick = settle_energy(ctx, u)
    return {"energy": energy, "energy_max": emax, "last_ts": next_tick}


def player_entry(ctx, uid):
    """A player as GetFriendData reads it (helper list, friend list, mail sender, search), or None."""
    r = ctx.db.one("SELECT u.uid, u.nick, u.exp, u.base_type, u.last_seen_ts, m.* FROM users u "
                   "LEFT JOIN monsters m ON m.slot_index=u.leader_slot WHERE u.uid=? AND u.initialized=1", uid)
    if r is None:
        return None
    mon = r if r["mon_index"] is not None else {"mon_index": 1, "total_exp": 0, "ns_level": 1, "reinforce_hp": 0,
                                                 "reinforce_atk": 0, "reinforce_rec": 0}
    e = helper_entry(r["uid"], r["nick"], r["exp"], mon)
    e.update(rank=ctx.gd.player_level(r["exp"]), type=r["base_type"])
    return e


def friend_count(ctx, uid):
    return ctx.db.one("SELECT COUNT(*) AS n FROM friends WHERE uid=?", uid)["n"]


def block_friends(ctx, u):  # 45 (Recv_GetFriendList bFriend=true)
    out = []
    for f in ctx.db.all("SELECT * FROM friends WHERE uid=? ORDER BY add_ts", u["uid"]):
        e = player_entry(ctx, f["fid"])
        if e is None:
            continue
        seen = ctx.db.one("SELECT last_seen_ts FROM users WHERE uid=?", f["fid"])["last_seen_ts"]
        e.update(add_ts=f["add_ts"], play_ts=seen, used_ts=f["used_ts"])
        out.append(e)
    return {"friend_max": friend_max(ctx, u), "list": out}


# Helpers offered before a dungeon (packet 50, Recv_GetFriendList bFriend=false): other players'
# leader robots, topped up with NPC pilots so the list is never empty (the tutorial's second
# mission has the player pick one). NPC uids are 9 digits, so they cannot collide with players.
MIN_ADVENTURERS = 5
MAX_ADVENTURERS = 10
NPC_UID_BASE = 900000000
NPC_HELPERS = [  # (nick, MONSTER_INFO index, level): the five 3-star starter evolutions
    ("Alpha", 2, 10), ("Bravo", 6, 10), ("Charlie", 10, 10), ("Delta", 14, 10), ("Echo", 18, 10),
]
ADVENTURER_POINTS = 5   # helper points for an explorer's helper ("5 Points", Select_List_Context)
FRIEND_POINTS = 10      # a friend's helper, once per friend per day ("10 Points", GameManager.PlayDungeon)


def helper_entry(uid, nick, exp, mon):
    return {"uid": uid, "nick": nick, "rank": 1, "type": 1, "monster_id": mon["mon_index"],
            "monster_exp": mon["total_exp"], "skill_level": mon["ns_level"], "inc_hp": mon["reinforce_hp"],
            "inc_attack": mon["reinforce_atk"], "inc_reg": mon["reinforce_rec"], "like": False}


def block_adventurers(ctx, u):
    rows = ctx.db.all(
        "SELECT u.uid, u.nick, u.exp, u.base_type, m.* FROM users u JOIN monsters m ON m.slot_index=u.leader_slot "
        "WHERE u.uid<>? AND u.initialized=1 AND u.uid NOT IN (SELECT fid FROM friends WHERE uid=?) "
        "ORDER BY RANDOM() LIMIT ?", u["uid"], u["uid"], MAX_ADVENTURERS)
    out = []
    for r in rows:
        e = helper_entry(r["uid"], r["nick"], r["exp"], r)
        e.update(rank=ctx.gd.player_level(r["exp"]), type=r["base_type"])
        out.append(e)
    for i, (nick, mon_index, level) in enumerate(NPC_HELPERS[:max(0, MIN_ADVENTURERS - len(out))], 1):
        info = ctx.gd.monster(mon_index)
        mon = {"mon_index": mon_index, "total_exp": robot_level_to_exp(level, info["exp_type"]), "ns_level": 1,
               "reinforce_hp": 0, "reinforce_atk": 0, "reinforce_rec": 0}
        out.append(helper_entry(NPC_UID_BASE + i, nick, 0, mon))
    return {"list": out}


def friend_max(ctx, u):
    return ctx.gd.max_friends(u["exp"]) + u["friend_max_buy"]


def block_dungeon(ctx, u):
    """Packet 51. `normal` = furthest normal-campaign dungeon (id/1000 in 0,5,6 per
    Info_Colony_Manager.GetIsNormalDungeon); `technical` = furthest elite (id/1000 == 2)."""
    rows = ctx.db.all("SELECT dungeon_id, clear_state FROM dungeons WHERE uid=? ORDER BY dungeon_id", u["uid"])
    out = {"list": [{"dungeon_id": r["dungeon_id"], "clear_state": r["clear_state"]} for r in rows]}
    for key, cats in (("normal", (0, 5, 6)), ("technical", (2,))):
        mine = [r for r in rows if r["dungeon_id"] // 1000 in cats]
        if mine:
            last = max(mine, key=lambda r: r["dungeon_id"])
            out[key] = last["dungeon_id"]
            out[key + "_state"] = last["clear_state"]
    return out


def block_pilot(ctx, u):
    pilots = [r["pilot"] for r in ctx.db.all("SELECT pilot FROM pilots WHERE uid=? ORDER BY pilot", u["uid"])]
    return {"pilot": u["pilot"], "ship": u["ship"], "list": pilots}


def block_tutorial(ctx, u):
    return {"tutorial_index": u["tutorial_index"], "clear": bool(u["tutorial_clear"])}


def block_server_time(ctx, u=None):
    return {"timestamp": ctx.now}


def all_info(ctx, u):
    """The full player snapshot; order matters (41 before 43)."""
    return {
        "40": block_user(ctx, u),
        "41": block_inven(ctx, u),
        "43": block_team(ctx, u),
        "22": {"gem": u["gem"]},
        "23": {"gold": u["gold"]},
        "25": block_energy(ctx, u),
        "27": {"point": u["helper_point"]},
        "28": {"friend_num": 0, "adventurer_num": 0, "helper_point": 0},
        "29": {"ticket": u["ticket"]},
        "30": {"zeta_ticket": u["zeta_ticket"]},
        "46": {"friend_max": friend_max(ctx, u)},
        "45": block_friends(ctx, u),
        "51": block_dungeon(ctx, u),
        "95": block_pilot(ctx, u),
        "15": block_tutorial(ctx, u),
        "72": {"slot_index": u["leader_slot"]},
        "200": block_server_time(ctx),
        "91": block_pay(ctx, u),
        "240": block_vip(ctx, u),
        "213": ctx.events.coupon_window(ctx.now),
        **block_playing(ctx, u),
    }


def block_playing(ctx, u):
    """Packet 56 for a run still in progress (client offers to resume it), else nothing.

    Recv_PlayDungeonInfo reads monster_index_list unconditionally, so 56 is only sent with a run.
    """
    p = ctx.db.one("SELECT * FROM playing WHERE uid=?", u["uid"])
    if p is None:
        return {}
    return {"56": play_block(p)}


def play_block(p):
    run = json.loads(p["run"])
    run.update({"playing_state": True, "dungeon_id": p["dungeon_id"], "team_id": p["team_id"],
                "friend_id": p["friend_id"], "start_ts": p["start_ts"]})
    return run


# --------------------------------------------------------------------------- helpers

def user(ctx):
    u = ctx.db.one("SELECT * FROM users WHERE uid=?", ctx.uid)
    if u is None:
        raise SysErr(4)
    return u


def reload(ctx):
    return ctx.db.one("SELECT * FROM users WHERE uid=?", ctx.uid)


def q_int(ctx, key, default=0):
    try:
        return int(ctx.q.get(key, default))
    except (TypeError, ValueError):
        return default


def add_monster(ctx, uid, mon_index, total_exp=0, ns_level=1):
    cur = ctx.db.run("INSERT INTO monsters (uid, mon_index, total_exp, ns_level) VALUES (?,?,?,?)",
                     uid, mon_index, total_exp, ns_level)
    return ctx.db.one("SELECT * FROM monsters WHERE slot_index=?", cur.lastrowid)


# --------------------------------------------------------------------------- login server (:8181)

def h_new_account(ctx):
    password = ctx.q.get("password", "")
    if not password:
        raise CmdErr(1)
    uid = ctx.db.next_uid()
    ctx.db.run("INSERT INTO users (uid, password, udid, lang_index, gold, gem, inven_max, created_ts) "
               "VALUES (?,?,?,?,?,?,?,?)", uid, password, ctx.q.get("udid", ""), q_int(ctx, "lang_index"),
               CONFIG["start_gold"], CONFIG["start_gem"], CONFIG["start_inven_max"], ctx.now)
    return {"2": {"uid": str(uid)}}


def h_get_token(ctx):
    u = ctx.db.one("SELECT * FROM users WHERE uid=?", ctx.uid)
    if u is None or u["password"] != ctx.q.get("password", ""):
        raise CmdErr(104)
    token = secrets.token_hex(16)
    ctx.db.run("UPDATE users SET token=?, udid=? WHERE uid=?", token, ctx.q.get("udid", u["udid"]), ctx.uid)
    return {"3": {"token": token}}


TRANSFER_CLOSED = 107   # Char_Continue_Game: "Game Data Transfer Disabled"


def h_transfer_setting(ctx):  # 150: Settings > Transfer Game Data; set=1 allows a transfer, set=0 stops it
    u = user(ctx)
    if u["password"] != ctx.q.get("password", ""):
        raise CmdErr(104)
    allow = q_int(ctx, "set") == 1
    ctx.db.run("UPDATE users SET transfer_open=? WHERE uid=?", int(allow), ctx.uid)
    return {"set": allow}


def h_change_password(ctx):  # 151 relocate, from the new device: uid + passcode, and a new passcode
    u = ctx.db.one("SELECT * FROM users WHERE uid=?", ctx.uid)
    if u is None or u["password"] != ctx.q.get("password", ""):
        raise CmdErr(104)
    if not u["transfer_open"]:
        raise CmdErr(TRANSFER_CLOSED)
    # The old device keeps the old passcode, so it can no longer log in; its token stops working now.
    ctx.db.run("UPDATE users SET password=?, transfer_open=0, token='' WHERE uid=?",
               ctx.q.get("new_password", u["password"]), ctx.uid)
    return {}


# --------------------------------------------------------------------------- game server (:8182)

def h_version(ctx):
    v = CONFIG["server_version"]
    return {"202": {"version_android": v, "version": v}, "209": {"version": v}}


def h_login(ctx):
    u = user(ctx)
    ctx.db.run("UPDATE users SET last_seen_ts=? WHERE uid=?", ctx.now, ctx.uid)
    today = kst(ctx.now).date()          # the client's day (RUtil.IsShowLoginBonus) is a Korean-time day
    joined = kst(u["created_ts"]).date()
    if u["last_login_day"] != today.isoformat():
        ctx.db.run("UPDATE users SET login_sum=login_sum+1, last_login_day=? WHERE uid=?", today.isoformat(), ctx.uid)
        calendar_login(ctx, u, today)
        # 7-day newcomer bonus (Newcomer table); the client only displays it (Lobby_Login_Bonus_NewBeginner)
        if (today - joined).days < 7 and u["beginner_sum"] < len(ctx.gd.newcomer):
            day = u["beginner_sum"] + 1
            rtype, num = ctx.gd.newcomer.get(day, (0, 0))
            grant(ctx, ctx.uid, rtype, num)
            ctx.db.run("UPDATE users SET beginner_sum=? WHERE uid=?", day, ctx.uid)
        u = reload(ctx)
    return {
        "15": block_tutorial(ctx, u),
        "22": {"gem": u["gem"]},
        "23": {"gold": u["gold"]},
        "30": {"zeta_ticket": u["zeta_ticket"]},
        "300": {"sum": calendar_day(u)},
        "309": {"sum": u["beginner_sum"], "join_date": joined.strftime("%Y%m%d")},  # RUtil.GetLoginSinceDay: yyyyMMdd
        "91": block_pay(ctx, u),
        "240": block_vip(ctx, u),
        "200": block_server_time(ctx),
        "213": ctx.events.coupon_window(ctx.now),
    }


CALENDAR_DAYS = 30  # Lobby_Login_Bonus has 30 stamps and animates stamp "sum"; more than 30 would hang it


def calendar_login(ctx, u, today):
    """A new login day: count it in this month's calendar and grant that day's reward (events.json)."""
    month = today.strftime("%Y-%m")
    n = (u["month_login"] if u["month_key"] == month else 0) + 1
    ctx.db.run("UPDATE users SET month_key=?, month_login=? WHERE uid=?", month, n, ctx.uid)
    reward = ctx.events.calendar(month).get(n)
    if reward and n <= CALENDAR_DAYS:
        rtype, num, mon_id, level = reward
        grant(ctx, ctx.uid, rtype, num, mon_id, level or 1)


def calendar_day(u):
    return max(1, min(u["month_login"], CALENDAR_DAYS))


# Reward types (Lobby_Login_Bonus_NewBeginner.GetBonusString / LangaugePack 1359-1366)
REWARD_COLUMNS = {1: "gold", 2: "helper_point", 3: "gem", 8: "ticket", 9: "zeta_ticket"}
REWARD_ZM = 5  # a robot: id = MONSTER_INFO index, level
REWARD_VIP, REWARD_VVIP = 6, 7  # number = days of service


def grant(ctx, uid, rtype, num, mon_id=0, level=1):
    if rtype in REWARD_COLUMNS and num:
        col = REWARD_COLUMNS[rtype]
        ctx.db.run(f"UPDATE users SET {col}={col}+? WHERE uid=?", num, uid)
    elif rtype == REWARD_ZM and mon_id:
        info = ctx.gd.monster(mon_id)
        for _ in range(max(1, num)):
            add_monster(ctx, uid, mon_id, robot_level_to_exp(level, info["exp_type"]) if info else 0)
    elif rtype in (REWARD_VIP, REWARD_VVIP) and num:
        add_vip(ctx, uid, VIP if rtype == REWARD_VIP else VVIP, num)


# A new pilot owns the starter (box 0) and two more robots (boxes 1-2). The tutorial selects
# box 3 at the squad edit (mission 2's drop) and box 4 as the power-up material ("the ZM you
# just acquired", mission 3's drop), so it needs exactly two extras. The client does not say which
# robots they were; these are 1-star siblings (red, blue) of the yellow #42 the tutorial drops.
STARTER_EXTRAS = [36, 38]


def h_init_user(ctx):
    u = user(ctx)
    if not u["initialized"]:
        base = q_int(ctx, "base_type", 1)
        if ctx.gd.monster(base) is None:
            base = 1
        nick = ctx.q.get("nick", "")[:16]
        starter = add_monster(ctx, ctx.uid, base)
        for extra in STARTER_EXTRAS:
            add_monster(ctx, ctx.uid, extra)
        emax = ctx.gd.max_energy(0)
        ctx.db.run("UPDATE users SET nick=?, base_type=?, energy=?, energy_ts=?, leader_slot=?, initialized=1 "
                   "WHERE uid=?", nick, base, emax, ctx.now, starter["slot_index"], ctx.uid)
        ctx.db.run("INSERT OR IGNORE INTO pilots (uid, pilot) VALUES (?, 1)", ctx.uid)
        for idx in range(1, 6):
            ctx.db.run("INSERT OR REPLACE INTO teams (uid, idx, leader) VALUES (?,?,?)",
                       ctx.uid, idx, starter["slot_index"] if idx == 1 else 0)
        u = reload(ctx)
    return {"info": all_info(ctx, u)}


def h_info_all(ctx):
    return all_info(ctx, user(ctx))


def simple_block(fn):
    def handler(ctx):
        return fn(ctx, user(ctx))
    return handler


def h_set_nick(ctx):
    nick = ctx.q.get("nick", "")[:16]
    if not nick:
        raise CmdErr(1)
    ctx.db.run("UPDATE users SET nick=? WHERE uid=?", nick, ctx.uid)
    return block_user(ctx, reload(ctx))


def h_set_team(ctx):
    user(ctx)
    owned = {r["slot_index"] for r in ctx.db.all("SELECT slot_index FROM monsters WHERE uid=?", ctx.uid)}

    def slot(key):
        v = q_int(ctx, key, 0)
        return v if v in owned else 0

    for i in range(1, 6):
        ctx.db.run("INSERT OR REPLACE INTO teams (uid, idx, leader, sub_1, sub_2, sub_3, sub_4) VALUES (?,?,?,?,?,?,?)",
                   ctx.uid, i, slot(f"leader_{i}"), *(slot(f"sub_{i}_{j}") for j in range(1, 5)))
    if "tutorial_index" in ctx.q:
        ctx.db.run("UPDATE users SET tutorial_index=? WHERE uid=?", q_int(ctx, "tutorial_index"), ctx.uid)
    u = reload(ctx)
    return {"43": block_team(ctx, u), "15": block_tutorial(ctx, u)}


def h_set_leader(ctx):
    user(ctx)
    slot = q_int(ctx, "slot_index")
    if ctx.db.one("SELECT 1 FROM monsters WHERE uid=? AND slot_index=?", ctx.uid, slot) is None:
        raise CmdErr(1)
    ctx.db.run("UPDATE users SET leader_slot=? WHERE uid=?", slot, ctx.uid)
    return {"72": {"slot_index": slot}}


def h_get_leader(ctx):
    return {"slot_index": user(ctx)["leader_slot"]}


def h_set_pilot(ctx):
    user(ctx)
    idx = q_int(ctx, "index", 1)
    if ctx.db.one("SELECT 1 FROM pilots WHERE uid=? AND pilot=?", ctx.uid, idx) is None:
        raise CmdErr(1)
    ctx.db.run("UPDATE users SET pilot=? WHERE uid=?", idx, ctx.uid)
    return {"95": block_pilot(ctx, reload(ctx))}


def h_set_ship(ctx):
    user(ctx)
    ctx.db.run("UPDATE users SET ship=? WHERE uid=?", q_int(ctx, "index", 10000), ctx.uid)
    return {"95": block_pilot(ctx, reload(ctx))}


def h_skip_tutorial(ctx):
    u = user(ctx)
    gem = max(u["gem"], CONFIG["start_gem"])
    emax = ctx.gd.max_energy(u["exp"])
    ctx.db.run("UPDATE users SET tutorial_clear=1, gem=?, energy=?, energy_ts=? WHERE uid=?",
               gem, max(u["energy"], emax), ctx.now, ctx.uid)
    u = reload(ctx)
    return {"15": block_tutorial(ctx, u), "22": {"gem": u["gem"]}, "25": block_energy(ctx, u)}


def h_notice(ctx):
    # The client splits on '|' and keeps part 0 as the NEWS popup text only when there are 2 parts or more.
    text = (ctx.events.news() if ctx.events else "") or CONFIG["notice"]
    return {"notice": text.replace("|", "/") + "|"}


# Mail types (PacketParser.Recv_GetMail): 1 friend message, 2 friend request, 4 login bonus, 12 newcomer bonus,
# 10 GM reward mail (Send_GMMail uses mail_type=10; content may hold one text per language, split by '|').
MAIL_FRIEND, MAIL_FRIEND_REQUEST, MAIL_REWARD = 1, 2, 10
MAIL_MAX_TEXT = 200


def send_mail(db, uid, content, mail_type=MAIL_REWARD, attach=None, from_user="GM", from_uid=0):
    """Queue a mail. attach = (reward type, number[, MONSTER_INFO id, level]) as in grant(). Returns the mail id."""
    atype, num, aid, level = (tuple(attach) + (0, 0))[:4] if attach else (0, 0, 0, 0)
    cur = db.run("INSERT INTO mail (uid, type, from_user, from_uid, content, attach_type, attach_number, attach_id, "
                 "attach_level, send_ts) VALUES (?,?,?,?,?,?,?,?,?,?)", uid, mail_type, from_user, from_uid,
                 content, atype, num, aid, level, now_ms())
    return cur.lastrowid


def mail_sender(ctx, m):
    """from_user: a plain name for system mail, the sender's friend entry (GetFriendData) for friend mail."""
    if m["type"] not in (MAIL_FRIEND, MAIL_FRIEND_REQUEST) or not m["from_uid"]:
        return m["from_user"]
    return player_entry(ctx, m["from_uid"]) or m["from_user"]


def block_mail(ctx):
    rows = ctx.db.all("SELECT * FROM mail WHERE uid=? ORDER BY id DESC", ctx.uid)
    out = []
    for m in rows:
        item = {"id": str(m["id"]), "send_ts": m["send_ts"], "type": m["type"], "from_user": mail_sender(ctx, m),
                "content": m["content"], "read": bool(m["read"])}
        if m["attach_type"]:
            item["attach_list"] = [{"type": m["attach_type"], "number": m["attach_number"],
                                    "id": m["attach_id"], "level": m["attach_level"]}]
        out.append(item)
    return {"list": out}


def h_mail_list(ctx):  # 81
    user(ctx)
    return {"84": block_mail(ctx)}


def own_mail(ctx):
    row = ctx.db.one("SELECT * FROM mail WHERE id=? AND uid=?", q_int(ctx, "mail_id"), ctx.uid)
    if row is None:
        raise CmdErr(1)
    return row


# Which balance block the client needs after a claim, per reward type.
REWARD_BLOCKS = {1: ("23", "gold"), 2: ("27", "point"), 3: ("22", "gem"), 8: ("29", "ticket"),
                 9: ("30", "zeta_ticket")}


def reward_blocks(ctx, u, rtypes):
    """The blocks the client needs after these reward types were granted."""
    out = {}
    for rtype in rtypes:
        if rtype == REWARD_ZM:
            out["41"] = block_inven(ctx, u)
        elif rtype in (REWARD_VIP, REWARD_VVIP):
            out["240"] = block_vip(ctx, u)
        elif rtype in REWARD_BLOCKS:
            key, field = REWARD_BLOCKS[rtype]
            out[key] = {field: u[REWARD_COLUMNS[rtype]]}
    return out


def h_mail_read(ctx):  # 85: mark read and claim the attachment (Lobby_Friend_Show_Mail, then it sends 83)
    user(ctx)
    m = own_mail(ctx)
    out = {}
    if not m["read"]:
        ctx.db.run("UPDATE mail SET read=1 WHERE id=?", m["id"])
        if m["attach_type"]:
            # Never refused: the client deletes the mail right after this, so a refusal would lose the reward.
            grant(ctx, ctx.uid, m["attach_type"], m["attach_number"], m["attach_id"], m["attach_level"] or 1)
            out = reward_blocks(ctx, reload(ctx), [m["attach_type"]])
    out["84"] = block_mail(ctx)
    return out


def h_mail_remove(ctx):  # 83
    user(ctx)
    m = own_mail(ctx)
    ctx.db.run("DELETE FROM mail WHERE id=?", m["id"])
    return {"84": block_mail(ctx)}


def h_mail_send(ctx):  # /send/mail/ (result id "None"): subject, content, fid (Send_Mail_Popup)
    u = user(ctx)
    text = ctx.q.get("content", "").strip()[:MAIL_MAX_TEXT]
    to = ctx.db.one("SELECT uid FROM users WHERE uid=? AND initialized=1", q_int(ctx, "fid"))
    if not text or to is None or not are_friends(ctx, ctx.uid, to["uid"]):    # the client only offers friends
        raise CmdErr(1)
    send_mail(ctx.db, to["uid"], text, MAIL_FRIEND, from_user=u["nick"], from_uid=u["uid"])
    return {}


# Achievement condition counters (Recv_GetAchievementList cond_list). 11 is derived from login_sum.
COUNT_CAPSULE_HELPER, COUNT_CAPSULE_RARE, COUNT_TOTAL_LOGIN, COUNT_CAPSULE_SPECIAL = 7, 8, 11, 13


def bump(ctx, ctype, n=1):
    ctx.db.run("INSERT INTO counters (uid, type, count) VALUES (?,?,?) "
               "ON CONFLICT(uid, type) DO UPDATE SET count=count+excluded.count", ctx.uid, ctype, n)


# Achieve_Manager._CheckAchievement condition types. The client checks them itself and then sends 161; the server
# re-checks what it knows. 5 and 12 are unused by the table; 9/10 (friend slots / friends) come with friends.
ACH_RANK, ACH_PLANET, ACH_HANGAR, ACH_GOLD, ACH_HELPER_POINTS, ACH_FRIEND_SLOTS, ACH_FRIENDS = 1, 2, 3, 4, 6, 9, 10
ACH_ERR_UNKNOWN, ACH_ERR_NOT_DONE, ACH_ERR_ALREADY = 104, 107, 109   # Lobby_Achieve_Popup error texts


def conditions(ctx, u):
    conds = {r["type"]: r["count"] for r in ctx.db.all("SELECT type, count FROM counters WHERE uid=?", u["uid"])}
    conds[COUNT_TOTAL_LOGIN] = u["login_sum"]
    return conds


def block_achievements(ctx, u):
    rows = ctx.db.all("SELECT idx, achv_ts, get_ts FROM achievements WHERE uid=? ORDER BY idx", u["uid"])
    return {"list": [{"index": r["idx"], "achv_ts": r["achv_ts"], "get_ts": r["get_ts"]} for r in rows],
            "cond_list": [{"type": t, "count": n} for t, n in sorted(conditions(ctx, u).items())]}


def planet_cleared(ctx, uid, colony):
    """InfoMyChar.IsCompleteColony: the linear campaigns (id/1000 in 0, 2, 5, 6) compare against the last
    cleared stage of that campaign; any other colony must itself be cleared."""
    cat = colony // 1000
    if cat in (0, 2, 5, 6):
        row = ctx.db.one("SELECT MAX(dungeon_id) AS m FROM dungeons WHERE uid=? AND clear_state=2 "
                         "AND dungeon_id/1000=?", uid, cat)
        return (row["m"] or -1) >= colony
    return ctx.db.one("SELECT 1 FROM dungeons WHERE uid=? AND dungeon_id=? AND clear_state=2", uid, colony) is not None


def achievement_met(ctx, u, kind, value):
    if kind == ACH_RANK:
        return ctx.gd.player_level(u["exp"]) >= value
    if kind == ACH_PLANET:
        return planet_cleared(ctx, u["uid"], value)
    if kind == ACH_HANGAR:
        return u["inven_max"] >= value
    if kind == ACH_GOLD:
        return u["gold"] >= value
    if kind == ACH_HELPER_POINTS:
        return u["helper_point"] >= value
    if kind == ACH_FRIEND_SLOTS:
        return friend_max(ctx, u) >= value
    if kind == ACH_FRIENDS:
        return friend_count(ctx, u["uid"]) >= value
    return conditions(ctx, u).get(kind, 0) >= value   # 7, 8, 11, 13: capsule and login counters


def h_achievements(ctx):  # 160
    return block_achievements(ctx, user(ctx))


def achievement_arg(ctx):
    idx = q_int(ctx, "index")
    if idx not in ctx.gd.achievements:
        raise CmdErr(ACH_ERR_UNKNOWN)
    return idx, ctx.gd.achievements[idx]


def h_achievement_complete(ctx):  # 161; the client only marks it from the 160 list, so the reply carries one
    u = user(ctx)
    idx, ach = achievement_arg(ctx)
    if ctx.db.one("SELECT 1 FROM achievements WHERE uid=? AND idx=?", ctx.uid, idx) is None:
        if not achievement_met(ctx, u, *ach["cond"]):
            raise CmdErr(ACH_ERR_NOT_DONE)
        ctx.db.run("INSERT INTO achievements (uid, idx, achv_ts) VALUES (?,?,?)", ctx.uid, idx, ctx.now)
    return {"160": block_achievements(ctx, u)}


def h_achievement_reward(ctx):  # 162: grant the rewards, answer the changed balances and the list
    user(ctx)
    idx, ach = achievement_arg(ctx)
    row = ctx.db.one("SELECT * FROM achievements WHERE uid=? AND idx=?", ctx.uid, idx)
    if row is None:
        raise CmdErr(ACH_ERR_NOT_DONE)
    if row["get_ts"]:
        raise CmdErr(ACH_ERR_ALREADY)
    ctx.db.run("UPDATE achievements SET get_ts=? WHERE uid=? AND idx=?", ctx.now, ctx.uid, idx)
    for rtype, value in ach["rewards"]:
        if rtype == REWARD_ZM:
            grant(ctx, ctx.uid, rtype, 1, value, 1)
        else:
            grant(ctx, ctx.uid, rtype, value)
    u = reload(ctx)
    out = reward_blocks(ctx, u, [t for t, _ in ach["rewards"]])
    out["160"] = block_achievements(ctx, u)
    return out


def h_ok(ctx):
    return {}


# --------------------------------------------------------------------------- dungeons

TUTORIAL_DUNGEONS = range(9000, 10000)


def normal_bonus(ctx, dungeon_id):
    """The client's built-in weekly bonus of a planet right now (NormalDungeonBonus, Korean time):
    1 half energy, 2 2x drop, 3 2x gold, else 0. Mirrors Info_Colony_Manager.GetNormalColonyBonusTimeLeft."""
    planet = dungeon_id // 10 * 10
    if planet // 1000 not in (0, 5, 6):                      # Info_Colony_Manager.GetIsNormalDungeon
        return 0
    btype, days, table = ctx.gd.normal_bonus.get(planet % 1000, (0, 0, 0))
    if not btype:
        return 0
    now = kst(ctx.now)
    weekday = now.isoweekday()                               # Info.GetDayOfWeek: 1 Monday ... 7 Sunday, else Sunday
    if weekday >= 6 and days // 10 > 5:                      # "67": the whole weekend
        return btype
    hours = {1: (8, 16), 2: (15, 23)}
    for day, slot in ((days // 10, table // 10), (days % 10, table % 10)):
        if (day if 1 <= day <= 7 else 7) == weekday:
            lo, hi = hours.get(slot, (0, 0))
            return btype if lo <= now.hour + now.minute / 60 + now.second / 3600 < hi and lo < hi else 0
    return 0


def _ceil_pct(value, pct):
    return -(-value * pct // 100)


def dungeon_cost(ctx, dungeon_id, u=None):
    """(charged at start, charged on clear), exactly as Planet.SetPlanetIndex shows it: the weekly half-energy
    bonus, else the 302 energy events (planet, then category), then the pilot's energy skill."""
    if dungeon_id in TUTORIAL_DUNGEONS:
        return 0, 0
    d = ctx.gd.dungeon.dungeons[dungeon_id]
    energy, enter = d["energy"], d["enter_energy"]
    if normal_bonus(ctx, dungeon_id) == 1:
        energy, enter = -(-energy // 2), -(-enter // 2)
    else:
        events = ctx.events.planet_bonuses(dungeon_id, ctx.now)
        for scope in ("planet", "category"):
            for where, btype, value in events:
                if where == scope and btype == BONUS_ENERGY:
                    if scope == "planet":
                        energy, enter = _ceil_pct(d["energy"], value), _ceil_pct(d["enter_energy"], value)
                    else:
                        energy = min(energy, _ceil_pct(d["energy"], value))
                        enter = min(enter, _ceil_pct(d["enter_energy"], value))
                    break
        energy, enter = max(1, energy), max(1, enter)
    pilot = (u or user(ctx))["pilot"]
    cut = ctx.gd.pilot_skills.get(pilot, {}).get(2)          # Info.GetOperatorReduceEnergy
    if cut:
        energy = max(1, energy - cut)
    total = max(energy, enter, 1)
    enter = min(enter, total)
    return enter, total - enter


def run_bonuses(ctx, dungeon_id):
    """Reward multipliers of a run: drop chance, "+" robot chance, gold."""
    m = {"drop": 1.0, "plus": 1.0, "gold": 1.0}
    if dungeon_id // 1000 == 0:                              # Lobby_List_ItemBase shows these on normal planets
        weekly = normal_bonus(ctx, dungeon_id)
        if weekly == 2:
            m["drop"] = 2.0
        elif weekly == 3:
            m["gold"] = 2.0
    keys = {BONUS_DROP: "drop", BONUS_PLUS: "plus", BONUS_GOLD: "gold"}
    for _scope, btype, value in ctx.events.planet_bonuses(dungeon_id, ctx.now):
        if btype in keys:
            m[keys[btype]] = max(m[keys[btype]], value / 100)
    return m


def spend_energy(ctx, u, amount):
    energy, emax, _ = settle_energy(ctx, u)
    if amount <= 0:
        return energy
    if energy < amount:
        raise CmdErr(2)
    ts = ctx.now if energy >= emax else reload(ctx)["energy_ts"]  # regen starts when dropping below max
    ctx.db.run("UPDATE users SET energy=?, energy_ts=? WHERE uid=?", energy - amount, ts, u["uid"])
    return energy - amount


def h_dungeon_start(ctx):
    u = user(ctx)
    dungeon_id, team_id = q_int(ctx, "dungeon_id"), q_int(ctx, "team_id", 1)
    if not ctx.gd.dungeon.is_playable(dungeon_id) or not 1 <= team_id <= 5:
        raise CmdErr(1)
    team = ctx.db.one("SELECT leader FROM teams WHERE uid=? AND idx=?", ctx.uid, team_id)
    if team is None or not team["leader"]:
        raise CmdErr(1)
    enter, due = dungeon_cost(ctx, dungeon_id, u)
    total_needed = enter + due
    energy, _, _ = settle_energy(ctx, u)
    if energy < total_needed:  # client checks the full cost before sending (GameManager.OnBattleStartButtonClick)
        raise CmdErr(2)
    spend_energy(ctx, reload(ctx), enter)
    run = ctx.gd.dungeon.roll(dungeon_id, random, **run_bonuses(ctx, dungeon_id))
    if vip_level(u, ctx.now):  # the client shows the 56 exp/gold as they are (Result_Exp, Result_Title)
        run["exp"] = run["exp"] * VIP_EXP // 100
        run["gold"] = run["gold"] * VIP_GOLD // 100
    ctx.db.run("INSERT OR REPLACE INTO playing (uid, dungeon_id, team_id, friend_id, start_ts, energy_due, run) "
               "VALUES (?,?,?,?,?,?,?)", ctx.uid, dungeon_id, team_id, q_int(ctx, "friend_id"), ctx.now, due,
               dumps(run))
    ctx.db.run("INSERT INTO dungeons (uid, dungeon_id, clear_state) VALUES (?,?,1) "
               "ON CONFLICT(uid, dungeon_id) DO NOTHING", ctx.uid, dungeon_id)
    ranking_on_start(ctx, dungeon_id)
    p = ctx.db.one("SELECT * FROM playing WHERE uid=?", ctx.uid)
    return {"info": {"25": block_energy(ctx, reload(ctx)), "56": play_block(p)}}


def h_dungeon_restart(ctx):  # 110: resume the saved run after an app restart
    user(ctx)
    p = ctx.db.one("SELECT * FROM playing WHERE uid=?", ctx.uid)
    if p is None:
        raise CmdErr(1)
    return {"info": {"56": play_block(p)}}


def h_dungeon_cancel(ctx):  # 54: retreat/defeat; the entry energy is not refunded
    u = user(ctx)
    ctx.db.run("DELETE FROM playing WHERE uid=?", ctx.uid)
    return {"info": {"25": block_energy(ctx, u)}}


def h_dungeon_continue(ctx):  # 55: revive in battle for 1 gem (Ingame_PopupManager checks gem > 0)
    u = user(ctx)
    if ctx.db.one("SELECT 1 FROM playing WHERE uid=?", ctx.uid) is None:
        raise CmdErr(1)
    if u["gem"] < 1:
        raise CmdErr(3)
    ctx.db.run("UPDATE users SET gem=gem-1 WHERE uid=?", ctx.uid)
    return {"22": {"gem": u["gem"] - 1}}


def h_dungeon_done(ctx):
    u = user(ctx)
    fields = decode_done(ctx.q.get("data", ""))
    p = ctx.db.one("SELECT * FROM playing WHERE uid=?", ctx.uid)
    if p is None or str(p["dungeon_id"]) != fields.get("dungeon", ""):
        raise CmdErr(1)
    run = json.loads(p["run"])
    clear_cs = max(0, (ctx.now - p["start_ts"]) // 10)   # 1/100 s, shown by the result screen (189)
    ranking_on_clear(ctx, u, p["dungeon_id"], clear_cs)  # before the EXP: the Rank limit is the level played at
    old_level = ctx.gd.player_level(u["exp"])
    new_exp = u["exp"] + run["exp"]
    ctx.db.run("UPDATE users SET exp=?, gold=gold+? WHERE uid=?", new_exp, run["gold"], ctx.uid)
    u = reload(ctx)
    if ctx.gd.player_level(new_exp) > old_level:  # Result_Exp refills energy on level-up
        emax = ctx.gd.max_energy(new_exp)
        ctx.db.run("UPDATE users SET energy=MAX(energy, ?), energy_ts=? WHERE uid=?", emax, ctx.now, ctx.uid)
    else:
        try:
            spend_energy(ctx, u, p["energy_due"])
        except CmdErr:  # regen may not cover it; never block a cleared run
            ctx.db.run("UPDATE users SET energy=0 WHERE uid=?", ctx.uid)
    for mon_index, level, plus in drops_of(run):
        info = ctx.gd.monster(mon_index)
        exp = robot_level_to_exp(level, info["exp_type"]) if info else 0
        m = add_monster(ctx, ctx.uid, mon_index, exp)
        if plus:
            stat = random.choice(("reinforce_hp", "reinforce_atk", "reinforce_rec"))
            ctx.db.run(f"UPDATE monsters SET {stat}={stat}+1 WHERE slot_index=?", m["slot_index"])
    was_cleared = ctx.db.one("SELECT clear_state FROM dungeons WHERE uid=? AND dungeon_id=?",
                             ctx.uid, p["dungeon_id"])["clear_state"] == 2
    ctx.db.run("UPDATE dungeons SET clear_state=2 WHERE uid=? AND dungeon_id=?", ctx.uid, p["dungeon_id"])
    if not was_cleared and planet_complete(ctx, p["dungeon_id"]):
        ctx.db.run("UPDATE users SET gem=gem+1 WHERE uid=?", ctx.uid)  # Result_FirstTimeClear adds 1 gem
    if p["friend_id"]:  # GameManager: a friend gives 10 once a day, an explorer 5; the client re-reads 27 later
        ctx.db.run("UPDATE users SET helper_point=helper_point+? WHERE uid=?",
                   helper_points_for(ctx, p["friend_id"]), ctx.uid)
    ctx.db.run("DELETE FROM playing WHERE uid=?", ctx.uid)
    u = reload(ctx)
    # No "40"/"23" here: blocks inside "info" are always applied, and the result screen then adds
    # the 56 exp/gold on top (Result_Exp / Result_Title), which would double-count.
    return {"info": {
        "41": block_inven(ctx, u), "43": block_team(ctx, u), "25": block_energy(ctx, u),
        "51": block_dungeon(ctx, u), "189": {"clear_time": clear_cs},
    }}


def planet_complete(ctx, dungeon_id):
    """InfoMyChar.IsAllCompleteColony: every consecutive stage id//10*10+1.. is cleared."""
    cleared = {r["dungeon_id"] for r in ctx.db.all(
        "SELECT dungeon_id FROM dungeons WHERE uid=? AND clear_state=2", ctx.uid)}
    sid = dungeon_id // 10 * 10 + 1
    while ctx.gd.dungeon.is_playable(sid):
        if sid not in cleared:
            return False
        sid += 1
    return True


# --------------------------------------------------------------------------- unit management

SKILL_UP_CHANCE = 0.25  # per material sharing the base's normal skill (assumed; not in the client)
PLUS_CAP = 99           # per stat, the "+" part (value % 1000); the parts count is value // 1000


def squad_slots(ctx):
    rows = ctx.db.all("SELECT leader, sub_1, sub_2, sub_3, sub_4 FROM teams WHERE uid=?", ctx.uid)
    return {v for r in rows for v in r if v}


def owned_materials(ctx, u, base_slot, raw):
    """Materials from `used_monster=a;b;c`: owned, distinct, not the base, not in a squad or the leader."""
    try:
        slots = [int(x) for x in raw.split(";") if x.strip()]
    except ValueError:
        raise CmdErr(1)
    if not slots or len(set(slots)) != len(slots) or base_slot in slots or len(slots) > 10:
        raise CmdErr(1)
    locked = squad_slots(ctx) | {u["leader_slot"]}
    mats = []
    for slot in slots:
        m = ctx.db.one("SELECT * FROM monsters WHERE uid=? AND slot_index=?", ctx.uid, slot)
        if m is None or slot in locked or m["like"]:
            raise CmdErr(1)
        mats.append(m)
    return mats


def h_reinforce(ctx):
    """58 Power-Up Fusion. Mirrors Lobby_Inventory_PowerUp.GetExp / GetCoin; the client deletes the
    materials itself on success and waits for 26 (ns_level != 0) before animating."""
    u = user(ctx)
    vvip = vip_level(u, ctx.now) == VVIP
    skill_chance = SKILL_UP_CHANCE * ctx.events.skillup_multiplier(ctx.now)  # 304 events
    skill_chance = min(1.0, skill_chance + (VVIP_SKILL_UP if vvip else 0))
    base = ctx.db.one("SELECT * FROM monsters WHERE uid=? AND slot_index=?", ctx.uid, q_int(ctx, "base_monster"))
    if base is None:
        raise CmdErr(1)
    mats = owned_materials(ctx, u, base["slot_index"], ctx.q.get("used_monster", ""))
    binfo = ctx.gd.monster(base["mon_index"])
    gain, plus_sum, type18 = 0, 0, 0
    plus = {k: base[k] for k in ("reinforce_hp", "reinforce_atk", "reinforce_rec")}
    skill_ups = 0
    for m in mats:
        info = ctx.gd.monster(m["mon_index"])
        bonus = 1.5 if info["color1"] == binfo["color1"] else 1.0
        gain += int(ctx.gd.robot_level(m["mon_index"], m["total_exp"]) * info["exp_base"] * bonus)
        for k in plus:
            plus_sum += m[k] % 1000
            plus[k] = plus[k] // 1000 * 1000 + min(PLUS_CAP, plus[k] % 1000 + m[k] % 1000)
        if 18 in (info["type1"], info["type2"]):
            type18 += info["rare"] * 100000
        if binfo["ns_index"] and info["ns_index"] == binfo["ns_index"] and random.random() < skill_chance:
            skill_ups += 1
    if vvip:
        gain = round(gain * VVIP_POWER_UP_EXP)  # Lobby_Inventory_PowerUp: Mathf.RoundToInt(exp * 1.1f)
    if plus_sum:
        plus_sum += sum(base[k] % 1000 for k in plus)
    cost = ctx.gd.robot_level(base["mon_index"], base["total_exp"]) * 100 * len(mats) + plus_sum * 1000 + type18
    if u["gold"] < cost:
        raise CmdErr(3)
    cap = robot_level_to_exp(binfo["max_lv"], binfo["exp_type"])
    new_exp = min(cap, base["total_exp"] + gain)
    ns = min(max(1, ctx.gd.skill_max.get(binfo["ns_index"], 1)), max(1, base["ns_level"]) + skill_ups)
    ctx.db.run("UPDATE monsters SET total_exp=?, ns_level=?, reinforce_hp=?, reinforce_atk=?, reinforce_rec=? "
               "WHERE slot_index=?", new_exp, ns, plus["reinforce_hp"], plus["reinforce_atk"],
               plus["reinforce_rec"], base["slot_index"])
    for m in mats:
        ctx.db.run("DELETE FROM monsters WHERE slot_index=?", m["slot_index"])
    ctx.db.run("UPDATE users SET gold=gold-? WHERE uid=?", cost, ctx.uid)
    if "tutorial_index" in ctx.q:
        ctx.db.run("UPDATE users SET tutorial_index=? WHERE uid=?", q_int(ctx, "tutorial_index"), ctx.uid)
    base = ctx.db.one("SELECT * FROM monsters WHERE slot_index=?", base["slot_index"])
    return {"23": {"gold": u["gold"] - cost}, "26": monster_json(base)}


def plus_points(m):
    return sum(m[k] % 1000 for k in ("reinforce_hp", "reinforce_atk", "reinforce_rec"))


def h_sell(ctx):
    """57: slot_index=a;b;c. InfoMyChar.GetTotalSellPrice: level * Price + all "+" * 10000.
    The client only updates from the reply (Recv_MoreInfo), so it carries 41/43 and the gold."""
    u = user(ctx)
    raw = ctx.q.get("slot_index", "")
    mats = owned_materials(ctx, u, None, raw)
    total = sum(ctx.gd.robot_level(m["mon_index"], m["total_exp"]) * ctx.gd.monster(m["mon_index"])["price"]
                + plus_points(m) * 10000 for m in mats)
    for m in mats:
        ctx.db.run("DELETE FROM monsters WHERE slot_index=?", m["slot_index"])
    ctx.db.run("UPDATE users SET gold=gold+? WHERE uid=?", total, ctx.uid)
    u = reload(ctx)
    return {"info": {"41": block_inven(ctx, u), "43": block_team(ctx, u), "23": {"gold": u["gold"]}}}


def h_evolve(ctx):
    """59: base_monster, used_monster=a;b, evolved_monster. Lobby_Inventory_Upgrade: the target's
    Evo_before is the base, the base is at Max Lv, materials are the target's Evo 1..5, price is
    base level * materials * 100. The client removes the materials and resets the robot to level 1
    itself (Recv_SuccessUpgrade), and Recv 59 ignores 41, so the reply is 23 gold + 26 robot."""
    u = user(ctx)
    base = ctx.db.one("SELECT * FROM monsters WHERE uid=? AND slot_index=?", ctx.uid, q_int(ctx, "base_monster"))
    target = ctx.gd.monster(q_int(ctx, "evolved_monster"))
    if base is None or target is None or target["evo_before"] != base["mon_index"]:
        raise CmdErr(1)
    binfo = ctx.gd.monster(base["mon_index"])
    level = ctx.gd.robot_level(base["mon_index"], base["total_exp"])
    if level < binfo["max_lv"]:
        raise CmdErr(1)
    # m_lMatrial holds -1 for unused material boxes; Send_UpgradeRobot always writes the first one
    raw = ";".join(x for x in ctx.q.get("used_monster", "").split(";") if x.strip() and not x.strip().startswith("-"))
    mats = owned_materials(ctx, u, base["slot_index"], raw) if target["evo_materials"] else []
    if sorted(m["mon_index"] for m in mats) != sorted(target["evo_materials"]):
        raise CmdErr(1)
    cost = level * len(mats) * 100
    if u["gold"] < cost:
        raise CmdErr(3)
    ns = base["ns_level"] if target["ns_index"] == binfo["ns_index"] else 1
    ns = min(ns, max(1, ctx.gd.skill_max.get(target["ns_index"], 1)))
    ctx.db.run("UPDATE monsters SET mon_index=?, total_exp=0, ns_level=? WHERE slot_index=?",
               target["index"], ns, base["slot_index"])
    for m in mats:
        ctx.db.run("DELETE FROM monsters WHERE slot_index=?", m["slot_index"])
    ctx.db.run("UPDATE users SET gold=gold-? WHERE uid=?", cost, ctx.uid)
    robot = ctx.db.one("SELECT * FROM monsters WHERE slot_index=?", base["slot_index"])
    return {"info": {"23": {"gold": u["gold"] - cost}, "26": monster_json(robot)}}


# --------------------------------------------------------------------------- gacha
# Lobby_GachaMessageBox_v2 checks the balance and deducts it locally before sending, then reads
# the robot from sub-packet 26 (one) or 31 {"list": [...]} (10+1, Lobby_Gacha shows 11).
# The balance block is sent back so the client's local deduction is overwritten with ours.

GACHA_TEN = 11  # "10+1 Play" (LangaugePack 1324/1326/1330)


def run_gacha(ctx, pool, column, balance_pkt, balance_key, cost_one, cost_ten=None):
    u = user(ctx)
    ten = cost_ten is not None and q_int(ctx, "gacha_num", 1) == 10
    cost, count = (cost_ten, GACHA_TEN) if ten else (cost_one, 1)
    if u[column] < cost:
        raise CmdErr(3)
    ctx.db.run(f"UPDATE users SET {column}={column}-? WHERE uid=?", cost, ctx.uid)
    robots = [monster_json(add_monster(ctx, ctx.uid, ctx.gd.gacha.roll(pool, random))) for _ in range(count)]
    out = {balance_pkt: {balance_key: u[column] - cost}}
    if ten:
        out["31"] = {"list": robots}
    else:
        out["26"] = robots[0]
    return out


ANNOUNCE_MIN_STARS = 5   # rare capsule odds: 4 stars 64 %, 5 stars 36 %, 6 stars 0.1 %


def announce_capsule(ctx, robots):
    """Tell every chat channel about the rare-capsule robots of ANNOUNCE_MIN_STARS and up."""
    if ctx.chat is None:
        return
    picks = [r["mon_index"] for r in robots if ctx.gd.monster(r["mon_index"])["rare"] >= ANNOUNCE_MIN_STARS]
    if picks:
        nick = user(ctx)["nick"]
        ctx.chat.announce([(nick, i) for i in picks])


def h_gacha_gem(ctx):  # 63: gacha_type 2 = rare capsule, 3 = special (event) capsule; both 5 gems
    special = ctx.events.special_capsule(ctx.now) if q_int(ctx, "gacha_type", 2) == 3 else None
    pool = [(int(i), 1.0) for i in special["pool"]] if special and special.get("pool") else "rare"
    out = run_gacha(ctx, pool, "gem", "22", "gem", 5, 50)
    bump(ctx, COUNT_CAPSULE_SPECIAL if q_int(ctx, "gacha_type", 2) == 3 else COUNT_CAPSULE_RARE)
    if special is None:
        announce_capsule(ctx, out["31"]["list"] if "31" in out else [out["26"]])
    # RUtil.GetTutorial: the client treats the tutorial as finished once a rare capsule was pulled
    ctx.db.run("UPDATE users SET tutorial_clear=1 WHERE uid=?", ctx.uid)
    return out


def h_gacha_helper(ctx):  # 68: 200 helper points, 2000 for 10+1
    out = run_gacha(ctx, "helper", "helper_point", "27", "point", 200, 2000)
    bump(ctx, COUNT_CAPSULE_HELPER)
    return out


def h_gacha_ticket(ctx):  # 69: shooting-star capsule
    return run_gacha(ctx, "star", "ticket", "29", "ticket", 1)


def h_gacha_zeta(ctx):  # 67: zeta capsule
    return run_gacha(ctx, "zeta", "zeta_ticket", "30", "zeta_ticket", 1)


# --------------------------------------------------------------------------- friends
FRIEND_ERR_NO_USER = 104   # Lobby_Friend_Search: "There is no user with such ID."


def helper_day(ms):
    """RUtil.IsToday: a day runs from 04:00 Korean time."""
    return kst(ms - 4 * 3600 * 1000).date()


def helper_points_for(ctx, fid):
    f = ctx.db.one("SELECT used_ts FROM friends WHERE uid=? AND fid=?", ctx.uid, fid)
    if f is None:
        return ADVENTURER_POINTS
    if f["used_ts"] and helper_day(f["used_ts"]) == helper_day(ctx.now):
        return 0
    ctx.db.run("UPDATE friends SET used_ts=? WHERE uid=? AND fid=?", ctx.now, ctx.uid, fid)
    return FRIEND_POINTS


def are_friends(ctx, a, b):
    return ctx.db.one("SELECT 1 FROM friends WHERE uid=? AND fid=?", a, b) is not None


def h_friend_request(ctx):  # /add_friend/mail/ to_uid= (result id "None"): a type-2 mail to the other player
    u = user(ctx)
    to = q_int(ctx, "to_uid")
    if player_entry(ctx, to) is None:
        raise CmdErr(FRIEND_ERR_NO_USER)
    if to == ctx.uid or are_friends(ctx, ctx.uid, to):
        raise CmdErr(1)
    if ctx.db.one("SELECT 1 FROM mail WHERE uid=? AND type=? AND from_uid=?", to, MAIL_FRIEND_REQUEST, ctx.uid) is None:
        send_mail(ctx.db, to, "", MAIL_FRIEND_REQUEST, from_user=u["nick"], from_uid=ctx.uid)
    return {}


def h_friend_accept(ctx):  # 47 friend_id=: needs their request; the client deletes the request mails itself
    u = user(ctx)
    fid = q_int(ctx, "friend_id")
    other = ctx.db.one("SELECT * FROM users WHERE uid=? AND initialized=1", fid)
    asked = ctx.db.one("SELECT 1 FROM mail WHERE uid=? AND type=? AND from_uid=?", ctx.uid, MAIL_FRIEND_REQUEST, fid)
    if other is None or asked is None:
        raise CmdErr(1)
    if not are_friends(ctx, ctx.uid, fid):
        if friend_count(ctx, ctx.uid) >= friend_max(ctx, u) or friend_count(ctx, fid) >= friend_max(ctx, other):
            raise CmdErr(1)
        for a, b in ((ctx.uid, fid), (fid, ctx.uid)):
            ctx.db.run("INSERT INTO friends (uid, fid, add_ts) VALUES (?,?,?)", a, b, ctx.now)
    # my own request to them, if any, is settled too
    ctx.db.run("DELETE FROM mail WHERE uid=? AND type=? AND from_uid=?", fid, MAIL_FRIEND_REQUEST, ctx.uid)
    return {"45": block_friends(ctx, reload(ctx))}


def h_friend_remove(ctx):  # 48 friend_id=
    u = user(ctx)
    fid = q_int(ctx, "friend_id")
    ctx.db.run("DELETE FROM friends WHERE (uid=? AND fid=?) OR (uid=? AND fid=?)", ctx.uid, fid, fid, ctx.uid)
    return {"45": block_friends(ctx, u)}


def h_friend_search(ctx):  # 71 friend_id= -> 190 (Recv_FindUser) + info.friend_num
    user(ctx)
    fid = q_int(ctx, "friend_id")
    e = player_entry(ctx, fid)
    if e is None:
        raise CmdErr(FRIEND_ERR_NO_USER)
    other = ctx.db.one("SELECT * FROM users WHERE uid=?", fid)
    e["friend_max"] = friend_max(ctx, other)
    return {"190": e, "info": {"friend_num": friend_count(ctx, fid)}}


# --------------------------------------------------------------------------- events (lz/events.py)
EVENT_STAMPS = ("204", "205", "206", "207", "208", "217")   # special planets, capsule, planet bonus, calendar,
                                                            # skill-up, gem-pack lists (PacketParser CheckPacket)


def event_stamp(ctx):
    return max(ctx.events.stamp(ctx.now),   # a new time-attack season brings a new planet in 75
               ranking.bounds(ranking.TIME_ATTACK, ranking.season(ranking.TIME_ATTACK, ctx.now))[0])


def h_event_times(ctx):  # 602, sent before login: when each event list last changed
    stamp = event_stamp(ctx)
    return {k: {"timestamp": stamp} for k in EVENT_STAMPS}


def h_skillup_time(ctx):  # 208: the skill-up list's time alone (the reply body is the block itself)
    return {"timestamp": event_stamp(ctx)}


def h_ping(ctx):  # 203: sent after 45 minutes without a request
    user(ctx)
    ctx.db.run("UPDATE users SET last_seen_ts=? WHERE uid=?", ctx.now, ctx.uid)
    return {}


def h_image_notice(ctx):  # 216; Lobby_Image_Notice reads each <FileName> (a 576x864 picture) and its <LinkUrl>
    def text(url):   # the client turns "&amp;" into "&" before it parses the XML, so "&" is escaped twice
        return url.replace("&", "&amp;amp;").replace("<", "&amp;lt;").replace(">", "&amp;gt;")
    items = "".join(f"<Notice><FileName>{text(img)}</FileName><LinkUrl>{text(link)}</LinkUrl></Notice>"
                    for img, link in ctx.events.image_notices(ctx.now))
    return {"notice_xml": f"<Notices>{items}</Notices>"}   # an empty list closes the popup at once


SOCIAL_GEMS = 1   # LangaugePack 3013/3015/3017, 9507: "1 Gem Stone has been added to your account."


def social_reward(kind):
    def run(ctx):  # 306-308: Shop > Like Facebook / Follow Twitter / LINEZETA Video, once per player each.
        # 305 (store review) uses the same reward. The client has Send_ReviewEventUse, but its review
        # dialog (Lobby_Result, strings 2119/2120, after a first planet clear) only opens the store page.
        user(ctx)
        if ctx.db.one("SELECT 1 FROM social_claims WHERE uid=? AND kind=?", ctx.uid, kind):
            return {}
        ctx.db.run("INSERT INTO social_claims (uid, kind, ts) VALUES (?, ?, ?)", ctx.uid, kind, ctx.now)
        grant(ctx, ctx.uid, 3, SOCIAL_GEMS)
        return reward_blocks(ctx, reload(ctx), [3])
    return run


def h_special_dungeons(ctx):  # 75; the client's time-attack planet is the 1000000+ entry here
    start, end = ranking.bounds(ranking.TIME_ATTACK, ranking.season(ranking.TIME_ATTACK, ctx.now))
    ta = {"dungeon_id": ranking.ta_planet(ctx.gd, ctx.now), "start_ts": start, "end_ts": end,
          "user_sort": 0, "event_type": -1}
    return {"list": ctx.events.special_dungeons(ctx.now) + [ta]}   # the reply body is the block itself


def h_dungeon_events(ctx):  # 302
    return {"list": ctx.events.dungeon_events(ctx.now)}   # the reply body is the block itself


def h_skillup_events(ctx):  # 304
    return {"list": ctx.events.skillup_events(ctx.now)}   # the reply body is the block itself


def h_gacha_events(ctx):  # 301
    return {"list": ctx.events.gacha_events(ctx.now)}   # the reply body is the block itself


# --------------------------------------------------------------------------- referral (Lobby_Recommendation)
REFER_BAD_ID = 1         # any error but 107 shows string 146 "Please check your Friend's ID"
REFER_ALREADY = 107      # string 313 "You have already recommended on this device"
REFERRAL_LAST_ROW = 21   # Recommend rows 1-20 are per count; the client shows row 21 for every count past 20


def referral_count(ctx, uid):
    return ctx.db.one("SELECT COUNT(*) AS n FROM users WHERE referred_by=?", uid)["n"]


def grant_pairs(ctx, pairs):
    """Grant table rewards [(type, value)] (type 5 value = a Lv1 robot id); returns the changed blocks."""
    for rtype, val in pairs:
        if rtype == REWARD_ZM:
            grant(ctx, ctx.uid, rtype, 1, val, 1)
        else:
            grant(ctx, ctx.uid, rtype, val)
    return reward_blocks(ctx, reload(ctx), [t for t, _ in pairs])


def grant_referral_row(ctx, row):
    return grant_pairs(ctx, ctx.gd.referral.get(row, []))


def h_referral_info(ctx):  # 250; the reply body is the block itself
    u = user(ctx)
    claimed = [r["num"] for r in ctx.db.all("SELECT num FROM referral_claims WHERE uid=? ORDER BY num", ctx.uid)]
    return {"did_recommend": u["referred_by"] != 0, "get_recommend_count": referral_count(ctx, ctx.uid),
            "get_reward_list": claimed}


def h_refer(ctx):  # 251 to_uid=: name the player who invited you; you get Recommend row 0
    u = user(ctx)
    to = q_int(ctx, "to_uid")
    if u["referred_by"] or (u["udid"] and ctx.db.one(
            "SELECT 1 FROM users WHERE udid=? AND referred_by!=0", u["udid"])):
        raise CmdErr(REFER_ALREADY)
    if to == ctx.uid or ctx.db.one("SELECT 1 FROM users WHERE uid=? AND initialized=1", to) is None:
        raise CmdErr(REFER_BAD_ID)
    ctx.db.run("UPDATE users SET referred_by=? WHERE uid=?", to, ctx.uid)
    return grant_referral_row(ctx, 0)


def h_referral_reward(ctx):  # 252 num=: the reward for reaching that many referrals
    num = q_int(ctx, "num")
    if not 1 <= num <= referral_count(ctx, ctx.uid):
        raise CmdErr(1)
    if ctx.db.one("SELECT 1 FROM referral_claims WHERE uid=? AND num=?", ctx.uid, num):
        raise CmdErr(1)
    ctx.db.run("INSERT INTO referral_claims (uid, num, ts) VALUES (?, ?, ?)", ctx.uid, num, ctx.now)
    return grant_referral_row(ctx, min(num, REFERRAL_LAST_ROW))


# --------------------------------------------------------------------------- league / time attack (lz/ranking.py)
def ranker_entry(ctx, uid):
    """A ranking row's player fields (PacketParser.GetFriendData), like a helper entry plus the league tier."""
    r = ctx.db.one("SELECT u.uid, u.nick, u.exp, u.base_type, m.* FROM users u "
                   "LEFT JOIN monsters m ON m.slot_index=u.leader_slot WHERE u.uid=?", uid)
    mon = r if r["mon_index"] is not None else {"mon_index": 0, "total_exp": 0, "ns_level": 1, "reinforce_hp": 0,
                                                "reinforce_atk": 0, "reinforce_rec": 0}
    e = helper_entry(r["uid"], r["nick"], r["exp"], mon)
    e.update(rank=ctx.gd.player_level(r["exp"]), type=r["base_type"], tier=league_tier(ctx, uid))
    return e


def league_tier(ctx, uid):
    last = ranking.season(ranking.LEAGUE, ctx.now) - 1
    return ranking.tier_of(ranking.league_standing(ctx.db, last, uid)[1])


def league_reward_due(ctx, uid):
    """(season, points, rank, reward pairs) of last season's league, or None when nothing is left to claim."""
    last = ranking.season(ranking.LEAGUE, ctx.now) - 1
    point, rank = ranking.league_standing(ctx.db, last, uid)
    pairs = ranking.reward_row(ctx.gd.rank_rewards["league"], rank)
    if not pairs or ranking.claimed(ctx.db, ranking.LEAGUE, last, uid):
        return None
    return last, point, rank, pairs


def h_league_info(ctx):  # 181; the reply body is the block itself
    user(ctx)
    point, rank = ranking.league_standing(ctx.db, ranking.season(ranking.LEAGUE, ctx.now), ctx.uid)
    return {"tier": league_tier(ctx, ctx.uid), "rank": rank, "point": point,
            "has_reward": league_reward_due(ctx, ctx.uid) is not None}


def h_league_top(ctx):  # 182
    user(ctx)
    top = ranking.league_top(ctx.db, ranking.season(ranking.LEAGUE, ctx.now))
    return {"top_rank": [dict(ranker_entry(ctx, uid), point=point, ranking=rank) for uid, point, rank in top]}


def h_league_reward(ctx):  # 183: last season's reward; the client then shows the reward of "rank"
    user(ctx)
    due = league_reward_due(ctx, ctx.uid)
    if due is None:
        raise CmdErr(1)
    last, point, rank, pairs = due
    ranking.claim(ctx.db, ranking.LEAGUE, last, ctx.uid, ctx.now)
    return dict(grant_pairs(ctx, pairs), tier=ranking.tier_of(rank), rank=rank, point=point)


def ta_index(ctx):
    t = q_int(ctx, "index")
    if t not in ranking.TA_TYPES:
        raise CmdErr(1)
    return t


def ta_reward_due(ctx, uid, t):
    last = ranking.season(ranking.TIME_ATTACK, ctx.now) - 1
    clear_cs, rank = ranking.ta_standing(ctx.db, last, t, uid)
    pairs = ranking.reward_row(ctx.gd.rank_rewards[t], rank)
    if not pairs or ranking.claimed(ctx.db, f"{ranking.TIME_ATTACK}{t}", last, uid):
        return None
    return last, clear_cs, rank, pairs


def h_ta_info(ctx):  # 186 index=
    user(ctx)
    t = ta_index(ctx)
    clear_cs, rank = ranking.ta_standing(ctx.db, ranking.season(ranking.TIME_ATTACK, ctx.now), t, ctx.uid)
    return {"index": t, "clear_time": clear_cs, "rank": rank, "has_reward": ta_reward_due(ctx, ctx.uid, t) is not None}


def h_ta_top(ctx):  # 187 index=
    user(ctx)
    t = ta_index(ctx)
    top = ranking.ta_top(ctx.db, ranking.season(ranking.TIME_ATTACK, ctx.now), t)
    return {"index": t, "top_rank": [dict(ranker_entry(ctx, uid), clear_time=cs, ranking=rank)
                                     for uid, cs, rank in top]}


def h_ta_reward(ctx):  # 188 index=
    user(ctx)
    t = ta_index(ctx)
    due = ta_reward_due(ctx, ctx.uid, t)
    if due is None:
        raise CmdErr(1)
    last, clear_cs, rank, pairs = due
    ranking.claim(ctx.db, f"{ranking.TIME_ATTACK}{t}", last, ctx.uid, ctx.now)
    return dict(grant_pairs(ctx, pairs), index=t, rank=rank, clear_time=clear_cs)


def ranking_on_start(ctx, dungeon_id):
    if ranking.is_league(dungeon_id):   # string 923: entering a league mission gives 1 LP
        ranking.add_points(ctx.db, ctx.uid, ranking.season(ranking.LEAGUE, ctx.now), 1)


def ranking_on_clear(ctx, u, dungeon_id, clear_cs):
    if ranking.is_league(dungeon_id):
        ranking.add_points(ctx.db, ctx.uid, ranking.season(ranking.LEAGUE, ctx.now),
                           ctx.gd.dungeon.dungeons[dungeon_id]["energy"])
    elif ranking.is_time_attack(dungeon_id):
        t = dungeon_id % 10
        limit = ranking.TA_LEVEL_LIMIT.get(t)
        if (dungeon_id - t == ranking.ta_planet(ctx.gd, ctx.now) and clear_cs <= ranking.TA_MAX_CS
                and (limit is None or ctx.gd.player_level(u["exp"]) <= limit)):
            ranking.add_time(ctx.db, ctx.uid, ranking.season(ranking.TIME_ATTACK, ctx.now), t, clear_cs, ctx.now)


# Lobby_Static_Coupon error codes (LangaugePack 9508, 9506, 9511, 9513)
COUPON_UNKNOWN, COUPON_EXPIRED, COUPON_USED_UP, COUPON_ALREADY_REDEEMED = 500, 501, 502, 503


def h_coupon(ctx):  # 700; the client reads nothing from the reply, so the changed balances ride as blocks
    code = ctx.q.get("code", "").strip().upper()
    entry = ctx.events.coupon(code) if code else None
    if entry is None:
        raise CmdErr(COUPON_UNKNOWN)
    if not ctx.events.coupon_open(entry, ctx.now):
        raise CmdErr(COUPON_EXPIRED)
    if ctx.db.one("SELECT 1 FROM coupon_uses WHERE code=? AND uid=?", code, ctx.uid):
        raise CmdErr(COUPON_ALREADY_REDEEMED)
    limit = int(entry.get("uses", 0))
    if limit and ctx.db.one("SELECT COUNT(*) AS n FROM coupon_uses WHERE code=?", code)["n"] >= limit:
        raise CmdErr(COUPON_USED_UP)
    rtype, num, mon_id, level = tuple(entry["reward"]) + (0,) * (4 - len(entry["reward"]))
    ctx.db.run("INSERT INTO coupon_uses (code, uid, ts) VALUES (?, ?, ?)", code, ctx.uid, ctx.now)
    grant(ctx, ctx.uid, rtype, num, mon_id, level or 1)
    return reward_blocks(ctx, reload(ctx), [rtype])


def h_send_chat(ctx):  # 400; the message comes back to the sender on the chat socket (lz/chat.py)
    u = user(ctx)
    msg = ctx.q.get("msg", "").strip()
    if msg and ctx.chat is not None:
        ctx.chat.say(ctx.uid, u["nick"], msg)
    return {}


def h_change_channel(ctx):  # 401; a "channel" that is not a number shows "Failed to connect to the channel."
    user(ctx)
    channel = q_int(ctx, "channel", -1)
    if not 1 <= channel <= chat.MAX_CHANNEL:
        return {"channel": "-"}
    if ctx.chat is not None:
        ctx.chat.set_channel(ctx.uid, channel)
    return {"channel": channel}


def h_gem_events(ctx):  # 310
    return {"list": ctx.events.gem_events(ctx.now)}   # the reply body is the block itself


def h_login_calendar(ctx):  # 303: this (Korean-time) month's calendar; Lobby_Login_Bonus shows 30 days
    today = kst(ctx.now).date()
    days = ctx.events.calendar(today.strftime("%Y-%m"))
    rewards = [{"date": d, "type": t, "number": n, "id": i, "level": lv}
               for d, (t, n, i, lv) in sorted(days.items()) if 1 <= d <= CALENDAR_DAYS]
    return {"list": [{"added_ts": ctx.events.stamp(ctx.now), "year": today.year, "month": today.month,
                      "reward_list": rewards}]}


def h_login_info(ctx):  # 300
    return {"sum": calendar_day(user(ctx))}


# --------------------------------------------------------------------------- gem shop
# Lobby_Use_Gem: each costs 1 gem; the client checks gem >= 1 and the caps but deducts nothing itself.

MAX_INVENTORY = 500     # Info.GetMaxInventroySize
MAX_FRIENDS = 100       # Info.GetMaxFriendListSize
INVENTORY_STEP = 5      # "increase your Hanger's capacity by 5"

# Store product id -> gems (Lobby_List.LoadGemMarket, DevelopInfo.GetGemString). The revival grants them for
# free: the patched client skips Google Play and sends a fake purchase naming the product.
GEM_PACKS = {"gem01": 1, "gem06": 6, "gem12": 12, "gem30": 30, "gem60": 60, "gem85": 85,
             "0910004617": 1, "0910004886": 6, "0910006768": 12, "0910006769": 30, "0910006770": 60,
             "0910006771": 85}
GEM_PACK_ORDER = [1, 6, 12, 30, 60, 85]   # shop buttons 320001-320006; 310 bonus_list follows this order
# One-time bonus on the very first purchase (Lobby_List.CreateNewContextGem shows it while 91.count < 1;
# the client only displays it, so the server adds it).
FIRST_PURCHASE_BONUS = {1: 1, 6: 3, 12: 5, 30: 10, 60: 22, 85: 35}


def spend_gem(ctx, u, amount):
    if u["gem"] < amount:
        raise CmdErr(3)
    ctx.db.run("UPDATE users SET gem=gem-? WHERE uid=?", amount, u["uid"])


def h_buy_energy(ctx):  # 61: full refill
    u = user(ctx)
    energy, emax, _ = settle_energy(ctx, u)
    if energy >= emax:
        raise CmdErr(1)
    spend_gem(ctx, u, 1)
    ctx.db.run("UPDATE users SET energy=?, energy_ts=? WHERE uid=?", emax, ctx.now, ctx.uid)
    u = reload(ctx)
    return {"22": {"gem": u["gem"]}, "25": block_energy(ctx, u)}


def h_buy_inventory(ctx):  # 60: +5 hangar slots
    u = user(ctx)
    if u["inven_max"] >= MAX_INVENTORY:
        raise CmdErr(1)
    spend_gem(ctx, u, 1)
    ctx.db.run("UPDATE users SET inven_max=MIN(?, inven_max+?) WHERE uid=?", MAX_INVENTORY, INVENTORY_STEP, ctx.uid)
    u = reload(ctx)
    return {"22": {"gem": u["gem"]}, "42": {"inven_max": u["inven_max"]}}


def h_buy_friend_slot(ctx):  # 62: +1 friend slot
    u = user(ctx)
    if friend_max(ctx, u) >= MAX_FRIENDS:
        raise CmdErr(1)
    spend_gem(ctx, u, 1)
    ctx.db.run("UPDATE users SET friend_max_buy=friend_max_buy+1 WHERE uid=?", ctx.uid)
    u = reload(ctx)
    return {"22": {"gem": u["gem"]}, "46": {"friend_max": friend_max(ctx, u)}}


def h_buy_pilot(ctx):  # 64: index=<OperatorData index>; buying does not select it (Operator_Popup_Confirm)
    u = user(ctx)
    idx = q_int(ctx, "index")
    price = ctx.gd.pilot_price.get(idx)
    if price is None or ctx.db.one("SELECT 1 FROM pilots WHERE uid=? AND pilot=?", ctx.uid, idx):
        raise CmdErr(1)
    spend_gem(ctx, u, price)
    ctx.db.run("INSERT INTO pilots (uid, pilot) VALUES (?,?)", ctx.uid, idx)
    u = reload(ctx)
    return {"22": {"gem": u["gem"]}, "95": block_pilot(ctx, u)}


def purchased_product(ctx):
    """The product id of a 90 request: tstore sends appid, Google sends base64 purchase JSON in data."""
    if ctx.q.get("appid"):
        return ctx.q["appid"]
    try:
        raw = base64.b64decode(ctx.q.get("data", "").replace(" ", "+"), validate=True)
        return str(json.loads(raw.decode("utf-8")).get("productId", ""))
    except (binascii.Error, ValueError, AttributeError):
        return ""


def h_buy_gem(ctx):  # 90: free gem packs
    user(ctx)
    product = purchased_product(ctx)
    gems = GEM_PACKS.get(product)
    if gems is None:
        raise CmdErr(1)
    bonus = ctx.events.gem_bonus(GEM_PACK_ORDER.index(gems), ctx.now)   # 310 event, shown on top
    if block_pay(ctx)["count"] == 0:
        bonus += FIRST_PURCHASE_BONUS.get(gems, 0)
    gems += bonus
    ctx.db.run("UPDATE users SET gem=gem+? WHERE uid=?", gems, ctx.uid)
    ctx.db.run("INSERT INTO payments (uid, product, gem, ts) VALUES (?,?,?,?)", ctx.uid, product, gems, ctx.now)
    return {"22": {"gem": reload(ctx)["gem"]}, "91": block_pay(ctx)}


def block_pay(ctx, u=None):
    """Recv_Payed_Info. The client never requests 91 itself; it learns the count from 91 blocks in replies."""
    uid = u["uid"] if u is not None else ctx.uid
    row = ctx.db.one("SELECT COALESCE(SUM(gem), 0) AS s, COUNT(*) AS n, COALESCE(MAX(ts), 0) AS t "
                     "FROM payments WHERE uid=?", uid)
    return {"sum": row["s"], "count": row["n"], "last_ts": row["t"]}


def h_pay_info(ctx):  # 91
    user(ctx)
    return block_pay(ctx)


# --------------------------------------------------------------------------- VIP service (Lobby_VIP_Info)

DAY_MS = 24 * 60 * 60 * 1000
VIP, VVIP = 1, 2   # 65 type= (Lobby_VIP_Info.SetItem), and Lobby_VIP_Info.m_iVIP_Level
VIP_PRICES = {VIP: {7: 7, 30: 25, 90: 55}, VVIP: {7: 10, 30: 35, 90: 70}}  # days: gems (SetItem)
VIP_EXP, VIP_GOLD = 115, 110   # % of mission EXP and gold, VIP and VVIP (panel sprites icon_exp_15, icon_g_15)
VVIP_POWER_UP_EXP = 1.1        # Lobby_Inventory_PowerUp shows the EXP * 1.1 in VVIP
VVIP_SKILL_UP = 0.05           # "+5% Increased Chance for Skill Lv. Up", added to SKILL_UP_CHANCE (assumed)


def vip_level(u, now):
    """Lobby_VIP_Info.SetVIPTime: 2 while VVIP runs, else 1 while VIP runs, else 0."""
    if now < u["vvip_end_ts"]:
        return VVIP
    if now < u["vip_end_ts"]:
        return VIP
    return 0


def block_vip(ctx, u):  # 240 Recv_Get_VIP_Info; the client never asks for it, so replies carry it
    return {"vip_end_ts": u["vip_end_ts"], "vvip_end_ts": u["vvip_end_ts"]}


def add_vip(ctx, uid, vip_type, days):
    """Add days of service. In VVIP the client shows the VIP time left as vip_end - vvip_end, so VIP time
    waits while VVIP runs: VVIP pushes a running VIP back, and VIP bought in VVIP starts after it."""
    u = ctx.db.one("SELECT vip_end_ts, vvip_end_ts FROM users WHERE uid=?", uid)
    vip, vvip, add = u["vip_end_ts"], u["vvip_end_ts"], days * DAY_MS
    if vip_type == VVIP:
        start = max(ctx.now, vvip)
        if vip > start:
            vip += add
        vvip = start + add
    else:
        vip = max(ctx.now, vip, vvip) + add
    ctx.db.run("UPDATE users SET vip_end_ts=?, vvip_end_ts=? WHERE uid=?", vip, vvip, uid)


def h_buy_vip(ctx):  # 65 type=1 VIP / 2 VVIP, period=days; the client checks the gems but deducts nothing
    u = user(ctx)
    vip_type, days = q_int(ctx, "type"), q_int(ctx, "period")
    price = VIP_PRICES.get(vip_type, {}).get(days)
    if price is None:
        raise CmdErr(1)
    spend_gem(ctx, u, price)
    add_vip(ctx, ctx.uid, vip_type, days)
    u = reload(ctx)
    return {"22": {"gem": u["gem"]}, "240": block_vip(ctx, u)}


# --------------------------------------------------------------------------- routing table
# command prefix -> (result packet id, handler, needs_token)
# Commands not listed here fall back to {"<id>": {"cmderr": 0}} via KNOWN_IDS below.

ROUTES = {
    "/new/murodel/": ("101", h_new_account, False),
    "/login/murodel/": ("102", h_get_token, False),
    "/relocate/data_relocate/murodel/": ("151", h_change_password, False),
    "/version_info/common/murodem/": ("210", h_version, False),
    "/login/murodem/": ("103", h_login, True),
    "/init/user/murodem/": ("10", h_init_user, True),
    "/info_all/united/murodem/": ("601", h_info_all, True),
    "/info/user/murodem/": ("40", simple_block(block_user), True),
    "/info/inven/murodem/": ("41", simple_block(block_inven), True),
    "/info/inven_max/murodem/": ("42", simple_block(lambda c, u: {"inven_max": u["inven_max"]}), True),
    "/info/team/murodem/": ("43", simple_block(block_team), True),
    "/info/gem/murodem/": ("22", simple_block(lambda c, u: {"gem": u["gem"]}), True),
    "/info/gold/murodem/": ("23", simple_block(lambda c, u: {"gold": u["gold"]}), True),
    "/info/energy/murodem/": ("25", simple_block(block_energy), True),
    "/info/helper/murodem/": ("27", simple_block(lambda c, u: {"point": u["helper_point"]}), True),
    "/info/zeta_ticket/murodem/": ("30", simple_block(lambda c, u: {"zeta_ticket": u["zeta_ticket"]}), True),
    "/info/friend/murodem/": ("45", simple_block(block_friends), True),
    "/info/dungeon/murodem/": ("51", simple_block(block_dungeon), True),
    "/info/pilot/murodem/": ("95", simple_block(block_pilot), True),
    "/list/adventurer/murodem/": ("50", simple_block(block_adventurers), True),
    "/set/nick/murodem/": ("40", h_set_nick, True),
    "/set/team/murodem/": ("49", h_set_team, True),
    "/set/leader/murodem/": ("70", h_set_leader, True),
    "/get/leader/murodem/": ("72", h_get_leader, True),
    "/set_pilot/pilot/murodem/": ("96", h_set_pilot, True),
    "/set_ship/pilot/murodem/": ("97", h_set_ship, True),
    "/skip/tutorial/murodem/": ("16", h_skip_tutorial, True),
    "/server_time/common/murodem/": ("200", simple_block(block_server_time), True),
    "/notice/common/murodem/": ("201", h_notice, True),
    "/receive/mail/murodem/": ("81", h_mail_list, True),
    "/read/mail/murodem/": ("85", h_mail_read, True),
    "/remove/mail/murodem/": ("83", h_mail_remove, True),
    "/send/mail/murodem/": ("None", h_mail_send, True),
    "/add_friend/mail/murodem/": ("None", h_friend_request, True),
    "/add/friend/murodem/": ("47", h_friend_accept, True),
    "/remove/friend/murodem/": ("48", h_friend_remove, True),
    "/search/friend/murodem/": ("71", h_friend_search, True),
    "/info/achievement/murodem/": ("160", h_achievements, True),
    "/complete/achievement/murodem/": ("161", h_achievement_complete, True),
    "/get_reward/achievement/murodem/": ("162", h_achievement_reward, True),
    "/event_ts_all/united/murodem/": ("602", h_event_times, False),  # sent pre-login with token=0
    "/list_period_dungeon/dungeon/murodem/": ("75", h_special_dungeons, True),
    "/list_dungeon_event/event/murodem/": ("302", h_dungeon_events, True),
    "/list_skillup_event/event/murodem/": ("304", h_skillup_events, True),
    "/list_gacha_event/event/murodem/": ("301", h_gacha_events, True),
    "/list_payback_event/event/murodem/": ("310", h_gem_events, True),
    "/list_login_event/event/murodem/": ("303", h_login_calendar, True),
    "/login_info/event/murodem/": ("300", h_login_info, True),
    "/start/dungeon/murodem/": ("52", h_dungeon_start, True),
    "/done/dungeon/murodem/": ("53", h_dungeon_done, True),
    "/cancel/dungeon/murodem/": ("54", h_dungeon_cancel, True),
    "/continue/dungeon/murodem/": ("55", h_dungeon_continue, True),
    "/restart/dungeon/murodem/": ("110", h_dungeon_restart, True),
    "/sell/user_monster/murodem/": ("57", h_sell, True),
    "/reinforce/user_monster/murodem/": ("58", h_reinforce, True),
    "/evolve/user_monster/murodem/": ("59", h_evolve, True),
    "/consume_gem/gacha/murodem/": ("63", h_gacha_gem, True),
    "/gacha/zeta_ticket/murodem/": ("67", h_gacha_zeta, True),
    "/gacha/helper/murodem/": ("68", h_gacha_helper, True),
    "/gacha/ticket/murodem/": ("69", h_gacha_ticket, True),
    "/consume_gem/inven_max/murodem/": ("60", h_buy_inventory, True),
    "/consume_gem/energy/murodem/": ("61", h_buy_energy, True),
    "/consume_gem/friend_max/murodem/": ("62", h_buy_friend_slot, True),
    "/consume_gem/pilot/murodem/": ("64", h_buy_pilot, True),
    "/consume_gem/vip/murodem/": ("65", h_buy_vip, True),
    "/info/vip/murodem/": ("240", simple_block(block_vip), True),
    "/buy_gem/pay/murodem/": ("90", h_buy_gem, True),
    "/info/pay/murodem/": ("91", h_pay_info, True),
    "/static_coupon/coupon/murodem/": ("700", h_coupon, True),
    "/send_chat/chat/murodem/": ("400", h_send_chat, True),
    "/set_relocate/data_relocate/murodel/": ("150", h_transfer_setting, True),
    "/ping/common/murodem/": ("203", h_ping, True),
    "/skillup_event_ts/common/murodem/": ("208", h_skillup_time, True),
    "/notice_xml/common/murodem/": ("216", h_image_notice, True),
    "/facebook_event/event/murodem/": ("306", social_reward("facebook"), True),
    "/twitter_event/event/murodem/": ("307", social_reward("twitter"), True),
    "/youtube_event/event/murodem/": ("308", social_reward("youtube"), True),
    "/review_event/event/murodem/": ("305", social_reward("review"), True),
    "/update_channel/chat/murodem/": ("401", h_change_channel, True),
    "/info/recommend/murodem/": ("250", h_referral_info, True),
    "/recommend_user/recommend/murodem/": ("251", h_refer, True),
    "/get_user_reward/recommend/murodem/": ("252", h_referral_reward, True),
    "/get_rank/league/murodem/": ("181", h_league_info, True),
    "/get_top_rank/league/murodem/": ("182", h_league_top, True),
    "/get_reward/league/murodem/": ("183", h_league_reward, True),
    "/get_rank/time_attack/murodem/": ("186", h_ta_info, True),
    "/get_top_rank/time_attack/murodem/": ("187", h_ta_top, True),
    "/get_reward/time_attack/murodem/": ("188", h_ta_reward, True),
}

# Every command the 1.5.2.0 client can send (the client endpoint list plus a few
# Send_* methods missing from it). Unimplemented ones answer cmderr 0.
KNOWN_IDS = {
    "/skip/tutorial/murodem/": "16", "/list/adventurer/murodem/": "50", "/add/friend/murodem/": "47",
    "/remove/friend/murodem/": "48", "/start/dungeon/murodem/": "52", "/done/dungeon/murodem/": "53",
    "/cancel/dungeon/murodem/": "54", "/continue/dungeon/murodem/": "55", "/sell/user_monster/murodem/": "57",
    "/reinforce/user_monster/murodem/": "58", "/evolve/user_monster/murodem/": "59",
    "/consume_gem/inven_max/murodem/": "60", "/consume_gem/energy/murodem/": "61",
    "/consume_gem/friend_max/murodem/": "62", "/consume_gem/gacha/murodem/": "63",
    "/consume_gem/pilot/murodem/": "64", "/consume_gem/vip/murodem/": "65", "/gacha/zeta_ticket/murodem/": "67",
    "/gacha/helper/murodem/": "68", "/gacha/ticket/murodem/": "69", "/search/friend/murodem/": "71",
    "/list_period_dungeon/dungeon/murodem/": "75", "/remove/mail/murodem/": "83", "/read/mail/murodem/": "85",
    "/buy_gem/pay/murodem/": "90", "/info/pay/murodem/": "91", "/restart/dungeon/murodem/": "110",
    "/set_relocate/data_relocate/murodel/": "150", "/complete/achievement/murodem/": "161",
    "/get_reward/achievement/murodem/": "162", "/get_rank/league/murodem/": "181",
    "/get_top_rank/league/murodem/": "182", "/get_reward/league/murodem/": "183",
    "/get_rank/time_attack/murodem/": "186", "/get_top_rank/time_attack/murodem/": "187",
    "/get_reward/time_attack/murodem/": "188", "/ping/common/murodem/": "203",
    "/skillup_event_ts/common/murodem/": "208", "/notice_xml/common/murodem/": "216",
    "/info/vip/murodem/": "240", "/info/recommend/murodem/": "250", "/recommend_user/recommend/murodem/": "251",
    "/get_user_reward/recommend/murodem/": "252", "/login_info/event/murodem/": "300",
    "/list_gacha_event/event/murodem/": "301", "/list_dungeon_event/event/murodem/": "302",
    "/list_login_event/event/murodem/": "303", "/list_skillup_event/event/murodem/": "304",
    "/review_event/event/murodem/": "305", "/facebook_event/event/murodem/": "306",
    "/twitter_event/event/murodem/": "307", "/youtube_event/event/murodem/": "308",
    "/list_payback_event/event/murodem/": "310", "/send_chat/chat/murodem/": "400",
    "/update_channel/chat/murodem/": "401", "/set_notice/gm/murodem/gm": "500", "/reward_mail/gm/murodem/gm": "501",
    "/static_coupon/coupon/murodem/": "700", "/kakao/set_user/murodel/": "800", "/kakao/check_user/murodel/": "801",
    "/kakao/unset_user/murodel/": "802", "/kakao/invite/murodem/": "810", "/kakao/info_invite/murodem/": "811",
    "/kakao/info_gift/murodem/": "820", "/kakao/send_gift/murodem/": "821",
    "/kakao/add_friend_mail/murodem/": "830", "/kakao/info_block_message/murodem/": "840",
    "/kakao/block_message/murodem/": "841", "/add/gem/test/murodem/": "999",
    # Send_* methods whose result id is "None" or not in endpoints.tsv
    "/add_friend/mail/murodem/": "None", "/send/mail/murodem/": "None",
    "/add/user_monster/test/murodem/": "42",
}

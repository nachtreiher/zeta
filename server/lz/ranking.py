"""League and time-attack seasons, points, records and ranks (packets 181-188).

Seasons are weekly, in Korean time (the client's clock): the league ends every Monday 17:00 and time attack
every Tuesday 17:00 (BattleMenuManager.GetIsLeagueAvailable / GetIsTimeAttackAvailable close the menus from
17:00 to 18:00). A season number counts weeks from a fixed start; the previous season's rank decides the reward.

League points (string 923): 1 LP for entering a league mission (dungeons 8011-8015) and, on clear, more for
harder missions. Assumption: the clear gives the mission's energy cost as LP (10, 15, 25, 40, 50).
Time attack (string 927): the best clear time per type counts, only within 30 minutes. Type = stage % 10:
1 = Rank 50 limit, 2 = Rank 100 limit, 3 = no limit (Panel_SelectColony). The planet changes every season.
"""
import datetime

KST = datetime.timezone(datetime.timedelta(hours=9))
WEEK_MS = 7 * 24 * 3600 * 1000
LEAGUE_START = int(datetime.datetime(2026, 1, 5, 17, 0, tzinfo=KST).timestamp() * 1000)   # a Monday 17:00
TA_START = int(datetime.datetime(2026, 1, 6, 17, 0, tzinfo=KST).timestamp() * 1000)       # a Tuesday 17:00
LEAGUE, TIME_ATTACK = "league", "time_attack"
START = {LEAGUE: LEAGUE_START, TIME_ATTACK: TA_START}

LEAGUE_CATEGORY = 8                 # dungeon id // 1000
TA_BASE = 1000000                   # time-attack dungeons are 1000000 + planet * 10 + type
TA_TYPES = (1, 2, 3)
TA_LEVEL_LIMIT = {1: 50, 2: 100}    # strings 926 / 928
TA_MAX_CS = 30 * 60 * 100           # 30 minutes in 1/100 s
TOP = 100                           # ranks listed by 182 / 187
# Assumption: tier from last season's rank, on the League_Rewards bands (5 is the top; a higher tier is a
# promotion, BattleMenuManager.CheckLeagueTierChange; 0 = no league last season)
TIER_BANDS = ((10, 5), (50, 4), (150, 3), (450, 2))


def season(kind, now_ms):
    return (now_ms - START[kind]) // WEEK_MS


def bounds(kind, number):
    start = START[kind] + number * WEEK_MS
    return start, start + WEEK_MS - 1


def is_league(dungeon_id):
    return dungeon_id // 1000 == LEAGUE_CATEGORY


def is_time_attack(dungeon_id):
    return dungeon_id >= TA_BASE


def ta_planets(gd):
    return sorted(i for i in gd.dungeon.dungeons if i >= TA_BASE and i % 10 == 0
                  and any(gd.dungeon.is_playable(i + t) for t in TA_TYPES))


def ta_planet(gd, now_ms):
    planets = ta_planets(gd)
    return planets[season(TIME_ATTACK, now_ms) % len(planets)] if planets else 0


def tier_of(rank):
    if rank <= 0:
        return 0
    for last, tier in TIER_BANDS:
        if rank <= last:
            return tier
    return 1


def reward_row(rows, rank):
    """The reward pairs for a rank, as BattleMenuManager.GetMyLeagueReward picks them ([] = none)."""
    if rank <= 0:
        return []
    for rank_from, rank_to, pairs in rows:
        if rank_to == 0 and rank >= rank_from or rank_from <= rank <= rank_to:
            return pairs
    return []


# ---------------------------------------------------------------------- league points
def add_points(db, uid, number, points):
    db.run("INSERT INTO league_points (season, uid, point) VALUES (?, ?, ?) "
           "ON CONFLICT(season, uid) DO UPDATE SET point=point+excluded.point", number, uid, points)


def league_standing(db, number, uid):
    """(points, rank); rank 0 = no points that season. Equal points share a rank."""
    row = db.one("SELECT point FROM league_points WHERE season=? AND uid=?", number, uid)
    if row is None or row["point"] <= 0:
        return 0, 0
    above = db.one("SELECT COUNT(*) AS n FROM league_points WHERE season=? AND point>?", number, row["point"])["n"]
    return row["point"], above + 1


def league_top(db, number):
    rows = db.all("SELECT uid, point FROM league_points WHERE season=? AND point>0 ORDER BY point DESC, uid "
                  "LIMIT ?", number, TOP)
    return [(r["uid"], r["point"], 1 + sum(1 for o in rows if o["point"] > r["point"])) for r in rows]


# ---------------------------------------------------------------------- time-attack records
def add_time(db, uid, number, ta_type, clear_cs, now_ms):
    db.run("INSERT INTO ta_records (season, type, uid, clear_cs, ts) VALUES (?, ?, ?, ?, ?) "
           "ON CONFLICT(season, type, uid) DO UPDATE SET clear_cs=excluded.clear_cs, ts=excluded.ts "
           "WHERE excluded.clear_cs < ta_records.clear_cs", number, ta_type, uid, clear_cs, now_ms)


def ta_standing(db, number, ta_type, uid):
    """(best clear time in 1/100 s, rank); (0, 0) = no record that season."""
    row = db.one("SELECT clear_cs FROM ta_records WHERE season=? AND type=? AND uid=?", number, ta_type, uid)
    if row is None:
        return 0, 0
    faster = db.one("SELECT COUNT(*) AS n FROM ta_records WHERE season=? AND type=? AND clear_cs<?",
                    number, ta_type, row["clear_cs"])["n"]
    return row["clear_cs"], faster + 1


def ta_top(db, number, ta_type):
    rows = db.all("SELECT uid, clear_cs FROM ta_records WHERE season=? AND type=? ORDER BY clear_cs, ts LIMIT ?",
                  number, ta_type, TOP)
    return [(r["uid"], r["clear_cs"], 1 + sum(1 for o in rows if o["clear_cs"] < r["clear_cs"])) for r in rows]


# ---------------------------------------------------------------------- season rewards
def claimed(db, kind, number, uid):
    return db.one("SELECT 1 FROM ranking_claims WHERE kind=? AND season=? AND uid=?", kind, number, uid) is not None


def claim(db, kind, number, uid, now_ms):
    db.run("INSERT INTO ranking_claims (kind, season, uid, ts) VALUES (?, ?, ?, ?)", kind, number, uid, now_ms)

"""SQLite persistence for player state. One connection, serialized by a lock."""
import sqlite3
import threading

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    uid             INTEGER PRIMARY KEY,
    password        TEXT NOT NULL,
    udid            TEXT NOT NULL DEFAULT '',
    lang_index      INTEGER NOT NULL DEFAULT 0,
    token           TEXT NOT NULL DEFAULT '',
    nick            TEXT NOT NULL DEFAULT '',
    base_type       INTEGER NOT NULL DEFAULT 0,
    exp             INTEGER NOT NULL DEFAULT 0,
    gold            INTEGER NOT NULL DEFAULT 0,
    gem             INTEGER NOT NULL DEFAULT 0,
    energy          INTEGER NOT NULL DEFAULT 0,
    energy_ts       INTEGER NOT NULL DEFAULT 0,   -- ms: when `energy` was last brought up to date
    inven_max       INTEGER NOT NULL DEFAULT 30,
    friend_max_buy  INTEGER NOT NULL DEFAULT 0,   -- extra friend slots bought with gems
    helper_point    INTEGER NOT NULL DEFAULT 0,
    ticket          INTEGER NOT NULL DEFAULT 0,
    zeta_ticket     INTEGER NOT NULL DEFAULT 0,
    tutorial_index  INTEGER NOT NULL DEFAULT 0,
    tutorial_clear  INTEGER NOT NULL DEFAULT 0,
    pilot           INTEGER NOT NULL DEFAULT 1,
    ship            INTEGER NOT NULL DEFAULT 10000,
    leader_slot     INTEGER NOT NULL DEFAULT 0,
    login_sum       INTEGER NOT NULL DEFAULT 0,
    beginner_sum    INTEGER NOT NULL DEFAULT 0,   -- days of the 7-day newcomer bonus granted
    last_login_day  TEXT NOT NULL DEFAULT '',
    created_ts      INTEGER NOT NULL DEFAULT 0,
    initialized     INTEGER NOT NULL DEFAULT 0,
    last_seen_ts    INTEGER NOT NULL DEFAULT 0,   -- ms of the last login (friend list "play_ts")
    month_key       TEXT NOT NULL DEFAULT '',     -- login calendar: Korean-time month 'YYYY-MM'
    month_login     INTEGER NOT NULL DEFAULT 0,   --   and the login days in it (300 "sum")
    vip_end_ts      INTEGER NOT NULL DEFAULT 0,   -- ms: VIP service ends (240)
    vvip_end_ts     INTEGER NOT NULL DEFAULT 0,   -- ms: VVIP service ends
    referred_by     INTEGER NOT NULL DEFAULT 0    -- uid this player entered as referrer (251)
);
CREATE TABLE IF NOT EXISTS monsters (
    slot_index      INTEGER PRIMARY KEY AUTOINCREMENT,
    uid             INTEGER NOT NULL,
    mon_index       INTEGER NOT NULL,
    total_exp       INTEGER NOT NULL DEFAULT 0,
    ns_level        INTEGER NOT NULL DEFAULT 1,
    reinforce_hp    INTEGER NOT NULL DEFAULT 0,
    reinforce_atk   INTEGER NOT NULL DEFAULT 0,
    reinforce_rec   INTEGER NOT NULL DEFAULT 0,
    like            INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS monsters_uid ON monsters(uid);
CREATE TABLE IF NOT EXISTS teams (
    uid     INTEGER NOT NULL,
    idx     INTEGER NOT NULL,          -- 1..5
    leader  INTEGER NOT NULL DEFAULT 0,
    sub_1   INTEGER NOT NULL DEFAULT 0,
    sub_2   INTEGER NOT NULL DEFAULT 0,
    sub_3   INTEGER NOT NULL DEFAULT 0,
    sub_4   INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (uid, idx)
);
CREATE TABLE IF NOT EXISTS dungeons (
    uid         INTEGER NOT NULL,
    dungeon_id  INTEGER NOT NULL,
    clear_state INTEGER NOT NULL DEFAULT 0,   -- 1 played, 2 cleared
    PRIMARY KEY (uid, dungeon_id)
);
CREATE TABLE IF NOT EXISTS pilots (
    uid    INTEGER NOT NULL,
    pilot  INTEGER NOT NULL,
    PRIMARY KEY (uid, pilot)
);
CREATE TABLE IF NOT EXISTS mail (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    uid       INTEGER NOT NULL,
    type      INTEGER NOT NULL,
    from_user TEXT NOT NULL DEFAULT 'GM',
    from_uid  INTEGER NOT NULL DEFAULT 0,       -- sender of friend mail (types 1, 2)
    content   TEXT NOT NULL DEFAULT '',
    attach_type   INTEGER NOT NULL DEFAULT 0,
    attach_number INTEGER NOT NULL DEFAULT 0,
    attach_id     INTEGER NOT NULL DEFAULT 0,
    attach_level  INTEGER NOT NULL DEFAULT 0,
    read      INTEGER NOT NULL DEFAULT 0,
    send_ts   INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS mail_uid ON mail(uid);
CREATE TABLE IF NOT EXISTS counters (
    uid    INTEGER NOT NULL,
    type   INTEGER NOT NULL,                  -- Achieve_Manager condition type (7 helper, 8 rare, 13 special capsule)
    count  INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (uid, type)
);
CREATE TABLE IF NOT EXISTS friends (           -- one row per direction
    uid      INTEGER NOT NULL,
    fid      INTEGER NOT NULL,
    add_ts   INTEGER NOT NULL,
    used_ts  INTEGER NOT NULL DEFAULT 0,      -- last time uid cleared a mission with fid's helper
    PRIMARY KEY (uid, fid)
);
CREATE TABLE IF NOT EXISTS achievements (
    uid      INTEGER NOT NULL,
    idx      INTEGER NOT NULL,               -- Achievement table index
    achv_ts  INTEGER NOT NULL DEFAULT 0,     -- completed (ms)
    get_ts   INTEGER NOT NULL DEFAULT 0,     -- reward claimed (ms)
    PRIMARY KEY (uid, idx)
);
CREATE TABLE IF NOT EXISTS payments (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    uid      INTEGER NOT NULL,
    product  TEXT NOT NULL,                   -- store product id (gem01..gem85)
    gem      INTEGER NOT NULL,
    ts       INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS payments_uid ON payments(uid);
CREATE TABLE IF NOT EXISTS coupon_uses (
    code     TEXT NOT NULL,                   -- events.json coupon code, upper case
    uid      INTEGER NOT NULL,
    ts       INTEGER NOT NULL,
    PRIMARY KEY (code, uid)
);
CREATE TABLE IF NOT EXISTS social_claims (     -- 1-gem rewards of Shop > Facebook / Twitter / Video (306-308) and store review (305)
    uid      INTEGER NOT NULL,
    kind     TEXT NOT NULL,
    ts       INTEGER NOT NULL,
    PRIMARY KEY (uid, kind)
);
CREATE TABLE IF NOT EXISTS referral_claims (   -- referral count rewards claimed (252)
    uid      INTEGER NOT NULL,
    num      INTEGER NOT NULL,
    ts       INTEGER NOT NULL,
    PRIMARY KEY (uid, num)
);
CREATE TABLE IF NOT EXISTS league_points (     -- lz/ranking.py: league points per weekly season
    season   INTEGER NOT NULL,
    uid      INTEGER NOT NULL,
    point    INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (season, uid)
);
CREATE TABLE IF NOT EXISTS ta_records (        -- best time-attack clear per season and type (1/100 s)
    season   INTEGER NOT NULL,
    type     INTEGER NOT NULL,
    uid      INTEGER NOT NULL,
    clear_cs INTEGER NOT NULL,
    ts       INTEGER NOT NULL,
    PRIMARY KEY (season, type, uid)
);
CREATE TABLE IF NOT EXISTS ranking_claims (    -- season rewards claimed (183 / 188)
    kind     TEXT NOT NULL,                     -- 'league' or 'time_attack1'..'time_attack3'
    season   INTEGER NOT NULL,
    uid      INTEGER NOT NULL,
    ts       INTEGER NOT NULL,
    PRIMARY KEY (kind, season, uid)
);
CREATE TABLE IF NOT EXISTS playing (
    uid          INTEGER PRIMARY KEY,
    dungeon_id   INTEGER NOT NULL,
    team_id      INTEGER NOT NULL,
    friend_id    INTEGER NOT NULL DEFAULT 0,
    start_ts     INTEGER NOT NULL,
    energy_due   INTEGER NOT NULL DEFAULT 0,   -- charged on clear (ENE - enter_ENE)
    run          TEXT NOT NULL                 -- JSON packet-56 body from DungeonData.roll
);
"""

FIRST_UID = 1000000001  # client shows "ID : 1,000,000,001"; 10 digits, leading 1 = server 1


class DB:
    def __init__(self, path):
        self.conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)
        self._migrate()
        self.lock = threading.RLock()

    def _migrate(self):
        """Add columns introduced after a database was created."""
        have = {r["name"] for r in self.conn.execute("PRAGMA table_info(users)")}
        if "beginner_sum" not in have:
            self.conn.execute("ALTER TABLE users ADD COLUMN beginner_sum INTEGER NOT NULL DEFAULT 0")
        if "month_key" not in have:
            self.conn.execute("ALTER TABLE users ADD COLUMN month_key TEXT NOT NULL DEFAULT ''")
            self.conn.execute("ALTER TABLE users ADD COLUMN month_login INTEGER NOT NULL DEFAULT 0")
        if "last_seen_ts" not in have:
            self.conn.execute("ALTER TABLE users ADD COLUMN last_seen_ts INTEGER NOT NULL DEFAULT 0")
        if "vip_end_ts" not in have:
            self.conn.execute("ALTER TABLE users ADD COLUMN vip_end_ts INTEGER NOT NULL DEFAULT 0")
            self.conn.execute("ALTER TABLE users ADD COLUMN vvip_end_ts INTEGER NOT NULL DEFAULT 0")
        if "referred_by" not in have:
            self.conn.execute("ALTER TABLE users ADD COLUMN referred_by INTEGER NOT NULL DEFAULT 0")
        if "transfer_open" not in have:   # 150: the player allowed a game data transfer (151)
            self.conn.execute("ALTER TABLE users ADD COLUMN transfer_open INTEGER NOT NULL DEFAULT 0")
        mail = {r["name"] for r in self.conn.execute("PRAGMA table_info(mail)")}
        if "from_uid" not in mail:
            self.conn.execute("ALTER TABLE mail ADD COLUMN from_uid INTEGER NOT NULL DEFAULT 0")

    def __enter__(self):
        self.lock.acquire()
        self.conn.execute("BEGIN IMMEDIATE")
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            self.conn.execute("ROLLBACK" if exc_type else "COMMIT")
        finally:
            self.lock.release()
        return False

    def one(self, sql, *args):
        return self.conn.execute(sql, args).fetchone()

    def all(self, sql, *args):
        return self.conn.execute(sql, args).fetchall()

    def run(self, sql, *args):
        return self.conn.execute(sql, args)

    def next_uid(self):
        row = self.one("SELECT MAX(uid) AS m FROM users")
        return max(FIRST_UID, (row["m"] or 0) + 1)

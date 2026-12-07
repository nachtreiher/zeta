"""Master data loaded from the client's TextAssets (server/textassets/*.txt).

The tables are tab-separated with one or two header rows (Korean, then English).
Data rows are the rows whose first cell is an integer; the header used for column
names is the last non-data row before the first data row.
"""
import glob
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEXTASSETS = os.path.join(ROOT, "textassets")


def _is_int(s):
    s = s.strip()
    return s.lstrip("-").isdigit()


def load_table(name, directory=TEXTASSETS):
    """Return (columns, rows) where rows are lists of stripped strings."""
    matches = glob.glob(os.path.join(directory, f"{name}__*.txt"))
    if not matches:
        raise FileNotFoundError(f"no TextAsset named {name} in {directory}")
    with open(matches[0], encoding="utf-8-sig", errors="replace") as fh:
        lines = fh.read().splitlines()
    header, rows = [], []
    for line in lines:
        cells = [c.strip() for c in line.split("\t")]
        if cells and _is_int(cells[0]):
            rows.append(cells)
        elif not rows:
            header = cells
    return header, rows


def _int(cells, i, default=0):
    try:
        return int(float(cells[i]))
    except (IndexError, ValueError):
        return default


def _float(cells, i, default=0.0):
    try:
        return float(cells[i])
    except (IndexError, ValueError):
        return default


class GameData:
    def __init__(self, directory=TEXTASSETS):
        self.dir = directory
        self._load_levels()
        self._load_monsters()
        self._load_pilots()
        self._load_achievements()
        from .dungeon import DungeonData
        self.dungeon = DungeonData(directory)
        # Newcomer: Day, Reward_type, Reward (types: see handlers.grant)
        _, rows = load_table("Newcomer", directory)
        self.newcomer = {_int(r, 0): (_int(r, 1), _int(r, 2)) for r in rows}
        # NormalDungeonBonus: planet, bonus type (1 half energy, 2 2x drop, 3 2x gold), two weekday digits,
        # two time-table digits (Info_Colony_Manager.GetNormalColonyBonusTimeLeft)
        _, rows = load_table("NormalDungeonBonus", directory)
        self.normal_bonus = {_int(r, 0): (_int(r, 1), _int(r, 2), _int(r, 3)) for r in rows}
        self.gacha = GachaData(self, directory)
        # Recommend: Index (= referral count, 0 = the player who enters an ID), two unused columns, then five
        # (type, value) pairs (Lobby_Recommendation; type 5 value = robot id)
        # League_Rewards / TimeAttack_Rewards_0-2: Index, rank from, rank to (0 = and below), five (type, value)
        self.rank_rewards = {"league": self._rank_rewards("League_Rewards")}
        for t in (1, 2, 3):
            self.rank_rewards[t] = self._rank_rewards(f"TimeAttack_Rewards_{t - 1}")
        _, rows = load_table("Recommend", directory)
        self.referral = {_int(r, 0): [(_int(r, 3 + 2 * k), _int(r, 4 + 2 * k)) for k in range(5)
                                      if _int(r, 3 + 2 * k) > 0] for r in rows}

    def _rank_rewards(self, name):
        _, rows = load_table(name, self.dir)
        return [(_int(r, 1), _int(r, 2), [(_int(r, 3 + 2 * k), _int(r, 4 + 2 * k)) for k in range(5)
                                          if _int(r, 3 + 2 * k) > 0]) for r in sorted(rows, key=lambda r: _int(r, 0))]

    # Player level table: Level, Cost, Stamina, Friend, Total Exp
    def _load_levels(self):
        _, rows = load_table("LevelTable", self.dir)
        self.levels = []  # (level, cost, stamina, friend, total_exp)
        for r in rows:
            self.levels.append((_int(r, 0), _int(r, 1), _int(r, 2), _int(r, 3), _int(r, 4)))
        self.levels.sort()

    def player_level(self, exp):
        level = 1
        for lv, _cost, _sta, _fr, total in self.levels:
            if exp >= total:
                level = lv
            else:
                break
        return level

    def level_row(self, exp):
        lv = self.player_level(exp)
        for row in self.levels:
            if row[0] == lv:
                return row
        return self.levels[0]

    def max_energy(self, exp):
        return self.level_row(exp)[2]

    def max_friends(self, exp):
        return self.level_row(exp)[3]

    # OperatorData: index, rank, age, emblem, price (gems), ... Pilot 1 is free and owned from the start.
    def _load_pilots(self):
        _, rows = load_table("OperatorData", self.dir)
        self.pilot_price = {_int(r, 0): _int(r, 4) for r in rows}
        # OperatorSkillData: index, type, value1..6; a pilot has a non-combat (5) and a combat (6) skill.
        # Type 2 lowers a mission's energy cost by value1 (Info.GetOperatorReduceEnergy).
        _, skill_rows = load_table("OperatorSkillData", self.dir)
        skills = {_int(r, 0): (_int(r, 1), _int(r, 2)) for r in skill_rows}
        self.pilot_skills = {}
        for r in rows:
            self.pilot_skills[_int(r, 0)] = dict(skills[i] for i in (_int(r, 5), _int(r, 6)) if i in skills)

    # Achievement: index, condition type, condition value, value2, then 5 (reward type, value) pairs.
    # Reward types as in grant(); a robot reward's value is its MONSTER_INFO index (Lv1).
    def _load_achievements(self):
        _, rows = load_table("Achievement", self.dir)
        self.achievements = {}
        for r in rows:
            rewards = [(_int(r, i), _int(r, i + 1)) for i in range(4, 14, 2) if _int(r, i) > 0]
            self.achievements[_int(r, 0)] = {"cond": (_int(r, 1), _int(r, 2)), "rewards": rewards}

    # MONSTER_INFO: Index, Index2, Rare, melee, Color 1, Color 2, Type 1, Type 2, ... Max Lv(20) ...
    # EXP Base(24), EXP Type(25), Price(26), Evo_type(27), Evo_before(28), Evo 1..5 (29..33)
    def _load_monsters(self):
        header, rows = load_table("MONSTER_INFO", self.dir)
        col = {name: i for i, name in enumerate(header)}
        self.monsters = {}
        for r in rows:
            idx = _int(r, 0)
            self.monsters[idx] = {
                "index": idx,
                "rare": _int(r, col.get("Rare", 2)),
                "color1": _int(r, col.get("Color 1", 4)),
                "type1": _int(r, col.get("Type 1", 6)),
                "type2": _int(r, col.get("Type 2", 7)),
                "ns_index": _int(r, col.get("NS Index", 22)),
                "max_lv": _int(r, col.get("Max Lv", 20)),
                "exp_base": _int(r, col.get("EXP Base", 24)),
                "exp_type": _int(r, col.get("EXP Type", 25)),
                "price": _int(r, col.get("Price", 26)),
                "evo_before": _int(r, col.get("Evo_before", 28)),
                "evo_materials": [m for m in (_int(r, col.get(f"Evo {k}", 28 + k)) for k in range(1, 6)) if m > 0],
            }

        # Normal_Skill: Index, pvp_ava, subtype, subindex, subindex2, ava_turn, max_lv, ...
        _, rows = load_table("Normal_Skill", self.dir)
        self.skill_max = {_int(r, 0): _int(r, 6) for r in rows}

    def monster(self, index):
        return self.monsters.get(int(index))

    def robot_level(self, mon_index, total_exp):
        """_TInventoryRobot.RefreshLevel: highest level whose EXP threshold is reached, capped at Max Lv."""
        from .dungeon import robot_level_to_exp
        info = self.monster(mon_index)
        level = 1
        while level < info["max_lv"] and total_exp >= robot_level_to_exp(level + 1, info["exp_type"]):
            level += 1
        return level


class GachaData:
    """Capsule pools from the client's `gacha` table (Index = MONSTER_INFO index, rare_rate, normal_rate).

    The table holds two weight columns. The capsule screens promise more than the rare column
    gives (it also weights 3-star robots), so each pool is that column filtered to the stars the
    capsule's description names (LangaugePack 122, 91, 132):
      rare   (63, 5 gems)       rare_rate,   4 stars and up
      zeta   (67, zeta ticket)  rare_rate,   3 stars and up
      star   (69, shooting-star ticket) rare_rate, 6 stars and up
      helper (68, 200 points)   normal_rate
    """

    MIN_STARS = {"rare": 4, "zeta": 3, "star": 6}

    def __init__(self, gd, directory=TEXTASSETS):
        self.gd = gd
        _, rows = load_table("gacha", directory)
        rare, normal = [], []
        for r in rows:
            idx = _int(r, 0)
            if gd.monster(idx) is None:
                continue
            if _float(r, 1) > 0:
                rare.append((idx, _float(r, 1)))
            if _float(r, 2) > 0:
                normal.append((idx, _float(r, 2)))
        self.pools = {name: [(i, w) for i, w in rare if gd.monster(i)["rare"] >= stars]
                      for name, stars in self.MIN_STARS.items()}
        self.pools["helper"] = normal

    def roll(self, pool, rng):
        """pool: a pool name, or [(MONSTER_INFO index, weight)] (an event's special capsule)."""
        entries = self.pools[pool] if isinstance(pool, str) else [(i, w) for i, w in pool if self.gd.monster(i)]
        ids, weights = zip(*entries)
        return rng.choices(ids, weights=weights)[0]

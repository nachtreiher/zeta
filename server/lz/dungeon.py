"""Dungeon runs: wave generation, drops, rewards (packets 52-55, 110, 56, 189).

The client does not generate dungeons; the server rolls everything and sends packet 56:
  monster_list        [[Info_DungeonMonster id, ...] per wave]           (<= 10 waves)
  monster_index_list  [robot index dropped in wave k]                     (k < 10)
  monster_level_list  [level of that drop]
  drop_list           [1-based position in wave k of the dropping monster, 0 = none]
  chestbox_list       [1 = the drop is a gold chest instead of a robot]
  plus_list           [1 = the dropped robot is a "+" unit]
  exp / gold          totals shown and added by the result screen (chest gold included)

DUNGEON_INFO stage entries are (MonsterGroup, n). Assumption (the client never reads n):
n > 0 is the number of monsters drawn for the wave; n == 0 is a single (boss) draw.
"""
import json
import random

from .gamedata import _float, _int, load_table

MAX_WAVES = 10


def robot_level_to_exp(level, exp_type):
    """Inverse of Info.GetEXPToLevel (client), so the client shows exactly `level`."""
    if level <= 1 or exp_type <= 0:
        return 0
    return int(exp_type * ((level - 1) * 100 / 99) ** 2.5 + 0.5)


class DungeonData:
    def __init__(self, directory):
        self.dungeons = {}
        _, rows = load_table("DUNGEON_INFO", directory)
        for r in rows:
            idx = _int(r, 0)
            stages = []
            for j in range(MAX_WAVES):
                grp = _int(r, 9 + 2 * j, -1)
                if grp == -1:
                    break
                stages.append((grp, _int(r, 10 + 2 * j)))
            self.dungeons[idx] = {
                "index": idx, "plus_per": _int(r, 6), "energy": _int(r, 7), "enter_energy": _int(r, 8),
                "stages": stages,
            }
        self.groups = {}
        _, rows = load_table("Dungeon_MonsterGroup", directory)
        for r in rows:
            members = []
            for i in range(1, len(r) - 1, 2):
                mon, rate = _int(r, i), _int(r, i + 1)
                if mon <= 0:
                    break
                members.append((mon, rate))
            self.groups.setdefault(_int(r, 0), members)
        self.monsters = {}
        _, rows = load_table("Info_DungeonMonster", directory)
        for r in rows:
            self.monsters[_int(r, 0)] = {
                "drop_rate": _float(r, 8), "drop_item": _int(r, 10), "drop_lv": _int(r, 11),
                "chest_rate": _float(r, 12), "chest_val": _int(r, 13), "exp": _int(r, 14), "gold": _int(r, 15),
            }

    def is_playable(self, dungeon_id):
        d = self.dungeons.get(dungeon_id)
        return d is not None and dungeon_id % 10 != 0 and bool(d["stages"])

    def _draw(self, group, rng):
        members = self.groups.get(group) or []
        total = sum(rate for _, rate in members)
        if total <= 0:
            return members[0][0] if members else 0
        pick = rng.randrange(total)
        for mon, rate in members:
            if pick < rate:
                return mon
            pick -= rate
        return members[0][0]

    def roll(self, dungeon_id, rng=random, drop=1.0, plus=1.0, gold=1.0):
        """Roll a full run; returns the packet-56 body (without bookkeeping fields).
        drop / plus / gold multiply the drop chances, the "+" robot chance and the gold (event bonuses)."""
        d = self.dungeons[dungeon_id]
        waves, idx_list, lv_list, drop_list, chest_list, plus_list = [], [], [], [], [], []
        plus_mult, gold_mult = plus, gold
        exp = gold = 0
        for group, n in d["stages"][:MAX_WAVES]:
            wave = [self._draw(group, rng) for _ in range(max(1, n))]
            wave = [m for m in wave if m] or [0]
            waves.append(wave)
            drop_pos = drop_idx = drop_lv = chest = plus = 0
            for pos, mon in enumerate(wave, start=1):
                info = self.monsters.get(mon)
                if info is None:
                    continue
                exp += info["exp"]
                gold += info["gold"]
                if drop_pos:
                    continue
                if info["chest_val"] > 0 and rng.random() < min(1.0, info["chest_rate"] * drop):
                    drop_pos, chest, drop_idx = pos, 1, info["drop_item"]
                    gold += info["chest_val"]
                elif info["drop_item"] > 0 and rng.random() < min(1.0, info["drop_rate"] * drop):
                    drop_pos, drop_idx, drop_lv = pos, info["drop_item"], max(1, info["drop_lv"])
                    plus = 1 if rng.randrange(10000) < d["plus_per"] * plus_mult else 0
            idx_list.append(drop_idx)
            lv_list.append(drop_lv)
            drop_list.append(drop_pos)
            chest_list.append(chest)
            plus_list.append(plus)
        return {
            "monster_list": waves, "monster_index_list": idx_list, "monster_level_list": lv_list,
            "drop_list": drop_list, "chestbox_list": chest_list, "plus_list": plus_list,
            "exp": exp, "gold": int(gold * gold_mult),
        }


def drops_of(run):
    """[(robot index, level, plus)] the player receives on clear."""
    out = []
    for k, pos in enumerate(run["drop_list"]):
        if pos and not run["chestbox_list"][k] and run["monster_index_list"][k] > 0:
            out.append((run["monster_index_list"][k], run["monster_level_list"][k], run["plus_list"][k]))
    return out


def decode_done(data):
    """Decode Send_CompelteDungeon's `data` (XOR with DevelopInfo.m_strPassCode "asdf")."""
    key = b"asdf"
    raw = data.encode("latin-1", "replace")
    plain = bytes(b ^ key[i % 4] for i, b in enumerate(raw)).decode("latin-1")
    out = {}
    for part in plain.split("&"):
        k, _, v = part.partition("=")
        out[k] = v
    return out


def encode_done(text):
    """Client-side encoding, for tests."""
    key = b"asdf"
    raw = text.encode("latin-1")
    return bytes(b ^ key[i % 4] for i, b in enumerate(raw)).decode("latin-1")


def dumps(obj):
    return json.dumps(obj, separators=(",", ":"))

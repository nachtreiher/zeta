"""Send a reward mail (type 10, from "GM") to one player or to everyone. Safe while the server runs.

usage: python server/send_mail.py (--uid 1000000001 | --all) "message text" [--attach TYPE NUMBER [ID LEVEL]]
       [--db server/data/linezeta.db]

Attachment types: 1 gold, 2 helper points, 3 gems, 5 robot (NUMBER copies of MONSTER_INFO ID at LEVEL),
8 shooting-star tickets, 9 zeta tickets. Example: --attach 3 10   (10 gems)   --attach 5 1 44 5   (Lv5 robot #44)
"""
import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from lz.db import DB  # noqa: E402
from lz.handlers import send_mail  # noqa: E402


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    who = p.add_mutually_exclusive_group(required=True)
    who.add_argument("--uid", type=int)
    who.add_argument("--all", action="store_true")
    p.add_argument("text")
    p.add_argument("--attach", type=int, nargs="+", metavar="N")
    p.add_argument("--db", default=os.path.join(HERE, "data", "linezeta.db"))
    a = p.parse_args()
    if a.attach and len(a.attach) not in (2, 4):
        p.error("--attach takes TYPE NUMBER, or TYPE NUMBER ID LEVEL for a robot")
    if a.attach and a.attach[0] == 5 and len(a.attach) != 4:
        p.error("a robot attachment needs TYPE NUMBER ID LEVEL")
    db = DB(a.db)
    uids = ([r["uid"] for r in db.all("SELECT uid FROM users WHERE initialized=1")] if a.all
            else [a.uid] if db.one("SELECT 1 FROM users WHERE uid=?", a.uid) else [])
    if not uids:
        sys.exit("no such player")
    with db:
        for uid in uids:
            mid = send_mail(db, uid, a.text, attach=a.attach)
            print(f"mail {mid} -> {uid}")


if __name__ == "__main__":
    main()

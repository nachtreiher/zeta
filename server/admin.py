"""The admin panel on its own, for when the game server is not running (run_server.py also serves it).
Safe next to a running server too: SQLite serializes the writes.

usage: python server/admin.py [--db server/data/linezeta.db] [--events server/events.json] [--port 8190]
                              [--no-browser]
"""
import argparse
import os
import sys
import threading
import webbrowser

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from lz import admin  # noqa: E402
from lz.db import DB  # noqa: E402
from lz.events import Events  # noqa: E402
from lz.gamedata import GameData  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=os.path.join(HERE, "data", "linezeta.db"))
    ap.add_argument("--events", default=os.path.join(HERE, "events.json"))
    ap.add_argument("--port", type=int, default=8190)
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args()
    if not os.path.isfile(a.db):
        sys.exit(f"no database at {a.db}")
    api = admin.AdminApi(DB(a.db), GameData(), Events(a.events))
    admin.serve(api, a.port)
    url = f"http://127.0.0.1:{a.port}/"
    print(f"admin panel on {url} (Ctrl+C to stop)")
    if not a.no_browser:
        webbrowser.open(url)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()

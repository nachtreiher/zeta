"""Linezeta private server: CDN on :80, login server on :8181, game server on :8182, chat on :6060,
admin panel on http://127.0.0.1:8190/ (this machine only).

usage: python server/run_server.py [--db server/data/linezeta.db] [--cdn server/cdn] [--log runs/server.log]
                                   [--ports 80,8181,8182] [--events server/events.json] [--admin-port 8190]
--admin-port 0 turns the admin panel off.
"""
import argparse
import datetime
import http.server
import os
import socketserver
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from lz import admin  # noqa: E402
from lz.app import App  # noqa: E402
from lz.chat import ChatHub  # noqa: E402
from lz.db import DB  # noqa: E402
from lz.events import Events  # noqa: E402
from lz.gamedata import GameData  # noqa: E402

_log_lock = threading.Lock()
LOG_PATH = None


def log(line):
    stamp = datetime.datetime.now().strftime("%H:%M:%S.%f")[:-3]
    text = f"{stamp} {line}"
    with _log_lock:
        print(text, flush=True)
        if LOG_PATH:
            with open(LOG_PATH, "a", encoding="utf-8") as fh:
                fh.write(text + "\n")


def write_paced(out, data, chunk=65536, pause=0.01):
    """Write data in small chunks with a short pause between them.

    The Unity 4.6 WWW of the client can stall for ever (or report an error) when a large
    UnityWeb bundle arrives at full local speed. A pace of about 6 MB/s was tested
    to download all 316 bundles without a stall.
    """
    for i in range(0, len(data), chunk):
        out.write(data[i:i + chunk])
        if pause:
            time.sleep(pause)


def make_handler(app, cdn_root):
    class Handler(http.server.BaseHTTPRequestHandler):
        def _send(self, status, data, ctype="application/json", paced=False):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            if paced:
                write_paced(self.wfile, data)
            else:
                self.wfile.write(data)

        def _handle(self):
            port = self.server.server_address[1]
            length = int(self.headers.get("Content-Length") or 0)
            if length:
                self.rfile.read(length)
            if port == 80:
                rel = self.path.split("?", 1)[0].lstrip("/")
                full = os.path.normpath(os.path.join(cdn_root, rel))
                if full.startswith(os.path.normpath(cdn_root) + os.sep) and os.path.isfile(full):
                    with open(full, "rb") as fh:
                        data = fh.read()
                    log(f"CDN 200 {rel} ({len(data)} bytes)")
                    return self._send(200, data, "application/octet-stream", paced=True)
                log(f"CDN 404 {rel}")
                return self._send(404, b"")
            status, data = app.handle_bytes(self.path)
            log(f":{port} {self.path}\n    -> {status} {data[:400].decode('utf-8', 'replace')}")
            self._send(status, data)

        do_GET = do_POST = _handle

        def log_message(self, *args):
            pass

    return Handler


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def main():
    global LOG_PATH
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=os.path.join(HERE, "data", "linezeta.db"))
    ap.add_argument("--cdn", default=os.path.join(HERE, "cdn"))
    ap.add_argument("--log", default=None)
    ap.add_argument("--events", default=os.path.join(HERE, "events.json"))
    ap.add_argument("--ports", default="80,8181,8182")
    ap.add_argument("--admin-port", type=int, default=8190)
    args = ap.parse_args()
    LOG_PATH = args.log
    os.makedirs(os.path.dirname(os.path.abspath(args.db)), exist_ok=True)
    db, gd, events = DB(args.db), GameData(), Events(args.events)
    chat = ChatHub(log=log)
    app = App(db, gd, log=log, events=events, chat=chat)
    handler = make_handler(app, os.path.abspath(args.cdn))
    for port in (int(p) for p in args.ports.split(",")):
        srv = Server(("0.0.0.0", port), handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        log(f"listening on :{port}")
    log(f"chat on :{chat.serve()}")
    if args.admin_port:
        admin.serve(admin.AdminApi(db, gd, events, log=log, chat=chat), args.admin_port)
        log(f"admin panel on http://127.0.0.1:{args.admin_port}/")
    threading.Event().wait()


if __name__ == "__main__":
    main()

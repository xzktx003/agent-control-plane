import argparse
import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from .bot_flow import mark_read, snapshot
from .runtime import Runtime, SimulatedExecutor, SimulatedProbe
from .scheduler import Conflict, connect, dispatch_tick, integer, submit, transition


def names(values):
    return (isinstance(values, list) and values
            and all(isinstance(v, str) and v.strip() for v in values)
            and len(set(values)) == len(values))


def load_config(path):
    config = json.loads(path.read_text(encoding="utf8"))
    queues = config["queues"]
    if not (names(config["bots"]) and isinstance(queues, dict) and names(list(queues))
            and all(names(slots) for slots in queues.values())):
        raise ValueError("expected unique bot names and named queues with unique slots")
    integer(config["port"], 65535)
    database = os.getenv("ACP_DATABASE", config["database"])
    config["database"] = database if database == ":memory:" else path.parent / database
    return config


def command(db, config, body, runtime=None):
    action = body["action"]
    if action == "submit":
        return submit(db, config, body["bot"], body["title"], body["queue"],
                      body.get("priority", 5), body.get("slots", 1))
    if action == "tick":
        if runtime is not None:
            return runtime.tick()
        queues = config["queues"]
        return dispatch_tick(db, queues, {s: True for slots in queues.values() for s in slots})
    if action == "read":
        if body["bot"] not in config["bots"]:
            raise ValueError("unknown bot")
        return mark_read(db, body["bot"], body["through_id"])
    return transition(db, body["job_id"], body["version"], action)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, data, mime="application/json"):
        if mime == "application/json":
            data = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def handle_request(self):
        host = f"127.0.0.1:{self.server.server_port}"
        if self.headers.get("Host") != host or self.headers.get("Origin", "http://" + host) != "http://" + host:
            return self.reply(403, "local requests only")
        path = urlsplit(self.path).path
        db, config = self.server.db, self.server.config
        if self.command == "GET":
            if path == "/api/state":
                return self.reply(200, snapshot(db, config))
            assets = {"/": ("index.html", "text/html; charset=utf-8"),
                      "/style.css": ("style.css", "text/css"),
                      "/app.mjs": ("app.mjs", "text/javascript"),
                      "/incidents.mjs": ("incidents.mjs", "text/javascript")}
            if path in assets:
                name, mime = assets[path]
                return self.reply(200, (Path(__file__).parent / "static" / name).read_bytes(), mime)
        elif path == "/api/action":
            if self.headers.get_content_type() != "application/json":
                return self.reply(415, "JSON required")
            try:
                size = integer(int(self.headers["Content-Length"]), 8192)
                result = command(db, config, json.loads(self.rfile.read(size)),
                                 getattr(self.server, "runtime", None))
            except Conflict as error:
                return self.reply(409, str(error))
            except (ValueError, KeyError, TypeError, RecursionError):
                return self.reply(400, "invalid action or parameters")
            return self.reply(200, result)
        self.reply(404, "unknown route")

    do_GET = do_POST = handle_request


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, default=Path("examples/config.json"))
    parser.add_argument("--simulate", action="store_true", help="use disposable in-memory jobs and executor")
    args = parser.parse_args()
    config = load_config(args.config)
    with HTTPServer(("127.0.0.1", config["port"]), Handler) as server:
        server.config = config
        server.db = connect(":memory:" if args.simulate else config["database"])
        if args.simulate:
            server.runtime = Runtime(server.db, config["queues"], SimulatedProbe(), SimulatedExecutor())
        try:
            snapshot(server.db, config)
            print(f"Open http://127.0.0.1:{server.server_port}/", flush=True)
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.db.close()


if __name__ == "__main__":
    main()

"""The panel in a web browser, for apps that cannot host it.

VectorCraft has no extension panels, so ``python -m cameo_helper.web`` serves
the panel the Illustrator extension shows and opens it in the default browser.
The page sends the same messages the Illustrator panel sends over stdio, and
they are handled by the same :class:`~cameo_helper.rpc.Server`.

Unlike the Illustrator setup this puts a listener on the machine, so it is kept
narrow:

* bound to 127.0.0.1, and only while this program runs;
* every API request needs a secret made at startup, which reaches the page in
  the URL fragment, so it is never sent in a request line or logged;
* the Host header must name the loopback address, so a website cannot get in by
  pointing its own domain name at 127.0.0.1;
* no CORS headers are ever sent;
* only a fixed list of files is served.
"""

from __future__ import annotations

import argparse
import hmac
import json
import os
import queue
import re
import secrets
import sys
import threading
import time
import traceback
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Iterator

from . import driver, rpc, vectorcraft

#: The directory holding cep/, helper/ and vectorcraft/.
APP_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

#: A detailed design is a few megabytes of coordinates.
MAX_BODY = 64 * 1024 * 1024

#: Far more than the panel's settings need.
MAX_SETTINGS = 64 * 1024

#: What a page may ask of the helper. ``shutdown`` is deliberately absent.
RPC_METHODS = ("ping", "list_devices", "list_media", "get_status", "cut", "cancel")

#: Methods that open the cutter, which two callers must not do at once.
_DEVICE_METHODS = ("list_devices", "get_status", "cut")

#: index.html's scripts that only make sense inside Illustrator.
_HOST_SCRIPTS = re.compile(rb"<!-- host scripts -->.*?<!-- /host scripts -->", re.DOTALL)

_SECURITY_HEADERS = (
    ("Cache-Control", "no-store"),
    ("Content-Security-Policy",
     "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'"),
    ("Referrer-Policy", "no-referrer"),
    ("X-Content-Type-Options", "nosniff"),
)


def load_assets(root: str = APP_ROOT) -> "dict[str, tuple[str, bytes]]":
    """Everything the server will ever serve, by URL path."""

    def read(*parts: str) -> bytes:
        with open(os.path.join(root, *parts), "rb") as handle:
            return handle.read()

    page, replaced = _HOST_SCRIPTS.subn(
        b'<script src="js/host-web.js"></script>', read("cep", "index.html")
    )
    if replaced != 1:
        raise RuntimeError("cep/index.html has lost its host script markers.")

    script = "text/javascript; charset=utf-8"
    return {
        "/": ("text/html; charset=utf-8", page),
        "/css/style.css": ("text/css; charset=utf-8", read("cep", "css", "style.css")),
        "/js/main.js": (script, read("cep", "js", "main.js")),
        "/js/host-web.js": (script, read("vectorcraft", "host-web.js")),
    }


def default_settings_file() -> str:
    """Where the panel's remembered settings are kept."""
    home = os.path.expanduser("~")
    if sys.platform == "darwin":
        return os.path.join(home, "Library", "Application Support",
                            "Cameo for Illustrator", "settings.json")
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(home, ".config")
    return os.path.join(base, "cameo-illustrator", "settings.json")


class Settings:
    """The panel's settings, as one small JSON file. Losing it is harmless, so
    nothing about it is allowed to get in the way of a cut."""

    def __init__(self, path: str) -> None:
        self.path = path
        self._lock = threading.Lock()

    def load(self) -> "dict[str, Any]":
        try:
            with open(self.path, "rb") as handle:
                stored = json.loads(handle.read(MAX_SETTINGS))
        except (OSError, ValueError):
            return {}
        return stored if isinstance(stored, dict) else {}

    def save(self, settings: "dict[str, Any]") -> None:
        text = json.dumps(settings)
        if len(text) > MAX_SETTINGS:
            return
        partial = self.path + ".part"
        try:
            with self._lock:
                os.makedirs(os.path.dirname(self.path), exist_ok=True)
                with open(partial, "w", encoding="utf-8") as handle:
                    handle.write(text)
                os.replace(partial, self.path)
        except OSError as exc:
            print(f"Could not save the panel's settings: {exc}", file=sys.stderr)


class Bridge:
    """Feed requests to an :class:`rpc.Server` and hand each caller its replies."""

    def __init__(self) -> None:
        self._queues: "dict[int, queue.Queue]" = {}
        self._ids = threading.Lock()
        self._device = threading.Lock()
        self._next_id = 0
        # The server writes its replies to us as if we were its stdout.
        self.server = rpc.Server(stdin=sys.stdin, stdout=self)

    def write(self, line: str) -> None:
        message = json.loads(line)
        waiting = self._queues.get(message.get("id"))
        if waiting is not None:
            waiting.put(message)

    def flush(self) -> None:
        pass

    def call(self, method: str, params: "dict[str, Any]") -> "Iterator[dict]":
        """Yield each message the request produces, the last one carrying ``ok``."""
        if method not in RPC_METHODS:
            yield _failure(f"Unknown method: {method!r}", "protocol")
            return

        replies: "queue.Queue" = queue.Queue()
        with self._ids:
            self._next_id += 1
            request_id = self._next_id
        self._queues[request_id] = replies
        try:
            line = json.dumps({"id": request_id, "method": method, "params": params})
            if method in _DEVICE_METHODS:
                with self._device:
                    if self.server.busy:
                        yield _failure("A job is already running.", "busy")
                        return
                    self.server.handle_line(line)
            else:
                self.server.handle_line(line)

            while True:
                message = replies.get()
                yield message
                if "ok" in message:
                    return
        finally:
            # A page that goes away mid-cut does not stop the cut; its remaining
            # messages are simply dropped.
            del self._queues[request_id]


def _failure(message: str, kind: str) -> "dict[str, Any]":
    return {"ok": False, "error": {"message": message, "kind": kind}}


class Lifecycle:
    """Decide when nobody is using the server any more."""

    #: Long enough for a browser that slows a background tab's timers.
    IDLE_SECONDS = 15 * 60
    #: A tab silent this long is gone, even if its goodbye never arrived.
    PAGE_SECONDS = 3 * 60
    #: Long enough for a page reload to say hello again.
    CLOSED_SECONDS = 10

    def __init__(self, clock=time.monotonic) -> None:
        self._clock = clock
        self._pages: "dict[str, float]" = {}
        self._last_seen = clock()
        self._closed_at: "float | None" = None
        self._lock = threading.Lock()

    def seen(self, page: str) -> None:
        with self._lock:
            self._pages[page] = self._last_seen = self._clock()
            self._closed_at = None

    def closed(self, page: str) -> None:
        with self._lock:
            self._pages.pop(page, None)
            now = self._clock()
            for other, seen in list(self._pages.items()):
                if now - seen >= self.PAGE_SECONDS:
                    del self._pages[other]
            if not self._pages:
                self._closed_at = now

    def finished(self, busy: bool) -> "str | None":
        """Why the server should stop now, or None to keep going."""
        with self._lock:
            now = self._clock()
            if busy:
                self._last_seen = now
                return None
            if self._closed_at is not None and now - self._closed_at >= self.CLOSED_SECONDS:
                return "The panel was closed"
            if now - self._last_seen >= self.IDLE_SECONDS:
                return "Nothing has used the panel for a while"
            return None


class App:
    def __init__(self, token: str, settings_folder: "str | None" = None,
                 root: str = APP_ROOT, settings_file: "str | None" = None) -> None:
        self.token = token
        self.settings_folder = settings_folder
        self.settings = Settings(settings_file or default_settings_file())
        self.assets = load_assets(root)
        self.bridge = Bridge()
        self.lifecycle = Lifecycle()
        # Reading text moves VectorCraft's selection, so one reader at a time.
        self._reading = threading.Lock()

    def extract(self) -> "dict[str, Any]":
        try:
            with self._reading:
                return vectorcraft.read_document(self.settings_folder)
        except vectorcraft.VectorCraftError as exc:
            return {"ok": False, "error": str(exc)}
        except Exception as exc:  # unexpected: include a traceback on stderr
            traceback.print_exc(file=sys.stderr)
            return {"ok": False, "error": f"Could not read the artwork: {exc}"}


class Handler(BaseHTTPRequestHandler):
    server: "PanelServer"
    timeout = 60

    def log_message(self, format: str, *args: Any) -> None:
        pass

    def do_GET(self) -> None:
        if not self._local_host():
            return
        asset = self.server.app.assets.get(self.path)
        if asset is None:
            self._refuse(HTTPStatus.NOT_FOUND)
            return
        content_type, body = asset
        self._headers(HTTPStatus.OK, content_type, len(body))
        self.wfile.write(body)

    def do_POST(self) -> None:
        if not self._local_host():
            return
        app = self.server.app
        offered = self.headers.get("X-Cameo-Token", "")
        if not hmac.compare_digest(offered.encode("utf-8"), app.token.encode("utf-8")):
            self._refuse(HTTPStatus.FORBIDDEN)
            return

        try:
            length = int(self.headers.get("Content-Length", ""))
            if not 0 <= length <= MAX_BODY:
                raise ValueError(length)
            body = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(body, dict):
                raise ValueError("not an object")
        except ValueError:
            self._refuse(HTTPStatus.BAD_REQUEST)
            return

        page = str(body.get("page", ""))
        if self.path == "/api/bye":
            app.lifecycle.closed(page)
            self._reply({})
            return
        app.lifecycle.seen(page)

        if self.path == "/api/alive":
            self._reply({})
        elif self.path == "/api/settings":
            if isinstance(body.get("save"), dict):
                app.settings.save(body["save"])
                self._reply({})
            else:
                self._reply(app.settings.load())
        elif self.path == "/api/extract":
            self._reply(app.extract())
        elif self.path == "/api/rpc":
            params = body.get("params")
            self._stream(app.bridge.call(
                str(body.get("method")), params if isinstance(params, dict) else {}
            ))
        else:
            self._refuse(HTTPStatus.NOT_FOUND)

    def _local_host(self) -> bool:
        port = self.server.server_address[1]
        if self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}"):
            return True
        self._refuse(HTTPStatus.FORBIDDEN)
        return False

    def _headers(self, status: HTTPStatus, content_type: str,
                 length: "int | None" = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        if length is not None:
            self.send_header("Content-Length", str(length))
        for name, value in _SECURITY_HEADERS:
            self.send_header(name, value)
        self.end_headers()

    def _refuse(self, status: HTTPStatus) -> None:
        self._headers(status, "text/plain; charset=utf-8", 0)

    def _reply(self, payload: "dict[str, Any]") -> None:
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        self._headers(HTTPStatus.OK, "application/json", len(body))
        self.wfile.write(body)

    def _stream(self, messages: "Iterator[dict]") -> None:
        """One JSON object per line, sent as each arrives. The end of the
        response is the end of the connection (HTTP/1.0)."""
        self._headers(HTTPStatus.OK, "application/x-ndjson")
        try:
            for message in messages:
                self.wfile.write(json.dumps(message).encode("utf-8") + b"\n")
                self.wfile.flush()
        except OSError:
            pass  # the page went away
        finally:
            messages.close()


class PanelServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, app: App, port: int = 0) -> None:
        super().__init__(("127.0.0.1", port), Handler)
        self.app = app

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}/#t={self.app.token}"


def _watch(server: PanelServer) -> None:
    while True:
        time.sleep(1)
        reason = server.app.lifecycle.finished(server.app.bridge.server.busy)
        if reason:
            print(f"{reason}, so Cameo for VectorCraft has stopped.", flush=True)
            server.shutdown()
            return


def main(argv: "list[str] | None" = None) -> int:
    parser = argparse.ArgumentParser(
        prog="cameo_helper.web",
        description="Send the artwork open in VectorCraft to a Silhouette cutter.",
    )
    parser.add_argument("--port", type=int, default=0,
                        help="loopback port to serve on (default: any free one)")
    parser.add_argument("--no-browser", action="store_true",
                        help="print the panel's address without opening it")
    parser.add_argument("--settings-dir", metavar="DIR",
                        help="VectorCraft's settings folder, for a portable install "
                             "(the VectorCraftData folder next to the app)")
    parser.add_argument("--check", action="store_true",
                        help="check that everything needed is present, then exit")
    args = parser.parse_args(argv)

    app = App(secrets.token_urlsafe(24), args.settings_dir)

    if args.check:
        if not driver.available():
            print(f"driver unavailable: {driver.IMPORT_ERROR}", file=sys.stderr)
            return 1
        print("Cameo for VectorCraft: OK")
        return 0

    server = PanelServer(app, args.port)
    print(
        "Cameo for VectorCraft is running.\n\n"
        f"  {server.url}\n\n"
        "Keep this window open while you use the panel. Closing the panel's tab "
        "stops it.",
        flush=True,
    )
    threading.Thread(target=_watch, args=(server,), daemon=True).start()
    if not args.no_browser:
        webbrowser.open(server.url)

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        app.bridge.server.stop_job(timeout=15)
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())

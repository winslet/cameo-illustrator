"""A stand-in for VectorCraft's control channel: enough of it for the tests.

It speaks the real handshake, answers ``document.inspect`` from a canned tree and
records every command, so tests can check what was asked and in what order.
The shapes of the replies were taken from VectorCraft 0.27.0.
"""

import base64
import hashlib
import hmac
import json
import socketserver
import threading

TOKEN = "ab" * 32
SERVER_NONCE = "cd" * 32


def node(node_id, kind, *children, **extra):
    """A node of ``document.inspect``'s tree. Children are listed top first."""
    made = {"id": node_id, "kind": kind, "visible": True, "locked": False}
    if children:
        made["children"] = list(children)
    made.update(extra)
    return made


def path(node_id, kind="Path", **extra):
    return node(node_id, kind, anchors=4, **extra)


def text(node_id, x, y, width=72, height=36, **extra):
    return node(node_id, "Type", bounds={"x": x, "y": y, "width": width, "height": height},
                **extra)


class FakeVectorCraft:
    def __init__(self, folder, layers=None, selection=(), token=TOKEN):
        self.folder = folder
        self.layers = layers or []
        self.selection = list(selection)
        self.token = token          # what the server itself believes
        # Two artboards, 254mm x 127mm, the second 1000pt to the right.
        self.artboards = [
            {"name": "Artboard 1", "x": 0, "y": 0, "width": 720, "height": 360},
            {"name": "Artboard 2", "x": 1000, "y": 0, "width": 720, "height": 360},
        ]
        self.active_artboard = 0
        self.lines = {}             # id -> polylines in document points
        self.plots = {}             # id -> HP-GL for that text
        self.preview_extra = {}
        self.errors = {}            # method or command -> error message
        self.log = []               # (method or command, params)

        fake = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                nonce = None
                authenticated = False
                for line in self.rfile:
                    request = json.loads(line)
                    method, params = request["method"], request["params"]
                    if method == "auth.challenge":
                        nonce = params["clientNonce"]
                        result = {"serverNonce": SERVER_NONCE,
                                  "serverProof": fake.proof("server", nonce)}
                    elif method == "auth":
                        fake.log.append(("auth", params))
                        authenticated = params.get("proof") == fake.proof("client", nonce)
                        result = {"authenticated": authenticated}
                    elif not authenticated:
                        return
                    else:
                        if method == "engine.execute":
                            method, params = params["command"], params["params"]
                        fake.log.append((method, params))
                        if method in fake.errors:
                            self.send({"id": request["id"], "ok": False,
                                       "error": fake.errors[method]})
                            continue
                        result = fake.answer(method, params)
                    self.send({"id": request["id"], "ok": True, "result": result})

            def send(self, reply):
                self.wfile.write(json.dumps(reply).encode() + b"\n")

        self._server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self.port = self._server.server_address[1]

    def proof(self, side, client_nonce):
        message = "\n".join((f"photocraft-control-v1 {side}", client_nonce, SERVER_NONCE))
        return hmac.new(self.token.encode(), message.encode(), hashlib.sha256).hexdigest()

    def answer(self, method, params):
        if method == "document.inspect":
            return {"artboards": self.artboards, "layers": self.layers,
                    "selection": list(self.selection)}
        if method == "ui.inspect":
            return {"view": {"artboard": self.active_artboard}}
        if method == "select.set":
            self.selection = list(params["ids"])
        elif method == "select.none":
            self.selection = []
        elif method == "cut.preview":
            found = [line for i in params["ids"] for line in self.lines.get(i, [])]
            return dict({"paths": found, "warnings": []}, **self.preview_extra)
        elif method == "document.export":
            plot = self.plots.get(self.selection[0], "IN;PU;SP0;")
            return {"dataBase64": base64.b64encode(plot.encode()).decode()}
        return None

    def calls(self, name):
        return [params for method, params in self.log if method == name]

    def __enter__(self):
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        token_file = self.folder / "agent-control.token"
        token_file.write_text(TOKEN + "\n")
        (self.folder / "agent-connection.json").write_text(json.dumps({
            "version": 1, "pid": 1, "port": self.port,
            "tokenFile": str(token_file), "app": "VectorCraft 0.27.0",
        }))
        return self

    def __exit__(self, *exc_info):
        self._server.shutdown()
        self._server.server_close()

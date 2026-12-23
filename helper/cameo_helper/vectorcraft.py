"""Read cut geometry out of a running VectorCraft window.

VectorCraft has no extension panels. What it has is a way for local programs to
drive the open window: the person turns on "Let AI agents use this window", and
VectorCraft then publishes a loopback port and a token file in its settings
folder. This module is a client for that channel. :func:`read_document` returns
the same payload as the Illustrator extractor in ``cep/host/extract.jsx``, so
everything downstream of it is shared.

The artwork is never edited. Text is the one thing that needs more than reading:
the only way to get glyph outlines without changing the document is to export a
selection, so each text object is selected in turn and the person's own
selection is put back afterwards.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import socket
import sys
from typing import Any, Iterator

MM_PER_POINT = 25.4 / 72.0

#: Maximum distance between a curve and the straight moves that stand in for it.
#: The same value the Illustrator extractor uses.
FLATNESS_MM = 0.05

#: HP-GL's plotter unit is fixed at 0.025mm.
HPGL_UNITS_PER_MM = 40.0

_COORD_DECIMALS = 4

_SERVER_LABEL = "photocraft-control-v1 server"
_CLIENT_LABEL = "photocraft-control-v1 client"

ENABLE_HINT = (
    "In VectorCraft, open Edit › Preferences › AI Integrations and turn on "
    "\"Let AI agents use this window\" (the ArtCraft Launcher's AI agents switch, "
    "if you use the launcher), then try again."
)

#: Node kinds that only hold other nodes.
_CONTAINERS = ("Layer", "Group", "Clip Group", "Intertwine")

class VectorCraftError(RuntimeError):
    """Something the person can act on. The message is shown to them as is."""


class CommandError(VectorCraftError):
    """VectorCraft understood the request and refused it."""


# -- finding the running app --------------------------------------------------


def settings_dir(
    environ: "dict[str, str] | None" = None,
    platform: str | None = None,
    home: str | None = None,
) -> str:
    """Where VectorCraft keeps its settings, and so its connection file."""
    environ = os.environ if environ is None else environ
    platform = sys.platform if platform is None else platform

    override = environ.get("VECTORCRAFT_CONFIG_DIR")
    if override:
        return override

    home = home or os.path.expanduser("~")
    if platform == "darwin":
        return os.path.join(home, "Library", "Application Support", "VectorCraft")
    if platform.startswith("win"):
        roaming = environ.get("APPDATA") or os.path.join(home, "AppData", "Roaming")
        return os.path.join(roaming, "VectorCraft")
    base = environ.get("XDG_CONFIG_HOME") or os.path.join(home, ".config")
    return os.path.join(base, "vectorcraft")


def read_connection(folder: str) -> tuple[int, str]:
    """The port and token the open VectorCraft window published in ``folder``."""
    path = os.path.join(folder, "agent-connection.json")
    not_accepting = VectorCraftError(
        "VectorCraft is not running, or is not accepting connections. " + ENABLE_HINT
    )

    try:
        with open(path, "rb") as handle:
            info = json.loads(handle.read(65536))
    except FileNotFoundError:
        raise not_accepting from None
    except (OSError, ValueError) as exc:
        raise VectorCraftError(f"Could not read {path}: {exc}") from None

    if not isinstance(info, dict) or info.get("version") != 1:
        raise VectorCraftError(
            "This VectorCraft publishes a connection file this release does not "
            "understand. Check for a newer Cameo for Illustrator."
        )

    port = info.get("port")
    token_file = info.get("tokenFile")
    if type(port) is not int or not 0 < port < 65536 or not isinstance(token_file, str):
        raise VectorCraftError(f"{path} is damaged. Restart VectorCraft and try again.")

    try:
        with open(token_file, "rb") as handle:
            token = handle.read(256).decode("ascii", "replace").strip().lower()
    except OSError:
        raise not_accepting from None

    if len(token) != 64 or any(c not in "0123456789abcdef" for c in token):
        raise VectorCraftError(
            "VectorCraft's access token is damaged. Restart VectorCraft and try again."
        )
    return port, token


def _proof(token: str, label: str, client_nonce: str, server_nonce: str) -> str:
    message = "\n".join((label, client_nonce, server_nonce))
    return hmac.new(token.encode("ascii"), message.encode("utf-8"), hashlib.sha256).hexdigest()


class Session:
    """One authenticated connection: a JSON request per line, a reply per line."""

    def __init__(self, port: int, token: str, timeout: float = 30.0):
        try:
            self._sock = socket.create_connection(("127.0.0.1", port), timeout=timeout)
        except OSError:
            raise VectorCraftError(
                "VectorCraft is not running, or stopped accepting connections. "
                + ENABLE_HINT
            ) from None
        self._file = self._sock.makefile("rwb")
        self._next_id = 0
        try:
            self._authenticate(token)
        except BaseException:
            self.close()
            raise

    def __enter__(self) -> "Session":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        for closable in (self._file, self._sock):
            try:
                closable.close()
            except OSError:
                pass

    def _authenticate(self, token: str) -> None:
        # Challenge and response, so the token itself never crosses the socket:
        # after VectorCraft quits, another program can be listening on its old port.
        client_nonce = secrets.token_hex(32)
        challenge = self.call("auth.challenge", {"clientNonce": client_nonce}) or {}
        server_nonce = str(challenge.get("serverNonce", "")).lower()
        expected = _proof(token, _SERVER_LABEL, client_nonce, server_nonce)
        offered = str(challenge.get("serverProof", ""))
        if not hmac.compare_digest(offered.encode("utf-8"), expected.encode("ascii")):
            raise VectorCraftError(
                "The program on VectorCraft's port could not prove it is VectorCraft, "
                "so nothing was sent to it. Restart VectorCraft and try again."
            )
        self.call("auth", {"proof": _proof(token, _CLIENT_LABEL, client_nonce, server_nonce)})

    def call(self, method: str, params: "dict[str, Any] | None" = None) -> Any:
        self._next_id += 1
        request = {"id": self._next_id, "method": method, "params": params or {}}
        try:
            self._file.write(json.dumps(request).encode("utf-8") + b"\n")
            self._file.flush()
            line = self._file.readline()
        except socket.timeout:
            raise VectorCraftError(
                "VectorCraft did not answer. Bring its window to the front, close "
                "any open dialog, and try again."
            ) from None
        except OSError as exc:
            raise VectorCraftError(f"Lost the connection to VectorCraft: {exc}") from None

        if not line:
            raise VectorCraftError("VectorCraft closed the connection. " + ENABLE_HINT)
        try:
            reply = json.loads(line)
            ok = reply["ok"]
        except (ValueError, KeyError, TypeError):
            raise VectorCraftError("VectorCraft sent an unreadable reply.") from None

        if not ok:
            raise CommandError(f"VectorCraft: {reply.get('error') or 'unknown error'}")
        return reply.get("result")

    def execute(self, command: str, params: "dict[str, Any] | None" = None) -> Any:
        return self.call("engine.execute", {"command": command, "params": params or {}})


# -- reading the document -----------------------------------------------------


def _descendants(nodes: "list[dict]", ancestors: tuple = ()) -> Iterator[tuple]:
    """Every node with the chain of nodes above it."""
    stack = [(node, ancestors) for node in reversed(nodes)]
    while stack:
        node, above = stack.pop()
        yield node, above
        children = node.get("children") or []
        stack.extend((child, above + (node,)) for child in reversed(children))


def _hidden_or_locked(node: dict) -> bool:
    return node.get("visible") is False or node.get("locked") is True


def _is_clipping(node: dict) -> bool:
    return node.get("kind") == "Clip Group" or node.get("clip") is True


class _Walk:
    """Sort a document's nodes into what to cut and what to say about the rest."""

    def __init__(self, layers: "list[dict]"):
        self.path_ids: list = []
        self.texts: list = []
        self.warnings: list = []
        self._by_kind: dict = {}
        self._seen: set = set()
        # Children are listed top of the stack first, and a clipping set's mask
        # is its bottom-most entry in that list.
        self._masks = {
            node["children"][-1]["id"]
            for node, _ in _descendants(layers)
            if _is_clipping(node) and node.get("children")
        }

    def warn(self, kind: str, message: str) -> None:
        entry = self._by_kind.get(kind)
        if entry:
            entry["count"] += 1
            return
        entry = {"type": kind, "message": message, "count": 1}
        self._by_kind[kind] = entry
        self.warnings.append(entry)

    def visit(self, root: dict, clipped: bool = False) -> None:
        """Sort ``root`` and everything in it. ``clipped``: a mask applies above it."""
        stack = [(root, clipped)]
        while stack:
            node, clipped = stack.pop()
            if node["id"] in self._seen:
                continue
            self._seen.add(node["id"])
            if _hidden_or_locked(node):
                continue

            kind = node.get("kind")
            if kind == "Guide":
                continue
            if node["id"] in self._masks:
                self.warn("clipping_path",
                          "Clipping paths were ignored. Cut geometry is not clipped to masks.")
            elif kind in _CONTAINERS:
                if _is_clipping(node):
                    self.warn("clipped_group",
                              "Clipping masks were ignored; all art inside the group was cut.")
                inside = clipped or _is_clipping(node)
                stack.extend((child, inside) for child in reversed(node.get("children") or []))
            elif kind == "Compound Path" or "anchors" in node:
                self.path_ids.append(node["id"])
            elif kind == "Type":
                if clipped:
                    # VectorCraft applies masks when it plots text, though not
                    # when it plans the cut of a shape.
                    self.warn("text_clipped",
                              "Text inside a clipping mask is trimmed to the mask. "
                              "Release the mask to cut all of it.")
                self.texts.append(node)
            elif kind == "Image":
                self.warn("raster",
                          "Placed and raster images cannot be cut and were skipped. "
                          "Trace them to vector paths first.")
            elif kind == "Symbol":
                self.warn("symbol",
                          "Symbols were skipped. Expand them (Object > Expand) to cut them.")
            elif kind == "Mesh":
                self.warn("unsupported", "Mesh objects cannot be cut and were skipped.")
            else:
                self.warn("plugin_item",
                          "Blends, envelopes, compound shapes and similar live objects "
                          "were skipped. Expand them (Object > Expand) to cut them.")


def parse_hpgl(text: str, height_mm: float) -> list:
    """Turn VectorCraft's HP-GL plot of one artboard into polylines in mm.

    The plot's origin is the artboard's bottom-left corner with y upward; the
    result uses its top-left corner with y downward. Only the four instructions
    VectorCraft writes are understood. Anything else is an error rather than a
    guess, because a misread instruction is a wrong cut.
    """
    paths: list = []
    current: list = []
    position = None

    def finish() -> None:
        if len(current) >= 2:
            paths.append(list(current))
        del current[:]

    for instruction in text.split(";"):
        instruction = instruction.strip()
        if not instruction:
            continue
        name, args = instruction[:2].upper(), instruction[2:].strip()
        if name in ("IN", "SP"):
            finish()
            continue
        try:
            if name not in ("PU", "PD"):
                raise ValueError(name)
            numbers = [float(v) for v in args.split(",")] if args else []
            if len(numbers) % 2:
                raise ValueError(args)
        except ValueError:
            raise VectorCraftError(
                f"VectorCraft's plot of the text held something unexpected "
                f"({instruction[:30]!r}), so it was not used."
            ) from None

        points = [
            [round(x / HPGL_UNITS_PER_MM, _COORD_DECIMALS),
             round(height_mm - y / HPGL_UNITS_PER_MM, _COORD_DECIMALS)]
            for x, y in zip(numbers[::2], numbers[1::2])
        ]
        if name == "PU":
            finish()
        elif points:
            if not current:
                current.append(position or points[0])
            current.extend(points)
        if points:
            position = points[-1]

    finish()
    return paths


def _on_artboard(paths: list, width_mm: float, height_mm: float) -> list:
    """The polylines that touch the artboard. Mirrors ``onArtboard`` in extract.jsx."""
    slack = 0.01
    kept = []
    for path in paths:
        xs = [p[0] for p in path]
        ys = [p[1] for p in path]
        if (max(xs) >= -slack and min(xs) <= width_mm + slack
                and max(ys) >= -slack and min(ys) <= height_mm + slack):
            kept.append(path)
    return kept


def _text_paths(
    session: Session,
    walk: _Walk,
    artboard: dict,
    index: int,
    selection: list,
    used_selection: bool,
) -> list:
    """Glyph outlines of the walked text objects, leaving the selection as found."""
    left, top = artboard["x"], artboard["y"]
    right, bottom = left + artboard["width"], top + artboard["height"]
    height_mm = artboard["height"] * MM_PER_POINT

    on_board = []
    for node in walk.texts:
        box = node.get("bounds") or {}
        x0, y0 = box.get("x", left), box.get("y", top)
        x1, y1 = x0 + box.get("width", 0), y0 + box.get("height", 0)
        if x1 < left or x0 > right or y1 < top or y0 > bottom:
            if used_selection:
                walk.warn("text_off_artboard",
                          "Text outside the artboard was skipped. Move it onto the "
                          "artboard to cut it.")
            else:
                walk.warn("off_artboard",
                          "Paths outside the artboard were left out. Select them to cut them.")
            continue
        if x0 < left or x1 > right or y0 < top or y1 > bottom:
            walk.warn("text_trimmed",
                      "Text that runs past the edge of the artboard may be trimmed there.")
        on_board.append(node)

    if not on_board:
        return []

    paths: list = []
    try:
        for node in on_board:
            session.execute("select.set", {"ids": [node["id"]]})
            plot = session.execute("document.export", {
                "format": "hpgl",
                "hpglVersion": "hpgl",
                "origin": "bottomLeft",
                "artboard": index,
                "selectedOnly": True,
                # This export takes its tolerance in points.
                "curveTolerance": FLATNESS_MM / MM_PER_POINT,
            })
            text = base64.b64decode(plot["dataBase64"]).decode("ascii", "replace")
            outlines = parse_hpgl(text, height_mm)
            if not outlines:
                walk.warn("text_empty",
                          "Some text gave nothing to cut and was skipped. Give it a "
                          "fill or a stroke, and check its opacity and any clipping mask.")
            paths.extend(outlines)
    finally:
        _restore_selection(session, selection)
    return paths


def _restore_selection(session: Session, selection: list) -> None:
    # Best effort: failing to reselect must not hide the error that got us here,
    # nor throw away geometry that was read successfully.
    try:
        if selection:
            session.execute("select.set", {"ids": selection})
        else:
            session.execute("select.none")
    except VectorCraftError:
        pass


def _shape_paths(session: Session, walk: _Walk, artboard: dict) -> list:
    """Flattened outlines of the walked paths, from VectorCraft's own cut planner."""
    if not walk.path_ids:
        return []

    try:
        preview = session.execute(
            "cut.preview", {"ids": walk.path_ids, "tolerance": FLATNESS_MM}
        )
    except CommandError as exc:
        if "unknown command" in str(exc):
            raise VectorCraftError(
                "Cameo for Illustrator needs VectorCraft 0.26 or newer. Update "
                "VectorCraft and try again."
            ) from None
        if "nothing to cut" in str(exc):
            return []
        raise

    if preview.get("registration"):
        walk.warn("registration",
                  "This document has registration marks for print and cut, which this "
                  "panel does not search for. Use File > Cut in VectorCraft instead.")
    for message in preview.get("warnings") or []:
        # Masks are excluded above and already reported; VectorCraft's wording
        # says the mask is cut too, which is not true of the ids we sent.
        if not str(message).startswith("clipping masks"):
            text = str(message)
            walk.warn("vectorcraft:" + text, text[:1].upper() + text[1:] + ".")

    left, top = artboard["x"], artboard["y"]
    return [
        [[round((x - left) * MM_PER_POINT, _COORD_DECIMALS),
          round((y - top) * MM_PER_POINT, _COORD_DECIMALS)] for x, y in line]
        for line in preview.get("paths") or []
        if len(line) >= 2
    ]


def extract(session: Session) -> "dict[str, Any]":
    """The open document's cut geometry, in the Illustrator extractor's shape."""
    try:
        document = session.call("document.inspect")
    except CommandError as exc:
        if "no document open" in str(exc):
            raise VectorCraftError("No document is open in VectorCraft.") from None
        raise

    artboards = document.get("artboards") or []
    if not artboards:
        raise VectorCraftError("The open document has no artboard.")
    view = (session.call("ui.inspect") or {}).get("view") or {}
    index = view.get("artboard")
    if type(index) is not int or not 0 <= index < len(artboards):
        index = 0
    artboard = artboards[index]
    width_mm = artboard["width"] * MM_PER_POINT
    height_mm = artboard["height"] * MM_PER_POINT

    layers = document.get("layers") or []
    selection = list(document.get("selection") or [])
    walk = _Walk(layers)

    if selection:
        found = {node["id"]: (node, above) for node, above in _descendants(layers)}
        for node_id in selection:
            if node_id not in found:
                continue
            node, above = found[node_id]
            if not any(_hidden_or_locked(a) for a in above):
                walk.visit(node, any(_is_clipping(a) for a in above))
    else:
        for layer in layers:
            walk.visit(layer)

    text = _text_paths(session, walk, artboard, index, selection, bool(selection))
    paths = text + _shape_paths(session, walk, artboard)

    # A selection is explicit, so only the "whole artboard" case is filtered.
    if not selection:
        kept = _on_artboard(paths, width_mm, height_mm)
        for _ in range(len(paths) - len(kept)):
            walk.warn("off_artboard",
                      "Paths outside the artboard were left out. Select them to cut them.")
        paths = kept

    return {
        "ok": True,
        "units": "mm",
        "source": "selection" if selection else "document",
        "artboard": {
            "name": artboard.get("name", ""),
            "width_mm": width_mm,
            "height_mm": height_mm,
        },
        "stats": {
            "paths": len(paths),
            "points": sum(len(p) for p in paths),
            "flatness_mm": FLATNESS_MM,
        },
        "warnings": walk.warnings,
        "paths": paths,
    }


def read_document(folder: str | None = None) -> "dict[str, Any]":
    """Connect to the running VectorCraft and extract its open document."""
    port, token = read_connection(folder or settings_dir())
    with Session(port, token) as session:
        return extract(session)

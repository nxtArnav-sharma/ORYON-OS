"""Follow actual Wayland windows without polling, preview capture or a daemon.

Use a separate nonblocking connection for the small v1 subset of wl_registry,
wl_seat and wlr-foreign-toplevel-management required by the dock. If unavailable
the normal application launch paths remain usable.
"""

import os
import socket
import struct
import sys
from pathlib import Path

_APPS = {
    "org.oryonos.servermanager": "block",
    "foot": "terminal",
    "footclient": "terminal",
    "pcmanfm-qt": "folder",
    "org.lxqt.pcmanfm-qt": "folder",
    "org.kde.falkon": "compass",
    "falkon": "compass",
    "firefox": "compass",
    "firefox-esr": "compass",
    "org.mozilla.firefox": "compass",
}
_SEAT = "wl_seat"
_MANAGER = "zwlr_foreign_toplevel_manager_v1"
_DISPLAY, _REGISTRY = 1, 2


def _word(value):
    return struct.pack("=I", value)


def _text(data):
    size = struct.unpack_from("=I", data)[0]
    if size < 1 or size + 4 > len(data) or data[size + 3] != 0:
        raise ValueError("Invalid Wayland string")
    return data[4 : size + 3].decode("utf-8", "replace")


def _message(target, opcode, body=b""):
    return struct.pack("=II", target, ((len(body) + 8) << 16) | opcode) + body


class Tracker:
    def __init__(self, desktop):
        self.desktop = desktop
        self._socket = self._reader = None
        self._buffer = bytearray()
        self._globals = {}
        self._pending = {}
        self._windows = {}
        self._lit = set()
        display = os.environ.get("WAYLAND_DISPLAY")
        if not (
            sys.platform.startswith("linux") and os.getenv("ORYON_SHELL") and display
        ):
            return
        if not Path(display).is_absolute():
            runtime = os.environ.get("XDG_RUNTIME_DIR")
            if not runtime or "/" in display:
                return
            display = str(Path(runtime) / display)

        from PySide6.QtCore import QSocketNotifier

        try:
            self._socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self._socket.setblocking(False)
            self._socket.connect(display)
            self._socket.sendall(_message(_DISPLAY, 1, _word(_REGISTRY)))
            self._reader = QSocketNotifier(
                self._socket.fileno(), QSocketNotifier.Type.Read, desktop
            )
            self._reader.activated.connect(self._read)
            desktop.destroyed.connect(self.close)
        except OSError:
            self.close()

    def close(self):
        if self._reader is not None:
            self._reader.setEnabled(False)
            self._reader = None
        if self._socket is not None:
            self._socket.close()
            self._socket = None
        self._windows.clear()
        self._pending.clear()

    def items(self):
        """Snapshot of supported external windows, most recently focused first."""
        return [(handle, *value) for handle, value in reversed(self._windows.items())]

    def focus(self, key):
        for handle, app, _ in self.items():
            if app == key:
                return self.activate(handle)
        return False

    def activate(self, handle):
        if handle not in self._windows or _SEAT not in self._globals:
            return False
        try:
            # unset_minimized then activate on the local seat
            self._socket.sendall(
                _message(handle, 3)
                + _message(handle, 4, _word(self._globals[_SEAT][1]))
            )
            return True
        except OSError:
            self.close()
            self._refresh()
            return False

    def _refresh(self):
        lit = {app for app, _ in self._windows.values()}
        for key in lit ^ self._lit:
            tile = self.desktop.tiles.get(key)
            if tile is not None:
                tile.setProperty("active", key in lit)
                tile.update()
        self._lit = lit

    def _read(self, *_):
        if self._socket is None:
            return
        try:
            data = self._socket.recv(32768)
            if not data:
                raise EOFError
            self._buffer.extend(data)
            while len(self._buffer) >= 8:
                target, header = struct.unpack_from("=II", self._buffer)
                size = header >> 16
                if size < 8 or size % 4:
                    raise ValueError("Invalid Wayland message size")
                if len(self._buffer) < size:
                    break
                payload = self._buffer[8:size]
                del self._buffer[:size]
                self._event(target, header & 65535, payload)
        except (OSError, ValueError, EOFError, struct.error):
            self.close()
        self._refresh()

    def _bind(self, name, interface):
        if interface not in (_MANAGER, _SEAT) or interface in self._globals:
            return
        local = 3 + len(self._globals)
        self._globals[interface] = name, local
        encoded = interface.encode() + b"\0"
        body = (
            _word(name)
            + _word(len(encoded))
            + encoded
            + bytes(-len(encoded) % 4)
            + _word(1)
            + _word(local)
        )
        self._socket.sendall(_message(_REGISTRY, 0, body))

    def _event(self, target, opcode, data):
        if target == _DISPLAY and opcode == 0:
            raise EOFError
        if target == _REGISTRY:
            name = struct.unpack_from("=I", data)[0]
            if opcode == 0:
                self._bind(name, _text(data[4:]))
            elif any(bound == name for bound, _ in self._globals.values()):
                raise EOFError
        elif target == self._globals.get(_MANAGER, (0, 0))[1]:
            if opcode != 0:
                raise EOFError
            handle = struct.unpack_from("=I", data)[0]
            self._pending[handle] = {"title": "", "app": None}
        elif target in self._pending:
            info = self._pending[target]
            if opcode == 0:  # title
                info["title"] = " ".join(_text(data).split())[:160]
            elif opcode == 1:  # app_id
                info["app"] = _APPS.get(_text(data).casefold().removesuffix(".desktop"))
            elif opcode == 4:  # wl_array of states, activated = 2
                info["active"] = any(
                    n == 2 for (n,) in struct.iter_unpack("=I", data[4:])
                )
            elif opcode == 5:  # done commits a batch of changes
                if info["app"]:
                    if info.pop("active", False):
                        self._windows.pop(target, None)
                    self._windows[target] = info["app"], info["title"]
                else:
                    self._windows.pop(target, None)
            elif opcode == 6:  # closed
                del self._pending[target]
                self._windows.pop(target, None)
                self._socket.sendall(_message(target, 7))  # destroy


def present(window):
    """Wayland has no xdg_toplevel unminimize. Remap parked surfaces."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QGuiApplication

    if window.isMinimized():
        state = window.windowState() & ~Qt.WindowMinimized
        if QGuiApplication.platformName().startswith("wayland"):
            window.hide()
        window.setWindowState(state)
    window.show()
    window.raise_()
    window.activateWindow()

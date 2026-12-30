"""One transient local index per open Qt search surface."""

import json

from PySide6.QtCore import QProcess

from . import native


class Index:
    def __init__(self, parent, rows):
        self.parent = parent
        self.rows = [(title.casefold(), terms.casefold()) for title, terms in rows]
        self.process = None
        self.engine = native.executable()

    def close(self):
        proc, self.process = self.process, None
        if proc:
            proc.kill()
            proc.waitForFinished(100)
            proc.deleteLater()

    def _native(self, query):
        if not self.process:
            proc = self.process = QProcess(self.parent)
            proc.setStandardErrorFile(QProcess.nullDevice())
            proc.start(str(self.engine), ["desktop", "search"])
            proc.write(json.dumps(self.rows).encode() + b"\n")
        proc = self.process
        proc.write(json.dumps(query).encode() + b"\n")
        if not proc.canReadLine() and not proc.waitForReadyRead(35):
            return None
        while not proc.canReadLine():
            if proc.bytesAvailable() > 1024**2 or not proc.waitForReadyRead(10):
                return None
        try:
            ids = json.loads(bytes(proc.readLine()))
        except (ValueError, RecursionError):
            return None
        if (
            isinstance(ids, list)
            and len(ids) <= len(self.rows)
            and all(type(i) is int and 0 <= i < len(self.rows) for i in ids)
        ):
            return ids
        return None

    def matches(self, text):
        query = text.strip().casefold()
        if not query:
            return list(range(len(self.rows)))
        if self.engine:
            ids = self._native(query)
            if ids is not None:
                return ids
            self.close()
            self.engine = None
        # Compatible with the original P3 live image and disabled native engine.
        words = query.split()
        scores = []
        for i, (title, aliases) in enumerate(self.rows):
            if all(w in title or w in aliases for w in words):
                score = (
                    0
                    if title == query
                    else 1
                    if title.startswith(query)
                    else 2
                    if all(w in title for w in words)
                    else 3
                )
                scores.append((score, i))
        return [i for _, i in sorted(scores)]

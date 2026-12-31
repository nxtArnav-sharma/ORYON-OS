"""A small, lazy UTF-8 editor shared by the dock and Files."""

import hashlib
import os
import re
import tempfile
import uuid
from pathlib import Path

from PySide6.QtCore import QIODevice, QSaveFile, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QFontDatabase,
    QSyntaxHighlighter,
    QTextCursor,
    QTextDocument,
)
from PySide6.QtWidgets import (
    QFileDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QTabWidget,
    QToolBar,
)

from . import core
from .visual import app_icon

LIMIT = 4 * 1024 * 1024
TEXT = {
    ".txt",
    ".log",
    ".json",
    ".toml",
    ".ini",
    ".cfg",
    ".conf",
    ".properties",
    ".yaml",
    ".yml",
    ".md",
    ".csv",
    ".xml",
    ".rs",
    ".html",
    ".css",
    ".js",
    ".env",
}


def open_editor(desktop, path=None):
    win = getattr(desktop, "notepad", None)
    if win is None:
        win = desktop.notepad = Editor()
    if path or not win.tabs.count():
        win.load(path)
    if win.tabs.count():
        from .windows import present

        present(win)
    return win


class Colors(QSyntaxHighlighter):
    def highlightBlock(self, text):
        if len(text) > 8192:
            return
        offset = start = 0
        for m in re.finditer(
            r'^\s*[#;].*|"(?:[^"\\]|\\.)*"|^[^=:]+(?=[=:])|\b(?:true|false|null|\d+)\b',
            text,
        ):
            offset += len(text[start : m.start()].encode("utf-16-le")) // 2
            start = m.start()
            self.setFormat(
                offset,
                len(m[0].encode("utf-16-le")) // 2,
                QColor("#219a88" if m[0].startswith('"') else "#558bde"),
            )


def content(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > LIMIT:
        raise ValueError("Choose a regular text file under 4 MiB.")
    with path.open("rb") as f:
        raw = f.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError("File exceeds 4 MiB.")
    if b"\0" in raw:
        raise ValueError("Binary file.")
    return raw, hashlib.sha256(raw).digest()


def encoded(edit):
    # Qt's toPlainText normalizes non-breaking spaces to regular spaces.
    text = edit.document().toRawText().replace("\u2029", "\n")
    return (text.replace("\n", "\r\n") if edit.crlf else text).encode(
        "utf-8-sig" if edit.bom else "utf-8"
    )


class Editor(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Notepad")
        self.setWindowIcon(app_icon("notepad"))
        self.resize(820, 540)
        self.tabs = QTabWidget()
        self.tabs.setTabsClosable(True)
        self.tabs.tabCloseRequested.connect(self.discard)
        self.setCentralWidget(self.tabs)
        bar = QToolBar()
        bar.setMovable(False)
        self.addToolBar(bar)
        for title, key, fn in [
            ("New", "Ctrl+N", lambda: self.load()),
            ("Open…", "Ctrl+O", self.browse),
            ("Save", "Ctrl+S", lambda: self.save()),
            ("Save as…", "Ctrl+Shift+S", lambda: self.save(True)),
            ("Find", "Ctrl+F", self.findbar),
            ("Close tab", "Ctrl+W", lambda: self.discard(self.tabs.currentIndex())),
        ]:
            bar.addAction(title, fn).setShortcut(key)
        self.search = QToolBar()
        self.search.setMovable(False)
        self.query = QLineEdit()
        self.query.setPlaceholderText("Find")
        self.replace = QLineEdit()
        self.replace.setPlaceholderText("Replace with")
        self.search.addWidget(self.query)
        self.search.addWidget(self.replace)
        self.query.returnPressed.connect(self.next_match)
        self.search.addAction("Next", self.next_match)
        self.search.addAction("Replace", self.sub)
        self.search.addAction("Done", self.search.hide)
        self.addToolBar(Qt.BottomToolBarArea, self.search)
        self.search.hide()
        self.pos = QLabel()
        self.statusBar().addPermanentWidget(self.pos)
        self.tabs.currentChanged.connect(self.status)
        self.drafts = core.HOME / "notepad-drafts"
        self.recover()

    def has_unsaved(self):
        return any(
            self.tabs.widget(i).document().isModified()
            for i in range(self.tabs.count())
        )

    def recover(self):
        # A recovered buffer is an untitled copy. Never overwrite a changed
        # original or trust a file path supplied by an on-disk draft.
        if self.drafts.is_symlink():
            return
        for draft in self.drafts.glob("*.draft"):
            try:
                raw, _ = content(draft)
                self.load(draft=draft, recovered=raw)
            except (ValueError, OSError):
                self.statusBar().showMessage("Could not recover a draft", 5000)

    def queue_draft(self, e):
        if not e.document().isModified():
            self.clear_draft(e)
        elif not e.timer.isActive():
            e.timer.start()

    def store_draft(self, e):
        if not e.document().isModified():
            return
        try:
            raw = encoded(e)
            if len(raw) > LIMIT or b"\0" in raw:
                raise ValueError("Draft exceeds the text file limit.")
            self.drafts.mkdir(mode=0o700, parents=True, exist_ok=True)
            if self.drafts.is_symlink():
                raise ValueError("Invalid draft directory.")
            temp = None
            try:
                with tempfile.NamedTemporaryFile(dir=self.drafts, delete=False) as f:
                    temp = Path(f.name)
                    f.write(raw)
                os.replace(temp, e.draft)
            finally:
                if temp:
                    temp.unlink(missing_ok=True)
        except (OSError, ValueError):
            self.statusBar().showMessage(
                "Automatic recovery unavailable. Save your edits.", 5000
            )

    def clear_draft(self, e):
        e.timer.stop()
        try:
            if not self.drafts.is_symlink():
                e.draft.unlink(missing_ok=True)
        except OSError:
            self.statusBar().showMessage("Could not remove a recovery draft.", 5000)

    def status(self, *_):
        edit = self.tabs.currentWidget()
        if edit:
            cur = edit.textCursor()
            self.statusBar().showMessage(str(edit.path or "Untitled"))
            self.pos.setText(
                f"Ln {cur.blockNumber() + 1}   Col {cur.columnNumber() + 1}    UTF-8"
            )

    def findbar(self):
        self.search.show()
        self.query.setFocus()
        self.query.selectAll()

    def next_match(self):
        e = self.tabs.currentWidget()
        if not self.query.text() or not e:
            return
        if not e.find(self.query.text(), QTextDocument.FindCaseSensitively):
            e.moveCursor(QTextCursor.Start)
            if not e.find(self.query.text(), QTextDocument.FindCaseSensitively):
                self.statusBar().showMessage("No matches", 2500)

    def sub(self):
        e = self.tabs.currentWidget()
        if not e:
            return
        cur = e.textCursor()
        if self.query.text() and cur.selectedText() == self.query.text():
            cur.insertText(self.replace.text())
        self.next_match()

    def browse(self):
        name = QFileDialog.getOpenFileName(self, "Open text file")[0]
        if name:
            self.load(Path(name))

    def title(self, e):
        i = self.tabs.indexOf(e)
        if i >= 0:
            self.tabs.setTabText(
                i,
                ("• " if e.document().isModified() else "")
                + (
                    e.path.name
                    if e.path
                    else "Recovered"
                    if e.recovered
                    else "Untitled"
                ),
            )

    def load(self, path=None, *, draft=None, recovered=b""):
        if path:
            path = Path(path).absolute()
            for i in range(self.tabs.count()):
                if self.tabs.widget(i).path == path:
                    self.tabs.setCurrentIndex(i)
                    return
        try:
            raw, stamp = content(path) if path else (recovered, None)
            text = raw.decode("utf-8-sig")
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Open", str(exc))
            return
        e = QPlainTextEdit()
        e.path, e.stamp = path, stamp
        e.recovered = draft is not None
        e.draft = draft or self.drafts / (uuid.uuid4().hex + ".draft")
        e.timer = QTimer(e)
        e.timer.setSingleShot(True)
        e.timer.setInterval(800)
        e.timer.timeout.connect(lambda: self.store_draft(e))
        e.setAccessibleName("Text editor")
        e.crlf = b"\r\n" in raw
        e.bom = raw.startswith(b"\xef\xbb\xbf")
        e.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))
        e.setPlainText(text)
        e.document().setModified(e.recovered)
        if (
            path
            and path.suffix.lower()
            in (".json", ".toml", ".ini", ".properties", ".yaml", ".conf")
            and len(raw) < 262144
        ):
            e.colors = Colors(e.document())
        self.tabs.addTab(e, "")
        e.modificationChanged.connect(lambda *_: self.title(e))
        e.textChanged.connect(lambda: self.queue_draft(e))
        e.cursorPositionChanged.connect(self.status)
        self.tabs.setCurrentWidget(e)
        self.title(e)
        e.setFocus()

    def save(self, choose=False):
        e = self.tabs.currentWidget()
        if not e:
            return False
        path = e.path
        if choose or not path:
            f = QFileDialog.getSaveFileName(
                self, "Save text", str(path or Path.home() / "Untitled.txt")
            )[0]
            if not f:
                return False
            path = Path(f).absolute()
        try:
            if path.is_symlink():
                raise ValueError("Choose the original file.")
            if path.resolve().is_relative_to(self.drafts.resolve()):
                raise ValueError("Choose a location outside recovery storage.")
            if any(
                self.tabs.widget(i) != e
                and (p := self.tabs.widget(i).path)
                and p.resolve() == path.resolve()
                for i in range(self.tabs.count())
            ):
                raise ValueError("Already open in another tab.")
            if (
                e.path
                and path.resolve() == e.path.resolve()
                and (not path.exists() or content(path)[1] != e.stamp)
            ):
                raise ValueError(
                    "File changed outside Notepad. Save a copy with Save as."
                )
            raw = encoded(e)
            if len(raw) > LIMIT:
                raise ValueError("File exceeds 4 MiB.")
            if b"\0" in raw:
                raise ValueError("Only text files are supported.")
            f = QSaveFile(str(path))
            if (
                not f.open(QIODevice.WriteOnly)
                or f.write(raw) != len(raw)
                or not f.commit()
            ):
                raise OSError(f.errorString())
            e.path, e.stamp = path, hashlib.sha256(raw).digest()
            e.recovered = False
            self.clear_draft(e)
            e.document().setModified(False)
            self.title(e)
            self.status()
            return True
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Save", str(exc))
            return False

    def discard(self, i):
        if i < 0 or i >= self.tabs.count():
            return False
        e = self.tabs.widget(i)
        if e.document().isModified():
            self.tabs.setCurrentIndex(i)
            result = QMessageBox.question(
                self,
                "Notepad",
                "Save your changes?",
                QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel,
                QMessageBox.Save,
            )
            if result not in (QMessageBox.Save, QMessageBox.Discard) or (
                result == QMessageBox.Save and not self.save()
            ):
                return False
        self.clear_draft(e)
        self.tabs.removeTab(i)
        e.deleteLater()
        if not self.tabs.count():
            self.hide()
        return True

    def closeEvent(self, event):
        while self.tabs.count():
            if not self.discard(self.tabs.currentIndex()):
                event.ignore()
                return
        event.accept()

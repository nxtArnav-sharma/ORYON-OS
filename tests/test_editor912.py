"""Exercise Notepad without opening real user documents or touching desktop state."""

import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from oryon import core


@unittest.skipUnless(importlib.util.find_spec("PySide6"), "Qt 6 unavailable")
class NotepadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from oryon import editor

        self.editor = editor
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(core, "HOME", self.base))
        self.warning = self.enterContext(patch.object(editor.QMessageBox, "warning"))
        self.question = self.enterContext(
            patch.object(
                editor.QMessageBox, "question", return_value=editor.QMessageBox.Discard
            )
        )
        self.desktop = SimpleNamespace()
        self.note = self.base / "sample.properties"
        self.note.write_bytes(b"\xef\xbb\xbfhello=\xc2\xa0\r\n")
        self.w = editor.open_editor(self.desktop, self.note)
        self.addCleanup(self.cleanup_window)
        self.e = self.w.tabs.currentWidget()

    def cleanup_window(self):
        self.question.return_value = self.editor.QMessageBox.Discard
        self.w.close()
        self.w.deleteLater()
        self.app.processEvents()

    def test_dock_and_format(self):
        self.w.showMinimized()
        self.app.processEvents()
        win = self.editor.open_editor(self.desktop)
        self.assertIs(win, self.w)
        self.assertFalse(win.isMinimized())
        self.assertTrue(win.isVisible())
        self.w.load(self.note)
        self.assertEqual(win.tabs.count(), 1)
        self.e.insertPlainText("note")
        self.assertTrue(self.w.save())
        self.assertEqual(self.note.read_bytes(), b"\xef\xbb\xbfnotehello=\xc2\xa0\r\n")
        self.assertFalse(self.w.has_unsaved())

    def test_external_edit_and_cancel(self):
        self.e.insertPlainText("modified")
        self.note.write_text("changed externally")
        self.assertFalse(self.w.save())
        self.warning.assert_called_once()
        self.assertEqual(self.note.read_text(), "changed externally")
        self.question.return_value = self.editor.QMessageBox.Cancel
        self.assertFalse(self.w.close())
        self.assertTrue(self.w.has_unsaved())
        self.assertTrue(self.w.isVisible())

    def test_crash_recovery_and_save_as(self):
        self.e.insertPlainText("pending")
        self.assertTrue(self.e.timer.isActive())
        self.e.timer.stop()
        self.e.timer.timeout.emit()
        draft = self.e.draft
        self.assertTrue(draft.exists())
        if os.name == "posix":
            self.assertFalse(draft.stat().st_mode & 0o077)
        self.note.write_text("disk")
        restored = self.editor.Editor()
        self.addCleanup(restored.deleteLater)
        self.assertTrue(restored.has_unsaved())
        tab = restored.tabs.currentWidget()
        self.assertIsNone(tab.path)
        self.assertIn("pending", tab.toPlainText())
        dest = self.base / "copy.txt"
        with patch.object(
            self.editor.QFileDialog, "getSaveFileName", return_value=(str(dest), "")
        ):
            self.assertTrue(restored.save())
        self.assertIn("pending", dest.read_text())
        self.assertEqual(self.note.read_text(), "disk")
        self.assertFalse(draft.exists())
        restored.close()

    def test_discard(self):
        self.e.insertPlainText("draft")
        self.w.store_draft(self.e)
        draft = self.e.draft
        self.assertTrue(draft.exists())
        self.assertTrue(self.w.discard(0))
        self.assertFalse(draft.exists())

    def test_reject_binary_and_oversized(self):
        file = self.base / "data"
        for raw in (b"\0", b"\xff", b"x" * (self.editor.LIMIT + 1)):
            file.write_bytes(raw)
            self.w.load(file)
        self.assertEqual(self.warning.call_count, 3)
        self.assertEqual(self.w.tabs.count(), 1)

"""On-demand local browser. One native filesystem model serves all tabs and views."""

import json
import os
import shutil
import stat
from pathlib import Path

from PySide6.QtCore import (
    QDir,
    QFileSystemWatcher,
    QMimeData,
    QSize,
    Qt,
    QThreadPool,
    QTimer,
    QUrl,
    Signal,
)
from PySide6.QtGui import QDesktopServices, QIcon, QImageReader, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileSystemModel,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListView,
    QListWidget,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QTabBar,
    QTreeView,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import appearance, core, updates
from . import files_ops as ops
from .visual import app_icon, icon, pix


def open_files(desktop, path=None):
    desktop = getattr(desktop, "desktop", None) or desktop
    window = getattr(desktop, "files_window", None)
    if window is None:
        window = desktop.files_window = Files(desktop)
    if path:
        window.go(path)
    if window.isMinimized():
        window.showNormal()
    window.show()
    window.raise_()
    window.activateWindow()
    return window


def favorites():
    try:
        rows = json.loads((updates.SETTINGS / "places.json").read_text(encoding="utf8"))
        if isinstance(rows, list):
            return [
                Path(x)
                for x in rows[:32]
                if isinstance(x, str) and x.isprintable() and Path(x).is_absolute()
            ]
    except (OSError, ValueError):
        pass
    return []


def layout(owner=None, vertical=False, margin=0, gap=6):
    box = (QVBoxLayout if vertical else QHBoxLayout)(owner)
    box.setContentsMargins(margin, margin, margin, margin)
    box.setSpacing(gap)
    return box


def text(value):
    label = QLabel(value)
    label.setTextFormat(Qt.PlainText)
    return label


class FolderModel(QFileSystemModel):
    """Minimal Wayland installations may ship without an icon theme."""

    def __init__(self, parent):
        super().__init__(parent)
        self.glyphs = {
            "folder": app_icon("folder"),
            "archive": QIcon(
                pix("archive", "#955213" if parent.theme.light else "#ffbd78", 48)
            ),
            "picture": app_icon("pictures"),
            "file": QIcon(
                pix("file-text", "#525e7c" if parent.theme.light else "#c4ccdf", 48)
            ),
        }

    def data(self, index, role=Qt.DisplayRole):
        if role == Qt.DecorationRole and index.isValid() and index.column() == 0:
            if self.isDir(index):
                return self.glyphs["folder"]
            if self.fileName(index).lower().endswith(ops.ARCHIVES):
                return self.glyphs["archive"]
            if (
                self.fileName(index)
                .lower()
                .endswith((".jpg", ".jpeg", ".png", ".webp", ".avif", ".gif", ".bmp"))
            ):
                return self.glyphs["picture"]
            return self.glyphs["file"]
        return super().data(index, role)


class Files(QWidget):
    result = Signal(object, object, str)

    def __init__(self, desktop):
        super().__init__()
        self.desktop = desktop
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowTitle("ORYON Files")
        self.setWindowIcon(app_icon("folder"))
        size = desktop.screen().availableGeometry().size()
        self.resize(min(size.width() - 40, 960), min(size.height() - 80, 620))
        self.theme = theme = appearance.Theme()
        self.ink = "#181c2a" if theme.light else "#f3f6ff"
        self.accent = theme.accent if theme.light else theme.bright
        rail = (
            ("#ededf5" if theme.light else "#191a22")
            if not theme.contrast
            else theme.background
        )
        self.setObjectName("files")
        self.setStyleSheet(f"""
          QWidget#files,QDialog,QMenu,QMessageBox,QListWidget {{background:{theme.background};color:{self.ink};}}
          QWidget#places,QHeaderView::section {{background:{rail};color:{self.ink};}}
          QScrollArea {{border:0;}}
          QLabel#heading {{font-size:23px;font-weight:650;letter-spacing:-0.5px;padding:5px;}}
          QLabel#group {{color:{self.ink};font-weight:600;padding-left:6px;}}
          QLabel#fileStatus {{color:{self.ink if theme.contrast else "#52586c" if theme.light else "#bbc1d1"};padding:7px 4px 0;border-top:1px solid {theme.border};}}
          QLabel,QTabBar,QPushButton,QLineEdit,QPlainTextEdit,QAbstractItemView {{color:{self.ink};}}
          QPushButton,QTabBar::tab,QMenu::item,QHeaderView::section {{border:1px solid transparent;background:transparent;padding:6px;border-radius:6px;}}
          QPushButton#place {{text-align:left;padding:7px;}}
          QLineEdit,QPlainTextEdit {{background:{theme.background};border:1px solid {theme.border};border-radius:7px;padding:5px;}}
          QListView,QTreeView {{background:{theme.background};border:2px solid transparent;outline:0;}}
          QTreeView::item,QListView::item {{padding:4px;border-radius:5px;}}
          QPushButton:hover,QTabBar::tab:hover,QListView::item:hover,QTreeView::item:hover {{background:{rail};border:1px solid {theme.border};}}
          QPushButton:checked,QTabBar::tab:selected,QMenu::item:selected,QAbstractItemView::item:selected {{background:{theme.accent};color:white;}}
          QPushButton#place[current=true] {{background:{theme.accent};color:white;}}
          QPushButton:focus,QAbstractItemView:focus,QLineEdit:focus,QTabBar:focus {{border:2px solid {self.accent};}}
        """)
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self.result.connect(self.done, Qt.QueuedConnection)
        self.busy = False
        self.volumes = []
        root = layout(self, gap=0)
        self.rail = QScrollArea()
        self.rail.setFixedWidth(205 if theme.large else 182)
        self.rail.setWidgetResizable(True)
        root.addWidget(self.rail)
        body = layout(vertical=True, margin=12, gap=9)
        root.addLayout(body, 1)
        tools = layout()
        body.addLayout(tools)
        self.back_button = self.button(
            "arrow-left", "Back   Alt+Left", lambda: self.travel(False)
        )
        self.forward_button = self.button(
            "chevron-right", "Forward   Alt+Right", lambda: self.travel(True)
        )
        tools.addWidget(self.back_button)
        tools.addWidget(self.forward_button)
        tools.addWidget(
            self.button(
                "circle-arrow-up",
                "Parent folder   Alt+Up",
                lambda: self.go(self.path.parent),
            )
        )
        self.location = QLineEdit()
        self.location.addAction(icon("folder", self.accent), QLineEdit.LeadingPosition)
        self.location.setAccessibleName("Location")
        self.location.returnPressed.connect(lambda: self.go(self.location.text()))
        tools.addWidget(self.location, 2)
        self.query = QLineEdit()
        self.query.addAction(icon("search", self.accent), QLineEdit.LeadingPosition)
        self.query.setClearButtonEnabled(True)
        self.query.setPlaceholderText("Filter · Enter to search")
        self.query.setAccessibleName(
            "Filter this folder or press Enter to search subfolders"
        )
        self.query.setToolTip(
            "Type to filter this folder. Press Enter to search names in subfolders."
        )
        self.query.returnPressed.connect(self.search)
        QShortcut("Escape", self.query, activated=self.query.clear).setContext(
            Qt.WidgetShortcut
        )
        tools.addWidget(self.query, 1)
        self.grid_button = self.button(
            "layout-dashboard", "Grid view", lambda: self.display(0)
        )
        self.list_button = self.button("list", "List view", lambda: self.display(1))
        for b in (self.grid_button, self.list_button):
            b.setCheckable(True)
            tools.addWidget(b)
        self.more = self.button("sliders-horizontal", "File actions", self.actions)
        tools.addWidget(self.more)
        strip = layout()
        body.addLayout(strip)
        self.tabs = QTabBar()
        self.tabs.setDrawBase(False)
        self.tabs.setAccessibleName("Folders")
        self.tabs.setTabsClosable(True)
        self.tabs.setMovable(True)
        self.tabs.setExpanding(False)
        self.tabs.setElideMode(Qt.ElideMiddle)
        self.history = []
        self.tabs.tabMoved.connect(
            lambda a, b: self.history.insert(b, self.history.pop(a))
        )
        self.tabs.tabCloseRequested.connect(self.close_tab)
        self.tabs.currentChanged.connect(self.switch)
        strip.addWidget(self.tabs, 1)
        strip.addWidget(self.button("plus", "New tab   Ctrl+T", self.new_tab))
        self.crumbs = layout()
        body.addLayout(self.crumbs)
        self.model = FolderModel(self)
        self.model.setReadOnly(True)
        self.model.setNameFilterDisables(False)
        self.query.textChanged.connect(
            lambda value: self.model.setNameFilters(
                ["*" + value + "*"] if value else []
            )
        )
        self.views = QStackedWidget()
        body.addWidget(self.views, 1)
        self.grid = QListView()
        self.grid.setViewMode(QListView.IconMode)
        self.grid.setMovement(QListView.Static)
        self.grid.setResizeMode(QListView.Adjust)
        self.grid.setWordWrap(True)
        self.grid.setGridSize(QSize(138, 116) if theme.large else QSize(116, 100))
        self.grid.setIconSize(QSize(48, 48))
        self.grid.setLayoutMode(QListView.Batched)
        self.details = QTreeView()
        self.details.setRootIsDecorated(False)
        self.details.setItemsExpandable(False)
        for view in (self.grid, self.details):
            view.setModel(self.model)
            view.setAccessibleName("Folder contents")
            view.setSelectionMode(QListView.SelectionMode.ExtendedSelection)
            view.setDragEnabled(True)
            view.setDefaultDropAction(Qt.CopyAction)
            view.selectionModel().selectionChanged.connect(self.count)
            view.setEditTriggers(QListView.NoEditTriggers)
            view.activated.connect(
                lambda index: self.open(Path(self.model.filePath(index)))
            )
            view.setContextMenuPolicy(Qt.CustomContextMenu)
            view.customContextMenuRequested.connect(self.actions)
            self.views.addWidget(view)
            for key, action in (
                ("Space", self.preview),
                ("Delete", self.trash),
                ("F2", self.rename),
                ("Ctrl+C", self.copy),
                ("Ctrl+V", self.paste),
            ):
                QShortcut(key, view, activated=action).setContext(Qt.WidgetShortcut)
        self.details.setSortingEnabled(True)
        self.details.sortByColumn(0, Qt.AscendingOrder)
        self.details.setColumnWidth(0, 300)
        self.details.setColumnHidden(2, True)
        self.status = text("")
        self.status.setObjectName("fileStatus")
        self.status.setWordWrap(True)
        body.addWidget(self.status)
        for key, fn in (
            ("Alt+Left", lambda: self.travel(False)),
            ("Alt+Right", lambda: self.travel(True)),
            ("Ctrl+T", self.new_tab),
            ("Ctrl+I", self.info),
            ("Ctrl+W", lambda: self.close_tab(self.tabs.currentIndex())),
            ("Ctrl+L", self.edit_location),
            ("Ctrl+F", self.query.setFocus),
            ("Ctrl+Shift+N", self.mkdir),
            ("Alt+Up", lambda: self.go(self.path.parent)),
            ("Ctrl+1", lambda: self.display(0)),
            ("Ctrl+2", lambda: self.display(1)),
            ("Ctrl+H", self.hidden),
            ("F5", self.refresh),
            (
                "Ctrl+Tab",
                lambda: self.tabs.setCurrentIndex(
                    (self.tabs.currentIndex() + 1) % self.tabs.count()
                ),
            ),
        ):
            QShortcut(key, self, activated=fn)
        self.path = Path.home()
        self.new_tab()
        self.display(int(updates.flag("files-list")))
        self.sidebar()
        self.model.directoryLoaded.connect(
            lambda p: self.count() if Path(p) == self.path else None
        )
        self.model.rowsInserted.connect(self.count)
        self.model.rowsRemoved.connect(self.count)
        self.usb_delay = QTimer(self)
        self.usb_delay.setSingleShot(True)
        self.usb_delay.timeout.connect(self.scan)
        self.watcher = QFileSystemWatcher(self)
        if os.name == "posix":
            for path in ("/dev", "/dev/disk/by-uuid", "/media", "/run/media"):
                if Path(path).is_dir():
                    self.watcher.addPath(path)
            self.watcher.directoryChanged.connect(self.schedule_scan)
            self.usb_delay.start(100)

    def search(self):
        folder = self.path
        query = self.query.text().strip()
        if not query:
            return
        hidden = bool(self.model.filter() & QDir.Hidden)

        def show(matches):
            if self.path != folder or self.query.text().strip() != query:
                return
            self.search_results(folder, query, matches)

        self.run(
            "Searching this folder and subfolders",
            lambda: ops.search(folder, query, hidden),
            show,
        )

    def search_results(self, folder, query, matches):
        dlg = QDialog(self)
        dlg.setWindowTitle(f"Search for “{query}”")
        dlg.resize(min(self.width() - 40, 660), min(self.height() - 40, 420))
        box = layout(dlg, True, 16, 10)
        label = text(f"{len(matches.paths):,} matches in {folder}")
        label.setWordWrap(True)
        box.addWidget(label)
        tree = QTreeWidget()
        tree.setAccessibleName("Search results")
        tree.setRootIsDecorated(False)
        tree.setHeaderLabels(["Name", "Location"])
        tree.setColumnWidth(0, 230)
        for path in matches.paths:
            item = QTreeWidgetItem([path.name, str(path.parent.relative_to(folder))])
            item.setToolTip(0, str(path))
            item.setToolTip(1, str(path.parent))
            tree.addTopLevelItem(item)
        box.addWidget(tree)
        count = f"{matches.scanned:,} checked    ·    {matches.skipped:,} skipped"
        if matches.limited:
            count += "    ·    Search limit reached. Try a smaller folder."
        note = text(count)
        note.setWordWrap(True)
        box.addWidget(note)
        buttons = layout()
        box.addLayout(buttons)
        buttons.addStretch()
        close = QPushButton("Close")
        close.clicked.connect(dlg.reject)
        buttons.addWidget(close)
        reveal = QPushButton("Show in folder")
        reveal.clicked.connect(dlg.accept)
        reveal.setEnabled(bool(matches.paths))
        buttons.addWidget(reveal)
        if matches.paths:
            tree.setCurrentItem(tree.topLevelItem(0))
            tree.itemActivated.connect(lambda *_: dlg.accept())
            tree.setFocus()
            reveal.setDefault(True)
        if dlg.exec() and tree.currentIndex().isValid():
            target = matches.paths[tree.currentIndex().row()]
            self.guard(lambda: self.reveal(folder, target))
        dlg.deleteLater()

    def reveal(self, folder, target):
        core.check(
            target.is_relative_to(folder) and target.resolve(strict=True) == target,
            "The search result changed. Search again.",
        )
        self.go(target.parent)
        if self.path == target.parent:
            index = self.model.index(str(target))
            view = self.views.currentWidget()
            view.setCurrentIndex(index)
            view.scrollTo(index)

    def closeEvent(self, event):
        if self.busy:
            event.ignore()
            self.status.setText(
                "Wait for the current operation to finish before closing Files."
            )
            return
        self.desktop.files_window = None
        super().closeEvent(event)

    def button(self, symbol, title, action, caption=""):
        button = QPushButton(caption.replace("&", "&&"))
        button.setAccessibleName(title)
        button.setToolTip(title)
        button.setIcon(icon(symbol, self.accent))
        button.setIconSize(QSize(19, 19))
        button.clicked.connect(lambda checked=False: self.guard(action))
        return button

    def guard(self, fn):
        try:
            fn()
        except (OSError, ValueError, RuntimeError) as exc:
            self.warn(str(exc))

    def warn(self, message):
        box = QMessageBox(self)
        box.setWindowTitle("Files")
        box.setTextFormat(Qt.PlainText)
        box.setText(message[:600])
        box.exec()

    def run(self, title, task, callback=None):
        if self.busy:
            self.status.setText("Wait for the current operation to finish.")
            return
        self.busy = True
        self.status.setText(title + "…")

        def work():
            try:
                value = task()
            except Exception as exc:  # noqa: BLE001 - report codec and worker failures on the UI thread
                self.result.emit(callback, None, str(exc) or type(exc).__name__)
            else:
                self.result.emit(callback, value, "")

        self.pool.start(work)

    def done(self, callback, value, error):
        self.busy = False
        self.count()
        if error:
            self.warn(error)
        elif callback:
            self.guard(lambda: callback(value))

    def sidebar(self):
        panel = QWidget()
        panel.setObjectName("places")
        box = layout(panel, True, 12, 3)
        title = text("Files")
        title.setObjectName("heading")
        box.addWidget(title)

        def section(name):
            box.addSpacing(12)
            label = text(name)
            label.setObjectName("group")
            box.addWidget(label)

        self.places = []

        def place(symbol, title, fn, path=None):
            b = self.button(symbol, title, fn, title)
            b.setObjectName("place")
            b.setMinimumWidth(0)
            if path is not None:
                self.places.append((b, symbol, Path(path)))
            box.addWidget(b)

        home = Path.home()
        section("Locations")
        place(
            "hard-drive", "Computer", lambda: self.go(Path.home().anchor), home.anchor
        )
        place("refresh-cw", "Scan USB", self.refresh)
        if (
            not shutil.which("udisksctl")
            or not Path("/usr/lib/polkit-1/polkitd").is_file()
        ):
            place("download", "Install USB tools…", self.install_services)
        offered = set()
        for volume in self.volumes:
            if volume.mount:
                place(
                    "folder",
                    volume.label,
                    lambda v=volume: self.go(v.mount),
                    volume.mount,
                )
            name = ("Unmount " if volume.mount else "Open ") + volume.label
            place("hard-drive", name, lambda v=volume: self.mount(v))
            if (
                volume.ejectable
                and volume.ejectable not in offered
                and shutil.which("udisksctl")
            ):
                offered.add(volume.ejectable)
                place(
                    "upload",
                    "Eject " + Path(volume.ejectable).name,
                    lambda v=volume: self.eject(v),
                )
        section("Favorites")
        place("house", "Home", lambda: self.go(home), home)
        for p in (home / "Documents", home / "Downloads", home / "Pictures"):
            if p.is_dir():
                place("folder", p.name, lambda p=p: self.go(p), p)
        for p in favorites():
            place("folder", p.name or str(p), lambda p=p: self.go(p), p)
        section("ORYON")

        def local(path):
            path.mkdir(exist_ok=True, parents=True)
            self.go(path)

        place("server", "Servers", lambda: local(core.SERVERS), core.SERVERS)
        place("archive", "Backups", lambda: local(core.BACKUPS), core.BACKUPS)
        place("trash-2", "Trash", self.show_trash)
        box.addStretch()
        self.rail.setWidget(panel)
        self.highlight_location()

    def highlight_location(self):
        for button, symbol, path in getattr(self, "places", ()):
            selected = path == self.path
            if selected != button.property("current"):
                button.setProperty("current", selected)
                button.setAccessibleDescription("Current folder" if selected else "")
                button.setIcon(icon(symbol, "#ffffff" if selected else self.accent))
                button.style().unpolish(button)
                button.style().polish(button)

    def favorite(self):
        rows = favorites()
        if self.path in rows:
            rows.remove(self.path)
        else:
            rows.insert(0, self.path)
        updates.atomic(
            updates.SETTINGS / "places.json", json.dumps([str(p) for p in rows[:32]])
        )
        self.sidebar()

    def show_drives(self):
        self.rail.verticalScrollBar().setValue(0)
        self.refresh()

    def install_services(self):
        from . import laptop, system

        if not Path(system.APT).is_file():
            return self.warn("USB mounting requires UDisks on the ORYON desktop.")
        if self.confirm(
            "Install USB and Trash support from Debian and restart the drive service? Finish any transfers first, then authorize the install in Terminal."
        ):
            self.desktop.open_settings("Storage")
            self.desktop.settings.admin(
                "Install file services", laptop.file_service_command()
            )
            self.usb_delay.start(1200)

    def schedule_scan(self, *_):
        self.usb_delay.start(650)

    def scan(self):
        if self.busy or getattr(self.desktop, "admin_task", None):
            self.usb_delay.start(1200)
            return
        if not self.isVisible():
            return
        self.refresh(automatic=True)

    def refresh(self, automatic=False):
        if not shutil.which("lsblk"):
            if not automatic:
                self.status.setText("USB discovery requires Linux and lsblk.")
            return
        self.run(
            "Looking for USB drives",
            ops.devices,
            lambda rows: self.volumes_changed(rows, automatic),
        )

    def volumes_changed(self, volumes, automatic=False):
        removed = {
            v.mount
            for v in self.volumes
            if v.mount
            and not any(
                (v.uuid, v.device, v.mount) == (u.uuid, u.device, u.mount)
                for u in volumes
            )
        }
        for path in removed:
            self.leave_volume(path)
        self.volumes = volumes
        self.sidebar()
        if removed:
            self.status.setText(
                "Drive disconnected or unmounted. Affected tabs returned home."
            )
        elif not automatic and not volumes:
            self.status.setText(
                "No supported USB volumes found. Check the connection or try Scan USB again."
            )

    def leave_volume(self, mount):
        changed = False
        for i in range(self.tabs.count()):
            if Path(self.tabs.tabData(i)).is_relative_to(mount):
                self.tabs.setTabData(i, str(Path.home()))
                self.tabs.setTabText(i, "Home")
                self.tabs.setTabToolTip(i, str(Path.home()))
                changed |= i == self.tabs.currentIndex()
            for history in self.history[i]:
                history[:] = [p for p in history if not p.is_relative_to(mount)]
        if changed:
            self.switch(self.tabs.currentIndex())

    def eject(self, volume):
        if self.confirm(
            f"Safely eject the entire USB drive {volume.ejectable} containing {volume.label}?"
        ):
            self.run("Ejecting", lambda: ops.eject(volume), self.volumes_changed)

    def mount(self, volume):
        if (
            not shutil.which("udisksctl")
            or not Path("/usr/lib/polkit-1/polkitd").is_file()
        ):
            return self.install_services()
        if volume.mount:
            self.leave_volume(volume.mount)

        def updated(rows):
            self.volumes_changed(rows, True)
            if volume.mount:
                self.status.setText("Unmounted " + volume.label)
                return
            current = next(
                (
                    v
                    for v in rows
                    if v.device == volume.device and v.uuid == volume.uuid and v.mount
                ),
                None,
            )
            if current:
                self.go(current.mount)
            else:
                self.warn("Drive changed. Scan USB and try again.")

        self.run(
            "Unmounting" if volume.mount else "Opening USB drive",
            lambda: ops.toggle_volume(volume),
            updated,
        )

    def travel(self, forward):
        back, next_paths = self.history[self.tabs.currentIndex()]
        source, target = (next_paths, back) if forward else (back, next_paths)
        while source:
            path = source.pop()
            if path.is_dir():
                old = self.path
                self.go(path, record=False)
                if self.path != old:
                    target.append(old)
                break
        self.history_buttons()

    def history_buttons(self):
        back, forward = self.history[self.tabs.currentIndex()]
        self.back_button.setEnabled(bool(back))
        self.forward_button.setEnabled(bool(forward))

    def send_to_restore(self, path):
        self.desktop.navigate("Backups")
        self.desktop.review_backup(path)

    def new_tab(self):
        self.history.append(([], []))
        index = self.tabs.addTab("Home")
        self.tabs.setTabData(index, str(self.path))
        self.tabs.setCurrentIndex(index)
        self.go(self.path)

    def close_tab(self, index):
        if self.tabs.count() == 1:
            self.close()
        else:
            self.history.pop(index)
            self.tabs.removeTab(index)

    def switch(self, index):
        if index >= 0 and (folder := self.tabs.tabData(index)):
            self.go(folder if Path(folder).is_dir() else Path.home(), record=False)

    def edit_location(self):
        self.location.setFocus()
        self.location.selectAll()

    def go(self, folder, record=True):
        try:
            path = (self.path / Path(folder).expanduser()).resolve(strict=True)
            if not path.is_dir() or not os.access(path, os.R_OK | os.X_OK):
                raise ValueError("Choose a readable folder.")
        except (ValueError, OSError, RuntimeError) as exc:
            self.location.setText(str(self.path))
            self.warn(str(exc))
            return
        if record and path != self.path:
            back, forward = self.history[self.tabs.currentIndex()]
            back.append(self.path)
            del back[:-64]
            forward.clear()
        self.history_buttons()
        self.path = path
        self.highlight_location()
        self.location.setText(str(path))
        self.query.clear()
        idx = self.tabs.currentIndex()
        self.tabs.setTabData(idx, str(path))
        self.tabs.setTabText(idx, (path.name or str(path)).replace("&", "&&"))
        self.tabs.setTabToolTip(idx, str(path))
        self.setWindowTitle(f"{path.name or path} — ORYON Files")
        while self.crumbs.count():
            old = self.crumbs.takeAt(0).widget()
            old.hide()
            old.deleteLater()
        for p in list(reversed(path.parents[:2])) + [path]:
            b = self.button(
                "folder" if p == path else "chevron-right",
                str(p),
                lambda p=p: self.go(p),
                p.name or str(p),
            )
            b.setMaximumWidth(180)
            self.crumbs.addWidget(b)
        root = self.model.setRootPath(str(path))
        for v in (self.grid, self.details):
            v.setRootIndex(root)
            v.clearSelection()
        self.views.currentWidget().setFocus()
        self.count()

    def count(self, *_):
        if not self.busy:
            n = self.model.rowCount(self.grid.rootIndex())
            selected = len(self.selection())
            if selected > 1:
                self.status.setText(f"{selected} selected   ·   Ctrl+C to copy")
                return
            self.status.setText(
                f"{n} item{'s' if n != 1 else ''}    ·    Space to preview    ·    Ctrl+F to search    ·    Ctrl+L for location"
            )

    def display(self, mode):
        selected = self.selected()
        self.views.setCurrentIndex(mode)
        for j, (button, symbol) in enumerate(
            ((self.grid_button, "layout-dashboard"), (self.list_button, "list"))
        ):
            button.setChecked(mode == j)
            button.setIcon(icon(symbol, "#ffffff" if mode == j else self.accent))
        self.views.currentWidget().setFocus()
        if selected:
            self.views.currentWidget().setCurrentIndex(self.model.index(str(selected)))
        if updates.flag("files-list") != bool(mode):
            updates.flag("files-list", bool(mode))

    def hidden(self):
        self.model.setFilter(self.model.filter() ^ QDir.Hidden)

    def selection(self):
        view = self.views.currentWidget()
        if view is None:
            return []
        paths = [
            Path(self.model.filePath(i))
            for i in view.selectionModel().selectedIndexes()
            if i.column() == 0
        ]
        return [p for p in paths if p.parent == self.path]

    def selected(self):
        paths = self.selection()
        return paths[0] if len(paths) == 1 else None

    def actions(self, point=None):
        menu = QMenu(self)
        if point is not None:
            view = self.views.currentWidget()
            index = view.indexAt(point)
            if not index.isValid():
                view.clearSelection()
            elif not view.selectionModel().isSelected(index):
                view.setCurrentIndex(index)
        selected = self.selected()
        if len(self.selection()) > 1:
            menu.addAction("Copy selection   Ctrl+C", self.copy)
        if selected:
            menu.addAction("Open", lambda: self.open(selected))
            menu.addAction("Preview    Space", self.preview)
            menu.addAction("Get Info    Ctrl+I", self.info)
            if selected.is_dir():
                menu.addAction(
                    "Open in new tab", lambda: (self.new_tab(), self.go(selected))
                )
            if selected.is_file() and selected.name.lower().endswith(ops.ARCHIVES):
                menu.addAction(
                    "Restore in Server Manager…", lambda: self.send_to_restore(selected)
                )
                menu.addAction(
                    "Extract here",
                    lambda: self.run(
                        "Extracting", lambda: ops.extract(selected), self.go
                    ),
                )
            menu.addAction("Copy    Ctrl+C", self.copy)
            menu.addAction("Rename    F2", self.rename)
            menu.addAction("Move to Trash", self.trash)
            menu.addSeparator()
        menu.addAction("Paste copy    Ctrl+V", self.paste)
        menu.addAction("New folder    Ctrl+Shift+N", self.mkdir)
        hidden = menu.addAction("Show hidden files    Ctrl+H", self.hidden)
        hidden.setCheckable(True)
        hidden.setChecked(bool(self.model.filter() & QDir.Hidden))
        menu.addAction(
            "Remove favorite" if self.path in favorites() else "Add favorite",
            lambda: self.guard(self.favorite),
        )
        pos = (
            self.views.currentWidget().viewport().mapToGlobal(point)
            if point is not None
            else self.more.mapToGlobal(self.more.rect().bottomLeft())
        )
        menu.exec(pos)
        menu.deleteLater()

    def info(self):
        path = self.selected() or self.path

        def show(result):
            count, size, skipped = result
            box = QMessageBox(self)
            box.setWindowTitle("Get Info")
            box.setTextFormat(Qt.PlainText)
            box.setText(f"{path.name or path}\n{size:,} bytes   ·   {count:,} file(s)")
            box.setInformativeText(
                f"{path}\n{skipped:,} skipped (links, special files or other filesystems)"
            )
            box.exec()

        self.run("Measuring", lambda: ops.inventory(path), show)

    def mkdir(self):
        name, ok = QInputDialog.getText(self, "New folder", "Name")
        if ok:
            self.guard(lambda: ops.child(self.path, name).mkdir())

    def rename(self):
        if path := self.selected():
            name, ok = QInputDialog.getText(self, "Rename", "Name", text=path.name)
            if ok and name != path.name:
                self.guard(lambda: ops.unique_move(path, ops.child(path.parent, name)))

    def copy(self):
        paths = self.selection()
        if paths:
            data = QMimeData()
            data.setUrls([QUrl.fromLocalFile(str(p)) for p in paths])
            QApplication.clipboard().setMimeData(data)
            self.status.setText(f"{len(paths)} items ready to paste.")

    def paste(self):
        data = QApplication.clipboard().mimeData()
        urls = data.urls() if data else []
        if not urls or not all(u.isLocalFile() for u in urls):
            self.warn("Copy local files or folders first.")
            return
        paths, folder = [Path(u.toLocalFile()) for u in urls], self.path
        self.run(
            f"Copying {len(paths)} items",
            lambda: ops.copy_selection(paths, folder),
            lambda count: self.status.setText(f"Copied {count} items to {folder}"),
        )

    def confirm(self, message):
        box = QMessageBox(self)
        box.setWindowTitle("Files")
        box.setTextFormat(Qt.PlainText)
        box.setText(message)
        box.setStandardButtons(QMessageBox.Ok | QMessageBox.Cancel)
        box.setDefaultButton(QMessageBox.Cancel)
        return box.exec() == QMessageBox.Ok

    def trash(self):
        if (path := self.selected()) and self.confirm(f"Move {path.name} to Trash?"):
            self.run("Moving to Trash", lambda: ops.trash(path))

    def show_trash(self):
        self.run("Reading Trash", ops.trash_items, self.trash_dialog)

    def trash_dialog(self, items):
        dlg = QDialog(self)
        dlg.setWindowTitle("Trash")
        dlg.resize(560, 360)
        box = layout(dlg, True, 16)
        box.addWidget(text("Choose a file to restore." if items else "Trash is empty."))
        view = QListWidget()
        view.setAccessibleName("Original locations")
        view.addItems([str(p) for p in items.values()])
        box.addWidget(view)
        button = QPushButton("Restore to original location")
        button.setEnabled(False)
        button.clicked.connect(dlg.accept)
        view.currentRowChanged.connect(lambda row: button.setEnabled(row >= 0))
        box.addWidget(button)
        if dlg.exec() and view.currentRow() >= 0:
            uri, path = list(items.items())[view.currentRow()]
            self.run(
                "Restoring",
                lambda: ops.restore(uri, path),
                lambda _: self.go(path.parent),
            )
        dlg.deleteLater()

    def open(self, path):
        if path.is_dir():
            self.go(path)
        elif path.name.lower().endswith(ops.ARCHIVES):
            box = QMessageBox(self)
            box.setWindowTitle("Open archive")
            box.setTextFormat(Qt.PlainText)
            box.setText(path.name)
            box.setInformativeText(
                "Extract to a new folder here or review a backup in Server Manager."
            )
            restore = box.addButton("Restore…", QMessageBox.ActionRole)
            extract = box.addButton("Extract here", QMessageBox.AcceptRole)
            box.setDefaultButton(box.addButton(QMessageBox.Cancel))
            box.exec()
            action = box.clickedButton()
            box.deleteLater()
            if action == restore:
                self.send_to_restore(path)
            elif action == extract:
                self.run("Extracting", lambda: ops.extract(path), self.go)
        elif (
            not path.is_file()
            or path.is_symlink()
            or os.access(path, os.X_OK)
            or path.suffix.lower()
            in (".desktop", ".sh", ".py", ".jar", ".exe", ".bat", ".cmd")
        ):
            self.guard(lambda: self.show_preview(path))
        elif not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            self.warn("No application is available to open this file.")

    def preview(self):
        if path := self.selected():
            self.guard(lambda: self.show_preview(path))

    def show_preview(self, path):
        meta = path.lstat()
        if stat.S_ISREG(meta.st_mode) and path.suffix.lower() == ".zip":
            self.run(
                "Reading ZIP index",
                lambda: ops.zip_preview(path),
                lambda data: self.show_zip(path, data),
            )
            return
        dlg = QDialog(self)
        dlg.setWindowTitle(path.name)
        box = layout(dlg, True, 16)
        box.addWidget(text(f"{path.name}    ·    {meta.st_size:,} bytes"))
        if stat.S_ISREG(meta.st_mode):
            if meta.st_size < 20 * 1024**2 and path.suffix.lower() in (
                ".png",
                ".jpg",
                ".jpeg",
                ".webp",
                ".bmp",
            ):
                reader = QImageReader(str(path))
                reader.setDecideFormatFromContent(False)
                bounds = reader.size()
                if bounds.isValid() and bounds.width() * bounds.height() <= 24000000:
                    bounds.scale(QSize(680, 420), Qt.KeepAspectRatio)
                    reader.setScaledSize(bounds)
                    image = reader.read()
                    if not image.isNull():
                        preview = QLabel()
                        preview.setAccessibleName(path.name)
                        preview.setPixmap(QPixmap.fromImage(image))
                        box.addWidget(preview)
            else:
                with path.open("rb") as source:
                    raw = source.read(65536)
                if b"\0" not in raw:
                    preview = QPlainTextEdit()
                    preview.setReadOnly(True)
                    preview.setAccessibleName("Text preview")
                    preview.setPlainText(raw.decode("utf8", "replace"))
                    preview.setMinimumSize(480, 300)
                    box.addWidget(preview)
                    if meta.st_size > len(raw):
                        box.addWidget(text("Showing the first 64 KiB."))
        QShortcut("Space", dlg, activated=dlg.accept)
        dlg.exec()
        dlg.deleteLater()

    def show_zip(self, path, data):
        count, size, rows = data
        dlg = QDialog(self)
        dlg.setWindowTitle(path.name)
        dlg.resize(min(self.width() - 40, 640), min(self.height() - 40, 400))
        box = layout(dlg, True, 16)
        box.addWidget(text(f"{count:,} files    ·    {size:,} bytes uncompressed"))
        tree = QTreeWidget()
        tree.setRootIsDecorated(False)
        tree.setHeaderLabels(["Archive path", "Bytes"])
        tree.setAccessibleName("ZIP contents")
        tree.setColumnWidth(0, 400)
        for key, length in rows:
            item = QTreeWidgetItem([key, f"{length:,}"])
            item.setToolTip(0, key)
            tree.addTopLevelItem(item)
        box.addWidget(tree)
        if count > len(rows):
            box.addWidget(text(f"Showing the first {len(rows)} files."))
        QShortcut("Space", dlg, activated=dlg.accept)
        dlg.exec()
        dlg.deleteLater()

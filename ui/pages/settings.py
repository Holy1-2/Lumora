"""Application settings, library management and shortcut editor."""

from __future__ import annotations

import logging
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QKeySequence
from PySide6.QtWidgets import (
    QColorDialog,
    QComboBox,
    QDoubleSpinBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QKeySequenceEdit,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from app import associations
from app.constants import (
    DEFAULT_SHORTCUTS,
    SHORTCUT_LABELS,
    SUBTITLE_ENCODINGS,
    THEME_PRESETS,
)
from app.icons import icon
from app.paths import config_path, data_dir
from app.utils import format_size, open_path, short_path
from player.engine import engine_diagnostics
from player.equalizer import EqualizerWidget
from ui.widgets import HLine, IconButton, ToggleSwitch, Toast

log = logging.getLogger(__name__)


def _section(parent: QWidget, title: str, description: str = "") -> tuple[QFrame, QVBoxLayout]:
    frame = QFrame(parent)
    frame.setObjectName("Card")
    frame.setStyleSheet(
        "QFrame#Card{background:#080808;border:1px solid #141414;border-radius:11px;}"
    )
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(18, 16, 18, 16)
    layout.setSpacing(10)
    head = QLabel(title, frame)
    head.setStyleSheet("color:#F2F2F2;font-size:14px;font-weight:650;")
    layout.addWidget(head)
    if description:
        note = QLabel(description, frame)
        note.setWordWrap(True)
        note.setStyleSheet("color:#6B6B6B;font-size:11px;")
        layout.addWidget(note)
    return frame, layout


def _row(parent: QWidget, label: str, control: QWidget, hint: str = "") -> QWidget:
    row = QWidget(parent)
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 2, 0, 2)
    layout.setSpacing(12)
    text = QVBoxLayout()
    text.setContentsMargins(0, 0, 0, 0)
    text.setSpacing(0)
    name = QLabel(label, row)
    name.setStyleSheet("color:#D8D8D8;font-size:12px;")
    text.addWidget(name)
    if hint:
        note = QLabel(hint, row)
        note.setWordWrap(True)
        note.setStyleSheet("color:#5E5E5E;font-size:10px;")
        text.addWidget(note)
    layout.addLayout(text, 1)
    layout.addWidget(control, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    return row


def _combo(parent: QWidget, values: list[tuple[Any, str]]) -> QComboBox:
    combo = QComboBox(parent)
    combo.setFixedHeight(28)
    combo.setMinimumWidth(150)
    for value, label in values:
        combo.addItem(label, value)
    return combo


class _SliderRow(QWidget):
    value_changed = Signal(int)

    def __init__(self, parent: QWidget, minimum: int, maximum: int, suffix: str = "") -> None:
        super().__init__(parent)
        self._suffix = suffix
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.slider = QSlider(Qt.Orientation.Horizontal, self)
        self.slider.setRange(minimum, maximum)
        self.slider.setFixedWidth(160)
        self.slider.setCursor(Qt.CursorShape.PointingHandCursor)
        self.slider.setStyleSheet(
            "QSlider::groove:horizontal{height:3px;background:#242424;border-radius:1px;}"
            "QSlider::sub-page:horizontal{background:#00D6A3;border-radius:1px;}"
            "QSlider::add-page:horizontal{background:#242424;border-radius:1px;}"
            "QSlider::handle:horizontal{width:10px;height:10px;margin:-4px 0;"
            "border-radius:5px;background:#F2F2F2;}"
            "QSlider::handle:horizontal:hover{background:#00D6A3;}"
        )
        layout.addWidget(self.slider)
        self.value = QLabel(self)
        self.value.setFixedWidth(42)
        self.value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.value.setStyleSheet("color:#8A8A8A;font-size:10px;")
        layout.addWidget(self.value)
        self.slider.valueChanged.connect(self._on_change)

    def _on_change(self, value: int) -> None:
        self.value.setText(f"{value}{self._suffix}")
        self.value_changed.emit(int(value))

    def set_value(self, value: int) -> None:
        self.slider.blockSignals(True)
        self.slider.setValue(int(value))
        self.slider.blockSignals(False)
        self.value.setText(f"{int(value)}{self._suffix}")


class SettingsPage(QWidget):
    theme_changed = Signal()
    shortcuts_changed = Signal()
    library_changed = Signal()
    add_folder_requested = Signal()
    scan_folder_requested = Signal(str)

    def __init__(self, config, database, media_manager=None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PageSurface")
        self.config = config
        self.db = database
        self.manager = media_manager
        self._syncing = True
        self._shortcut_edits: dict[str, QKeySequenceEdit] = {}
        self._accent = str(config.get("theme.accent", "#00D6A3") or "#00D6A3")
        self._build_ui()
        self._load()
        self._syncing = False
        if self.manager is not None:
            self.manager.library_changed.connect(self.refresh_library)

    # --------------------------------------------------------------------- UI
    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("QScrollArea{background:#000000;border:none;}")
        self.content = QWidget(self.scroll)
        self.content.setStyleSheet("background:#000000;")
        self.layout_ = QVBoxLayout(self.content)
        self.layout_.setContentsMargins(30, 24, 30, 34)
        self.layout_.setSpacing(14)
        self.scroll.setWidget(self.content)
        outer.addWidget(self.scroll)

        title = QLabel("Settings", self.content)
        title.setObjectName("PageTitle")
        self.layout_.addWidget(title)
        subtitle = QLabel("Tune the interface, playback engine, library and shortcuts.", self.content)
        subtitle.setObjectName("PageSubtitle")
        self.layout_.addWidget(subtitle)
        self.layout_.addSpacing(4)

        self._build_appearance()
        self._build_playback()
        self._build_audio()
        self._build_subtitles()
        self._build_library()
        self._build_shortcuts()
        self._build_integration()
        self._build_about()
        self.layout_.addStretch(1)

    def _build_appearance(self) -> None:
        frame, layout = _section(
            self.content,
            "Appearance",
            "Lumora is designed on true black. Accents stay restrained so the content leads.",
        )
        self.preset_combo = _combo(frame, [(preset.title(), preset) for preset in THEME_PRESETS])
        self.preset_combo.currentIndexChanged.connect(self._save_appearance)
        layout.addWidget(_row(frame, "Theme", self.preset_combo, "Onyx, graphite or midnight palette"))

        accent_row = QWidget(frame)
        accent_layout = QHBoxLayout(accent_row)
        accent_layout.setContentsMargins(0, 0, 0, 0)
        accent_layout.setSpacing(8)
        self.accent_swatch = QLabel(accent_row)
        self.accent_swatch.setFixedSize(22, 22)
        accent_layout.addWidget(self.accent_swatch)
        self.accent_button = QPushButton("Choose accent", accent_row)
        self.accent_button.setObjectName("Secondary")
        self.accent_button.setFixedHeight(28)
        self.accent_button.clicked.connect(self._pick_accent)
        accent_layout.addWidget(self.accent_button)
        layout.addWidget(_row(frame, "Accent colour", accent_row, "Used for active states and progress"))

        self.density_combo = _combo(frame, [("Comfortable", "comfortable"), ("Compact", "compact")])
        self.density_combo.currentIndexChanged.connect(self._save_appearance)
        layout.addWidget(_row(frame, "Density", self.density_combo, "Spacing of lists and controls"))

        self.radius_slider = _SliderRow(frame, 2, 24, " px")
        self.radius_slider.value_changed.connect(lambda _v: self._save_appearance())
        layout.addWidget(_row(frame, "Corner radius", self.radius_slider))

        self.motion_toggle = ToggleSwitch(frame)
        self.motion_toggle.toggled.connect(lambda _v: self._save_appearance())
        layout.addWidget(
            _row(frame, "Reduce motion", self.motion_toggle, "Disable decorative animation")
        )
        self.layout_.addWidget(frame)

    def _build_playback(self) -> None:
        frame, layout = _section(
            self.content,
            "Playback",
            "libmpv is preferred for frame-accurate seeking, tracks and shaders. "
            "Qt Multimedia is used automatically when libmpv is unavailable.",
        )
        self.prefer_mpv = ToggleSwitch(frame)
        self.prefer_mpv.toggled.connect(lambda _v: self._save_playback())
        layout.addWidget(_row(frame, "Prefer libmpv", self.prefer_mpv, "Falls back gracefully when missing"))

        self.auto_next = ToggleSwitch(frame)
        self.auto_next.toggled.connect(lambda _v: self._save_playback())
        layout.addWidget(_row(frame, "Auto-play next episode", self.auto_next, "Based on filenames in the same folder"))

        self.auto_next_delay = QSpinBox(frame)
        self.auto_next_delay.setRange(0, 30)
        self.auto_next_delay.setSuffix(" s")
        self.auto_next_delay.setFixedHeight(28)
        self.auto_next_delay.valueChanged.connect(lambda _v: self._save_playback())
        layout.addWidget(_row(frame, "Next episode countdown", self.auto_next_delay))

        self.resume_combo = _combo(frame, [("Ask me", "ask"), ("Always resume", "always"), ("Start over", "never")])
        self.resume_combo.currentIndexChanged.connect(lambda _i: self._save_playback())
        layout.addWidget(_row(frame, "Resume behaviour", self.resume_combo))

        self.speed_combo = _combo(
            frame, [(0.5, "0.5×"), (0.75, "0.75×"), (1.0, "1.0×"), (1.25, "1.25×"), (1.5, "1.5×"), (2.0, "2.0×")]
        )
        self.speed_combo.currentIndexChanged.connect(lambda _i: self._save_playback())
        layout.addWidget(_row(frame, "Default speed", self.speed_combo))

        self.hwdec_combo = _combo(
            frame,
            [("Auto safe", "auto-safe"), ("Auto", "auto"), ("Hardware", "hw"), ("Software", "no")],
        )
        self.hwdec_combo.currentIndexChanged.connect(lambda _i: self._save_playback())
        layout.addWidget(_row(frame, "Hardware decoding", self.hwdec_combo, "Restart playback to apply"))

        self.seek_small = QSpinBox(frame)
        self.seek_small.setRange(1, 60)
        self.seek_small.setSuffix(" s")
        self.seek_small.setFixedHeight(28)
        self.seek_small.valueChanged.connect(lambda _v: self._save_playback())
        layout.addWidget(_row(frame, "Small seek step", self.seek_small))

        self.auto_hide = QSpinBox(frame)
        self.auto_hide.setRange(400, 10000)
        self.auto_hide.setSingleStep(100)
        self.auto_hide.setSuffix(" ms")
        self.auto_hide.setFixedHeight(28)
        self.auto_hide.valueChanged.connect(lambda _v: self._save_playback())
        layout.addWidget(_row(frame, "Auto-hide player chrome", self.auto_hide))
        self.layout_.addWidget(frame)

    def _build_audio(self) -> None:
        frame, layout = _section(
            self.content,
            "Audio",
            "The ten-band equalizer writes to the MPV audio filter chain. "
            "Qt Multimedia falls back to the engine's own device output.",
        )
        self.equalizer = EqualizerWidget(frame)
        self.equalizer.changed.connect(self._save_equalizer)
        diagnostics = engine_diagnostics()
        self.equalizer.set_engine_available(bool(diagnostics.get("mpv_available")))
        layout.addWidget(self.equalizer)
        self.layout_.addWidget(frame)

    def _build_subtitles(self) -> None:
        frame, layout = _section(self.content, "Subtitles", "Defaults for new playback sessions.")
        self.sub_size = QSpinBox(frame)
        self.sub_size.setRange(16, 100)
        self.sub_size.setSuffix(" px")
        self.sub_size.setFixedHeight(28)
        self.sub_size.valueChanged.connect(lambda _v: self._save_subtitles())
        layout.addWidget(_row(frame, "Font size", self.sub_size))

        self.sub_position = _SliderRow(frame, 0, 100, "%")
        self.sub_position.value_changed.connect(lambda _v: self._save_subtitles())
        layout.addWidget(_row(frame, "Vertical position", self.sub_position))

        self.sub_delay = QDoubleSpinBox(frame)
        self.sub_delay.setRange(-30.0, 30.0)
        self.sub_delay.setSingleStep(0.1)
        self.sub_delay.setSuffix(" s")
        self.sub_delay.setFixedHeight(28)
        self.sub_delay.valueChanged.connect(lambda _v: self._save_subtitles())
        layout.addWidget(_row(frame, "Delay", self.sub_delay))

        self.sub_bold = ToggleSwitch(frame)
        self.sub_bold.toggled.connect(lambda _v: self._save_subtitles())
        layout.addWidget(_row(frame, "Bold text", self.sub_bold))

        self.sub_visible = ToggleSwitch(frame)
        self.sub_visible.toggled.connect(lambda _v: self._save_subtitles())
        layout.addWidget(_row(frame, "Show subtitles by default", self.sub_visible))

        self.sub_encoding = _combo(frame, [(value, value) for value in SUBTITLE_ENCODINGS])
        self.sub_encoding.currentIndexChanged.connect(lambda _i: self._save_subtitles())
        layout.addWidget(_row(frame, "Text encoding", self.sub_encoding, "Used for external subtitle files"))
        self.layout_.addWidget(frame)

    def _build_library(self) -> None:
        frame, layout = _section(
            self.content,
            "Library",
            "Folders are scanned in the background. Missing files stay visible until removed.",
        )
        self.folder_box = QWidget(frame)
        self.folder_layout = QVBoxLayout(self.folder_box)
        self.folder_layout.setContentsMargins(0, 0, 0, 0)
        self.folder_layout.setSpacing(4)
        layout.addWidget(self.folder_box)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        add = QPushButton("Add folder", frame)
        add.setObjectName("Secondary")
        add.setFixedHeight(28)
        add.setIcon(icon("folder-plus", "#C8C8C8", 14))
        add.clicked.connect(self.add_folder_requested.emit)
        buttons.addWidget(add)
        scan = QPushButton("Scan now", frame)
        scan.setObjectName("Secondary")
        scan.setFixedHeight(28)
        scan.setIcon(icon("refresh", "#C8C8C8", 14))
        scan.clicked.connect(self._scan_all)
        buttons.addWidget(scan)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        self.scan_startup = ToggleSwitch(frame)
        self.scan_startup.toggled.connect(
            lambda _v: self._set("library.scan_on_startup", self.scan_startup.isChecked())
        )
        layout.addWidget(_row(frame, "Scan on startup", self.scan_startup))

        self.show_missing = ToggleSwitch(frame)
        self.show_missing.toggled.connect(
            lambda _v: self._set("library.show_missing", self.show_missing.isChecked())
        )
        layout.addWidget(_row(frame, "Show missing files", self.show_missing))

        layout.addWidget(HLine(frame))
        self.stats_label = QLabel("", frame)
        self.stats_label.setStyleSheet("color:#7A7A7A;font-size:11px;")
        layout.addWidget(self.stats_label)

        danger = QHBoxLayout()
        danger.setSpacing(8)
        clear = QPushButton("Clear history", frame)
        clear.setObjectName("Secondary")
        clear.setFixedHeight(28)
        clear.clicked.connect(self._clear_history)
        danger.addWidget(clear)
        reset = QPushButton("Remove all library records", frame)
        reset.setObjectName("Danger")
        reset.setFixedHeight(28)
        reset.clicked.connect(self._reset_library)
        danger.addWidget(reset)
        danger.addStretch(1)
        layout.addLayout(danger)
        self.layout_.addWidget(frame)

    def _build_shortcuts(self) -> None:
        frame, layout = _section(
            self.content,
            "Shortcuts",
            "Click a field and press a new combination. Changes apply when the player reopens or refreshes.",
        )
        grid = QGridLayout()
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(6)
        for index, (action, label) in enumerate(SHORTCUT_LABELS.items()):
            row = index // 2
            column = (index % 2) * 2
            name = QLabel(label, frame)
            name.setStyleSheet("color:#B8B8B8;font-size:11px;")
            editor = QKeySequenceEdit(frame)
            editor.setFixedHeight(28)
            editor.setMinimumWidth(150)
            editor.setStyleSheet(
                "QKeySequenceEdit{background:#0D0D0D;border:1px solid #1C1C1C;border-radius:6px;"
                "padding:2px 6px;color:#E0E0E0;}"
            )
            editor.editingFinished.connect(lambda a=action: self._save_shortcut(a))
            self._shortcut_edits[action] = editor
            grid.addWidget(name, row, column)
            grid.addWidget(editor, row, column + 1)
        layout.addLayout(grid)
        reset = QPushButton("Reset shortcuts to defaults", frame)
        reset.setObjectName("Ghost")
        reset.clicked.connect(self._reset_shortcuts)
        layout.addWidget(reset, 0, Qt.AlignmentFlag.AlignLeft)
        self.layout_.addWidget(frame)

    def _build_integration(self) -> None:
        frame, layout = _section(
            self.content,
            "Windows integration",
            "Open videos, music, images and documents with Lumora from Explorer. "
            "Windows requires you to confirm the default in Settings.",
        )
        self._assoc_status = QLabel("", frame)
        self._assoc_status.setWordWrap(True)
        self._assoc_status.setStyleSheet("color:#8A8A8A;font-size:11px;")
        layout.addWidget(self._assoc_status)
        buttons = QHBoxLayout()
        default_button = QPushButton("Set as default app…", frame)
        default_button.setObjectName("Primary")
        default_button.setFixedHeight(30)
        default_button.clicked.connect(self._register_associations)
        buttons.addWidget(default_button)
        open_button = QPushButton("Open Default Apps", frame)
        open_button.setObjectName("Secondary")
        open_button.setFixedHeight(30)
        open_button.clicked.connect(self._open_default_apps)
        buttons.addWidget(open_button)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        self._refresh_association_status()
        self.layout_.addWidget(frame)

    def _refresh_association_status(self) -> None:
        if not hasattr(self, "_assoc_status"):
            return
        if associations.is_registered():
            text = (
                "Lumora is listed in Default Apps and the Open with menu for "
                f"{len(associations.supported_extensions())} file types."
            )
        else:
            text = (
                "Lumora is not registered yet. Choose Set as default app… to add it "
                f"for {len(associations.supported_extensions())} file types."
            )
        self._assoc_status.setText(text)

    def _register_associations(self) -> None:
        try:
            associations.register()
        except Exception as exc:  # noqa: BLE001 - report through the UI
            log.exception("Could not register file associations")
            Toast.show_message(self, f"Could not register file associations: {exc}", "alert-circle", 5200)
            return
        self._refresh_association_status()
        Toast.show_message(
            self,
            "Lumora added to Default Apps. Pick Lumora and confirm the file types.",
            "check-circle",
            5200,
        )
        associations.open_default_apps_settings()

    def _open_default_apps(self) -> None:
        if not associations.open_default_apps_settings():
            Toast.show_message(self, "Could not open Windows Default Apps.", "alert-circle")
        self._refresh_association_status()

    def _build_about(self) -> None:
        frame, layout = _section(self.content, "About Lumora", "A quieter way to watch, listen and read.")
        diagnostics = engine_diagnostics()
        engine_label = QLabel(
            f"Playback engine: {diagnostics.get('active_engine', 'unknown')}    ·    "
            f"libmpv: {'available' if diagnostics.get('mpv_available') else 'not installed'}",
            frame,
        )
        engine_label.setStyleSheet("color:#8A8A8A;font-size:11px;")
        layout.addWidget(engine_label)
        detail = QLabel(str(diagnostics.get("detail") or ""), frame)
        detail.setWordWrap(True)
        detail.setStyleSheet("color:#5E5E5E;font-size:10px;")
        layout.addWidget(detail)
        buttons = QHBoxLayout()
        config_btn = QPushButton("Open config folder", frame)
        config_btn.setObjectName("Secondary")
        config_btn.setFixedHeight(28)
        config_btn.clicked.connect(lambda: open_path(config_path().parent))
        buttons.addWidget(config_btn)
        data_btn = QPushButton("Open data folder", frame)
        data_btn.setObjectName("Secondary")
        data_btn.setFixedHeight(28)
        data_btn.clicked.connect(lambda: open_path(data_dir()))
        buttons.addWidget(data_btn)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        self.layout_.addWidget(frame)

    # ------------------------------------------------------------------- state
    def _set(self, key: str, value: Any) -> None:
        if self._syncing:
            return
        try:
            self.config.set(key, value)
        except Exception:
            log.debug("Could not save %s", key, exc_info=True)

    def _load(self) -> None:
        cfg = self.config
        self._syncing = True
        try:
            index = self.preset_combo.findData(str(cfg.get("theme.preset", "onyx")))
            self.preset_combo.setCurrentIndex(max(0, index))
            self._update_swatch()
            index = self.density_combo.findData(str(cfg.get("theme.density", "comfortable")))
            self.density_combo.setCurrentIndex(max(0, index))
            self.radius_slider.set_value(int(cfg.get("theme.corner_radius", 10)))
            self.motion_toggle.setChecked(bool(cfg.get("theme.reduce_motion", False)))

            self.prefer_mpv.setChecked(bool(cfg.get("playback.prefer_mpv", True)))
            self.auto_next.setChecked(bool(cfg.get("playback.auto_next", True)))
            self.auto_next_delay.setValue(int(cfg.get("playback.auto_next_delay", 5)))
            index = self.resume_combo.findData(str(cfg.get("playback.resume_behavior", "ask")))
            self.resume_combo.setCurrentIndex(max(0, index))
            index = self.speed_combo.findData(float(cfg.get("playback.default_speed", 1.0)))
            self.speed_combo.setCurrentIndex(max(0, index))
            index = self.hwdec_combo.findData(str(cfg.get("playback.hwdec", "auto-safe")))
            self.hwdec_combo.setCurrentIndex(max(0, index))
            self.seek_small.setValue(int(cfg.get("playback.seek_small", 5)))
            self.auto_hide.setValue(int(cfg.get("playback.auto_hide_ms", 1500)))

            self.equalizer.set_from_config(
                enabled=bool(cfg.get("audio_eq.enabled", False)),
                preset=str(cfg.get("audio_eq.preset", "Flat")),
                bands=list(cfg.get("audio_eq.bands", [0.0] * 10)),
                preamp=float(cfg.get("audio_eq.preamp", 0.0)),
            )
            self.sub_size.setValue(int(cfg.get("subtitles.font_size", 42)))
            self.sub_position.set_value(int(cfg.get("subtitles.position", 95)))
            self.sub_delay.setValue(float(cfg.get("subtitles.delay", 0.0)))
            self.sub_bold.setChecked(bool(cfg.get("subtitles.bold", False)))
            self.sub_visible.setChecked(bool(cfg.get("subtitles.visible", True)))
            index = self.sub_encoding.findData(str(cfg.get("subtitles.encoding", "UTF-8")))
            self.sub_encoding.setCurrentIndex(max(0, index))

            self.scan_startup.setChecked(bool(cfg.get("library.scan_on_startup", False)))
            self.show_missing.setChecked(bool(cfg.get("library.show_missing", True)))
            for action, editor in self._shortcut_edits.items():
                editor.setKeySequence(QKeySequence(str(cfg.get(f"shortcuts.{action}", DEFAULT_SHORTCUTS[action]))))
        finally:
            self._syncing = False
        self.refresh_library()

    def refresh_library(self) -> None:
        while self.folder_layout.count():
            item = self.folder_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        try:
            folders = self.db.list_folders() if self.db is not None else []
        except Exception:
            folders = []
        if not folders:
            empty = QLabel("No folders added yet.", self.folder_box)
            empty.setStyleSheet("color:#5E5E5E;font-size:11px;")
            self.folder_layout.addWidget(empty)
        for folder in folders[:20]:
            path = str(folder.get("path") or "")
            row = QWidget(self.folder_box)
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 2, 0, 2)
            row_layout.setSpacing(8)
            name = QLabel(f"{short_path(path, 2)}    ·    {int(folder.get('count') or 0)} items", row)
            name.setStyleSheet("color:#A8A8A8;font-size:11px;")
            name.setToolTip(path)
            row_layout.addWidget(name, 1)
            scan = IconButton("refresh", "Scan this folder", size=24, icon_size=13, object_name="IconButton", parent=row)
            scan.clicked.connect(lambda _=False, p=path: self.scan_folder_requested.emit(p))
            row_layout.addWidget(scan)
            remove = IconButton("x", "Remove folder", size=24, icon_size=13, object_name="IconButton", parent=row)
            remove.clicked.connect(lambda _=False, p=path: self._remove_folder(p))
            row_layout.addWidget(remove)
            self.folder_layout.addWidget(row)
        try:
            stats = self.db.stats() if self.db is not None else {}
        except Exception:
            stats = {}
        self.stats_label.setText(
            f"{int(stats.get('total') or 0):,} items  ·  {format_size(stats.get('size'))}  ·  "
            f"{int(stats.get('playlists') or 0)} playlists  ·  {int(stats.get('folders') or 0)} folders"
        )

    # ----------------------------------------------------------------- saving
    def _save_appearance(self) -> None:
        if self._syncing:
            return
        self._set("theme.preset", self.preset_combo.currentData())
        self._set("theme.density", self.density_combo.currentData())
        self._set("theme.corner_radius", self.radius_slider.slider.value())
        self._set("theme.reduce_motion", self.motion_toggle.isChecked())
        self.theme_changed.emit()

    def _pick_accent(self) -> None:
        color = QColorDialog.getColor(QColor(self._accent), self, "Choose accent colour")
        if not color.isValid():
            return
        self._accent = color.name()
        self._update_swatch()
        self._set("theme.accent", self._accent)
        self.theme_changed.emit()

    def _update_swatch(self) -> None:
        self.accent_swatch.setStyleSheet(
            f"background:{self._accent};border-radius:6px;border:1px solid #2A2A2A;"
        )

    def _save_playback(self) -> None:
        if self._syncing:
            return
        self._set("playback.prefer_mpv", self.prefer_mpv.isChecked())
        self._set("playback.auto_next", self.auto_next.isChecked())
        self._set("playback.auto_next_delay", self.auto_next_delay.value())
        self._set("playback.resume_behavior", self.resume_combo.currentData())
        self._set("playback.default_speed", float(self.speed_combo.currentData() or 1.0))
        self._set("playback.hwdec", self.hwdec_combo.currentData())
        self._set("playback.seek_small", self.seek_small.value())
        self._set("playback.auto_hide_ms", self.auto_hide.value())

    def _save_equalizer(self, payload: dict) -> None:
        if self._syncing:
            return
        self._set("audio_eq.enabled", bool(payload.get("enabled", False)))
        self._set("audio_eq.preset", str(payload.get("preset", "Flat")))
        self._set("audio_eq.bands", list(payload.get("bands", [0.0] * 10)))
        self._set("audio_eq.preamp", float(payload.get("preamp", 0.0)))

    def _save_subtitles(self) -> None:
        if self._syncing:
            return
        self._set("subtitles.font_size", self.sub_size.value())
        self._set("subtitles.position", self.sub_position.slider.value())
        self._set("subtitles.delay", round(self.sub_delay.value(), 2))
        self._set("subtitles.bold", self.sub_bold.isChecked())
        self._set("subtitles.visible", self.sub_visible.isChecked())
        self._set("subtitles.encoding", self.sub_encoding.currentData())

    def _save_shortcut(self, action: str) -> None:
        editor = self._shortcut_edits.get(action)
        if editor is None:
            return
        sequence = editor.keySequence().toString(QKeySequence.SequenceFormat.PortableText)
        if not sequence:
            editor.setKeySequence(QKeySequence(str(self.config.get(f"shortcuts.{action}", ""))))
            return
        self._set(f"shortcuts.{action}", sequence)
        self.shortcuts_changed.emit()

    def _reset_shortcuts(self) -> None:
        for action, editor in self._shortcut_edits.items():
            editor.setKeySequence(QKeySequence(DEFAULT_SHORTCUTS[action]))
            self._set(f"shortcuts.{action}", DEFAULT_SHORTCUTS[action])
        self.shortcuts_changed.emit()
        Toast.show_message(self, "Shortcuts reset", "keyboard")

    def _scan_all(self) -> None:
        if self.manager is not None:
            self.manager.scan_all()
        else:
            Toast.show_message(self, "Scanning is unavailable.", "alert-circle")

    def _remove_folder(self, path: str) -> None:
        if self.manager is None:
            return
        if QMessageBox.question(
            self,
            "Remove folder",
            f"Remove this folder from Lumora?\n\n{path}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
        ) != QMessageBox.StandardButton.Yes:
            return
        self.manager.remove_folder(path, remove_records=False)
        self.refresh_library()
        self.library_changed.emit()

    def _clear_history(self) -> None:
        if self.db is None:
            return
        if QMessageBox.question(
            self,
            "Clear history",
            "Clear playback history and resume points? Favorites and playlists stay.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
        ) != QMessageBox.StandardButton.Yes:
            return
        try:
            self.db.clear_history()
        except Exception:
            Toast.show_message(self, "Could not clear history.", "alert-circle")
            return
        Toast.show_message(self, "History cleared", "history")
        self.library_changed.emit()

    def _reset_library(self) -> None:
        if self.db is None:
            return
        if QMessageBox.question(
            self,
            "Remove library records",
            "Remove every media record, playlist and collection? Files on disk are not deleted.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
        ) != QMessageBox.StandardButton.Yes:
            return
        try:
            self.db.reset_library()
        except Exception:
            Toast.show_message(self, "Could not reset the library.", "alert-circle")
            return
        self.refresh_library()
        self.library_changed.emit()
        Toast.show_message(self, "Library reset", "refresh")

    def apply_theme_now(self) -> None:
        self._load()

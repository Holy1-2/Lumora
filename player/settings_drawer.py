"""The player's docked settings drawer.

The drawer sits beside the video rather than over it.  That is deliberate:
libmpv renders into a native child window which would otherwise always sit on
top of any Qt overlay.  A docked panel keeps every control visible and usable.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QEasingCurve, Property, QPropertyAnimation, QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon
from PySide6.QtWidgets import (
    QComboBox,
    QColorDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app.constants import (
    COLOR_PRESETS,
    EQ_PRESETS,
    SUBTITLE_ENCODINGS,
    VIDEO_ASPECTS,
    VIDEO_EFFECTS,
)
from app.icons import icon, pixmap
from player.engine import PlaybackEngine
from player.equalizer import EqualizerWidget
from ui.widgets import IconButton, SegmentedControl, ToggleSwitch

PANEL_WIDTH = 344


def _title(text: str) -> QLabel:
    label = QLabel(text)
    label.setStyleSheet("color:#E9E9E9;font-size:13px;font-weight:650;")
    return label


def _hint(text: str) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setStyleSheet("color:#6E6E6E;font-size:10px;")
    return label


def _row_label(text: str) -> QLabel:
    label = QLabel(text)
    label.setStyleSheet("color:#9A9A9A;font-size:11px;")
    return label


class ValueSlider(QWidget):
    """A labelled slider with a value readout, styled for the drawer."""

    value_changed = Signal(float)

    def __init__(
        self,
        label: str,
        minimum: float,
        maximum: float,
        value: float,
        *,
        factor: float = 1.0,
        step: float = 1.0,
        formatter=None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.factor = factor
        self.step = step
        self.formatter = formatter or (lambda v: f"{v:g}")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(6)
        self.label = _row_label(label)
        head.addWidget(self.label)
        head.addStretch(1)
        self.readout = QLabel(self.formatter(value))
        self.readout.setStyleSheet("color:#CFCFCF;font-size:10px;font-weight:600;")
        head.addWidget(self.readout)
        layout.addLayout(head)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(int(round(minimum / factor)), int(round(maximum / factor)))
        self.slider.setSingleStep(max(1, int(round(step / factor))))
        self.slider.setPageStep(max(1, int(round(step / factor)) * 5))
        self.slider.setValue(int(round(value / factor)))
        self.slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.slider.setCursor(Qt.CursorShape.PointingHandCursor)
        self.slider.valueChanged.connect(self._on_change)
        layout.addWidget(self.slider)

    def _on_change(self, raw: int) -> None:
        value = raw * self.factor
        self.readout.setText(self.formatter(value))
        self.value_changed.emit(value)

    def value(self) -> float:
        return self.slider.value() * self.factor

    def set_value(self, value: float) -> None:
        self.slider.blockSignals(True)
        self.slider.setValue(int(round(value / self.factor)))
        self.slider.blockSignals(False)
        self.readout.setText(self.formatter(self.value()))


class SettingsDrawer(QFrame):
    close_requested = Signal()
    screenshot_requested = Signal()
    subtitle_file_requested = Signal()
    setup_requested = Signal()
    playback_options_changed = Signal()
    subtitles_reloaded = Signal()

    def __init__(
        self,
        config,
        engine: PlaybackEngine,
        surface,
        subtitle_manager,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("Drawer")
        self.config = config
        self.engine = engine
        self.surface = surface
        self.subtitles = subtitle_manager
        self._loading = False
        self._width = 0
        self._animation = QPropertyAnimation(self, b"panelWidth", self)
        self._animation.setDuration(190)
        self._animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._animation.finished.connect(self._on_animation_finished)
        self._closing = False
        self.setMinimumWidth(0)
        self.setMaximumWidth(0)
        self.hide()

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        header = QFrame()
        header.setFixedHeight(48)
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(14, 0, 8, 0)
        header_layout.setSpacing(8)
        header_layout.addWidget(_title("Player settings"))
        header_layout.addStretch(1)
        close_button = IconButton("x", "Close settings", size=28, icon_size=14, color="#8A8A8A", parent=header)
        close_button.clicked.connect(self.close_panel)
        header_layout.addWidget(close_button)
        outer.addWidget(header)

        line = QFrame()
        line.setFixedHeight(1)
        line.setStyleSheet("background:#1C1C1C;")
        outer.addWidget(line)

        self.segmented = SegmentedControl(
            [
                ("audio", "Audio", None),
                ("video", "Video", None),
                ("subtitles", "Subs", None),
                ("playback", "Playback", None),
            ],
            compact=False,
        )
        self.segmented.setStyleSheet(
            self.segmented.styleSheet()
            + "QPushButton#Segment{padding:0px 8px;min-width:56px;}"
        )
        segment_wrap = QWidget()
        segment_layout = QHBoxLayout(segment_wrap)
        segment_layout.setContentsMargins(12, 10, 12, 10)
        segment_layout.addWidget(self.segmented)
        outer.addWidget(segment_wrap)
        self.segmented.changed.connect(self._switch_page)

        self.stack = QStackedWidget()
        outer.addWidget(self.stack, 1)
        self.stack.addWidget(self._build_audio_page())
        self.stack.addWidget(self._build_video_page())
        self.stack.addWidget(self._build_subtitle_page())
        self.stack.addWidget(self._build_playback_page())
        self.refresh()

    # ------------------------------------------------------------- animation
    def _get_width(self) -> int:
        return self._width

    def _set_width(self, width: int) -> None:
        self._width = max(0, int(width))
        self.setFixedWidth(self._width)
        self.setMaximumWidth(self._width)

    panelWidth = Property(int, _get_width, _set_width)

    def is_open(self) -> bool:
        return self._width > 0 and not self._closing

    def open_panel(self) -> None:
        if self.is_open():
            return
        self._closing = False
        self.show()
        self._animation.stop()
        self._animation.setStartValue(self._width)
        self._animation.setEndValue(PANEL_WIDTH)
        self._animation.start()
        self.refresh()

    def close_panel(self) -> None:
        if self._width <= 0:
            self.hide()
            return
        self._closing = True
        self._animation.stop()
        self._animation.setStartValue(self._width)
        self._animation.setEndValue(0)
        self._animation.start()

    def toggle(self) -> None:
        if self.is_open():
            self.close_panel()
        else:
            self.open_panel()

    def _on_animation_finished(self) -> None:
        if self._closing and self._width == 0:
            self.hide()
            self._closing = False
            self.close_requested.emit()

    def _switch_page(self, name: str) -> None:
        index = {"audio": 0, "video": 1, "subtitles": 2, "playback": 3}.get(name, 0)
        self.stack.setCurrentIndex(index)

    # ------------------------------------------------------------- scaffolds
    def _scroll_page(self) -> tuple[QScrollArea, QVBoxLayout]:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(14, 12, 14, 20)
        layout.setSpacing(11)
        scroll.setWidget(body)
        return scroll, layout

    def _combo(self, items: list[str], current: str = "", on_change=None) -> QComboBox:
        combo = QComboBox()
        combo.addItems(items)
        if current:
            index = combo.findText(current)
            if index >= 0:
                combo.setCurrentIndex(index)
        if on_change is not None:
            combo.currentTextChanged.connect(on_change)
        return combo

    def _divider(self) -> QFrame:
        line = QFrame()
        line.setFixedHeight(1)
        line.setStyleSheet("background:#191919;")
        return line

    # --------------------------------------------------------------- audio page
    def _build_audio_page(self) -> QWidget:
        scroll, layout = self._scroll_page()
        self.eq = EqualizerWidget()
        self.eq.changed.connect(self._on_eq_changed)
        layout.addWidget(self.eq)

        layout.addWidget(self._divider())
        layout.addWidget(_title("Output"))
        layout.addWidget(_row_label("Audio device"))
        self.device_combo = QComboBox()
        self.device_combo.setFixedHeight(30)
        self.device_combo.currentIndexChanged.connect(self._on_device_changed)
        layout.addWidget(self.device_combo)
        layout.addWidget(
            _hint(
                "Choose a dedicated output for film or headphones. Device switching "
                "is handled by libmpv when available."
            )
        )
        layout.addStretch(1)
        return scroll

    def _populate_devices(self) -> None:
        self.device_combo.blockSignals(True)
        self.device_combo.clear()
        devices = self.engine.audio_devices() or [( "", "System default")]
        for index, (device_id, label) in enumerate(devices):
            self.device_combo.addItem(label, device_id)
        configured = str(self.config.get("playback.audio_output", ""))
        found = self.device_combo.findData(configured)
        self.device_combo.setCurrentIndex(max(0, found))
        self.device_combo.setEnabled(bool(self.engine.audio_devices()))
        self.device_combo.blockSignals(False)
        try:
            self.engine.set_audio_device(configured)
        except Exception:
            pass

    def _on_device_changed(self, index: int) -> None:
        if self._loading or index < 0:
            return
        device_id = self.device_combo.itemData(index) or ""
        self.config.set("playback.audio_output", str(device_id))
        self.engine.set_audio_device(str(device_id))

    # --------------------------------------------------------------- video page
    def _build_video_page(self) -> QWidget:
        scroll, layout = self._scroll_page()
        layout.addWidget(_title("Picture"))
        layout.addWidget(_row_label("Aspect ratio"))
        self.aspect_combo = self._combo(VIDEO_ASPECTS, self.config.get("video.aspect", "Default"), self._on_aspect)
        layout.addWidget(self.aspect_combo)
        layout.addWidget(_row_label("Colour preset"))
        self.preset_combo = self._combo(list(COLOR_PRESETS.keys()), self.config.get("video.color_preset", "Neutral"), self._on_color_preset)
        layout.addWidget(self.preset_combo)
        layout.addWidget(self._divider())
        layout.addWidget(_title("Adjustments"))
        self.brightness_slider = ValueSlider("Brightness", -100, 100, self.config.get("video.brightness", 0))
        self.contrast_slider = ValueSlider("Contrast", -100, 100, self.config.get("video.contrast", 0))
        self.saturation_slider = ValueSlider("Saturation", -100, 100, self.config.get("video.saturation", 0))
        self.gamma_slider = ValueSlider("Gamma", -100, 100, self.config.get("video.gamma", 0))
        for slider in (self.brightness_slider, self.contrast_slider, self.saturation_slider, self.gamma_slider):
            slider.value_changed.connect(self._on_video_adjust)
            layout.addWidget(slider)
        reset_video = QPushButton("Reset picture")
        reset_video.setObjectName("Secondary")
        reset_video.setCursor(Qt.CursorShape.PointingHandCursor)
        reset_video.clicked.connect(self._reset_video)
        layout.addWidget(reset_video)
        layout.addWidget(self._divider())
        layout.addWidget(_title("Look"))
        layout.addWidget(_row_label("Shader effect"))
        self.effect_combo = self._combo(VIDEO_EFFECTS, self.config.get("video.effect", "None"), self._on_effect)
        layout.addWidget(self.effect_combo)
        self.shader_hint = _hint("GLSL shaders are applied by libmpv.")
        self.shader_hint.setVisible(not self.engine.info.supports_shaders)
        self.effect_combo.setEnabled(self.engine.info.supports_shaders)
        layout.addWidget(self.shader_hint)
        self.deband_toggle = ToggleSwitch()
        self.deband_toggle.setChecked(bool(self.config.get("video.deband", False)))
        self.deband_toggle.toggled.connect(self._on_deband)
        layout.addLayout(self._toggle_row("Deband gradient bands", self.deband_toggle))
        layout.addStretch(1)
        return scroll

    def _toggle_row(self, label: str, toggle: ToggleSwitch) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        row.addWidget(_row_label(label))
        row.addStretch(1)
        row.addWidget(toggle)
        return row

    def _on_aspect(self, value: str) -> None:
        if self._loading:
            return
        self.config.set("video.aspect", value)
        self.engine.set_aspect(value)
        self.surface.set_aspect_mode(value)

    def _on_color_preset(self, name: str) -> None:
        if self._loading or name not in COLOR_PRESETS:
            return
        values = COLOR_PRESETS[name]
        self._loading = True
        self.brightness_slider.set_value(values["brightness"])
        self.contrast_slider.set_value(values["contrast"])
        self.saturation_slider.set_value(values["saturation"])
        self.gamma_slider.set_value(values["gamma"])
        self._loading = False
        self.config.update(
            {
                "video.color_preset": name,
                "video.brightness": values["brightness"],
                "video.contrast": values["contrast"],
                "video.saturation": values["saturation"],
                "video.gamma": values["gamma"],
            }
        )
        self._apply_video_values()

    def _on_video_adjust(self, _value: float = 0.0) -> None:
        if self._loading:
            return
        values = self._video_values()
        self.config.update(
            {
                "video.brightness": values["brightness"],
                "video.contrast": values["contrast"],
                "video.saturation": values["saturation"],
                "video.gamma": values["gamma"],
                "video.color_preset": "Custom",
            }
        )
        self._loading = True
        if self.preset_combo.findText("Custom") < 0:
            self.preset_combo.addItem("Custom")
        self.preset_combo.setCurrentText("Custom")
        self._loading = False
        self.engine.set_video_adjustments(values)

    def _video_values(self) -> dict[str, float]:
        return {
            "brightness": self.brightness_slider.value(),
            "contrast": self.contrast_slider.value(),
            "saturation": self.saturation_slider.value(),
            "gamma": self.gamma_slider.value(),
        }

    def _apply_video_values(self) -> None:
        self.engine.set_video_adjustments(self._video_values())

    def _reset_video(self) -> None:
        self._loading = True
        self.brightness_slider.set_value(0)
        self.contrast_slider.set_value(0)
        self.saturation_slider.set_value(0)
        self.gamma_slider.set_value(0)
        self.preset_combo.setCurrentText("Neutral")
        self.aspect_combo.setCurrentText("Default")
        self.effect_combo.setCurrentText("None")
        self._loading = False
        self.config.update(
            {
                "video.brightness": 0,
                "video.contrast": 0,
                "video.saturation": 0,
                "video.gamma": 0,
                "video.color_preset": "Neutral",
                "video.aspect": "Default",
                "video.effect": "None",
            }
        )
        self.engine.set_video_adjustments(self._video_values())
        self.engine.set_aspect("Default")
        self.engine.set_shader("None")
        self.surface.set_aspect_mode("Default")

    def _on_effect(self, value: str) -> None:
        if self._loading:
            return
        self.config.set("video.effect", value)
        self.engine.set_shader(value)

    def _on_deband(self, checked: bool) -> None:
        if self._loading:
            return
        self.config.set("video.deband", bool(checked))
        self.engine.set_deband(bool(checked))

    # ------------------------------------------------------------ subtitle page
    def _build_subtitle_page(self) -> QWidget:
        scroll, layout = self._scroll_page()
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.addWidget(_title("Subtitles"))
        header.addStretch(1)
        self.subtitle_toggle = ToggleSwitch()
        self.subtitle_toggle.setChecked(True)
        self.subtitle_toggle.toggled.connect(self._on_subtitle_visibility)
        header.addWidget(self.subtitle_toggle)
        layout.addLayout(header)

        layout.addWidget(_row_label("Track"))
        self.track_combo = QComboBox()
        self.track_combo.setFixedHeight(30)
        self.track_combo.currentIndexChanged.connect(self._on_track_changed)
        layout.addWidget(self.track_combo)
        self.load_subtitle_button = QPushButton("Load subtitle file…")
        self.load_subtitle_button.setObjectName("Secondary")
        self.load_subtitle_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.load_subtitle_button.clicked.connect(self.subtitle_file_requested.emit)
        layout.addWidget(self.load_subtitle_button)
        layout.addWidget(self._divider())

        self.delay_slider = ValueSlider(
            "Delay", -30, 30, self.config.get("subtitles.delay", 0.0),
            factor=0.1, step=0.1, formatter=lambda v: f"{v:+.1f}s",
        )
        self.delay_slider.value_changed.connect(self._on_subtitle_delay)
        layout.addWidget(self.delay_slider)
        self.size_slider = ValueSlider(
            "Font size", 16, 100, self.config.get("subtitles.font_size", 42),
            formatter=lambda v: f"{int(v)} px",
        )
        self.size_slider.value_changed.connect(self._on_subtitle_style)
        layout.addWidget(self.size_slider)
        self.position_slider = ValueSlider(
            "Vertical position", 40, 100, self.config.get("subtitles.position", 95),
            formatter=lambda v: f"{int(v)}%",
        )
        self.position_slider.value_changed.connect(self._on_subtitle_style)
        layout.addWidget(self.position_slider)
        self.border_slider = ValueSlider(
            "Outline", 0, 10, self.config.get("subtitles.border_size", 2.0),
            factor=0.5, step=0.5, formatter=lambda v: f"{v:g} px",
        )
        self.border_slider.value_changed.connect(self._on_subtitle_style)
        layout.addWidget(self.border_slider)

        layout.addWidget(_row_label("Typeface"))
        self.font_combo = self._combo(
            list(SUBTITLE_FONTS), self.config.get("subtitles.font_family", "Segoe UI"), self._on_subtitle_style
        )
        layout.addWidget(self.font_combo)
        self.encoding_combo = self._combo(
            SUBTITLE_ENCODINGS, self.config.get("subtitles.encoding", "UTF-8"), self._on_encoding
        )
        layout.addWidget(_row_label("Text encoding"))
        layout.addWidget(self.encoding_combo)

        color_row = QHBoxLayout()
        color_row.setSpacing(8)
        color_row.addWidget(_row_label("Text"))
        self.text_color_button = QPushButton()
        self.text_color_button.setFixedSize(30, 22)
        self.text_color_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.text_color_button.clicked.connect(lambda: self._pick_color("subtitles.color", self.text_color_button))
        color_row.addWidget(self.text_color_button)
        color_row.addStretch(1)
        color_row.addWidget(_row_label("Outline"))
        self.border_color_button = QPushButton()
        self.border_color_button.setFixedSize(30, 22)
        self.border_color_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.border_color_button.clicked.connect(lambda: self._pick_color("subtitles.border_color", self.border_color_button))
        color_row.addWidget(self.border_color_button)
        layout.addLayout(color_row)

        bold_toggle = ToggleSwitch()
        bold_toggle.setChecked(bool(self.config.get("subtitles.bold", False)))
        bold_toggle.toggled.connect(self._on_bold)
        layout.addLayout(self._toggle_row("Bold", bold_toggle))
        layout.addStretch(1)
        self._sync_color_buttons()
        return scroll

    def _on_subtitle_visibility(self, checked: bool) -> None:
        if self._loading:
            return
        self.config.set("subtitles.visible", bool(checked))
        self.subtitles.visible = bool(checked)
        self.surface.set_subtitles_visible(bool(checked))
        self.engine.set_subtitle_visibility(bool(checked))

    def _on_subtitle_delay(self, value: float) -> None:
        if self._loading:
            return
        self.config.set("subtitles.delay", float(value))
        self.subtitles.delay = float(value)
        self.engine.set_subtitle_delay(float(value))

    def _on_subtitle_style(self, _value: Any = None) -> None:
        if self._loading:
            return
        style = {
            "font_size": int(self.size_slider.value()),
            "position": int(self.position_slider.value()),
            "border_size": float(self.border_slider.value()),
            "font_family": self.font_combo.currentText(),
            "color": self.config.get("subtitles.color", "#F5F5F5"),
            "border_color": self.config.get("subtitles.border_color", "#000000"),
            "bold": bool(self.config.get("subtitles.bold", False)),
            "delay": float(self.delay_slider.value()),
        }
        self.config.update(
            {
                "subtitles.font_size": style["font_size"],
                "subtitles.position": style["position"],
                "subtitles.border_size": style["border_size"],
                "subtitles.font_family": style["font_family"],
            }
        )
        self.engine.set_subtitle_style(style)
        self.surface.set_subtitle_style(style)

    def _on_bold(self, checked: bool) -> None:
        if self._loading:
            return
        self.config.set("subtitles.bold", bool(checked))
        self._on_subtitle_style()

    def _on_encoding(self, value: str) -> None:
        if self._loading:
            return
        self.config.set("subtitles.encoding", value)
        self.subtitles.encoding = value
        self.subtitles_reloaded.emit()

    def _pick_color(self, key: str, button: QPushButton) -> None:
        current = QColor(str(self.config.get(key, "#F5F5F5")))
        color = QColorDialog.getColor(current, self, "Choose subtitle colour")
        if not color.isValid():
            return
        self.config.set(key, color.name().upper())
        self._sync_color_buttons()
        self._on_subtitle_style()

    def _sync_color_buttons(self) -> None:
        for key, button in (
            ("subtitles.color", self.text_color_button),
            ("subtitles.border_color", self.border_color_button),
        ):
            color = str(self.config.get(key, "#F5F5F5"))
            border = "#3A3A3A"
            button.setStyleSheet(
                f"background:{color};border:1px solid {border};border-radius:5px;"
            )
            button.setToolTip(color)

    def _on_track_changed(self, index: int) -> None:
        if self._loading or index < 0:
            return
        data = self.track_combo.itemData(index)
        if data is None:
            return
        kind, value = data
        if kind == "off":
            self.engine.set_subtitle_track("no")
            self.subtitles.visible = False
            self.surface.set_subtitles_visible(False)
        elif kind == "embedded":
            self.subtitles.visible = False
            self.surface.set_subtitles_visible(False)
            self.engine.set_subtitle_track(value)
        elif kind == "external":
            if self.engine.info.is_mpv:
                self.engine.add_subtitle_file(str(value))
                self.subtitles.visible = False
                self.surface.set_subtitles_visible(False)
            else:
                self.subtitles.load(str(value))
                self.subtitles.visible = True
                self.surface.set_subtitles_visible(True)
                try:
                    self.engine.set_subtitle_track(-1)
                except Exception:
                    self.engine.set_subtitle_track("no")

    def refresh_tracks(self) -> None:
        self._refresh_tracks()

    def _refresh_tracks(self) -> None:
        self._loading = True
        self.track_combo.clear()
        self.track_combo.addItem("Off", ("off", None))
        tracks = self.engine.subtitle_tracks()
        for track in tracks:
            self.track_combo.addItem(track.label(), ("embedded", track.id))
        for file in self.subtitles.files:
            self.track_combo.addItem(f"External · {file.label}", ("external", file.path))
        selected = -1
        for i in range(self.track_combo.count()):
            data = self.track_combo.itemData(i)
            if not data:
                continue
            kind, value = data
            if kind == "embedded" and any(t.id == value and t.selected for t in tracks):
                selected = i
                break
            if kind == "external" and value == self.subtitles.active_path:
                selected = i
                break
        if selected < 0:
            selected = 0
        self.track_combo.setCurrentIndex(selected)
        self._loading = False

    # ------------------------------------------------------------ playback page
    def _build_playback_page(self) -> QWidget:
        scroll, layout = self._scroll_page()
        layout.addWidget(_title("Up next"))
        self.autonext_toggle = ToggleSwitch()
        self.autonext_toggle.setChecked(bool(self.config.get("playback.auto_next", True)))
        self.autonext_toggle.toggled.connect(self._on_autonext)
        layout.addLayout(self._toggle_row("Auto-play next episode", self.autonext_toggle))
        self.autonext_delay = ValueSlider(
            "Countdown", 0, 30, self.config.get("playback.auto_next_delay", 5),
            formatter=lambda v: f"{int(v)}s",
        )
        self.autonext_delay.value_changed.connect(self._on_autonext_delay)
        layout.addWidget(self.autonext_delay)

        layout.addWidget(self._divider())
        layout.addWidget(_title("Resume"))
        layout.addWidget(_row_label("When reopening a title"))
        self.resume_combo = self._combo(
            ["Ask each time", "Always resume", "Start from beginning"],
            _resume_label(self.config.get("playback.resume_behavior", "ask")),
            self._on_resume,
        )
        layout.addWidget(self.resume_combo)
        self.resume_threshold = ValueSlider(
            "Minimum saved position", 0, 120, self.config.get("playback.resume_threshold", 10),
            formatter=lambda v: f"{int(v)}s",
        )
        self.resume_threshold.value_changed.connect(
            lambda v: self.config.set("playback.resume_threshold", int(v))
        )
        layout.addWidget(self.resume_threshold)

        layout.addWidget(self._divider())
        layout.addWidget(_title("Playback"))
        layout.addWidget(_row_label("Loop"))
        self.loop_combo = self._combo(
            ["Off", "Repeat one", "Repeat all"],
            {"off": "Off", "one": "Repeat one", "all": "Repeat all"}.get(
                self.config.get("playback.default_loop", "off"), "Off"
            ),
            self._on_loop,
        )
        layout.addWidget(self.loop_combo)
        self.shuffle_toggle = ToggleSwitch()
        self.shuffle_toggle.setChecked(bool(self.config.get("playback.default_shuffle", False)))
        self.shuffle_toggle.toggled.connect(self._on_shuffle)
        layout.addLayout(self._toggle_row("Shuffle queue", self.shuffle_toggle))
        layout.addWidget(_row_label("Hardware decoding"))
        self.hwdec_combo = self._combo(
            ["auto-safe", "auto", "no"],
            self.config.get("playback.hwdec", "auto-safe"),
            self._on_hwdec,
        )
        layout.addWidget(self.hwdec_combo)
        self.seek_small = ValueSlider(
            "Short seek", 1, 60, self.config.get("playback.seek_small", 5),
            formatter=lambda v: f"{int(v)}s",
        )
        self.seek_small.value_changed.connect(lambda v: self.config.set("playback.seek_small", int(v)))
        layout.addWidget(self.seek_small)

        capture = QPushButton("Capture screenshot")
        capture.setObjectName("Secondary")
        capture.setIcon(icon("camera", "#B8B8B8", 15))
        capture.setCursor(Qt.CursorShape.PointingHandCursor)
        capture.clicked.connect(self.screenshot_requested.emit)
        layout.addWidget(capture)

        layout.addWidget(self._divider())
        layout.addWidget(_title("Engine"))
        self.engine_label = QLabel()
        self.engine_label.setWordWrap(True)
        self.engine_label.setStyleSheet("color:#8D8D8D;font-size:11px;line-height:1.4;")
        layout.addWidget(self.engine_label)
        self.setup_button = QPushButton("Set up libmpv…")
        self.setup_button.setObjectName("Ghost")
        self.setup_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setup_button.clicked.connect(self.setup_requested.emit)
        layout.addWidget(self.setup_button)
        layout.addStretch(1)
        return scroll

    def _on_autonext(self, checked: bool) -> None:
        if self._loading:
            return
        self.config.set("playback.auto_next", bool(checked))
        self.playback_options_changed.emit()

    def _on_autonext_delay(self, value: float) -> None:
        if self._loading:
            return
        self.config.set("playback.auto_next_delay", int(value))

    def _on_resume(self, label: str) -> None:
        if self._loading:
            return
        mapping = {
            "Ask each time": "ask",
            "Always resume": "always",
            "Start from beginning": "never",
        }
        self.config.set("playback.resume_behavior", mapping.get(label, "ask"))

    def _on_loop(self, label: str) -> None:
        if self._loading:
            return
        mapping = {"Off": "off", "Repeat one": "one", "Repeat all": "all"}
        mode = mapping.get(label, "off")
        self.config.set("playback.default_loop", mode)
        self.engine.set_loop_mode(mode)
        self.playback_options_changed.emit()

    def _on_shuffle(self, checked: bool) -> None:
        if self._loading:
            return
        self.config.set("playback.default_shuffle", bool(checked))
        self.playback_options_changed.emit()

    def _on_hwdec(self, value: str) -> None:
        if self._loading:
            return
        self.config.set("playback.hwdec", value)
        self.engine.set_hwdec(value)

    # ------------------------------------------------------------------- state
    def set_engine(self, engine: PlaybackEngine) -> None:
        self.engine = engine
        self._populate_devices()
        self._refresh_tracks()
        self.shader_hint.setVisible(not engine.info.supports_shaders)
        self.effect_combo.setEnabled(engine.info.supports_shaders)
        self.eq.set_engine_available(engine.info.supports_eq)
        self._update_engine_label()

    def _update_engine_label(self) -> None:
        info = self.engine.info
        self.engine_label.setText(f"{info.display_name}\n{info.detail}")
        self.setup_button.setVisible(not info.is_mpv)

    def refresh(self) -> None:
        self._loading = True
        self._populate_devices()
        self.aspect_combo.setCurrentText(str(self.config.get("video.aspect", "Default")))
        self.preset_combo.setCurrentText(str(self.config.get("video.color_preset", "Neutral")))
        self.effect_combo.setCurrentText(str(self.config.get("video.effect", "None")))
        self.brightness_slider.set_value(float(self.config.get("video.brightness", 0)))
        self.contrast_slider.set_value(float(self.config.get("video.contrast", 0)))
        self.saturation_slider.set_value(float(self.config.get("video.saturation", 0)))
        self.gamma_slider.set_value(float(self.config.get("video.gamma", 0)))
        self.eq.set_from_config(
            enabled=bool(self.config.get("audio_eq.enabled", False)),
            preset=str(self.config.get("audio_eq.preset", "Flat")),
            bands=list(self.config.get("audio_eq.bands", [0.0] * 10)),
            preamp=float(self.config.get("audio_eq.preamp", 0.0)),
        )
        self.eq.set_engine_available(self.engine.info.supports_eq)
        self.engine.set_audio_filters(self.eq.filter_string())
        self.subtitle_toggle.setChecked(bool(self.config.get("subtitles.visible", True)))
        self.delay_slider.set_value(float(self.config.get("subtitles.delay", 0.0)))
        self.size_slider.set_value(float(self.config.get("subtitles.font_size", 42)))
        self.position_slider.set_value(float(self.config.get("subtitles.position", 95)))
        self.border_slider.set_value(float(self.config.get("subtitles.border_size", 2.0)))
        self.font_combo.setCurrentText(str(self.config.get("subtitles.font_family", "Segoe UI")))
        self.encoding_combo.setCurrentText(str(self.config.get("subtitles.encoding", "UTF-8")))
        self._refresh_tracks()
        self.resume_combo.setCurrentText(_resume_label(self.config.get("playback.resume_behavior", "ask")))
        self.autonext_toggle.setChecked(bool(self.config.get("playback.auto_next", True)))
        self.loop_combo.setCurrentText(
            {"off": "Off", "one": "Repeat one", "all": "Repeat all"}.get(
                str(self.config.get("playback.default_loop", "off")), "Off"
            )
        )
        self.shuffle_toggle.setChecked(bool(self.config.get("playback.default_shuffle", False)))
        self.hwdec_combo.setCurrentText(str(self.config.get("playback.hwdec", "auto-safe")))
        self._update_engine_label()
        self._loading = False

    def _on_eq_changed(self, values: dict) -> None:
        if self._loading:
            return
        self.config.update(
            {
                "audio_eq.enabled": bool(values.get("enabled")),
                "audio_eq.preset": str(values.get("preset", "Flat")),
                "audio_eq.bands": list(values.get("bands", [])),
                "audio_eq.preamp": float(values.get("preamp", 0.0)),
            }
        )
        from player.equalizer import build_filter_string

        self.engine.set_audio_filters(
            build_filter_string(
                values.get("bands", []),
                values.get("preamp", 0.0),
                values.get("enabled", False),
            )
        )


SUBTITLE_FONTS = ["Segoe UI", "Inter", "Arial", "Georgia", "Consolas", "Verdana"]


def _resume_label(value: str) -> str:
    return {"ask": "Ask each time", "always": "Always resume", "never": "Start from beginning"}.get(
        value, "Ask each time"
    )

"""Ten-band equalizer UI and the matching libmpv filter graph."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import (
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from app.constants import EQ_FREQUENCIES, EQ_FREQUENCY_LABELS, EQ_PRESETS
from app.icons import pixmap
from app.theme import font
from ui.widgets import ToggleSwitch


def build_filter_string(bands: list[float], preamp: float = 0.0, enabled: bool = True) -> str:
    """Return an mpv ``af`` value, or an empty string when the EQ is off."""
    if not enabled:
        return ""
    safe = [max(-12.0, min(12.0, float(value))) for value in (list(bands) + [0.0] * 10)[:10]]
    if not any(abs(value) > 0.05 for value in safe) and abs(preamp) < 0.05:
        return ""
    filters: list[str] = []
    if abs(preamp) > 0.05:
        filters.append(f"volume={preamp:.1f}dB")
    for frequency, gain in zip(EQ_FREQUENCIES, safe):
        if abs(gain) < 0.05:
            continue
        filters.append(
            f"equalizer=f={frequency}:width_type=o:width=2:g={gain:.1f}"
        )
    if not filters:
        return ""
    return "lavfi=[" + ",".join(filters) + "]"


class EqualizerBand(QWidget):
    value_changed = Signal(int, float)

    def __init__(self, frequency: int, label: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.frequency = frequency
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self.value_label = QLabel("0")
        self.value_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.value_label.setStyleSheet("color:#7E7E7E;font-size:9px;font-weight:600;")
        layout.addWidget(self.value_label)
        self.slider = QSlider(Qt.Orientation.Vertical)
        self.slider.setRange(-120, 120)
        self.slider.setValue(0)
        self.slider.setFixedWidth(20)
        self.slider.setMinimumHeight(96)
        self.slider.setCursor(Qt.CursorShape.PointingHandCursor)
        self.slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.slider.setStyleSheet(
            "QSlider::groove:vertical{width:3px;background:#242424;border-radius:1px;}"
            "QSlider::sub-page:vertical{background:#242424;}"
            "QSlider::add-page:vertical{background:#00D6A3;border-radius:1px;}"
            "QSlider::handle:vertical{background:#F2F2F2;width:11px;height:11px;"
            "margin:0 -4px;border-radius:5px;}"
            "QSlider::handle:vertical:hover{background:#00D6A3;}"
        )
        self.slider.valueChanged.connect(self._on_value)
        layout.addWidget(self.slider, 0, Qt.AlignmentFlag.AlignHCenter)
        self.freq_label = QLabel(label)
        self.freq_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.freq_label.setStyleSheet("color:#5F5F5F;font-size:9px;font-weight:600;")
        layout.addWidget(self.freq_label)

    def _on_value(self, raw: int) -> None:
        gain = raw / 10.0
        self.value_label.setText(f"{gain:+.0f}" if abs(gain) >= 0.05 else "0")
        self.value_label.setStyleSheet(
            "color:#00D6A3;font-size:9px;font-weight:600;"
            if abs(gain) >= 0.05
            else "color:#7E7E7E;font-size:9px;font-weight:600;"
        )
        self.value_changed.emit(self.frequency, gain)

    def set_gain(self, gain: float) -> None:
        self.slider.blockSignals(True)
        self.slider.setValue(int(round(max(-12.0, min(12.0, gain)) * 10)))
        self.slider.blockSignals(False)
        value = self.slider.value() / 10.0
        self.value_label.setText(f"{value:+.0f}" if abs(value) >= 0.05 else "0")
        self.value_label.setStyleSheet(
            "color:#00D6A3;font-size:9px;font-weight:600;"
            if abs(value) >= 0.05
            else "color:#7E7E7E;font-size:9px;font-weight:600;"
        )

    def gain(self) -> float:
        return self.slider.value() / 10.0


class EqualizerWidget(QWidget):
    changed = Signal(dict)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._updating = False
        self._enabled = False
        self._preset = "Flat"
        self._bands = [0.0] * 10
        self._preamp = 0.0

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(12)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)
        icon_label = QLabel()
        icon_label.setPixmap(pixmap("audio-lines", "#8A8A8A", 16))
        icon_label.setFixedSize(16, 16)
        header.addWidget(icon_label)
        title = QLabel("Equalizer")
        title.setStyleSheet("color:#E8E8E8;font-size:12px;font-weight:600;")
        header.addWidget(title)
        header.addStretch(1)
        self.toggle = ToggleSwitch()
        self.toggle.setChecked(False)
        self.toggle.toggled.connect(self._on_toggle)
        header.addWidget(self.toggle)
        outer.addLayout(header)

        self.preset_row = QHBoxLayout()
        self.preset_row.setContentsMargins(0, 0, 0, 0)
        self.preset_row.setSpacing(6)
        self.preset_combo = QComboBox()
        self.preset_combo.addItems(list(EQ_PRESETS.keys()))
        self.preset_combo.setFixedHeight(28)
        self.preset_combo.currentTextChanged.connect(self._on_preset)
        self.preset_row.addWidget(self.preset_combo, 1)
        self.reset_button = QPushButton("Reset")
        self.reset_button.setObjectName("Ghost")
        self.reset_button.setFixedHeight(28)
        self.reset_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reset_button.clicked.connect(self._reset)
        self.preset_row.addWidget(self.reset_button)
        outer.addLayout(self.preset_row)

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(1)
        grid.setVerticalSpacing(0)
        self.band_widgets: list[EqualizerBand] = []
        for column, (frequency, label) in enumerate(zip(EQ_FREQUENCIES, EQ_FREQUENCY_LABELS)):
            band = EqualizerBand(frequency, label)
            band.value_changed.connect(self._on_band)
            grid.addWidget(band, 0, column)
            self.band_widgets.append(band)
        outer.addLayout(grid)

        preamp_row = QHBoxLayout()
        preamp_row.setContentsMargins(0, 0, 0, 0)
        preamp_row.setSpacing(8)
        preamp_label = QLabel("Preamp")
        preamp_label.setStyleSheet("color:#8A8A8A;font-size:11px;")
        preamp_row.addWidget(preamp_label)
        self.preamp_slider = QSlider(Qt.Orientation.Horizontal)
        self.preamp_slider.setRange(-120, 120)
        self.preamp_slider.setValue(0)
        self.preamp_slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.preamp_slider.valueChanged.connect(self._on_preamp)
        preamp_row.addWidget(self.preamp_slider, 1)
        self.preamp_value = QLabel("0 dB")
        self.preamp_value.setFixedWidth(44)
        self.preamp_value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.preamp_value.setStyleSheet("color:#8A8A8A;font-size:10px;")
        preamp_row.addWidget(self.preamp_value)
        outer.addLayout(preamp_row)

        self.engine_note = QLabel(
            "The 10-band EQ is rendered by libmpv. Install it to hear changes."
        )
        self.engine_note.setWordWrap(True)
        self.engine_note.setStyleSheet("color:#6B6B6B;font-size:10px;")
        self.engine_note.hide()
        outer.addWidget(self.engine_note)

        self._sync_enabled_style()
        self.set_from_config(
            enabled=False,
            preset="Flat",
            bands=[0.0] * 10,
            preamp=0.0,
        )

    # ------------------------------------------------------------------ api
    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def preset(self) -> str:
        return self._preset

    @property
    def bands(self) -> list[float]:
        return list(self._bands)

    @property
    def preamp(self) -> float:
        return self._preamp

    def filter_string(self) -> str:
        return build_filter_string(self._bands, self._preamp, self._enabled)

    def set_engine_available(self, available: bool) -> None:
        self.engine_note.setVisible(not available)
        for band in self.band_widgets:
            band.setEnabled(available)
        self.preamp_slider.setEnabled(available)
        self.preset_combo.setEnabled(available)
        self.toggle.setEnabled(available)

    def set_from_config(self, *, enabled: bool, preset: str, bands: list[float], preamp: float) -> None:
        self._updating = True
        self._enabled = bool(enabled)
        self._preset = preset if preset in EQ_PRESETS else "Custom"
        self._bands = [max(-12.0, min(12.0, float(v))) for v in (list(bands) + [0.0] * 10)[:10]]
        self._preamp = max(-12.0, min(12.0, float(preamp)))
        self.toggle.setChecked(self._enabled)
        if self.preset_combo.findText(self._preset) < 0:
            self.preset_combo.addItem(self._preset)
        self.preset_combo.setCurrentText(self._preset)
        for band, gain in zip(self.band_widgets, self._bands):
            band.set_gain(gain)
        self.preamp_slider.blockSignals(True)
        self.preamp_slider.setValue(int(round(self._preamp * 10)))
        self.preamp_slider.blockSignals(False)
        self.preamp_value.setText(_format_db(self._preamp))
        self._sync_enabled_style()
        self._updating = False

    def apply_preset(self, name: str) -> None:
        if name not in EQ_PRESETS:
            return
        self._updating = True
        self._preset = name
        self._bands = [float(v) for v in EQ_PRESETS[name]]
        for band, gain in zip(self.band_widgets, self._bands):
            band.set_gain(gain)
        self.preset_combo.blockSignals(True)
        if self.preset_combo.findText(name) < 0:
            self.preset_combo.addItem(name)
        self.preset_combo.setCurrentText(name)
        self.preset_combo.blockSignals(False)
        if not self._enabled:
            self.toggle.setChecked(True)
        self._updating = False
        self._emit()

    # -------------------------------------------------------------- handlers
    def _on_toggle(self, checked: bool) -> None:
        self._enabled = bool(checked)
        self._sync_enabled_style()
        if not self._updating:
            self._emit()

    def _sync_enabled_style(self) -> None:
        for band in self.band_widgets:
            band.setEnabled(self._enabled)
        self.preamp_slider.setEnabled(self._enabled)
        self.reset_button.setEnabled(self._enabled)

    def _on_band(self, _frequency: int, _gain: float) -> None:
        if self._updating:
            return
        self._bands = [band.gain() for band in self.bands]
        self._preset = _matching_preset(self._bands)
        self.preset_combo.blockSignals(True)
        if self.preset_combo.findText(self._preset) < 0 and self._preset == "Custom":
            self.preset_combo.addItem("Custom")
        self.preset_combo.setCurrentText(self._preset)
        self.preset_combo.blockSignals(False)
        self._emit()

    def _on_preset(self, name: str) -> None:
        if self._updating or name not in EQ_PRESETS:
            return
        self.apply_preset(name)

    def _on_preamp(self, raw: int) -> None:
        self._preamp = raw / 10.0
        self.preamp_value.setText(_format_db(self._preamp))
        if not self._updating:
            self._emit()

    def _reset(self) -> None:
        self.apply_preset("Flat")

    def _emit(self) -> None:
        self.changed.emit(
            {
                "enabled": self._enabled,
                "preset": self._preset,
                "bands": list(self._bands),
                "preamp": self._preamp,
            }
        )


def _format_db(value: float) -> str:
    if abs(value) < 0.05:
        return "0 dB"
    return f"{value:+.1f} dB"


def _matching_preset(bands: list[float]) -> str:
    for name, values in EQ_PRESETS.items():
        if all(abs(a - b) < 0.06 for a, b in zip(bands, values)):
            return name
    return "Custom"

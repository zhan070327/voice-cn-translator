"""Controls for local speech playback in the desktop settings page."""

from PySide6.QtCore import QObject, QSignalBlocker, Qt, Signal
from valorant_translator.ui.signal_glass import Switch
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QSizePolicy, QSlider, QWidget

from valorant_translator.ui.glass import GlassButton
from valorant_translator.ui.texts import tr
from valorant_translator.ui.tokens import INLINE


class TTSSettingsWidget(QObject):
    changed = Signal()

    def __init__(self, settings, form, *, preview):
        super().__init__(form)
        self._settings = settings
        self._voice_id = settings.tts_voice_id
        self._preview = preview

        self.enabled = Switch(tr("tts.enabled"))
        self.enabled.setObjectName("ttsEnabled")
        form.addRow(self.enabled)
        notice = QLabel(tr("tts.experimental_notice"))
        notice.setObjectName("muted")
        notice.setWordWrap(True)
        form.addRow(notice)

        self.voice = QComboBox()
        self.voice.setObjectName("ttsVoice")
        self.voice.setMaximumWidth(460)
        self.voice.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.voice.setMinimumContentsLength(len(tr("tts.unavailable")))
        label = QLabel(tr("tts.voice"))
        label.setMinimumWidth(94)
        label.setBuddy(self.voice)
        form.addRow(label, self.voice)

        self.rate, self.rate_value = self._add_slider(
            form, "ttsRate", "tts.rate", "tts.rate_value", 80, 300, settings.tts_rate
        )
        self.volume, self.volume_value = self._add_slider(
            form, "ttsVolume", "tts.volume", "tts.volume_value", 0, 100, settings.tts_volume
        )

        readout_width = max(self.rate_value.minimumWidth(), self.volume_value.minimumWidth())
        self.rate_value.setMinimumWidth(readout_width)
        self.volume_value.setMinimumWidth(readout_width)

        self.preview = GlassButton(tr("tts.preview"), icon="play")
        self.preview.setObjectName("ttsPreview")
        self.preview.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        form.addRow(self.preview)

        self.enabled.toggled.connect(self.changed)
        self.voice.activated.connect(self._voice_selected)
        self.rate.valueChanged.connect(self.changed)
        self.volume.valueChanged.connect(self.changed)
        self.preview.clicked.connect(self._preview_current)
        self.set_voices(None)

    @staticmethod
    def _add_slider(form, name, title, value_key, minimum, maximum, current):
        field = QWidget()
        row = QHBoxLayout(field)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(INLINE)
        field.setMaximumWidth(460)
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setObjectName(name)
        slider.setProperty("ttsSlider", True)
        slider.setAccessibleName(tr(title))
        slider.setRange(minimum, maximum)
        slider.setValue(current)
        slider.setTracking(False)
        value = QLabel()
        value.setObjectName("muted")
        policy = value.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        value.setSizePolicy(policy)

        def show_value(number):
            value.setText(tr(value_key, value=number))

        value.setMinimumWidth(value.fontMetrics().horizontalAdvance(tr(value_key, value=maximum)))
        value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        show_value(slider.value())
        slider.valueChanged.connect(show_value)
        slider.sliderMoved.connect(show_value)
        row.addWidget(slider, 1)
        row.addWidget(value)
        label = QLabel(tr(title))
        label.setMinimumWidth(94)
        label.setBuddy(slider)
        form.addRow(label, field)
        return slider, value

    def set_voices(self, voices, preferred_id=""):
        """Refresh the display after enumeration or a subtitle language change."""
        self.voice.clear()
        self.voice.setPlaceholderText(tr("tts.loading" if voices is None else "tts.unavailable"))
        for voice in voices or ():
            self.voice.addItem(voice.name, voice.id)
        available = bool(self.voice.count())
        if available:
            index = self.voice.findData(self._voice_id)
            if index < 0:
                index = self.voice.findData(preferred_id)
            self.voice.setCurrentIndex(max(0, index))
        with QSignalBlocker(self.enabled):
            self.enabled.setChecked(available and self._settings.tts_enabled)
        for control in (self.enabled, self.voice, self.rate, self.volume, self.preview):
            control.setEnabled(available)
        self.rate_value.setVisible(available)
        self.volume_value.setVisible(available)

    def apply_to(self, settings):
        if self.voice.count():
            settings.tts_enabled = self.enabled.isChecked()
            settings.tts_voice_id = self._voice_id
            settings.tts_rate = self.rate.value()
            settings.tts_volume = self.volume.value()

    def _voice_selected(self, index):
        self._voice_id = self.voice.itemData(index)
        self.changed.emit()

    def _preview_current(self):
        voice_id = self.voice.currentData()
        if voice_id:
            self._preview(voice_id, self.rate.value(), self.volume.value())

"""Lightweight, event-driven painting for the desktop client."""
from collections import deque
from .material import finish, Glint
from time import monotonic

from PySide6.QtCore import QEasingCurve, QRectF, QSize, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPixmap
from PySide6.QtWidgets import QCheckBox, QGraphicsOpacityEffect, QWidget


class SignalBars(QWidget):
    """A rolling history of input peaks. No synthetic movement or polling."""

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(44)
        self.setMaximumHeight(112)
        self.samples = deque([0.0] * 51, maxlen=51)
        self.last = self.peak = 0.0
        self.reduced = False
        self.low_power = False
        self._reflection = QPixmap(self.samples.maxlen + 2, 9)
        self._halo = QLinearGradient(0, 0, 0, 9)
        for at, color in ((0, "#009b94ff"), (.35, "#ff9b94ff"),
                          (.65, "#ff5eead4"), (1, "#005eead4")):
            self._halo.setColorAt(at, QColor(color))

    def sizeHint(self):
        # QScrollArea budgets the hint before the stretch factor distributes spare space.
        return QSize(240, self.minimumHeight())

    def reset(self):
        self.last = self.peak = 0.0
        if any(self.samples):
            self.samples.clear()
            self.samples.extend([0.0] * self.samples.maxlen)
            self.update()

    def feed(self, level):
        if self.reduced or not self.isVisible() or self.window().isMinimized():
            return
        self.peak = max(self.peak, min(1.0, level))
        now = monotonic()
        if now - self.last < (0.1 if self.low_power else 0.05):
            return
        self.last = now
        if self.peak or any(self.samples):
            self.samples.append(self.peak)
            self.update()
        self.peak = 0.0

    def hideEvent(self, event):
        self.reset()
        super().hideEvent(event)

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, not self.low_power)
            p.setPen(Qt.PenStyle.NoPen)
            fill = QLinearGradient(0, 0, 0, self.height())
            fill.setColorAt(0, QColor("#b7a8ff"))
            fill.setColorAt(0.5, QColor("#78bfff"))
            fill.setColorAt(1, QColor("#5eead4"))
            p.setBrush(fill)
            step = self.width()*.94 / len(self.samples)
            width = min(7, step * 0.51)
            # A soft reflection of actual peaks, with no separate animation loop.
            if not self.low_power and any(self.samples):
                p.save()
                p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                p.setOpacity(.21)
                # Each column reflects an input peak, feathered at both ends.
                glow = self._reflection
                glow.fill(Qt.GlobalColor.transparent)
                with QPainter(glow) as g:
                    for i, sample in enumerate(self.samples):
                        g.setOpacity(sample ** .4)
                        g.fillRect(i+1, 0, 1, 9, self._halo)
                p.drawPixmap(QRectF(self.width()*.03-step, 0, self.width()*.94+2*step,
                                    self.height()), glow, QRectF(glow.rect()))
                p.restore()
            for i, sample in enumerate(self.samples):
                h = 3 + (self.height() - 6) * sample ** 0.5
                fill.setStart(0,(self.height()-h)/2)
                fill.setFinalStop(0,(self.height()+h)/2)
                p.setBrush(fill)
                p.drawRoundedRect(QRectF(self.width()*.03+(i + .5)*step - width/2, (self.height()-h)/2,
                                         width, h), width/2, width/2)


class Switch(QCheckBox):
    """Keep native keyboard, state, text, focus and accessibility semantics."""

    def __init__(self, label):
        super().__init__(label)
        self.glint = Glint(self)
        self.reduced = False
        self.position = 0.0
        self.motion = QVariantAnimation(self)
        self.motion.setDuration(150)
        self.motion.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.motion.valueChanged.connect(self._move)
        self.toggled.connect(self._change)

    def _move(self, value):
        self.position = value
        self.update()

    def _change(self, checked):
        self.motion.stop()
        if self.reduced or not self.isVisible():
            self._move(float(checked))
            return
        self.motion.setStartValue(self.position)
        self.motion.setEndValue(float(checked))
        self.motion.start()

    def set_reduced(self, reduced):
        self.reduced = reduced
        if reduced:
            self._change(self.isChecked())

    def paintEvent(self, event):
        super().paintEvent(event)
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setPen(Qt.PenStyle.NoPen)
            if not self.isEnabled():
                p.setOpacity(.55)
            y = (self.height() - 20) / 2
            p.setBrush(QColor("#5eead4" if self.isChecked() else "#64748b"))
            p.drawRoundedRect(QRectF(3, y, 36, 20), 10, 10)
            finish(p, QRectF(3, y, 36, 20), 10, self.glint.light())
            p.setBrush(QColor("#092039" if self.isChecked() else "#ffffff"))
            x = self.position if self.motion.state() == QVariantAnimation.State.Running else float(self.isChecked())
            p.drawEllipse(QRectF(6 + x*16, y+3, 14, 14))


class CaptionEntrance(QGraphicsOpacityEffect):
    """Translate only the painted caption; never move the overlay or its input region."""

    def __init__(self, parent):
        super().__init__(parent)
        self.motion = QVariantAnimation(self)
        self.motion.setDuration(175)
        self.motion.setStartValue(8.0)
        self.motion.setEndValue(0.0)
        self.motion.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.motion.valueChanged.connect(lambda _: self.update())

    def draw(self, painter):
        painter.save()
        if self.motion.state() == QVariantAnimation.State.Running:
            painter.translate(0, self.motion.currentValue())
        super().draw(painter)
        painter.restore()

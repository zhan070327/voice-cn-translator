"""Small, local Qt paint operations. Never read back the desktop or game."""
from PySide6.QtCore import QEvent, QEasingCurve, QRectF, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QGraphicsBlurEffect, QGraphicsScene


def frost(source, radius):
    """Blur only an undersampled, immutable background, never a widget subtree."""
    scene = QGraphicsScene()
    effect = QGraphicsBlurEffect()
    effect.setBlurRadius(radius)
    effect.setBlurHints(QGraphicsBlurEffect.BlurHint.QualityHint)
    scene.addPixmap(source).setGraphicsEffect(effect)
    result = QPixmap(source.size())
    result.fill(Qt.GlobalColor.transparent)
    with QPainter(result) as p:
        scene.render(p, QRectF(result.rect()), QRectF(source.rect()))
    return result


def finish(p, rect, radius, light=0., *, card=False):
    """Paint a diagonal reflection and a very thin directional rim."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    r = QRectF(rect).adjusted(.65, .65, -.65, -.65)
    sheen = QLinearGradient(r.topLeft(), r.bottomRight())
    strength = 1 if card else .72 + light
    for at, alpha in ((0, 32), (.21, 14), (.39, 3), (.75, 0), (1, 12)):
        sheen.setColorAt(at, QColor(187, 219, 255, round(alpha * strength)))
    rim = QLinearGradient(r.topLeft(), r.bottomRight())
    for at, alpha in ((0, 175), (.26, 65), (.57, 19), (1, 62)):
        rim.setColorAt(at, QColor(220, 242, 255, min(255, round(alpha * strength))))
    p.setPen(QPen(rim, 1.1))
    p.setBrush(sheen)
    p.drawRoundedRect(r, radius, radius)
    p.restore()


class Glint(QVariantAnimation):
    """Finite hover and press transitions for native switches and choices."""
    def __init__(self, owner):
        super().__init__(owner)
        self.setDuration(155)
        self.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.valueChanged.connect(lambda _: owner.update())
        owner.installEventFilter(self)

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind in (QEvent.Type.Leave, QEvent.Type.Hide, QEvent.Type.EnabledChange):
            target = 0.
        elif kind == QEvent.Type.MouseButtonPress:
            target = 1.25
        elif kind in (QEvent.Type.Enter, QEvent.Type.MouseButtonRelease):
            target = .75
        else:
            return False
        self.stop()
        start = self.currentValue() or 0.
        if kind == QEvent.Type.Hide or self.reduced() or not obj.isEnabled():
            self.setStartValue(0.)
            self.setEndValue(0.)
        elif start != target:
            self.setStartValue(start)
            self.setEndValue(target)
            self.start()
        return False

    def reduced(self):
        return getattr(getattr(self.parent().window(), 'settings', None), 'reduce_motion', False)

    def light(self):
        return 0. if self.reduced() else self.currentValue() or 0.

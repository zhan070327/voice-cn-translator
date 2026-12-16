from __future__ import annotations
from valorant_translator.ui.texts import tr
from valorant_translator.ui.signal_glass import CaptionEntrance

import sys
import time
from dataclasses import dataclass

from PySide6.QtCore import QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPalette
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout,
                               QLabel, QSizePolicy, QVBoxLayout, QWidget)

from valorant_translator.config import DEFAULT_CAPTION_FRAME_SCALE, Settings
from valorant_translator.ui import tokens as t
from valorant_translator.ui.fonts import display_style, track_caption
from valorant_translator.ui.glass import GlassButton, accent_ink, glass_fill, rgba


@dataclass(frozen=True)
class Caption:
    translated: str
    original: str
    speaker: str
    expires: float
    reverse: bool
    always_bilingual: bool = False


def overlay_screen_index(saved_index: int, count: int) -> int:
    if type(saved_index) is not int or saved_index < 0:
        return 0
    return min(saved_index, max(0, count - 1))


def caption_frame_geometry(screen: QRect, work_area: QRect, offset: QPoint, scale: int,
                           decorations: QSize) -> QRect:
    """Compute the client size and the global top-left of the window frame."""
    base_width = min(760, max(320, int(work_area.width() * 0.8)))
    base_height = min(160, max(100, int(work_area.height() * 0.2)))
    scaled_width = max(240, round(base_width * scale / DEFAULT_CAPTION_FRAME_SCALE))
    scaled_height = max(80, round(base_height * scale / DEFAULT_CAPTION_FRAME_SCALE))
    width = max(1, min(scaled_width, work_area.width() - decorations.width()))
    height = max(1, min(scaled_height, work_area.height() - decorations.height()))
    requested = screen.topLeft() + offset
    right = work_area.x() + work_area.width() - width - decorations.width()
    bottom = work_area.y() + work_area.height() - height - decorations.height()
    x = max(work_area.x(), min(requested.x(), right))
    y = max(work_area.y(), min(requested.y(), bottom))
    return QRect(x, y, width, height)


class SubtitleOverlay(QWidget):
    position_changed = Signal(int, int, int)

    def __init__(self, settings: Settings):
        flags = (Qt.WindowType.Window if settings.normal_window else
                 Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint |
                 Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus)
        super().__init__(None, flags)
        self.low_power = False
        self.settings = settings
        self.entries: list[Caption] = []
        self.drag_anchor: QPoint | None = None
        self.setWindowTitle(tr("overlay.0001"))
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, not settings.normal_window)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, not settings.normal_window)
        self.setAutoFillBackground(settings.normal_window)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(t.INLINE, t.INLINE, t.INLINE, t.INLINE)
        layout.setSpacing(t.TIGHT)
        layout.setAlignment(Qt.AlignmentFlag.AlignBottom)
        self.rows = [self._row(layout), self._row(layout)]
        self.label = self.rows[-1][3]
        self.resize(760, 140)
        self.apply_settings()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.expire)
        self.timer.start(100)
        self._render()

    def apply_settings(self) -> None:
        self.refresh_theme()
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, self.settings.click_through)
        self._native_click_through(self.settings.click_through)
        self._native_topmost()
        self.apply_frame_geometry()

    def apply_frame_geometry(self) -> None:
        screens = QGuiApplication.screens()
        if screens:
            screen = screens[overlay_screen_index(self.settings.overlay_screen, len(screens))]
            work_area = screen.availableGeometry()
            if not work_area.isEmpty():
                target = caption_frame_geometry(
                    screen.geometry(), work_area, QPoint(self.settings.overlay_x, self.settings.overlay_y),
                    self.settings.caption_frame_scale, self.frameGeometry().size() - self.size(),
                )
                self.setFixedSize(target.size())
                self.move(target.topLeft())
        self._render()

    def _row(self, host):
        panel = QFrame()
        panel.setObjectName("captionCard")
        panel.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        box = QVBoxLayout(panel)
        box.setContentsMargins(t.INLINE, t.TIGHT, t.INLINE, t.TIGHT)
        backing = QFrame()
        backing.setObjectName("captionBacking")
        box.addWidget(backing)
        box = QVBoxLayout(backing)
        box.setContentsMargins(t.INLINE, 0, t.INLINE, 0)
        box.setSpacing(0)
        box.setSpacing(0)
        header = QHBoxLayout()
        badge = QLabel()
        badge.setTextFormat(Qt.TextFormat.PlainText)
        badge.setObjectName("captionBadge")
        header.addWidget(badge)
        header.addStretch()
        copy = GlassButton(tr("overlay.0002"))
        copy.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        copy.setMaximumHeight(t.TITLE)
        copy.clicked.connect(lambda: QApplication.clipboard().setText(copy.property("textToCopy") or ""))
        header.addWidget(copy)
        box.addLayout(header)
        original, translated = QLabel(), QLabel()
        for label in (original, translated):
            label.setWordWrap(True)
            label.setTextFormat(Qt.TextFormat.PlainText)
            box.addWidget(label)
        original.setObjectName("captionOriginal")
        translated.setObjectName("captionTranslation")
        opacity = CaptionEntrance(panel)
        panel.setGraphicsEffect(opacity)
        host.addWidget(panel)
        return panel, badge, original, translated, copy, opacity

    def refresh_theme(self) -> None:
        # Preserve the released in-game contrast independently of the desktop palette.
        skin = t.skin_for(self.settings.game)
        if self.settings.game == "valorant":
            skin = t.Skin("#111214", "#232328", skin.accent, skin.light_origin)
        if self.settings.normal_window:
            palette = self.palette()
            palette.setColor(QPalette.ColorRole.Window, QColor(skin.background))
            self.setPalette(palette)
        colors = t.CAPTION_PALETTES.get(self.settings.caption_theme)
        if colors is None:
            colors = t.CaptionPalette(skin.background, skin.panel, t.TEXT, t.MUTED, t.EDGE,
                                      accent_ink(self.settings.accent))
        alpha = max(0, min(255, round(self.settings.overlay_opacity * 2.55)))
        # Never sample a game window. Keep an opaque reading surface for
        # high contrast and preserve the historical opacity endpoints.
        backing = colors.background
        if 0 < alpha < 255 and self.settings.caption_theme not in ("high_contrast", "light"):
            base = rgba(colors.background, 166 + round(alpha * .2))
            shine = rgba(colors.panel, 191 + round(alpha * .2))
            backing = (f"qlineargradient(x1:0,y1:0,x2:.82,y2:1,stop:0 {shine},"
                       f"stop:.36 {base},stop:.84 {base},stop:1 {shine})")
        display = display_style()
        style = f"""
            QFrame#captionCard {{ background: {glass_fill(colors.panel, alpha) if alpha else "transparent"};
                border: 1px solid {rgba(colors.muted, t.GLASS_RIM_ALPHA)};
                border-top-color: {rgba(colors.muted, t.GLASS_HIGHLIGHT_ALPHA)};
                border-left-color: {colors.accent}; border-radius: {t.RADIUS}px; }}
            QFrame#captionBacking {{ background: {backing}; border-radius: {t.CONTROL_RADIUS}px; }}
            QLabel {{ font-family: "{t.BODY_FONT}"; background: transparent; color: {colors.muted};
                font-size: {t.CAPTION}px; }}
            QLabel#captionTranslation {{ color: {colors.text}; {display}
                font-size: {self.settings.font_size}px; }}
            QPushButton {{ background: {colors.panel}; color: {colors.text}; border: 1px solid {colors.edge};
                border-radius: {t.CONTROL_RADIUS}px; font-size: {t.CAPTION}px; }}
            QPushButton:hover {{ border-color: {colors.muted}; }}
        """
        for panel, badge, _, _, _, _ in self.rows:
            panel.setStyleSheet(style)
            track_caption(badge)
        self._render()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.apply_frame_geometry()
        self._native_click_through(self.settings.click_through)
        self._native_topmost()

    def _native_topmost(self) -> None:
        if sys.platform != "win32" or self.settings.normal_window:
            return
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int,
                                       ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
        user32.SetWindowPos.restype = wintypes.BOOL
        # Ordinary Windows topmost window; no game process hooks or injection.
        user32.SetWindowPos(int(self.winId()), -1, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)

    def _native_click_through(self, enabled: bool) -> None:
        if sys.platform != "win32" or self.settings.normal_window:
            return
        import ctypes
        from ctypes import wintypes
        hwnd = int(self.winId())
        user32 = ctypes.windll.user32
        user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.GetWindowLongW.restype = ctypes.c_long
        user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
        user32.SetWindowLongW.restype = ctypes.c_long
        GWL_EXSTYLE, WS_EX_TRANSPARENT, WS_EX_LAYERED = -20, 0x20, 0x80000
        style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE,
                              (style | WS_EX_TRANSPARENT | WS_EX_LAYERED) if enabled else (style & ~WS_EX_TRANSPARENT))

    def add_subtitle(self, chinese: str, original: str = "", duration: float | None = None,
                     *, speaker: str = tr("overlay.0003"), reverse: bool = False,
                     always_bilingual: bool = False) -> None:
        deadline = time.monotonic() + (self.settings.subtitle_seconds if duration is None else duration)
        self.entries = [*self.entries, Caption(chinese, original, speaker, deadline, reverse,
                                               always_bilingual)][-2:]
        self._render()
        effect = self.rows[-1][-1]
        effect.motion.stop()
        if self.isVisible() and not self.settings.reduce_motion and not self.low_power and self.settings.compute_device != "cpu":
            effect.motion.start()

    def expire(self) -> None:
        now = time.monotonic()
        if not self.entries or all(entry.expires - now > 0.6 for entry in self.entries):
            return
        self.entries = [entry for entry in self.entries if entry.expires > now]
        self._render()

    def _render(self) -> None:
        if not self.entries:
            for panel, *_ in self.rows:
                panel.hide()
            self.label.clear()
            return
        available = max(75, self.height() - 18)
        entries = self.entries
        # Reserve one card when a large user font cannot fit two captions.
        if len(entries) == 2 and 2 * (self.settings.font_size + 38) > available:
            entries = entries[-1:]
        paired = [None] * (len(self.rows) - len(entries)) + entries
        for row, entry in zip(self.rows, paired):
            panel, badge, original, label, copy, opacity = row
            if self.settings.reduce_motion or entry is None:
                opacity.motion.stop()
            panel.setVisible(entry is not None)
            if entry is None:
                continue
            badge.setText(entry.speaker)
            original.setText(entry.original if self.settings.show_original or entry.reverse or entry.always_bilingual else "")
            original.setVisible(bool(original.text()))
            if original.isVisibleTo(panel):
                original.setText(original.fontMetrics().elidedText(
                    original.text(), Qt.TextElideMode.ElideRight, max(120, self.width() - 65)))
            label.setText(label.fontMetrics().elidedText(
                entry.translated, Qt.TextElideMode.ElideRight, max(120, self.width() - 65)))
            label.setToolTip(entry.translated)
            copy.setProperty("textToCopy", entry.translated)
            copy.setVisible(entry.reverse and not self.settings.click_through)
            opacity.setOpacity(1.0 if self.settings.reduce_motion else
                               max(0.0, min(1.0, (entry.expires - time.monotonic()) / 0.6)))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and not self.settings.click_through:
            self.drag_anchor = event.globalPosition().toPoint() - self.pos()

    def mouseMoveEvent(self, event):
        if self.drag_anchor is not None and not self.settings.click_through:
            self.move(event.globalPosition().toPoint() - self.drag_anchor)

    def mouseReleaseEvent(self, event):
        if self.drag_anchor is not None and not self.settings.click_through:
            for index, screen in enumerate(QGuiApplication.screens()):
                if screen.geometry().contains(self.frameGeometry().center()):
                    self.settings.overlay_screen = index
                    self.settings.overlay_x = self.x() - screen.geometry().x()
                    self.settings.overlay_y = self.y() - screen.geometry().y()
                    self.settings.save()
                    self.position_changed.emit(index, self.settings.overlay_x, self.settings.overlay_y)
                    break
            self.apply_frame_geometry()
        self.drag_anchor = None

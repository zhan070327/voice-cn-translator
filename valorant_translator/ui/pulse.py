"""Pulse client shell. The compact controls delegate to the existing settings editors."""
from pathlib import Path
from . import tokens
from .material import frost, finish, Glint

from PySide6.QtCore import Qt, QSignalBlocker, QRectF
from PySide6.QtGui import QPainter, QPainterPath, QPixmap, QColor, QPen, QRadialGradient
from PySide6.QtWidgets import (QWidget, QLabel, QFrame, QComboBox, QHBoxLayout, QVBoxLayout,
                               QStackedWidget, QScrollArea, QSlider, QCheckBox, QSizePolicy)
from valorant_translator.ui.glass import GlassButton
from valorant_translator.ui.icons import LineIcon
from valorant_translator.ui.signal_glass import Switch, CaptionEntrance
from valorant_translator.ui.texts import language, tr
from valorant_translator.translation.glossary import GAMES
from valorant_translator.version import APP_VERSION

ROOT = Path(__file__).resolve().parents[2]
ALIGN = Qt.AlignmentFlag
TITLES = [('快速开始','Start'),('字幕设置','Captions'),('模式与模型','Models'),
          ('语音与播报','Speech'),('词库与历史','History'),('快捷键','Keys'),
          ('外观与偏好','Appearance'),('关于与更新','Updates')]


def txt(zh, en):
    return en if language() == 'en' else zh


def box(parent, horizontal=False, pad=0, gap=0):
    layout = (QHBoxLayout if horizontal else QVBoxLayout)(parent)
    layout.setContentsMargins(pad, pad, pad, pad)
    layout.setSpacing(gap)
    return layout


def label(text, name=''):
    q = QLabel(text)
    q.setTextFormat(Qt.TextFormat.PlainText)
    q.setObjectName(name)
    return q


class Canvas(QWidget):
    def paintEvent(self, event):
        # The soft backdrop is shared by all translucent panes. Cache at 1/6 scale.
        low = self.window().signal_bars.low_power
        key = (self.size(), low)
        if getattr(self, "_sky_key", None) != key:
            self._sky_key = key
            sky = QPixmap(max(1, self.width()//6), max(1, self.height()//6))
            sky.fill(QColor("#07101b"))
            with QPainter(sky) as p:
                for x,y,shade,size in ((.15,.6,"#114457",.51),(.90,.20,"#37305d",.56)):
                    gradient = QRadialGradient(sky.width()*x,sky.height()*y,sky.width()*size)
                    gradient.setColorAt(0,QColor(shade))
                    gradient.setColorAt(1,QColor(0,0,0,0))
                    p.fillRect(sky.rect(),gradient)
            # Expand once. A level event only needs a clipped blit of this surface.
            self._sky = QPixmap(self.size())
            self._sky.fill(QColor("#07101b"))
            with QPainter(self._sky) as p:
                p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                p.drawPixmap(self.rect(), sky if low else frost(sky, 8))
        with QPainter(self) as painter:
            painter.drawPixmap(event.rect(), self._sky, event.rect())


class Pane(QFrame):
    def __init__(self, radius):
        super().__init__()
        self.radius = radius

    def paintEvent(self, event):
        super().paintEvent(event)
        with QPainter(self) as p:
            if self.objectName() != "captionWell" or self.window().settings.overlay_opacity:
                finish(p, self.rect(), self.radius, card=True)
            if self.objectName() != "pulseFrame":
                return
            w = self.window()
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setBrush(Qt.BrushStyle.NoBrush)
            for child in (w.right, w.hero, w.scene):
                if not child.isVisible():
                    continue
                r = QRectF(child.rect()).translated(child.mapTo(self, child.rect().topLeft()))
                if r.adjusted(20,20,-20,-20).contains(QRectF(event.rect())):
                    continue
                if not r.adjusted(-10,-10,10,16).intersects(QRectF(event.rect())):
                    continue
                for i in range(1, 11):
                    p.setPen(QPen(QColor(0, 5, 16, 25 - 2*i), 2))
                    p.drawRoundedRect(r.adjusted(-i, -i*.4, i, i*1.45), 19+i, 19+i)


class Scene(QWidget):
    def __init__(self):
        super().__init__()
        self.haze = None
        self.source = QPixmap(str(ROOT/'assets/pulse-scene.png'))
        self.setMinimumHeight(150)
        self.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Ignored)

    def paintEvent(self, event):
        if self.source.isNull():
            return
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            clip = QPainterPath()
            clip.addRoundedRect(QRectF(self.rect()),18,18)
            p.setClipPath(clip)
            f = max(self.width()/self.source.width(),self.height()/self.source.height())
            w,h = self.source.width()*f,self.source.height()*f
            target = QRectF((self.width()-w)/2,(self.height()-h)/2,w,h)
            p.drawPixmap(target,self.source,QRectF(self.source.rect()))
            window = self.window()
            if not window.signal_bars.low_power and window.settings.overlay_opacity:
                if self.haze is None:
                    self.haze = frost(self.source.scaledToWidth(360, Qt.TransformationMode.SmoothTransformation), 12)
                mask = QPainterPath()
                mask.addRoundedRect(QRectF(window.well.geometry()), 12, 12)
                p.save()
                p.setClipPath(mask, Qt.ClipOperation.IntersectClip)
                p.drawPixmap(target,self.haze,QRectF(self.haze.rect()))
                p.restore()
            finish(p, self.rect(), 18, card=True)


class Choice(QComboBox):
    def __init__(self):
        super().__init__()
        self.glint = Glint(self)

    def paintEvent(self, event):
        super().paintEvent(event)
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            finish(p, self.rect(), 10, self.glint.light())
            p.setPen(QPen(QColor("#c1cfdf"), 1.5))
            x,y = self.width()-14,self.height()//2
            p.drawLine(x-4,y-2,x,y+2)
            p.drawLine(x,y+2,x+4,y-2)


class RightPanel(QStackedWidget):
    def __init__(self, w):
        super().__init__()
        self.w = w
        self.bindings = []
        self.setObjectName('rightPanel')
        self.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Ignored)
        self.build()
        self.sync()

    def paintEvent(self, event):
        super().paintEvent(event)
        with QPainter(self) as p:
            finish(p, self.rect(), 20, card=True)

    def page(self, hint=''):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        body.setObjectName('pageBody')
        scroll.setWidget(body)
        self.addWidget(scroll)
        self.col = box(body,pad=16)
        self.col.setAlignment(ALIGN.AlignTop)
        self.col.addWidget(label(txt(*TITLES[self.count()-1]),'panelTitle'))
        if hint:
            self.note(hint)
            self.col.addSpacing(14)

    def note(self, text):
        line = label(text,'note')
        line.setWordWrap(True)
        self.col.addWidget(line)
        return line

    def action(self, text, callback, name='panelAction'):
        self.col.addSpacing(12)
        b = GlassButton(text)
        b.setObjectName(name)
        b.clicked.connect(lambda:callback())
        self.col.addWidget(b)
        return b

    def row(self, text, control, output=None):
        row = QFrame()
        row.setObjectName('field')
        layout = box(row,True,gap=10)
        caption = label(text)
        caption.setWordWrap(True)
        layout.addWidget(caption)
        layout.setStretch(0, 1)
        control.setAccessibleName(text)
        layout.addWidget(control)
        if output:
            layout.addWidget(output)
        self.col.addWidget(row)

    def field(self, text, source, activate=None):
        output = None
        if isinstance(source,QComboBox):
            mirror = Choice()
            mirror.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            mirror.setModel(source.model())
            source.model().modelReset.connect(self.sync)
            mirror.setMinimumWidth(169)
            if source is self.w.device_combo:
                mirror.setPlaceholderText(txt('未选择播放设备','No playback device'))
            mirror.setMaximumWidth(188)
            def choose(index):
                if activate:
                    activate(index)
                else:
                    source.setCurrentIndex(index)
                    source.activated.emit(index)
            mirror.activated.connect(choose)
            mirror.activated.connect(lambda _:self.sync())
            source.currentIndexChanged.connect(self.sync)
        elif isinstance(source,QCheckBox):
            mirror = Switch('')
            mirror.clicked.connect(lambda _:source.click())
            source.toggled.connect(self.sync)
        else:
            mirror = QSlider(Qt.Orientation.Horizontal)
            mirror.setRange(source.minimum(),source.maximum())
            mirror.setFixedWidth(132)
            output = label('')
            output.setMinimumWidth(38)
            mirror.valueChanged.connect(source.setValue)
            source.valueChanged.connect(self.sync)
        self.bindings.append((source,mirror,output))
        self.row(text,mirror,output)
        return mirror

    def style_scene(self):
        w = self.w
        size = w.font_spin.value()
        opacity = w.opacity_spin.value()
        scale = w.caption_frame_scale_spin.value()
        width = min(int(w.width()*.43),max(260,int(w.width()*.212*scale/100)))
        if not w.chinese_label.isHidden() and (not w.previous_caption.isHidden() or
                w.chinese_label.heightForWidth(width - 21) > 2 * w.chinese_label.fontMetrics().height() or
                w.original_label.heightForWidth(width - 21) > 2 * w.original_label.fontMetrics().height()):
            # Give wrapped speech the whole preview before it can displace the controls.
            width = max(width, int(w.width() * .49))
        # Let Qt reserve the wrapped captions' height before sizing the meter.
        stacked = not w.previous_caption.isHidden()
        if stacked != (w.hero.minimumHeight() == 0):
            pad = tokens.INLINE if stacked else 20
            w.quick_column.setSpacing(tokens.INLINE if stacked else 18)
            w.hero.layout().setContentsMargins(20, pad, 20, pad)
            w.hero.setMinimumHeight(0 if stacked else 219)
            w.hero.setMaximumHeight(183 if stacked else 219)
        w.well.setFixedWidth(width)
        style = (f"#captionWell {{background:rgba(5,10,20,{int(opacity*2.55)});}}"
                 f"#captionWell #translation {{font-size:{size}px;}}")
        if w.well.styleSheet() != style:
            w.well.setStyleSheet(style)

    def sync(self,*_):
        self.style_scene()
        self.w.mode_title.setText(GAMES[self.w.settings.game]+"　 /　 "+self.w.speed_combo.currentText()+txt('模式',''))
        self.w.motion_button.setText(txt("动效关闭","Motion off") if self.w.settings.reduce_motion else txt("动效开启","Motion on"))
        for src,dst,out in self.bindings:
            with QSignalBlocker(dst):
                dst.setEnabled(src.isEnabled())
                if isinstance(src,QComboBox):
                    if src is self.w.tts_settings.voice:
                        dst.setPlaceholderText(src.placeholderText())
                    dst.setCurrentIndex(src.currentIndex())
                    dst.setToolTip(src.currentText())
                elif isinstance(src,QCheckBox):
                    dst.setChecked(src.isChecked())
                else:
                    dst.setValue(src.value())
                    out.setText(str(src.value())+('%' if src in (self.w.opacity_spin,self.w.caption_frame_scale_spin) else ''))
        if hasattr(self,'game'):
            self.game.setCurrentIndex(self.game.findData(self.w.settings.game))
        if hasattr(self,'keys'):
            self.keys.setText(self.w.hotkey_edit.text()+'   /   '+self.w.ptt_hotkey_edit.text())

    def build(self):
        w=self.w
        self.page(txt('选择游戏和语言后，点「开始翻译」。','Select a game and languages, then start translation.'))
        self.game=Choice()
        self.game.setMinimumWidth(126)
        for key,title in GAMES.items():
            self.game.addItem(title,key)
        self.game.activated.connect(lambda i:w.game_group.buttons()[w.game_keys.index(self.game.itemData(i))].click())
        self.row(txt('游戏词库','Game'),self.game)
        self.field(tr('app.0059'),w.language_combo)
        self.field(txt('翻译为','Translate to'),w.target_language_combo)
        self.field(txt('播放设备','Playback'),w.device_combo)
        self.field(txt('仅队友语音','Teammates only'),w.glossary_checks['teammate_only'])
        self.action(txt('更多设置　＋','More settings　+'),lambda:w._open_control('device_combo'),'more')
        self.action(txt('设备与分流','Audio routing'),w.routing_button.click)
        self.page(txt('调节样式，左侧场景同步显示字幕示意。','Preview caption styling in the scene.'))
        self.field(txt('字号','Font size'),w.font_spin)
        self.field(tr('app.0086'),w.opacity_spin)
        self.field(txt('显示原文','Original text'),w.original_check)
        self.field(tr('app.caption_theme'),w.caption_theme_combo)
        self.field(txt('字幕框缩放','Frame scale'),w.caption_frame_scale_spin)
        self.field(tr('app.0093'),w.duration_spin)
        self.action(txt('更多设置　＋','More settings　+'),lambda:w._open_control('font_spin'),'more')
        self.action(tr('app.0028'),w.test_button.click)
        self.page(txt('极速使用在线模型，平衡和精准使用本地模型。','Online in Extreme mode, local in Balanced and Precise.'))
        self.field(txt('翻译模式','Mode'),w.speed_combo,w._select_speed_mode)
        self.field(tr('app.0060'),w.model_combo)
        self.field(tr('app.0067'),w.compute_combo)
        self.field(tr('app.0068'),w.fast_check)
        self.field(tr('engine.provider'),w.provider_combo)
        self.action(txt('更多设置　＋','More settings　+'),lambda:w._open_control('speed_combo'),'more')
        self.action(txt('模型管理','Manage models'),lambda:w._open_control('download_button'))
        self.page(tr('tts.experimental_notice'))
        t=w.tts_settings
        self.field(txt('语音播报','Read aloud'),t.enabled)
        self.field(tr('tts.voice'),t.voice)
        self.field(tr('tts.rate'),t.rate)
        self.field(tr('tts.volume'),t.volume)
        self.field(tr('app.0071'),w.mic_combo)
        self.action(txt('播报设置与试音','Speech settings'),lambda:w._open_control('tts_toggle'))
        self.action(txt('语音检测与超时','Detection and timeout'),lambda:w._open_control('advanced_button'))
        self.page()
        for key,check in w.glossary_checks.items():
            self.field(check.text().split('（')[0],check)
        self.field(txt('保存翻译历史','Save history'),w.history_check)
        self.glossary_action=self.action(txt('管理词库','Glossaries'),lambda:w._open_control('add_term_button'))
        self.history_action=self.action(tr('app.0129'),lambda:w._navigate(w.tabs.indexOf(w.history_page)))
        self.page()
        self.field(tr('app.hotkey_preset'),w.hotkey_preset,w._select_hotkey_preset)
        self.field(tr('app.hotkey_profiles'),w.hotkey_profile,w._select_hotkey_profile)
        self.keys=self.note('')
        self.action(txt('编辑快捷键与方案','Edit shortcuts'),lambda:w._open_control('hotkey_edit'))
        self.page()
        self.field(tr('app.reduce_motion'),w.reduce_motion_check)
        self.field(tr('app.ui_language'),w.ui_language_combo)
        self.field(tr('app.0096'),w.background_combo)
        self.action(tr('app.0091'),w._choose_accent)
        self.action(tr('app.0097'),w.background_color_button.click)
        self.action(tr('app.0098'),w.theme_reset_button.click)
        self.action(tr('app.runtime_page'),lambda:w._navigate(w.tabs.indexOf(w.runtime_page)))
        self.page()
        logo=label('')
        logo.setPixmap(w.windowIcon().pixmap(44,44))
        self.row(tr('app.0001'),logo)
        self.note(txt('当前版本　','Version　')+APP_VERSION)
        self.col.addSpacing(12)
        row=box(None,True,gap=10)
        w.update_icon=LineIcon('refresh',accented=True)
        row.addWidget(w.update_icon)
        w.check_now=GlassButton(tr('app.0054'))
        w.check_now.clicked.connect(w._check_update)
        row.addWidget(w.check_now,1)
        self.col.addLayout(row)
        self.col.addSpacing(10)
        w.update_status=self.note(txt('尚未检查','Not checked'))
        w.install_now=self.action('',w._confirm_update)
        w.install_now.hide()
        self.col.addWidget(w.update_strip)
        self.col.addSpacing(12)
        self.col.addWidget(label(txt('更新日志','Release notes'),'heading'))
        try:
            title, zh, en = (ROOT / "release_notes.txt").read_text("utf-8").strip().split("\n\n")
            if title != f"SameFreq {APP_VERSION}":
                raise ValueError("Release notes version mismatch")
            for line in txt(zh, en).splitlines():
                self.note("•  " + line)
        except (OSError, ValueError):
            self.note(txt('本版日志暂未收录','No notes bundled for this build'))
        self.col.addSpacing(12)
        site=QLabel('<a style="color:#5eead4" href="https://samefreq.cn/">samefreq.cn</a>　 ·　 QQ 2184346237')
        site.setOpenExternalLinks(True)
        self.col.addWidget(site)

STYLE = """
#pulseFrame {background:rgba(14,28,47,155);border:1px solid #536072;border-radius:30px}
#pulseFrame QLabel {color:#f3f6ff;font-size:15px;background:transparent;border:none;padding:0}
#pulseFrame #brand {font-size:20px;font-weight:800}
#pulseFrame #guide {background:transparent;border:none;color:#bfcedf;padding:0 4px}
#nav QPushButton {background:transparent;color:#c8d5e7;border:1px solid transparent;border-radius:11px;font-size:14px;font-weight:600;padding:0 10px;min-height:40px;max-height:40px}
#nav QPushButton:checked,#nav QPushButton:hover,#pulseFrame #motion {background:#1c2a3d;border:1px solid #405063;color:#66f4e1}
#nav QPushButton:focus {border-color:#99afff}
#pulseFrame #motion {color:white;border-radius:11px;padding:0 13px;min-height:38px;max-height:38px;font-size:14px}
#pulseFrame #modeTitle {font-weight:600}
#pulseFrame #meter {background:qradialgradient(cx:.5,cy:.48,radius:.56,fx:.5,fy:.48,stop:0 rgba(21,57,70,172),stop:1 rgba(12,27,45,150));border:1px solid #234859;border-radius:20px}
#meter #statValue {font-weight:700;font-size:18px}
#meter #primary,#meter #end {border:none;border-radius:12px;min-height:51px;font-size:16px;font-weight:700;padding:0 20px;color:#08232d;background:#5eead4}
#meter #end {background:#ffe6db;color:#62272c}
#pulseFrame #demo {padding:6px 10px;background:#0a1426;border-radius:7px;font-size:12px}
#pulseFrame #captionWell {background:rgba(5,10,20,190);border:none;border-left:3px solid #5eead4;border-radius:12px}
#captionWell #sourceLine {color:white;font-size:17px}
#captionWell #translation {color:white;font-size:27px;font-weight:700}
#pulseFrame #rightPanel {background:rgba(14,24,43,164);border:1px solid #334154;border-radius:20px}
#rightPanel #panelTitle {font-size:23px;font-weight:700;padding-bottom:9px}
#rightPanel #note,#pulseFrame #footer {font-size:13px;color:#c1cfdf;padding-bottom:8px}
#pulseFrame #footer {padding:0}
#rightPanel #field {min-height:47px;border:none;border-bottom:1px solid #303b4c}
#rightPanel QComboBox,#rightPanel QPushButton {background:rgba(49,65,87,116);border:1px solid rgba(173,201,232,39);border-radius:10px;color:#fff;min-height:37px;padding:0 11px;font-size:14px}
#rightPanel QPushButton {min-height:40px;font-weight:600}
#rightPanel #more {background:transparent;border:none;color:#5eead4}
#rightPanel QPushButton:hover,#rightPanel QPushButton:focus,#rightPanel QComboBox:focus {border:1px solid #5eead4}
#rightPanel QSlider::groove:horizontal {height:5px;border-radius:2px;background:#384861}
#rightPanel QSlider::sub-page:horizontal {background:#5eead4;border-radius:2px}
#rightPanel QSlider::handle:horizontal {background:#ecfffc;width:15px;border-radius:7px;margin:-5px 0}
#rightPanel QSlider:focus::handle:horizontal {border:2px solid #998aff}
#rightPanel QComboBox::drop-down {border:none;background:transparent;width:20px}
#rightPanel QComboBox:disabled {color:#98aabc}
#rightPanel #updateStrip {border:none;background:transparent}
"""

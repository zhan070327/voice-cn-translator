from __future__ import annotations

import time
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QTimer, Qt
from PySide6.QtGui import QColor, QEnterEvent, QHideEvent, QPalette, QRegion, QShowEvent, QTextLayout
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QGroupBox, QLabel, QVBoxLayout, QWidget

from valorant_translator.config import Settings
from valorant_translator.pipeline import SubtitleResult, TaskTrace
from valorant_translator.ui.glass import (BACKGROUND_THEMES, DEFAULT_ACCENT, CompactLabel, GlassButton, accent_ink,
                                        GlassSection, GlassSurface, _background_pixmap, background_palette)
from valorant_translator.ui.icons import DONE_PHASE, LineIcon, button_icon


def _wait_for(predicate, timeout=3.0):
    deadline = time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        QTest.qWait(10)
    return predicate()
from valorant_translator.ui.overlay import SubtitleOverlay


def test_overlay_keeps_two_and_expires(qapp):
    overlay = SubtitleOverlay(Settings(subtitle_seconds=0.01))
    assert overlay.autoFillBackground()
    assert overlay.palette().color(QPalette.ColorRole.Window).lightness() < 60
    for i in range(3):
        overlay.add_subtitle(f"字幕 {i}")
    assert len(overlay.entries) == 2
    time.sleep(0.03)
    overlay.expire()
    assert overlay.entries == []
    overlay.close()


def test_long_subtitles_do_not_resize_overlay(qapp):
    overlay = SubtitleOverlay(Settings(normal_window=False, font_size=60,
                                       show_original=True))
    overlay.show()
    qapp.processEvents()
    original_size = overlay.size()
    overlay.add_subtitle("很长的字幕" * 35, "long original text " * 30)
    overlay.add_subtitle("第二条很长的字幕" * 30, "another long original " * 30)
    qapp.processEvents()
    assert overlay.size() == original_size
    assert overlay.label.textFormat() == Qt.TextFormat.PlainText
    assert overlay.label.text()
    overlay.close()


def test_chinese_subtitle_remains_bilingual_when_originals_are_hidden(qapp):
    overlay = SubtitleOverlay(Settings(show_original=False))
    overlay.show()
    try:
        overlay.add_subtitle("我有钱", "I have money", always_bilingual=True)
        qapp.processEvents()
        assert overlay.rows[-1][2].text() == "I have money"
        assert overlay.rows[-1][3].text() == "我有钱"
    finally:
        overlay.close()


def test_main_window_starts_without_models(qapp, monkeypatch, tmp_path):
    import valorant_translator.config as config
    import valorant_translator.ui.app as ui
    monkeypatch.setattr(config, "APP_DIR", tmp_path)
    monkeypatch.setattr(config, "CONFIG_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(ui, "list_devices", lambda: [])
    monkeypatch.setattr(ui, "MODEL_DIR", tmp_path / "models")
    monkeypatch.setattr(ui.MainWindow, "_start_hotkey", lambda self: None)
    window = ui.MainWindow()
    assert "待机" in window.status_label.text()
    assert window.start_button.isEnabled()
    assert "没有可用设备" in window.device_hint.text()
    from valorant_translator.audio.capture import AudioDevice
    monkeypatch.setattr(ui, "list_devices", lambda: [
        AudioDevice("mic", "测试麦克风", False),
        AudioDevice("speakers", "测试耳机", True),
    ])
    window.refresh_devices()
    assert window.device_combo.currentData() == "speakers"
    window.device_combo.setCurrentIndex(0)
    assert "当前选的是麦克风" in window.device_hint.text()
    window.device_combo.setCurrentIndex(1)
    assert "正在听系统播放声音" in window.device_hint.text()
    assert [window.tabs.tabText(index) for index in range(window.tabs.count())] == [
        "快速开始", "声音与字幕", "详细设置", "翻译历史", "运行详情",
    ]
    window.history.add_result(SubtitleResult("Go rush A", "快攻 A。", "en", 0.2, 0.1, 0.3))
    window._refresh_history()
    assert window.history_table.item(0, 1).text() == "Go rush A"
    assert window.fast_check.isChecked()
    assert window.update_button.text() == "检查更新"
    assert window.settings_update_button.text() == "检查更新"
    assert "当前版本" in window.update_version_label.text()
    window._runtime("识别 CUDA · 翻译 CPU · 低延迟模式")
    assert "翻译 CPU" in window.runtime_label.text()
    monkeypatch.setattr(ui.QMessageBox, "information", lambda *args: None)
    window._copy_feedback()
    feedback = QApplication.clipboard().text()
    assert "识别 CUDA · 翻译 CPU" in feedback
    assert "实际听到的话：请填写" in feedback
    window._record_trace(TaskTrace(42, "识别出队", "排队 0.2 秒", timings={"识别排队": 0.2}))
    window._record_trace(TaskTrace(42, "结果丢弃", "语种置信度 51% 低于 68%", discarded=True,
                                   timings={"识别": 0.7}))
    window._diagnostic("继续监听")
    assert "51% 低于 68%" in window.last_discard.text()
    window._copy_feedback()
    feedback = QApplication.clipboard().text()
    assert "#42 结果丢弃" in feedback
    assert "#42 识别排队 0.200 秒 · 识别 0.700 秒" in feedback
    window._result(SubtitleResult("Two A Main.", "A 大两个。", "en", 0.2, 0.1, 0.3, task_id=43))
    assert window._recent_trace[-1].stage == "界面已更新"
    assert window._recent_trace[-1].task_id == 43
    assert "Two A Main." in window.original_label.text()
    warnings = []
    monkeypatch.setattr(ui.QMessageBox, "warning", lambda *args: warnings.append(args))
    window.start_button.click()
    assert warnings and "下载模型" in warnings[0][1] and "从文件夹导入" in warnings[0][2]
    window.bridge.model_download_progress.emit(2_200_000_000, 2_428_144_996, 1_000_000.0)
    assert window.model_progress.value() == 90
    assert "剩余" in window.model_transfer.text()
    window.overlay.add_subtitle("测试", "test")
    assert "测试" in window.overlay.label.text()
    window.overlay.show()
    qapp.processEvents()
    window._toggle_overlay()
    assert not window.overlay.isVisible()
    window.mode_combo.setCurrentIndex(1)
    assert not window.settings.normal_window
    assert window.settings.click_through
    assert window.overlay.windowFlags() & Qt.WindowType.WindowStaysOnTopHint
    window._toggle_position_edit()
    assert not window.settings.click_through
    window.mode_combo.setCurrentIndex(0)
    assert window.settings.normal_window
    settings_groups = window.settings_page.findChildren(QGroupBox)
    assert [group.title() for group in settings_groups] == [
        "软件更新", "本地模型", "翻译引擎", "识别和翻译", "语音播报 (TTS)", "字幕", "历史和隐私", "游戏词库",
    ]
    assert all(isinstance(group, GlassSection) and group.icon.width() == 20 for group in settings_groups)
    assert window.advanced_fields.isHidden()
    previous = (window.vad_spin.value(), window.timeout_spin.value(), window.age_spin.value())
    window.advanced_button.click()
    assert not window.advanced_fields.isHidden()
    window.advanced_button.click()
    assert window.advanced_fields.isHidden()
    assert previous == (window.vad_spin.value(), window.timeout_spin.value(), window.age_spin.value())
    assert all(button.text() for button in window.nav.buttons())
    for button in (window.download_button, window.import_button, window.refresh_button,
                   window.test_button, window.start_button, window.stop_button, window.talk_button, window.reverse_copy):
        assert not button.icon().isNull()

    window.pipeline = SimpleNamespace(failures=0)
    window._show_audio_level(0.41)
    assert window.audio_icon.mode == "pulse"
    window._record_trace(TaskTrace(2, "推理开始", ""))
    window._record_trace(TaskTrace(3, "翻译出队", ""))
    assert window.run_icon.mode == "spin"
    window._record_trace(TaskTrace(2, "推理结束", ""))
    assert window.run_icon.mode == "spin"
    window._record_trace(TaskTrace(3, "结果丢弃", "", discarded=True))
    assert window.run_icon.mode == "idle"
    window._show_audio_level(0)
    assert window.audio_icon.mode == "idle"
    window.pipeline = None
    window._talk_status("正在收听你的麦克风，松开后翻译。")
    assert window.microphone_icon.mode == "pulse"
    window._talk_status("正在将中文语音翻译成英文…")
    assert window.microphone_icon.mode == "idle" and window.reverse_icon.mode == "spin"
    window._reverse_result(("走 A。", "Push A."))
    assert window.reverse_icon.mode == "done"
    assert window.result_icon.mode == "done"
    window._set_update_busy(True)
    assert window.update_button.text() == window.settings_update_button.text() == "检查中…"
    assert not window.update_button.isEnabled()
    window._set_update_busy(False)
    window._select_game("cs2")
    assert window.game_notice.text() == "已切换至 CS2"
    window._show_onboarding()
    window.onboarding.action.click()
    assert window.onboarding.action.text() == window.refresh_button.text() == "加载中…"
    until = time.monotonic() + 2
    while window.onboarding.step == 0 and time.monotonic() < until:
        QTest.qWait(20)
    assert window.onboarding.step == 1
    assert window.refresh_button.text() == "刷新设备"
    window.onboarding.close()
    window.close()


def test_glass_button_animates_without_resizing(qapp):
    button = GlassButton("测试", icon="mic")
    button.show()
    hit_target = button.geometry()
    point = QPointF(4, 4)
    qapp.sendEvent(button, QEnterEvent(point, point, point))
    assert _wait_for(lambda: abs(button.visualHover - 1.0) < 0.001)
    qapp.sendEvent(button, QEvent(QEvent.Type.Leave))
    assert _wait_for(lambda: abs(button.visualHover) < 0.001)
    QTest.mousePress(button, Qt.MouseButton.LeftButton)
    QTest.qWait(110)
    assert abs(button.visualScale - 0.97) < 0.001
    assert button.geometry() == hit_target
    QTest.mouseRelease(button, Qt.MouseButton.LeftButton)
    QTest.qWait(110)
    assert abs(button.visualScale - 1.0) < 0.001
    button.close()


def test_live_icon_stops_while_hidden_or_minimized_and_completes_once(qapp):
    host = QWidget()
    layout = QVBoxLayout(host)
    icon = LineIcon("mic")
    layout.addWidget(icon)
    label = CompactLabel("这是一条完整的诊断日志，完整内容可以在悬停时查看。")
    label.setFixedWidth(60)
    layout.addWidget(label)
    host.show()
    assert QLabel.text(label).endswith("…")
    assert label.toolTip() == label.text()
    assert button_icon("missing", "#ffffff").isNull()
    icon.set_mode("spin", highlight=True)
    assert _wait_for(lambda: icon.phase > 0)
    host.showMinimized()
    assert _wait_for(lambda: not icon._timer.isActive())
    stationary = icon.phase
    QTest.qWait(100)
    assert icon.phase == stationary and not icon._timer.isActive()
    host.showNormal()
    assert _wait_for(lambda: icon.phase > stationary)
    host.hide()
    stationary = icon.phase
    QTest.qWait(70)
    assert icon.phase == stationary and not icon._timer.isActive()
    host.show()
    icon.set_mode("done", restart=True)
    assert _wait_for(lambda: icon.phase == DONE_PHASE and not icon._timer.isActive())
    QTest.qWait(100)
    assert icon.phase == DONE_PHASE and not icon._timer.isActive()
    host.close()


def test_live_icon_handles_events_before_timer_creation(qapp):
    class IconReceivingResizeEvents(LineIcon):
        def setFixedSize(self, *args):
            assert self._timer is not None
            self.hideEvent(QHideEvent())
            return super().setFixedSize(*args)

    early = IconReceivingResizeEvents("mic")
    early.close()
    partial = LineIcon.__new__(LineIcon)
    QWidget.__init__(partial)
    partial.hideEvent(QHideEvent())
    partial.showEvent(QShowEvent())
    partial.eventFilter(partial, QEvent(QEvent.Type.WindowStateChange))
    partial.close()


def test_checkmark_uses_visible_elapsed_time_when_timer_ticks_arrive_late(qapp, monkeypatch):
    from valorant_translator.ui import icons

    clock = [12.0]
    monkeypatch.setattr(icons, "monotonic", lambda: clock[0])
    host = QWidget()
    layout = QVBoxLayout(host)
    icon = LineIcon("mic")
    layout.addWidget(icon)
    host.show()
    try:
        icon.set_mode("done", restart=True)
        clock[0] += 0.100
        icon._tick()
        before = icon.phase
        assert 0 < before < DONE_PHASE
        host.hide()
        clock[0] += 5
        host.show()
        icon._tick()
        assert icon.phase == before
        clock[0] += 0.500
        icon._tick()
        assert icon.phase == DONE_PHASE and not icon._timer.isActive()
    finally:
        host.close()


def test_background_presets_draw_distinct_cached_gradients(qapp):
    surface = GlassSurface()
    surface.resize(320, 208)
    surface.show()
    _background_pixmap.cache_clear()
    samples = []
    for theme in BACKGROUND_THEMES:
        surface.set_background(theme, "")
        image = surface.grab().toImage()
        samples.append((image.pixelColor(18, 65).name(), image.pixelColor(307, 196).name()))
        misses = _background_pixmap.cache_info().misses
        surface.repaint()
        surface.grab()
        assert _background_pixmap.cache_info().misses == misses
    assert len(set(samples)) == len(BACKGROUND_THEMES)
    left, right = map(QColor, samples[0])
    assert left.blue() > left.red() and right.red() > right.blue()
    assert _background_pixmap.cache_info().misses == len(BACKGROUND_THEMES)
    surface.close()


def test_theme_switches_are_independent_saved_and_shared_with_onboarding(qapp, monkeypatch, tmp_path):
    from valorant_translator import config
    from valorant_translator.ui import app as ui

    monkeypatch.setattr(config, "APP_DIR", tmp_path)
    monkeypatch.setattr(config, "CONFIG_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(ui, "MODEL_DIR", tmp_path / "models")
    monkeypatch.setattr(ui, "list_devices", lambda: [])
    monkeypatch.setattr(ui, "load_channel", lambda: {})
    monkeypatch.setattr(ui.MainWindow, "_start_hotkey", lambda self: None)
    Settings(font_size=34).save()
    window = ui.MainWindow()
    try:
        assert window.background_combo.currentData() == "default"
        assert window.start_button.objectName() == "primary"
        assert window.update_cancel_button.property("ghost")
        assert window.model_pause_button.property("ghost")
        assert all(button.property("gamePill") for button in window.game_group.buttons())
        style = window.styleSheet()
        window.background_combo.setCurrentIndex(window.background_combo.findData("indigo"))
        assert window.styleSheet() == style
        assert Settings.load().background_theme == "indigo"

        window._show_onboarding()
        guide = window.onboarding
        assert guide.surface._background == window.surface._background
        assert guide.styleSheet() == style
        assert guide.action.property("ghost")

        def pick_color(_initial, title):
            return QColor("#ded342" if title == "自定义背景色" else "#00ac78")

        monkeypatch.setattr(window, "_pick_theme_color", pick_color)
        window.background_color_button.click()
        custom = background_palette("custom", "#ded342")
        assert guide.surface._background == window.surface._background == custom
        assert window.background_combo.currentData() == "custom"
        assert window.styleSheet() == style
        window._choose_accent()
        assert window.surface._background == custom
        assert window.styleSheet() != style
        assert guide.styleSheet() == window.styleSheet()
        assert guide.step_icons[1].accent == accent_ink("#00ac78")
        saved = Settings.load()
        assert (saved.background_theme, saved.background_color, saved.accent) == ("custom", "#ded342", "#00ac78")

        window._model_busy = True
        guide.step = 1
        window._model_download_progress(260_000_000, 500_000_000, 4_900_000)
        guide._refresh()
        qapp.processEvents()
        assert guide.action.text() == "暂停下载"
        assert guide.action.width() < guide.width() / 3
        assert guide.action.objectName() != "primary"
        assert "离线翻译" in guide.details.text()
        assert "本地翻译模型" in guide.context.text()
        assert "推荐识别模型" in guide.context.text()
        assert guide.transfer.isVisible() and "4.7 MiB/s" in guide.transfer.text()
        assert guide.transfer.fontMetrics().height() <= guide.transfer.height()
        assert "预计" in guide.transfer.toolTip()
        window._model_busy = False
        guide.close()
    finally:
        window.close()

    reopened = ui.MainWindow()
    try:
        assert reopened.surface._background == custom
        assert reopened.settings.accent == "#00ac78"
        reopened.theme_reset_button.click()
        saved = Settings.load()
        assert saved.background_theme == "default" and saved.accent == DEFAULT_ACCENT
        assert saved.background_color == "" and saved.font_size == 34
        assert reopened.surface._background == background_palette("default", "", "valorant")
    finally:
        reopened.close()


def test_gui_detects_incompatible_torch_version(monkeypatch):
    import valorant_translator.ui.app as ui
    monkeypatch.setattr(ui, "version", lambda name: "2.5.1" if name == "torch" else "0")
    assert not ui.MainWindow._torch_version_ok()
    monkeypatch.setattr(ui, "version", lambda name: "2.6.0" if name == "torch" else "0")
    assert ui.MainWindow._torch_version_ok()


def test_b6_both_color_pickers_use_readable_non_native_glass(qapp, monkeypatch, tmp_path):
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QPalette
    from PySide6.QtWidgets import QColorDialog, QDialog
    from valorant_translator import config
    from valorant_translator.ui import app as ui

    monkeypatch.setattr(config, "APP_DIR", tmp_path)
    monkeypatch.setattr(config, "CONFIG_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(ui, "list_devices", lambda: [])
    monkeypatch.setattr(ui, "load_channel", lambda: None)
    monkeypatch.setattr(ui.MainWindow, "_start_hotkey", lambda self: None)
    window = ui.MainWindow()
    seen = []

    def inspect_and_accept():
        pickers = [widget for widget in qapp.topLevelWidgets()
                   if isinstance(widget, QColorDialog) and widget.isVisible()]
        for picker in pickers:
            seen.append((picker.windowTitle(), picker.testOption(QColorDialog.ColorDialogOption.DontUseNativeDialog),
                         "QColorDialog" in picker.styleSheet(),
                         picker.palette().color(QPalette.ColorRole.Window).lightness(),
                         picker.palette().color(QPalette.ColorRole.WindowText).lightness()))
            picker.setCurrentColor(QColor("#22778c"))
            picker.done(QDialog.DialogCode.Accepted)

    try:
        for action in (window._choose_accent, window._choose_background):
            QTimer.singleShot(0, inspect_and_accept)
            # Prevent a modal timeout from hanging CI if the expected widget never appears.
            watchdog = QTimer(window)
            watchdog.setSingleShot(True)
            watchdog.timeout.connect(lambda: [w.reject() for w in window.findChildren(QColorDialog)])
            watchdog.start(1500)
            action()
            watchdog.stop()
        assert [item[0] for item in seen] == ["选择点缀色", "自定义背景色"]
        assert all(native_disabled and styled and background < foreground
                   for _, native_disabled, styled, background, foreground in seen)
        assert Settings.load().accent == "#22778c"
        assert Settings.load().background_color == "#22778c"
    finally:
        window.close()


def test_b6_routing_and_automatic_ptt_do_not_share_device_setting(qapp, monkeypatch, tmp_path):
    from valorant_translator import config
    from valorant_translator.audio.capture import AudioDevice
    from valorant_translator.ui import app as ui, routing

    monkeypatch.setattr(routing, "probe_source", lambda _id: "")
    monkeypatch.setattr(config, "APP_DIR", tmp_path)
    monkeypatch.setattr(config, "CONFIG_FILE", tmp_path / "settings.json")
    old_mic = AudioDevice("old", "旧麦克风", False)
    new_mic = AudioDevice("new", "新默认麦克风", False)
    team = AudioDevice("speakers", "耳机", True)
    sonar = AudioDevice("chat", "SteelSeries Sonar - Chat", True)
    monkeypatch.setattr(ui, "list_devices", lambda: [old_mic, team, sonar])
    monkeypatch.setattr(ui, "load_channel", lambda: None)
    monkeypatch.setattr(ui.MainWindow, "_start_hotkey", lambda self: None)
    monkeypatch.setattr(ui.MainWindow, "_models_ready", lambda self: True)
    window = ui.MainWindow()
    try:
        assert window.settings.device_id == "speakers"
        monkeypatch.setattr(ui, "list_devices", lambda: [new_mic, team, sonar])
        seen = []
        monkeypatch.setattr(window.talk, "begin", lambda settings, **kw: seen.append(settings.microphone_id) or True)
        assert window._begin_talk()
        assert seen == ["new"]
        assert window.settings.device_id == "speakers"
        assert Settings.load().microphone_id == "new"
        assert "新默认麦克风" in window.microphone_stat.text()
        monkeypatch.setattr(window, "_request_devices", lambda: None)
        window._open_routing()
        wizard = window.routing_wizard
        assert wizard.devices.count() == 1 and wizard.devices.currentItem().text() == sonar.name
        assert "尚未设为当前声音来源" in wizard.state.text()
        wizard.select_button.click()
        assert _wait_for(lambda: Settings.load().device_id == "chat")
        assert Settings.load().microphone_id == "new"
        assert "待验证" in wizard.state.text()
        assert not wizard.verify_button.isEnabled()
        wizard.close()
    finally:
        window.close()


def test_capture_failure_and_virtual_device_guidance(qapp, monkeypatch, tmp_path):
    from valorant_translator import config
    from valorant_translator.audio.capture import AudioDevice
    from valorant_translator.ui import app as ui

    monkeypatch.setattr(config, "APP_DIR", tmp_path)
    monkeypatch.setattr(config, "CONFIG_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(ui, "list_devices", lambda: [
        AudioDevice("cable", "CABLE Output", True),
        AudioDevice("mic", "CABLE Output", False),
    ])
    monkeypatch.setattr(ui, "load_channel", lambda: None)
    monkeypatch.setattr(ui.MainWindow, "_start_hotkey", lambda self: None)
    window = ui.MainWindow()
    try:
        assert "系统声音请选择 CABLE Output" in window.device_hint.text()
        assert window.device_hint.isVisible() or not window.isVisible()
        assert "真实麦克风" in window.microphone_stat.text()
        window._status("音频采集失败：设备断开")
        assert "设备断开" in window.caption_hint.text()
        assert "自动重试" in window.diagnostic_label.text()
    finally:
        window.close()


def test_b6_history_correction_requires_explicit_scope(qapp, monkeypatch, tmp_path):
    from valorant_translator import config
    from valorant_translator.ui import app as ui

    monkeypatch.setattr(config, "APP_DIR", tmp_path)
    monkeypatch.setattr(config, "CONFIG_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(ui, "list_devices", lambda: [])
    monkeypatch.setattr(ui, "load_channel", lambda: None)
    monkeypatch.setattr(ui.MainWindow, "_start_hotkey", lambda self: None)
    window = ui.MainWindow()
    try:
        window.history.add_result(SubtitleResult("Go A", "去 A。", "en", 0.1, 0.1, 0.2))
        window._refresh_history()
        window.history_table.selectRow(0)
        monkeypatch.setattr(ui.QInputDialog, "getMultiLineText", lambda *_: ("全队去 A。", True))
        monkeypatch.setattr(ui.QInputDialog, "getItem", lambda *_, **__: ("仅修正本条历史", True))
        window._correct_history()
        assert window.history.recent()[0].corrected_chinese == "全队去 A。"
        assert not window.custom_rules.rules
        assert window.history.lookup_correction("go a", "en") is None
        window.history_table.selectRow(0)
        monkeypatch.setattr(ui.QInputDialog, "getItem", lambda *_, **__: ("保存到我的词库", True))
        window._correct_history()
        [rule] = window.custom_rules.rules
        assert (rule.original, rule.translated, rule.game, rule.source, rule.target) == (
            "Go A", "全队去 A。", "valorant", "en", "zh")
    finally:
        window.close()


def _launch_upgrade_preview(monkeypatch, tmp_path):
    from valorant_translator import config
    from valorant_translator.ui import app as ui

    monkeypatch.setattr(config, "APP_DIR", tmp_path)
    monkeypatch.setattr(config, "CONFIG_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(ui, "MODEL_DIR", tmp_path / "models")
    monkeypatch.setattr(ui, "list_devices", lambda: [])
    monkeypatch.setattr(ui, "load_channel", lambda: {})
    monkeypatch.setattr(ui.MainWindow, "_start_hotkey", lambda self: None)
    window = ui.MainWindow()
    window.show()
    return window


def test_engine_presets_gate_online_and_sync_actual_settings(qapp, monkeypatch, tmp_path):
    from valorant_translator.config import ONLINE_TRANSLATION, Settings
    from valorant_translator.ui.texts import tr

    window = _launch_upgrade_preview(monkeypatch, tmp_path)
    try:
        extreme = window.speed_combo.findData("extreme")
        window._select_speed_mode(extreme)
        assert window.speed_combo.currentData() == "balanced"
        assert window.statusBar().currentMessage() == tr("engine.sign_in_required")
        assert window._cloud_prompt.buttons()[0].text() == tr("engine.sign_in")
        assert not window._cloud_prompt.isModal()
        window._cloud_prompt.close()
        window.model_combo.setCurrentIndex(window.model_combo.findData("base"))
        window._select_speed_mode(window.speed_combo.findData("precise"))
        assert window.model_combo.currentData() == "base"
        assert not window.fast_check.isChecked()
        assert Settings.load().speed_mode == "precise"
        window.settings.cloud_access_token = "test-session"
        monkeypatch.setattr(window.cloud, "entitlement", lambda: {
            "trial_remaining_ms": 2_100_000, "subscribed": False, "online_allowed": True,
        })
        window._select_speed_mode(extreme)
        assert _wait_for(lambda: window.speed_combo.currentData() == "extreme")
        assert window.cloud_balance.text() == "试用剩余 0 小时 35 分 0 秒"
        assert window.model_combo.currentData() == "base"
        assert window.model_combo.isEnabled()
        assert Settings.load().translation_model == ONLINE_TRANSLATION

        monkeypatch.setattr(window.cloud, "entitlement", lambda: {
            "trial_remaining_ms": 0, "subscribed": False, "online_allowed": False,
        })
        window._select_speed_mode(extreme)
        assert _wait_for(lambda: window._cloud_prompt is not None)
        assert window.speed_combo.currentData() == "balanced"
        assert window.model_combo.currentData() == "base"
        assert window.cloud_balance.text() == tr("engine.balance_exhausted")
        assert window._cloud_prompt.buttons()[0].text() == tr("engine.subscribe")
        assert not window._cloud_prompt.isModal()
        window._cloud_prompt.close()
    finally:
        window.close()


def test_precise_model_selector_and_offline_notice_are_in_speed_settings(qapp, monkeypatch, tmp_path):
    window = _launch_upgrade_preview(monkeypatch, tmp_path)
    try:
        window.tabs.setCurrentWidget(window.settings_page)
        window.speed_combo.activated.emit(window.speed_combo.findData("precise"))
        assert window.model_combo.isEnabled()
        assert window.model_combo.currentData() == "tiny"
        assert [window.model_combo.itemData(i) for i in range(window.model_combo.count())] == [
            "tiny", "base", "small", "medium",
        ]
        assert window.model_combo.parentWidget() is window.speed_combo.parentWidget()
        assert window.offline_mode_hint.parentWidget() is window.speed_combo.parentWidget()
        assert window.offline_mode_hint.isVisible()
        assert "词库没有的词要自己补" in window.offline_mode_hint.text()
        assert "翻译准确度不如在线模式" in window.offline_mode_hint.text()

        window.model_combo.setCurrentIndex(window.model_combo.findData("base"))
        for mode in ("balanced", "precise"):
            window.speed_combo.activated.emit(window.speed_combo.findData(mode))
            assert window.model_combo.isEnabled()
            assert window.model_combo.currentData() == "base"
    finally:
        window.close()

    reopened = _launch_upgrade_preview(monkeypatch, tmp_path)
    try:
        assert reopened.speed_combo.currentData() == "precise"
        assert reopened.model_combo.currentData() == "base"
        assert reopened.model_combo.isEnabled()
    finally:
        reopened.close()


def test_online_mode_ignores_entitlement_after_local_selection(qapp, monkeypatch, tmp_path):
    window = _launch_upgrade_preview(monkeypatch, tmp_path)
    try:
        window.settings.cloud_access_token = "test-session"
        replies = []
        monkeypatch.setattr(window, "_request_cloud", lambda request, completed: replies.append(completed))
        window._select_speed_mode(window.speed_combo.findData("extreme"))
        window._select_speed_mode(window.speed_combo.findData("balanced"))
        [reply] = replies
        reply({"trial_remaining_ms": 900_000, "subscribed": False, "online_allowed": True}, "")
        assert window.settings.speed_mode == "balanced"
    finally:
        window.close()


@pytest.mark.parametrize("checkout", [False, True])
def test_cloud_account_authentication_and_subscription_checkout(qapp, monkeypatch, tmp_path, checkout):
    if checkout:
        monkeypatch.setattr("valorant_translator.ui.app.CLOUD_CHECKOUT_ENABLED", True)

    import base64

    from PySide6.QtCore import QBuffer, QIODevice
    from PySide6.QtGui import QPixmap
    from PySide6.QtWidgets import QLineEdit
    from valorant_translator.models.cloud import CloudError
    from valorant_translator.ui.cloud_account import PaymentDialog, PlanDialog
    from valorant_translator.ui.texts import tr

    window = _launch_upgrade_preview(monkeypatch, tmp_path)
    try:
        calls = []

        def login(email, password):
            calls.append(("login", email))
            raise CloudError("unauthenticated")

        def register(email, password):
            calls.append(("register", email))
            window.settings.cloud_access_token = "test-session"

        def logout():
            calls.append(("logout",))
            window.settings.cloud_access_token = ""

        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        image = QPixmap(10, 10)
        image.fill(Qt.GlobalColor.white)
        assert image.save(buffer, "PNG")
        encoded = base64.b64encode(buffer.data()).decode()

        def order(plan, channel):
            calls.append((plan, channel))
            return {"qr_png_base64": encoded, "pay_url": "weixin://checkout-fixture"}

        monkeypatch.setattr(window.cloud, "login", login)
        monkeypatch.setattr(window.cloud, "register", register)
        monkeypatch.setattr(window.cloud, "logout", logout)
        monkeypatch.setattr(window.cloud, "entitlement", lambda: {
            "trial_remaining_ms": 143_000, "subscribed": False, "online_allowed": True,
        })
        monkeypatch.setattr(window.cloud, "plans", lambda: [{
            "id": "test-monthly", "name": "测试套餐", "price_cents": 123,
        }])
        monkeypatch.setattr(window.cloud, "create_order", order)

        window._select_speed_mode(window.speed_combo.findData("extreme"))
        window._cloud_prompt.buttons()[0].click()
        account = window._cloud_account_dialog
        assert account.password.echoMode() == QLineEdit.EchoMode.Password
        account.email.setText("test@example.test")
        account.password.setText("test-password")
        login_button = next(b for b in account.findChildren(GlassButton) if b.text() == tr("engine.login"))
        login_button.click()
        assert _wait_for(lambda: account.message.text() == tr("engine.login_failed"))
        register_button = next(b for b in account.findChildren(GlassButton) if b.text() == tr("engine.register"))
        register_button.click()
        assert _wait_for(lambda: window._cloud_account_dialog is None)
        assert _wait_for(lambda: "2 分 23 秒" in window.cloud_balance.text())

        window._open_cloud_account()
        account = window._cloud_account_dialog
        next(b for b in account.findChildren(GlassButton) if b.text() == tr("engine.subscribe")).click()
        plan = window.findChild(PlanDialog)
        if not checkout:
            assert not plan.pay.isEnabled()
            assert "¥29" in plan.message.text()
            plan.pay.click()
            assert window.findChild(PaymentDialog) is None
            plan.close()
        else:
            assert _wait_for(plan.pay.isEnabled)
            assert "测试套餐 · ¥1.23 / 月" == plan.plans.currentText()
            plan.channels_combo.setCurrentIndex(plan.channels_combo.findData("wechat"))
            plan.pay.click()
            assert _wait_for(lambda: window.findChild(PaymentDialog) is not None)
            payment = window.findChild(PaymentDialog)
            assert any(child.accessibleName() == tr("engine.payment_qr") for child in payment.findChildren(QLabel))
            payment.accept()
        next(b for b in account.findChildren(GlassButton) if b.text() == tr("engine.sign_out")).click()
        assert _wait_for(lambda: window._cloud_account_dialog is None)
        assert window.cloud_balance.text() == tr("engine.signed_out")
        assert calls == [("login", "test@example.test"), ("register", "test@example.test"),
                         *([("test-monthly", "wechat")] if checkout else []), ("logout",)]
    finally:
        window.close()


def test_leaving_online_mode_discards_held_microphone_audio(qapp, monkeypatch, tmp_path):
    import numpy as np

    from valorant_translator.ui import talk as talk_ui
    from valorant_translator.ui.texts import tr

    window = _launch_upgrade_preview(monkeypatch, tmp_path)
    try:
        requests = []
        monkeypatch.setattr(talk_ui, "ready_engine_settings", lambda *args: requests.append(args))

        class Capture:
            def __init__(self, device, frame, *_):
                self.frame = frame

            def start(self):
                self.frame(np.full(8000, .04, dtype=np.float32), 0)

            def stop(self):
                pass

        window.talk.capture_factory = Capture
        window.settings.microphone_id = "mic"
        window.settings.select_speed_mode("extreme")
        assert window.talk.begin(window.settings, cloud_client=window.cloud)
        window._select_speed_mode(window.speed_combo.findData("balanced"))
        window.talk.end()
        assert _wait_for(lambda: not window.talk._busy)
        assert window.talk.capture is None
        assert window.talk._frames == []
        assert window.talk_state.text() == tr("talk.capture_cancelled")
        assert not requests
    finally:
        window.close()


def test_upgrade_switches_five_skins_twice_and_persists_override(qapp, monkeypatch, tmp_path):
    from valorant_translator.ui.tokens import SKINS

    window = _launch_upgrade_preview(monkeypatch, tmp_path)
    try:
        qapp.processEvents()
        position = window.hero.geometry()
        monkeypatch.setattr(window, "_pick_theme_color", lambda *_: QColor("#117788"))
        window._choose_accent()
        buttons = dict(zip(SKINS, window.game_group.buttons()))
        for game in list(SKINS) * 2:
            buttons[game].click()
            qapp.processEvents()
            assert window.settings.game == game
            assert buttons[game].isChecked()
            assert window.hero.geometry() == position
            assert window.surface._background.top == SKINS[game].background
            expected = "#117788" if game == "valorant" else SKINS[game].accent
            assert window.settings.accent == expected
        assert _wait_for(lambda: window.game_capsule.target is buttons["general"]
                         and not window.skin_snapshot.isVisible())
        window.game_accent_reset_button.click()
        assert Settings.load().game_accents == {"valorant": "#117788"}
        window.reduce_motion_check.setChecked(True)
        buttons["valorant"].click()
        assert Settings.load().reduce_motion
        assert window.settings.accent == "#117788"
        assert not window.skin_snapshot.isVisible()
        assert not window.game_capsule.animation.state().value
    finally:
        window.close()


def test_upgrade_truthful_loading_empty_and_errors(qapp, monkeypatch, tmp_path):
    from valorant_translator.ui import app as ui
    window = _launch_upgrade_preview(monkeypatch, tmp_path)
    try:
        assert window.chinese_label.isHidden()
        assert window.caption_hint.text() == "开始翻译后显示字幕"
        assert window.caption_loading.isHidden()
        assert window.volume.isHidden()
        window._caption_state("loading", "正在加载本地模型。")
        assert window.caption_loading.isVisible() and "正在加载" in window.chinese_label.text()
        assert window.caption_loading.pulse.state().value
        window._status("运行失败：设备已断开")
        assert not window.caption_loading.isVisible()
        assert "设备已断开" in window.caption_hint.text()
        assert window.latency_stat.isHidden()
        window._result(SubtitleResult("A main", "A 大。", "en", 0.2, 0.1, 0.35))
        assert window.chinese_label.text() == "A 大。"
        assert window.language_label.width() > 0
        window.tabs.setCurrentWidget(window.runtime_page)
        assert window.latency_stat.isVisible() and "0.35" in window.latency_stat.text()
        assert window.confidence_label.isHidden()
        window.tabs.setCurrentWidget(window.runtime_page)
        window.detail_toggle.click()
        assert window.details_panel.isVisible()
        assert "识别 0.20s" in window.latency_label.text()
        window.detail_toggle.click()
        assert _wait_for(window.details_panel.isHidden)
        window.tabs.setCurrentWidget(window.settings_page)
        window._set_model_busy(True)
        assert window.model_loading.isVisible()
        window._status("模型下载失败：网络中断")
        window._download_done()
        assert not window.model_loading.isVisible() and "网络中断" in window.model_state.text()
        window.nav.button(4).click()
        window.right.history_action.click()
        assert window.history_loading.isVisible()
        assert _wait_for(lambda: "暂无翻译历史" in window.history_state.text())
        monkeypatch.setattr(window.history, "recent", lambda *_: (_ for _ in ()).throw(OSError("读写失败")))
        window._request_history()
        assert _wait_for(lambda: "读写失败" in window.history_state.text())
        window.game_group.buttons()[1].click()
        window.nav.button(4).click()
        window.right.glossary_action.click()
        assert window.glossary_loading.isVisible()
        assert _wait_for(lambda: window.glossary_status.text() == "该游戏词库建设中，暂用通用翻译")
        monkeypatch.setattr(ui, "read_default_glossary", lambda *_: (_ for _ in ()).throw(ValueError("词库损坏")))
        window._refresh_glossary()
        assert _wait_for(lambda: "读取失败" in window.glossary_status.text())
    finally:
        window.close()


def test_upgrade_dock_uses_existing_actions_and_motion_can_be_reduced(qapp, monkeypatch, tmp_path):
    window = _launch_upgrade_preview(monkeypatch, tmp_path)
    try:
        qapp.processEvents()
        window.tabs.setCurrentWidget(window.runtime_page)
        item, neighbor, _ = window.dock.buttons
        assert item.accessibleName() == "测试字幕"
        assert not item.text() and not item.icon().isNull()
        point = QPointF(4, 4)
        qapp.sendEvent(item, QEnterEvent(point, point, point))
        assert _wait_for(lambda: item.dockOpacity >= 0.99 and neighbor.dockOpacity >= 0.44)
        window.reduce_motion_check.setChecked(True)
        assert item.dockOpacity == neighbor.dockOpacity == 0
        item.click()
        assert window.overlay.entries
        window._caption_state("loading")
        assert not window.caption_loading.pulse.state().value
        window.result_icon.set_mode("done")
        assert window.result_icon.phase == DONE_PHASE
        assert not window.result_icon._timer.isActive()
    finally:
        window.close()



def test_main_subtitle_card_shows_only_two_real_results(qapp, monkeypatch, tmp_path):
    window = _launch_upgrade_preview(monkeypatch, tmp_path)
    try:
        assert window.previous_caption.isHidden()
        lines = ("中路两人。", "守住 B 点。", "转 A 点，安全。")
        for index, line in enumerate(lines):
            window._result(SubtitleResult("callout", line, "en", 0.2, 0.1, 0.35))
            assert window.chinese_label.text() == line
            if index:
                assert window.previous_caption.isVisible()
                assert window.previous_caption.text() == lines[index - 1]
            else:
                assert window.previous_caption.isHidden()
    finally:
        window.close()



def test_bundled_display_fonts_and_equal_width_latency_digits(qapp, monkeypatch, tmp_path):
    window = _launch_upgrade_preview(monkeypatch, tmp_path)
    try:
        window._result(SubtitleResult("Go A", "转 A 点 123", "en", 0.2, 0.1, 0.35))
        for label in (window.chinese_label, window.overlay.label):
            text = QTextLayout(label.text(), label.font())
            text.beginLayout()
            text.createLine()
            text.endLayout()
            faces = {(run.rawFont().familyName(), run.rawFont().styleName()) for run in text.glyphRuns()}
            assert ("Rajdhani", "Bold") in faces
            assert ("Noto Sans CJK SC", "Black") in faces
        metrics = window.latency_stat.fontMetrics()
        assert len({metrics.horizontalAdvance(str(digit)) for digit in range(10)}) == 1
    finally:
        window.close()


def test_quick_start_uses_persisted_chinese_history_and_opens_existing_page(qapp, monkeypatch, tmp_path):
    window = _launch_upgrade_preview(monkeypatch, tmp_path)
    try:
        assert "暂无翻译历史" in window.recent_hint.text()
        for index in range(6):
            window.history.add_result(SubtitleResult("callout", f"队友报点 {index}", "en",
                                                     0.1, 0.1, index / 10))
        latest = window.history.recent(1)[0]
        window.history.correct(latest.id, "已修正的译文", apply_future=False)
        window.history.add_result(SubtitleResult("转 A", "Rotate A", "zh", 0.1, 0.1, 0.2,
                                                 target_language="en"))
        window._refresh_history()
        assert window.chinese_label.text() == "已修正的译文"
        assert window.latency_stat.text() == "0.50 秒"
        assert window.previous_caption.text() == "队友报点 4"
        assert window.previous_latency.text() == "0.40 秒"
        assert window.recent_list.topLevelItemCount() == 3
        assert [window.recent_list.topLevelItem(i).text(0) for i in range(3)] == [
            "已修正的译文", "队友报点 4", "队友报点 3",
        ]
        assert window.history_table.rowCount() == 7
        assert window.recent_list.topLevelItem(0).text(1) == latest.created_at[11:19]
        item = window.recent_list.topLevelItem(0)
        window.recent_list.itemClicked.emit(item, 0)
        assert window.tabs.currentWidget() is window.history_page
        assert window._selected_history_id() == latest.id
        window.history.clear_history()
        window._refresh_history()
        assert window.chinese_label.isHidden() and window.caption_loading.isHidden()
        assert window.caption_hint.text() == "开始翻译后显示字幕"
        assert window.recent_list.isHidden()
    finally:
        window.close()


def test_quick_start_has_no_dialog_before_first_live_caption(qapp, monkeypatch, tmp_path):
    from valorant_translator.audio.capture import AudioDevice
    from valorant_translator.ui import app as ui

    window = _launch_upgrade_preview(monkeypatch, tmp_path)
    warnings = []
    monkeypatch.setattr(ui.QMessageBox, "warning", lambda *args: warnings.append(args))
    monkeypatch.setattr(window, "_models_ready", lambda: True)
    monkeypatch.setattr(window, "_torch_version_ok", lambda: True)
    try:
        window.start_button.click()
        assert "刷新设备" in window.caption_hint.text()
        assert not warnings
        window._apply_devices([AudioDevice("speaker", "默认回环", True)])

        class TestPipeline:
            diagnostics = None
            failures = 0

            def __init__(self, settings, on_status, on_level, on_result, *args, **kwargs):
                self.on_result = on_result

            def start(self):
                self.on_result(SubtitleResult("A main", "A 大。", "en", 0.2, 0.1, 0.35))

            def stop(self):
                pass

        monkeypatch.setattr(ui, "Pipeline", TestPipeline)
        window.start_button.click()
        assert not warnings
        assert window.chinese_label.text() == "A 大。"
        assert window.latency_stat.text() == "0.35 秒" and window.previous_latency.isHidden()
        assert not window.caption_loading.isVisible()
        assert window.caption_light.animation.duration() == 200
        assert window.caption_light.opacity < 1
        assert _wait_for(lambda: window.caption_light.opacity == 1)
    finally:
        window.close()


def test_onboarding_first_run_skip_reopen_and_finish(qapp, monkeypatch, tmp_path):
    from valorant_translator.audio.capture import AudioDevice
    from valorant_translator.config import Settings
    from valorant_translator.ui import app as ui

    window = _launch_upgrade_preview(monkeypatch, tmp_path)
    monkeypatch.setattr(window, "_show_routing_intro", lambda: pytest.fail("Welcome must open first"))
    try:
        assert not window.settings.onboarding_done
        QTimer.singleShot(0, window._show_first_run)
        assert _wait_for(lambda: window.onboarding is not None and window.onboarding.isVisible())
        guide = window.onboarding
        assert guide.step_status.text() == "第 1 步，共 3 步"
        assert "队友的语音实时翻成字幕" in guide.details.text()
        assert guide.context.isHidden()
        guide.skip.click()
        assert window.onboarding is None and Settings.load().onboarding_done
    finally:
        window.close()

    reopened = ui.MainWindow()
    try:
        reopened.show()
        reopened._show_first_run()
        qapp.processEvents()
        assert reopened.onboarding is None
        reopened.tabs.setCurrentWidget(reopened.settings_page)
        reopened.intro_button.click()
        guide = reopened.onboarding
        assert guide.step_status.text() == "第 1 步，共 3 步"
        monkeypatch.setattr(reopened, "_request_devices", lambda: reopened.devices_refreshed.emit(True))
        monkeypatch.setattr(reopened, "_models_ready", lambda: True)
        guide.action.click()
        assert guide.step_status.text() == "第 2 步，共 3 步"
        guide.action.click()
        assert _wait_for(lambda: guide.step == 2)
        assert guide.step_status.text() == "第 3 步，共 3 步"
        assert "输入：" not in guide.context.text()
        assert "麦克风：" not in guide.context.text()
        reopened._apply_devices([AudioDevice("speaker", "扬声器", True)])
        guide._refresh()
        assert "扬声器" in guide.context.text()
        assert "麦克风：" not in guide.context.text()
        assert guide.skip.isVisible() and guide.finish.isVisible()
        guide.finish.click()
        assert reopened.onboarding is None
        assert reopened.tabs.currentWidget() is reopened.quick_page
        assert reopened.start_button.isVisible()
    finally:
        reopened.close()



def test_quick_start_fits_two_bilingual_captions_and_run_controls_at_default_size(qapp, monkeypatch, tmp_path, capsys):
    from valorant_translator.audio.capture import AudioDevice
    from valorant_translator.ui import app as ui

    monkeypatch.setattr(ui, "model_ready", lambda *_: True)
    window = _launch_upgrade_preview(monkeypatch, tmp_path)
    try:
        window._apply_devices([AudioDevice("speaker", "系统回环播放设备", True)])
        scroll = window.quick_page
        viewport = scroll.viewport()

        captions = (window.original_label, window.chinese_label,
                    window.previous_caption, window.previous_original)

        def check_quick_start(target=None):
            qapp.processEvents()
            if target is not None:
                content = scroll.widget()
                with capsys.disabled():
                    print("Quick Start", "target", target.toTuple(), "actual", window.size().toTuple(),
                          "viewport", viewport.size().toTuple(), "content", content.size().toTuple(),
                          "required", content.heightForWidth(viewport.width()),
                          "spare", viewport.height() - content.heightForWidth(viewport.width()),
                          "scroll", scroll.verticalScrollBar().maximum(),
                          "meter", window.hero.height(), window.hero.minimumSizeHint().height(),
                          "bars", window.signal_bars.height(),
                          "captions (width, actual, required, font height)",
                          [(x.width(), x.height(), x.heightForWidth(x.width()), x.fontMetrics().height())
                           for x in captions], flush=True)
                assert window.size() == target
            assert scroll.verticalScrollBar().maximum() == 0
            assert scroll.horizontalScrollBar().maximum() == 0
            assert not scroll.verticalScrollBar().isVisible()
            for control in (window.hero, window.scene, window.right, window.start_button):
                assert control.isVisible()
                assert viewport.rect().contains(QRect(control.mapTo(viewport, QPoint()), control.size()))
            assert not window.hero.geometry().intersects(window.scene.geometry())
            assert not window.scene.geometry().intersects(window.right.geometry())
            assert not window.stop_button.isVisible()

        assert window.size().toTuple() == (1160, 840)
        check_quick_start()
        assert window.quick_count.text() == "0"
        assert window.quick_latency.text() == "—"
        assert window.quick_mode.text() == "平衡"
        window.pipeline = SimpleNamespace(failures=0, stop=lambda: None)
        window._status("正在翻译（识别 cpu，翻译 cpu）")
        window._runtime("识别 CPU · 翻译 CPU · 低延迟模式 · Whisper small")
        window._diagnostic("翻译已显示在字幕窗口")
        window._show_audio_level(0.2)
        assert window.quick_volume.value() == 20
        assert window.quick_audio_icon.mode == "pulse"
        window._show_audio_level(.001)
        assert window.quick_volume.value() == 0
        assert window.quick_audio_icon.mode == "idle"
        assert not window.quick_audio_icon._timer.isActive()
        for original, line in (
            ("I heard footsteps behind us near the doorway. Hold B and don't rotate yet.",
             "我听到我们身后门口有脚步声。守住 B 点，先别转点。"),
            ("There are three enemies at the back of A and one at mid stairs. Don't peek from the left.",
             "A 后点有三个敌人，中路楼梯还有一个。别从左边露头。"),
        ):
            result = SubtitleResult(original, line, "en", 0.2, 0.1, 0.5)
            window.history.add_result(result)
            window._result(result)
        window._record_trace(TaskTrace(5, "结果丢弃", "语音太短", discarded=True))
        check_quick_start()
        for size in (window.minimumSize(), window.size()):
            window.resize(size)
            check_quick_start(size)
            required = scroll.widget().heightForWidth(viewport.width())
            assert 0 < required <= viewport.height() - 24
            assert window.hero.height() >= window.hero.minimumSizeHint().height()
            for widget in (*captions, window.signal_bars, window.start_button,
                           window.live_phase, window.live_sentence):
                assert widget.isVisible()
                assert QRegion(widget.rect()).subtracted(widget.visibleRegion()).isEmpty()
                assert viewport.rect().contains(QRect(widget.mapTo(viewport, QPoint()), widget.size()))
            for text in captions:
                assert text.height() >= text.heightForWidth(text.width()) > 0
            assert window.signal_bars.geometry().bottom() < window.start_button.geometry().top()
        assert "mid stairs" in window.original_label.text()
        assert "footsteps behind us" in window.previous_original.text()
        assert window.previous_original.isVisible()
        assert window.quick_count.text() == "2"
        assert window.quick_latency.text() == "0.50 秒"
        window._trace_token = token = object()
        window.bridge.effective_mode.emit(token, "local_fallback")
        assert window.quick_mode.text() == "本地回退"
        window.bridge.effective_mode.emit(object(), "extreme")
        assert window.quick_mode.text() == "本地回退"
        for page, widgets in (
            (window.audio_page, (window.device_combo, window.refresh_button, window.mode_combo,
                                 window.test_button, window.show_button, window.position_button,
                                 window.talk_button, window.reverse_copy)),
            (window.settings_page, (window.download_button, window.import_button,
                                    window.settings_update_button, window.add_term_button)),
            (window.history_page, (window.recent_list, window.history_table)),
            (window.runtime_page, (window.volume, window.feedback_button, window.dock,
                                   window.detail_toggle, window.runtime_label)),
        ):
            assert all(page.isAncestorOf(widget) and not widget.isVisible() for widget in widgets)
            window.tabs.setCurrentWidget(page)
            qapp.processEvents()
            assert all(widget.isVisible() for widget in widgets)
            window.tabs.setCurrentWidget(scroll)
    finally:
        window.close()


def test_runtime_progress_and_discard_have_separate_wrapping_rows(qapp, monkeypatch, tmp_path):
    window = _launch_upgrade_preview(monkeypatch, tmp_path)
    try:
        window.tabs.setCurrentWidget(window.runtime_page)
        window._runtime("识别 CUDA · 翻译 CUDA · 低延迟模式 · Whisper tiny")
        window._diagnostic("正在识别上一句，队列约 4 句；处理较慢，请等待本句识别返回并查看详细诊断。")
        window._record_trace(TaskTrace(28, "结果丢弃", "识别完成已过期：距音频结束 17.72 秒，本类 28 次",
                                       discarded=True))
        qapp.processEvents()
        labels = (window.runtime_label, window.diagnostic_label, window.last_discard)
        assert all(label.isVisible() and label.wordWrap() for label in labels)
        assert all(label.textFormat() == Qt.TextFormat.PlainText for label in labels)
        for upper, lower in zip(labels, labels[1:]):
            assert upper.width() == lower.width()
            assert lower.mapTo(window, QPoint()).y() - (upper.mapTo(window, QPoint()).y() + upper.height()) >= 8
        assert "真实麦克风" in window.mic_combo.toolTip()
    finally:
        window.close()


def test_quick_start_shows_live_pipeline_progress_without_changing_tabs(qapp, monkeypatch, tmp_path):
    from threading import Event

    import numpy as np

    from valorant_translator import pipeline
    from valorant_translator.audio.capture import AudioDevice
    from valorant_translator.audio.segmenter import SpeechChunk
    from valorant_translator.recognition.whisper import LocalWhisper
    from valorant_translator.ui import app as ui

    finish_recognition = Event()
    finish_translation = Event()
    second_recognition_started = Event()
    finish_second_recognition = Event()

    class Decoder:
        def __init__(self):
            self.calls = 0

        def transcribe(self, *_args, **_kwargs):
            self.calls += 1

            def segments():
                if self.calls == 1:
                    yield SimpleNamespace(text="Wait near", no_speech_prob=0.1, avg_logprob=-0.2)
                    assert finish_recognition.wait(3)
                    yield SimpleNamespace(text="the entrance", no_speech_prob=0.1, avg_logprob=-0.2)
                else:
                    yield SimpleNamespace(text="A", no_speech_prob=0.1, avg_logprob=-0.2)
                    second_recognition_started.set()
                    assert finish_second_recognition.wait(5)
            return segments(), SimpleNamespace(language="en", language_probability=0.99)

    class Translator:
        device = "cpu"

        def translate(self, text, language):
            assert (text, language) == ("Wait near the entrance", "en")
            assert finish_translation.wait(3)
            return "在入口附近等。"

    class Capture:
        def __init__(self, device_id, on_audio, on_level, on_status):
            self.on_level = on_level
            self.on_status = on_status

        def start(self):
            self.on_status("音频设备已连接，正在监听")

        def stop(self):
            pass

    asr = LocalWhisper.__new__(LocalWhisper)
    asr.device, asr.model = "cpu", Decoder()
    manager = SimpleNamespace(create_asr=lambda _: asr, create_translation=lambda _: Translator())
    monkeypatch.setattr(pipeline, "AudioCapture", Capture)
    monkeypatch.setattr(pipeline, "default_model_manager", lambda *_args, **_kwargs: manager)
    monkeypatch.setattr(ui.MainWindow, "_torch_version_ok", lambda self: True)
    monkeypatch.setattr(ui.MainWindow, "_models_ready", lambda self: True)
    window = _launch_upgrade_preview(monkeypatch, tmp_path)
    try:
        window._apply_devices([AudioDevice("mic", "测试麦克风", False)])
        qapp.processEvents()
        stats_geometry = window.hero.geometry()
        audio_geometry = window.scene.geometry()
        assert window.live_phase.text() == "空闲"
        assert window.live_sentence.text() == "等待说话"
        assert window.live_audio.isHidden()
        assert window.live_backlog.isHidden()

        window.start_button.click()
        assert _wait_for(lambda: window.live_phase.text() == "正在听")
        active = window.pipeline
        active.capture.on_level(0.34)
        assert window.live_audio.value() == 34 and window.live_audio.isVisible()
        assert window.live_audio.accessibleName() == "麦克风音量"

        now = time.monotonic()
        chunk = SpeechChunk(np.zeros(16000, dtype=np.float32), now - 1, now)
        active.enqueue(chunk)
        assert _wait_for(lambda: window.live_phase.text() == "正在识别"
                         and window.live_sentence.text() == "Wait near")
        active.enqueue(chunk)
        assert _wait_for(lambda: window.live_backlog.text() == "待处理 1 段"
                         and window.live_backlog.isVisible())
        finish_recognition.set()
        assert _wait_for(lambda: second_recognition_started.is_set()
                         and window.live_phase.text() == "正在翻译"
                         and window.live_sentence.text() == "Wait near the entrance")
        assert window.live_backlog.isHidden()
        finish_translation.set()
        assert _wait_for(lambda: window.live_phase.text() == "已出字幕"
                         and window.live_sentence.text() == "在入口附近等。")
        assert window.live_backlog.isHidden()
        assert window.tabs.currentWidget() is window.quick_page
        assert window.quick_page.verticalScrollBar().maximum() == 0
        assert window.hero.geometry() == stats_geometry
        assert window.scene.geometry() == audio_geometry
        window.resize(920, 640)
        qapp.processEvents()
        viewport = window.quick_page.viewport()
        for label in (window.live_phase, window.live_sentence, window.live_audio):
            assert viewport.rect().contains(QRect(label.mapTo(viewport, QPoint()), label.size()))
        assert _wait_for(lambda: window.live_phase.text() == "正在识别" and window.live_sentence.text() == "A")
        finish_second_recognition.set()
        assert _wait_for(lambda: window.live_phase.text() == "正在听")
        assert window.live_sentence.text() == "等待说话"

        token = window._trace_token
        window.stop_button.click()
        window.bridge.live_activity.emit(token, 9, "recognizing", "previous run")
        window.bridge.level.emit(token, 0.99)
        assert window.live_phase.text() == "空闲"
        assert window.live_sentence.text() == "等待说话"
        assert window.live_audio.isHidden()
        assert window.live_backlog.isHidden()
    finally:
        finish_recognition.set()
        finish_second_recognition.set()
        finish_translation.set()
        window.close()


def test_startup_waits_for_finished_update_and_offers_recovery(qapp, monkeypatch, tmp_path):
    import psutil

    from valorant_translator.ui import app as ui
    from valorant_translator.updates import github, windows

    log = tmp_path / "updates" / "last_result.txt"
    installer = log.parent / "0.6.1" / github.CPU_INSTALLER_NAME
    installer.parent.mkdir(parents=True)
    installer.touch()
    pending = log.with_suffix(".pending.txt")
    pending.write_text(f"安装器路径：{installer}\n准备启动更新器", encoding="utf-8")
    marker = log.with_suffix(".lock")
    process = psutil.Process()
    marker.write_text(f"{process.pid} {process.create_time()}", encoding="ascii")
    monkeypatch.setattr(windows, "RESULT", log)

    opened, retries, dialogs, warnings = [], [], [], []
    monkeypatch.setattr(ui.os, "startfile", opened.append, raising=False)
    monkeypatch.setattr(ui.MainWindow, "_check_update", lambda self: retries.append(True))
    monkeypatch.setattr(ui.QMessageBox, "warning", lambda _, title, message: warnings.append(message))
    choice = ["打开安装器"]
    exec_box = ui.QMessageBox.exec

    def exec_dialog(box):
        dialogs.append((box.text(), box.detailedText()))
        assert box.textFormat() == Qt.TextFormat.PlainText
        buttons = {button.text(): button for button in box.buttons()}
        assert {"打开安装器", "重试更新"} <= buttons.keys()
        QTimer.singleShot(0, box, buttons[choice[0]].click)
        QTimer.singleShot(1000, box, box.reject)
        return exec_box(box)

    monkeypatch.setattr(ui.QMessageBox, "exec", exec_dialog)
    window = _launch_upgrade_preview(monkeypatch, tmp_path)
    try:
        qapp.processEvents()
        assert not dialogs
        assert "准备启动更新器" in pending.read_text(encoding="utf-8")
        assert marker.is_file()
        with pending.open("a", encoding="utf-8") as output:
            output.write("\n更新失败：安装器返回错误代码 7")
        pending.replace(log)
        marker.unlink()

        assert _wait_for(lambda: bool(opened))
        summary, details = dialogs[0]
        assert "安装器返回错误代码 7" in summary
        assert str(installer) in summary
        assert details == log.read_text(encoding="utf-8")
        assert opened == [installer]

        choice[0] = "重试更新"
        window._show_update_result()
        assert retries == [True]

        choice[0] = "打开安装器"
        installer.unlink()
        window._show_update_result()
        assert len(warnings) == 1 and "找不到安装器" in warnings[0]
        assert opened == [installer]
        assert "安装器返回错误代码 7" in log.read_text(encoding="utf-8")
    finally:
        window.close()


def test_caption_appearance_backup_round_trip_and_legacy(qapp, monkeypatch, tmp_path):
    import json

    from valorant_translator import config
    from valorant_translator.ui import app as ui

    window = _launch_upgrade_preview(monkeypatch, tmp_path)
    path = tmp_path / "appearance.json"
    monkeypatch.setattr(ui.QFileDialog, "getSaveFileName", lambda *_: (str(path), ""))
    monkeypatch.setattr(ui.QFileDialog, "getOpenFileName", lambda *_: (str(path), ""))
    warnings = []
    monkeypatch.setattr(ui.QMessageBox, "warning", lambda *args: warnings.append(args[1]))
    try:
        window.font_spin.setValue(42)
        window.opacity_spin.setValue(35)
        window.original_check.setChecked(False)
        window.settings.cloud_access_token = "private-token"
        window.settings.model_dir = "/private/models"
        window.caption_theme_combo.setCurrentIndex(window.caption_theme_combo.findData("dark"))
        window._export_caption_appearance()
        assert json.loads(path.read_text(encoding="utf-8")) == {
            "format": "samefreq-caption-appearance", "version": 1,
            "appearance": {"font_size": 42, "overlay_opacity": 35, "show_original": False, "caption_theme": "dark"},
        }

        window.font_spin.setValue(28)
        window.opacity_spin.setValue(65)
        window.original_check.setChecked(True)
        window.caption_theme_combo.setCurrentIndex(window.caption_theme_combo.findData("light"))
        window._import_caption_appearance()
        assert window.caption_theme_combo.currentData() == window.settings.caption_theme == "dark"
        assert (window.font_spin.value(), window.opacity_spin.value(), window.original_check.isChecked()) == (
            42, 35, False,
        )
        assert window.overlay.settings is window.settings
        assert Settings.load() == window.settings

        path.write_text('{"font_size": 31, "hotkey": "<alt>+x", "cloud_access_token": "other-token"}',
                        encoding="utf-8")
        original_hotkeys = window.settings.hotkey, window.settings.ptt_hotkey
        window._import_caption_appearance()
        saved = Settings.load()
        assert (saved.font_size, saved.overlay_opacity, saved.show_original) == (31, 35, False)
        assert (saved.hotkey, saved.ptt_hotkey) == original_hotkeys
        assert (saved.cloud_access_token, saved.model_dir) == ("private-token", "/private/models")
        assert not warnings

        max_bytes = 1024 * 1024
        path.write_bytes(b'{"font_size": 32}'.ljust(max_bytes))
        window._import_caption_appearance()
        saved = Settings.load()
        assert saved.font_size == window.font_spin.value() == 32

        original_bytes = config.CONFIG_FILE.read_bytes()
        for invalid in (b"{", b'{"font_size": 45, "overlay_opacity": true}', b'{"font_size": 61}',
                        b'{"format": "samefreq-caption-appearance", "version": 2, "appearance": {}}',
                        b'{"font_size": 45}'.ljust(max_bytes + 1),
                        b'{"font_size": 45, "unknown": "\xff"}'):
            path.write_bytes(invalid)
            window._import_caption_appearance()
            assert config.CONFIG_FILE.read_bytes() == original_bytes
            assert (window.font_spin.value(), window.opacity_spin.value(), window.original_check.isChecked()) == (
                32, 35, False,
            )
            assert window.settings == saved
        assert len(warnings) == 6
        with pytest.raises(ValueError):
            window.settings.export_caption_appearance(config.CONFIG_FILE)
        assert config.CONFIG_FILE.read_bytes() == original_bytes
        with pytest.raises(ValueError):
            Settings(font_size="private-data").export_caption_appearance(path)
        assert b"private-data" not in path.read_bytes()
    finally:
        window.close()


@pytest.fixture
def hotkey_keyboard(monkeypatch):
    """Keep pynput parsing real when the headless backend aliases modifiers."""
    import os
    import sys
    from enum import Enum

    previous_modules = set(sys.modules)
    temporary_backend = False
    try:
        try:
            from pynput import keyboard
        except ImportError:
            if not sys.platform.startswith("linux") or os.environ.get("DISPLAY"):
                raise
            temporary_backend = True
            monkeypatch.setenv("PYNPUT_BACKEND_KEYBOARD", "dummy")
            monkeypatch.setenv("PYNPUT_BACKEND_MOUSE", "dummy")
            from pynput import keyboard

        def parses_distinct_modifiers():
            names = ("ctrl", "shift", "alt")
            expected = {keyboard.Key[name] for name in names}
            if len(expected) != len(names):
                return False
            try:
                return set(keyboard.HotKey.parse("<ctrl>+<shift>+<alt>+T")) == (
                    expected | {keyboard.KeyCode.from_char("t")}
                )
            except ValueError:
                return False

        if not parses_distinct_modifiers() and keyboard.Key is keyboard._base.Key:
            # The dummy backend exports the base enum, whose modifier values
            # are aliases. Replace only the lookup and normalization values
            # used by HotKey.parse, leaving its parsing logic untouched.
            modifiers = Enum("TestModifiers", "ctrl shift alt")
            monkeypatch.setattr(keyboard, "Key", modifiers)
            monkeypatch.setattr(keyboard, "_NORMAL_MODIFIERS",
                                {key: key for key in modifiers})
        assert parses_distinct_modifiers()
        yield keyboard
    finally:
        if temporary_backend:
            for name in set(sys.modules) - previous_modules:
                if name == "pynput" or name.startswith("pynput."):
                    sys.modules.pop(name, None)


def test_hotkey_presets_and_manual_validation(qapp, monkeypatch, tmp_path, hotkey_keyboard):
    from valorant_translator import config
    from valorant_translator.ui.texts import tr

    window = _launch_upgrade_preview(monkeypatch, tmp_path)
    persisted = []
    restarts = []
    save = Settings.save

    def track_save(settings):
        save(settings)
        persisted.append((settings.hotkey, settings.ptt_hotkey))

    monkeypatch.setattr(Settings, "save", track_save)
    monkeypatch.setattr(window, "_start_hotkey", lambda: restarts.append(
        (window.settings.hotkey, window.settings.ptt_hotkey)
    ))
    presets = [
        ("<ctrl>+<shift>+t", "<ctrl>+<shift>+z"),
        ("<alt>+t", "<alt>+z"),
        ("<ctrl>+<alt>+t", "<ctrl>+<alt>+z"),
    ]

    def assert_pair(pair, index):
        assert (window.hotkey_edit.text(), window.ptt_hotkey_edit.text()) == pair
        assert (window.settings.hotkey, window.settings.ptt_hotkey) == pair
        saved = Settings.load()
        assert (saved.hotkey, saved.ptt_hotkey) == pair
        assert window.hotkey_preset.currentIndex() == index

    try:
        assert_pair(presets[0], 0)
        window.hotkey_preset.setCurrentIndex(1)
        assert not persisted and not restarts
        assert (window.settings.hotkey, window.settings.ptt_hotkey) == presets[0]
        for index in (1, 2, 0):
            count = len(persisted)
            window.hotkey_preset.setCurrentIndex(index)
            window.hotkey_preset.activated.emit(index)
            assert persisted[count:] == restarts[count:] == [presets[index]]
            assert_pair(presets[index], index)

        window.hotkey_edit.setText(" <alt>+r ")
        window.hotkey_edit.editingFinished.emit()
        custom = ("<alt>+r", presets[0][1])
        assert_pair(custom, 3)
        assert window.hotkey_preset.currentText() == tr("app.hotkey_custom")
        assert persisted[-1] == restarts[-1] == custom
        window.ptt_hotkey_edit.setText("<alt>+v")
        window.ptt_hotkey_edit.editingFinished.emit()
        custom = ("<alt>+r", "<alt>+v")
        assert_pair(custom, 3)
        assert persisted[-1] == restarts[-1] == custom

        original_bytes = config.CONFIG_FILE.read_bytes()
        count = len(persisted)
        for bad_toggle, bad_talk in (
            ("<unknown>+r", custom[1]),
            (custom[0], "  "),
            (custom[0], "r+<alt>"),
            (custom[0], "<ctrl>+<alt>+r"),
            ("<ctrl>+<alt>+v", custom[1]),
        ):
            window.hotkey_edit.setText(bad_toggle)
            window.ptt_hotkey_edit.setText(bad_talk)
            window.hotkey_edit.editingFinished.emit()
            assert_pair(custom, 3)
            assert config.CONFIG_FILE.read_bytes() == original_bytes
            assert len(persisted) == len(restarts) == count
            assert window.statusBar().currentMessage() == tr("app.hotkey_invalid")

        def failed_save(_):
            raise OSError("simulated failed write")

        with monkeypatch.context() as patch:
            patch.setattr(Settings, "save", failed_save)
            window.hotkey_preset.setCurrentIndex(1)
            window.hotkey_preset.activated.emit(1)
        assert_pair(custom, 3)
        assert config.CONFIG_FILE.read_bytes() == original_bytes
        assert len(persisted) == len(restarts) == count
        assert window.statusBar().currentMessage() == tr("app.hotkey_save_error")
    finally:
        window.close()


def test_legacy_invalid_hotkeys_keep_fallback_and_allow_other_saves(qapp, monkeypatch, tmp_path, hotkey_keyboard):
    from valorant_translator.ui import app as ui
    from valorant_translator.ui.texts import tr

    start_hotkey = ui.MainWindow._start_hotkey
    legacy = (" <invalid> ", "")
    (tmp_path / "settings.json").write_text(
        '{"hotkey": " <invalid> ", "ptt_hotkey": ""}', encoding="utf-8",
    )
    window = _launch_upgrade_preview(monkeypatch, tmp_path)
    listener = SimpleNamespace(start=lambda: None, stop=lambda: None)
    statuses = []
    toggles = []
    hotkey = hotkey_keyboard.HotKey

    def track_hotkey(keys, callback):
        toggles.append(keys)
        return hotkey(keys, callback)

    track_hotkey.parse = hotkey.parse
    monkeypatch.setattr(hotkey_keyboard, "HotKey", track_hotkey)
    monkeypatch.setattr(hotkey_keyboard, "Listener", lambda **_: listener)
    monkeypatch.setattr(window, "_talk_status", statuses.append)
    try:
        start_hotkey(window)
        assert window.hotkey_listener is listener
        assert toggles == [set(hotkey.parse("<ctrl>+<shift>+t"))]
        assert statuses == [tr("app.0309"), tr("app.0310")]
        assert window.hotkey_preset.currentText() == tr("app.hotkey_custom")

        def unexpected_parse(_):
            pytest.fail("Unchanged legacy shortcuts must not be revalidated")

        monkeypatch.setattr(track_hotkey, "parse", unexpected_parse)
        window.hotkey_edit.editingFinished.emit()
        window.ptt_hotkey_edit.editingFinished.emit()
        window.ptt_hotkey_edit.setText("<staged-unsaved>")
        window.font_spin.setValue(37)
        saved = Settings.load()
        assert saved.font_size == 37
        assert (saved.hotkey, saved.ptt_hotkey) == (window.settings.hotkey, window.settings.ptt_hotkey) == legacy
        assert window.hotkey_listener is listener
    finally:
        window.close()


def test_runtime_selfcheck_stays_read_only_and_ignores_stale_results(qapp, monkeypatch, tmp_path):
    import socket
    import threading
    from unittest.mock import Mock

    from valorant_translator import config
    from valorant_translator.audio.capture import AudioDevice
    from valorant_translator.ui.texts import tr

    window = _launch_upgrade_preview(monkeypatch, tmp_path)
    window.settings.device_id = "private-capture-id"
    window.settings.cloud_access_token = "secret-token"
    window.settings.model_dir = str(tmp_path / "private-model-path")
    window.settings.save()
    original_bytes = config.CONFIG_FILE.read_bytes()
    original_settings = Settings.load()
    window.pipeline = pipeline = Mock()
    window._live_caption = "private spoken text"
    devices = [AudioDevice(window.settings.device_id, "private-device-name", True)]
    started = threading.Event()
    release = threading.Event()
    calls = []

    def enumerate_devices():
        calls.append(threading.get_ident())
        started.set()
        if not release.wait(5):
            raise TimeoutError("test did not release enumeration")
        return devices

    monkeypatch.setattr(window, "_enumerate_audio_devices", enumerate_devices)
    monkeypatch.setattr(window, "_torch_version_ok", Mock(side_effect=RuntimeError("private torch exception")))
    save = Mock(side_effect=AssertionError("self-check wrote configuration"))
    network = Mock(side_effect=AssertionError("self-check accessed network"))
    monkeypatch.setattr(Settings, "save", save)
    monkeypatch.setattr(socket.socket, "connect", network)
    apply_devices = Mock(side_effect=AssertionError("self-check applied devices"))
    monkeypatch.setattr(window, "_apply_devices", apply_devices)
    try:
        window.tabs.setCurrentWidget(window.runtime_page)
        window.selfcheck_button.click()
        assert started.wait(3)
        token = window._selfcheck_pending[0]
        window._start_selfcheck()
        window.bridge.selfcheck_done.emit(object(), (("whisper", "ready"),))
        assert not window.selfcheck_button.isEnabled()
        assert window.selfcheck_result.text() == tr("selfcheck.running")
        assert calls != [threading.get_ident()] and len(calls) == 1

        window.settings.microphone_id = "private-disconnected-mic-id"
        release.set()
        assert _wait_for(window.selfcheck_button.isEnabled)
        assert window.selfcheck_result.text() == tr("selfcheck.selection_changed")
        window.settings.microphone_id = original_settings.microphone_id

        window.selfcheck_button.click()
        window.bridge.selfcheck_done.emit(token, (("whisper", "ready"),))
        assert _wait_for(window.selfcheck_button.isEnabled)
        report = window.selfcheck_result.text()
        assert len(report.splitlines()) == 6
        for item, status in (("capture", "ready"), ("microphone", "not_set"), ("torch", "error"),
                             ("cuda", "cuda_not_selected")):
            assert tr("selfcheck.line", item=tr(f"selfcheck.item.{item}"),
                      status=tr(f"selfcheck.status.{status}")) in report
        for sentinel in ("private", "secret-token", str(tmp_path)):
            assert sentinel not in report

        assert len(calls) == 2
        assert window.pipeline is pipeline and pipeline.mock_calls == []
        assert window._live_caption == "private spoken text"
        assert window.settings == original_settings
        assert config.CONFIG_FILE.read_bytes() == original_bytes
        save.assert_not_called()
        network.assert_not_called()
        apply_devices.assert_not_called()
        window._torch_version_ok.assert_called_with(metadata_only=True)
    finally:
        release.set()
        window.pipeline = None
        window.close()


@pytest.mark.parametrize(("game", "opacity", "baseline"), [
    ("valorant", 65, "d9e69303157c3fddf2255d1a2d1d92c0d1c8c25a1d6aeb51e0dfe23be1c9c552"),
    ("cs2", 0, "e1f0e0e544ed4da1a371804147f08a3a5ff2a61c130b0c35334a6ad74b6b3891"),
    ("apex", 100, "458d51b74d86790e886407db8d7a2741fbff3c1aa220d4117a8182bf8fba90b0"),
])
def test_follow_game_caption_theme_matches_baseline(qapp, monkeypatch, game, opacity, baseline):
    from hashlib import sha256

    from valorant_translator.ui import overlay

    # Opacity endpoints retain b9ba3a9 styling. The 65% sample uses translucent backing.
    monkeypatch.setattr(overlay, "display_style", lambda: "BASELINE_FONT_STYLE")
    widget = SubtitleOverlay(Settings(game=game, overlay_opacity=opacity))
    try:
        assert all(sha256(row[0].styleSheet().encode()).hexdigest() == baseline for row in widget.rows)
    finally:
        widget.close()


def test_caption_theme_persistence_import_and_rollback(qapp, monkeypatch, tmp_path):
    import json
    from unittest.mock import Mock

    from valorant_translator import config
    from valorant_translator.ui import app as ui, tokens

    settings_file = tmp_path / "settings.json"
    settings_file.write_text('{"caption_theme": ["unknown"], "font_size": 35}', encoding="utf-8")
    window = _launch_upgrade_preview(monkeypatch, tmp_path)
    path = tmp_path / "appearance.json"
    monkeypatch.setattr(ui.QFileDialog, "getOpenFileName", lambda *_: (str(path), ""))
    warning = Mock()
    monkeypatch.setattr(ui.QMessageBox, "warning", warning)
    overlay = window.overlay
    overlay.add_subtitle("Caption sentinel", "Original sentinel", duration=60)
    entries = list(overlay.entries)
    window.pipeline = Mock()
    main_style = window.styleSheet()
    state = (overlay.pos(), overlay.size(), window.settings.overlay_opacity, window.settings.click_through)
    saved_themes = []
    save = Settings.save

    def track_save(settings):
        save(settings)
        saved_themes.append(settings.caption_theme)

    monkeypatch.setattr(Settings, "save", track_save)

    def choose(theme):
        window.caption_theme_combo.setCurrentIndex(window.caption_theme_combo.findData(theme))

    def assert_theme(theme):
        assert window.caption_theme_combo.currentData() == window.settings.caption_theme == theme
        assert Settings.load().caption_theme == theme
        assert window.overlay is overlay and overlay.entries == entries
        assert window.styleSheet() == main_style
        assert (overlay.pos(), overlay.size(), window.settings.overlay_opacity, window.settings.click_through) == state
        assert window.pipeline.mock_calls == []
        if theme in tokens.CAPTION_PALETTES:
            palette = tokens.CAPTION_PALETTES[theme]
            style = overlay.rows[0][0].styleSheet()
            if theme == "dark":
                from valorant_translator.ui.glass import rgba
                assert "QFrame#captionBacking { background: qlineargradient" in style
                assert f"stop:.36 {rgba(palette.background, 199)}" in style
            else:
                assert f"background: {palette.background};" in style
            assert f"color: {palette.text};" in overlay.rows[0][0].styleSheet()

    def write_v1(**extra):
        path.write_text(json.dumps({
            "format": "samefreq-caption-appearance", "version": 1,
            "appearance": {"font_size": 36, "overlay_opacity": state[2], "show_original": True, **extra},
        }), encoding="utf-8")

    try:
        assert_theme("game")
        assert window.font_spin.value() == 35
        for theme in ("dark", "light", "high_contrast", "game"):
            choose(theme)
            assert_theme(theme)
        assert saved_themes == ["dark", "light", "high_contrast", "game"]

        write_v1(caption_theme="light")
        window._import_caption_appearance()
        assert_theme("light")
        assert window.font_spin.value() == 36
        assert saved_themes[-1:] == ["light"] and len(saved_themes) == 5

        write_v1()
        window._import_caption_appearance()
        path.write_text('{"font_size": 37}', encoding="utf-8")
        window._import_caption_appearance()
        assert window.font_spin.value() == 37
        assert_theme("light")
        assert saved_themes[5:] == ["light", "light"]

        original_bytes = config.CONFIG_FILE.read_bytes()
        write_v1(caption_theme="private-invalid-value")
        window._import_caption_appearance()
        assert config.CONFIG_FILE.read_bytes() == original_bytes
        assert window.font_spin.value() == 37
        assert_theme("light")
        assert warning.call_count == 1

        with monkeypatch.context() as patch:
            patch.setattr(config, "_write_json", Mock(side_effect=OSError("write failure")))
            choose("dark")
            assert_theme("light")
            write_v1(caption_theme="high_contrast")
            window._import_caption_appearance()
            assert_theme("light")
        assert config.CONFIG_FILE.read_bytes() == original_bytes
        assert window.font_spin.value() == 37
        assert saved_themes[5:] == ["light", "light"]
        assert warning.call_count == 2
    finally:
        window.pipeline = None
        window.close()


def test_caption_theme_opaque_palette_contrast():
    from valorant_translator.ui.tokens import CAPTION_PALETTES

    def luminance(color):
        rgb = [int(color[index:index + 2], 16) / 255 for index in (1, 3, 5)]
        linear = [value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4 for value in rgb]
        return sum(value * weight for value, weight in zip(linear, (0.2126, 0.7152, 0.0722), strict=True))

    for theme in ("light", "high_contrast"):
        colors = CAPTION_PALETTES[theme]
        for ink, surface in ((colors.text, colors.background), (colors.muted, colors.background),
                             (colors.text, colors.panel)):
            low, high = sorted((luminance(ink), luminance(surface)))
            assert (high + 0.05) / (low + 0.05) >= 7


def test_named_hotkey_profiles_load_without_rewriting(tmp_path, monkeypatch):
    import json

    from valorant_translator import config

    path = tmp_path / "settings.json"
    monkeypatch.setattr(config, "APP_DIR", tmp_path)
    monkeypatch.setattr(config, "CONFIG_FILE", path)
    pair = ["<alt>+t", "<alt>+z"]
    data = {"hotkey": pair[0], "ptt_hotkey": pair[1], "font_size": 41}

    def load():
        previous = json.dumps(data).encode()
        path.write_bytes(previous)
        settings = Settings.load()
        assert path.read_bytes() == previous
        assert [settings.hotkey, settings.ptt_hotkey] == pair
        assert settings.font_size == 41
        return settings

    old = load()
    assert old.hotkey_profiles == {} and not old.active_hotkey_profile
    data.update(hotkey_profiles={
        "": pair, "x" * 33: pair, "Alt+T/Z": pair, "自定义": pair, "broken": {},
        "bad length": [pair[0]], "bad type": [pair[0], 42], "empty chord": [pair[0], " "],
        " Main ": pair, "MAIN": ["a", "z"], "Only structural": ["<unknown>", "z"],
        **{f"Profile {i}": pair for i in range(25)},
    }, active_hotkey_profile=" Main ")
    settings = load()
    assert settings.active_hotkey_profile == "Main"
    assert list(settings.hotkey_profiles) == ["Main", "Only structural", *(f"Profile {i}" for i in range(18))]
    data["active_hotkey_profile"] = "Only structural"
    assert not load().active_hotkey_profile
    data["hotkey_profiles"] = []
    assert load().hotkey_profiles == {}


def test_named_hotkey_profiles_save_switch_delete_and_restart(qapp, monkeypatch, tmp_path, hotkey_keyboard):
    from unittest.mock import Mock

    from valorant_translator.ui import app as ui
    from valorant_translator.ui.texts import tr

    window = _launch_upgrade_preview(monkeypatch, tmp_path)
    prompt = Mock()
    monkeypatch.setattr(ui.QInputDialog, "getItem", prompt)
    listener = Mock()
    monkeypatch.setattr(window, "_start_hotkey", listener)
    defaults = ["<ctrl>+<shift>+t", "<ctrl>+<shift>+z"]
    alt = ["<alt>+t", "<alt>+z"]

    def choose(name):
        index = window.hotkey_profile.findData(name)
        assert index >= 0
        window.hotkey_profile.setCurrentIndex(index)
        window.hotkey_profile.activated.emit(index)

    def save(name):
        prompt.return_value = name, True
        window._save_hotkey_profile()

    def state(name, pair):
        assert window.hotkey_profile.currentData() == window.settings.active_hotkey_profile == name
        assert [window.hotkey_edit.text(), window.ptt_hotkey_edit.text()] == pair
        assert [window.settings.hotkey, window.settings.ptt_hotkey] == pair
        assert Settings.load() == window.settings

    try:
        save("  First  ")
        save("同" * 32)
        state("同" * 32, defaults)
        assert window.settings.hotkey_profiles == {"First": defaults, "同" * 32: defaults}
        for name, notice in (("first", "duplicate"), (" ", "invalid_name"),
                             ("a" * 33, "invalid_name"), ("Alt+T / Alt+Z", "invalid_name")):
            save(name)
            state("同" * 32, defaults)
            assert window.statusBar().currentMessage() == tr(f"app.hotkey_profile_{notice}")

        choose("First")
        state("First", defaults)
        listener.assert_not_called()
        window.hotkey_preset.activated.emit(0)
        state("", defaults)
        listener.assert_not_called()
        window.hotkey_preset.activated.emit(1)
        state("", alt)
        assert listener.call_count == 1
        save("Second")
        state("Second", alt)
        assert listener.call_count == 1
        choose("First")
        state("First", defaults)
        assert listener.call_count == 2
        window.hotkey_edit.setText("<alt>+r")
        window.hotkey_edit.editingFinished.emit()
        state("", ["<alt>+r", defaults[1]])
        assert listener.call_count == 3
        choose("Second")
        state("Second", alt)
        assert listener.call_count == 4

        reopened = _launch_upgrade_preview(monkeypatch, tmp_path)
        try:
            assert reopened.hotkey_profile.currentData() == "Second"
            assert reopened.hotkey_edit.text() == alt[0]
        finally:
            reopened.close()
        prompt.return_value = "Second", True
        window._delete_hotkey_profile()
        state("", alt)
        assert "Second" not in window.settings.hotkey_profiles
        assert listener.call_count == 4

        for index in range(18):
            save(f"Profile {index}")
        assert len(window.settings.hotkey_profiles) == 20
        save("Overflow")
        state("Profile 17", alt)
        assert len(window.settings.hotkey_profiles) == 20
        assert window.statusBar().currentMessage() == tr("app.hotkey_profile_limit")
        assert listener.call_count == 4
    finally:
        window.close()


@pytest.mark.parametrize("operation", ["save", "switch", "delete"])
def test_named_hotkey_profile_write_failure_rolls_back(qapp, monkeypatch, tmp_path, hotkey_keyboard, operation):
    import json
    from unittest.mock import Mock

    from valorant_translator import config
    from valorant_translator.ui import app as ui
    from valorant_translator.ui.texts import tr

    path = tmp_path / "settings.json"
    alt = ["<alt>+t", "<alt>+z"]
    path.write_text(json.dumps({
        "hotkey": alt[0], "ptt_hotkey": alt[1], "active_hotkey_profile": "A",
        "hotkey_profiles": {"A": alt, "B": ["<ctrl>+t", "<ctrl>+z"]},
    }), encoding="utf-8")
    window = _launch_upgrade_preview(monkeypatch, tmp_path)
    listener = Mock()
    monkeypatch.setattr(window, "_start_hotkey", listener)
    original = path.read_bytes()
    original_settings = Settings.load()

    def choose(name):
        index = window.hotkey_profile.findData(name)
        window.hotkey_profile.setCurrentIndex(index)
        window.hotkey_profile.activated.emit(index)

    def unchanged():
        assert path.read_bytes() == original and window.settings == original_settings
        assert window.hotkey_profile.currentData() == "A"
        assert [window.hotkey_edit.text(), window.ptt_hotkey_edit.text()] == alt
        listener.assert_not_called()

    try:
        write = Mock(side_effect=OSError("injected atomic write failure"))
        monkeypatch.setattr(config, "_write_json", write)
        if operation == "switch":
            choose("B")
        else:
            monkeypatch.setattr(ui.QInputDialog, "getItem", lambda *_, **__: ("New" if operation == "save" else "A", True))
            if operation == "save":
                window._save_hotkey_profile()
            else:
                window._delete_hotkey_profile()
        unchanged()
        write.assert_called_once()
        assert window.statusBar().currentMessage() == tr("app.hotkey_save_error")
    finally:
        window.close()


def test_named_hotkey_profile_visibility_is_read_only(qapp, monkeypatch, tmp_path, hotkey_keyboard):
    import builtins
    import json
    from unittest.mock import Mock

    from valorant_translator.ui.texts import tr

    path = tmp_path / "settings.json"
    profiles = {
        "Bad syntax": ["<unknown>", "z"],
        "Toggle subset": ["<alt>+t", "<ctrl>+<alt>+t"],
        "Talk subset": ["<ctrl>+<alt>+z", "<alt>+z"],
        "Good": ["<alt>+t", "<alt>+z"],
    }
    path.write_text(json.dumps({
        "hotkey": "<unknown>", "ptt_hotkey": "z", "active_hotkey_profile": "Bad syntax",
        "hotkey_profiles": profiles,
    }), encoding="utf-8")
    window = _launch_upgrade_preview(monkeypatch, tmp_path)
    restart = Mock()
    monkeypatch.setattr(window, "_start_hotkey", restart)
    original = path.read_bytes()

    def names():
        return [window.hotkey_profile.itemData(i) for i in range(window.hotkey_profile.count())]

    def unchanged():
        assert path.read_bytes() == original
        assert window.settings.hotkey_profiles == profiles
        assert window.settings.active_hotkey_profile == "Bad syntax"
        assert (window.hotkey_edit.text(), window.ptt_hotkey_edit.text()) == ("<unknown>", "z")
        restart.assert_not_called()

    try:
        assert names() == ["", "Good"]
        assert window.hotkey_profile.currentData() == ""
        unchanged()

        original_import = builtins.__import__

        def without_pynput(name, *args, **kwargs):
            if name == "pynput":
                raise ImportError("injected unavailable parser")
            return original_import(name, *args, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(builtins, "__import__", without_pynput)
            window._sync_hotkey_inputs()
            assert names() == ["", *profiles]
            assert window.hotkey_profile.toolTip() == tr("app.hotkey_profiles_unverified")
            index = window.hotkey_profile.findData("Good")
            window.hotkey_profile.setCurrentIndex(index)
            window.hotkey_profile.activated.emit(index)
            assert window.statusBar().currentMessage() == tr("app.hotkey_validation_unavailable")
            unchanged()

        window._sync_hotkey_inputs()
        assert names() == ["", "Good"]
        assert window.hotkey_profile.toolTip() == ""
        index = window.hotkey_profile.findData("Good")
        window.hotkey_profile.setCurrentIndex(index)
        window.hotkey_profile.activated.emit(index)
        saved = Settings.load()
        assert saved.active_hotkey_profile == "Good"
        assert saved.hotkey_profiles == profiles
        assert [saved.hotkey, saved.ptt_hotkey] == profiles["Good"]
        restart.assert_called_once_with()
    finally:
        window.close()


def test_caption_frame_geometry_defaults_scaling_and_work_area():
    from PySide6.QtCore import QSize

    from valorant_translator.ui.overlay import caption_frame_geometry

    screen = QRect(0, 0, 1920, 1080)
    work = QRect(0, 40, 1920, 1040)
    for scale, size in ((50, (380, 80)), (100, (760, 160)), (150, (1140, 240))):
        assert caption_frame_geometry(screen, work, QPoint(80, 80), scale, QSize(0, 0)) == QRect(80, 80, *size)
    assert caption_frame_geometry(screen, work, QPoint(0, 0), 100, QSize(0, 0)) == QRect(0, 40, 760, 160)

    second = QRect(-1000, -300, 1000, 700)
    inset = QRect(-970, -280, 970, 650)
    assert caption_frame_geometry(second, inset, QPoint(50, 40), 100, QSize(0, 0)) == QRect(-950, -260, 760, 130)
    assert caption_frame_geometry(second, inset, QPoint(900, 670), 100, QSize(8, 30)) == QRect(-768, 210, 760, 130)
    for size, expected in (((400, 300), (240, 80)), ((800, 600), (320, 80))):
        area = QRect(0, 0, *size)
        assert caption_frame_geometry(area, area, QPoint(), 50, QSize(0, 0)).size() == QSize(*expected)
    decorated = QRect(0, 0, 245, 95)
    assert caption_frame_geometry(decorated, decorated, QPoint(40, 40), 50, QSize(10, 30)) == QRect(0, 0, 235, 65)
    tiny = QRect(-42, 13, 41, 27)
    assert caption_frame_geometry(second, tiny, QPoint(999, 999), 150, QSize(0, 0)) == tiny


@pytest.mark.parametrize(("raw", "expected"), [(True, 100), ("75", 100), (75.0, 100), (None, 100),
                                               (49, 100), (151, 100), (50, 50), (150, 150)])
def test_caption_frame_scale_load_is_strict(tmp_path, monkeypatch, raw, expected):
    import json

    from valorant_translator import config

    file = tmp_path / "settings.json"
    monkeypatch.setattr(config, "CONFIG_FILE", file)
    original = json.dumps({"caption_frame_scale": raw, "overlay_x": -50, "caption_theme": "light"}).encode()
    file.write_bytes(original)
    saved = Settings.load()
    assert (saved.caption_frame_scale, saved.overlay_x, saved.caption_theme) == (expected, -50, "light")
    assert file.read_bytes() == original


def test_caption_frame_scale_applies_to_live_overlay_and_rolls_back(qapp, monkeypatch, tmp_path):
    import json
    from unittest.mock import Mock

    from valorant_translator import config
    from valorant_translator.ui.texts import tr

    file = tmp_path / "settings.json"
    file.write_text(json.dumps({
        "overlay_x": 50, "overlay_y": 60, "overlay_screen": 99, "caption_theme": "light",
        "overlay_opacity": 47, "normal_window": False, "click_through": True,
    }), encoding="utf-8")
    window = _launch_upgrade_preview(monkeypatch, tmp_path)
    overlay = window.overlay
    overlay.add_subtitle("Caption text", "Original text", duration=60, reverse=True)
    entries = list(overlay.entries)
    window.pipeline = Mock(settings=SimpleNamespace())
    scale = window.caption_frame_scale_spin
    screen = qapp.screens()[0]
    work = screen.availableGeometry()
    base_width = min(760, max(320, int(work.width() * 0.8)))
    base_height = min(160, max(100, int(work.height() * 0.2)))
    initial_pos = screen.geometry().topLeft() + QPoint(50, 60)
    panel, _, _, _, copy, _ = overlay.rows[-1]
    qapp.processEvents()
    initial_panel_width = panel.width()
    palette = overlay.rows[-1][0].styleSheet()
    try:
        assert scale.value() == 100
        assert overlay.isVisible() and panel.isVisible()
        assert (overlay.width(), overlay.height(), overlay.pos()) == (base_width, base_height, initial_pos)
        assert overlay.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        assert not copy.isVisible()

        scale.setValue(50)
        qapp.processEvents()
        assert (overlay.width(), overlay.height()) == (max(240, round(base_width / 2)),
                                                       max(80, round(base_height / 2)))
        assert panel.width() < initial_panel_width
        window.font_spin.setValue(32)
        assert (overlay.width(), overlay.height()) == (max(240, round(base_width / 2)),
                                                       max(80, round(base_height / 2)))
        assert overlay.entries == entries and overlay.label.text() == "Caption text"
        assert overlay.pos() == initial_pos
        assert "#F5F5F5" in palette and "#F5F5F5" in panel.styleSheet()
        assert overlay.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        assert not copy.isVisible()
        saved = Settings.load()
        assert (saved.caption_frame_scale, saved.font_size, saved.caption_theme, saved.overlay_opacity) == (
            50, 32, "light", 47,
        )
        assert (saved.overlay_screen, saved.overlay_x, saved.overlay_y) == (99, 50, 60)
        assert window.pipeline.mock_calls == []

        appearance = tmp_path / "appearance.json"
        window.settings.export_caption_appearance(appearance)
        assert "caption_frame_scale" not in json.loads(appearance.read_text())["appearance"]
        appearance.write_text('{"font_size": 33, "caption_frame_scale": 150}', encoding="utf-8")
        window.settings.import_caption_appearance(appearance)
        assert window.settings.caption_frame_scale == Settings.load().caption_frame_scale == 50

        original = config.CONFIG_FILE.read_bytes()
        previous_geometry = overlay.geometry()
        with monkeypatch.context() as patch:
            write = Mock(side_effect=OSError("injected write failure"))
            patch.setattr(config, "_write_json", write)
            scale.setValue(150)
            write.assert_called_once()
        assert scale.value() == window.settings.caption_frame_scale == 50
        assert overlay.geometry() == previous_geometry and overlay.entries == entries
        assert config.CONFIG_FILE.read_bytes() == original
        assert window.statusBar().currentMessage() == tr("app.caption_frame_scale_save_error")

        reopened = _launch_upgrade_preview(monkeypatch, tmp_path)
        try:
            assert reopened.caption_frame_scale_spin.value() == 50
            assert reopened.settings.caption_theme == "light" and reopened.font_spin.value() == 33
            assert reopened.overlay.size() == overlay.size()
        finally:
            reopened.close()
    finally:
        window.pipeline = None
        window.close()


def test_caption_frame_drag_saves_screen_relative_coordinates(qapp, monkeypatch, tmp_path):
    from PySide6.QtGui import QGuiApplication

    from valorant_translator import config

    left = SimpleNamespace(geometry=lambda: QRect(-1100, -200, 1100, 800),
                           availableGeometry=lambda: QRect(-1070, -160, 1070, 760))
    right = SimpleNamespace(geometry=lambda: QRect(0, 0, 1280, 800),
                            availableGeometry=lambda: QRect(0, 0, 1280, 800))
    monkeypatch.setattr(QGuiApplication, "screens", lambda: [right, left])
    monkeypatch.setattr(config, "APP_DIR", tmp_path)
    monkeypatch.setattr(config, "CONFIG_FILE", tmp_path / "settings.json")
    settings = Settings(overlay_screen=-1, normal_window=False)
    overlay = SubtitleOverlay(settings)
    try:
        assert overlay.pos() == QPoint(80, 80)
        overlay.move(-1090, -180)
        overlay.drag_anchor = QPoint(0, 0)
        overlay.mouseReleaseEvent(None)
        assert (settings.overlay_screen, settings.overlay_x, settings.overlay_y) == (1, 10, 20)
        assert overlay.pos() == QPoint(-1070, -160)
        saved = Settings.load()
        assert (saved.overlay_screen, saved.overlay_x, saved.overlay_y) == (1, 10, 20)
    finally:
        overlay.close()


@pytest.mark.parametrize(("saved_index", "display_index"), [(99, 1), (-1, 0), ("1", 0), (True, 0)])
def test_caption_frame_screen_fallback_matches_selector_without_persisting(
        qapp, monkeypatch, tmp_path, saved_index, display_index):
    import json

    from PySide6.QtGui import QGuiApplication

    screen_areas = [QRect(0, 0, 1280, 800), QRect(-1100, -200, 1100, 800)]
    screens = [
        SimpleNamespace(name=lambda: "Display", geometry=lambda area=area: area,
                        availableGeometry=lambda area=area: area.adjusted(0, 40, 0, 0))
        for area in screen_areas
    ]
    monkeypatch.setattr(QGuiApplication, "screens", lambda: screens)
    file = tmp_path / "settings.json"
    file.write_text(json.dumps({"overlay_screen": saved_index, "normal_window": False}), encoding="utf-8")
    window = _launch_upgrade_preview(monkeypatch, tmp_path)
    expected = screen_areas[display_index].topLeft() + QPoint(80, 80)
    try:
        assert window.screen_combo.currentData() == display_index
        assert window.overlay.pos() == expected
        window.font_spin.setValue(37)
        assert window.overlay.pos() == expected
        assert window.screen_combo.currentData() == display_index
        persisted = json.loads(file.read_text(encoding="utf-8"))
        assert type(persisted["overlay_screen"]) is type(saved_index)
        assert persisted["overlay_screen"] == saved_index
        assert (persisted["overlay_x"], persisted["overlay_y"]) == (80, 80)
    finally:
        window.close()


@pytest.mark.parametrize("code,spoken", [("ja", "ラッシュA"), ("ko", "러쉬A")])
def test_pair_result_in_bilingual_overlay(qapp, monkeypatch, tmp_path, code, spoken):
    window = _launch_upgrade_preview(monkeypatch, tmp_path)
    try:
        window.settings.show_original = True
        window._result(SubtitleResult(spoken, "快攻 A。", code, 0.2, 0.1, 0.35))
        qapp.processEvents()
        assert spoken in window.original_label.text()
        assert window.overlay.rows[-1][2].text() == spoken
        assert window.overlay.rows[-1][3].text() == "快攻 A。"
    finally:
        window.close()


def test_samefreq_navigation_wave_and_motion(qapp, monkeypatch, tmp_path):
    from valorant_translator.ui.signal_glass import Switch

    window = _launch_upgrade_preview(monkeypatch, tmp_path)
    try:
        assert window.windowTitle() == "同频 SameFreq"
        assert not window.windowIcon().isNull()
        buttons = window.nav.buttons()
        assert len({b.y() for b in buttons}) == 1
        for button in buttons:
            assert button.width() >= button.fontMetrics().horizontalAdvance(button.text()) + 20
        wave = window.signal_bars
        window._set_quick_audio(.9)
        assert not any(wave.samples)
        window.pipeline = SimpleNamespace(stop=lambda: None)
        window._set_quick_audio(.6)
        assert wave.samples[-1] == .6
        window.pipeline = None
        window._set_quick_audio(0)
        assert not any(wave.samples)
        assert len(buttons) == window.right.count() == 8
        for index, target in enumerate((window.device_combo, window.font_spin, window.speed_combo)):
            window.nav.button(index).click()
            window.right.currentWidget().findChild(type(window.start_button), "more").click()
            qapp.processEvents()
            assert target.isVisible()
            window.nav.button(0).click()
        window._set_reduce_motion(True)
        assert wave.reduced
        assert all(s.reduced for s in window.findChildren(Switch))
        window.overlay.add_subtitle("测试")
        assert not window.overlay.rows[-1][-1].motion.state().value
    finally:
        window.close()


def test_caption_motion_respects_cpu_and_reduced(qapp):
    overlay = SubtitleOverlay(Settings())
    try:
        overlay.show()
        overlay.add_subtitle("字幕")
        motion = overlay.rows[-1][-1].motion
        assert motion.state().value
        overlay.settings.reduce_motion = True
        overlay.refresh_theme()
        assert not motion.state().value
        overlay.settings.reduce_motion = False
        overlay.low_power = True
        overlay.add_subtitle("第二句")
        assert not motion.state().value
    finally:
        overlay.close()

def test_pulse_update_states_and_settings(qapp, monkeypatch, tmp_path):
    import json
    from threading import Event
    from valorant_translator.ui import app as ui
    from valorant_translator.updates import domestic
    from valorant_translator.updates.github import INSTALLERS
    from valorant_translator.version import APP_VERSION

    window = _launch_upgrade_preview(monkeypatch, tmp_path)
    url = "https://updates.example.org/latest.json"
    initiated = Event()
    ready = Event()
    version = APP_VERSION

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def geturl(self):
            return url

        def read(self, size):
            assert ready.wait(3)
            return json.dumps(dict(version=version, release_notes="测试说明",
                                   download_url="https://updates.example.org/"+INSTALLERS["gpu"],
                                   size=100, sha256="a"*64)).encode()

    def fetch(request, **kwargs):
        assert request.full_url == url
        initiated.set()
        return Response()

    monkeypatch.setattr(ui, "load_channel", lambda: dict(channel="dual", manifest_url=url,
                                                         download_hosts=("updates.example.org",)))
    monkeypatch.setattr(domestic, "urlopen", fetch)
    monkeypatch.setattr(ui.windows_updates, "update_in_progress", lambda: False)
    try:
        window.nav.button(1).click()
        for source, control, _ in window.right.bindings:
            if source in (window.opacity_spin, window.font_spin):
                control.setValue(source.minimum())
                assert source.value() == source.minimum()
        assert window.settings.overlay_opacity == window.opacity_spin.minimum()
        assert window.settings.font_size == window.font_spin.minimum()
        from valorant_translator.audio.tts import Voice
        window.nav.button(3).click()
        window._set_tts_voices((Voice("zh", "Chinese", ("zh-CN",)), Voice("en", "English", ("en-US",))))
        voice = next(dst for src,dst,_ in window.right.bindings if src is window.tts_settings.voice)
        assert voice.isEnabled()
        voice.activated.emit(1)
        assert window.settings.tts_voice_id == "en"
        window.nav.button(7).click()
        window.check_now.click()
        assert initiated.wait(2) and not window.check_now.isEnabled()
        assert window.update_icon.mode == "spin"
        ready.set()
        assert _wait_for(lambda: "已是最新" in window.update_status.text())
        assert window.install_now.isHidden()
        version = "99.0.0"
        window.check_now.click()
        assert _wait_for(lambda: window.install_now.isVisible())
        assert version in window.install_now.text() and "测试说明" in window.update_notes_label.text()
        monkeypatch.setattr(domestic, "urlopen", lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("offline")))
        window.check_now.click()
        assert _wait_for(lambda: "失败" in window.update_status.text())
        assert window.check_now.isEnabled() and window.install_now.isHidden()
    finally:
        ready.set()
        window.close()

def test_pulse_frost_cache_low_power_and_reduced(qapp, monkeypatch, tmp_path):
    from unittest.mock import Mock
    from valorant_translator.ui import pulse
    from PySide6.QtCore import QEvent

    blur = Mock(wraps=pulse.frost)
    monkeypatch.setattr(pulse, "frost", blur)
    window = _launch_upgrade_preview(monkeypatch, tmp_path)
    try:
        window.settings.compute_device = "auto"
        window._sync_motion()
        window.grab()
        assert blur.called
        blur.reset_mock()
        for level in (.2, .4, .8):
            window.signal_bars.feed(level)
            window.grab()
        blur.assert_not_called()
        window.settings.compute_device = "cpu"
        window._sync_motion()
        window.resize(1200, 850)
        window.scene.haze = None
        window.grab()
        assert window.signal_bars.low_power
        blur.assert_not_called()
        control = window.right.game
        control.glint.eventFilter(control, QEvent(QEvent.Type.Enter))
        QTest.qWait(60)
        assert control.glint.light() > 0
        window._set_reduce_motion(True)
        assert control.glint.light() == 0 and not control.glint.state().value
        assert not any(window.signal_bars.samples)
    finally:
        window.close()


def test_glass_release_version_and_navigation(qapp, monkeypatch, tmp_path):
    from valorant_translator.version import APP_VERSION
    window = _launch_upgrade_preview(monkeypatch, tmp_path)
    try:
        window.resize(1, 1)
        assert len(window.nav.buttons()) == 8
        for index in range(8):
            window.nav.button(index).click()
            qapp.processEvents()
            assert window.right.currentIndex() == index
            assert window.right.currentWidget().horizontalScrollBar().maximum() == 0
        assert APP_VERSION in window.findChild(QLabel, "footer").text()
        texts = [item.text() for item in window.right.currentWidget().findChildren(QLabel)]
        assert any(APP_VERSION in s for s in texts)
        assert any("¥29" in s for s in texts)
    finally:
        window.close()

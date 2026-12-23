"""Optional CE integration tests. Use an empty credential packet, never an account."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock

try:
    from ddm import plugins
    from PySide6.QtCore import QProcessEnvironment
except ModuleNotFoundError:
    plugins = None


@unittest.skipUnless(plugins, "requires CE and Qt")
class HostTests(unittest.TestCase):
    def test_button_uses_original_artwork(self):
        from PySide6.QtWidgets import QApplication, QWidget
        from PySide6.QtGui import QIcon
        from src.bridge import Bridge
        app = QApplication.instance() or QApplication([])
        entry = Path(__file__).resolve().parents[1] / "plugin.py"
        bridge = Bridge(Mock(window=QWidget()), entry)
        expected = QIcon(str(entry.with_name("icon.png"))).pixmap(32, 32).toImage()
        self.assertFalse(expected.isNull())
        self.assertEqual(bridge.button.icon().pixmap(32, 32).toImage(), expected)

    def test_headless_load(self):
        from src.bridge import Tracker
        plugin = Tracker(__file__)
        plugin.on_load(Mock(window=None))
        self.assertIsNone(plugin.bridge)
        plugin.on_unload()

    @unittest.skipUnless(os.name == "nt" and sys.prefix != sys.base_prefix,
                         "requires a Windows virtual environment")
    def test_worker_parent_and_environment(self):
        from src.bridge import worker_program
        entry = Path(__file__).resolve().parents[1] / "plugin.py"
        program, args = plugins.worker_command(entry, "plugin")
        env = QProcessEnvironment.systemEnvironment()
        program = worker_program(program, env)
        environment = {k: env.value(k) for k in env.keys()}
        result = subprocess.check_output(
            [program, "-c", "import os,sys;os.write(1,sys.prefix.encode())"], env=environment)
        self.assertEqual(Path(result.decode()), Path(sys.prefix))
        with tempfile.TemporaryDirectory() as root:
            for parent in (os.getpid(), -1):
                packet = dict(op="init", parent=parent, root=root, credentials={})
                result = subprocess.run(
                    [program, *args], input=(json.dumps(packet) + "\n").encode(),
                    stdout=subprocess.PIPE, env=environment, timeout=15, check=True)
                if parent == -1:
                    self.assertEqual(result.stdout, b"")
                else:
                    self.assertEqual(json.loads(result.stdout)["event"], "expired")

    def test_workspace_and_settings(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication, QWidget
        from ddm import theme
        from ddm.ui import ActionButton, SegmentedControl, SelectControl, StepperControl, ToggleSwitch
        from src.bridge import Bridge
        from src.panel import Dashboard, Manual, Settings, put

        app = QApplication.instance() or QApplication([])
        bridge = Bridge(Mock(window=QWidget()), Path(__file__).resolve().parents[1] / "plugin.py")
        page = bridge.page = Dashboard(bridge)
        original = theme.mode()
        try:
            self.assertIsInstance(page.tabs, SegmentedControl)
            self.assertIsInstance(page.report, ActionButton)
            self.assertIsInstance(page.kind, SelectControl)
            self.assertGreater(page.kind.findText("其他互动"), 0)
            self.assertEqual(page.kind.findText("互动"), -1)
            page.resize(540, 650)
            page.show()
            app.processEvents()
            for i in (1, 2, 0):
                page.tabs.buttons[str(i)].click()
                self.assertEqual(page.stack.currentIndex(), i)
            page.table.setRowCount(1)
            stamp = "2026-12-18 12:30:00"
            put(page.table, 0, 0, page.table.timestamp(stamp), "dim")
            self.assertIn("\n", page.table.item(0, 0).text())
            page.trend.data = [("12.18", i) for i in range(14)]
            for mode in ("light", "dark"):
                theme.apply(mode)
                self.assertEqual(page.table.item(0, 0).foreground().color(), theme.qcolor(theme.TEXT2))
                self.assertFalse(page.trend.grab().isNull())

            form = Settings(page)
            self.assertEqual(len(form.findChildren(StepperControl)), 2)
            self.assertEqual(form.scope.count(), 3)
            self.assertEqual(form.mode.value(), "page")
            self.assertTrue(form.path.isReadOnly())
            manual = Manual(page)
            self.assertIsInstance(manual.estimated, ToggleSwitch)
            manual.kind.setCurrentIndex(3)
            manual.body.setText("无效等级")
            manual.price.setValue(10)
            manual.save.click()
            self.assertIn("舰长", manual.error.text())
            manual.kind.setCurrentIndex(4)
            self.assertEqual(manual.error.text(), "")
            for index in range(5):
                manual.kind.setCurrentIndex(index)
                for spin, enabled in ((manual.price, index in (1, 2, 3)), (manual.count, index in (1, 3))):
                    self.assertEqual(spin.isEnabled(), enabled)
                    stepper = spin.parentWidget()
                    self.assertEqual(stepper.plus.isEnabled(), enabled)
                    before = spin.value()
                    stepper.plus.click()
                    self.assertEqual(spin.value() > before, enabled)
                    self.assertEqual(stepper.minus.isEnabled(), enabled)
                    stepper.minus.click()
                    self.assertEqual(spin.value(), before)
            from PySide6.QtWidgets import QLabel
            self.assertTrue(any("双击按主播筛选互动记录" in x.text()
                                for x in page.stack.widget(1).findChildren(QLabel)))
            self.assertRegex(manual.values()["time"], r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d$")
            bridge.apply_settings = Mock()

            def edit(save):
                dialog = page.dialog
                dialog.mode.setValue("panel")
                dialog.refresh.setValue(9)
                dialog.split.setValue(32)
                dialog.scope.setCurrentIndex(2)
                (dialog.save if save else dialog.cancel).click()

            QTimer.singleShot(0, lambda: edit(False))
            page.settings()
            bridge.apply_settings.assert_not_called()
            QTimer.singleShot(0, lambda: edit(True))
            page.settings()
            bridge.apply_settings.assert_called_once_with(dict(refresh=9, split=32, scope="wall", mode="panel"))
            page.reset()
            self.assertEqual(page.table.rowCount(), 0)
        finally:
            page.close()
            page.deleteLater()
            theme.apply(original)

    def test_panel_ignores_wallpaper_and_full_page_restores_opacity(self):
        from PySide6.QtWidgets import QApplication, QPushButton, QWidget
        from PySide6.QtGui import QImage
        from src.bridge import Bridge
        from src.panel import Dashboard
        from src.popover import Panel

        app = QApplication.instance() or QApplication([])
        host = QWidget()
        host.resize(980, 740)
        ctx = Mock(window=host)
        ctx.settings_presentation.return_value = {"settings_glass_enabled": True, "settings_glass_opacity": 18}
        wallpaper = QImage(960, 540, QImage.Format_RGB32)
        wallpaper.fill(0xff254997)
        ctx.workspace_background_image.return_value = wallpaper
        ctx.workspace_background_mask.return_value = 18
        bridge = Bridge(ctx, Path(__file__).resolve().parents[1] / "plugin.py")
        bridge.button = QPushButton(host)
        page = bridge.page = Dashboard(bridge)
        panel = bridge.panel = Panel(bridge)
        try:
            host.show()
            panel.open()
            page.presentation(True)
            app.processEvents()
            self.assertEqual(page.opacity, 100)
            ctx.settings_presentation.return_value = {"settings_glass_enabled": True, "settings_glass_opacity": 35}
            page.refresh_material()
            self.assertEqual(page.opacity, 100)
            self.assertFalse(panel.grab().isNull())
            ctx.workspace_background_image.assert_not_called()
            ctx.workspace_background_mask.assert_not_called()
            panel.hide()
            page.setParent(host)
            page.presentation(False)
            self.assertEqual(page.opacity, 35)
            self.assertTrue(page.material.glass)
            self.assertFalse(page.kind.property("settingsSolid"))
            # 同一纯色壁纸上各区域共享色罩，卡片内不再有垂直高光渐变。
            from src.material import Surface
            pixels = set()
            for role in ("header", "card", "table"):
                surface = Surface(page, role)
                surface.resize(120, 80)
                image = surface.grab().toImage()
                pixels.update(image.pixelColor(60, y).rgba() for y in (15, 40, 65))
                surface.deleteLater()
            self.assertEqual(len(pixels), 1)
            key = page.material.image.cacheKey()
            ctx.settings_presentation.return_value["settings_glass_opacity"] = 60
            page.refresh_material()
            self.assertEqual(page.opacity, 60)
            self.assertEqual(key, page.material.image.cacheKey())
            ctx.workspace_background_image.assert_called_once()
            wallpaper.fill(0xff992233)
            page.refresh_material(reload=True)
            self.assertNotEqual(key, page.material.image.cacheKey())
            ctx.settings_presentation.return_value["settings_glass_enabled"] = False
            page.refresh_material()
            self.assertTrue(page.kind.property("settingsSolid"))
            self.assertFalse(page.material.glass)
            ctx.settings_presentation.return_value["settings_glass_enabled"] = True
            ctx.settings_presentation.return_value["settings_glass_opacity"] = 100
            page.refresh_material()
            self.assertFalse(page.material.glass)
            ctx.settings_presentation.return_value["settings_glass_opacity"] = 50
            ctx.workspace_background_mask.return_value = 100
            page.refresh_material(reload=True)
            self.assertFalse(page.material.glass)
            ctx.workspace_background_mask.return_value = 0
            ctx.workspace_background_image.return_value = QImage()
            page.refresh_material()
            self.assertFalse(page.material.glass)
            self.assertEqual(page.opacity, 100)
        finally:
            host.close()
            host.deleteLater()

    def test_inline_report_preserves_filters_and_detaches(self):
        from unittest.mock import patch
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QWidget
        from src.bridge import Bridge
        from src.panel import Dashboard
        from src.popover import Panel
        from src.preview import ReportView

        app = QApplication.instance() or QApplication([])
        host = QWidget()
        host.resize(1000, 800)
        host.show()
        link = Bridge(Mock(window=host), Path(__file__).resolve().parents[1] / "plugin.py")
        page = link.page = Dashboard(link)
        panel = link.panel = Panel(link)
        link.account = dict(uid=7, uname="测试", generation=1)
        link.send = Mock()
        try:
            panel.open()
            page.presentation(True)
            page.range.buttons["今天"].click()
            page.search.setText("晴空")
            original = page.filters()
            with patch.object(ReportView, "request") as request:
                page.report.click()
                app.processEvents()
                request.assert_called_once()
                self.assertIsNone(page.dialog)
                self.assertFalse(page.report_view.isWindow())
                self.assertFalse(page.scroll.isVisible())
                self.assertEqual(page.report_view.period.value(), "day")
                host.hide()
                host.show()
                app.processEvents()
                self.assertTrue(page.report_view.isVisible())
                page.report_view.back.click()
                self.assertTrue(panel.isVisible())
                self.assertTrue(page.scroll.isVisible())
                self.assertEqual(page.filters(), original)
                page.report.click()
                QTest.keyClick(page.report_view.back, Qt.Key_Escape)
                self.assertIsNone(page.report_view)
                self.assertTrue(panel.isVisible())
                page.report.click()
                panel.hide()
                panel.show()
                self.assertTrue(page.report_view.isVisible())
                panel.dismiss()
                self.assertIsNone(page.report_view)
                page.report_ready({"message": "late response"})
                self.assertEqual(page.filters(), original)
        finally:
            panel.hide()
            host.close()
            host.deleteLater()

    def test_continuous_wall_playback_across_beijing_midnight(self):
        from datetime import datetime
        from unittest.mock import patch
        from PySide6.QtWidgets import QApplication, QWidget
        from src.bridge import Bridge, TZ

        app = QApplication.instance() or QApplication([])
        host = QWidget()
        host.show()
        ctx = Mock(window=host)
        bridge = Bridge(ctx, Path(__file__).resolve().parents[1] / "plugin.py")
        bridge.key = (1, 7)
        ctx.local_bili_account.return_value = dict(generation=1, uid=7)
        room = dict(room_id=12, playing=True, wall=True)
        ctx.local_bili_rooms.return_value = [room]
        bridge.proc = Mock()
        bridge.running = True
        bridge.last_seen = bridge.ping_at = float("inf")
        bridge.send = Mock()
        bridge.query = Mock()
        bridge.account = ctx.local_bili_account.return_value
        bridge.page = Mock(version=bridge.previous_version)
        bridge.page.isVisible.return_value = True
        try:
            before = datetime(2026, 12, 19, 23, 59, 59, tzinfo=TZ)
            after = datetime(2026, 12, 20, 0, 0, 1, tzinfo=TZ)
            bridge.page.day = before.date()
            with patch("src.bridge.datetime") as clock:
                clock.now.return_value = before
                bridge.sync()
                bridge.query.reset_mock()
                clock.now.return_value = after
                bridge.sync()
                bridge.query.assert_called_once()
                room["playing"] = False
                bridge.sync()
                room["playing"] = True
                bridge.sync()
                entries = [c for c in bridge.send.call_args_list if c.args[0] == "local"]
                self.assertEqual([c.kwargs["data"]["kind"] for c in entries], ["entry"])
                ctx.local_bili_rooms.return_value = []
                bridge.sync()
                ctx.local_bili_rooms.return_value = [room]
                bridge.sync()
                self.assertEqual(sum(c.args[0] == "local" for c in bridge.send.call_args_list), 2)
        finally:
            host.close()

    def test_retry_receipts_keep_order_and_account(self):
        from PySide6.QtWidgets import QApplication, QWidget
        from src.bridge import Bridge
        app = QApplication.instance() or QApplication([])
        host = QWidget()
        host.show()
        self.addCleanup(host.close)
        ctx = Mock(window=host)
        account = dict(generation=1, uid=7, uname="A")
        ctx.local_bili_account.return_value = account
        ctx.local_bili_rooms.return_value = [dict(room_id=12, followed=True)]
        bridge = Bridge(ctx, Path(__file__).resolve().parents[1] / "plugin.py")
        bridge.running = True
        bridge.key = (1, 7)
        bridge.read = Mock()
        bridge.retry("worker stopped")
        bridge.retry_at = float("inf")
        bridge.options["scope"] = "followed"
        bridge.send = Mock()
        event = dict(uid=7, generation=1, kind="danmu", text="first", room_id=12, ts=1767225600000)
        bridge.record(event)
        event["text"] = "second"
        bridge.record(dict(event, room_id=99))
        bridge.record(dict(event, generation=2))
        bridge.paused = True
        bridge.record(event)
        bridge.paused = False
        bridge.proc = Mock()
        bridge.last_seen = bridge.ping_at = float("inf")
        bridge.record(event)
        bridge.handle(dict(event="account", account=account, directory="test"))
        rows = [c.kwargs for c in bridge.send.call_args_list if c.args[0] == "local"]
        self.assertEqual([row["data"]["text"] for row in rows], ["first", "second"])
        bridge.handle(dict(event="recorded", receipt=rows[0]["receipt"]))
        bridge.finished(bridge.proc)
        bridge.proc = Mock()
        bridge.send.reset_mock()
        bridge.handle(dict(event="account", account=account, directory="test"))
        self.assertEqual([c.kwargs for c in bridge.send.call_args_list if c.args[0] == "local"], rows[1:])
        bridge.finished(bridge.proc)
        bridge.proc = Mock()
        bridge.handle(dict(event="account", account=account, directory="test", stored=[rows[1]["receipt"]]))
        self.assertFalse(bridge.pending)
        bridge.finished(bridge.proc)
        bridge.record(event)
        self.assertTrue(bridge.pending)
        ctx.local_bili_account.return_value = dict(account, generation=2)
        bridge.launch = Mock()
        bridge.sync()
        self.assertFalse(bridge.pending)
        bridge.record(dict(event, generation=2))
        self.assertTrue(bridge.pending)
        ctx.local_bili_account.return_value = dict(account, uid=8, generation=2)
        bridge.sync()
        self.assertFalse(bridge.pending)
        from unittest.mock import patch
        with patch("src.bridge.MAX_PENDING", 2):
            for i in range(4):
                bridge.record(dict(event, generation=2, uid=8, text=str(i)))
        self.assertEqual([item["text"] for item in bridge.pending.values()], ["0", "1"])
        self.assertEqual(sum("待写入互动" in line for line in bridge.logs), 1)
        bridge.stop()
        self.assertFalse(bridge.pending)

    def test_worker_restores_receipts_after_crash(self):
        from PySide6.QtCore import QElapsedTimer, QEventLoop
        from PySide6.QtWidgets import QApplication, QWidget
        from src.bridge import Bridge

        app = QApplication.instance() or QApplication([])
        host = QWidget()
        host.show()
        self.addCleanup(host.close)
        ctx = Mock(window=host)
        ctx.local_bili_account.return_value = dict(uid=7, generation=1, uname="A")
        ctx.local_bili_rooms.return_value = [dict(room_id=12, uname="Test")]
        bridge = Bridge(ctx, Path(__file__).resolve().parents[1] / "plugin.py")

        def until(done):
            timer = QElapsedTimer()
            timer.start()
            while not done() and timer.elapsed() < 12000:
                app.processEvents(QEventLoop.AllEvents, 20)
            self.assertTrue(done(), bridge.message)

        with tempfile.TemporaryDirectory() as root:
            bridge.root = root
            bridge.running = True
            try:
                bridge.sync()
                until(lambda: bool(bridge.account))
                bridge.proc.kill()
                until(lambda: bridge.proc is None)
                event = dict(uid=7, generation=1, room_id=12, kind="gift", text="test",
                             quantity=1, coins=1000, ts=1767225600000)
                bridge.record(event)
                receipt, = bridge.pending
                bridge.retry_at = 0
                bridge.sync()
                until(lambda: bool(bridge.account) and not bridge.pending)
                # Simulate losing the acknowledgement after the JSONL write.
                bridge.proc.kill()
                until(lambda: bridge.proc is None)
                bridge.pending[receipt] = event
                bridge.record(dict(event, ts=event["ts"] + 1))
                bridge.retry_at = 0
                bridge.sync()
                until(lambda: bool(bridge.account) and not bridge.pending)
            finally:
                bridge.stop()
            path, = (Path(root) / "7").glob("live_events.*.jsonl")
            rows = [json.loads(line) for line in path.read_text("utf8").splitlines()]
            self.assertEqual([r["ts"] for r in rows], [event["ts"], event["ts"] + 1])
            self.assertEqual([r["total_coin"] for r in rows], [1000, 1000])

    def test_watch_scope_pause_and_stop(self):
        from unittest.mock import patch
        from PySide6.QtWidgets import QApplication, QWidget
        from src.bridge import Bridge

        app = QApplication.instance() or QApplication([])
        host = QWidget()
        host.show()
        ctx = Mock(window=host)
        bridge = Bridge(ctx, Path(__file__).resolve().parents[1] / "plugin.py")
        bridge.key = (1, 7)
        ctx.local_bili_account.return_value = dict(generation=1, uid=7)
        ctx.local_bili_rooms.return_value = [
            dict(room_id=12, playing=True, wall=True),
            dict(room_id=34, playing=True, followed=True),
            dict(room_id=56, playing=False, followed=True, wall=True)]
        bridge.proc = Mock()
        bridge.running = True
        bridge.last_seen = bridge.ping_at = float("inf")
        bridge.send = Mock()
        try:
            with patch("src.bridge.time.monotonic_ns", side_effect=[n * 10**9 for n in range(6)]), \
                    patch("src.bridge.time.time_ns", return_value=1767225600 * 10**9):
                for scope in ("all", "wall", "followed"):
                    bridge.apply_settings(dict(bridge.options, scope=scope))
                    bridge.sync()
                    bridge.sync()
                    if scope == "wall":
                        bridge.pause()
                        bridge.sync()
                        bridge.pause()
                bridge.stop()
            batches = [c.kwargs["rows"] for c in bridge.send.call_args_list if c.args[0] == "watch"]
            self.assertEqual([{rid for day, rid, ms, name in rows} for rows in batches],
                             [{0, 12, 34}, {0, 12}, {0, 34}])
            for rows in batches:
                self.assertEqual(sum(ms for day, rid, ms, name in rows if not rid), 1000)
        finally:
            host.close()

    def test_quantity_color_uses_count_not_rank(self):
        from src.panel import quantity_color
        from ddm import theme
        self.assertEqual(quantity_color(1, 6), quantity_color(2, 6))
        self.assertEqual(quantity_color(3, 6), theme.ACCENT)
        self.assertEqual(quantity_color(4, 6), theme.ACCENT)
        self.assertEqual(quantity_color(5, 6), quantity_color(6, 6))
        self.assertEqual(len({quantity_color(n, 6) for n in (2, 3, 6)}), 3)

    def test_panel_keeps_internal_presses_and_dismisses_outside(self):
        from PySide6.QtCore import Qt, QPoint
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QPushButton, QWidget
        from src.bridge import Bridge
        from src.panel import Dashboard
        from src.popover import Panel

        app = QApplication.instance() or QApplication([])
        host = QWidget()
        host.resize(1000, 800)
        bridge = Bridge(Mock(window=host), Path(__file__).resolve().parents[1] / "plugin.py")
        bridge.button = QPushButton(host)
        page = bridge.page = Dashboard(bridge)
        panel = bridge.panel = Panel(bridge)
        try:
            host.show()
            panel.open()
            page.presentation(True)
            app.processEvents()
            for widget in (page.cards[0], page.trend, page.status, page.search, page.range.buttons["今天"]):
                QTest.mouseClick(widget, Qt.LeftButton)
                self.assertTrue(panel.isVisible(), type(widget).__name__)
            self.assertEqual(page.range.value(), "今天")
            page.range.buttons["自定义时间段"].click()
            app.processEvents()
            self.assertTrue(page.range.popup.isVisible())
            QTest.keyClick(page.range.popup.calendar, Qt.Key_Escape)
            app.processEvents()
            self.assertFalse(page.range.popup.isVisible())
            self.assertTrue(panel.isVisible())
            self.assertEqual(page.range.value(), "今天")
            QTest.mouseClick(host, Qt.LeftButton, Qt.NoModifier, QPoint(985, 785))
            self.assertFalse(panel.isVisible())
            panel.open()
            QTest.keyClick(page, Qt.Key_Escape)
            self.assertFalse(panel.isVisible())
        finally:
            host.close()
            host.deleteLater()

    def test_wide_record_card_fits_short_pages_and_scrolls_long_pages(self):
        from PySide6.QtWidgets import QApplication, QWidget
        from src.bridge import Bridge
        from src.panel import Dashboard

        app = QApplication.instance() or QApplication([])
        bridge = Bridge(Mock(window=QWidget()), Path(__file__).resolve().parents[1] / "plugin.py")
        page = bridge.page = Dashboard(bridge)
        page.resize(1500, 940)
        page.show()
        try:
            for count in (9, 100, 3):
                page.items = [None] * count
                page.table.setRowCount(count)
                page.fit_table()
                app.processEvents()
                app.processEvents()
                self.assertEqual(page.table.verticalScrollBar().maximum() > 0, count == 100)
                self.assertEqual(page.scroll.verticalScrollBar().maximum(), 0)
                if count < 100:
                    self.assertGreaterEqual(page.table.viewport().height(), count * page.table.rowHeight(0))
                else:
                    page.table.scrollToBottom()
                    self.assertEqual(page.table.rowAt(page.table.viewport().height()-2), 99)
        finally:
            page.close()
            page.deleteLater()

    def test_pager_shows_only_for_multiple_pages(self):
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QKeySequence, QShortcut
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QWidget, QSpinBox
        from src.bridge import Bridge
        from src.library import Library
        from src.panel import Dashboard

        app = QApplication.instance() or QApplication([])
        bridge = Bridge(Mock(window=QWidget()), Path(__file__).resolve().parents[1] / "plugin.py")
        bridge.query = Mock()
        page = bridge.page = Dashboard(bridge)
        page.resize(760, 680)
        page.show()
        db = Library.__new__(Library)
        db.raw, db._version = [], -1
        data = db.query({}, {})
        try:
            page.results(data)
            self.assertFalse(page.pager.isVisible())
            item = ["2026-12-19 03:00:00", 12, "测试", "进房", "进入直播间", 0, "本机", ""]
            page.results(dict(data, pages=3, count=201, items=[item] * 100))
            app.processEvents()
            self.assertTrue(page.pager.isVisible())
            self.assertEqual(page.jump.buttonSymbols(), QSpinBox.NoButtons)
            self.assertTrue(page.table.verticalScrollBar().isVisible())
            self.assertFalse(page.table.horizontalScrollBar().isVisible())
            shortcut = QShortcut(QKeySequence("Return"), page)
            keypad = QShortcut(QKeySequence("Enter"), page)
            intercepted = Mock()
            shortcut.activated.connect(intercepted)
            keypad.activated.connect(intercepted)
            page.activateWindow()
            page.jump.setFocus()
            app.processEvents()
            page.jump.selectAll()
            QTest.keyClicks(page.jump, "3")
            self.assertEqual(page.page, 1)
            QTest.keyClick(page.jump, Qt.Key_Return)
            intercepted.assert_not_called()
            self.assertEqual(page.page, 3)
            page.results(dict(data, pages=3, page=3, count=201, items=[item]))
            self.assertFalse(page.next.isEnabled())
            page.prev.click()
            self.assertEqual(page.page, 2)
            page.jump.selectAll()
            QTest.keyClicks(page.jump, "1")
            QTest.keyClick(page.jump, Qt.Key_Enter)
            intercepted.assert_not_called()
            self.assertEqual(page.page, 1)
            page.results(dict(data, count=1, items=[item]))
            self.assertFalse(page.pager.isVisible())
        finally:
            page.close()
            page.deleteLater()

    def test_records_double_click_keeps_table_and_tooltips(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QWidget
        from src.bridge import Bridge
        from src.library import Library
        from src.panel import Dashboard

        app = QApplication.instance() or QApplication([])
        bridge = Bridge(Mock(window=QWidget()), Path(__file__).resolve().parents[1] / "plugin.py")
        page = bridge.page = Dashboard(bridge)
        page.prompt = Mock()
        page.resize(760, 680)
        page.show()
        db = Library.__new__(Library)
        db.raw, db._version = [], -1
        data = db.query({}, {})
        item = ["2026-12-19 03:00:00", 12, "测试", "礼物", "礼物 <A>", 1.234, "补录", "备注"]
        try:
            page.results(dict(data, count=1, names={12: "测试"}, items=[item]))
            app.processEvents()
            table = page.table
            cell = table.visualItemRect(table.item(0, 1)).center()
            QTest.mouseClick(table.viewport(), Qt.LeftButton, Qt.NoModifier, cell)
            QTest.mouseDClick(table.viewport(), Qt.LeftButton, Qt.NoModifier, cell)
            app.processEvents()
            page.prompt.assert_not_called()
            self.assertEqual(table.currentRow(), 0)
            self.assertEqual(page.count.text(), "共 1 条")
            self.assertNotIn("双击", table.toolTip())
            self.assertIn("测试 · 12", table.item(0, 1).toolTip())
            self.assertIn("礼物 &lt;A&gt;<br>备注", table.item(0, 3).toolTip())
            self.assertIn("¥1.234", table.item(0, 4).toolTip())
        finally:
            page.close()
            page.deleteLater()

    def test_filter_shortcuts_room_popup_and_metrics(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QPushButton, QWidget
        from src.bridge import Bridge
        from src.panel import Dashboard

        app = QApplication.instance() or QApplication([])
        bridge = Bridge(Mock(window=QWidget()), Path(__file__).resolve().parents[1] / "plugin.py")
        bridge.query = Mock()
        page = bridge.page = Dashboard(bridge)
        page.resize(1420, 790)
        page.show()
        try:
            app.processEvents()
            buttons = {w.accessibleName(): w for w in page.findChildren(QPushButton)}
            for name in ("设置", "刷新", "重置", "展开", "上一页", "下一页", "暂停采集", "查看报告", "补录"):
                self.assertEqual(buttons[name].text(), "")
                self.assertTrue(buttons[name].toolTip())
            page.trend.set_series("本周", [["03.02", 1]] + [["03.03", None]] * 6)
            self.assertFalse(page.trend.grab().isNull())
            page.trend.set_series("今天", [["00:00", 1]])
            self.assertFalse(page.trend.grab().isNull())
            from PySide6.QtCore import QDate
            from src.date_range import CUSTOM
            popup = page.range.popup
            entry = page.range.buttons[CUSTOM]
            page.range.buttons["本周"].click()
            entry.click()
            app.processEvents()
            self.assertTrue(popup.isVisible())
            popup.choose(QDate(2026, 3, 3))
            self.assertEqual(page.filters()["range"], "本周")
            popup.month.click()
            self.assertEqual(popup.level, "year")
            while popup.back.isEnabled():
                popup.back.click()
            self.assertEqual(popup.first_year, 2009)
            popup.choices[2].click()
            self.assertEqual(popup.level, "month")
            popup.choices[7].click()
            self.assertEqual((popup.calendar.yearShown(), popup.calendar.monthShown()), (2011, 8))
            self.assertEqual(popup.calendar.first, QDate(2026, 3, 3))
            popup.month.click()
            popup.today.click()
            self.assertEqual(popup.level, "day")
            self.assertEqual(popup.calendar.selectedDate(), popup.calendar.today)
            self.assertEqual(popup.calendar.first, QDate(2026, 3, 3))
            self.assertEqual(popup.today.toolTip(), "回到今日")
            self.assertEqual(popup.today.text(), "")
            self.assertEqual(page.filters()["range"], "本周")
            QTest.keyClick(popup.calendar, Qt.Key_Escape)
            self.assertFalse(popup.isVisible())
            self.assertEqual(page.range.value(), "本周")
            entry.click()
            popup.choose(QDate(2026, 3, 3))
            popup.choose(QDate(2026, 2, 26))
            self.assertFalse(popup.isVisible())
            self.assertEqual(page.filters()["start_date"], "2026-02-26")
            self.assertEqual(page.filters()["end_date"], "2026-03-03")
            self.assertIn("02.26", entry.text())
            entry.click()
            popup.choose(QDate(2025, 12, 31))
            popup.hide()
            self.assertEqual(page.filters()["end_date"], "2026-03-03")
            entry.click()
            popup.choose(QDate(2026, 3, 3))
            popup.choose(QDate(2026, 3, 3))
            self.assertEqual(page.filters()["start_date"], page.filters()["end_date"])
            entry.click()
            popup.calendar.setSelectedDate(QDate(2025, 12, 31))
            QTest.keyClick(popup.calendar, Qt.Key_Return)
            popup.calendar.setSelectedDate(QDate(2026, 1, 1))
            QTest.keyClick(popup.calendar, Qt.Key_Return)
            self.assertEqual(page.filters()["start_date"], "2025-12-31")
            self.assertEqual(page.filters()["end_date"], "2026-01-01")
            self.assertIn("25.12.31", entry.text())
            for key in ("今天", "本周", "本月", "全部时间"):
                page.range.buttons[key].click()
                self.assertEqual(page.filters()["range"], key)
                self.assertNotIn("start_date", page.filters())
                self.assertEqual(entry.text(), "自定义")
            page.range.buttons["今天"].click()
            page.render_names({11: "小明", 22: "小红"})
            room = page.room
            room.showPopup()
            room.search.setText("小红")
            QTest.keyClick(room.search, Qt.Key_Return)
            self.assertEqual(room.currentData(), 22)
            room.showPopup()
            room.search.setText("11")
            QTest.keyClick(room.search, Qt.Key_Escape)
            self.assertEqual(room.currentData(), 22)
            room.showPopup()
            view = room.view()
            self.assertEqual(view.currentIndex().row(), room.currentIndex())
            QTest.qWait(450)
            QTest.mouseClick(view.viewport(), Qt.LeftButton, Qt.NoModifier,
                             view.visualRect(view.currentIndex()).center())
            self.assertEqual(room.currentData(), 0)
            self.assertEqual(page.range.value(), "今天")
            page.search.setText("测试")
            buttons["重置"].click()
            self.assertEqual(page.filters(), dict(range="全部时间", kind="全部类型", room=0, search="", page=1))
            page.pages = 2
            page.next.setEnabled(True)
            page.next.click()
            self.assertEqual(page.page, 2)
            page.prev.setEnabled(True)
            page.prev.click()
            self.assertEqual(page.page, 1)
            trend = [(str(i), i) for i in range(14)]
            page.graphics[0].set_days(trend)
            self.assertEqual(page.graphics[0].days, trend[-7:])
            self.assertFalse(page.graphics[0].grab().isNull())
            page.resize(760, 680)
            page.metrics[2][0].setText("¥123,456,789.00")
            page.fit_graphics()
            self.assertTrue(page.graphics[2].isHidden())
            page.reset()
            self.assertEqual(page.graphics[0].days, [])
        finally:
            page.close()
            page.deleteLater()

    def test_cached_faces_and_report(self):
        from PySide6.QtWidgets import QApplication
        from PySide6.QtGui import QPixmap, QColor
        from src.faces import Faces
        from src.report import avatar_html
        app = QApplication.instance() or QApplication([])
        link = Mock(account={"uid": 1, "generation": 2})
        face = QPixmap(32, 32)
        face.fill(QColor("green"))
        link.ctx.local_bili_avatars.return_value = (face, {"7": face})
        faces = Faces()
        self.assertTrue(faces.refresh(link))
        self.assertFalse(faces.refresh(link))
        html = "<style></style>" + avatar_html(link.account) + "<span data-channel='7'>甲</span>"
        self.assertEqual(faces.decorate(html, link.account).count("data:image/png;base64,"), 2)
        self.assertFalse(faces.icon(9, "乙").isNull())
        link.ctx.local_bili_avatars.return_value = (None, {})
        self.assertTrue(faces.refresh(link))
        self.assertEqual(faces.decorate(html, link.account), html)

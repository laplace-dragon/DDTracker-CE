"""Offline checks using synthetic events, without CE, login or user files."""
import json
from pathlib import Path
from datetime import datetime
import unittest
import tempfile
from unittest.mock import patch

from src import events, library, report, rooms, watch

ROOT = Path(__file__).resolve().parents[1]


def manual(room, kind="弹幕", text="测试", stamp="2025-01-02 12:00:00", **kwargs):
    payload = dict(room=room, type=kind, content=text, time=stamp, **kwargs)
    return events.manual_event(payload, 77, "测试用户")


def query(rows, **options):
    # Use only in-memory data. Do not open a lock or touch a real archive.
    db = library.Library.__new__(library.Library)
    db.raw = rows
    db._version = -1
    return db.query(options, {12: "甲", 34: "乙", 56: "丙"})


class PluginTests(unittest.TestCase):
    def test_visible_watch_overlap_midnight_and_sleep(self):
        clock = watch.WatchTimer()
        playing = {12: {"uname": "甲"}, 34: {"uname": "乙"}}
        midnight = int(datetime(2025, 1, 2, tzinfo=events.TZ).timestamp()) * 1000
        for second in range(1801):
            clock.sample(playing, second * 1000, midnight + second * 1000)
        rows = clock.drain()
        self.assertEqual({rid: ms for day, rid, ms, name in rows},
                         {0: 1800000, 12: 1800000, 34: 1800000})
        self.assertEqual(clock.drain(), [])
        clock.sample(playing, 2000000, midnight - 350)  # Long gap is not watched.
        clock.sample({12: playing[12]}, 2001000, midnight + 650)
        clock.sample({}, 2002000, midnight + 1650)
        clock.sample(playing, 2003000, midnight + 2650)
        self.assertEqual({(day, rid): ms for day, rid, ms, name in clock.drain()},
                         {("2025-01-01", 0): 350, ("2025-01-01", 12): 350,
                          ("2025-01-02", 0): 650, ("2025-01-02", 12): 650})

    @patch("src.library.datetime", wraps=datetime)
    def test_watch_only_history_periods_and_accounts(self, clock):
        clock.now.return_value = datetime(2026, 2, 1, tzinfo=events.TZ)
        with tempfile.TemporaryDirectory() as root:
            db = library.Library(root, 77)
            try:
                self.assertIn("本期无计时记录", db.export({}, {}, "career")["html"])
                for _ in range(2):
                    watch.save(db.directory, [("2025-01-02", 0, 900000, ""),
                                              ("2025-01-02", 12, 900000, "<甲>"),
                                              ("2025-01-02", 34, 900000, "乙")])
                watch.save(db.directory, [("2026-01-03", 0, 3000, ""), ("2026-01-03", 12, 3000, "甲")])
            finally:
                db.close()
            db = library.Library(root, 77)
            try:
                for period, key in (("day", "2025-01-02"), ("week", "2024-12-30"),
                                    ("month", "2025-01"), ("year", "2025")):
                    data = db.export({}, {}, period, key)
                    self.assertIn(key, dict(data["options"]))
                    if period == "day":
                        self.assertIn("2026-01-03", dict(data["options"]))
                    html = data["html"]
                    self.assertIn("总观看时长", html)
                    self.assertEqual(html.count("0:30:00"), 3)
                    self.assertIn("1:00:00", html)
                    self.assertIn("&lt;甲&gt;", html)
                    self.assertIn("各主播观看时长", html)
                career = db.export({}, {}, "career")["html"]
                self.assertIn("1:00:03", career)
                self.assertEqual(db.query({}, {})["count"], 0)
                self.assertEqual(db.raw, [])
            finally:
                db.close()
            other = library.Library(root, 88)
            try:
                self.assertIn("本期无计时记录", other.export({}, {}, "career")["html"])
            finally:
                other.close()

    def test_manifest_and_documentation(self):
        manifest = json.loads((ROOT / "plugin.json").read_bytes())
        self.assertEqual(manifest["id"], "ddtracker")
        self.assertEqual(manifest["author"], "laplace-dragon")
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn(f"ddtracker-{manifest['version']}.zip", readme)
        minimum = manifest["min_app_version"]
        self.assertGreaterEqual(tuple(map(int, minimum.split("."))), (1, 1, 5))
        self.assertIn(f"DD监控室CE {minimum} 及以上", readme)
        self.assertIn("github.com/laplace-dragon/DDTracker-CE/issues", readme)
        for permission in manifest["permissions"]:
            self.assertIn(permission, readme)
        for name in ("README.md", "NOTICE.md"):
            self.assertIn("LGPL-2.1-only", (ROOT / name).read_text(encoding="utf-8"))
        self.assertIn(b"Version 2.1, February 1999", (ROOT / "LICENSE").read_bytes())

    def test_compile_all_entry_points(self):
        for path in [ROOT / "plugin.py", *sorted((ROOT / "src").rglob("*.py"))]:
            with self.subTest(path=path.name):
                compile(path.read_bytes(), str(path), "exec")

    def test_only_valid_host_bilibili_rooms(self):
        data = rooms.host_rooms([
            {"platform": "bilibili", "room_id": "12", "live": True},
            {"room_id": 34, "live": True, "live_known": False},
            {"platform": "other", "room_id": 56, "live": True},
            {"room_id": 0}, {"room_id": "bad"}, None,
        ])
        self.assertEqual(set(data), {12, 34})
        self.assertTrue(data[12]["live"])
        self.assertIsNone(data[34]["live"])

    def test_date_range_includes_entire_beijing_day(self):
        rows = [manual(room, stamp=time) for room, time in [
            (12, "2025-01-02 00:00:00"),
            (34, "2025-01-02 23:59:59.999"),
            (56, "2025-01-03 00:00:00"),
        ]]
        result = query(rows, range="自定义时间段",
                       start_date="2025-01-02", end_date="2025-01-02")
        self.assertEqual(result["count"], 2)
        self.assertEqual(set(result["names"]), {12, 34})

    def test_entry_only_room_and_search(self):
        # The dialog clears and disables the text field for an entry.
        rows = [manual(12), manual(34, text="第二条"), manual(56, "进入直播间", text="")]
        all_rows = query(rows)
        self.assertEqual(all_rows["count"], 3)
        self.assertEqual(set(all_rows["names"]), {12, 34, 56})
        self.assertEqual(all_rows["top_ids"], [12, 34])
        self.assertEqual(query(rows, room=56)["count"], 1)
        self.assertEqual(set(query(rows, kind="弹幕")["names"]), {12, 34})
        self.assertEqual(query(rows, kind="进房")["top"], [["丙", 1]])
        filtered = query(rows, search="第二条")
        self.assertEqual(filtered["top"], [["乙", 1]])
        self.assertEqual(set(filtered["names"]), {12, 34, 56})

    def test_ranking_is_complete_and_sorted(self):
        rows = [manual(i) for i in range(100, 150)]
        rows.extend([manual(34), manual(34, text="再次互动"), manual(12)])
        result = query(rows)
        self.assertEqual(len(result["top"]), 52)
        self.assertEqual(result["top"][:2], [["乙", 2], ["甲", 1]])
        self.assertEqual(len(result["trend"]), 14)

    def test_chart_and_entry_ranking_share_beijing_range(self):
        rows = [manual(rid, "进入直播间", text="", stamp=stamp) for rid, stamp in [
            (12, "2026-02-28 23:59:59"), (12, "2026-03-01 23:59:59"),
            (34, "2026-03-02 00:00:00"), (56, "2026-03-04 09:30:00"),
            (56, "2026-03-04 10:00:00")]]
        with patch.object(library, "datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime(2026, 3, 4, 11, tzinfo=events.TZ)
            for period, length, count in (("今天", 24, 2), ("本周", 7, 3), ("本月", 31, 4), ("全部时间", 14, 5)):
                data = query(rows, range=period)
                self.assertEqual(len(data["trend"]), length)
                self.assertEqual(sum(v or 0 for _, v in data["trend"]), count)
                self.assertEqual(sum(n for _, _, n in data["visits"]), count)
                self.assertEqual(data["count"], count)
            day = query(rows, range="今天")
            self.assertEqual(day["trend"][9:13], [["09:00", 1], ["10:00", 1], ["11:00", 0], ["12:00", None]])
            self.assertEqual(day["visits"], [[56, "丙", 2]])
            for date, last in (("2026-03-03", 0), ("2026-03-05", None)):
                single = query(rows, range="自定义时间段", start_date=date, end_date=date)
                self.assertEqual(single["trend"][-1], ["23:00", last])
            self.assertEqual(query(rows, range="自定义时间段", start_date="bad")["trend"], [])
            self.assertEqual(query(rows, range="本周")["trend"][0], ["03.02", 1])
            self.assertEqual(query(rows, range="本月")["trend"][0], ["03.01", 1])
            old = query(rows, range="自定义时间段", start_date="2026-02-28", end_date="2026-03-01")
            self.assertEqual(old["trend"], [["02.28", 1], ["03.01", 1]])
            long = query(rows, range="自定义时间段", start_date="2025-01-01", end_date="2026-03-04")
            self.assertLessEqual(len(long["trend"]), 42)
            self.assertEqual(sum(v for _, v in long["trend"]), 5)
            distant = rows + [manual(12, stamp="2024-01-01 08:30:00")]
            all_time = query(distant, range="全部时间")
            self.assertEqual(all_time["count"], 6)
            self.assertEqual(sum(v for _, v in all_time["trend"]), 5)

    def test_other_interactions_exclude_known_types(self):
        rows = [manual(12), manual(34, "进入直播间", ""), manual(56, "礼物", amount=1),
                dict(manual(12), cmd="INTERACT_WORD", interact="关注")]
        data = query(rows, kind="其他互动")
        self.assertEqual(data["count"], 1)
        self.assertEqual(data["items"][0][3], "其他互动")
        self.assertEqual(query(rows)["count"], 4)

    def test_pagination_preserves_totals(self):
        result = query([manual(12, text=str(i)) for i in range(101)], page=2)
        self.assertEqual((result["pages"], result["count"], len(result["items"])), (2, 101, 1))
        self.assertEqual(result["top"], [["甲", 101]])

    def test_manual_spend_uses_paid_total(self):
        guard = manual(12, "上舰", "舰长", quantity=2, amount=276)
        self.assertEqual(events.yuan_of(guard), 276)
        self.assertEqual(query([guard, manual(34)], kind="消费")["spend"]["total"], 276)
        with self.assertRaises(ValueError):
            manual(12, "礼物", "测试礼物", amount=-1)

    def test_transaction_deduplication(self):
        gift = events.normalize(dict(cmd="SEND_GIFT", data=dict(
            uid=77, uname="测试用户", num=1, price=1000, coin_type="gold",
            tid="one", giftName="测试礼物")), 12)
        result = events.dedupe_events([gift, dict(gift), dict(gift, transaction_id="two")])
        self.assertEqual(len(result), 2)

    def test_guard_matching_respects_orders_and_actual_payment(self):
        def purchase(order, t, paid=None):
            cmd = "GUARD_BUY" if paid is None else "USER_TOAST_MSG"
            event = events.normalize(dict(cmd=cmd, data=dict(
                uid=77, guard_level=3, num=1, price=paid or 198000, payflow_id=order)), 12)
            return dict(event, ts=1735790400000 + t, collector_run="test")

        first, second = purchase("A", 0), purchase("B", 1000)
        paid_a, paid_b = purchase("A", 2700, 138000), purchase("B", 1100, 128000)
        for rows, expected in [
            ([first, second, paid_b], [("A", 198), ("B", 128)]),
            ([first, second, paid_b, paid_a], [("A", 138), ("B", 128)]),
            ([first, paid_b], [("A", 198)]),
            ([first, purchase(None, 100, 128000), paid_a], [("A", 138)]),
            ([first, purchase(None, 3100, 138000)], [("A", 198)]),
            ([first, dict(paid_a, room=34)], [("A", 198)]),
            ([purchase(123, 0), purchase("123", 5000, 138000)], [(123, 138)]),
            ([first, purchase("A", 1000), purchase("A", 3600, 138000)], [("A", 138)]),
            ([first, dict(paid_a, collector_run="other")], [("A", 198)]),
            ([first, purchase(None, 500, 138000)], [("A", 138)]),
            ([purchase(None, 0), second, paid_b], [(None, 198), ("B", 128)]),
            ([first, purchase("0", 500, 138000)], [("A", 138)]),
        ]:
            with self.subTest(expected=expected, rows=rows):
                result = events.dedupe_events(rows)
                self.assertEqual([(e["payflow_id"], events.yuan_of(e)) for e in result], expected)
                self.assertEqual(query(rows)["spend"]["total"], sum(value for _, value in expected))

    def test_scopes_change_with_wall(self):
        room = dict(followed=True, wall=False)
        self.assertTrue(rooms.eligible("all", {}))
        self.assertTrue(rooms.eligible("followed", room))
        self.assertFalse(rooms.eligible("wall", room))
        room.update(followed=False, wall=True)
        self.assertFalse(rooms.eligible("followed", room))
        self.assertTrue(rooms.eligible("wall", room))
        self.assertFalse(rooms.eligible("wall", {}))

    def test_local_confirmations(self):
        account = dict(uid=77, generation=1, uname="测试")
        base = dict(uid=77, generation=1, room_id=12, ts=1735790400000, text="测试", quantity=2)
        rows = [events.local_event(dict(base, kind=k, coins=c), account)
                for k, c in [("gift", 0), ("gift", 2000), ("sc", 30000), ("sc", 30000),
                             ("danmu", 0), ("like", 0), ("entry", 0)]]
        self.assertEqual(query(rows)["spend"]["total"], 62)
        self.assertEqual(query(rows)["count"], 7)
        self.assertEqual(query(rows)["totals"]["点赞"], 2)
        self.assertTrue(all(row[6] == "本机" for row in query(rows)["items"]))
        with self.assertRaises(ValueError):
            events.local_event(dict(base, generation=2, kind="gift", coins=1000), account)

    def test_beijing_days_and_monday_weeks(self):
        now = datetime(2026, 1, 5, 12, 30, 0, 123000, tzinfo=events.TZ)
        stamps = ["2025-12-28 23:59:59.999", "2025-12-29 00:00:00", "2026-01-01 00:00:00",
                  "2026-01-04 23:59:59.999", "2026-01-05 00:00:00", "2026-01-05 12:30:00.123",
                  "2026-01-05 12:30:00.124"]
        rows = [dict(manual(12, stamp=stamp), _yuan=0) for stamp in stamps]
        with patch.object(library, "datetime", wraps=datetime) as clock:
            clock.now.return_value = now
            for label in ("今天", "本周"):
                self.assertEqual(query(rows, range=label)["count"], 2)
        pages = report.render_pages(rows, {"uname": "测试"}, {12: "甲"}, 77, now=now)
        for suffix, count in [("day", 2), ("week", 2), ("day-2026-01-04", 1),
                              ("week-2025-12-29", 3), ("week-2025-12-22", 1)]:
            page = pages["live_report-" + suffix + ".html"]
            self.assertIn('弹幕</div><div class="v">%d<small>条' % count, page)
            self.assertIn("北京时间", page)
        self.assertIn("2025-12-29 至 2026-01-04", pages["live_report-week.html"])
        self.assertIn("live_report-day-2026-01-04.html", pages["live_report-day.html"])
        for html in pages.values():
            self.assertIn("live_report-day.html", html)
            self.assertIn("live_report-week.html", html)
            self.assertNotIn("live_report-24h", html)
            self.assertNotIn("live_report-7d", html)

    def test_current_day_without_activity_and_midweek(self):
        now = datetime(2026, 1, 1, 0, 0, tzinfo=events.TZ)
        rows = [dict(manual(12, stamp="2025-12-31 23:59:59.999"), _yuan=0)]
        pages = report.render_pages(rows, {}, {}, 77, now=now)
        self.assertIn('弹幕</div><div class="v">0<small>条', pages["live_report-day.html"])
        self.assertIn('弹幕</div><div class="v">1<small>条', pages["live_report-week.html"])
        self.assertIn("2025-12-29 至 2026-01-04", pages["live_report-week.html"])
        self.assertNotIn("live_report-day-2025-12-30.html", pages)
        empty = report.render_pages([], {}, {}, 77, now=now)
        for key in ("day", "week", "month", "year"):
            self.assertIn("live_report-" + key + ".html", empty)

    def test_single_period_preview_and_share(self):
        now = datetime(2026, 1, 5, 12, tzinfo=report.TZ)
        rows = [dict(manual(12, "礼物", "礼物", "2026-01-04 23:59:59", amount=12), _yuan=12),
                dict(manual(12, "礼物", "礼物", "2026-01-05 00:00:00", amount=48), _yuan=48)]
        args = (rows, {"uname": "本机测试账号"}, {12: "甲"}, 77)
        for period, current, old in (("day", "2026-01-05", "2026-01-04"),
                                     ("week", "2026-01-05", "2025-12-29")):
            data = report.preview(*args, period, now=now)
            self.assertEqual(data["key"], current)
            self.assertEqual(list(dict(data["options"])), [current, old])
            self.assertIn("¥48.00", data["html"])
            self.assertIn("按时间倒序 · 1 笔", data["html"])
            self.assertIn(".money-pager{display:none;", data["html"])
            prior = report.preview(*args, period, old, now=now)["html"]
            self.assertIn("¥12.00", prior)
            self.assertNotIn("¥48.00", prior)
        for period in ("day", "week", "month", "year", "career"):
            html = report.preview(*args, period, now=now)["html"]
            self.assertNotIn("live_report", html)
            for text in ("本机测试账号", "UID 77", "总览", "活动节奏", "打米记录", "频道偏好"):
                self.assertIn(text, html)
        with self.assertRaises(ValueError):
            report.preview(*args, "day", "2026-01-06", now=now)

    def test_entry_ranking_has_stable_room_ids(self):
        rows = [manual(r, "进入直播间", text="", stamp=f"2026-12-1{day} 12:00:00")
                for day in (7, 8) for r in (34, 12, 56, 78)]
        data = query(rows)
        self.assertEqual(data["top"], [])
        self.assertEqual(data["count"], 8)
        self.assertEqual(data["visits"], [[12, "甲", 2], [34, "乙", 2], [56, "丙", 2], [78, "78", 2]])
        self.assertEqual(query(rows, kind="进房", room=34)["top_ids"], [34])
        self.assertEqual(query(rows + [manual(12)])["top_ids"], [12])

    def test_report_navigation(self):
        pages = report.render_pages([dict(manual(12), _yuan=0)], {"uname": "测试用户"},
                                    {12: "甲"}, 77)
        for name in ("live_report", "live_report-month", "live_report-year",
                     "live_report-month-2025-01", "live_report-year-2025"):
            self.assertIn("<html", pages[name + ".html"].lower())


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import json
import os
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from cursor_atlas import __version__, ui
from cursor_atlas.models import CatalogReport, ROLE_ORDER, SchemeRecord, SchemeVariant, SkinCard, SourceRef
from cursor_atlas.updater import UpdateResult, summarize_release_notes


def _fake_report(total: int, parent: Path) -> CatalogReport:
    cards: list[SkinCard] = []
    records: list[SchemeRecord] = []
    for index in range(total):
        name = f"Demo Style {index} Animated"
        variant = SchemeVariant(
            scheme_name=name,
            source=SourceRef("zip", str(parent / f"style-{index}.zip"), ""),
            roles={},
            missing_roles=list(ROLE_ORDER),
            digest=f"{index:024x}",
        )
        record = SchemeRecord(
            scheme_name=name,
            primary=variant,
            family_key=f"demostyle{index}",
            uid=f"r{index:04d}",
            origin="author",
            edition="animated",
            directory_family_key=f"demostyle{index}",
        )
        records.append(record)
        cards.append(
            SkinCard(
                uid=f"c{index:04d}",
                title=f"演示皮肤 {index}",
                subtitle="1 个方案",
                family_key=record.family_key,
                primary=record,
                members=[record],
                author="作者订阅",
                series="演示系列",
            )
        )
    stats = SimpleNamespace(cards=total, schemes_recognized=total)
    return CatalogReport(scanned_roots=[], active=records[0], cards=cards, notices=[], stats=stats)


class _Wheel:
    def __init__(self, delta: int):
        self.delta = delta


@unittest.skipUnless(os.name == "nt", "Tkinter desktop UI tests run on Windows")
class UpgradeUiTests(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.base = Path(self._temp.name)
        self._env = mock.patch.dict(os.environ, {"LOCALAPPDATA": str(self.base / "Local"), "USERPROFILE": str(self.base / "Home"), "CURSOR_ATLAS_DISABLE_AUTO_UPDATE": "1"})
        self._env.start()
        self.report = _fake_report(18, self.base / "source")
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self._env.stop()
            self._temp.cleanup()
            self.skipTest(f"Tk display unavailable: {exc}")
        with mock.patch("cursor_atlas.ui.scan_workspace", return_value=self.report):
            self.app = ui.CursorAtlasApp(self.root, initial_scan=[str(self.base / "source")], view_mode="half")
        self.app._developer_notice_ack = True
        deadline = time.monotonic() + 4
        while self.app.report is None and time.monotonic() < deadline:
            self.root.update()
            time.sleep(0.01)
        self.assertIs(self.app.report, self.report)
        self.root.update()

    def tearDown(self):
        try:
            self.app._on_close()
        except Exception:
            pass
        self._env.stop()
        self._temp.cleanup()

    def test_theme_toggle_persists_across_restart(self):
        self.app.toggle_theme("light")
        self.root.update()
        self.assertEqual(self.app.theme_name, "light")
        self.assertIs(self.app.theme, ui.THEMES["light"])
        self.assertEqual(json.loads(self.app._prefs_path.read_text(encoding="utf-8"))["theme"], "light")
        self.app._on_close()
        self.root.update()
        second_root = tk.Tk()
        try:
            with mock.patch("cursor_atlas.ui.scan_workspace", return_value=self.report):
                restarted = ui.CursorAtlasApp(second_root, initial_scan=[str(self.base / "source")], view_mode="half")
            self.assertEqual(restarted.theme_name, "light")
            self.assertIs(restarted.theme, ui.THEMES["light"])
            restarted._developer_notice_ack = True
            restarted._on_close()
        finally:
            try:
                second_root.destroy()
            except tk.TclError:
                pass

    def test_scroll_moves_header_search_and_cards_together_without_overlap(self):
        canvas = self.app.canvas
        self.assertGreater(self.app._grid_max_scroll, self.app.TOPBAR_H)
        before_header = canvas.bbox("scroll_header")
        before_grid = canvas.bbox("grid")
        before_search = canvas.coords(self.app._search_window_id)
        self.assertIsNotNone(before_header)
        self.assertIsNotNone(before_grid)
        self.assertLessEqual(before_header[3], before_grid[1] + 1)

        self.app._scroll_grid_by(-240)
        self.root.update()
        moved = self.app._grid_scroll
        self.assertGreaterEqual(moved, 180)
        after_header = canvas.bbox("scroll_header")
        after_grid = canvas.bbox("grid")
        after_search = canvas.coords(self.app._search_window_id)
        self.assertAlmostEqual(after_header[1], before_header[1] - moved, delta=1)
        self.assertAlmostEqual(after_grid[1], before_grid[1] - moved, delta=1)
        self.assertAlmostEqual(after_search[1], before_search[1] - moved, delta=1)
        self.assertAlmostEqual(after_search[0], before_search[0], delta=1)
        self.assertLessEqual(after_header[3], after_grid[1] + 1)

        # Further wheel input over the embedded search Entry must reach the
        # same scroll container, even though its events do not bubble to Canvas.
        previous = self.app._grid_scroll
        self.app.search_entry.event_generate("<MouseWheel>", delta=-120)
        self.root.update()
        self.assertGreater(self.app._grid_scroll, previous)
        self.assertEqual(canvas.itemcget(self.app._search_window_id, "state"), "hidden")

        self.app._scroll_grid_by(120 * 20)
        self.root.update()
        self.assertEqual(self.app._grid_scroll, 0)
        self.assertEqual(canvas.itemcget(self.app._search_window_id, "state"), "normal")
        restored = canvas.bbox("scroll_header")
        self.assertAlmostEqual(restored[1], before_header[1], delta=1)

    def test_rerender_keeps_header_offset_in_sync(self):
        self.app._scroll_grid_by(-300)
        self.root.update()
        moved = self.app._grid_scroll
        self.assertGreater(moved, 0)
        topbar = self.app.canvas.bbox("scroll_header")
        self.app._render_report(self.report)
        self.root.update()
        rerendered = self.app.canvas.bbox("scroll_header")
        grid = self.app.canvas.bbox("grid")
        self.assertAlmostEqual(rerendered[1], topbar[1], delta=1)
        self.assertLessEqual(rerendered[3], grid[1] + 1)
        self.assertAlmostEqual(self.app.canvas.coords(self.app._search_window_id)[1], 42 - moved, delta=1)

    def test_grid_scrollbar_can_be_dragged_and_back_to_top_works(self):
        canvas = self.app.canvas
        self.assertTrue(canvas.find_withtag("scrollbar"))
        self.assertTrue(canvas.find_withtag("scrollbar_track"))
        self.assertTrue(canvas.tag_bind("scrollbar", "<Button-1>"))
        self.assertTrue(canvas.tag_bind("scrollbar", "<B1-Motion>"))
        self.app._scroll_grid_by(-300)
        self.root.update()
        self.assertGreater(self.app._grid_scroll, 40)
        back_items = canvas.find_withtag("back_top_grid")
        self.assertTrue(back_items)
        self.assertTrue(all(canvas.itemcget(item, "state") == "normal" for item in back_items))
        self.app._back_to_top("back_top_grid")
        self.root.update()
        self.assertEqual(self.app._grid_scroll, 0)
        self.assertTrue(all(canvas.itemcget(item, "state") == "hidden" for item in canvas.find_withtag("back_top_grid")))
        bbox = canvas.bbox(self.app._scroll_thumb_id)
        self.assertIsNotNone(bbox)
        self.app._grid_scrollbar_press(SimpleNamespace(y=bbox[1] + 5))
        self.app._grid_scrollbar_motion(SimpleNamespace(y=bbox[1] + 160))
        self.app._grid_scrollbar_release(None)
        self.root.update()
        self.assertGreater(self.app._grid_scroll, 0)
        self.app._grid_scrollbar_press(SimpleNamespace(y=bbox[1] + 5))
        self.app._grid_scrollbar_motion(SimpleNamespace(y=100000))
        self.app._grid_scrollbar_release(None)
        self.assertEqual(self.app._grid_scroll, self.app._grid_max_scroll)

    def test_drawer_scrollbar_can_be_dragged_and_back_to_top_works(self):
        self.app.width = min(self.app.width, 1180)
        self.app.height = 640
        self.app._render_report(self.report)
        uid = self.report.cards[0].uid
        self.app._select_card(uid)
        self.root.update()
        self.assertGreater(self.app._drawer_max_scroll, 0)
        canvas = self.app.canvas
        self.assertTrue(canvas.find_withtag("drawer_scrollbar"))
        self.assertTrue(canvas.find_withtag("drawer_scrollbar_track"))
        self.assertTrue(canvas.tag_bind("drawer_scrollbar", "<Button-1>"))
        bbox = canvas.bbox(self.app._drawer_thumb_id)
        self.assertIsNotNone(bbox)
        self.app._drawer_scrollbar_press(SimpleNamespace(y=bbox[1] + 5))
        self.app._drawer_scrollbar_motion(SimpleNamespace(y=bbox[1] + 120))
        self.app._drawer_scrollbar_release(None)
        self.root.update()
        self.assertGreater(self.app._drawer_scroll, 0)
        back_items = canvas.find_withtag("back_top_drawer")
        self.assertTrue(back_items)
        self.assertTrue(all(canvas.itemcget(item, "state") == "normal" for item in back_items))
        self.app._back_to_top("back_top_drawer")
        self.root.update()
        self.assertEqual(self.app._drawer_scroll, 0)
        self.assertTrue(all(canvas.itemcget(item, "state") == "hidden" for item in canvas.find_withtag("back_top_drawer")))

    def test_detail_scrollbar_and_back_to_top(self):
        self.app._right_click_card(None, self.report.cards[0].uid)
        self.root.update()
        detail = self.app._detail
        self.assertIsNotNone(detail)
        detail._refresh_detail_scroll_ui()
        first, last = detail.canvas.yview()
        self.assertLess(float(last) - float(first), 0.999)
        height = max(1, detail._scroll_canvas.winfo_height())
        detail._d_scroll_press(SimpleNamespace(y=4))
        detail._d_scroll_motion(SimpleNamespace(y=height * 0.7))
        detail._d_scroll_release(None)
        self.root.update()
        detail._refresh_detail_scroll_ui()
        self.assertGreater(float(detail.canvas.yview()[0]), 0.05)
        self.assertTrue(detail._d_top_visible)
        detail._scroll_to_top()
        self.root.update()
        detail._refresh_detail_scroll_ui()
        self.assertAlmostEqual(float(detail.canvas.yview()[0]), 0.0, places=3)
        self.assertFalse(detail._d_top_visible)
        detail.close()

    def test_member_hover_tooltip_shows_full_description_and_hides(self):
        record = self.report.cards[0].primary
        self.app._member_hover(record, SimpleNamespace(x_root=220, y_root=220))
        self.root.update()
        tip = self.app._tooltip
        self.assertIsNotNone(tip.window)
        self.assertTrue(tip.window.winfo_exists())
        texts = [tip.canvas.itemcget(item, "text") for item in tip.canvas.find_all() if tip.canvas.type(item) == "text"]
        joined = "\n".join(texts)
        self.assertIn(record.scheme_name, joined)
        self.assertIn("方案：", joined)
        self.assertIn("版本：", joined)
        self.assertIn("角色：", joined)
        self.app._member_leave()
        self.root.update()
        deadline = time.monotonic() + 2
        while tip.window.state() != "withdrawn" and time.monotonic() < deadline:
            self.root.update()
            time.sleep(0.01)
        self.assertEqual(tip.window.state(), "withdrawn")

    def test_recent_right_click_removes_only_history(self):
        record = self.report.cards[0].primary
        original = self.base / "source" / "keep-original.zip"
        original.parent.mkdir(parents=True, exist_ok=True)
        original.write_bytes(b"source must stay")
        self.app._recent = ["Other Animated", record.scheme_name]
        self.app._save_prefs()
        prefs_file = self.app._prefs_path
        self.app._open_recent_menu(SimpleNamespace(x_root=200, y_root=200), record)
        self.root.update()
        self.assertIsInstance(self.app._popup, ui.ActionMenu)
        items = self.app._popup.items
        self.assertTrue(any(item[0] == "item" and item[3] is True and "保留原文件" in item[1] for item in items))
        callback = next(item[2] for item in items if item[0] == "item" and item[3] is True)
        self.app._popup.close()
        callback()
        self.root.update()
        self.assertEqual(self.app._recent, ["Other Animated"])
        self.assertEqual(json.loads(prefs_file.read_text(encoding="utf-8"))["recent"], ["Other Animated"])
        self.assertEqual(original.read_bytes(), b"source must stay")
        self.assertEqual(len(self.report.cards), 18)

    def test_recent_menu_dismisses_on_non_delete_press_but_keeps_delete_clickable(self):
        record = self.report.cards[0].primary
        self.app._open_recent_menu(SimpleNamespace(x_root=200, y_root=200), record)
        menu = self.app._popup
        self.assertIsInstance(menu, ui.ActionMenu)
        menu._buttons_down = (False, False, False)
        outside = (menu._screen_x + menu.width + 80, menu._screen_y + menu.height + 40)
        with mock.patch.object(menu, "_pointer_buttons_down", return_value=(True, False, False)), mock.patch.object(menu, "_pointer_position", return_value=outside):
            menu._poll_outside()
        self.assertTrue(menu._closed)
        self.assertIsNone(self.app._popup)
        self.assertEqual(len(self.report.cards), 18)  # dismissal alone changes nothing
        self.app._open_recent_menu(SimpleNamespace(x_root=200, y_root=200), record)
        menu = self.app._popup
        menu._buttons_down = (False, False, False)
        left, top, right, bottom = menu._delete_rects[0]
        inside = ((left + right) // 2, (top + bottom) // 2)
        with mock.patch.object(menu, "_pointer_buttons_down", return_value=(True, False, False)), mock.patch.object(menu, "_pointer_position", return_value=inside):
            menu._poll_outside()
        self.assertFalse(menu._closed)
        self.assertIs(self.app._popup, menu)
        menu.close()

    def test_drawer_and_right_click_detail_expose_red_real_delete(self):
        uid = self.report.cards[0].uid
        self.app._select_card(uid)
        self.root.update()
        drawer_del = f"drawer_delete_{uid}"
        items = self.app.canvas.find_withtag(drawer_del)
        self.assertTrue(items)
        self.assertTrue(any("删除皮肤及原文件" in str(self.app.canvas.itemcget(item, "text")) for item in items if self.app.canvas.type(item) == "text"))
        self.assertTrue(self.app.canvas.find_withtag("drawer_size_slider"))
        danger, _bg, _line = ui.danger_colors(self.app.theme)
        self.assertTrue(any(self.app.canvas.itemcget(item, "fill") == danger for item in items if self.app.canvas.type(item) == "text"))
        self.assertTrue(self.app.canvas.tag_bind(drawer_del, "<Button-1>"))

        self.app._right_click_card(None, uid)
        self.root.update()
        self.assertIsNotNone(self.app._detail)
        detail = self.app._detail
        self.assertTrue(detail.window.winfo_exists())
        self.assertTrue(detail.record.scheme_name.startswith("Demo Style 0"))
        detail_items = detail.canvas.find_withtag("detail_delete")
        self.assertTrue(detail_items)
        self.assertTrue(any("删除皮肤及原文件" in str(detail.canvas.itemcget(item, "text")) for item in detail_items if detail.canvas.type(item) == "text"))
        self.assertTrue(detail.canvas.tag_bind("detail_delete", "<Button-1>"))
        detail.close()

    def test_deleting_active_skin_switches_to_another_complete_skin_first(self):
        from cursor_atlas.deletion import DeletePlan

        for card in self.report.cards:
            variant = card.members[0].primary
            variant.roles = {role: f"Demo/{role}.ani" for role in ROLE_ORDER}
            variant.missing_roles = []
            card.members[0].is_active = card.uid == self.report.cards[0].uid
        active_card = self.report.cards[0]
        plan = DeletePlan(
            card_uid=active_card.uid,
            title=active_card.title,
            scheme_names=(active_card.primary.scheme_name,),
            originals=("X:/placeholder/original.zip",),
            managed_links=(),
            derived_dirs=(),
        )
        calls = []

        def fake_apply(record, size):
            calls.append((record.scheme_name, size))

        with mock.patch("cursor_atlas.ui.apply_scheme", side_effect=fake_apply):
            chosen = self.app._switch_away_before_delete(active_card, plan)
        self.assertEqual(chosen, self.report.cards[1].primary.scheme_name)
        self.assertEqual([name for name, _size in calls], [self.report.cards[1].primary.scheme_name])
        self.assertGreaterEqual(calls[0][1], 32)

    def test_update_announcement_is_brief_and_acknowledged_once_per_version(self):
        result = UpdateResult(
            "update_available",
            __version__,
            "9.9.9",
            release_url="https://github.com/ly15285252659/cursor-atlas/releases/tag/v9.9.9",
            notes="# 光标图鉴 v9.9.9\n- 新增**启动更新公告**\n- 修复 `最近使用` 菜单关闭\n[完整说明](https://example.invalid)",
        )
        self.app._update_result = result
        self.app._maybe_show_update_notice()
        self.root.update()
        dialog = self.app._update_dialog
        self.assertIsNotNone(dialog)
        texts = [dialog.canvas.itemcget(item, "text") for item in dialog.canvas.find_all() if dialog.canvas.type(item) == "text"]
        self.assertIn("发现新版本 v9.9.9", texts)
        self.assertIn("本次更新", texts)
        self.assertTrue(any("启动更新公告" in text for text in texts))
        self.assertTrue(any("最近使用" in text for text in texts))
        self.assertFalse(any("光标图鉴 v9.9.9" in text for text in texts))
        self.assertFalse(any("https://example.invalid" in text for text in texts))
        # Asking to present again while open only lifts the same dialog.
        self.app._maybe_show_update_notice()
        self.assertIs(self.app._update_dialog, dialog)
        dialog.acknowledge()
        self.root.update()
        self.assertIsNone(self.app._update_dialog)
        prefs = json.loads(self.app._prefs_path.read_text(encoding="utf-8"))
        self.assertEqual(prefs["update_notice_ack_version"], "9.9.9")
        # The same release must never pop up again.
        self.app._maybe_show_update_notice()
        self.assertIsNone(self.app._update_dialog)
        # A later release is a new announcement and may be shown once.
        self.app._update_result = UpdateResult("update_available", __version__, "10.0.0", release_url=result.release_url, notes="- 新版本")
        self.app._maybe_show_update_notice()
        self.root.update()
        self.assertIsNotNone(self.app._update_dialog)
        self.app._update_dialog.acknowledge()

    def test_update_dialog_primary_action_opens_upstream_and_acknowledges(self):
        from cursor_atlas.self_update import DownloadedUpdate

        url = "https://github.com/ly15285252659/cursor-atlas/releases/tag/v9.9.9"
        result = UpdateResult("update_available", __version__, "9.9.9", release_url=url, notes="- 更新内容")
        dialog = ui.UpdateNoticeDialog(self.app, result)
        fake = DownloadedUpdate(Path(self.base) / "update.exe", "CursorAtlas-9.9.9-win64-portable.exe", "a" * 64, "https://api.github.com/asset", "portable")
        with mock.patch("cursor_atlas.ui.runtime_channel", return_value="portable"), mock.patch("cursor_atlas.ui.download_update", return_value=fake) as download, mock.patch("cursor_atlas.ui.stage_update") as stage, mock.patch.object(self.app, "_on_close"):
            dialog.start_update()
            deadline = time.monotonic() + 3
            while not dialog._done and time.monotonic() < deadline:
                self.root.update()
                time.sleep(0.01)
            self.root.update()
        download.assert_called_once()
        stage.assert_called_once_with(fake, result)
        self.assertEqual(self.app._update_notice_ack_version, "9.9.9")
        prefs = json.loads(self.app._prefs_path.read_text(encoding="utf-8"))
        self.assertEqual(prefs["update_notice_ack_version"], "9.9.9")
        self.assertTrue(dialog._done)
        dialog._close()

    def test_background_update_check_shows_popup_without_busy_toast(self):
        result = UpdateResult("update_available", __version__, "12.3.4", release_url="https://github.com/ly15285252659/cursor-atlas/releases/tag/v12.3.4", notes="- 自动检查发现的新版本")
        with mock.patch("cursor_atlas.ui.check_for_update", return_value=result) as check:
            self.app._start_update_check(manual=False)
            deadline = time.monotonic() + 3
            while self.app._update_dialog is None and time.monotonic() < deadline:
                self.root.update()
                time.sleep(0.01)
        check.assert_called_once_with()
        self.assertIsNotNone(self.app._update_dialog)
        self.assertIsNone(self.app._toast)
        self.app._update_dialog._close()


if __name__ == "__main__":
    unittest.main()

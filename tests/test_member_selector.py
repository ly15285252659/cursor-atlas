from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cursor_atlas import ui
from cursor_atlas.models import CatalogReport, CoverPreview, ROLE_ORDER, SchemeRecord, SchemeVariant, SkinCard, SourceRef


def _record(uid: str, name: str, edition: str, ratio: str) -> SchemeRecord:
    variant = SchemeVariant(
        scheme_name=name,
        source=SourceRef("zip", f"C:/fake/{uid}.zip", ""),
        roles={},
        missing_roles=list(ROLE_ORDER),
        digest=f"{uid:0>24}",
    )
    return SchemeRecord(
        scheme_name=name, primary=variant, family_key="demo", uid=uid,
        origin="author", edition=edition, ratio=ratio, character_name="演示",
    )


def _multi_tier_card() -> tuple[SkinCard, dict[str, SchemeRecord]]:
    specs = [
        ("animA", "Demo Animated A", "animated", "A"),
        ("statA", "Demo Static A", "static", "A"),
        ("animB", "Demo Animated B", "animated", "B"),
        ("statB", "Demo Static B", "static", "B"),
        ("animC", "Demo Animated C", "animated", "C"),
        ("statC", "Demo Static C", "static", "C"),
        ("pointer", "Demo Pointer Only", "pointer_only", ""),
    ]
    records = {uid: _record(uid, name, edition, ratio) for uid, name, edition, ratio in specs}
    members = list(records.values())
    card = SkinCard(
        uid="c0000", title="演示", subtitle="7 个方案", family_key="demo",
        primary=records["animC"], members=members, has_size_tiers=True,
        tiers=("A", "B", "C"), editions=("动态", "静态", "纯指针"),
        author="作者订阅", series="演示",
    )
    report = CatalogReport(scanned_roots=[], active=records["animC"], cards=[card], notices=[], stats=object())
    return card, records


class PickMemberTest(unittest.TestCase):
    def test_pick_keeps_other_axis_and_falls_back(self) -> None:
        card, m = _multi_tier_card()
        self.assertIs(ui.pick_card_member(card, m["animB"], edition="static"), m["statB"])
        self.assertIs(ui.pick_card_member(card, m["animB"], edition="animated"), m["animB"])
        self.assertIs(ui.pick_card_member(card, m["animB"], edition="pointer_only"), m["pointer"])
        self.assertIs(ui.pick_card_member(card, m["animB"], ratio="A"), m["animA"])
        self.assertIs(ui.pick_card_member(card, m["statB"], ratio="C"), m["statC"])
        self.assertIs(ui.pick_card_member(card, m["pointer"], ratio="B"), m["animB"])
        self.assertIsNone(ui.pick_card_member(card, m["animB"], edition="unknown"))
        self.assertIsNone(ui.pick_card_member(card, m["animB"], ratio="E"))

    def test_member_info_contains_full_tier_description(self) -> None:
        _card, m = _multi_tier_card()
        record = m["animA"]
        record.cover = CoverPreview(image=None, source_file="Arrow.ani", frame_count=12, embedded_sizes=(32, 48, 64))
        record.primary.roles = {"Arrow": "Demo/Arrow.ani"}
        record.is_active = True
        title, lines = ui.member_info_text(record)
        self.assertIn("A 档 · 迷你", title)
        self.assertIn("动态", title)
        text = "\n".join([title, *lines])
        for expected in (
            "方案：Demo Animated A", "版本：动态", "档位：A 档（迷你）",
            "内嵌尺寸：32–64 px", "12 帧 · 动态", "当前正在使用", "来源：",
        ):
            self.assertIn(expected, text)
        record.is_active = False
        record.cover = None
        _title, lines = ui.member_info_text(record)
        joined = "\n".join(lines)
        self.assertIn("预览：暂不可用", joined)
        self.assertIn("点击切换到该方案", joined)
        self.assertIn("角色：1/17", joined)


class MemberSelectorRenderTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        import tkinter as tk

        try:
            cls.root = tk.Tk()
            cls.root.withdraw()
        except tk.TclError as exc:  # 无显示环境下跳过界面度量测试
            raise unittest.SkipTest(f"Tk 不可用：{exc}") from exc

    @classmethod
    def tearDownClass(cls) -> None:
        cls.root.destroy()

    def test_selector_shows_versions_and_tiers_within_width(self) -> None:
        import tkinter as tk

        card, m = _multi_tier_card()
        try:
            for percent in (90, 100, 150, 250):
                ui.set_font_scale(percent / 100.0)
                for width in (320, 520, 900):
                    canvas = tk.Canvas(self.root, width=1400, height=900)
                    chosen: list[tuple[str, str]] = []
                    start_y = 30.0
                    bottom = ui.draw_member_selector(
                        canvas, ui.THEMES["dark"], card, m["animB"], 24.0, start_y, width,
                        lambda cu, ru: chosen.append((cu, ru)),
                        prefix="t", heading="切换版本 / 档位", tags=("sel",),
                    )
                    self.assertGreater(bottom, start_y, f"{percent}% @ {width}")
                    self.assertTrue(canvas.find_withtag("t_edition_statB"), f"{percent}% @ {width}: 缺少版本标签")
                    self.assertTrue(canvas.find_withtag("t_ratio_animA"), f"{percent}% @ {width}: 缺少档位标签")
                    self.assertTrue(canvas.find_withtag("sel"))
                    self.assertTrue(canvas.find_withtag("member_selected"))
                    self.assertTrue(canvas.tag_bind("t_edition_statB", "<Button-1>"))
                    self.assertTrue(canvas.tag_bind("t_ratio_animA", "<Button-1>"))
                    self.assertFalse(canvas.tag_bind("t_edition_animB", "<Button-1>"))
                    self.assertFalse(canvas.tag_bind("t_ratio_animB", "<Button-1>"))
                    shapes = [item for item in canvas.find_withtag("member_chip") if canvas.type(item) == "polygon"]
                    self.assertGreaterEqual(len(shapes), 5)
                    boxes = [canvas.bbox(item) for item in shapes]
                    for box in boxes:
                        assert box is not None
                        self.assertGreaterEqual(box[0], 23, f"{percent}% @ {width}: 标签超出左侧")
                        self.assertLessEqual(box[2], 24 + width + 1, f"{percent}% @ {width}: 标签超出右侧")
                        self.assertLessEqual(box[3], bottom + 2, f"{percent}% @ {width}: 标签超出底部")
                    for index, a in enumerate(boxes):
                        assert a is not None
                        for b in boxes[index + 1:]:
                            assert b is not None
                            overlap = not (a[2] <= b[0] + 0.5 or b[2] <= a[0] + 0.5 or a[3] <= b[1] + 0.5 or b[3] <= a[1] + 0.5)
                            self.assertFalse(overlap, f"{percent}% @ {width}: 标签重叠 {a} {b}")
                    canvas.destroy()
        finally:
            ui.set_font_scale(1.0)

    def test_selector_binds_hover_for_selected_and_unselected_chips(self) -> None:
        import tkinter as tk

        ui.set_font_scale(1.0)
        try:
            card, m = _multi_tier_card()
            canvas = tk.Canvas(self.root, width=1400, height=900)
            bottom = ui.draw_member_selector(
                canvas, ui.THEMES["dark"], card, m["animB"], 24.0, 30.0, 520.0,
                lambda *_: None, prefix="hov", heading="切换版本 / 档位",
                on_hover=lambda *_: None, on_leave=lambda: None,
            )
            self.assertGreater(bottom, 30.0)
            for tag in ("hov_ratio_animA", "hov_ratio_animB", "hov_edition_statB", "hov_edition_animB"):
                self.assertTrue(canvas.tag_bind(tag, "<Enter>"), f"{tag} 缺少悬浮绑定")
                self.assertTrue(canvas.tag_bind(tag, "<Leave>"), f"{tag} 缺少移出绑定")
            self.assertTrue(canvas.tag_bind("hov_ratio_animA", "<Button-1>"))
            self.assertFalse(canvas.tag_bind("hov_ratio_animB", "<Button-1>"))
            canvas.destroy()
        finally:
            ui.set_font_scale(1.0)

    def test_single_axis_and_single_member_cards(self) -> None:
        import tkinter as tk

        try:
            ui.set_font_scale(1.0)
            card, m = _multi_tier_card()
            canvas = tk.Canvas(self.root, width=1200, height=600)
            same = ui.draw_member_selector(canvas, ui.THEMES["dark"], card, m["animB"], 20.0, 20.0, 400.0, lambda *_: None, prefix="all")
            self.assertGreater(same, 20.0)
            self.assertTrue(canvas.find_withtag("all_edition_statB"))
            self.assertTrue(canvas.find_withtag("all_ratio_animA"))
            canvas.destroy()

            only_tiers = SkinCard(
                uid="c1", title="纯档位", subtitle="", family_key="t", primary=m["animC"],
                members=[m["animA"], m["animB"], m["animC"]], has_size_tiers=True, tiers=("A", "B", "C"),
            )
            canvas = tk.Canvas(self.root, width=1200, height=600)
            ui.draw_member_selector(canvas, ui.THEMES["dark"], only_tiers, m["animA"], 20.0, 20.0, 400.0, lambda *_: None, prefix="tier")
            self.assertTrue(canvas.find_withtag("tier_ratio_animB"))
            self.assertFalse(canvas.find_withtag("tier_edition_animB"))
            canvas.destroy()

            single = SkinCard(uid="c2", title="单方案", subtitle="", family_key="s", primary=m["animA"], members=[m["animA"]])
            canvas = tk.Canvas(self.root, width=1200, height=600)
            unchanged = ui.draw_member_selector(canvas, ui.THEMES["dark"], single, m["animA"], 20.0, 20.0, 400.0, lambda *_: None, prefix="one")
            self.assertEqual(unchanged, 20.0)
            self.assertFalse(canvas.find_withtag("member_chip"))
            canvas.destroy()
        finally:
            ui.set_font_scale(1.0)


class ChooseMemberTest(unittest.TestCase):
    def _app(self, report: CatalogReport) -> "ui.CursorAtlasApp":
        app = object.__new__(ui.CursorAtlasApp)
        app.report = report
        app._selected_card_uid = None
        app._selected_record_uid = None
        app._selected_variant = {}
        app._detail = None
        app._drawer_enter = False
        app._tech_open = False
        app._drawer_scroll = 0
        app._drawer_max_scroll = 0
        app._cursor_size = 48
        app._cursor_size_preview = 48
        app.rendered = []
        app._ensure_cover = lambda _record: True
        app._close_popup = lambda: None
        app._render_report = lambda rep: app.rendered.append(rep)
        return app

    def test_choose_member_switches_variant_and_keeps_scroll(self) -> None:
        card, m = _multi_tier_card()
        report = CatalogReport(scanned_roots=[], active=m["animC"], cards=[card], notices=[], stats=object())
        app = self._app(report)
        with mock.patch("cursor_atlas.ui.current_cursor_size", return_value=48):
            app._select_card(card.uid)
        self.assertEqual(app._selected_record_uid, m["animC"].uid)
        app._drawer_scroll = 160
        app._drawer_max_scroll = 400
        app._tech_open = True
        app._choose_member(card.uid, m["animA"].uid)
        self.assertEqual(app._selected_card_uid, card.uid)
        self.assertEqual(app._selected_record_uid, m["animA"].uid)
        self.assertEqual(app._selected_variant[card.uid], m["animA"].uid)
        self.assertEqual(app._drawer_scroll, 160)
        self.assertEqual(app._drawer_max_scroll, 400)
        self.assertTrue(app._tech_open)
        self.assertEqual(len(app.rendered), 2)
        app._choose_member(card.uid, m["animA"].uid)
        self.assertEqual(len(app.rendered), 2)
        app._choose_member(card.uid, "missing-uid")
        self.assertEqual(app._selected_record_uid, m["animA"].uid)
        self.assertEqual(app._drawer_scroll, 160)

    def test_select_card_remembers_chosen_member(self) -> None:
        card, m = _multi_tier_card()
        report = CatalogReport(scanned_roots=[], active=m["animC"], cards=[card], notices=[], stats=object())
        app = self._app(report)
        with mock.patch("cursor_atlas.ui.current_cursor_size", return_value=48), mock.patch("cursor_atlas.ui.read_active_cursors") as _read:
            app._select_card(card.uid)
            app._choose_member(card.uid, m["statB"].uid)
            app._select_card(card.uid)
        self.assertEqual(app._selected_record_uid, m["statB"].uid)
        self.assertEqual(app._preferred_record(card).uid, m["statB"].uid)
        app._select_card(card.uid, m["animA"].uid)
        self.assertEqual(app._selected_record_uid, m["animA"].uid)


if __name__ == "__main__":
    unittest.main()

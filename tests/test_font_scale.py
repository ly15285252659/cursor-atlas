from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cursor_atlas import ui


def _glyph_bounds(canvas, tag: str) -> tuple[float, float, float, float]:
    """按几何坐标（含线宽/描边外扩）计算画布元素的真实视觉包围盒。"""
    xs: list[float] = []
    ys: list[float] = []
    for item in canvas.find_withtag(tag):
        kind = canvas.type(item)
        co = canvas.coords(item)
        pad = float(canvas.itemcget(item, "width") or 0.0) / 2.0 if kind in ("line", "oval") else 0.0
        if kind == "oval":
            xs.extend((co[0] - pad, co[2] + pad))
            ys.extend((co[1] - pad, co[3] + pad))
        elif kind == "line":
            xs.extend((min(co[0], co[2]) - pad, max(co[0], co[2]) + pad))
            ys.extend((min(co[1], co[3]) - pad, max(co[1], co[3]) + pad))
        else:
            xs.extend(co[0::2])
            ys.extend(co[1::2])
    return min(xs), min(ys), max(xs), max(ys)


class FontScaleOptionsTest(unittest.TestCase):
    def test_options_range_and_steps(self) -> None:
        self.assertEqual(ui.FONT_PERCENT_OPTIONS, (90, 100, 125, 150, 175, 200, 225, 250))
        self.assertEqual(ui.FONT_PERCENT_OPTIONS[0], ui.FONT_PERCENT_MIN)
        self.assertEqual(ui.FONT_PERCENT_OPTIONS[-1], ui.FONT_PERCENT_MAX)
        for previous, current in zip(ui.FONT_PERCENT_OPTIONS[1:], ui.FONT_PERCENT_OPTIONS[2:]):
            self.assertEqual(current - previous, ui.FONT_PERCENT_STEP)

    def test_snap_clamps_and_maps_legacy_presets(self) -> None:
        self.assertEqual(ui.snap_font_percent(10), 90)
        self.assertEqual(ui.snap_font_percent(90), 90)
        self.assertEqual(ui.snap_font_percent(100), 100)
        self.assertEqual(ui.snap_font_percent(115), 125)
        self.assertEqual(ui.snap_font_percent(130), 125)
        self.assertEqual(ui.snap_font_percent(250), 250)
        self.assertEqual(ui.snap_font_percent(999), 250)
        self.assertEqual(ui.snap_font_percent("bad"), 100)
        for key, value in (("small", 90), ("standard", 100), ("large", 125), ("huge", 125)):
            self.assertEqual(ui.CursorAtlasApp._load_font_percent({"font_preset": key}), value)
        self.assertEqual(ui.CursorAtlasApp._load_font_percent({"font_percent": 200}), 200)
        self.assertEqual(ui.CursorAtlasApp._load_font_percent({"font_scale": 1.5}), 150)
        self.assertEqual(ui.CursorAtlasApp._load_font_percent({}), 100)

    def test_scale_applies_up_to_250_percent_and_clamps(self) -> None:
        try:
            ui.set_font_scale(2.5)
            self.assertEqual(ui.ui_font(12), (ui.FONT_UI, -30, "normal"))
            ui.set_font_scale(0.9)
            self.assertEqual(ui.ui_font(12), (ui.FONT_UI, -11, "normal"))
            ui.set_font_scale(9.0)
            self.assertEqual(ui._FONT_SCALE, 2.5)
            ui.set_font_scale(0.1)
            self.assertEqual(ui._FONT_SCALE, 0.9)
        finally:
            ui.set_font_scale(1.0)


class FontLayoutTest(unittest.TestCase):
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

    def _app(self) -> "ui.CursorAtlasApp":
        app = object.__new__(ui.CursorAtlasApp)
        app.width = 1264
        app.height = 1349
        app._nav = "all"
        app._sort = "recent"
        app.theme_name = "dark"
        app._font_percent = 250
        app._topbar_height = ui.CursorAtlasApp.TOPBAR_H
        return app

    def test_topbar_reflows_and_controls_do_not_overlap(self) -> None:
        try:
            ui.set_font_scale(2.5)
            app = self._app()
            layout = app._topbar_layout(None)
            self.assertGreater(layout["height"], ui.CursorAtlasApp.TOPBAR_H)
            controls = layout["controls"]
            sort_x, _, sort_w, _ = controls["sort"]
            theme_x, _, theme_w, _ = controls["theme"]
            win_x, _, _, _ = controls["window"]
            self.assertLessEqual(sort_x + sort_w, theme_x)
            self.assertLessEqual(theme_x + theme_w, win_x)
            sx, sy, sw, sh = layout["search"]
            self.assertGreaterEqual(sy, controls["window"][1] + controls["window"][3])
            self.assertGreaterEqual(sx, app.sidebar_w)
            last_x = max((fx + fw for _, _, fx, _, fw, _ in layout["chips"]), default=sx + sw)
            self.assertLessEqual(last_x, app.width - 18)
        finally:
            ui.set_font_scale(1.0)

    def test_sidebar_label_clears_icon_column(self) -> None:
        try:
            for percent in (90, 100, 150, 250):
                ui.set_font_scale(percent / 100.0)
                app = self._app()
                label_x = app._nav_label_x()
                self.assertGreaterEqual(label_x, 30 + ui.nav_icon_size() + 8)
                self.assertGreater(app.sidebar_w, label_x)
        finally:
            ui.set_font_scale(1.0)

    def test_sidebar_icons_share_size_and_align_with_labels(self) -> None:
        import tkinter as tk

        class _Report:
            cards: list = []
            notices: list = []

            def all_records(self) -> list:
                return []

        try:
            for percent in (90, 100, 150, 250):
                ui.set_font_scale(percent / 100.0)
                app = self._app()
                canvas = tk.Canvas(self.root, width=1400, height=900)
                app.root = self.root
                app.canvas = canvas
                app.theme = ui.THEMES["dark"]
                app._favorites = set()
                app._recent = []
                app._photos = []
                app._draw_sidebar(_Report())
                icon = ui.nav_icon_size()
                expected_cx = 30 + icon / 2
                widths: list[int] = []
                heights: list[int] = []
                for key in ui._NAV_ICONS:
                    icon_box = _glyph_bounds(canvas, f"nav_icon_{key}")
                    label_box = canvas.bbox(f"nav_label_{key}")
                    self.assertIsNotNone(label_box, key)
                    assert label_box is not None
                    width, height = icon_box[2] - icon_box[0], icon_box[3] - icon_box[1]
                    widths.append(width)
                    heights.append(height)
                    icon_cx = (icon_box[0] + icon_box[2]) / 2
                    icon_cy = (icon_box[1] + icon_box[3]) / 2
                    label_cy = (label_box[1] + label_box[3]) / 2
                    self.assertAlmostEqual(icon_cx, expected_cx, delta=1.0, msg=f"{key} @ {percent}%")
                    self.assertLessEqual(abs(icon_cy - label_cy), 1.5, f"{key} @ {percent}% 未与文字垂直居中")
                    self.assertGreaterEqual(label_box[0] - icon_box[2], 6, f"{key} @ {percent}% 图标与文字间距过小")
                tolerance = max(3, round(icon * 0.16))
                self.assertLessEqual(max(widths) - min(widths), tolerance, f"{percent}% 图标宽度不一致: {widths}")
                self.assertLessEqual(max(heights) - min(heights), tolerance, f"{percent}% 图标高度不一致: {heights}")
                canvas.destroy()
        finally:
            ui.set_font_scale(1.0)

    def test_nav_icon_glyphs_share_optical_bounds(self) -> None:
        import tkinter as tk

        try:
            for percent in (90, 100, 150, 250):
                ui.set_font_scale(percent / 100.0)
                icon = ui.nav_icon_size()
                canvas = tk.Canvas(self.root, width=400, height=400)
                cx = cy = 150.0
                extents: dict[str, tuple[float, float, float, float]] = {}
                for key in ui._NAV_ICONS:
                    canvas.delete("all")
                    ui.draw_nav_icon(canvas, key, cx, cy, icon, "#000", tags=("glyph",))
                    x0, y0, x1, y1 = _glyph_bounds(canvas, "glyph")
                    extents[key] = (x0, y0, x1, y1)
                    self.assertAlmostEqual((x0 + x1) / 2, cx, delta=0.6, msg=f"{key} @ {percent}% 水平未居中")
                    self.assertAlmostEqual((y0 + y1) / 2, cy, delta=0.6, msg=f"{key} @ {percent}% 垂直未居中")
                    self.assertLessEqual(max(x1 - x0, y1 - y0), icon * 0.92, f"{key} @ {percent}% 超出统一网格")
                widths = [x1 - x0 for x0, _y0, x1, _y1 in extents.values()]
                heights = [y1 - y0 for _x0, y0, _x1, y1 in extents.values()]
                # 实心图标视觉偏重，允许比描边图标略收约 8%，但不能出现明显大小差
                self.assertLessEqual(max(widths) - min(widths), icon * 0.10, f"{percent}% 图标宽度不一致: {widths}")
                self.assertLessEqual(max(heights) - min(heights), icon * 0.16, f"{percent}% 图标高度不一致: {heights}")
                for key, (x0, y0, x1, y1) in extents.items():
                    self.assertGreaterEqual(min(x1 - x0, y1 - y0), icon * 0.70, f"{key} @ {percent}% 图标偏小")
                canvas.destroy()
        finally:
            ui.set_font_scale(1.0)

    def test_theme_preference_round_trip_and_explicit_override(self) -> None:
        import json
        import tempfile
        from pathlib import Path

        def make_app(prefs: Path, *, explicit: bool) -> "ui.CursorAtlasApp":
            app = object.__new__(ui.CursorAtlasApp)
            app._prefs_path = prefs
            app._favorites = set()
            app._recent = []
            app._scene = "desktop"
            app._font_percent = 100
            app._developer_notice_ack = True
            app._update_notice_ack_version = ""
            app._extra_roots = []
            app._window_geometry = None
            app._detail_geometry = None
            app._theme_explicit = explicit
            app._saved_theme = None
            app.theme_name = "dark"
            app.theme = ui.THEMES["dark"]
            return app

        with tempfile.TemporaryDirectory() as tmp:
            prefs = Path(tmp) / "preferences.json"
            writer = make_app(prefs, explicit=False)
            writer._save_prefs()
            self.assertEqual(json.loads(prefs.read_text(encoding="utf-8"))["theme"], "dark")
            writer.theme_name = "light"
            writer.theme = ui.THEMES["light"]
            writer._save_prefs()
            self.assertEqual(json.loads(prefs.read_text(encoding="utf-8"))["theme"], "light")

            restored = make_app(prefs, explicit=False)
            restored._load_prefs()
            restored._adopt_saved_theme()
            self.assertEqual(restored.theme_name, "light")
            self.assertIs(restored.theme, ui.THEMES["light"])

            explicit = make_app(prefs, explicit=True)
            explicit._load_prefs()
            explicit._adopt_saved_theme()
            self.assertEqual(explicit.theme_name, "dark")

            # 缺少或损坏的 theme 字段时回退到默认夜间主题，不抛错
            prefs.write_text(json.dumps({"theme": "neon"}), encoding="utf-8")
            broken = make_app(prefs, explicit=False)
            broken._load_prefs()
            broken._adopt_saved_theme()
            self.assertEqual(broken.theme_name, "dark")

    def test_brand_logo_arrow_is_centered_in_box(self) -> None:
        import tkinter as tk

        class _Report:
            cards: list = []
            notices: list = []

            def all_records(self) -> list:
                return []

        try:
            for percent in (90, 100, 150, 250):
                ui.set_font_scale(percent / 100.0)
                app = self._app()
                canvas = tk.Canvas(self.root, width=1400, height=900)
                app.root = self.root
                app.canvas = canvas
                app.theme = ui.THEMES["dark"]
                app._favorites = set()
                app._recent = []
                app._photos = []
                app._draw_sidebar(_Report())
                box = canvas.bbox("brand_logo")
                arrow = canvas.bbox("brand_logo_arrow")
                self.assertIsNotNone(box)
                self.assertIsNotNone(arrow)
                assert box is not None and arrow is not None
                box_cx, box_cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
                arrow_cx, arrow_cy = (arrow[0] + arrow[2]) / 2, (arrow[1] + arrow[3]) / 2
                self.assertAlmostEqual(arrow_cx, box_cx, delta=1.5, msg=f"{percent}% 品牌箭头水平偏心")
                self.assertAlmostEqual(arrow_cy, box_cy, delta=1.5, msg=f"{percent}% 品牌箭头垂直偏心")
                side = box[3] - box[1]
                self.assertGreaterEqual(arrow[1] - box[1], side * 0.15)
                self.assertGreaterEqual(box[3] - arrow[3], side * 0.15)
                self.assertGreaterEqual(arrow[0] - box[0], side * 0.22)
                self.assertGreaterEqual(box[2] - arrow[2], side * 0.22)
                canvas.destroy()
        finally:
            ui.set_font_scale(1.0)

    def test_empty_drawer_placeholder_arrow_is_centered(self) -> None:
        import tkinter as tk

        try:
            for percent in (90, 100, 150, 250):
                ui.set_font_scale(percent / 100.0)
                app = self._app()
                app._nav = "all"
                canvas = tk.Canvas(self.root, width=1400, height=900)
                app.canvas = canvas
                app.theme = ui.THEMES["dark"]
                app._draw_empty_drawer(900, 80, 820)
                ring = canvas.bbox("empty_ring")
                arrow = canvas.bbox("empty_arrow")
                title = canvas.bbox("empty_title")
                self.assertIsNotNone(ring)
                self.assertIsNotNone(arrow)
                self.assertIsNotNone(title)
                assert ring is not None and arrow is not None and title is not None
                ring_cx, ring_cy = (ring[0] + ring[2]) / 2, (ring[1] + ring[3]) / 2
                arrow_cx, arrow_cy = (arrow[0] + arrow[2]) / 2, (arrow[1] + arrow[3]) / 2
                self.assertAlmostEqual(arrow_cx, ring_cx, delta=1.0, msg=f"{percent}% 箭头水平偏心")
                self.assertAlmostEqual(arrow_cy, ring_cy, delta=1.0, msg=f"{percent}% 箭头垂直偏心")
                self.assertGreaterEqual(arrow[0] - ring[0], 16)
                self.assertGreaterEqual(ring[2] - arrow[2], 16)
                self.assertGreaterEqual(arrow[1] - ring[1], 14)
                self.assertGreaterEqual(ring[3] - arrow[3], 14)
                self.assertGreaterEqual(title[1], ring[3], f"{percent}% 标题与占位图标重叠")
                canvas.destroy()
        finally:
            ui.set_font_scale(1.0)

    def test_drawer_and_topbar_scale_with_font(self) -> None:
        try:
            ui.set_font_scale(1.0)
            app = self._app()
            base_drawer, base_sidebar = app.drawer_w, app.sidebar_w
            ui.set_font_scale(2.5)
            self.assertGreater(app.drawer_w, base_drawer)
            self.assertGreaterEqual(app.sidebar_w, base_sidebar)
        finally:
            ui.set_font_scale(1.0)


class SearchHintAndWindowGeometryTest(unittest.TestCase):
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

    def _app(self, width: int = 1264) -> "ui.CursorAtlasApp":
        app = object.__new__(ui.CursorAtlasApp)
        app.width = width
        app.height = 1349
        app._nav = "all"
        app._sort = "recent"
        app.theme_name = "dark"
        app._font_percent = 250
        app._topbar_height = ui.CursorAtlasApp.TOPBAR_H
        return app

    @staticmethod
    def _entry_width(layout: dict) -> float:
        sx, _sy, sw, sh = layout["search"]
        icon = max(9.0, min(12.0, sh * 0.3, sw * 0.22))
        ix = sx + max(10.0, min(15.0, sh * 0.36))
        return max(32.0, sx + sw - (ix + icon + 10) - 12)

    def test_search_hint_is_not_clipped_at_any_font_scale(self) -> None:
        try:
            for width in (1264, 1600):
                for percent in (100, 150, 200, 250):
                    ui.set_font_scale(percent / 100.0)
                    app = self._app(width)
                    layout = app._topbar_layout(None)
                    entry_w = self._entry_width(layout)
                    font = layout["fonts"]["search"]
                    hint = app._fit_search_hint(entry_w, font)
                    self.assertEqual(hint, app.SEARCH_HINT, f"{percent}% @ {width}px")
                    self.assertLessEqual(ui.text_width(hint, font) + 4.0, entry_w)
        finally:
            ui.set_font_scale(1.0)

    def test_search_hint_degrades_when_entry_is_narrow(self) -> None:
        try:
            ui.set_font_scale(2.5)
            app = self._app()
            font = ui.ui_font(11)
            shortest = app._fit_search_hint(60.0, font)
            self.assertIn(shortest, ("搜索皮肤…", "搜索…"))
            shortened = app._fit_search_hint(ui.text_width("搜索皮肤…", font) + 6.0, font)
            self.assertEqual(shortened, "搜索皮肤…")
        finally:
            ui.set_font_scale(1.0)

    def test_parse_geometry_and_saved_validation(self) -> None:
        self.assertEqual(ui.parse_geometry("1264x1349+100+50"), (100, 50, 1264, 1349))
        self.assertEqual(ui.parse_geometry("900x700+-10+-20"), (-10, -20, 900, 700))
        self.assertEqual(ui.parse_geometry("900x700-10-20"), (-10, -20, 900, 700))
        self.assertIsNone(ui.parse_geometry("bad"))
        self.assertIsNone(ui.parse_geometry(""))
        saved = ui.CursorAtlasApp._parse_saved_geometry({"x": 10, "y": 20, "w": 1300, "h": 900, "zoomed": True})
        self.assertEqual(saved, {"x": 10, "y": 20, "w": 1300, "h": 900, "zoomed": True})
        self.assertIsNone(ui.CursorAtlasApp._parse_saved_geometry({"x": 10, "y": 20, "w": 10, "h": 900}))
        self.assertIsNone(ui.CursorAtlasApp._parse_saved_geometry("nope"))
        self.assertIsNone(ui.CursorAtlasApp._parse_saved_geometry({"x": "a", "y": 0, "w": 1200, "h": 800}))

    def test_clamp_window_rect_keeps_window_reachable(self) -> None:
        x, y, w, h = ui.clamp_window_rect(self.root, 99999, 99999, 800, 500, 1180, 700)
        self.assertEqual((w, h), (1180, 700))
        vx, vy, vw, vh = ui.virtual_screen(self.root)
        self.assertLessEqual(x, vx + vw - 160)
        self.assertLessEqual(y, vy + vh - 60)
        self.assertGreaterEqual(x, vx - w + 160)
        self.assertGreaterEqual(y, vy)
        x, y, w, h = ui.clamp_window_rect(self.root, -5000, -5000, 1400, 900, 1180, 700)
        self.assertGreaterEqual(y, vy)
        self.assertGreaterEqual(x, vx - w + 160)

    def test_window_geometry_round_trip_through_prefs(self) -> None:
        app = self._app()
        app._window_geometry = {"x": 120, "y": 60, "w": 1400, "h": 900, "zoomed": False}
        app._detail_geometry = {"x": 200, "y": 100, "w": 1000, "h": 720}
        payload: dict = {"window": dict(app._window_geometry), "detail_window": dict(app._detail_geometry)}
        self.assertEqual(ui.CursorAtlasApp._parse_saved_geometry(payload["window"]), app._window_geometry)
        self.assertEqual(ui.CursorAtlasApp._parse_saved_geometry(payload["detail_window"]), {**app._detail_geometry, "zoomed": False})


class LoadingScreenLayoutTest(unittest.TestCase):
    class _StubRoot:
        def __init__(self) -> None:
            self.jobs: dict[str, object] = {}
            self._next = 0

        def after(self, _ms: int, func: object) -> str:
            self._next += 1
            job = f"job{self._next}"
            self.jobs[job] = func
            return job

        def after_cancel(self, job: str) -> None:
            self.jobs.pop(job, None)

        def winfo_exists(self) -> bool:
            return True

    @classmethod
    def setUpClass(cls) -> None:
        import tkinter as tk

        try:
            cls.tk_root = tk.Tk()
            cls.tk_root.withdraw()
        except tk.TclError as exc:  # 无显示环境下跳过界面度量测试
            raise unittest.SkipTest(f"Tk 不可用：{exc}") from exc

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tk_root.destroy()

    def _app(self, width: int, height: int) -> "ui.CursorAtlasApp":
        import tkinter as tk
        import time as _time

        app = object.__new__(ui.CursorAtlasApp)
        app.root = self._StubRoot()
        app.canvas = tk.Canvas(self.tk_root, width=width, height=height)
        app.theme = ui.THEMES["dark"]
        app.width = width
        app.height = height
        app._loading_target = r"D:\Files\Downloads\Quark\鼠标指针皮肤（订阅）"
        app._loading_started = _time.monotonic() - 3.0
        app._loading_job = None
        app._loading_tick_index = 0
        app._loading_arc_id = None
        app._loading_dots = []
        app._loading_timer_id = None
        app._loading_timer_text = ""
        return app

    @staticmethod
    def _bbox(canvas: "tk.Canvas", tag: str) -> tuple[int, int, int, int]:
        box = canvas.bbox(tag)
        assert box is not None, f"missing tag {tag}"
        return box

    def test_loading_blocks_do_not_overlap_at_any_font_scale(self) -> None:
        try:
            for percent in (90, 100, 150, 200, 250):
                ui.set_font_scale(percent / 100.0)
                for width, height in ((1180, 700), (1600, 1000)):
                    app = self._app(width, height)
                    app._draw_loading()
                    c = app.canvas
                    logo = self._bbox(c, "loading_logo")
                    brand = self._bbox(c, "loading_brand")
                    self.assertLessEqual(logo[2], brand[0], f"{percent}% @ {width}x{height}: 标志与标题重叠")
                    order = ("loading_track", "loading_title", "loading_hint", "loading_target", "loading_dots", "loading_timer")
                    boxes = [self._bbox(c, tag) for tag in order]
                    for upper, lower in zip(boxes, boxes[1:]):
                        self.assertLessEqual(upper[3], lower[1], f"{percent}% @ {width}x{height}: 加载页元素重叠 {order}")
                    self.assertGreaterEqual(boxes[0][1], logo[3], f"{percent}% @ {width}x{height}: 加载动画压到品牌区")
                    for box in boxes:
                        self.assertGreaterEqual(box[0], 0)
                        self.assertLessEqual(box[2], width, f"{percent}% @ {width}x{height}: 内容超出窗口宽度")
                        self.assertLessEqual(box[3], height, f"{percent}% @ {width}x{height}: 内容超出窗口高度")
                    self.assertEqual(len(app._loading_dots), 3)
                    self.assertIsNotNone(app._loading_arc_id)
                    app._stop_loading_animation()
        finally:
            ui.set_font_scale(1.0)

    def test_loading_logo_arrow_is_centered_in_box(self) -> None:
        try:
            for percent in (90, 100, 150, 250):
                ui.set_font_scale(percent / 100.0)
                app = self._app(1180, 700)
                app._draw_loading()
                c = app.canvas
                box = self._bbox(c, "loading_logo")
                arrow = self._bbox(c, "loading_logo_arrow")
                box_cx, box_cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
                arrow_cx, arrow_cy = (arrow[0] + arrow[2]) / 2, (arrow[1] + arrow[3]) / 2
                self.assertAlmostEqual(arrow_cx, box_cx, delta=1.5, msg=f"{percent}% 加载页箭头水平偏心")
                self.assertAlmostEqual(arrow_cy, box_cy, delta=1.5, msg=f"{percent}% 加载页箭头垂直偏心")
                side = box[3] - box[1]
                self.assertGreaterEqual(arrow[1] - box[1], side * 0.15)
                self.assertGreaterEqual(box[3] - arrow[3], side * 0.15)
                self.assertGreaterEqual(arrow[0] - box[0], side * 0.22)
                self.assertGreaterEqual(box[2] - arrow[2], side * 0.22)
                app._stop_loading_animation()
        finally:
            ui.set_font_scale(1.0)

    def test_loading_animation_moves_and_updates_elapsed_time(self) -> None:
        import time as _time

        self.addCleanup(ui.set_font_scale, 1.0)
        ui.set_font_scale(2.5)
        app = self._app(1180, 700)
        app._draw_loading()
        c = app.canvas
        start_before = c.itemcget(app._loading_arc_id, "start")
        dots_before = [c.itemcget(item, "fill") for item in app._loading_dots]
        timer_before = c.itemcget(app._loading_timer_id, "text")
        app._loading_started = _time.monotonic() - 65.2
        app._loading_tick()
        start_after = c.itemcget(app._loading_arc_id, "start")
        dots_after = [c.itemcget(item, "fill") for item in app._loading_dots]
        timer_after = c.itemcget(app._loading_timer_id, "text")
        self.assertNotEqual(start_before, start_after)
        self.assertNotEqual(dots_before, dots_after)
        self.assertEqual(dots_after.count(ui.THEMES["dark"].accent), 1)
        self.assertIn("1 分 05 秒", timer_after)
        self.assertNotEqual(timer_before, timer_after)
        self.assertIsNotNone(app._loading_job)
        app._stop_loading_animation()
        self.assertIsNone(app._loading_job)


if __name__ == "__main__":
    unittest.main()

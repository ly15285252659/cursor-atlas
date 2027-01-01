"""Tkinter Canvas UI: responsive cards, themes, detail previews."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
import math
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Any

from PIL import Image, ImageDraw, ImageTk

from . import __version__
from .applier import (
    CURSOR_SIZE_MAX, CURSOR_SIZE_MIN, CURSOR_SIZE_STEP, ApplyResult, apply_scheme,
    current_cursor_size, default_backup_path, has_default_backup, restore_default_backup, undo_apply,
)
from .project_info import (
    DEVELOPER_BILI_URL, DEVELOPER_BILI_UID, DEVELOPER_NAME, DEVELOPER_STATEMENT,
    DEVELOPER_STATEMENT_SIGNATURE, DEVELOPER_STATEMENT_TITLE, SKIN_AUTHOR_BILI_UID,
    SKIN_AUTHOR_BILI_URL, SKIN_AUTHOR_NAME, repository_configured, repository_url,
)
from .lock_state import CursorLock, clear_lock, enforce_if_locked, read_lock, register_startup_guard, remove_startup_guard, save_lock, startup_guard_command, guard_command
from .updater import UpdateResult, api_endpoint, check_for_update, summarize_release_notes
from .self_update import UpdateInstallError, download_update, runtime_channel, stage_update
from .win_cursors import read_active_cursors
from .catalog import EDITION_LABELS, discover_roots, scan_catalog
from .deletion import DeleteError, DeletePlan, build_delete_plan, execute_delete_plan, format_size, remove_recent_history
from .ani import load_animation, parse_cursor
from .models import (
    ApplyError,
    CatalogReport,
    CursorFormatError,
    ROLE_GROUPS,
    ROLE_LABELS_ZH,
    ROLE_ORDER,
    SchemeRecord,
    SkinCard,
    SourceReadError,
)
from .scanner import _attach_cover
from .sources import read_variant_bytes
from .stage import render_scene
from .workspace import library_dir, scan_workspace, workspace_dir


@dataclass(frozen=True)
class Palette:
    name: str
    dark: bool
    bg: str
    panel: str
    panel_hover: str
    panel_soft: str
    border: str
    border_strong: str
    text: str
    dim: str
    faint: str
    accent: str
    accent_dark: str
    accent_text: str
    accent_line: str
    on_accent: str
    green: str
    green_dark: str
    purple: str
    purple_dark: str
    warning: str
    success: str
    tile: str
    tile_ink: str
    logo_ink: str
    float: str


THEMES: dict[str, Palette] = {
    "dark": Palette(
        "dark", True, "#10141c", "#1a2130", "#222c3f", "#0d121b", "#2b374a", "#41516b",
        "#eef3fa", "#a2afc2", "#74839a", "#70b7ff", "#1b3554", "#b5d9ff", "#355c8a", "#071827",
        "#63dfa9", "#123d33", "#c4a5ff", "#2c2444", "#ffd080", "#7dddb8", "#7d8490", "#151b24", "#0a1828", "#252f42",
    ),
    "light": Palette(
        "light", False, "#f1f4f9", "#ffffff", "#f6faff", "#e8eef6", "#dde5ef", "#b5c3d6",
        "#182338", "#53627a", "#7a899d", "#1f65d6", "#ddeBff", "#17509e", "#9dbce8", "#ffffff",
        "#0b7c59", "#d9f5ea", "#6340b8", "#ece4fb", "#9a5800", "#0b7a63", "#8b94a3", "#141b26", "#ffffff", "#ffffff",
    ),
}

FONT_UI = "Microsoft YaHei UI"
FONT_LATIN = "Segoe UI"
FONT_MONO = "Consolas"
CARD_H = 282
CARD_GAP = 24
MIN_CARD_W = 470
MAX_CONTENT_W = 2240
FONT_PERCENT_MIN = 90
FONT_PERCENT_MAX = 250
FONT_PERCENT_STEP = 25
# 90% 之后从 100% 起步，其余按 25% 步进，最高 250%。
FONT_PERCENT_OPTIONS: tuple[int, ...] = (90, 100, 125, 150, 175, 200, 225, 250)
_LEGACY_FONT_PRESETS: dict[str, int] = {
    "small": 90,
    "standard": 100,
    "large": 115,
    "huge": 130,
}
_FONT_SCALE = 1.0
_NAV_ICONS: tuple[str, ...] = ("all", "recent", "authors", "favorites", "import", "settings")
# 加载页副标题：空间不足时逐级换成更短的文案，避免被窗口裁掉。
LOADING_HINTS: tuple[str, ...] = (
    "识别当前方案  ·  解析 ZIP 声明  ·  提取默认首帧  ·  归并大中小档位",
    "识别方案  ·  解析压缩包  ·  提取首帧  ·  归并档位",
    "正在识别方案与预览",
)
# 品牌图标与空详情占位共用的光标箭头：经典竖直左缘轮廓，按包围盒居中。
# 坐标以箭头自身高度为 1 归一化（x 约为 ±0.312，y 为 ±0.5）。
CURSOR_ARROW_GLYPH: tuple[tuple[float, float], ...] = (
    (-0.3117, -0.5000), (-0.3117, 0.3543), (-0.0852, 0.1525), (0.0807, 0.5000),
    (0.2108, 0.4439), (0.0493, 0.1054), (0.3114, 0.1054),
)


def snap_font_percent(value: float) -> int:
    """把任意百分比归一到下拉框可选档位（90%–250%）。"""
    try:
        pct = float(value)
    except (TypeError, ValueError):
        return 100
    if pct != pct:  # NaN
        return 100
    pct = max(float(FONT_PERCENT_MIN), min(float(FONT_PERCENT_MAX), pct))
    return min(FONT_PERCENT_OPTIONS, key=lambda option: (abs(option - pct), option))


def set_font_scale(scale: float) -> None:
    global _FONT_SCALE
    _FONT_SCALE = max(FONT_PERCENT_MIN / 100.0, min(FONT_PERCENT_MAX / 100.0, float(scale)))
    _FONT_CACHE.clear()


def ui_font(size: int, weight: str = "normal", family: str = FONT_UI) -> tuple[str, int, str]:
    return (family, -max(7, int(round(size * _FONT_SCALE))), weight)


_FONT_CACHE: dict[tuple[str, int, str], tkfont.Font] = {}


def font_metrics(font: tuple[str, int, str]) -> tkfont.Font:
    if font not in _FONT_CACHE:
        _FONT_CACHE[font] = tkfont.Font(family=font[0], size=font[1], weight=font[2])
    return _FONT_CACHE[font]


def text_width(text: str, font: tuple[str, int, str]) -> int:
    return font_metrics(font).measure(text)


def clip_text(text: str, font: tuple[str, int, str], max_width: int, middle: bool = False) -> str:
    if max_width <= 0:
        return ""
    if text_width(text, font) <= max_width:
        return text
    if middle:
        keep = max(4, len(text) // 2)
        left, right = text[:keep], text[-keep:]
        while left and right and text_width(left + "…" + right, font) > max_width:
            if len(left) >= len(right):
                left = left[:-1]
            else:
                right = right[1:]
        return left + "…" + right
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if text_width(text[:mid] + "…", font) <= max_width:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo].rstrip() + "…"


def rounded(canvas: tk.Canvas, x1: float, y1: float, x2: float, y2: float, radius: float, **kwargs: Any) -> int:
    r = max(0.0, min(radius, (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    pts = [
        x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
        x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
        x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
    ]
    return canvas.create_polygon(pts, smooth=True, splinesteps=24, **kwargs)


def pill(
    canvas: tk.Canvas, x: float, y: float, text: str, font: tuple[str, int, str], fg: str, bg: str,
    *, pad_x: int = 12, pad_y: int = 6, tags: tuple[str, ...] = (),
) -> tuple[float, float]:
    width = text_width(text, font) + pad_x * 2
    height = font_metrics(font).metrics("linespace") + pad_y * 2
    rounded(canvas, x, y, x + width, y + height, height / 2.0, fill=bg, outline="", tags=tags)
    canvas.create_text(x + width / 2.0, y + height / 2.0, text=text, font=font, fill=fg, anchor="center", tags=tags)
    return width, height


def nav_icon_size() -> float:
    """侧栏导航图标的逻辑边长，随字号档位等比缩放。"""
    return max(16.0, 18.0 * _FONT_SCALE)


def draw_nav_icon(
    canvas: tk.Canvas, key: str, cx: float, cy: float, size: float, color: str,
    *, tags: tuple[str, ...] = (),
) -> None:
    """在 (cx, cy) 居中绘制侧栏矢量图标，统一 18 单位网格、外接框与描边粗细。

    描边类图标（时钟/圆环/加号/齿轮）外缘统一为 ±7.8 单位；实心类图标
    （四宫格/星标）视觉更重，外缘略收至 ±7.1 单位，使六个图标看起来等大。
    """
    k = size / 18.0
    stroke_px = max(1.6, size * 0.105)
    sw = stroke_px / k
    outer = 7.8
    edge = outer - sw / 2.0
    fill_out = 7.1

    def X(u: float) -> float:
        return cx + u * k

    def Y(v: float) -> float:
        return cy + v * k

    def dot(r: float) -> None:
        canvas.create_oval(X(-r), Y(-r), X(r), Y(r), fill=color, outline="", tags=tags)

    def ring(r: float, width_px: float | None = None) -> None:
        canvas.create_oval(
            X(-r), Y(-r), X(r), Y(r), fill="", outline=color,
            width=width_px or stroke_px, tags=tags,
        )

    if key == "all":
        gap = 2.2
        cell = fill_out - gap / 2.0
        for top in (-fill_out, gap / 2.0):
            for left in (-fill_out, gap / 2.0):
                rounded(
                    canvas, X(left), Y(top), X(left + cell), Y(top + cell), 1.4 * k,
                    fill=color, outline="", tags=tags,
                )
    elif key == "recent":
        ring(edge)
        canvas.create_line(
            X(0), Y(-4.3), X(0), Y(0.4), X(3.8), Y(2.4), fill=color, width=stroke_px,
            capstyle=tk.ROUND, joinstyle=tk.ROUND, tags=tags,
        )
    elif key == "authors":
        ring(edge)
        dot(2.8)
    elif key == "favorites":
        radius = fill_out / math.sin(math.pi * 2 / 5)
        points: list[float] = []
        for index in range(10):
            angle = -math.pi / 2 + index * math.pi / 5
            r = radius if index % 2 == 0 else radius * 0.46
            points.extend((X(math.cos(angle) * r), Y(math.sin(angle) * r + 0.71)))
        canvas.create_polygon(points, fill=color, outline="", tags=tags)
    elif key == "import":
        canvas.create_line(X(-edge), Y(0), X(edge), Y(0), fill=color, width=stroke_px, capstyle=tk.ROUND, tags=tags)
        canvas.create_line(X(0), Y(-edge), X(0), Y(edge), fill=color, width=stroke_px, capstyle=tk.ROUND, tags=tags)
    else:  # settings
        body = 4.4
        ring(body)
        ring(1.8, max(1.4, sw * 0.92) * k)
        tooth_w = max(1.5, sw * 1.02) * k
        for index in range(8):
            angle = index * math.pi / 4
            canvas.create_line(
                X(math.cos(angle) * body), Y(math.sin(angle) * body),
                X(math.cos(angle) * edge), Y(math.sin(angle) * edge),
                fill=color, width=tooth_w, capstyle=tk.ROUND, tags=tags,
            )


def draw_cursor_mark(
    canvas: tk.Canvas, cx: float, cy: float, box: float, fill: str,
    *, height_ratio: float = 0.58, tags: tuple[str, ...] = (),
) -> int:
    """把居中指针箭头画进边长为 box 的容器中心，箭头高度为 box * height_ratio。"""
    arrow_h = box * height_ratio
    points = [coord for ux, uy in CURSOR_ARROW_GLYPH for coord in (cx + ux * arrow_h, cy + uy * arrow_h)]
    return canvas.create_polygon(points, fill=fill, outline="", tags=tags)


# 作者多档位方案的 A–E 档含义（A 指针最小 / 角色最大，E 指针最大 / 角色最小）。
TIER_HINTS: dict[str, str] = {"A": "迷你", "B": "小", "C": "标准", "D": "加大", "E": "特大"}
_EDITION_ORDER_UI: tuple[str, ...] = ("animated", "static", "pointer_only", "unknown", "")


def edition_label(edition: str) -> str:
    return EDITION_LABELS.get(edition, edition or "作者方案")


def pick_card_member(
    card: SkinCard, current: SchemeRecord | None, *, edition: str | None = None, ratio: str | None = None,
) -> SchemeRecord | None:
    """在同一张卡片的多版本/多档位成员中，挑选与当前方案最接近的目标成员。"""
    members = list(card.members) or [card.primary]
    if not members:
        return None
    cur_edition = current.edition if current is not None else ""
    cur_ratio = current.ratio if current is not None else ""
    if edition is not None and ratio is None:
        pool = [m for m in members if m.edition == edition]
        if not pool:
            return None
        same = [m for m in pool if m.ratio == cur_ratio]
        return same[0] if same else pool[0]
    if ratio is not None and edition is None:
        pool = [m for m in members if m.ratio == ratio]
        if not pool:
            return None
        same = [m for m in pool if m.edition == cur_edition]
        return same[0] if same else pool[0]
    want_edition = edition if edition is not None else cur_edition
    want_ratio = ratio if ratio is not None else cur_ratio
    exact = [m for m in members if m.edition == want_edition and m.ratio == want_ratio]
    if exact:
        return exact[0]
    same_edition = [m for m in members if m.edition == want_edition]
    if same_edition:
        same_ratio = [m for m in same_edition if m.ratio == want_ratio]
        return same_ratio[0] if same_ratio else same_edition[0]
    same_ratio = [m for m in members if m.ratio == want_ratio]
    return same_ratio[0] if same_ratio else members[0]


def draw_member_selector(
    canvas: tk.Canvas, palette: Palette, card: SkinCard, current: SchemeRecord,
    x: float, y: float, w: float, on_choose: Any,
    *, prefix: str = "member", heading: str = "", tags: tuple[str, ...] = (),
    on_hover: Any = None, on_leave: Any = None,
) -> float:
    """绘制「版本 / 档位」切换标签，返回绘制后的底部 y；没有可切换项时原样返回 y。"""
    members = list(card.members)
    if len(members) < 2:
        return y
    editions = [key for key in _EDITION_ORDER_UI if any(m.edition == key for m in members)]
    ratios = [letter for letter in "ABCDE" if any(m.ratio == letter for m in members)]
    show_editions = len(editions) >= 2
    show_ratios = len(ratios) >= 2
    if not show_editions and not show_ratios:
        return y
    c, p = canvas, palette
    head_font = ui_font(11, "bold")
    group_font = ui_font(10)
    chip_font = ui_font(10, "bold")
    chip_ls = font_metrics(chip_font).metrics("linespace")
    chip_h = max(28.0, chip_ls + 12.0)
    head_ls = font_metrics(head_font).metrics("linespace")
    group_w = max(text_width("版本", group_font), text_width("档位", group_font)) + 10.0
    right = x + w
    if heading:
        c.create_text(
            x, y, text=clip_text(heading, head_font, max(20, int(w))),
            font=head_font, fill=p.dim, anchor="nw", tags=tags + ("member_heading",),
        )
        y += head_ls + 8.0
    rows: list[tuple[str, list[tuple[str, SchemeRecord, bool, str]]]] = []
    if show_editions:
        chips: list[tuple[str, SchemeRecord, bool, str]] = []
        for key in editions:
            target = pick_card_member(card, current, edition=key)
            if target is None:
                continue
            chips.append((edition_label(key), target, current.edition == key, f"{prefix}_edition_{target.uid}"))
        if chips:
            rows.append(("版本", chips))
    if show_ratios:
        chips = []
        for letter in ratios:
            target = pick_card_member(card, current, ratio=letter)
            if target is None:
                continue
            hint = TIER_HINTS.get(letter, "")
            label = f"{letter} 档" + (f" · {hint}" if hint else "")
            chips.append((label, target, current.ratio == letter, f"{prefix}_ratio_{target.uid}"))
        if chips:
            rows.append(("档位", chips))
    if not rows:
        return y
    for group, chips in rows:
        chip_y = y
        chip_x = x + group_w
        c.create_text(
            x, chip_y + chip_h / 2, text=group, font=group_font,
            fill=p.faint, anchor="w", tags=tags + ("member_group",),
        )
        first_on_row = True
        for label, target, selected, tag in chips:
            cw = max(chip_h * 1.6, text_width(label, chip_font) + 22.0)
            if chip_x + cw > right + 0.5 and not first_on_row:
                chip_x = x + group_w
                chip_y += chip_h + 6.0
                first_on_row = True
            if chip_x + cw > right + 0.5:
                cw = max(24.0, right - chip_x)
            fill = p.accent if selected else p.panel
            outline = p.accent if selected else p.border
            fg = p.on_accent if selected else p.dim
            shape_tags = tags + (tag, "member_chip")
            shape = rounded(
                c, chip_x, chip_y, chip_x + cw, chip_y + chip_h, chip_h / 2,
                fill=fill, outline=outline, width=1, tags=shape_tags,
            )
            c.create_text(
                chip_x + cw / 2, chip_y + chip_h / 2,
                text=clip_text(label, chip_font, max(8, int(cw - 14))),
                font=chip_font, fill=fg, anchor="center",
                tags=shape_tags + (("member_selected",) if selected else ()),
            )
            if not selected:
                c.tag_bind(tag, "<Button-1>", lambda _e, cu=card.uid, ru=target.uid: on_choose(cu, ru))

            def chip_enter(event: Any, shape_id: int = shape, selected_flag: bool = selected, base_outline: str = outline, member: SchemeRecord = target) -> None:
                if not selected_flag:
                    c.itemconfigure(shape_id, outline=p.accent_line)
                    c.configure(cursor="hand2")
                if on_hover is not None:
                    on_hover(member, event)

            def chip_leave(_event: Any, shape_id: int = shape, selected_flag: bool = selected, base_outline: str = outline) -> None:
                if not selected_flag:
                    c.itemconfigure(shape_id, outline=base_outline)
                    c.configure(cursor="")
                if on_leave is not None:
                    on_leave()

            c.tag_bind(tag, "<Enter>", chip_enter)
            c.tag_bind(tag, "<Leave>", chip_leave)
            chip_x += cw + 7.0
            first_on_row = False
        y = chip_y + chip_h + 6.0
    return y - 6.0


def wrap_text_lines(text: str, font: tuple[str, int, str], max_width: int) -> list[str]:
    """按像素宽度逐字折行，兼容中文与长路径。"""
    if max_width <= 0 or not text:
        return [text]
    if text_width(text, font) <= max_width:
        return [text]
    lines: list[str] = []
    current = ""
    for chunk in text.splitlines() or [text]:
        current = ""
        for char in chunk:
            if current and text_width(current + char, font) > max_width:
                lines.append(current)
                current = char
            else:
                current += char
        if current:
            lines.append(current)
    return lines or [text]


def member_info_text(record: SchemeRecord) -> tuple[str, list[str]]:
    """悬浮介绍：返回标题与「版本 / 档位 / 方案 / 尺寸 / 帧数 / 角色 / 状态」全部信息。"""
    title_parts: list[str] = []
    if record.ratio:
        hint = TIER_HINTS.get(record.ratio, "")
        title_parts.append(f"{record.ratio} 档" + (f" · {hint}" if hint else ""))
    if record.edition:
        title_parts.append(edition_label(record.edition))
    title = "  ·  ".join(title_parts) or record.scheme_name
    lines: list[str] = [f"方案：{record.scheme_name}"]
    if record.edition:
        lines.append(f"版本：{edition_label(record.edition)}")
    if record.ratio:
        hint = TIER_HINTS.get(record.ratio, "")
        lines.append(f"档位：{record.ratio} 档" + (f"（{hint}）" if hint else ""))
    if record.variant_label:
        lines.append(f"来源包：{record.variant_label}")
    cover = record.cover
    if cover is not None:
        sizes = cover.embedded_sizes
        if sizes:
            rng = f"{sizes[0]}–{sizes[-1]} px" if len(sizes) > 1 else f"{sizes[-1]} px"
        elif cover.embedded_width:
            rng = f"{cover.embedded_width} px"
        else:
            rng = "未知"
        lines.append(f"内嵌尺寸：{rng}")
        lines.append("帧数：" + (f"{cover.frame_count} 帧 · 动态" if cover.animated else "单帧 · 静态"))
    else:
        lines.append("预览：暂不可用")
    missing = len(record.primary.missing_roles)
    detail = f"{record.primary.roles_found}/{len(ROLE_ORDER)} 个角色"
    if missing:
        detail += f"（缺少 {missing} 个）"
    lines.append(f"角色：{detail}")
    source = record.primary.source.describe()
    if source:
        lines.append(f"来源：{source}")
    lines.append("状态：" + ("当前正在使用" if record.is_active else "点击切换到该方案"))
    return title, lines


class MemberTooltip:
    """版本 / 档位悬浮介绍浮窗（无边框 Toplevel，跟随鼠标但不抢焦点）。"""

    def __init__(self, parent: tk.Misc) -> None:
        self.parent = parent
        self.window: tk.Toplevel | None = None
        self.canvas: tk.Canvas | None = None
        self._hide_job: str | None = None

    def _ensure_window(self) -> tuple[tk.Toplevel, tk.Canvas] | None:
        try:
            if self.window is not None and self.window.winfo_exists():
                assert self.canvas is not None
                return self.window, self.canvas
        except (tk.TclError, AssertionError):
            self.window = None
            self.canvas = None
        try:
            window = tk.Toplevel(self.parent)
            window.withdraw()
            window.overrideredirect(True)
            window.attributes("-topmost", True)
            canvas = tk.Canvas(window, highlightthickness=0, bd=0)
            canvas.pack(fill="both", expand=True)
            self.window = window
            self.canvas = canvas
            return window, canvas
        except tk.TclError:
            self.window = None
            self.canvas = None
            return None

    def _cancel_hide_job(self) -> None:
        if self._hide_job is not None:
            try:
                self.parent.after_cancel(self._hide_job)
            except (tk.TclError, ValueError):
                pass
            self._hide_job = None

    def hide(self) -> None:
        self._cancel_hide_job()
        if self.window is not None:
            try:
                self.window.withdraw()
            except tk.TclError:
                pass

    def schedule_hide(self, delay: int = 70) -> None:
        """鼠标在标签与文字之间移动时延迟收起，避免闪烁。"""
        if self.window is None:
            return
        self._cancel_hide_job()
        try:
            self._hide_job = self.parent.after(delay, self.hide)
        except tk.TclError:
            self._hide_job = None

    def show(self, record: SchemeRecord, x_root: int, y_root: int, palette: Palette) -> None:
        ensured = self._ensure_window()
        if ensured is None:
            return
        self._cancel_hide_job()
        window, canvas = ensured
        title, lines = member_info_text(record)
        title_font = ui_font(11, "bold")
        body_font = ui_font(10)
        pad = 14
        max_text_w = max(220, int(round(400 * max(1.0, _FONT_SCALE))))
        title_lines = wrap_text_lines(title, title_font, max_text_w)
        body_lines: list[str] = []
        for line in lines:
            body_lines.extend(wrap_text_lines(line, body_font, max_text_w))
        title_ls = font_metrics(title_font).metrics("linespace")
        body_ls = font_metrics(body_font).metrics("linespace")
        line_gap = 5
        gap = 8
        content_w = max(
            [text_width(item, title_font) for item in title_lines]
            + [text_width(item, body_font) for item in body_lines]
            + [170]
        )
        width = min(max_text_w, content_w) + pad * 2
        height = pad * 2 + len(title_lines) * title_ls + gap + len(body_lines) * (body_ls + line_gap) - line_gap
        try:
            canvas.configure(width=width, height=height, bg=palette.bg)
            canvas.delete("all")
            rounded(canvas, 1, 1, width - 1, height - 1, 12, fill=palette.float, outline=palette.border_strong, width=1)
            y = float(pad)
            for item in title_lines:
                canvas.create_text(pad, y, text=item, font=title_font, fill=palette.accent_text, anchor="nw")
                y += title_ls
            y += gap
            for item in body_lines:
                canvas.create_text(pad, y, text=item, font=body_font, fill=palette.text, anchor="nw")
                y += body_ls + line_gap
            sx, sy, sw, sh = virtual_screen(self.parent)
            x = int(x_root) + 16
            y_pos = int(y_root) + 20
            if x + width > sx + sw - 8:
                x = int(x_root) - int(width) - 14
            if y_pos + height > sy + sh - 8:
                y_pos = int(y_root) - int(height) - 14
            x = max(int(sx) + 4, x)
            y_pos = max(int(sy) + 4, y_pos)
            window.geometry(f"{int(width)}x{int(height)}+{x}+{y_pos}")
            window.deiconify()
            window.lift()
        except tk.TclError:
            self.hide()


def hex_rgb(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)


def danger_colors(palette: Palette) -> tuple[str, str, str]:
    """Return foreground, soft background and outline for destructive controls."""

    if palette.dark:
        return "#ff7b89", "#3a1822", "#ff93a0"
    return "#b4233a", "#fdecef", "#d14960"


def make_tile_photo(image: Image.Image, size: int, palette: Palette, *, radius: int = 22, padding: int = 8) -> ImageTk.PhotoImage:
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size - 1, size - 1), radius=radius, fill=255)
    tile = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    tile.paste(Image.new("RGBA", (size, size), hex_rgb(palette.tile) + (255,)), (0, 0), mask)
    inner = image.convert("RGBA").copy()
    inner.thumbnail((size - padding * 2, size - padding * 2), Image.Resampling.LANCZOS)
    tile.alpha_composite(inner, ((size - inner.width) // 2, (size - inner.height) // 2))
    return ImageTk.PhotoImage(tile)


def make_panel_photo(image: Image.Image, width: int, height: int, palette: Palette, radius: int = 16, padding: int = 10) -> ImageTk.PhotoImage:
    mask = Image.new("L", (width, height), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, width - 1, height - 1), radius=radius, fill=255)
    panel = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    top = hex_rgb(palette.tile)
    bottom = tuple(max(0, c - 12) for c in top)
    base = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(base)
    for y in range(height):
        color = tuple(int(top[i] * (1 - y / max(height - 1, 1)) + bottom[i] * y / max(height - 1, 1)) for i in range(3))
        draw.line((0, y, width, y), fill=color + (255,))
    panel.paste(base, (0, 0), mask)
    inner = image.convert("RGBA").copy()
    inner.thumbnail((width - padding * 2, height - padding * 2), Image.Resampling.LANCZOS)
    panel.alpha_composite(inner, ((width - inner.width) // 2, (height - inner.height) // 2))
    return ImageTk.PhotoImage(panel)


def apply_titlebar(window: tk.Misc, dark: bool) -> None:
    if sys.platform != "win32":
        return
    try:
        window.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(window.winfo_id())
        value = ctypes.c_int(1 if dark else 0)
        for attribute in (20, 19):
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value)
            ) == 0:
                break
    except Exception:
        pass


class _Rect(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


def work_area(root: tk.Misc) -> tuple[int, int, int, int]:
    if sys.platform == "win32":
        try:
            rect = _Rect()
            if ctypes.windll.user32.SystemParametersInfoW(48, 0, ctypes.byref(rect), 0):
                return rect.left, rect.top, rect.right, rect.bottom
        except Exception:
            pass
    return 0, 0, root.winfo_screenwidth(), root.winfo_screenheight()


def virtual_screen(root: tk.Misc) -> tuple[int, int, int, int]:
    """返回整个虚拟桌面的 (x, y, 宽, 高)，用于多显示器下的位置校验。"""
    if sys.platform == "win32":
        try:
            user32 = ctypes.windll.user32
            left, top = user32.GetSystemMetrics(76), user32.GetSystemMetrics(77)
            width, height = user32.GetSystemMetrics(78), user32.GetSystemMetrics(79)
            if width > 0 and height > 0:
                return left, top, width, height
        except Exception:
            pass
    return 0, 0, root.winfo_screenwidth(), root.winfo_screenheight()


def parse_geometry(text: str) -> tuple[int, int, int, int] | None:
    """解析 Tk 的 "WxH+X+Y"（兼容 "+-10+-20" 与 "-10-20" 负偏移），返回 (x, y, w, h)。"""
    s = str(text).strip()
    x_split = s.find("x")
    if x_split <= 0:
        return None
    w_part, rest = s[:x_split], s[x_split + 1:]
    y_split = next((i for i, ch in enumerate(rest) if ch in "+-"), -1)
    if y_split <= 0:
        return None
    h_part, pos = rest[:y_split], rest[y_split:]
    body = pos[1:]
    sign_x = pos[0]
    if body[:1] in ("+", "-"):
        sign_x, body = body[0], body[1:]
    sep = next((i for i, ch in enumerate(body) if ch in "+-"), -1)
    if sep <= 0:
        return None
    try:
        width, height = int(w_part), int(h_part)
        x = int(sign_x + body[:sep])
        tail = body[sep:]
        y = int(tail[1:]) if tail[0] == "+" else int(tail)
    except ValueError:
        return None
    return x, y, width, height


def clamp_window_rect(root: tk.Misc, x: int, y: int, w: int, h: int, min_w: int, min_h: int) -> tuple[int, int, int, int]:
    """把记忆中的窗口矩形收拢到当前可见桌面内，避免显示器变化后窗口丢失。"""
    vx, vy, vw, vh = virtual_screen(root)
    w = int(max(min_w, min(int(w), max(min_w, vw))))
    h = int(max(min_h, min(int(h), max(min_h, vh))))
    # 保证标题栏至少有 160px 宽、60px 高可见
    x = int(max(vx - w + 160, min(vx + vw - 160, int(x))))
    y = int(max(vy, min(vy + vh - 60, int(y))))
    return x, y, w, h


def apply_window_mode(root: tk.Tk, mode: str) -> None:
    left, top, right, bottom = work_area(root)
    full_w, full_h = right - left, bottom - top
    width = full_w // 2 if mode == "half" else full_w
    if sys.platform == "win32":
        try:
            root.update_idletasks()
            root.state("normal")
            hwnd = int(root.frame(), 16)
            user32 = ctypes.windll.user32
            user32.SetWindowPos.argtypes = [
                ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                ctypes.c_int, ctypes.c_int, ctypes.c_uint,
            ]
            user32.SetWindowPos(hwnd, None, left, top, width, full_h, 0x0004 | 0x0010)
            root.update_idletasks()
            if abs(root.winfo_width() - (width if mode == "half" else full_w)) < 260:
                return
        except Exception:
            pass
    root.geometry(f"{max(900, width - 16)}x{max(640, full_h - 52)}+{left}+{top}")


class PopupMenu:
    def __init__(self, app: "CursorAtlasApp"):
        self.app = app
        self.theme = app.theme
        self.top = tk.Toplevel(app.root)
        self.top.overrideredirect(True)
        self.top.configure(bg=self.theme.panel)
        try:
            self.top.attributes("-topmost", True)
        except tk.TclError:
            pass
        self.items = app.menu_items()
        row_font = ui_font(11, "bold")
        self.row_h = max(36, font_metrics(row_font).metrics("linespace") + 18)
        self.sep_h = max(9, int(round(6 * _FONT_SCALE)))
        self.pad = 8
        label_w = max((text_width(row[1], row_font) for row in self.items if row[0] != "sep"), default=0)
        shortcut_w = max((text_width(row[2], ui_font(10)) for row in self.items if row[0] != "sep" and row[2]), default=0)
        self.width = int(min(max(258, 58 + label_w + shortcut_w + 26), app.root.winfo_screenwidth() - 16))
        height = self.pad * 2 + sum(self.sep_h if row[0] == "sep" else self.row_h for row in self.items)
        self.height = height
        right = app.root.winfo_rootx() + app.width - app.margin_right
        top_y = app.root.winfo_rooty() + max(40, app.topbar_h - 10)
        x = max(4, right - self.width)
        y = min(top_y, max(4, app.root.winfo_screenheight() - height - 8))
        self.top.geometry(f"{self.width}x{height}+{x}+{y}")
        self.canvas = tk.Canvas(self.top, width=self.width, height=height, bg=self.theme.panel, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self._draw()
        self.top.bind("<Escape>", lambda _e: self.close())
        self.top.bind("<Button-1>", lambda _e: self.close())
        self.canvas.bind("<Button-1>", lambda _e: self.close(), add="+")
        self.top.protocol("WM_DELETE_WINDOW", self.close)
        try:
            self.top.grab_set()
            self.top.focus_force()
        except tk.TclError:
            pass

    def close(self) -> None:
        if getattr(self, "_closed", False):
            return
        self._closed = True
        try:
            self.top.grab_release()
        except tk.TclError:
            pass
        try:
            self.top.destroy()
        except tk.TclError:
            pass
        if self.app._popup is self:
            self.app._popup = None

    def _draw(self) -> None:
        p, c = self.theme, self.canvas
        w, h, pad = self.width, self.height, self.pad
        rounded(c, 0, 0, w - 1, h - 1, 14, fill=p.panel, outline=p.border_strong, width=1)
        y = pad
        for index, item in enumerate(self.items):
            if item[0] == "sep":
                c.create_line(16, y + 4, w - 16, y + 4, fill=p.border, width=1)
                y += self.sep_h
                continue
            _, label, shortcut, callback, checked = item
            tag = f"menu_row_{index}"
            shape = rounded(c, 6, y + 1, w - 6, y + self.row_h - 2, 8, fill=p.panel, outline="", tags=(tag,))
            row_font = ui_font(11, "bold" if checked else "normal")
            if checked:
                c.create_text(24, y + self.row_h / 2, text="●", font=ui_font(9, "bold"), fill=p.accent, tags=(tag,))
            c.create_text(42 if checked else 24, y + self.row_h / 2, text=label, font=row_font, fill=p.accent if checked else p.text, anchor="w", tags=(tag,))
            if shortcut:
                c.create_text(w - 22, y + self.row_h / 2, text=shortcut, font=ui_font(10), fill=p.faint, anchor="e", tags=(tag,))
            c.tag_bind(tag, "<Enter>", lambda _e, s=shape: (c.itemconfigure(s, fill=p.accent_dark), c.configure(cursor="hand2")))
            c.tag_bind(tag, "<Leave>", lambda _e, s=shape, on=checked: c.itemconfigure(s, fill=p.accent_dark if on else p.panel))
            c.tag_bind(tag, "<Button-1>", lambda _e, fn=callback: self._invoke(fn))
            y += self.row_h

    def _invoke(self, callback: Any) -> None:
        self.close()
        self.app.root.after_idle(callback)


class ActionMenu:
    """Small anchored popup for contextual actions (including red/danger rows)."""

    def __init__(self, app: "CursorAtlasApp", items: list[tuple[Any, ...]], x: int, y: int, width: int = 320):
        self.app = app
        self.theme = app.theme
        self.items = items
        self._closed = False
        self._outside_job: str | None = None
        self._delete_rects: list[tuple[int, int, int, int]] = []
        self._buttons_down = (False, False, False)
        self.row_font = ui_font(11)
        self.row_bold = ui_font(11, "bold")
        self.head_font = ui_font(11, "bold")
        self.head_sub_font = ui_font(9)
        row_ls = font_metrics(self.row_bold).metrics("linespace")
        head_ls = font_metrics(self.head_font).metrics("linespace")
        sub_ls = font_metrics(self.head_sub_font).metrics("linespace")
        self.pad = 8
        self.row_h = max(40, row_ls + 18)
        self.header_h = max(57, head_ls + sub_ls + 24)
        self.sep_h = max(9, int(round(6 * _FONT_SCALE)))
        screen_w, screen_h = app.root.winfo_screenwidth(), app.root.winfo_screenheight()
        label_w = max(
            (text_width(str(item[1]), self.row_bold if (len(item) > 3 and item[3]) else self.row_font) for item in items if item[0] not in ("sep", "header")),
            default=0,
        )
        head_w = max(
            (max(text_width(str(item[1]), self.head_font), text_width(str(item[2]), self.head_sub_font)) for item in items if item[0] == "header"),
            default=0,
        )
        self.width = int(min(max(width, 60 + max(label_w, head_w)), max(220, screen_w - 12)))
        height = self.pad * 2
        for item in items:
            if item[0] == "sep":
                height += self.sep_h
            elif item[0] == "header":
                height += self.header_h
            else:
                height += self.row_h
        self.height = height
        px = max(6, min(int(x), max(6, screen_w - self.width - 6)))
        py = max(6, min(int(y), max(6, screen_h - self.height - 10)))
        self._screen_x, self._screen_y = px, py
        self.top = tk.Toplevel(app.root)
        self.top.overrideredirect(True)
        self.top.configure(bg=self.theme.panel)
        try:
            self.top.attributes("-topmost", True)
        except tk.TclError:
            pass
        self.top.geometry(f"{self.width}x{self.height}+{px}+{py}")
        self.canvas = tk.Canvas(self.top, width=self.width, height=self.height, bg=self.theme.panel, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self._draw()
        self.top.bind("<Escape>", lambda _e: self.close())
        self.canvas.bind("<Button-1>", lambda _e: self.top.after_idle(self.close), add="+")
        self.top.protocol("WM_DELETE_WINDOW", self.close)
        try:
            self.top.focus_force()
        except tk.TclError:
            pass
        if sys.platform == "win32":
            # Do not hold a Tk grab: a click outside should dismiss the menu
            # (and may still reach the control underneath). Global button
            # polling also catches clicks on the desktop or in other apps.
            self._buttons_down = self._pointer_buttons_down()
            self._schedule_outside_poll()

    @staticmethod
    def _pointer_buttons_down() -> tuple[bool, bool, bool]:
        try:
            user32 = ctypes.windll.user32
            user32.GetAsyncKeyState.restype = ctypes.c_short
            return tuple(bool(user32.GetAsyncKeyState(vk) & 0x8000) for vk in (0x01, 0x02, 0x04))  # type: ignore[return-value]
        except Exception:
            return False, False, False

    @staticmethod
    def _pointer_position() -> tuple[int, int]:
        point = wintypes.POINT()
        ctypes.windll.user32.GetCursorPos(ctypes.byref(point))
        return int(point.x), int(point.y)

    def _schedule_outside_poll(self) -> None:
        if not self._closed:
            self._outside_job = self.app.root.after(18, self._poll_outside)

    def _inside_delete(self, position: tuple[int, int]) -> bool:
        x, y = position
        return any(left <= x <= right and top <= y <= bottom for left, top, right, bottom in self._delete_rects)

    def _poll_outside(self) -> None:
        self._outside_job = None
        if self._closed:
            return
        current = self._pointer_buttons_down()
        pressed = any(now and not before for now, before in zip(current, self._buttons_down))
        if pressed and not self._inside_delete(self._pointer_position()):
            self.close()
            return
        self._buttons_down = current
        self._schedule_outside_poll()

    def close(self) -> None:
        if getattr(self, "_closed", False):
            return
        self._closed = True
        if self._outside_job is not None:
            try:
                self.app.root.after_cancel(self._outside_job)
            except (tk.TclError, ValueError):
                pass
            self._outside_job = None
        try:
            self.top.grab_release()
        except tk.TclError:
            pass
        try:
            self.top.destroy()
        except tk.TclError:
            pass
        if self.app._popup is self:
            self.app._popup = None

    def _draw(self) -> None:
        p, c = self.theme, self.canvas
        w, h, pad = self.width, self.height, self.pad
        danger, danger_bg, danger_line = danger_colors(p)
        rounded(c, 0, 0, w - 1, h - 1, 14, fill=p.panel, outline=p.border_strong, width=1)
        y = pad
        head_ls = font_metrics(self.head_font).metrics("linespace")
        for index, item in enumerate(self.items):
            if item[0] == "sep":
                c.create_line(16, y + 4, w - 16, y + 4, fill=p.border, width=1)
                y += self.sep_h
                continue
            if item[0] == "header":
                title, subtitle = str(item[1]), str(item[2])
                c.create_text(18, y + 8, text=clip_text(title, self.head_font, w - 36), font=self.head_font, fill=p.text, anchor="nw")
                c.create_text(18, y + 8 + head_ls + 2, text=clip_text(subtitle, self.head_sub_font, w - 36), font=self.head_sub_font, fill=p.dim, anchor="nw")
                y += self.header_h
                continue
            label, callback, is_danger = item[1], item[2], bool(item[3]) if len(item) > 3 else False
            tag = f"action_row_{index}"
            fg, hover_bg, outline = (danger, danger_bg, danger_line) if is_danger else (p.text, p.accent_dark, p.accent_line)
            shape = rounded(c, 6, y + 1, w - 6, y + self.row_h - 2, 9, fill=p.panel, outline=p.border, width=1, tags=(tag,))
            if is_danger:
                self._delete_rects.append((self._screen_x + 6, self._screen_y + y + 1, self._screen_x + w - 6, self._screen_y + y + self.row_h - 2))
                c.create_text(23, y + self.row_h / 2, text="●", font=ui_font(8, "bold"), fill=fg, tags=(tag,))
                c.create_text(41, y + self.row_h / 2, text=clip_text(label, self.row_bold, w - 60), font=self.row_bold, fill=fg, anchor="w", tags=(tag,))
            else:
                c.create_text(24, y + self.row_h / 2, text=clip_text(label, self.row_font, w - 48), font=self.row_font, fill=fg, anchor="w", tags=(tag,))
            c.tag_bind(tag, "<Enter>", lambda _e, s=shape, bg=hover_bg, ol=outline: (c.itemconfigure(s, fill=bg, outline=ol), c.configure(cursor="hand2")))
            c.tag_bind(tag, "<Leave>", lambda _e, s=shape: (c.itemconfigure(s, fill=p.panel, outline=p.border), c.configure(cursor="")))
            c.tag_bind(tag, "<Button-1>", lambda _e, fn=callback: self._invoke(fn))
            y += self.row_h

    def _invoke(self, callback: Any) -> None:
        self.close()
        self.app.root.after_idle(callback)


class DropdownMenu:
    """主题化的单选下拉面板，用于设置页的下拉框。"""

    def __init__(
        self, app: "CursorAtlasApp", x: int, y: int, width: int,
        options: list[tuple[Any, str]], current: Any, on_select: Any,
        *, font: tuple[str, int, str] | None = None, row_height: int | None = None,
    ):
        self.app = app
        self.theme = app.theme
        self.options = list(options)
        self.current = current
        self.on_select = on_select
        self._closed = False
        self.font = font or ui_font(11)
        self.row_h = int(row_height or max(36, font_metrics(self.font).metrics("linespace") + 14))
        max_text = max((text_width(label, self.font) for _, label in self.options), default=0)
        self.width = int(max(width, max_text + 124))
        self.pad = 8
        self.height = self.pad * 2 + self.row_h * len(self.options)
        screen_w = app.root.winfo_screenwidth()
        screen_h = app.root.winfo_screenheight()
        self.x = max(8, min(int(x), screen_w - self.width - 8))
        self.y = max(8, min(int(y), screen_h - self.height - 8))
        self.top = tk.Toplevel(app.root)
        self.top.overrideredirect(True)
        self.top.configure(bg=self.theme.panel)
        try:
            self.top.attributes("-topmost", True)
        except tk.TclError:
            pass
        self.top.geometry(f"{self.width}x{self.height}+{self.x}+{self.y}")
        self.canvas = tk.Canvas(self.top, width=self.width, height=self.height, bg=self.theme.panel, highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)
        self._draw()
        self.top.bind("<Escape>", lambda _e: self.close())
        self.top.bind("<Button-1>", lambda _e: self.close())
        self.canvas.bind("<Button-1>", lambda _e: self.close(), add="+")
        self.top.protocol("WM_DELETE_WINDOW", self.close)
        try:
            self.top.grab_set()
            self.top.focus_force()
            self.top.lift()
        except tk.TclError:
            pass

    def _draw(self) -> None:
        p, c = self.theme, self.canvas
        w, pad, row_h = self.width, self.pad, self.row_h
        rounded(c, 0, 0, w - 1, self.height - 1, 12, fill=p.panel, outline=p.border_strong, width=1)
        for index, (value, label) in enumerate(self.options):
            selected = value == self.current
            tag = f"dropdown_row_{index}"
            y = pad + index * row_h
            shape = rounded(c, 6, y + 1, w - 6, y + row_h - 2, 8, fill=p.accent_dark if selected else p.panel, outline="", tags=(tag,))
            if selected:
                c.create_text(23, y + row_h / 2, text="●", font=ui_font(9, "bold"), fill=p.accent, tags=(tag,))
            row_font = (self.font[0], self.font[1], "bold" if selected else "normal")
            c.create_text(40, y + row_h / 2, text=label, font=row_font, fill=p.accent if selected else p.text, anchor="w", tags=(tag,))
            c.tag_bind(tag, "<Enter>", lambda _e, s=shape: (c.itemconfigure(s, fill=p.accent_dark), c.configure(cursor="hand2")))
            c.tag_bind(tag, "<Leave>", lambda _e, s=shape, on=selected: c.itemconfigure(s, fill=p.accent_dark if on else p.panel))
            c.tag_bind(tag, "<Button-1>", lambda _e, v=value: self._choose(v))

    def _choose(self, value: Any) -> None:
        if self._closed:
            return
        callback = self.on_select
        self.close()
        self.app.root.after_idle(lambda: callback(value))

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self.top.grab_release()
        except tk.TclError:
            pass
        try:
            self.top.destroy()
        except tk.TclError:
            pass
        if self.app._popup is self:
            self.app._popup = None


class AboutDialog:
    def __init__(self, app: "CursorAtlasApp"):
        self.app = app
        p = app.theme
        self.top = tk.Toplevel(app.root)
        self.top.withdraw()
        self.top.title("关于光标图鉴")
        self.top.configure(bg=p.bg)
        self.top.resizable(False, False)
        self.top.transient(app.root)
        self.w = int(min(max(590, app.root.winfo_screenwidth() - 80), round(590 * (1 + 0.45 * (_FONT_SCALE - 1)))))
        self.h = 404
        self.canvas = tk.Canvas(self.top, width=self.w, height=self.h, bg=p.bg, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self._draw()
        self.top.protocol("WM_DELETE_WINDOW", self.top.destroy)
        self.top.bind("<Escape>", lambda _e: self.top.destroy())
        self.top.deiconify()
        self.top.lift()
        apply_titlebar(self.top, p.dark)

    def _draw(self) -> None:
        c, p, w = self.canvas, self.app.theme, self.w
        c.delete("all")
        pad = 30.0
        y = 26.0
        box = 44.0
        rounded(c, pad, y, pad + box, y + box, 13, fill=p.accent, outline="", tags=("about_logo",))
        draw_cursor_mark(
            c, pad + box / 2, y + box / 2, box, p.on_accent,
            tags=("about_logo", "about_logo_arrow"),
        )
        tx = pad + box + 16
        avail = max(80.0, w - tx - pad)
        title_font = ui_font(23, "bold")
        title_ls = font_metrics(title_font).metrics("linespace")
        c.create_text(tx, y - 2, text=clip_text("光标图鉴", title_font, int(avail)), font=title_font, fill=p.text, anchor="nw")
        sub_font = ui_font(10, "bold", FONT_LATIN)
        sub_ls = font_metrics(sub_font).metrics("linespace")
        sub_y = y - 2 + title_ls + 2
        c.create_text(tx + 1, sub_y, text=clip_text(f"CURSOR ATLAS   ·   v{__version__}", sub_font, int(avail)), font=sub_font, fill=p.dim, anchor="nw")
        y = max(y + box, sub_y + sub_ls) + 18
        content_w = w - pad * 2
        tagline_font = ui_font(15, "bold")
        item = c.create_text(pad, y, text="本地 Windows 鼠标指针皮肤识别与一键应用工具", font=tagline_font, fill=p.text, anchor="nw", width=content_w)
        bbox = c.bbox(item)
        y = (bbox[3] if bbox else y + font_metrics(tagline_font).metrics("linespace")) + 14
        body_font = ui_font(11)
        lines = [
            "识别当前方案与作者素材，把同系列大中小档位归入主图标卡片。",
            "扫描只读：不解压到磁盘、不写被扫描目录，预览与特征都在内存。",
            "仅点击“应用”后，才把所选方案复制到应用数据目录并写入当前用户光标设置。",
        ]
        for line in lines:
            item = c.create_text(pad, y, text=line, font=body_font, fill=p.dim, anchor="nw", width=content_w)
            bbox = c.bbox(item)
            y = (bbox[3] if bbox else y + font_metrics(body_font).metrics("linespace")) + 6
        y += 10
        pill_font = ui_font(10, "bold")
        pill_ls = font_metrics(pill_font).metrics("linespace")
        pill_h = pill_ls + 12.0
        px = pad
        row_y = y
        for label, fg, bg in [("只读扫描", p.green, p.green_dark), ("一键应用", p.accent_text, p.accent_dark), ("免安装 Python", p.purple, p.purple_dark)]:
            pw = text_width(label, pill_font) + 24.0
            if px > pad and px + pw > w - pad:
                px = pad
                row_y += pill_h + 8
            rounded(c, px, row_y, px + pw, row_y + pill_h, pill_h / 2, fill=bg, outline="")
            c.create_text(px + pw / 2, row_y + pill_h / 2, text=label, font=pill_font, fill=fg, anchor="center")
            px += pw + 10
        y = row_y + pill_h + 16
        tech_font = ui_font(10)
        item = c.create_text(pad, y, text="界面：Tkinter Canvas  ·  图像：Pillow  ·  特征：NumPy", font=tech_font, fill=p.faint, anchor="nw", width=content_w)
        bbox = c.bbox(item)
        y = (bbox[3] if bbox else y + font_metrics(tech_font).metrics("linespace")) + 18
        btn_font = ui_font(11, "bold")
        btn_h = max(36.0, font_metrics(btn_font).metrics("linespace") + 18.0)
        btn_w = max(112.0, text_width("知道了", btn_font) + 48.0)
        bx2 = w - pad
        bx1 = bx2 - btn_w
        rounded(c, bx1, y, bx2, y + btn_h, btn_h / 2, fill=p.accent, outline="", tags=("about_ok",))
        c.create_text((bx1 + bx2) / 2, y + btn_h / 2, text="知道了", font=btn_font, fill=p.on_accent, tags=("about_ok",))
        c.tag_bind("about_ok", "<Button-1>", lambda _e: self.top.destroy())
        c.tag_bind("about_ok", "<Enter>", lambda _e: c.configure(cursor="hand2"))
        c.tag_bind("about_ok", "<Leave>", lambda _e: c.configure(cursor=""))
        h = int(y + btn_h + 24)
        screen_w, screen_h = self.top.winfo_screenwidth(), self.top.winfo_screenheight()
        self.h = min(h, screen_h - 80)
        self.canvas.configure(width=w, height=self.h)
        x = self.app.root.winfo_rootx() + max(0, (self.app.width - w) // 2)
        y0 = self.app.root.winfo_rooty() + max(0, (self.app.height - self.h) // 2)
        x = max(0, min(x, screen_w - w))
        y0 = max(0, min(y0, screen_h - self.h - 40))
        self.top.geometry(f"{w}x{self.h}+{x}+{y0}")


class DeveloperNoticeDialog:
    def __init__(self, app: "CursorAtlasApp"):
        self.app = app
        p = app.theme
        self._closed = False
        self.top = tk.Toplevel(app.root)
        self.top.withdraw()
        self.top.title(f"{DEVELOPER_STATEMENT_TITLE} · 光标图鉴")
        self.top.configure(bg=p.bg)
        self.top.resizable(False, False)
        self.top.transient(app.root)
        screen_w = app.root.winfo_screenwidth()
        self.w = int(min(max(780, screen_w - 100), round(780 * (1 + 0.7 * (_FONT_SCALE - 1)))))
        self.h = 690
        self.canvas = tk.Canvas(self.top, width=self.w, height=self.h, bg=p.bg, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.note_id: int | None = None
        self._draw()
        self.top.protocol("WM_DELETE_WINDOW", self.close_without_ack)
        self.top.bind("<Escape>", lambda _e: self.close_without_ack())
        self.top.deiconify()
        self.top.lift()
        apply_titlebar(self.top, p.dark)
        try:
            self.top.grab_set()
            self.top.focus_force()
        except tk.TclError:
            pass

    def _draw(self) -> None:
        c, p, w = self.canvas, self.app.theme, self.w
        c.configure(bg=p.bg)
        c.delete("all")
        c.create_rectangle(0, 0, w, 8, fill=p.accent, outline="")
        pad = 44.0
        y = 40.0
        box = 56.0
        rounded(c, pad, y, pad + box, y + box, 16, fill=p.accent, outline="", tags=("statement_logo",))
        draw_cursor_mark(
            c, pad + box / 2, y + box / 2, box, p.logo_ink,
            tags=("statement_logo", "statement_logo_arrow"),
        )
        tx = pad + box + 20
        avail = max(80.0, w - tx - pad)
        title_font = ui_font(26, "bold")
        title_ls = font_metrics(title_font).metrics("linespace")
        c.create_text(tx, y - 2, text=clip_text(DEVELOPER_STATEMENT_TITLE, title_font, int(avail)), font=title_font, fill=p.text, anchor="nw")
        sub_font = ui_font(11)
        sub_ls = font_metrics(sub_font).metrics("linespace")
        sub_y = y - 2 + title_ls + 4
        c.create_text(tx + 1, sub_y, text=clip_text(f"光标图鉴  ·  {DEVELOPER_NAME} 出品的鼠标启动器", sub_font, int(avail)), font=sub_font, fill=p.dim, anchor="nw")
        y = max(y + box, sub_y + sub_ls) + 22
        c.create_line(pad, y, w - pad, y, fill=p.border, width=1)
        y += 26
        content_w = w - pad * 2
        for index, paragraph in enumerate(DEVELOPER_STATEMENT):
            font = ui_font(14, "bold") if index == 0 else ui_font(13)
            item = c.create_text(pad + 4, y, text=paragraph, font=font, fill=p.text if index in (0, 1) else p.dim, anchor="nw", width=content_w - 8)
            bbox = c.bbox(item)
            y = (bbox[3] if bbox else y + font_metrics(font).metrics("linespace")) + 16
        sig_font = ui_font(12, "bold")
        sig_ls = font_metrics(sig_font).metrics("linespace")
        c.create_text(w - pad - 8, y + 2, text=clip_text(DEVELOPER_STATEMENT_SIGNATURE, sig_font, int(content_w)), font=sig_font, fill=p.accent_text, anchor="ne")
        y += sig_ls + 22
        c.create_line(pad, y, w - pad, y, fill=p.border, width=1)
        y += 16
        note_font = ui_font(10)
        note_ls = font_metrics(note_font).metrics("linespace")
        repo_ok = repository_configured()
        note = "将在浏览器打开开源仓库，登录后点击 Star 即可支持项目。" if repo_ok else "仓库 URL 待补充：配置 project_info.py 后即可跳转并点 Star。"
        self.note_id = c.create_text(pad + 4, y, text=note, font=note_font, fill=p.dim if repo_ok else p.warning, anchor="nw", width=content_w - 8)
        box_ = c.bbox(self.note_id)
        y = (box_[3] if box_ else y + note_ls) + 18
        btn_font = ui_font(12, "bold")
        btn_h = max(50.0, font_metrics(btn_font).metrics("linespace") + 18.0)
        star_w = max(306.0, text_width("★  为开源仓库点个 Star", btn_font) + 48.0)
        ok_w = max(160.0, text_width("我已知晓", btn_font) + 56.0)
        if star_w + ok_w + 16 > content_w:
            ok_w = max(120.0, content_w - star_w - 16)
        if star_w > content_w:
            star_w = content_w - ok_w - 16
        h = int(y + btn_h + 26)
        screen_w, screen_h = self.top.winfo_screenwidth(), self.top.winfo_screenheight()
        self.h = min(h, screen_h - 60)
        self.canvas.configure(width=w, height=self.h)
        x = self.app.root.winfo_rootx() + max(0, (self.app.width - w) // 2)
        y0 = self.app.root.winfo_rooty() + max(0, (self.app.height - self.h) // 2)
        x = max(0, min(x, screen_w - w))
        y0 = max(0, min(y0, screen_h - self.h - 40))
        self.top.geometry(f"{w}x{self.h}+{x}+{y0}")
        by1, by2 = y, y + btn_h
        star_tag, ok_tag = "notice_star", "notice_ack"
        bx1, bx2 = pad, min(w - pad, pad + star_w)
        self.star_shape = rounded(c, bx1, by1, bx2, by2, btn_h / 2, fill=p.accent_dark, outline=p.accent_line, width=1, tags=(star_tag,))
        c.create_text((bx1 + bx2) / 2, (by1 + by2) / 2, text=clip_text("★  为开源仓库点个 Star", btn_font, int(bx2 - bx1 - 24)), font=btn_font, fill=p.accent_text, tags=(star_tag,))
        c.tag_bind(star_tag, "<Button-1>", lambda _e: self._click_star())
        c.tag_bind(star_tag, "<Enter>", lambda _e: (c.itemconfigure(self.star_shape, fill=p.accent, outline=p.accent), c.configure(cursor="hand2")))
        c.tag_bind(star_tag, "<Leave>", lambda _e: (c.itemconfigure(self.star_shape, fill=p.accent_dark, outline=p.accent_line), c.configure(cursor="")))
        ox2 = w - pad
        ox1 = max(bx2 + 16, ox2 - ok_w)
        self.ok_shape = rounded(c, ox1, by1, ox2, by2, btn_h / 2, fill=p.accent, outline=p.accent, width=1, tags=(ok_tag,))
        c.create_text((ox1 + ox2) / 2, (by1 + by2) / 2, text="我已知晓", font=btn_font, fill=p.on_accent, tags=(ok_tag,))
        c.tag_bind(ok_tag, "<Button-1>", lambda _e: self.acknowledge())
        c.tag_bind(ok_tag, "<Enter>", lambda _e: (c.itemconfigure(self.ok_shape, fill=p.accent_text, outline=p.text), c.configure(cursor="hand2")))
        c.tag_bind(ok_tag, "<Leave>", lambda _e: (c.itemconfigure(self.ok_shape, fill=p.accent, outline=p.accent), c.configure(cursor="")))

    def _click_star(self) -> None:
        if not repository_configured():
            self.canvas.itemconfigure(self.note_id, text="仓库 URL 待补充：请先配置 project_info.REPOSITORY_URL 或环境变量。", fill=self.app.theme.warning)
            return
        opened = self.app._launch_url(repository_url())
        if self.note_id is not None and self.canvas.winfo_exists():
            self.canvas.itemconfigure(self.note_id, text="已打开开源仓库，欢迎点亮 Star ★" if opened else "无法调用默认浏览器，请手动访问仓库地址。", fill=self.app.theme.green if opened else self.app.theme.warning)

    def acknowledge(self) -> None:
        self.app._acknowledge_developer_notice()
        self._close()

    def close_without_ack(self) -> None:
        self._close()

    def _close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self.top.grab_release()
        except tk.TclError:
            pass
        try:
            self.top.destroy()
        except tk.TclError:
            pass
        if self.app._notice_dialog is self:
            self.app._notice_dialog = None


class UpdateNoticeDialog:
    """One-time release announcement. Acknowledgement is keyed by version."""

    def __init__(self, app: "CursorAtlasApp", result: UpdateResult):
        self.app = app
        self.result = result
        self.theme = app.theme
        self._closed = False
        self._downloading = False
        self._done = False
        self._poll_job: str | None = None
        self._messages: queue.Queue[tuple[Any, ...]] = queue.Queue()
        p = self.theme
        self.items = summarize_release_notes(result.notes, max_items=5, max_chars=110)
        if not self.items:
            self.items = ["上游已发布新版本，包含体验改进与问题修复。"]
        screen_w = app.root.winfo_screenwidth()
        self.w = int(min(max(720, screen_w - 100), round(720 * (1 + 0.6 * (_FONT_SCALE - 1)))))
        self.h = 470
        self.top = tk.Toplevel(app.root)
        self.top.withdraw()
        self.top.title(f"发现新版本 v{result.latest_version} · 光标图鉴")
        self.top.configure(bg=p.bg)
        self.top.resizable(False, False)
        self.top.transient(app.root)
        x = app.root.winfo_rootx() + max(0, (app.width - self.w) // 2)
        y = app.root.winfo_rooty() + max(0, (app.height - self.h) // 2)
        self.top.geometry(f"{self.w}x{self.h}+{x}+{y}")
        self.canvas = tk.Canvas(self.top, width=self.w, height=self.h, bg=p.bg, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.note_id: int | None = None
        self._draw()
        self.top.protocol("WM_DELETE_WINDOW", self.acknowledge)
        self.top.bind("<Escape>", lambda _e: self.acknowledge())
        self.top.deiconify()
        self.top.lift()
        apply_titlebar(self.top, p.dark)
        try:
            self.top.grab_set()
            self.top.focus_force()
        except tk.TclError:
            pass

    def _draw(self) -> None:
        c, p, w = self.canvas, self.theme, self.w
        c.configure(bg=p.bg)
        c.delete("all")
        c.create_rectangle(0, 0, w, 8, fill=p.accent, outline="")
        pad = 44.0
        y = 36.0
        box = 58.0
        rounded(c, pad, y, pad + box, y + box, 17, fill=p.accent_dark, outline=p.accent_line, width=1)
        c.create_text(pad + box / 2, y + box / 2, text="↑", font=ui_font(24, "bold", FONT_LATIN), fill=p.accent, anchor="center")
        tx = pad + box + 20
        avail = max(120.0, w - tx - pad)
        title_font = ui_font(22, "bold")
        title_ls = font_metrics(title_font).metrics("linespace")
        c.create_text(tx, y - 2, text=clip_text(f"发现新版本 v{self.result.latest_version}", title_font, int(avail)), font=title_font, fill=p.text, anchor="nw")
        sub_font = ui_font(10)
        sub_ls = font_metrics(sub_font).metrics("linespace")
        sub_y = y - 2 + title_ls + 4
        c.create_text(tx + 1, sub_y, text=clip_text(f"当前 v{self.result.current_version}  ·  上游开源仓库已发布更新", sub_font, int(avail)), font=sub_font, fill=p.dim, anchor="nw")
        y = max(y + box, sub_y + sub_ls) + 18
        c.create_line(pad, y, w - pad, y, fill=p.border, width=1)
        y += 18
        head_font = ui_font(13, "bold")
        head_ls = font_metrics(head_font).metrics("linespace")
        c.create_text(pad + 4, y, text="本次更新", font=head_font, fill=p.accent_text, anchor="nw")
        y += head_ls + 10
        item_font = ui_font(12)
        item_ls = font_metrics(item_font).metrics("linespace")
        content_w = w - pad * 2
        for text in self.items:
            dot = 7.0 * max(1.0, min(1.8, item_ls / 22.0))
            c.create_oval(pad + 8, y + item_ls / 2 - dot / 2, pad + 8 + dot, y + item_ls / 2 + dot / 2, fill=p.accent, outline="")
            item = c.create_text(pad + 24, y, text=text, font=item_font, fill=p.text, anchor="nw", width=content_w - 28)
            bbox = c.bbox(item)
            y = (bbox[3] if bbox else y + item_ls) + 10
        y += 4
        note_font = ui_font(10)
        note_ls = font_metrics(note_font).metrics("linespace")
        self.note_id = c.create_text(pad + 4, y, text="点击“立即更新”将自动下载、校验并覆盖安装，完成后自动重启新版。", font=note_font, fill=p.dim, anchor="nw", width=content_w - 8)
        box_ = c.bbox(self.note_id)
        y = (box_[3] if box_ else y + note_ls) + 18
        ack_font = ui_font(11, "bold")
        go_font = ui_font(12, "bold")
        btn_h = max(46.0, font_metrics(ack_font).metrics("linespace") + 18.0, font_metrics(go_font).metrics("linespace") + 18.0)
        ack_w = max(162.0, text_width("知道了", ack_font) + 56.0)
        go_w = max(186.0, text_width("立即更新", go_font) + 64.0)
        if ack_w + go_w + 16 > content_w:
            ack_w = max(110.0, content_w - go_w - 16)
        if go_w > content_w:
            go_w = content_w - ack_w - 16
        h = int(y + btn_h + 26)
        screen_w, screen_h = self.top.winfo_screenwidth(), self.top.winfo_screenheight()
        self.h = min(h, screen_h - 60)
        self.canvas.configure(width=w, height=self.h)
        x = self.app.root.winfo_rootx() + max(0, (self.app.width - w) // 2)
        y0 = self.app.root.winfo_rooty() + max(0, (self.app.height - self.h) // 2)
        x = max(0, min(x, screen_w - w))
        y0 = max(0, min(y0, screen_h - self.h - 40))
        self.top.geometry(f"{w}x{self.h}+{x}+{y0}")
        by1, by2 = y, y + btn_h
        close_tag, go_tag = "update_ack", "update_go"
        close_shape = rounded(c, pad, by1, pad + ack_w, by2, btn_h / 2, fill=p.panel, outline=p.border_strong, width=1, tags=(close_tag,))
        c.create_text(pad + ack_w / 2, (by1 + by2) / 2, text=clip_text("知道了", ack_font, int(ack_w - 20)), font=ack_font, fill=p.dim, tags=(close_tag,))
        c.tag_bind(close_tag, "<Button-1>", lambda _e: self.acknowledge())
        c.tag_bind(close_tag, "<Enter>", lambda _e: (c.itemconfigure(close_shape, fill=p.panel_hover, outline=p.accent_line), c.configure(cursor="hand2")))
        c.tag_bind(close_tag, "<Leave>", lambda _e: (c.itemconfigure(close_shape, fill=p.panel, outline=p.border_strong), c.configure(cursor="")))
        go_x1 = w - pad - go_w
        go_shape = rounded(c, go_x1, by1, w - pad, by2, btn_h / 2, fill=p.accent, outline=p.accent, width=1, tags=(go_tag,))
        self.go_text_id = c.create_text((go_x1 + w - pad) / 2, (by1 + by2) / 2, text=clip_text("立即更新", go_font, int(go_w - 20)), font=go_font, fill=p.on_accent, tags=(go_tag,))
        c.tag_bind(go_tag, "<Button-1>", lambda _e: self.start_update())
        c.tag_bind(go_tag, "<Enter>", lambda _e: (c.itemconfigure(go_shape, fill=p.accent_text, outline=p.text), c.configure(cursor="hand2")))
        c.tag_bind(go_tag, "<Leave>", lambda _e: (c.itemconfigure(go_shape, fill=p.accent, outline=p.accent), c.configure(cursor="")))

    def start_update(self) -> None:
        if self._closed or self._downloading or self._done:
            return
        self._downloading = True
        p = self.theme
        try:
            self.canvas.itemconfigure(self.note_id, text="正在连接上游更新源并测速下载…", fill=p.accent_text)
            self.canvas.itemconfigure(self.go_text_id, text="正在下载…", fill=p.faint)
        except tk.TclError:
            pass
        channel = runtime_channel()

        def worker() -> None:
            try:
                downloaded = download_update(self.result, channel, progress=lambda got, total: self._messages.put(("progress", got, total)))
                self._messages.put(("staging", downloaded.path.name))
                if channel == "source":
                    self._messages.put(("source", str(downloaded.path)))
                    return
                stage_update(downloaded, self.result)
            except Exception as exc:
                self._messages.put(("error", str(exc)))
            else:
                self._messages.put(("ready",))

        threading.Thread(target=worker, name="cursor-atlas-download-update", daemon=True).start()
        self._poll_update()

    def _poll_update(self) -> None:
        self._poll_job = None
        if self._closed:
            return
        p = self.theme
        try:
            while True:
                message = self._messages.get_nowait()
                kind = message[0]
                if kind == "progress":
                    got, total = int(message[1]), int(message[2])
                    if total > 0:
                        percent = min(100, int(got * 100 / total))
                        text = f"正在下载更新包 {percent}% · {got / 1048576:.1f} / {total / 1048576:.1f} MB"
                    else:
                        text = f"正在下载更新包 · 已接收 {got / 1048576:.1f} MB"
                    self.canvas.itemconfigure(self.note_id, text=text, fill=p.accent_text)
                elif kind == "staging":
                    self.canvas.itemconfigure(self.note_id, text="下载完成并通过 SHA-256 校验，正在准备覆盖安装…", fill=p.accent_text)
                elif kind == "ready":
                    self._done = True
                    self._downloading = False
                    self.app._acknowledge_update(self.result.latest_version)
                    self.canvas.itemconfigure(self.note_id, text="更新已准备就绪，正在关闭旧版、覆盖安装并自动重启…", fill=p.green)
                    self.canvas.itemconfigure(self.go_text_id, text="正在安装…", fill=p.green)
                    self.top.after(350, self._finish_restart)
                    return
                elif kind == "source":
                    self._downloading = False
                    self._done = True
                    self.app._acknowledge_update(self.result.latest_version)
                    self.canvas.itemconfigure(self.note_id, text="更新包已下载并通过校验（源码运行不覆盖开发目录）：" + clip_text(str(message[1]), ui_font(9), self.w - 100, middle=True), fill=p.green)
                    return
                elif kind == "error":
                    self._downloading = False
                    self.canvas.itemconfigure(self.note_id, text="更新失败：" + clip_text(str(message[1]), ui_font(10), self.w - 100), fill=p.warning)
                    self.canvas.itemconfigure(self.go_text_id, text="重试更新", fill=p.on_accent)
        except queue.Empty:
            pass
        if not self._done:
            self._poll_job = self.top.after(70, self._poll_update)

    def _finish_restart(self) -> None:
        if self._closed:
            return
        self.app._acknowledge_update(self.result.latest_version)
        self.app._on_close()

    def acknowledge(self) -> None:
        if self._closed or self._downloading or self._done:
            return
        self.app._acknowledge_update(self.result.latest_version)
        self._close()

    def _close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._poll_job is not None:
            try:
                self.top.after_cancel(self._poll_job)
            except (tk.TclError, ValueError):
                pass
            self._poll_job = None
        try:
            self.top.grab_release()
        except tk.TclError:
            pass
        try:
            self.top.destroy()
        except tk.TclError:
            pass
        if self.app._update_dialog is self:
            self.app._update_dialog = None


class CursorAtlasApp:
    TOPBAR_H = 86
    STATUS_H = 32
    GAP = 18
    SEARCH_HINT = "搜索名称、系列或作者…"

    def __init__(self, root: tk.Tk, initial_scan: str | list[str] | None = None, theme_name: str | None = None, view_mode: str = "half", initial_action: str = ""):
        self.root = root
        self.initial_scan = initial_scan
        self._initial_action = initial_action
        self._after_scan_toast: tuple[str, str, int] | None = None
        # 仅在命令行显式指定 --theme 时覆盖记忆值；未指定时优先读取 preferences.json
        self._theme_explicit = theme_name in THEMES
        self._saved_theme: str | None = None
        self.theme_name = theme_name if theme_name in THEMES else "dark"
        self.theme = THEMES[self.theme_name]
        self.view_mode = view_mode if view_mode in ("half", "full") else "half"
        self.report: CatalogReport | None = None
        self._last_error: BaseException | None = None
        self._scan_time = ""
        self._generation = 0
        self._results: queue.Queue[tuple[int, CatalogReport | None, BaseException | None]] = queue.Queue()
        self._apply_results: queue.Queue[tuple[str, Any, BaseException | None]] = queue.Queue()
        self._instance_actions: queue.Queue[str] = queue.Queue()
        self._instance_server: Any = None
        self._photos: list[ImageTk.PhotoImage] = []
        self._detail: DetailWindow | None = None
        self._popup: PopupMenu | DropdownMenu | ActionMenu | None = None
        self._search_window_id: int | None = None
        self._notice_dialog: DeveloperNoticeDialog | None = None
        self._update_results: queue.Queue[tuple[UpdateResult | None, BaseException | None]] = queue.Queue()
        self._update_checking = False
        self._update_check_manual = False
        self._update_result: UpdateResult | None = None
        self._update_dialog: UpdateNoticeDialog | None = None
        self._update_notice_ack_version = ""
        self._auto_update_job: str | None = None
        self._developer_notice_ack = False
        self._lock = CursorLock()
        self._lock_error = ""
        self._lock_watchdog_job: str | None = None
        self._lock_after_apply: tuple[str, int] | None = None
        self._resize_job: str | None = None
        self._poll_job: str | None = None
        self._loading_target = ""
        self._loading_job: str | None = None
        self._loading_started = 0.0
        self._loading_tick_index = 0
        self._loading_arc_id: int | None = None
        self._loading_dots: list[int] = []
        self._loading_timer_id: int | None = None
        self._loading_timer_text = ""
        self._scan_roots: list[str] | None = None
        self._nav = "all"
        self._filter = "all"
        self._sort = "recent"
        self._search_text = ""
        self._search_placeholder = True
        self._selected_card_uid: str | None = None
        self._selected_record_uid: str | None = None
        self._selected_variant: dict[str, str] = {}
        self._tech_open = False
        self._scene = "desktop"
        self._grid_scroll = 0
        self._grid_max_scroll = 0
        self._grid_content_h = 0
        self._grid_viewport_h = 0
        self._grid_cols = 2
        self._scroll_thumb_id: int | None = None
        self._grid_track_id: int | None = None
        self._scroll_dragging = False
        self._scroll_drag_offset = 0.0
        self._topbar_height = self.TOPBAR_H
        self._drawer_scroll = 0
        self._drawer_max_scroll = 0
        self._drawer_content_h = 0
        self._drawer_viewport_h = 0
        self._drawer_thumb_id: int | None = None
        self._drawer_track_id: int | None = None
        self._drawer_dragging = False
        self._drawer_drag_offset = 0.0
        self._tooltip: MemberTooltip | None = None
        self._applying = False
        self._apply_target = ""
        self._last_apply: ApplyResult | None = None
        self._toast: tuple[str, str] | None = None
        self._toast_job: str | None = None
        self._spinner_job: str | None = None
        self._spinner_index = 0
        self._cta_text_id: int | None = None
        self._drawer_slide_job: str | None = None
        self._drawer_enter = False
        self._stage_job: str | None = None
        self._stage_idle_job: str | None = None
        self._canvas_cursor = ""
        self._stage_photo: ImageTk.PhotoImage | None = None
        self._stage_image_id: int | None = None
        self._stage_pending: tuple[SchemeRecord, int, int, int, int] | None = None
        self._stage_frames: list[Image.Image] = []
        self._stage_bg: Image.Image | None = None
        self._stage_geom: tuple[int, int, int, int] | None = None
        self._stage_tick = 0
        self._anim_cache: dict[str, tuple[list[Image.Image], Any]] = {}
        self._scene_cache: dict[tuple[str, str, int, int], Image.Image] = {}
        self._favorites: set[str] = set()
        self._recent: list[str] = []
        self._extra_roots: list[str] = []
        self._font_percent = 100
        self._font_dropdown_anchor: tuple[float, float, float, float] | None = None
        self._cursor_size = current_cursor_size()
        self._cursor_size_preview = self._cursor_size
        self._size_dragging = False
        self._size_track_x1 = 0.0
        self._size_track_x2 = 0.0
        self._drawer_size_items: dict[str, int] = {}
        self._source_roots: list[str] = []
        self._prefs_path = self._prefs_file()
        self._window_geometry: dict[str, Any] | None = None
        self._detail_geometry: dict[str, Any] | None = None
        self._last_normal_geometry: dict[str, int] | None = None
        self._hint_text = self.SEARCH_HINT
        self._custom_size = False
        self._applying_mode = False
        self._geom_job: str | None = None
        self._search_job: str | None = None
        self._drawer_slide_offset = 0
        self._stage_parsed: Any = None
        self._load_prefs()
        self._adopt_saved_theme()
        self._lock = read_lock()
        self._lock_error = self._lock.error
        if self._lock.locked:
            try:
                enforce_if_locked(self._lock)
                register_startup_guard()
                self._cursor_size = current_cursor_size()
                self._cursor_size_preview = self._cursor_size
            except BaseException as exc:
                if isinstance(exc, KeyboardInterrupt):
                    raise
                self._lock_error = str(exc)

        self.root.title("光标图鉴 · Cursor Atlas")
        self.root.configure(bg=self.theme.bg)
        self.root.minsize(1180, 700)
        self.root.resizable(True, True)
        restored = self._apply_saved_geometry()
        if not restored:
            apply_window_mode(self.root, self.view_mode)
        self.root.update_idletasks()
        self.width = max(1180, self.root.winfo_width())
        self.height = max(700, self.root.winfo_height())
        self.canvas = tk.Canvas(self.root, bg=self.theme.bg, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self._tooltip = MemberTooltip(self.root)
        self.search_entry = tk.Entry(self.root, relief="flat", bd=0, highlightthickness=0, font=ui_font(11), bg=self.theme.panel, fg=self.theme.faint, insertbackground=self.theme.text, selectbackground=self.theme.accent, selectforeground=self.theme.on_accent)
        self.search_entry.insert(0, self._hint_text)
        self.search_entry.bind("<FocusIn>", self._search_focus_in)
        self.search_entry.bind("<FocusOut>", self._search_focus_out)
        self.search_entry.bind("<KeyRelease>", self._search_key)
        self.search_entry.bind("<Escape>", self._search_escape)
        self.search_entry.bind("<MouseWheel>", self._on_search_wheel, add="+")
        self.canvas.bind("<MouseWheel>", self._on_wheel, add="+")
        self.canvas.bind("<Motion>", self._on_canvas_motion, add="+")
        self.canvas.bind("<Leave>", self._on_canvas_leave, add="+")
        self.canvas.bind("<B1-Motion>", self._on_canvas_drag, add="+")
        self.canvas.bind("<ButtonRelease-1>", self._on_canvas_release, add="+")
        self.root.bind("<Configure>", self._on_configure, add="+")
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        for sequence, handler in (
            ("<F5>", self._hotkey_rescan), ("<Control-o>", self._hotkey_choose),
            ("<F11>", self._hotkey_view), ("<Control-t>", self._hotkey_theme),
            ("<Control-f>", self._hotkey_search),
        ):
            self.root.bind(sequence, handler)
        apply_titlebar(self.root, self.theme.dark)
        self._poll_job = self.root.after(80, self._poll_results)
        requested: str | list[str] | None = initial_scan
        if requested is None and self._extra_roots:
            requested = list(dict.fromkeys([*discover_roots(), *self._extra_roots]))
        if initial_action == "switch-skin":
            self._after_scan_toast = ("info", "已进入皮肤切换 · 选择一张卡片即可预览或应用", 5200)
        self.start_scan(requested)
        if initial_action == "switch-skin":
            # Explorer may still be in its "Show desktop" state when the native
            # menu command starts us; explicitly restore and foreground twice
            # (immediately and after the first paint) so Windows cannot leave
            # the newly launched window minimized behind the desktop.
            self.root.after(40, self._activate_window)
            self.root.after(420, self._activate_window)
        if not self._developer_notice_ack:
            self.root.after(320, self._maybe_show_developer_notice)
        self._lock_watchdog_job = self.root.after(1000, self._lock_watchdog)
        if os.environ.get("CURSOR_ATLAS_DISABLE_AUTO_UPDATE") != "1":
            self._auto_update_job = self.root.after(1300, self._auto_check_updates)

    def _prefs_file(self) -> Path:
        local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(local) / "CursorAtlas" / "preferences.json"

    def _load_prefs(self) -> None:
        try:
            data = json.loads(self._prefs_path.read_text(encoding="utf-8"))
            self._favorites = {str(x) for x in data.get("favorites", [])}
            self._recent = [str(x) for x in data.get("recent", [])][:5]
            self._scene = data.get("scene", "desktop") if data.get("scene") in ("desktop", "document", "game") else "desktop"
            self._font_percent = self._load_font_percent(data)
            self._developer_notice_ack = bool(data.get("developer_notice_ack", False))
            self._update_notice_ack_version = str(data.get("update_notice_ack_version", "") or "")
            self._extra_roots = [str(x) for x in data.get("extra_roots", []) if Path(str(x)).is_dir()]
            saved_theme = data.get("theme")
            if saved_theme in THEMES:
                self._saved_theme = str(saved_theme)
            self._window_geometry = self._parse_saved_geometry(data.get("window"))
            self._detail_geometry = self._parse_saved_geometry(data.get("detail_window"))
        except (OSError, ValueError, TypeError):
            pass
        if self._window_geometry and not self._window_geometry.get("zoomed"):
            self._last_normal_geometry = {k: int(self._window_geometry[k]) for k in ("x", "y", "w", "h")}
        set_font_scale(self._font_percent / 100.0)

    def _adopt_saved_theme(self) -> None:
        """未在命令行显式指定主题时，恢复上次记忆的界面主题。"""
        if not getattr(self, "_theme_explicit", False) and self._saved_theme in THEMES:
            self.theme_name = str(self._saved_theme)
            self.theme = THEMES[self.theme_name]

    @staticmethod
    def _parse_saved_geometry(value: Any) -> dict[str, Any] | None:
        """校验 preferences 中的窗口几何记录，格式异常时返回 None。"""
        if not isinstance(value, dict):
            return None
        try:
            x, y, w, h = (int(value.get(k)) for k in ("x", "y", "w", "h"))
        except (TypeError, ValueError):
            return None
        if w < 200 or h < 150:
            return None
        return {"x": x, "y": y, "w": w, "h": h, "zoomed": bool(value.get("zoomed", False))}

    def _apply_saved_geometry(self) -> bool:
        """恢复上次保存的窗口位置与大小；无记录或不可用时返回 False。"""
        saved = self._window_geometry
        if not saved:
            return False
        try:
            x, y, w, h = clamp_window_rect(self.root, saved["x"], saved["y"], saved["w"], saved["h"], 1180, 700)
            self.root.geometry(f"{w}x{h}+{x}+{y}")
            self._custom_size = True
            self._last_normal_geometry = {"x": x, "y": y, "w": w, "h": h}
            if saved.get("zoomed"):
                self.root.state("zoomed")
            self.root.update_idletasks()
            return True
        except tk.TclError:
            return False

    def _queue_geometry_save(self) -> None:
        try:
            if not self.root.winfo_exists() or not self.root.winfo_viewable():
                return
            if self.root.state() == "normal":
                rect = parse_geometry(self.root.geometry())
                if rect is not None and rect[2] > 1 and rect[3] > 1:
                    self._last_normal_geometry = {"x": rect[0], "y": rect[1], "w": rect[2], "h": rect[3]}
        except tk.TclError:
            return
        self._cancel_job("_geom_job")
        self._geom_job = self.root.after(280, self._flush_geometry)

    def _capture_window_geometry(self) -> dict[str, Any] | None:
        try:
            if not self.root.winfo_exists():
                return None
            state = self.root.state()
            if state in ("iconic", "withdrawn"):
                return None
            if not self.root.winfo_viewable():
                return None
            if state == "zoomed":
                if not self._last_normal_geometry:
                    return None
                return {**self._last_normal_geometry, "zoomed": True}
            rect = parse_geometry(self.root.geometry())
            if rect is None or rect[2] <= 1 or rect[3] <= 1:
                return None
            return {"x": rect[0], "y": rect[1], "w": rect[2], "h": rect[3], "zoomed": False}
        except tk.TclError:
            return None

    def _flush_geometry(self) -> None:
        self._geom_job = None
        geom = self._capture_window_geometry()
        if geom is not None:
            self._window_geometry = geom
            if not geom.get("zoomed"):
                self._last_normal_geometry = {k: int(geom[k]) for k in ("x", "y", "w", "h")}
        self._save_prefs()

    def _flush_geometry_now(self) -> None:
        self._cancel_job("_geom_job")
        self._geom_job = None
        geom = self._capture_window_geometry()
        if geom is not None:
            self._window_geometry = geom
            if not geom.get("zoomed"):
                self._last_normal_geometry = {k: int(geom[k]) for k in ("x", "y", "w", "h")}
        self._save_prefs()

    @staticmethod
    def _load_font_percent(data: dict[str, Any]) -> int:
        if "font_percent" in data:
            return snap_font_percent(data.get("font_percent"))
        if "font_scale" in data:
            try:
                scale = float(data.get("font_scale"))
            except (TypeError, ValueError):
                return 100
            return snap_font_percent(scale * 100.0 if scale <= 10 else scale)
        preset = data.get("font_preset")
        if isinstance(preset, str):
            if preset in _LEGACY_FONT_PRESETS:
                return snap_font_percent(_LEGACY_FONT_PRESETS[preset])
            try:
                return snap_font_percent(float(preset))
            except ValueError:
                return 100
        if isinstance(preset, (int, float)) and not isinstance(preset, bool):
            return snap_font_percent(preset)
        return 100

    def _save_prefs(self) -> None:
        try:
            self._prefs_path.parent.mkdir(parents=True, exist_ok=True)
            payload: dict[str, Any] = {"favorites": sorted(self._favorites), "recent": self._recent[:5], "scene": self._scene, "theme": getattr(self, "theme_name", "dark"), "font_percent": self._font_percent, "developer_notice_ack": self._developer_notice_ack, "update_notice_ack_version": self._update_notice_ack_version, "extra_roots": self._extra_roots}
            if self._window_geometry:
                payload["window"] = dict(self._window_geometry)
            if self._detail_geometry:
                payload["detail_window"] = dict(self._detail_geometry)
            temp = self._prefs_path.with_suffix(".tmp")
            temp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            os.replace(temp, self._prefs_path)
        except OSError:
            pass

    @property
    def compact(self) -> bool:
        return self.width < 1500

    @property
    def sidebar_w(self) -> int:
        base = 196 if self.compact else 220
        try:
            box = self._logo_box_size()
            title_w = text_width("光标图鉴", ui_font(21, "bold"))
            sub_w = text_width("CURSOR ATLAS", ui_font(8, "bold", FONT_LATIN))
            logo_w = 18 + box + 12 + max(title_w, sub_w) + 14
            label_x = self._nav_label_x()
            nav_w = (
                label_x
                + max(text_width(label, ui_font(12, "bold")) for label in ("全部皮肤", "最近使用", "主播 / 作者", "我的收藏", "导入皮肤", "设置"))
                + 16
                + text_width("9999", ui_font(10, "bold"))
                + 22
            )
            return int(max(base, logo_w, nav_w))
        except tk.TclError:
            return base

    def _logo_box_size(self) -> float:
        return max(36.0, min(56.0, 36.0 * (1 + 0.35 * (_FONT_SCALE - 1))))

    def _nav_label_x(self) -> float:
        return 30 + max(26.0, nav_icon_size() + 10)

    @property
    def drawer_w(self) -> int:
        base = 372 if self.compact else 424
        return int(round(base + 120 * max(0.0, _FONT_SCALE - 1.0)))

    @property
    def main_w(self) -> int:
        return self.width - self.sidebar_w - self.drawer_w

    @property
    def main_x(self) -> int:
        return self.sidebar_w

    @property
    def drawer_x(self) -> int:
        return self.width - self.drawer_w

    @property
    def grid_x(self) -> int:
        return self.main_x + 24

    @property
    def grid_w(self) -> int:
        return self.main_w - 48

    @property
    def topbar_h(self) -> int:
        return getattr(self, "_topbar_height", self.TOPBAR_H)

    @property
    def grid_top(self) -> int:
        return self.topbar_h + 10

    @property
    def viewport_bottom(self) -> int:
        return self.height - self.STATUS_H

    @property
    def margin_right(self) -> int:
        return 18

    def _close_popup(self) -> None:
        if self._popup is not None:
            self._popup.close()

    def _cancel_job(self, name: str) -> None:
        job = getattr(self, name)
        if job is not None:
            try:
                self.root.after_cancel(job)
            except (tk.TclError, ValueError):
                pass
            setattr(self, name, None)

    def _cancel_stage(self) -> None:
        self._cancel_job("_stage_job")
        self._cancel_job("_stage_idle_job")
        self._stage_photo = None

    def _cancel_drawer_slide(self) -> None:
        self._cancel_job("_drawer_slide_job")

    def _set_toast(self, kind: str, message: str, timeout: int | None = 4200) -> None:
        self._cancel_job("_toast_job")
        self._toast = (kind, message)
        if timeout:
            self._toast_job = self.root.after(timeout, self._expire_toast)

    def _expire_toast(self) -> None:
        self._toast_job = None
        self._toast = None
        if self.report is not None:
            self._render_report(self.report)

    def _ensure_spinner(self) -> None:
        if self._spinner_job is None:
            self._spinner_job = self.root.after(130, self._spin_tick)

    def _spin_tick(self) -> None:
        self._spinner_job = None
        if not self._applying:
            return
        self._spinner_index = (self._spinner_index + 1) % 4
        glyph = "◐◓◑◒"[self._spinner_index]
        if self._cta_text_id is not None:
            try:
                self.canvas.itemconfigure(self._cta_text_id, text=f"{glyph} 正在应用中…")
            except tk.TclError:
                pass
        self._spinner_job = self.root.after(130, self._spin_tick)

    def _stop_spinner(self) -> None:
        self._cancel_job("_spinner_job")
        self._cta_text_id = None

    def _on_wheel(self, event: Any) -> None:
        if self.report is None:
            return
        if event.x >= self.drawer_x and self.topbar_h <= event.y < self.viewport_bottom:
            if self._drawer_max_scroll <= 0:
                return
            self._hide_member_tooltip()
            self._set_drawer_scroll(self._drawer_scroll - self._wheel_delta(event.delta))
            return
        if not (self.main_x <= event.x < self.drawer_x and 0 <= event.y < self.viewport_bottom):
            return
        if self._grid_max_scroll > 0:
            self._hide_member_tooltip()
        self._scroll_grid_by(event.delta)

    def _on_search_wheel(self, event: Any) -> str:
        # The search box is an embedded Tk window, so its wheel events do not
        # bubble to the canvas.  Forward them to the same scroll container.
        if self.report is not None and self._nav not in ("authors", "settings"):
            self._scroll_grid_by(event.delta)
        return "break"

    @staticmethod
    def _wheel_delta(wheel_delta: int, step: int = 92) -> int:
        notches = int(wheel_delta / 120)
        return notches * step if notches else (36 if wheel_delta < 0 else -36)

    def _set_grid_scroll(self, new_scroll: float) -> None:
        new = max(0, min(self._grid_max_scroll, int(round(new_scroll))))
        diff = new - self._grid_scroll
        if diff:
            self.canvas.move("grid", 0, -diff)
            self.canvas.move("scroll_header", 0, -diff)
            self._grid_scroll = new
            self._position_scrollbar()
            self._sync_search_entry_visibility()
            self._update_back_top_buttons()

    def _scroll_grid_by(self, wheel_delta: int) -> None:
        if self._grid_max_scroll <= 0:
            return
        self._set_grid_scroll(self._grid_scroll - self._wheel_delta(wheel_delta))

    def _sync_search_entry_visibility(self) -> None:
        if self._search_window_id is None:
            return
        try:
            state = "hidden" if self._grid_scroll >= self.topbar_h else "normal"
            self.canvas.itemconfigure(self._search_window_id, state=state)
        except tk.TclError:
            pass

    def _grid_scroll_thumb_h(self) -> float:
        available = self._grid_viewport_h
        if available <= 0:
            return 1.0
        content = max(self._grid_content_h, available)
        return max(24.0, min(available, available * available / content))

    def _position_scrollbar(self) -> None:
        if self._scroll_thumb_id is None or self._grid_max_scroll <= 0:
            return
        available = self._grid_viewport_h
        thumb_h = self._grid_scroll_thumb_h()
        travel = max(1.0, available - thumb_h)
        y = self.grid_top + int((self._grid_scroll / self._grid_max_scroll) * travel)
        x = self.drawer_x - 9
        try:
            self.canvas.coords(self._scroll_thumb_id, x, y, x + 6, y + thumb_h)
        except tk.TclError:
            pass

    def _grid_scrollbar_press(self, event: Any) -> None:
        if self._scroll_thumb_id is None or self._grid_max_scroll <= 0:
            return
        bbox = self.canvas.bbox(self._scroll_thumb_id)
        if bbox is None:
            return
        self._hide_member_tooltip()
        thumb_top, thumb_bottom = float(bbox[1]), float(bbox[3])
        if thumb_top <= event.y <= thumb_bottom:
            self._scroll_drag_offset = event.y - thumb_top
        else:
            self._scroll_drag_offset = (thumb_bottom - thumb_top) / 2.0
        self._scroll_dragging = True
        try:
            self.canvas.itemconfigure(self._scroll_thumb_id, fill=self.theme.accent)
            self.canvas.configure(cursor="sb_v_double_arrow")
            self._canvas_cursor = "sb_v_double_arrow"
        except tk.TclError:
            pass
        self._grid_scrollbar_motion(event)

    def _grid_scrollbar_motion(self, event: Any) -> None:
        if not self._scroll_dragging or self._scroll_thumb_id is None or self._grid_max_scroll <= 0:
            return
        available = self._grid_viewport_h
        thumb_h = self._grid_scroll_thumb_h()
        travel = max(1.0, available - thumb_h)
        top = max(0.0, min(travel, float(event.y) - self._scroll_drag_offset - self.grid_top))
        self._set_grid_scroll(top / travel * self._grid_max_scroll)

    def _grid_scrollbar_release(self, _event: Any = None) -> None:
        self._scroll_dragging = False
        if self._scroll_thumb_id is not None:
            try:
                self.canvas.itemconfigure(self._scroll_thumb_id, fill=self.theme.border_strong)
            except tk.TclError:
                pass
        self._canvas_cursor = ""
        try:
            self.canvas.configure(cursor="")
        except tk.TclError:
            pass

    def _grid_scrollbar_enter(self, _event: Any = None) -> None:
        if self._scroll_dragging or self._scroll_thumb_id is None:
            return
        try:
            self.canvas.itemconfigure(self._scroll_thumb_id, fill=self.theme.dim)
        except tk.TclError:
            pass

    def _grid_scrollbar_leave(self, _event: Any = None) -> None:
        if self._scroll_dragging or self._scroll_thumb_id is None:
            return
        try:
            self.canvas.itemconfigure(self._scroll_thumb_id, fill=self.theme.border_strong)
        except tk.TclError:
            pass

    def _drawer_scroll_thumb_h(self) -> float:
        available = self._drawer_viewport_h
        if available <= 0:
            return 1.0
        content_h = max(self._drawer_content_h, available)
        return max(28.0, min(available, available * available / content_h))

    def _position_drawer_scrollbar(self) -> None:
        if self._drawer_thumb_id is None or self._drawer_max_scroll <= 0:
            return
        available = self._drawer_viewport_h
        thumb_h = self._drawer_scroll_thumb_h()
        travel = max(1.0, available - thumb_h)
        y = self.topbar_h + int((self._drawer_scroll / self._drawer_max_scroll) * travel)
        x = self.drawer_x + 5
        try:
            self.canvas.coords(self._drawer_thumb_id, x, y, x + 6, y + thumb_h)
        except tk.TclError:
            pass

    def _set_drawer_scroll(self, new_scroll: float) -> None:
        new = max(0, min(self._drawer_max_scroll, int(round(new_scroll))))
        diff = new - self._drawer_scroll
        if diff:
            self.canvas.move("drawer", 0, -diff)
            self._drawer_scroll = new
            self._position_drawer_scrollbar()
            self._update_back_top_buttons()

    def _drawer_scrollbar_press(self, event: Any) -> None:
        if self._drawer_thumb_id is None or self._drawer_max_scroll <= 0:
            return
        bbox = self.canvas.bbox(self._drawer_thumb_id)
        if bbox is None:
            return
        self._hide_member_tooltip()
        thumb_top, thumb_bottom = float(bbox[1]), float(bbox[3])
        if thumb_top <= event.y <= thumb_bottom:
            self._drawer_drag_offset = event.y - thumb_top
        else:
            self._drawer_drag_offset = (thumb_bottom - thumb_top) / 2.0
        self._drawer_dragging = True
        try:
            self.canvas.itemconfigure(self._drawer_thumb_id, fill=self.theme.accent)
            self.canvas.configure(cursor="sb_v_double_arrow")
            self._canvas_cursor = "sb_v_double_arrow"
        except tk.TclError:
            pass
        self._drawer_scrollbar_motion(event)

    def _drawer_scrollbar_motion(self, event: Any) -> None:
        if not self._drawer_dragging or self._drawer_thumb_id is None or self._drawer_max_scroll <= 0:
            return
        available = self._drawer_viewport_h
        thumb_h = self._drawer_scroll_thumb_h()
        travel = max(1.0, available - thumb_h)
        top = max(0.0, min(travel, float(event.y) - self._drawer_drag_offset - self.topbar_h))
        self._set_drawer_scroll(top / travel * self._drawer_max_scroll)

    def _drawer_scrollbar_release(self, _event: Any = None) -> None:
        self._drawer_dragging = False
        if self._drawer_thumb_id is not None:
            try:
                self.canvas.itemconfigure(self._drawer_thumb_id, fill=self.theme.border_strong)
            except tk.TclError:
                pass
        self._canvas_cursor = ""
        try:
            self.canvas.configure(cursor="")
        except tk.TclError:
            pass

    def _drawer_scrollbar_enter(self, _event: Any = None) -> None:
        if self._drawer_dragging or self._drawer_thumb_id is None:
            return
        try:
            self.canvas.itemconfigure(self._drawer_thumb_id, fill=self.theme.dim)
        except tk.TclError:
            pass

    def _drawer_scrollbar_leave(self, _event: Any = None) -> None:
        if self._drawer_dragging or self._drawer_thumb_id is None:
            return
        try:
            self.canvas.itemconfigure(self._drawer_thumb_id, fill=self.theme.border_strong)
        except tk.TclError:
            pass

    def _on_canvas_drag(self, event: Any) -> None:
        # 画布级拖动兜底：鼠标拖出滚动条/轨道范围后仍继续跟随。
        if getattr(self, "_scroll_dragging", False):
            self._grid_scrollbar_motion(event)
        elif getattr(self, "_drawer_dragging", False):
            self._drawer_scrollbar_motion(event)

    def _on_canvas_release(self, event: Any) -> None:
        if getattr(self, "_scroll_dragging", False):
            self._grid_scrollbar_release(event)
        if getattr(self, "_drawer_dragging", False):
            self._drawer_scrollbar_release(event)

    def _create_grid_scrollbar(self) -> None:
        c, p = self.canvas, self.theme
        self._scroll_thumb_id = None
        self._grid_track_id = None
        if self._grid_max_scroll <= 0:
            return
        x = self.drawer_x - 12
        y1 = self.grid_top
        y2 = self.grid_top + self._grid_viewport_h
        self._grid_track_id = c.create_rectangle(x, y1, x + 10, y2, fill=p.bg, outline="", tags=("scrollbar_track",))
        self._scroll_thumb_id = c.create_rectangle(x + 3, y1, x + 9, y1 + 40, fill=p.border_strong, outline="", tags=("scrollbar",))
        c.tag_bind("scrollbar_track", "<Button-1>", self._grid_scrollbar_press)
        c.tag_bind("scrollbar_track", "<B1-Motion>", self._grid_scrollbar_motion)
        c.tag_bind("scrollbar_track", "<ButtonRelease-1>", self._grid_scrollbar_release)
        c.tag_bind("scrollbar", "<Button-1>", self._grid_scrollbar_press)
        c.tag_bind("scrollbar", "<B1-Motion>", self._grid_scrollbar_motion)
        c.tag_bind("scrollbar", "<ButtonRelease-1>", self._grid_scrollbar_release)
        c.tag_bind("scrollbar", "<Enter>", self._grid_scrollbar_enter)
        c.tag_bind("scrollbar", "<Leave>", self._grid_scrollbar_leave)
        self._position_scrollbar()

    def _draw_back_top_button(self, tag: str, x2: float, y2: float) -> None:
        c, p = self.canvas, self.theme
        font = ui_font(10, "bold")
        text = "↑ 回到顶部"
        width = text_width(text, font) + 28
        height = max(34.0, font_metrics(font).metrics("linespace") + 14.0)
        x1, y1 = x2 - width, y2 - height
        shape = rounded(c, x1, y1, x2, y2, height / 2, fill=p.panel, outline=p.border_strong, width=1, tags=(tag,))
        c.create_text((x1 + x2) / 2, (y1 + y2) / 2, text=text, font=font, fill=p.accent_text, tags=(tag,))
        c.tag_bind(tag, "<Button-1>", lambda _e, t=tag: self._back_to_top(t))
        c.tag_bind(tag, "<Enter>", lambda _e, s=shape: (c.itemconfigure(s, fill=p.accent_dark, outline=p.accent), c.configure(cursor="hand2")))
        c.tag_bind(tag, "<Leave>", lambda _e, s=shape: (c.itemconfigure(s, fill=p.panel, outline=p.border_strong), c.configure(cursor="")))

    def _draw_back_top_buttons(self) -> None:
        if self._grid_max_scroll > 0:
            self._draw_back_top_button("back_top_grid", self.drawer_x - 22, self.viewport_bottom - 16)
        if self._drawer_max_scroll > 0:
            self._draw_back_top_button("back_top_drawer", self.width - 18, self.viewport_bottom - 16)
        self._update_back_top_buttons()

    def _update_back_top_buttons(self) -> None:
        for tag, scrolled in (("back_top_grid", self._grid_scroll > 40), ("back_top_drawer", self._drawer_scroll > 40)):
            try:
                self.canvas.itemconfigure(tag, state="normal" if scrolled else "hidden")
            except tk.TclError:
                pass

    def _back_to_top(self, tag: str) -> None:
        self._hide_member_tooltip()
        if tag == "back_top_grid":
            self._set_grid_scroll(0)
        elif tag == "back_top_drawer":
            self._set_drawer_scroll(0)

    @staticmethod
    def _cursor_for_tags(tags: tuple[str, ...] | list[str]) -> str:
        values = set(tags)
        if "search_box" in values:
            return "xterm"
        if values.intersection({"scrollbar", "scrollbar_track", "drawer_scrollbar", "drawer_scrollbar_track"}):
            return "sb_v_double_arrow"
        prefixes = ("card_", "apply_", "nav_", "filter_", "author_card_", "setact_", "recent_", "fav_", "states_", "folder_", "export_", "scene_", "drawer_apply_", "drawer_delete_", "drawer_size", "drawer_lock", "fontpreset_")
        exact = {"theme_toggle", "window_button", "sort_button", "drawer_close", "default_restore", "tech_toggle", "status_toggle", "clear_filters", "retry_scan", "font_dropdown", "back_top_grid", "back_top_drawer"}
        if values.intersection(exact) or any(tag.startswith(prefixes) for tag in values):
            return "hand2"
        return ""

    def _on_canvas_motion(self, _event: Any) -> None:
        if getattr(self, "_scroll_dragging", False) or getattr(self, "_drawer_dragging", False):
            if self._canvas_cursor != "sb_v_double_arrow":
                self._canvas_cursor = "sb_v_double_arrow"
                self.canvas.configure(cursor="sb_v_double_arrow")
            return
        want = self._cursor_for_tags(self.canvas.gettags("current"))
        if want != self._canvas_cursor:
            self._canvas_cursor = want
            self.canvas.configure(cursor=want)

    def _on_canvas_leave(self, _event: Any) -> None:
        if getattr(self, "_scroll_dragging", False) or getattr(self, "_drawer_dragging", False):
            return
        if self._canvas_cursor:
            self._canvas_cursor = ""
            self.canvas.configure(cursor="")

    def _hide_member_tooltip(self) -> None:
        tooltip = getattr(self, "_tooltip", None)
        if tooltip is not None:
            tooltip.hide()

    def _member_hover(self, record: SchemeRecord, event: Any) -> None:
        tooltip = getattr(self, "_tooltip", None)
        if tooltip is None:
            return
        try:
            x_root, y_root = int(event.x_root), int(event.y_root)
        except (AttributeError, TypeError, ValueError):
            return
        tooltip.show(record, x_root, y_root, self.theme)

    def _member_leave(self) -> None:
        tooltip = getattr(self, "_tooltip", None)
        if tooltip is not None:
            tooltip.schedule_hide()

    def _on_configure(self, event: Any) -> None:
        if event.widget is not self.root:
            return
        if event.width >= 400 and event.height >= 300:
            self._queue_geometry_save()
        if event.width < 400 or event.height < 300:
            return
        if event.width == self.width and event.height == self.height:
            return
        if not getattr(self, "_applying_mode", False):
            self._custom_size = True
        self.width, self.height = event.width, event.height
        self._cancel_job("_resize_job")
        self._resize_job = self.root.after(110, self._finish_resize)

    def _finish_resize(self) -> None:
        self._resize_job = None
        if not self.root.winfo_exists():
            return
        self._close_popup()
        if self.report is not None:
            self._render_report(self.report)
        elif self._last_error is not None:
            self._render_error(self._last_error)
        else:
            self._draw_loading()

    def toggle_theme(self, name: str | None = None) -> None:
        target = name or ("light" if self.theme_name == "dark" else "dark")
        if target not in THEMES or target == self.theme_name:
            return
        self._close_popup()
        self.theme_name = target
        self.theme = THEMES[target]
        self._save_prefs()
        self.root.configure(bg=self.theme.bg)
        self.canvas.configure(bg=self.theme.bg)
        apply_titlebar(self.root, self.theme.dark)
        if self.report is not None:
            self._render_report(self.report)
        elif self._last_error is not None:
            self._render_error(self._last_error)
        else:
            self._draw_loading()
        if self._detail is not None:
            try:
                if self._detail.window.winfo_exists():
                    self._detail.apply_theme(self.theme)
            except tk.TclError:
                pass

    def toggle_view(self, mode: str | None = None) -> None:
        target = mode or ("full" if self.view_mode == "half" else "half")
        if target not in ("half", "full") or (target == self.view_mode and not getattr(self, "_custom_size", False)):
            return
        self._close_popup()
        self.view_mode = target
        self._applying_mode = True
        try:
            apply_window_mode(self.root, target)
            self.root.update_idletasks()
        finally:
            self._applying_mode = False
        self._custom_size = False
        self.width = max(400, self.root.winfo_width())
        self.height = max(300, self.root.winfo_height())
        self._grid_scroll = 0
        self._finish_resize()
        self._queue_geometry_save()
        if self._detail is not None:
            try:
                if self._detail.window.winfo_exists():
                    self._detail.on_parent_layout()
            except tk.TclError:
                pass

    def _hotkey_rescan(self, _event: Any = None) -> str:
        self.rescan()
        return "break"

    def _hotkey_choose(self, _event: Any = None) -> str:
        self._choose_directory()
        return "break"

    def _hotkey_view(self, _event: Any = None) -> str:
        self.toggle_view()
        return "break"

    def _hotkey_theme(self, _event: Any = None) -> str:
        self.toggle_theme()
        return "break"

    def _hotkey_search(self, _event: Any = None) -> str:
        self._search_focus_in(None)
        self.search_entry.focus_set()
        return "break"

    def rescan(self) -> None:
        self.start_scan(list(self._source_roots) if self._source_roots else self.initial_scan, force=True)

    def start_scan(self, path: str | list[str] | None = None, force: bool = False) -> None:
        self._close_popup()
        self._cancel_stage()
        self._cancel_drawer_slide()
        self._cancel_job("_toast_job")
        self._stop_spinner()
        try:
            self.canvas.delete("all")
        except tk.TclError:
            pass
        self._generation += 1
        generation = self._generation
        if isinstance(path, list):
            self._scan_roots = list(path)
        elif isinstance(path, str):
            self._scan_roots = [path]
        else:
            self._scan_roots = None
        self._source_roots = list(self._scan_roots) if self._scan_roots is not None else discover_roots()
        self.report = None
        self._last_error = None
        self._applying = False
        self._apply_target = ""
        self._last_apply = None
        self._toast = None
        self._selected_card_uid = None
        self._selected_record_uid = None
        self._tech_open = False
        self._grid_scroll = 0
        self._photos.clear()
        self._loading_target = "  ·  ".join(self._scan_roots) if self._scan_roots else "自动发现当前方案与作者订阅素材"
        self._loading_started = time.monotonic()
        self.canvas.configure(bg=self.theme.bg)
        self._draw_loading()
        roots = self._scan_roots

        def worker() -> None:
            try:
                report = scan_workspace(roots, force=force)
            except BaseException as exc:
                self._results.put((generation, None, exc))
            else:
                self._results.put((generation, report, None))

        threading.Thread(target=worker, name="cursor-atlas-scan", daemon=True).start()

    def _poll_results(self) -> None:
        try:
            while True:
                self._handle_instance_action(self._instance_actions.get_nowait())
        except queue.Empty:
            pass
        try:
            while True:
                generation, report, error = self._results.get_nowait()
                if generation != self._generation:
                    continue
                if error is not None:
                    self._last_error = error
                    self._render_error(error)
                elif report is not None:
                    self.report = report
                    self._scan_time = time.strftime("%H:%M")
                    name = report.active.scheme_name
                    self._recent = [x for x in self._recent if x != name]
                    self._recent.insert(0, name)
                    self._recent = self._recent[:5]
                    if self._lock.locked and self._lock_error and self._toast is None:
                        self._set_toast("error", f"锁定恢复异常：{self._lock_error}", 8000)
                    if self._after_scan_toast is not None:
                        kind, message, timeout = self._after_scan_toast
                        self._after_scan_toast = None
                        self._set_toast(kind, message, timeout)
                    self._render_report(report)
        except queue.Empty:
            pass
        try:
            while True:
                kind, payload, error = self._apply_results.get_nowait()
                if kind == "undo":
                    self._finish_undo(payload, error)
                elif kind == "default":
                    self._finish_restore_default(payload, error)
                else:
                    self._finish_apply(payload, error)
        except queue.Empty:
            pass
        try:
            while True:
                result, error = self._update_results.get_nowait()
                self._finish_update_check(result, error)
        except queue.Empty:
            pass
        if self.root.winfo_exists():
            self._poll_job = self.root.after(80, self._poll_results)

    def _on_close(self) -> None:
        self._close_popup()
        self._hide_member_tooltip()
        if self._instance_server is not None:
            try:
                self._instance_server.close()
            except Exception:
                pass
            self._instance_server = None
        if self._notice_dialog is not None:
            self._notice_dialog.close_without_ack()
        if self._update_dialog is not None:
            self._update_dialog._close()
        self._cancel_stage()
        self._stop_spinner()
        self._cancel_drawer_slide()
        self._stop_loading_animation()
        if self._detail is not None:
            try:
                if self._detail.window.winfo_exists():
                    self._detail.close()
            except tk.TclError:
                pass
            self._detail = None
        self._cancel_job("_toast_job")
        self._cancel_job("_auto_update_job")
        self._cancel_job("_poll_job")
        self._cancel_job("_lock_watchdog_job")
        self._flush_geometry_now()
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def _activate_window(self) -> None:
        try:
            self.root.deiconify()
            if self.root.state() == "iconic":
                self.root.state("normal")
            self.root.lift()
            self.root.focus_force()
            if sys.platform == "win32":
                hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
                user32 = ctypes.windll.user32
                user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                user32.BringWindowToTop(hwnd)
                user32.SetForegroundWindow(hwnd)
            self.root.attributes("-topmost", True)
            self.root.after(220, lambda: self._drop_topmost())
        except tk.TclError:
            pass

    def _drop_topmost(self) -> None:
        try:
            if self.root.winfo_exists():
                self.root.attributes("-topmost", False)
                self.root.lift()
        except tk.TclError:
            pass

    def _handle_instance_action(self, action: str) -> None:
        if action != "switch-skin":
            return
        self._activate_window()
        if self.report is None or self._applying:
            self._after_scan_toast = ("info", "已从桌面右键菜单进入 · 皮肤列表就绪后即可切换", 5200)
            return
        self._set_nav("all")
        self._set_toast("info", "已从桌面右键菜单进入 · 点击卡片选择皮肤", 5200)
        if self.report is not None:
            self._render_report(self.report)

    def menu_items(self) -> list[tuple[Any, ...]]:
        custom = getattr(self, "_custom_size", False)
        items: list[tuple[Any, ...]] = [
            ("item", "半屏显示", "Ctrl+Alt+←", lambda: self.toggle_view("half"), self.view_mode == "half" and not custom),
            ("item", "全屏显示", "F11", lambda: self.toggle_view("full"), self.view_mode == "full" and not custom),
            ("sep",),
        ]
        if self._last_apply is not None and self._last_apply.previous is not None:
            items.append(("item", "撤销上次应用", "", self.undo_last_apply, False))
        items.extend([
            ("item", "恢复默认光标", "", self.request_restore_default, False),
            ("item", "重新扫描", "F5", self.rescan, False),
            ("item", "导入皮肤 ZIP…", "", self._import_skins, False),
            ("sep",),
            ("item", "关于光标图鉴", "", self._show_about, False),
            ("item", "退出", "Alt+F4", self._on_close, False),
        ])
        return items

    def _show_menu(self, _event: Any = None) -> None:
        if self._popup is not None:
            self._close_popup()
            return
        self._popup = PopupMenu(self)

    def _show_about(self) -> None:
        AboutDialog(self)

    def _maybe_show_developer_notice(self) -> None:
        if self._developer_notice_ack:
            return
        if self._notice_dialog is not None:
            try:
                if self._notice_dialog.top.winfo_exists():
                    self._notice_dialog.top.lift()
                    return
            except tk.TclError:
                pass
        self._notice_dialog = DeveloperNoticeDialog(self)

    def _acknowledge_developer_notice(self) -> None:
        self._developer_notice_ack = True
        self._save_prefs()

    def _launch_url(self, url: str) -> bool:
        if not url.startswith(("https://", "http://")):
            return False
        try:
            return bool(webbrowser.open_new_tab(url))
        except (OSError, webbrowser.Error):
            return False

    def _open_repository_link(self, _event: Any = None) -> None:
        if not repository_configured():
            self._set_toast("error", "开源仓库 URL 待补充：请配置 project_info.py 的 REPOSITORY_URL。", 6500)
        elif not self._launch_url(repository_url()):
            self._set_toast("error", "无法调用默认浏览器，请手动访问开源仓库。", 5500)
        if self.report is not None:
            self._render_report(self.report)

    def _open_developer_bili(self, _event: Any = None) -> None:
        if not self._launch_url(DEVELOPER_BILI_URL):
            self._set_toast("error", "无法调用默认浏览器打开洛雨烟云的 B 站主页。")
            if self.report is not None:
                self._render_report(self.report)

    def _open_skin_author_bili(self, _event: Any = None) -> None:
        if not self._launch_url(SKIN_AUTHOR_BILI_URL):
            self._set_toast("error", "无法调用默认浏览器打开闪电蘑菇的 B 站主页。")
            if self.report is not None:
                self._render_report(self.report)

    def _check_updates(self, _event: Any = None) -> None:
        self._start_update_check(manual=True)

    def _auto_check_updates(self) -> None:
        self._auto_update_job = None
        if self._update_checking:
            return
        self._start_update_check(manual=False)

    def _start_update_check(self, manual: bool) -> None:
        if self._update_checking:
            return
        self._update_check_manual = manual
        if not api_endpoint():
            self._finish_update_check(check_for_update(), None)
            return
        self._update_checking = True
        if manual:
            self._set_toast("info", "正在向开源仓库检查更新…", None)
            if self.report is not None:
                self._render_report(self.report)

        def worker() -> None:
            try:
                result = check_for_update()
            except BaseException as exc:
                self._update_results.put((None, exc))
            else:
                self._update_results.put((result, None))

        threading.Thread(target=worker, name="cursor-atlas-update", daemon=True).start()

    def _finish_update_check(self, result: UpdateResult | None, error: BaseException | None) -> None:
        self._update_checking = False
        if error is not None or result is None:
            self._update_result = UpdateResult("error", __version__, message=f"检查更新失败：{error}")
        else:
            self._update_result = result
        manual = self._update_check_manual
        if manual:
            kind = "success" if self._update_result.status == "update_available" else ("info" if self._update_result.status == "up_to_date" else "error")
            self._set_toast(kind, self._update_result.message, 6000)
            if self.report is not None:
                self._render_report(self.report)
        elif self.report is not None and self._nav == "settings":
            self._render_report(self.report)
        if self._update_result.status == "update_available":
            self._maybe_show_update_notice()

    def _maybe_show_update_notice(self) -> None:
        result = self._update_result
        if result is None or result.status != "update_available" or not result.latest_version:
            return
        if result.latest_version == self._update_notice_ack_version:
            return
        if self._update_dialog is not None:
            try:
                if self._update_dialog.top.winfo_exists():
                    self._update_dialog.top.lift()
                    return
            except tk.TclError:
                self._update_dialog = None
        if self._notice_dialog is not None:
            try:
                if self._notice_dialog.top.winfo_exists():
                    self.root.after(500, self._maybe_show_update_notice)
                    return
            except tk.TclError:
                self._notice_dialog = None
        self._update_dialog = UpdateNoticeDialog(self, result)

    def _acknowledge_update(self, version: str) -> None:
        self._update_notice_ack_version = str(version)
        self._save_prefs()

    def _open_update_target(self, _event: Any = None) -> None:
        result = self._update_result
        if result is not None and result.status == "update_available" and result.release_url.startswith(("https://", "http://")):
            if self._launch_url(result.release_url):
                self._acknowledge_update(result.latest_version)
        else:
            self._check_updates()

    def _ensure_cover(self, record: SchemeRecord) -> bool:
        if record.cover is not None:
            return True
        try:
            _attach_cover(record)
            record.preview_error = ""
            return True
        except (SourceReadError, CursorFormatError) as exc:
            record.preview_error = str(exc)
            return False

    def _record_by_uid(self, uid: str | None) -> SchemeRecord | None:
        if self.report is None or not uid:
            return None
        return next((r for r in self.report.all_records() if r.uid == uid), None)

    def _card_by_uid(self, uid: str | None) -> SkinCard | None:
        if self.report is None or not uid:
            return None
        return next((c for c in self.report.cards if c.uid == uid), None)

    def _selected_card(self) -> SkinCard | None:
        return self._card_by_uid(self._selected_card_uid)

    def _selected_record(self) -> SchemeRecord | None:
        return self._record_by_uid(self._selected_record_uid)

    def _fit_search_hint(self, entry_w: float, font: tuple[str, int, str]) -> str:
        """按输入框可用宽度挑选能完整显示的搜索提示文案。"""
        candidates = (self.SEARCH_HINT, "搜索皮肤…", "搜索…")
        try:
            for hint in candidates:
                if text_width(hint, font) + 4.0 <= entry_w:
                    return hint
        except tk.TclError:
            return self.SEARCH_HINT
        return candidates[-1]

    def _search_focus_in(self, _event: Any = None) -> None:
        if self._search_placeholder:
            self._search_placeholder = False
            self.search_entry.delete(0, "end")
            self.search_entry.configure(fg=self.theme.text)

    def _search_focus_out(self, _event: Any = None) -> None:
        if not self.search_entry.get().strip():
            self._search_placeholder = True
            self.search_entry.delete(0, "end")
            self.search_entry.insert(0, self._hint_text or self.SEARCH_HINT)
            self.search_entry.configure(fg=self.theme.faint)

    def _search_key(self, _event: Any = None) -> None:
        if self._search_placeholder:
            return
        value = self.search_entry.get().strip()
        if value != self._search_text:
            self._search_text = value
            self._grid_scroll = 0
            self._cancel_job("_search_job")
            self._search_job = self.root.after(140, self._render_search)

    def _render_search(self) -> None:
        self._search_job = None
        if self.report is not None:
            self._render_report(self.report)

    def _search_escape(self, _event: Any = None) -> None:
        self._search_text = ""
        self._search_placeholder = True
        self.search_entry.delete(0, "end")
        self.search_entry.insert(0, self._hint_text or self.SEARCH_HINT)
        self.search_entry.configure(fg=self.theme.faint)
        self.root.focus_set()
        if self.report is not None:
            self._render_report(self.report)

    def _preferred_record(self, card: SkinCard) -> SchemeRecord:
        """卡片默认成员：优先沿用用户上次选择的款式/档位，否则已应用成员或默认主方案。"""
        saved = self._record_by_uid(self._selected_variant.get(card.uid))
        if saved is not None and saved.uid in {m.uid for m in card.members}:
            return saved
        return card.active_member() or card.primary

    def _select_card(self, card_uid: str, record_uid: str | None = None) -> None:
        if self.report is None:
            return
        card = self._card_by_uid(card_uid)
        if card is None:
            return
        record = self._record_by_uid(record_uid) if record_uid else None
        if record is None or record.uid not in {m.uid for m in card.members}:
            record = self._preferred_record(card)
        changed = self._selected_card_uid != card.uid or self._selected_record_uid != record.uid
        self._selected_card_uid = card.uid
        self._selected_record_uid = record.uid
        self._selected_variant[card.uid] = record.uid
        if changed:
            self._drawer_enter = True
            self._tech_open = False
            self._drawer_scroll = 0
            self._drawer_max_scroll = 0
            self._cursor_size = current_cursor_size()
            self._cursor_size_preview = self._cursor_size
        self._close_popup()
        self._render_report(self.report)

    def _choose_member(self, card_uid: str, record_uid: str) -> None:
        """在卡片内部切换版本（动态/静态/纯指针）或档位（A–E），保持滚动位置。"""
        if self.report is None:
            return
        card = self._card_by_uid(card_uid)
        record = self._record_by_uid(record_uid)
        if card is None or record is None or record.uid not in {m.uid for m in card.members}:
            return
        if self._selected_record_uid == record.uid and self._selected_card_uid == card.uid:
            return
        same_card = self._selected_card_uid == card.uid
        if not same_card:
            self._drawer_enter = True
            self._tech_open = False
            self._drawer_scroll = 0
            self._drawer_max_scroll = 0
            self._cursor_size = current_cursor_size()
            self._cursor_size_preview = self._cursor_size
        self._selected_card_uid = card.uid
        self._selected_record_uid = record.uid
        self._selected_variant[card.uid] = record.uid
        self._hide_member_tooltip()
        self._ensure_cover(record)
        self._close_popup()
        self._sync_detail_with_member(card, record)
        self._render_report(self.report)

    def _sync_detail_with_member(self, card: SkinCard, record: SchemeRecord) -> None:
        detail = self._detail
        if detail is None or detail.record is None:
            return
        try:
            if not detail.window.winfo_exists():
                return
        except tk.TclError:
            return
        if detail.record.uid in {m.uid for m in card.members}:
            detail.show_record(record, self.theme)

    def _clear_selection(self) -> None:
        self._selected_card_uid = None
        self._selected_record_uid = None
        self._tech_open = False
        self._drawer_scroll = 0
        self._drawer_max_scroll = 0
        self._cancel_stage()
        if self.report is not None:
            self._render_report(self.report)

    def _open_recent(self, record: SchemeRecord) -> None:
        if self.report is None:
            return
        card = next((c for c in self.report.cards if any(m.uid == record.uid for m in c.members)), None)
        if card is not None:
            self._select_card(card.uid, record.uid)

    def _open_card_detail(self, card: SkinCard) -> None:
        record = self._record_by_uid(self._selected_variant.get(card.uid)) if self._selected_card_uid == card.uid else None
        if record is None or record.uid not in {m.uid for m in card.members}:
            record = self._preferred_record(card)
        self.open_detail(record)

    def _right_click_card(self, _event: Any, card_uid: str) -> None:
        if self.report is None or self._applying:
            return
        card = self._card_by_uid(card_uid)
        if card is None:
            return
        record = self._preferred_record(card)
        self._select_card(card.uid, record.uid)
        self.open_detail(record)

    def _set_nav(self, mode: str) -> None:
        if mode == "import":
            self._import_skins()
            return
        self._close_popup()
        self._nav = mode
        self._filter = "all"
        self._grid_scroll = 0
        self._selected_card_uid = None
        self._selected_record_uid = None
        self._tech_open = False
        self._drawer_scroll = 0
        self._drawer_max_scroll = 0
        self._cancel_stage()
        if self.report is not None:
            self._render_report(self.report)

    def _set_filter(self, key: str) -> None:
        self._filter = key
        self._grid_scroll = 0
        if self.report is not None:
            self._render_report(self.report)

    def _cycle_sort(self, _event: Any = None) -> None:
        order = ["recent", "name", "author"]
        self._sort = order[(order.index(self._sort) + 1) % len(order)]
        self._grid_scroll = 0
        if self.report is not None:
            self._render_report(self.report)

    def _set_scene(self, scene: str) -> None:
        if scene not in ("desktop", "document", "game") or scene == self._scene:
            return
        self._scene = scene
        self._save_prefs()
        if self.report is not None:
            self._render_report(self.report)

    def _set_font_percent(self, percent: Any) -> None:
        value = snap_font_percent(percent)
        if value == self._font_percent:
            return
        self._font_percent = value
        set_font_scale(value / 100.0)
        self._save_prefs()
        self._drawer_scroll = 0
        self._drawer_max_scroll = 0
        self._grid_scroll = 0
        self._grid_max_scroll = 0
        self.search_entry.configure(font=ui_font(11))
        if self.report is not None:
            self._render_report(self.report)
        self._sync_detail_window()

    def _open_font_dropdown(self, bx: float, by: float, bw: float, bh: float) -> None:
        self._close_popup()
        options = [(pct, f"{pct}%") for pct in FONT_PERCENT_OPTIONS]
        font = ui_font(11, "bold")
        row_h = max(36, font_metrics(font).metrics("linespace") + 14)
        height = 16 + row_h * len(options)
        root_x = self.canvas.winfo_rootx() + int(bx)
        root_y = self.canvas.winfo_rooty() + int(by + bh + 6)
        screen_h = self.root.winfo_screenheight()
        if root_y + height > screen_h - 8:
            root_y = max(8, self.canvas.winfo_rooty() + int(by) - height - 6)
        self._popup = DropdownMenu(
            self, root_x, root_y, int(bw), options, self._font_percent,
            self._set_font_percent, font=font, row_height=row_h,
        )

    def _snap_cursor_size(self, value: float) -> int:
        steps = max(1, (CURSOR_SIZE_MAX - CURSOR_SIZE_MIN) // CURSOR_SIZE_STEP)
        index = int(round((float(value) - CURSOR_SIZE_MIN) / CURSOR_SIZE_STEP))
        return CURSOR_SIZE_MIN + max(0, min(steps, index)) * CURSOR_SIZE_STEP

    def _set_cursor_size_preview(self, value: float, redraw_drawer: bool = True) -> None:
        if self._lock.locked:
            return
        snapped = self._snap_cursor_size(value)
        if snapped == self._cursor_size_preview:
            return
        self._cursor_size_preview = snapped
        if redraw_drawer:
            self._update_drawer_size_controls()
            if self._stage_bg is not None:
                self._compose_stage_frame()

    def _cursor_size_from_pointer(self, x: float) -> int:
        if self._size_track_x2 <= self._size_track_x1:
            return self._cursor_size_preview
        ratio = max(0.0, min(1.0, (float(x) - self._size_track_x1) / (self._size_track_x2 - self._size_track_x1)))
        return self._snap_cursor_size(CURSOR_SIZE_MIN + ratio * (CURSOR_SIZE_MAX - CURSOR_SIZE_MIN))

    def _drawer_size_press(self, event: Any) -> None:
        self._size_dragging = True
        self._set_cursor_size_preview(self._cursor_size_from_pointer(event.x))

    def _drawer_size_motion(self, event: Any) -> None:
        if self._size_dragging:
            self._set_cursor_size_preview(self._cursor_size_from_pointer(event.x))

    def _drawer_size_release(self, _event: Any = None) -> None:
        self._size_dragging = False
        if self.report is not None and self._selected_card_uid is not None:
            self._render_report(self.report)

    def _lock_current(self, record: SchemeRecord, cursor_size: int) -> None:
        try:
            current = read_active_cursors()
            if current.scheme_name != record.scheme_name:
                raise OSError(f"当前系统方案为 {current.scheme_name}，与所选 {record.scheme_name} 不一致")
            roles = {role: path for role, path in current.roles_existing.items() if path}
            if len(roles) != 17:
                raise OSError(f"当前方案只有 {len(roles)}/17 个角色，无法锁定")
            self._lock = save_lock(record.scheme_name, cursor_size, roles)
            try:
                register_startup_guard()
            except OSError as exc:
                self._lock_error = f"开机守护注册失败：{exc}"
                self._set_toast("error", f"已保存锁定，但系统登录守护注册失败：{exc}", 8000)
            else:
                self._lock_error = ""
                self._set_toast("success", f"已锁定 {record.scheme_name} · {cursor_size}px；休眠或重启后自动恢复", 6000)
            self._cursor_size = current_cursor_size()
            self._cursor_size_preview = self._cursor_size
        except (OSError, ValueError, KeyError) as exc:
            self._set_toast("error", f"锁定失败：{exc}", 7000)
        if self.report is not None:
            self._render_report(self.report)
        self._sync_detail_window()

    def _unlock_current(self) -> None:
        clear_lock()
        remove_startup_guard()
        self._lock = CursorLock()
        self._lock_error = ""
        self._cursor_size = current_cursor_size()
        self._cursor_size_preview = self._cursor_size
        self._set_toast("info", "已解除锁定，可以继续更换皮肤和调整大小。", 4500)
        if self.report is not None:
            self._render_report(self.report)
        self._sync_detail_window()

    def _toggle_lock_for(self, record: SchemeRecord, cursor_size: int | None = None) -> None:
        if self._applying:
            return
        if self._lock.locked:
            self._unlock_current()
            return
        target_size = self._cursor_size_preview if cursor_size is None else int(cursor_size)
        self._cursor_size = current_cursor_size()
        if record.is_active and target_size == self._cursor_size:
            self._lock_current(record, target_size)
            return
        self._lock_after_apply = (record.scheme_name, target_size)
        self.request_apply(record, target_size)

    def _toggle_current_lock_from_settings(self, _event: Any = None) -> None:
        if self._applying or self.report is None:
            return
        if self._lock.locked:
            self._unlock_current()
        else:
            self._cursor_size = current_cursor_size()
            self._lock_current(self.report.active, self._cursor_size)

    def _lock_watchdog(self) -> None:
        self._lock_watchdog_job = None
        if self._lock.locked and not self._applying and self._lock_after_apply is None:
            try:
                restored = enforce_if_locked(self._lock)
                if restored:
                    self._lock_error = ""
                    self._cursor_size = current_cursor_size()
                    self._cursor_size_preview = self._cursor_size
                    self._set_toast("success", f"检测到光标被系统重置，已恢复锁定：{self._lock.scheme_name} · {self._lock.cursor_size}px", 5000)
                    if self.report is not None:
                        self._render_report(self.report)
                    self._sync_detail_window()
            except BaseException as exc:
                if isinstance(exc, KeyboardInterrupt):
                    raise
                message = str(exc)
                if message != self._lock_error:
                    self._lock_error = message
                    self._set_toast("error", f"锁定恢复失败：{message}", 8000)
                    if self.report is not None:
                        self._render_report(self.report)
        if self.root.winfo_exists():
            self._lock_watchdog_job = self.root.after(1000, self._lock_watchdog)

    def _update_drawer_size_controls(self) -> None:
        if not self._drawer_size_items:
            return
        value = self._cursor_size_preview
        x = self._size_track_x1 + (value - CURSOR_SIZE_MIN) / (CURSOR_SIZE_MAX - CURSOR_SIZE_MIN) * (self._size_track_x2 - self._size_track_x1)
        c = self.canvas
        try:
            c.coords(self._drawer_size_items["fill"], self._size_track_x1 + 3, self._drawer_size_items["y"], max(self._size_track_x1 + 3, x), self._drawer_size_items["y"])
            c.coords(self._drawer_size_items["thumb"], x - 9, self._drawer_size_items["y"] - 9, x + 9, self._drawer_size_items["y"] + 9)
            c.itemconfigure(self._drawer_size_items["value"], text=f"{value} px")
        except (tk.TclError, KeyError):
            pass

    def _sync_detail_window(self) -> None:
        if self._detail is not None:
            try:
                if self._detail.window.winfo_exists():
                    self._detail.apply_theme(self.theme)
            except tk.TclError:
                pass

    def _open_workspace_folder(self, _event: Any = None) -> None:
        target = library_dir()
        try:
            target.mkdir(parents=True, exist_ok=True)
            os.startfile(str(target))
        except OSError as exc:
            self._set_toast("error", f"无法打开工作文件夹：{exc}")
            if self.report is not None:
                self._render_report(self.report)

    def _toggle_favorite(self, card: SkinCard) -> None:
        if card.family_key in self._favorites:
            self._favorites.remove(card.family_key)
            self._set_toast("info", f"已取消收藏 {card.title}")
        else:
            self._favorites.add(card.family_key)
            self._set_toast("success", f"已收藏 {card.title}")
        self._save_prefs()
        if self.report is not None:
            self._render_report(self.report)

    def _remember_recent(self, name: str) -> None:
        self._recent = [x for x in self._recent if x != name]
        self._recent.insert(0, name)
        self._recent = self._recent[:5]
        self._save_prefs()

    def _open_recent_menu(self, event: Any, record: SchemeRecord) -> None:
        self._close_popup()
        x = getattr(event, "x_root", self.root.winfo_pointerx())
        y = getattr(event, "y_root", self.root.winfo_pointery())
        items: list[tuple[Any, ...]] = [
            ("header", record.scheme_name, "仅整理最近使用历史，不改动原文件"),
            ("item", "删除记录（保留原文件）", lambda r=record: self._remove_recent_record(r), True),
        ]
        self._popup = ActionMenu(self, items, x, y, width=338)

    def _remove_recent_record(self, record: SchemeRecord) -> None:
        name = record.scheme_name
        updated = remove_recent_history(self._recent, name)
        if updated == self._recent:
            return
        self._recent = updated
        self._save_prefs()
        self._set_toast("info", f"已删除最近使用记录：{name} · 原文件保留", 5200)
        if self.report is not None:
            self._render_report(self.report)

    def _request_delete_card(self, card_uid: str, parent: tk.Misc | None = None) -> None:
        if self.report is None or self._applying:
            return
        card = self._card_by_uid(card_uid)
        if card is None:
            return
        dialog_parent = parent or self.root
        active = card.active_member() is not None
        if active and self._lock.locked:
            messagebox.showwarning("暂时无法删除", "当前正在使用的皮肤处于锁定状态。请先点击“解除锁定”，再删除这张卡片。", parent=dialog_parent)
            return
        try:
            plan = build_delete_plan(self.report, card_uid, self._source_roots)
        except (DeleteError, OSError, ValueError) as exc:
            messagebox.showerror("无法删除皮肤", f"没有找到可以安全删除的原始文件：\n{exc}", parent=dialog_parent)
            return
        if plan.is_empty:
            messagebox.showinfo("没有可删除的内容", f"《{plan.title}》没有可追溯的原始文件或应用副本。", parent=dialog_parent)
            return

        count = len(plan.originals)
        if count:
            summary = f"将把《{plan.title}》的 {count} 个原始皮肤文件/文件夹（{format_size(plan.original_bytes)}）移入回收站。"
        else:
            summary = f"《{plan.title}》的原始文件已经不存在，本次将清理残留的应用副本。"
        lines = [
            summary,
            "这会同时移除这张卡片的全部款式与档位，并清理它在收藏、最近使用和应用缓存中的记录。",
        ]
        if len(plan.affected_titles) > 1:
            others = "、".join(title for title in plan.affected_titles if title != plan.title)
            lines.append(f"同一原文件还关联其他卡片：{others}，它们也会一并消失。")
        if plan.missing:
            lines.append(f"另有 {len(plan.missing)} 个关联路径已经不存在。")
        if count:
            lines.append("")
            lines.append("原始位置：")
            for text in plan.originals[:4]:
                short = text if len(text) <= 92 else text[:42] + "…" + text[-47:]
                lines.append("• " + short)
            if count > 4:
                lines.append(f"• …以及其余 {count - 4} 个原始文件/文件夹")
        lines.append("")
        lines.append("原始文件会进入系统回收站，误删后可从回收站恢复。这不是仅删除图鉴记录。")
        if active:
            lines.append("该皮肤正在使用：删除前会先自动切换到另一套可用皮肤，避免系统光标失效。")
        if not messagebox.askyesno(
            "删除皮肤及原文件",
            "\n".join(lines),
            parent=dialog_parent,
            icon="warning",
            default=messagebox.NO,
        ):
            return
        self._perform_delete_card(card, plan, dialog_parent)

    def _switch_away_before_delete(self, card: SkinCard, plan: DeletePlan) -> str:
        """Apply another complete skin before the active skin's files are removed."""

        size = current_cursor_size()
        deleted = {name.casefold() for name in plan.scheme_names}
        failures: list[str] = []
        if self.report is not None:
            for other in self.report.cards:
                if other.uid == card.uid:
                    continue
                candidates = [other.primary, *other.members]
                seen: set[str] = set()
                for record in candidates:
                    if record.uid in seen or record.scheme_name.casefold() in deleted:
                        continue
                    seen.add(record.uid)
                    if not record.complete or record.primary.source.kind not in ("zip", "folder"):
                        continue
                    try:
                        apply_scheme(record, size)
                    except Exception as exc:
                        failures.append(f"{record.scheme_name}：{exc}")
                        continue
                    return record.scheme_name
        # If no catalogue skin can be used, the saved pre-application default
        # is a valid fallback only when it is not part of the card being removed.
        try:
            raw = json.loads(default_backup_path().read_text(encoding="utf-8"))
            backup_name = str(raw.get("values", {}).get("", ["", 0])[0])
        except (OSError, ValueError, TypeError, KeyError):
            backup_name = ""
        if backup_name and backup_name.casefold() not in deleted:
            try:
                restored = restore_default_backup()
            except Exception as exc:
                failures.append(f"默认备份：{exc}")
            else:
                if restored.casefold() not in deleted:
                    return restored
        detail = f"（最近一次尝试：{failures[-1]}）" if failures else ""
        raise DeleteError("没有其他可用的完整皮肤可自动切换，原文件未删除。请先应用或导入另一套皮肤后再试。" + detail)

    def _perform_delete_card(self, card: SkinCard, plan: DeletePlan, dialog_parent: tk.Misc) -> None:
        fallback_name = ""
        try:
            if card.active_member() is not None:
                fallback_name = self._switch_away_before_delete(card, plan)
            outcome = execute_delete_plan(plan)
        except Exception as exc:
            messagebox.showerror("删除未完成", f"删除《{plan.title}》时遇到问题：\n{exc}", parent=self.root if not dialog_parent.winfo_exists() else dialog_parent)
            if self.report is not None:
                self._render_report(self.report)
            return

        changed = bool(outcome.deleted_originals or outcome.removed_links or outcome.removed_derived_dirs)
        if outcome.failed:
            lines = [f"《{plan.title}》有 {len(outcome.failed)} 项没有删除成功："]
            for path, reason in outcome.failed[:4]:
                lines.append(f"• {Path(path).name}：{reason}")
            if len(outcome.failed) > 4:
                lines.append(f"• 其余 {len(outcome.failed) - 4} 项")
            lines.append("")
            lines.append("为保留可恢复性，应用不会在原始文件删除失败时清理它的镜像。请关闭占用文件的程序后重试。")
            messagebox.showwarning("部分内容未删除", "\n".join(lines), parent=self.root)
        else:
            self._recent = [name for name in self._recent if name not in set(plan.scheme_names)]
            self._favorites.discard(card.family_key)
            self._save_prefs()
            self._selected_card_uid = None
            self._selected_record_uid = None
            self._tech_open = False
            self._last_apply = None
            if self._detail is not None:
                try:
                    if self._detail.window.winfo_exists():
                        self._detail.close()
                except tk.TclError:
                    pass
            if fallback_name:
                self._cursor_size = current_cursor_size()
                self._cursor_size_preview = self._cursor_size
                suffix = f" · 已切换到 {fallback_name}"
            else:
                suffix = ""
            if outcome.deleted_originals:
                message = f"已删除《{plan.title}》及 {len(outcome.deleted_originals)} 个原始文件/文件夹（回收站可恢复）{suffix}"
            else:
                message = f"已清理《{plan.title}》的残留副本{suffix}"
            self._after_scan_toast = ("success", message, 7200)
        if changed or not outcome.failed:
            self.start_scan(list(self._source_roots) if self._source_roots else None, force=True)

    def _clear_recent(self) -> None:
        self._recent = []
        if self.report is not None:
            self._recent = [self.report.active.scheme_name]
        self._save_prefs()
        self._set_toast("info", "已清空最近使用")
        if self.report is not None:
            self._render_report(self.report)

    def _clear_favorites(self) -> None:
        self._favorites.clear()
        self._save_prefs()
        self._set_toast("info", "已清空收藏")
        if self.report is not None:
            self._render_report(self.report)

    def _open_folder(self, record: SchemeRecord) -> None:
        variant = record.primary
        target = variant.source.location if variant.source.kind in ("zip", "folder") else variant.roles.get("Arrow", "")
        if not target or not Path(target).exists():
            if record.copies:
                candidate = record.copies[0].variant.source.location
                target = candidate if Path(candidate).exists() else target
        if not target or not Path(target).exists():
            self._set_toast("error", "原文件已不存在，无法打开文件夹")
            self._render_report(self.report)
            return
        try:
            subprocess.Popen(["explorer.exe", "/select,", os.path.normpath(target)])
        except OSError as exc:
            self._set_toast("error", f"无法打开文件夹：{exc}")
            self._render_report(self.report)

    def _export_share(self, record: SchemeRecord) -> None:
        archive = ""
        if record.primary.source.kind == "zip" and Path(record.primary.source.location).is_file():
            archive = record.primary.source.location
        else:
            archive = next((c.variant.source.location for c in record.copies if c.variant.source.kind == "zip" and Path(c.variant.source.location).is_file()), "")
        if not archive:
            self._set_toast("error", "该方案没有可导出的原始 ZIP 包")
            self._render_report(self.report)
            return
        safe = "".join("_" if ch in '\\/:*?"<>|' else ch for ch in record.scheme_name)
        choice = filedialog.asksaveasfilename(parent=self.root, title="导出分享皮肤包", defaultextension=".zip", initialfile=f"{safe}.zip", filetypes=[("光标皮肤包", "*.zip")])
        if not choice:
            return
        try:
            if os.path.normcase(os.path.abspath(choice)) == os.path.normcase(os.path.abspath(archive)):
                self._set_toast("info", "目标位置就是原始皮肤包，无需重复导出")
            else:
                shutil.copyfile(archive, choice)
                self._set_toast("success", f"已导出分享：{Path(choice).name}")
        except OSError as exc:
            self._set_toast("error", f"导出失败：{exc}")
        self._render_report(self.report)

    def _import_skins(self) -> None:
        if self._applying:
            return
        downloads = Path.home() / "Downloads"
        initial = str(downloads) if downloads.is_dir() else str(Path.home())
        chosen = filedialog.askopenfilenames(parent=self.root, title="批量选择光标皮肤 ZIP（只读扫描）", initialdir=initial, filetypes=[("光标皮肤 ZIP", "*.zip")])
        if not chosen:
            return
        parents: list[str] = []
        for item in chosen:
            path = Path(item)
            if path.suffix.lower() != ".zip" or not path.is_file():
                continue
            parent = str(path.resolve().parent)
            if os.path.normcase(parent) not in {os.path.normcase(x) for x in parents}:
                parents.append(parent)
        if not parents:
            self._set_toast("error", "没有可导入的 ZIP 文件")
            self._render_report(self.report)
            return
        existing = list(self._source_roots) if self._source_roots else list(self._extra_roots)
        self._extra_roots = list(dict.fromkeys([*self._extra_roots, *parents]))
        self._save_prefs()
        roots = list(dict.fromkeys([*existing, *parents]))
        self.start_scan(roots)

    def _choose_directory(self, _event: Any = None) -> None:
        initial = self._source_roots[0] if self._source_roots else str(Path.home() / "Desktop")
        chosen = filedialog.askdirectory(parent=self.root, initialdir=initial, mustexist=True, title="选择只读扫描目录")
        if chosen:
            resolved = str(Path(chosen).resolve())
            # 记住手动选择的扫描目录，下次启动继续扫描它（替换旧的额外目录）。
            self._extra_roots = [resolved]
            self._save_prefs()
            self.start_scan([resolved])

    def request_apply(self, record: SchemeRecord, cursor_size: int | None = None) -> None:
        target_size = self._cursor_size if cursor_size is None else int(cursor_size)
        if self._lock.locked:
            self._set_toast("info", "当前样式与大小已锁定；请先点击“解除锁定”再更换。", 4500)
            if self.report is not None:
                self._render_report(self.report)
            return
        if self._applying or self.report is None or (record.is_active and target_size == self._cursor_size):
            return
        self._close_popup()
        self._applying = True
        self._apply_target = record.uid
        self._set_toast("info", f"正在应用 {record.scheme_name} · {target_size}px…", None)
        self._render_report(self.report)
        self._sync_detail_window()
        self._ensure_spinner()

        def worker() -> None:
            try:
                result = apply_scheme(record, target_size)
            except BaseException as exc:
                self._apply_results.put(("apply", None, exc))
            else:
                self._apply_results.put(("apply", result, None))

        threading.Thread(target=worker, name="cursor-atlas-apply", daemon=True).start()

    def _finish_apply(self, result: ApplyResult | None, error: BaseException | None) -> None:
        self._applying = False
        self._apply_target = ""
        self._stop_spinner()
        if self.report is None:
            return
        if error is not None or result is None:
            self._lock_after_apply = None
            self._cursor_size = current_cursor_size()
            self._cursor_size_preview = self._cursor_size
            self._set_toast("error", f"应用失败：{error}", 8000)
        elif result.already_active:
            self._lock_after_apply = None
            self._cursor_size = current_cursor_size()
            self._cursor_size_preview = self._cursor_size
            self._set_toast("info", result.message)
        elif result.applied is not None:
            applied = result.applied
            self._last_apply = result
            for record in self.report.all_records():
                record.is_active = record.uid == applied.uid
            self.report.active = applied
            card = next((c for c in self.report.cards if any(m.uid == applied.uid for m in c.members)), None)
            if card is not None:
                self._selected_card_uid = card.uid
                self._selected_record_uid = applied.uid
                self._selected_variant[card.uid] = applied.uid
                self._drawer_enter = True
                self._tech_open = False
            self._remember_recent(applied.scheme_name)
            self._cursor_size = current_cursor_size()
            self._cursor_size_preview = self._cursor_size
            self._set_toast("success", f"已切换为 {applied.scheme_name} · 鼠标大小 {self._cursor_size}px", 4800)
            if self._lock_after_apply is not None:
                pending_name, pending_size = self._lock_after_apply
                self._lock_after_apply = None
                if pending_name == applied.scheme_name and pending_size == self._cursor_size:
                    self._lock_current(applied, self._cursor_size)
                    return
        self._render_report(self.report)
        self._sync_detail_window()

    def undo_last_apply(self) -> None:
        if self._lock.locked:
            self._set_toast("info", "当前样式与大小已锁定；请先解除锁定。", 4500)
            if self.report is not None:
                self._render_report(self.report)
            return
        if self._applying or self.report is None or self._last_apply is None or self._last_apply.previous is None:
            return
        previous_result = self._last_apply
        previous_name = previous_result.previous.scheme_name
        self._applying = True
        self._apply_target = ""
        self._set_toast("info", f"正在恢复上一方案 {previous_name}…", None)
        self._render_report(self.report)
        self._sync_detail_window()
        self._ensure_spinner()

        def worker() -> None:
            try:
                undo_apply(previous_result)
            except BaseException as exc:
                self._apply_results.put(("undo", None, exc))
            else:
                self._apply_results.put(("undo", previous_result, None))

        threading.Thread(target=worker, name="cursor-atlas-undo", daemon=True).start()

    def _finish_undo(self, result: ApplyResult | None, error: BaseException | None) -> None:
        self._applying = False
        self._apply_target = ""
        self._stop_spinner()
        if self.report is None:
            return
        if error is not None or result is None or result.previous is None:
            self._cursor_size = current_cursor_size()
            self._cursor_size_preview = self._cursor_size
            self._set_toast("error", f"恢复失败：{error}", 8000)
        else:
            name = result.previous.scheme_name
            target = next((r for r in self.report.all_records() if r.scheme_name == name), None)
            if target is not None:
                for record in self.report.all_records():
                    record.is_active = record.uid == target.uid
                self.report.active = target
                card = next((c for c in self.report.cards if any(m.uid == target.uid for m in c.members)), None)
                if card is not None:
                    self._selected_card_uid = card.uid
                    self._selected_record_uid = target.uid
                    self._selected_variant[card.uid] = target.uid
                    self._drawer_enter = True
            self._last_apply = None
            self._remember_recent(name)
            self._cursor_size = current_cursor_size()
            self._cursor_size_preview = self._cursor_size
            self._set_toast("success", f"已恢复上一方案：{name}", 4500)
        self._render_report(self.report)
        self._sync_detail_window()

    def request_restore_default(self, _event: Any = None) -> None:
        if self._lock.locked:
            self._set_toast("info", "当前样式与大小已锁定；请先解除锁定，再恢复默认光标。", 4500)
            if self.report is not None:
                self._render_report(self.report)
            return
        if self._applying or self.report is None:
            return
        if not has_default_backup():
            self._set_toast("error", "尚未保存默认光标备份：请先应用一次皮肤；应用前会自动保存原始方案。", 7000)
            self._render_report(self.report)
            return
        self._close_popup()
        self._applying = True
        self._apply_target = ""
        self._set_toast("info", "正在恢复默认光标…", None)
        self._render_report(self.report)
        self._sync_detail_window()

        def worker() -> None:
            try:
                name = restore_default_backup()
            except BaseException as exc:
                self._apply_results.put(("default", None, exc))
            else:
                self._apply_results.put(("default", name, None))

        threading.Thread(target=worker, name="cursor-atlas-default", daemon=True).start()

    def _finish_restore_default(self, name: object, error: BaseException | None) -> None:
        self._applying = False
        self._apply_target = ""
        self._stop_spinner()
        if self.report is None:
            return
        if error is not None or not isinstance(name, str):
            self._cursor_size = current_cursor_size()
            self._cursor_size_preview = self._cursor_size
            self._set_toast("error", f"恢复默认失败：{error}", 8000)
        else:
            target = next((r for r in self.report.all_records() if r.scheme_name == name), None)
            if target is not None:
                for record in self.report.all_records():
                    record.is_active = record.uid == target.uid
                self.report.active = target
                card = next((c for c in self.report.cards if any(m.uid == target.uid for m in c.members)), None)
                if card is not None:
                    self._selected_card_uid = card.uid
                    self._selected_record_uid = target.uid
                    self._selected_variant[card.uid] = target.uid
                    self._drawer_enter = True
            self._last_apply = None
            self._remember_recent(name)
            self._cursor_size = current_cursor_size()
            self._cursor_size_preview = self._cursor_size
            self._set_toast("success", f"已恢复默认光标：{name}", 5000)
        self._render_report(self.report)
        self._sync_detail_window()

    def _stop_loading_animation(self) -> None:
        self._cancel_job("_loading_job")
        self._loading_arc_id = None
        self._loading_dots = []
        self._loading_timer_id = None

    def _loading_elapsed_text(self) -> str:
        started = getattr(self, "_loading_started", 0.0) or 0.0
        seconds = max(0, int(time.monotonic() - started)) if started > 0 else 0
        if seconds < 60:
            return f"已用时 {seconds} 秒"
        return f"已用时 {seconds // 60} 分 {seconds % 60:02d} 秒"

    def _loading_tick(self) -> None:
        self._loading_job = None
        try:
            if not self.root.winfo_exists():
                return
        except tk.TclError:
            return
        self._loading_tick_index = (self._loading_tick_index + 18) % 360
        if self._loading_arc_id is not None:
            try:
                self.canvas.itemconfigure(self._loading_arc_id, start=(90 - self._loading_tick_index) % 360)
            except tk.TclError:
                pass
        if self._loading_dots:
            active = (self._loading_tick_index // 18) % len(self._loading_dots)
            for index, item in enumerate(self._loading_dots):
                try:
                    self.canvas.itemconfigure(item, fill=self.theme.accent if index == active else self.theme.border_strong)
                except tk.TclError:
                    pass
        if self._loading_timer_id is not None:
            text = self._loading_elapsed_text()
            if text != self._loading_timer_text:
                self._loading_timer_text = text
                try:
                    self.canvas.itemconfigure(self._loading_timer_id, text=text)
                except tk.TclError:
                    pass
        try:
            self._loading_job = self.root.after(50, self._loading_tick)
        except tk.TclError:
            self._loading_job = None

    def _fit_loading_hint(self, max_width: float, font: tuple[str, int, str]) -> str:
        """按可用宽度挑选能完整显示的加载页副标题。"""
        try:
            for hint in LOADING_HINTS:
                if text_width(hint, font) <= max_width:
                    return hint
            return clip_text(LOADING_HINTS[-1], font, int(max_width))
        except tk.TclError:
            return LOADING_HINTS[0]

    def _draw_loading(self) -> None:
        self._stop_loading_animation()
        if not getattr(self, "_loading_started", 0.0):
            self._loading_started = time.monotonic()
        c, p = self.canvas, self.theme
        c.delete("all")
        c.configure(bg=p.bg)
        width = max(480, int(self.width))
        height = max(360, int(self.height))

        # 左上角品牌：图标外框随行高缩放，文字从外框右侧起排，二者始终留出间距。
        brand_font = ui_font(25, "bold")
        brand_ls = font_metrics(brand_font).metrics("linespace")
        box = max(42.0, round(brand_ls * 1.08))
        left = 48.0
        box_top = 30.0
        box_bottom = box_top + box
        rounded(c, left, box_top, left + box, box_bottom, max(12.0, box * 0.28), fill=p.accent, outline="", tags=("loading_logo",))
        draw_cursor_mark(
            c, left + box / 2, box_top + box / 2, box, p.logo_ink,
            tags=("loading_logo", "loading_logo_arrow"),
        )
        brand_gap = max(14.0, round(box * 0.34))
        c.create_text(left + box + brand_gap, (box_top + box_bottom) / 2, text="光标图鉴", font=brand_font, fill=p.text, anchor="w", tags=("loading_brand",))

        # 中部加载动画：转圈弧线 + 依次点亮的三颗圆点 + 每秒刷新的用时，
        # 三者都用 root.after 驱动，扫描在后台线程进行时界面仍持续刷新。
        title_font = ui_font(22, "bold")
        sub_font = ui_font(12)
        target_font = ui_font(11)
        timer_font = ui_font(10)
        title_ls = font_metrics(title_font).metrics("linespace")
        sub_ls = font_metrics(sub_font).metrics("linespace")
        target_ls = font_metrics(target_font).metrics("linespace")
        timer_ls = font_metrics(timer_font).metrics("linespace")
        spinner_d = max(48.0, min(116.0, round(title_ls * 1.35)))
        stroke = max(3.0, round(spinner_d * 0.075))
        dot_d = max(8.0, round(9.0 * _FONT_SCALE))
        dot_gap = max(10.0, round(dot_d * 0.95))
        gap_small = max(10.0, round(title_ls * 0.28))
        gap_mid = max(16.0, round(title_ls * 0.42))
        gap_large = max(20.0, round(title_ls * 0.52))
        dots_w = dot_d * 3 + dot_gap * 2
        total_h = spinner_d + gap_large + title_ls + gap_small + sub_ls + gap_small + target_ls + gap_mid + dot_d + gap_small + timer_ls
        block_top = max(box_bottom + gap_large, round((height - total_h) * 0.46))
        cx = width / 2
        max_text_w = max(200.0, width - 140.0)

        y = block_top
        pad = stroke / 2 + 1
        radius = spinner_d / 2 - pad
        cy = y + spinner_d / 2
        c.create_oval(cx - radius, cy - radius, cx + radius, cy + radius, outline=p.border_strong, width=stroke, tags=("loading_track",))
        arc_id = c.create_arc(cx - radius, cy - radius, cx + radius, cy + radius, start=90, extent=110, style="arc", outline=p.accent, width=stroke, tags=("loading_spinner",))
        y += spinner_d + gap_large

        c.create_text(cx, y + title_ls / 2, text=clip_text("正在整理皮肤图鉴…", title_font, int(max_text_w), middle=True), font=title_font, fill=p.text, anchor="center", tags=("loading_title",))
        y += title_ls + gap_small

        c.create_text(cx, y + sub_ls / 2, text=self._fit_loading_hint(max_text_w, sub_font), font=sub_font, fill=p.dim, anchor="center", tags=("loading_hint",))
        y += sub_ls + gap_small

        c.create_text(cx, y + target_ls / 2, text=clip_text(self._loading_target, target_font, int(min(920.0, max_text_w)), middle=True), font=target_font, fill=p.faint, anchor="center", tags=("loading_target",))
        y += target_ls + gap_mid

        dot_ids: list[int] = []
        dot_y = y + dot_d / 2
        for index in range(3):
            dx = cx - dots_w / 2 + index * (dot_d + dot_gap)
            dot_ids.append(c.create_oval(dx, dot_y - dot_d / 2, dx + dot_d, dot_y + dot_d / 2, fill=p.accent if index == 0 else p.border_strong, outline="", tags=("loading_dots",)))
        y += dot_d + gap_small

        timer_text = self._loading_elapsed_text()
        timer_id = c.create_text(cx, y + timer_ls / 2, text=timer_text, font=timer_font, fill=p.faint, anchor="center", tags=("loading_timer",))

        self._loading_arc_id = arc_id
        self._loading_dots = dot_ids
        self._loading_timer_id = timer_id
        self._loading_timer_text = timer_text
        self._loading_tick_index = 0
        try:
            self._loading_job = self.root.after(50, self._loading_tick)
        except tk.TclError:
            self._loading_job = None

    def _render_error(self, error: BaseException) -> None:
        self._stop_loading_animation()
        c, p = self.canvas, self.theme
        c.delete("all")
        c.configure(bg=p.bg)
        x, w = 120, min(760, self.width - 240)
        pad = 34.0
        title_font = ui_font(22, "bold")
        body_font = ui_font(13)
        btn_font = ui_font(12, "bold")
        y = 150.0 + pad
        first = c.create_text(x + pad, y, text="扫描没有完成", font=title_font, fill=p.warning, anchor="nw")
        box = c.bbox(first)
        y = (box[3] if box else y + font_metrics(title_font).metrics("linespace")) + 12
        item = c.create_text(x + pad, y, text=str(error) or error.__class__.__name__, font=body_font, fill=p.text, anchor="nw", width=w - pad * 2)
        box = c.bbox(item)
        y = (box[3] if box else y + font_metrics(body_font).metrics("linespace")) + 24
        btn_h = max(42.0, font_metrics(btn_font).metrics("linespace") + 18.0)
        btn_w = max(144.0, text_width("重新扫描", btn_font) + 48.0)
        rounded(c, x + pad, y, x + pad + btn_w, y + btn_h, btn_h / 2, fill=p.accent_dark, outline=p.accent_line, width=1, tags=("retry_scan",))
        c.create_text(x + pad + btn_w / 2, y + btn_h / 2, text="重新扫描", font=btn_font, fill=p.accent, tags=("retry_scan",))
        y += btn_h + 34
        panel = rounded(c, x, 150, x + w, y, 22, fill=p.panel, outline=p.border, width=1)
        c.tag_lower(panel, first)
        c.tag_bind("retry_scan", "<Button-1>", lambda _e: self.rescan())
        c.tag_bind("retry_scan", "<Enter>", lambda _e: c.configure(cursor="hand2"))
        c.tag_bind("retry_scan", "<Leave>", lambda _e: c.configure(cursor=""))

    def _visible_cards(self, report: CatalogReport) -> list[SkinCard]:
        cards = list(report.cards)
        if self._nav == "favorites":
            cards = [c for c in cards if c.family_key in self._favorites]
        elif self._nav == "recent":
            names = set(self._recent)
            cards = [c for c in cards if any(m.scheme_name in names for m in c.members)]
        if self._filter == "animated":
            cards = [c for c in cards if any(m.edition == "animated" for m in c.members)]
        elif self._filter == "static":
            cards = [c for c in cards if any(m.edition == "static" for m in c.members)]
        elif self._filter == "favorite":
            cards = [c for c in cards if c.family_key in self._favorites]
        elif self._filter.startswith("author:"):
            author = self._filter.split(":", 1)[1]
            cards = [c for c in cards if c.author == author]
        query = self._search_text.casefold().strip()
        if query:
            def matches(card: SkinCard) -> bool:
                parts = [card.title, card.author, card.series, card.family_key]
                for m in card.members:
                    parts.extend([m.scheme_name, m.variant_label, EDITION_LABELS.get(m.edition, ""), m.ratio])
                return query in " ".join(parts).casefold()
            cards = [c for c in cards if matches(c)]
        if self._sort == "name":
            cards.sort(key=lambda c: c.title.casefold())
        elif self._sort == "author":
            cards.sort(key=lambda c: (c.author.casefold(), c.title.casefold()))
        elif self._nav == "recent":
            order = {name: i for i, name in enumerate(self._recent)}
            cards.sort(key=lambda c: min((order.get(m.scheme_name, 999) for m in c.members), default=999))
        else:
            order = {name: i for i, name in enumerate(self._recent)}
            cards.sort(key=lambda c: min((order.get(m.scheme_name, 999) for m in c.members), default=999))
        return cards

    def _render_report(self, report: CatalogReport) -> None:
        if not self.root.winfo_exists():
            return
        c, p = self.canvas, self.theme
        self._cancel_stage()
        self._cancel_drawer_slide()
        self._stop_loading_animation()
        c.delete("all")
        c.configure(bg=p.bg)
        self._photos.clear()
        self._scroll_thumb_id = None
        self._grid_track_id = None
        self._drawer_thumb_id = None
        self._drawer_track_id = None
        self._hide_member_tooltip()
        self._search_window_id = None
        self._stage_image_id = None
        self._cta_text_id = None
        self._stage_pending = None
        if self._card_by_uid(self._selected_card_uid) is None:
            self._selected_card_uid = None
            self._selected_record_uid = None
        self._topbar_height = self._topbar_layout(report)["height"]
        self._draw_sidebar(report)

        if self._nav == "authors":
            self._draw_authors(report)
        elif self._nav == "settings":
            self._draw_settings(report)
        else:
            self._draw_grid(report)

        self._draw_drawer(report)
        self._draw_back_top_buttons()
        header_before = set(c.find_all())
        self._draw_topbar(report)
        for item in set(c.find_all()) - header_before:
            c.addtag_withtag("scroll_header", item)
        if self._grid_scroll and self._nav not in ("authors", "settings"):
            # Re-renders (selection, theme, resize, timer) must preserve the
            # same offset for the header as for the cards.
            c.move("scroll_header", 0, -self._grid_scroll)
        self._sync_search_entry_visibility()
        if self._selected_card_uid is not None and self._drawer_enter:
            c.move("drawer", 24, 0)
            self._drawer_slide_offset = 24
            self._drawer_enter = False
            self._drawer_slide_job = self.root.after(12, self._drawer_slide_tick)
        self._draw_statusbar(report)
        self._draw_toast()
        if self._selected_record_uid is not None:
            self._stage_idle_job = self.root.after(8, self._start_stage_animation)
        if self._applying:
            self._ensure_spinner()

    def _drawer_slide_tick(self) -> None:
        self._drawer_slide_job = None
        try:
            if self._drawer_slide_offset <= 0:
                return
            step = min(4, self._drawer_slide_offset)
            self.canvas.move("drawer", -step, 0)
            self._drawer_slide_offset -= step
            if self._drawer_slide_offset > 0:
                self._drawer_slide_job = self.root.after(12, self._drawer_slide_tick)
        except tk.TclError:
            pass

    def _draw_toast(self) -> None:
        if self._toast is None:
            return
        c, p = self.canvas, self.theme
        kind, message = self._toast
        if kind == "success":
            fg, bg, outline = p.green, p.green_dark, p.green
        elif kind == "error":
            fg, bg, outline = p.warning, p.float, p.warning
        else:
            fg, bg, outline = p.accent_text, p.accent_dark, p.accent_line
        font = ui_font(11, "bold")
        max_text_w = max(120, min(int(620 * _FONT_SCALE), self.width - self.sidebar_w - 80))
        text = clip_text(message, font, max_text_w - 40)
        width = text_width(text, font) + 56
        th = max(38.0, font_metrics(font).metrics("linespace") + 18.0)
        cx = self.sidebar_w + (self.width - self.sidebar_w) / 2
        y1 = self.viewport_bottom - th - 20
        rounded(c, cx - width / 2, y1, cx + width / 2, y1 + th, th / 2, fill=bg, outline=outline, width=1)
        c.create_text(cx, y1 + th / 2, text=("● " if kind != "info" else "◌ ") + text, font=font, fill=fg, anchor="center")

    def _draw_sidebar(self, report: CatalogReport) -> None:
        c, p = self.canvas, self.theme
        w = self.sidebar_w
        c.create_rectangle(0, 0, w, self.height, fill=p.panel_soft, outline="")
        c.create_line(w, 0, w, self.height, fill=p.border, width=1)
        title_font = ui_font(21, "bold")
        sub_font = ui_font(8, "bold", FONT_LATIN)
        title_ls = font_metrics(title_font).metrics("linespace")
        sub_ls = font_metrics(sub_font).metrics("linespace")
        title_center = 28 + title_ls / 2
        box_size = self._logo_box_size()
        box_x1 = 18.0
        box_y1 = title_center - box_size / 2
        box_x2, box_y2 = box_x1 + box_size, box_y1 + box_size
        rounded(c, box_x1, box_y1, box_x2, box_y2, 11 * box_size / 36.0, fill=p.accent, outline="", tags=("brand_logo",))
        draw_cursor_mark(
            c, (box_x1 + box_x2) / 2, (box_y1 + box_y2) / 2, box_size, p.logo_ink,
            tags=("brand_logo", "brand_logo_arrow"),
        )
        title_x = box_x2 + 12
        c.create_text(title_x, title_center, text="光标图鉴", font=title_font, fill=p.text, anchor="w")
        sub_center = title_center + title_ls / 2 + 4 + sub_ls / 2
        c.create_text(title_x + 1, sub_center, text="CURSOR ATLAS", font=sub_font, fill=p.faint, anchor="w")
        fav_count = sum(1 for card in report.cards if card.family_key in self._favorites)
        authors = {card.author for card in report.cards if card.author}
        nav_items = [
            ("all", "全部皮肤", len(report.cards)),
            ("recent", "最近使用", min(len(self._recent), 5)),
            ("authors", "主播 / 作者", len(authors)),
            ("favorites", "收藏", fav_count),
            ("import", "导入皮肤", None),
            ("settings", "设置", None),
        ]
        nav_font = ui_font(12, "bold")
        icon_size = nav_icon_size()
        icon_cx = 30 + icon_size / 2
        count_font = ui_font(10, "bold")
        nav_ls = font_metrics(nav_font).metrics("linespace")
        row_inner = max(42, nav_ls + 12)
        row_pitch = row_inner + 4
        label_x = self._nav_label_x()
        count_w = text_width("9999", count_font)
        label_max = max(30, int(w - 23 - count_w - 12 - label_x))
        y = max(106, int(sub_center + sub_ls / 2 + 18))
        for key, label, count in nav_items:
            tag = f"nav_{key}"
            active = self._nav == key
            mid = y + row_inner / 2
            shape = rounded(c, 12, y, w - 12, y + row_inner, 11, fill=p.accent_dark if active else p.panel_soft, outline="", tags=(tag,))
            if active:
                bar = max(9.0, min(row_inner * 0.3, 16.0))
                rounded(c, 12, mid - bar, 15, mid + bar, 1.5, fill=p.accent, outline="", tags=(tag,))
            icon_color = p.accent if active else p.dim
            draw_nav_icon(c, key, icon_cx, mid, icon_size, icon_color, tags=(tag, f"nav_icon_{key}"))
            c.create_text(label_x, mid, text=clip_text(label, nav_font, label_max), font=ui_font(12, "bold" if active else "normal"), fill=icon_color, anchor="w", tags=(tag, f"nav_label_{key}"))
            if count is not None:
                c.create_text(w - 23, mid, text=str(count), font=count_font, fill=p.accent if active else p.faint, anchor="e", tags=(tag,))
            c.tag_bind(tag, "<Button-1>", lambda _e, k=key: self._set_nav(k))
            c.tag_bind(tag, "<Enter>", lambda _e, s=shape, on=active: (c.itemconfigure(s, fill=p.accent_dark if on else p.panel_hover), c.configure(cursor="hand2")))
            c.tag_bind(tag, "<Leave>", lambda _e, s=shape, on=active: (c.itemconfigure(s, fill=p.accent_dark if on else p.panel_soft), c.configure(cursor="")))
            y += row_pitch
        y += 14
        recent_title_font = ui_font(9, "bold")
        recent_title_ls = font_metrics(recent_title_font).metrics("linespace")
        c.create_text(22, y + recent_title_ls / 2, text="最近使用", font=recent_title_font, fill=p.faint, anchor="w")
        y += recent_title_ls + 8
        records = []
        for name in self._recent:
            rec = next((r for r in report.all_records() if r.scheme_name == name), None)
            if rec is not None and rec.uid not in {x.uid for x in records}:
                records.append(rec)
        recent_font = ui_font(10)
        recent_ls = font_metrics(recent_font).metrics("linespace")
        recent_h = max(34, recent_ls + 14)
        cover_y_off = (recent_h - 26) / 2
        for rec in records[:5]:
            tag = f"recent_{rec.uid}"
            shape = rounded(c, 10, y, w - 10, y + recent_h, 9, fill=p.panel_soft, outline="", tags=(tag,))
            self._ensure_cover(rec)
            if rec.cover is not None:
                photo = make_tile_photo(rec.cover.image, 26, p, radius=7, padding=2)
                self._photos.append(photo)
                c.create_image(16, y + cover_y_off, image=photo, anchor="nw", tags=(tag,))
            else:
                rounded(c, 16, y + cover_y_off, 42, y + cover_y_off + 26, 7, fill=p.tile, outline="", tags=(tag,))
            c.create_text(50, y + recent_h / 2, text=clip_text(rec.scheme_name, recent_font, max(30, int(w - 70))), font=recent_font, fill=p.dim, anchor="w", tags=(tag,))
            c.tag_bind(tag, "<Button-1>", lambda _e, r=rec: self._open_recent(r))
            c.tag_bind(tag, "<Button-3>", lambda e, r=rec: self._open_recent_menu(e, r))
            c.tag_bind(tag, "<Enter>", lambda _e, s=shape: (c.itemconfigure(s, fill=p.panel_hover), c.configure(cursor="hand2")))
            c.tag_bind(tag, "<Leave>", lambda _e, s=shape: (c.itemconfigure(s, fill=p.panel_soft), c.configure(cursor="")))
            y += recent_h + 4
        footer_font = ui_font(9)
        footer_text = clip_text(f"v{__version__}  ·  本地皮肤管理器", footer_font, max(40, int(w - 16)))
        c.create_text(w / 2, self.height - 22, text=footer_text, font=footer_font, fill=p.faint, anchor="center")

    def _topbar_layout(self, report: CatalogReport | None) -> dict[str, Any]:
        x0, right = self.sidebar_w, self.width
        title_font = ui_font(21, "bold")
        ctrl_font = ui_font(11, "bold")
        chip_font = ui_font(10, "bold")
        search_font = ui_font(11)
        title_ls = font_metrics(title_font).metrics("linespace")
        ctrl_ls = font_metrics(ctrl_font).metrics("linespace")
        chip_ls = font_metrics(chip_font).metrics("linespace")
        search_ls = font_metrics(search_font).metrics("linespace")
        ctrl_h = max(38.0, ctrl_ls + 14.0)
        chip_h = max(32.0, chip_ls + 12.0)
        search_h = max(38.0, search_ls + 12.0)
        top_pad, bottom_pad = 23.0, 25.0
        row1_h = max(title_ls, ctrl_h, search_h)
        gap = 8.0
        titles = {"all": "全部皮肤", "recent": "最近使用", "authors": "主播 / 作者", "favorites": "我的收藏", "settings": "设置"}
        title = titles.get(self._nav, "全部皮肤")
        title_x = x0 + 24
        title_w = text_width(title, title_font)
        controls_y = top_pad + (row1_h - ctrl_h) / 2
        win_label = "▣ 窗口 ▾"
        theme_label = "☀ 日间" if self.theme_name == "dark" else "☾ 夜间"
        win_w = text_width(win_label, ctrl_font) + 30
        theme_w = text_width(theme_label, ctrl_font) + 30
        win_x = right - 18 - win_w
        theme_x = win_x - gap - theme_w
        controls: dict[str, tuple[float, float, float, float]] = {
            "window": (win_x, controls_y, win_w, ctrl_h),
            "theme": (theme_x, controls_y, theme_w, ctrl_h),
        }
        layout: dict[str, Any] = {
            "title": (title, title_x, top_pad + row1_h / 2, title_font),
            "controls": controls,
            "labels": {"window": win_label, "theme": theme_label},
            "fonts": {"chip": chip_font, "search": search_font},
            "search": None,
            "chips": [],
            "height": int(round(top_pad + row1_h + bottom_pad)),
        }
        if self._nav in ("authors", "settings"):
            return layout
        sort_label = {"recent": "最近使用", "name": "名称", "author": "作者"}[self._sort]
        sort_text = f"排序 · {sort_label} ▾"
        sort_font = ui_font(10, "bold")
        sort_h = max(36.0, font_metrics(sort_font).metrics("linespace") + 12.0)
        sort_w = text_width(sort_text, sort_font) + 26
        sort_x = theme_x - 10 - sort_w
        controls["sort"] = (sort_x, controls_y + (ctrl_h - sort_h) / 2, sort_w, sort_h)
        layout["labels"]["sort"] = sort_text
        layout["fonts"]["sort"] = sort_font
        filters = [("all", "全部"), ("animated", "动态"), ("static", "静态"), ("favorite", "收藏")]
        authors = list(dict.fromkeys(card.author for card in (report.cards if report is not None else []) if card.author))
        all_filters = filters + [(f"author:{author}", author) for author in authors]

        def chips_width(items: list[tuple[str, str]]) -> float:
            return sum(text_width(label, chip_font) + 24.0 for _, label in items) + 6.0 * max(0, len(items) - 1)

        def place_chips(items: list[tuple[str, str]], start_x: float, y: float) -> list[tuple[str, str, float, float, float, float]]:
            placed: list[tuple[str, str, float, float, float, float]] = []
            cur = start_x
            for key, label in items:
                w = text_width(label, chip_font) + 24.0
                placed.append((key, label, cur, y, w, chip_h))
                cur += w + 6.0
            return placed

        search_y = top_pad + (row1_h - search_h) / 2
        chip_y = top_pad + (row1_h - chip_h) / 2
        start_x = title_x + title_w + 18
        # 搜索框最小宽度要能完整容纳提示文字（含放大镜图标与左右留白），避免提示被裁切
        hint_chrome = max(10.0, min(15.0, search_h * 0.36)) + max(9.0, min(12.0, search_h * 0.3)) + 10.0 + 12.0 + 6.0
        hint_need = hint_chrome + text_width(self.SEARCH_HINT, search_font)
        search_min = max(132.0, hint_need)
        single_needed = start_x + search_min + 12 + chips_width(filters) + 10
        if single_needed <= sort_x - 12:
            available = sort_x - 12 - start_x
            selected = list(all_filters)
            search_cap = max(230.0, search_min)
            while True:
                candidate = min(search_cap, available - chips_width(selected) - 12)
                if candidate >= search_min or len(selected) <= 4:
                    break
                selected.pop()
            search_w = max(110.0, candidate)
            layout["search"] = (start_x, search_y, search_w, search_h)
            layout["chips"] = place_chips(selected, start_x + search_w + 10, chip_y)
            return layout
        row2_y = top_pad + row1_h + 10
        row2_h = max(search_h, chip_h)
        row2_x = x0 + 24
        avail_total = right - 18 - row2_x
        search_w = min(300.0, max(160.0, avail_total * 0.3))
        search_w = max(search_w, min(search_min, max(96.0, avail_total)))
        search_w = min(search_w, max(96.0, avail_total))
        selected = list(all_filters)
        while len(selected) > 4 and search_w + 12 + chips_width(selected) > avail_total:
            selected.pop()
        if search_w + 12 + chips_width(selected) > avail_total:
            search_w = max(110.0, avail_total - 12 - chips_width(selected))
        while len(selected) > 1 and search_w + 12 + chips_width(selected) > avail_total:
            selected.pop()
        search_w = max(96.0, min(search_w, avail_total))
        layout["search"] = (row2_x, row2_y + (row2_h - search_h) / 2, search_w, search_h)
        layout["chips"] = place_chips(selected, row2_x + search_w + 12, row2_y + (row2_h - chip_h) / 2)
        layout["height"] = int(round(row2_y + row2_h + 18))
        return layout

    def _draw_topbar(self, report: CatalogReport) -> None:
        c, p = self.canvas, self.theme
        layout = self._topbar_layout(report)
        self._topbar_height = layout["height"]
        x0, right = self.sidebar_w, self.width
        c.create_rectangle(x0, 0, right, self._topbar_height, fill=p.bg, outline="")
        c.create_line(x0, self._topbar_height, right, self._topbar_height, fill=p.border, width=1)
        title, title_x, title_y, title_font = layout["title"]
        c.create_text(title_x, title_y, text=title, font=title_font, fill=p.text, anchor="w")
        controls = layout["controls"]
        labels = layout["labels"]
        fonts = layout["fonts"]
        wx, wy, ww, wh = controls["window"]
        self._top_control(wx, wy, ww, wh, labels["window"], "window_button", self._show_menu)
        tx, ty, tw, th = controls["theme"]
        self._top_control(tx, ty, tw, th, labels["theme"], "theme_toggle", lambda _e: self.toggle_theme())
        if "sort" in controls:
            bx, by, bw, bh = controls["sort"]
            self._top_control(bx, by, bw, bh, labels["sort"], "sort_button", self._cycle_sort, fonts["sort"])
        search = layout["search"]
        if search is None:
            return
        sx, sy, sw, sh = search
        chip_font = fonts["chip"]
        search_font = fonts["search"]
        rounded(c, sx, sy, sx + sw, sy + sh, sh / 2, fill=p.panel, outline=p.border, width=1, tags=("search_box",))
        icon = max(9.0, min(12.0, sh * 0.3, sw * 0.22))
        ix = sx + max(10.0, min(15.0, sh * 0.36))
        iy = sy + sh / 2 - icon / 2 - 1
        c.create_oval(ix, iy, ix + icon, iy + icon, outline=p.faint, width=2, tags=("search_box",))
        c.create_line(ix + icon - 1, iy + icon - 1, ix + icon + 4, iy + icon + 4, fill=p.faint, width=2, tags=("search_box",))
        self.search_entry.configure(bg=p.panel, font=search_font, fg=p.faint if self._search_placeholder else p.text, insertbackground=p.text, selectbackground=p.accent, selectforeground=p.on_accent)
        entry_x = ix + icon + 10
        entry_w = max(32.0, sx + sw - entry_x - 12)
        entry_h = max(22.0, font_metrics(search_font).metrics("linespace") + 4)
        hint = self._fit_search_hint(entry_w, search_font)
        if hint != self._hint_text:
            self._hint_text = hint
            if self._search_placeholder:
                self.search_entry.delete(0, "end")
                self.search_entry.insert(0, hint)
                self.search_entry.configure(fg=p.faint)
        self._search_window_id = c.create_window(entry_x, sy + sh / 2, window=self.search_entry, width=entry_w, height=entry_h, anchor="w")
        c.tag_bind("search_box", "<Button-1>", lambda _e: self.search_entry.focus_set())
        c.tag_bind("search_box", "<Enter>", lambda _e: c.configure(cursor="xterm"))
        c.tag_bind("search_box", "<Leave>", lambda _e: c.configure(cursor=""))
        for key, label, fx, fy, fw, fh in layout["chips"]:
            active = self._filter == key
            tag = f"filter_{key}"
            shape = rounded(c, fx, fy, fx + fw, fy + fh, fh / 2, fill=p.accent if active else p.panel, outline=p.accent if active else p.border, width=1, tags=(tag,))
            c.create_text(fx + fw / 2, fy + fh / 2, text=clip_text(label, chip_font, int(fw - 12)), font=chip_font, fill=p.on_accent if active else p.dim, tags=(tag,))
            c.tag_bind(tag, "<Button-1>", lambda _e, k=key: self._set_filter(k))
            c.tag_bind(tag, "<Enter>", lambda _e, s=shape, on=active: (c.itemconfigure(s, fill=p.accent if on else p.panel_hover), c.configure(cursor="hand2")))
            c.tag_bind(tag, "<Leave>", lambda _e, s=shape, on=active: (c.itemconfigure(s, fill=p.accent if on else p.panel), c.configure(cursor="")))

    def _top_control(self, x: float, y: float, w: float, h: float, label: str, tag: str, callback: Any, font: tuple[str, int, str] | None = None) -> None:
        c, p = self.canvas, self.theme
        font = font or ui_font(11, "bold")
        shape = rounded(c, x, y, x + w, y + h, h / 2, fill=p.panel, outline=p.border, width=1, tags=(tag,))
        c.create_text(x + w / 2, y + h / 2, text=label, font=font, fill=p.dim, tags=(tag,))
        c.tag_bind(tag, "<Button-1>", callback)
        c.tag_bind(tag, "<Enter>", lambda _e, s=shape: (c.itemconfigure(s, fill=p.panel_hover, outline=p.accent_line), c.configure(cursor="hand2")))
        c.tag_bind(tag, "<Leave>", lambda _e, s=shape: (c.itemconfigure(s, fill=p.panel, outline=p.border), c.configure(cursor="")))

    def _card_metrics(self) -> tuple[int, int, int, int]:
        """返回卡片文本区的 (标题行高, 作者行高, 标签行高, 按钮高) 布局数据。"""
        title_ls = font_metrics(ui_font(17, "bold")).metrics("linespace")
        author_ls = font_metrics(ui_font(10)).metrics("linespace")
        tag_ls = font_metrics(ui_font(9, "bold")).metrics("linespace")
        apply_ls = font_metrics(ui_font(11, "bold")).metrics("linespace")
        tag_h = max(21, tag_ls + 8)
        apply_h = max(34, apply_ls + 14)
        return title_ls, author_ls, tag_h, apply_h

    def _grid_metrics(self, count: int) -> tuple[int, float, int, int, int]:
        min_card_w = 272 + 110 * (_FONT_SCALE - 1)
        cols = min(5, max(1, int((self.grid_w + self.GAP) // (min_card_w + self.GAP))))
        cols = min(cols, max(1, count))
        card_w = (self.grid_w - self.GAP * (cols - 1)) / cols
        thumb_w = int(card_w - 28)
        thumb_h = int(round(thumb_w * 0.62))
        title_ls, author_ls, tag_h, apply_h = self._card_metrics()
        card_h = thumb_h + 12 + title_ls + 3 + author_ls + 8 + tag_h + 14 + apply_h + 14
        rows = math.ceil(count / cols)
        return cols, card_w, thumb_h, card_h, rows

    def _draw_grid_item(self, card: SkinCard, x: float, y: float, card_w: float, thumb_h: int, card_h: int) -> None:
        c, p = self.canvas, self.theme
        selected = self._selected_card_uid == card.uid
        record = card.primary
        if selected:
            chosen = self._record_by_uid(self._selected_variant.get(card.uid)) or self._record_by_uid(self._selected_record_uid)
            if chosen is not None and chosen.uid in {m.uid for m in card.members}:
                record = chosen
        active = card.active_member() is not None
        uid = card.uid
        click_tag = f"card_{uid}"
        lift_tag = f"lift_{uid}"
        tags = ("grid", click_tag, lift_tag)
        outer_fill = p.green_dark if active else (p.accent_dark if selected else "")
        if outer_fill:
            rounded(c, x - 4, y - 4, x + card_w + 4, y + card_h + 4, 22, fill=outer_fill, outline="", tags=tags)
        outline = p.green if active else (p.accent if selected else p.border)
        shape = rounded(c, x, y, x + card_w, y + card_h, 19, fill=p.panel_hover if selected else p.panel, outline=outline, width=2 if (active or selected) else 1, tags=tags)
        self._ensure_cover(record)
        px, py = x + 14, y + 14
        thumb_w = int(card_w - 28)
        if record.cover is not None:
            photo = make_panel_photo(record.cover.image, thumb_w, thumb_h, p, radius=14, padding=10)
            self._photos.append(photo)
            c.create_image(px, py, image=photo, anchor="nw", tags=tags)
        else:
            rounded(c, px, py, px + thumb_w, py + thumb_h, 14, fill=p.tile, outline="", tags=tags)
            c.create_text(px + thumb_w / 2, py + thumb_h / 2, text="无法预览", font=ui_font(11, "bold"), fill=p.tile_ink, anchor="center", tags=tags)
        if active:
            pill(c, px + 10, py + 10, "● 使用中", ui_font(10, "bold"), "#062e23", "#7ff0c3", pad_x=10, pad_y=5, tags=tags)
        if card.family_key in self._favorites:
            c.create_text(px + thumb_w - 12, py + 12, text="★", font=ui_font(16, "bold"), fill="#ffcf70", anchor="ne", tags=tags)
        cx = x + card_w / 2
        right = x + card_w - 16
        title_ls, author_ls, tag_h, apply_h = self._card_metrics()
        title_y = py + thumb_h + 12
        title_font = ui_font(17, "bold")
        c.create_text(cx, title_y, text=clip_text(card.title, title_font, int(card_w - 32)), font=title_font, fill=p.text, anchor="n", tags=tags)
        author_font = ui_font(10)
        author_y = title_y + title_ls + 3
        author_text = card.author + (f" · {card.series}系列" if card.series else "")
        c.create_text(cx, author_y, text=clip_text(author_text, author_font, int(card_w - 32)), font=author_font, fill=p.dim, anchor="n", tags=tags)
        edition = EDITION_LABELS.get(record.edition, record.edition)
        tag_text = edition + (f" · {len(card.tiers)}档" if card.has_size_tiers else "")
        tag_font = ui_font(9, "bold")
        tw = text_width(tag_text, tag_font) + 20
        tag_y = author_y + author_ls + 8
        tag_bg = p.purple_dark if record.edition == "animated" else (p.accent_dark if record.edition == "static" else p.panel_hover)
        tag_fg = p.purple if record.edition == "animated" else (p.accent_text if record.edition == "static" else p.dim)
        rounded(c, cx - tw / 2, tag_y, cx + tw / 2, tag_y + tag_h, tag_h / 2, fill=tag_bg, outline="", tags=tags)
        c.create_text(cx, tag_y + tag_h / 2, text=tag_text, font=tag_font, fill=tag_fg, anchor="center", tags=tags)
        by = y + card_h - 14 - apply_h
        self._card_apply_button(record, x + 14, by, card_w - 28, apply_h, lift_tag)
        def enter(_e: Any) -> None:
            c.itemconfigure(shape, fill=p.panel_hover, outline=p.accent if not active else p.green, width=2)
        def leave(_e: Any) -> None:
            c.itemconfigure(shape, fill=p.panel_hover if selected else p.panel, outline=outline, width=2 if (active or selected) else 1)
        c.tag_bind(lift_tag, "<Enter>", enter)
        c.tag_bind(lift_tag, "<Leave>", leave)
        c.tag_bind(click_tag, "<Button-1>", lambda _e, cu=uid: self._select_card(cu))
        c.tag_bind(click_tag, "<Double-Button-1>", lambda _e, cd=card: self._open_card_detail(cd))
        c.tag_bind(click_tag, "<Button-3>", lambda e, cu=uid: self._right_click_card(e, cu))

    def _card_apply_button(self, record: SchemeRecord, x: float, y: float, width: float, height: float, lift_tag: str) -> None:
        c, p = self.canvas, self.theme
        tag = f"apply_{record.uid}"
        busy = self._applying and self._apply_target == record.uid
        if busy:
            label, fg, bg, outline = "◐ 正在应用中…", p.accent_text, p.accent_dark, p.accent_line
        elif record.is_active:
            label, fg, bg, outline = "正在使用", p.green, p.green_dark, p.green
        elif self._applying:
            label, fg, bg, outline = "请稍候…", p.faint, p.panel_hover, p.border
        else:
            label, fg, bg, outline = "应用", p.on_accent, p.accent, p.accent
        tags = (tag, lift_tag, "grid")
        shape = rounded(c, x, y, x + width, y + height, height / 2, fill=bg, outline=outline, width=1, tags=tags)
        c.create_text(x + width / 2, y + height / 2, text=label, font=ui_font(11, "bold"), fill=fg, tags=tags)
        if not record.is_active and not self._applying:
            c.tag_bind(tag, "<Button-1>", lambda _e, rec=record: self.request_apply(rec))
            c.tag_bind(tag, "<Enter>", lambda _e, s=shape: c.itemconfigure(s, outline=p.text, width=2))
            c.tag_bind(tag, "<Leave>", lambda _e, s=shape: c.itemconfigure(s, outline=outline, width=1))

    def _draw_grid(self, report: CatalogReport) -> None:
        c, p = self.canvas, self.theme
        visible = self._visible_cards(report)
        if not visible:
            message = "还没有收藏的皮肤" if self._nav == "favorites" else ("最近使用还是空的" if self._nav == "recent" else "没有找到匹配的皮肤")
            hint = "在右侧详情点击“收藏”，常用皮肤就会固定到这里。" if self._nav == "favorites" else "试试更换关键词、清除筛选，或导入更多 ZIP 皮肤包。"
            cx = self.main_x + self.main_w / 2
            cy = self.grid_top + (self.viewport_bottom - self.grid_top) / 2 - 30
            c.create_text(cx, cy, text=message, font=ui_font(18, "bold"), fill=p.text, anchor="center")
            c.create_text(cx, cy + 34, text=hint, font=ui_font(11), fill=p.dim, anchor="center")
            if self._search_text or self._filter != "all":
                rounded(c, cx - 72, cy + 62, cx + 72, cy + 98, 18, fill=p.accent_dark, outline=p.accent_line, width=1, tags=("clear_filters",))
                c.create_text(cx, cy + 80, text="清除搜索与筛选", font=ui_font(11, "bold"), fill=p.accent, tags=("clear_filters",))
                c.tag_bind("clear_filters", "<Button-1>", lambda _e: self._clear_search_filters())
            self._grid_scroll = 0
            self._grid_max_scroll = 0
            self._scroll_thumb_id = None
            self._grid_track_id = None
            return
        cols, card_w, thumb_h, card_h, rows = self._grid_metrics(len(visible))
        self._grid_cols = cols
        content_h = rows * card_h + (rows - 1) * self.GAP
        viewport_h = self.viewport_bottom - self.grid_top - 8
        self._grid_viewport_h = viewport_h
        self._grid_content_h = content_h
        self._grid_max_scroll = max(0, int(content_h - viewport_h + 12))
        self._grid_scroll = max(0, min(self._grid_scroll, self._grid_max_scroll))
        start_x = self.grid_x + (self.grid_w - (cols * card_w + (cols - 1) * self.GAP)) / 2
        y0 = self.grid_top + 2 - self._grid_scroll
        for index, card in enumerate(visible):
            row, col = divmod(index, cols)
            self._draw_grid_item(card, start_x + col * (card_w + self.GAP), y0 + row * (card_h + self.GAP), card_w, thumb_h, card_h)
        self._create_grid_scrollbar()

    def _clear_search_filters(self) -> None:
        self._filter = "all"
        self._search_text = ""
        self._search_placeholder = True
        self.search_entry.delete(0, "end")
        self.search_entry.insert(0, self._hint_text or self.SEARCH_HINT)
        self.search_entry.configure(fg=self.theme.faint)
        self._grid_scroll = 0
        if self.report is not None:
            self._render_report(self.report)

    def _draw_authors(self, report: CatalogReport) -> None:
        c, p = self.canvas, self.theme
        groups: dict[str, list[SkinCard]] = {}
        for card in report.cards:
            groups.setdefault(card.author or "未知作者", []).append(card)
        x, w = self.grid_x, self.grid_w
        head_font = ui_font(12, "bold")
        title_font = ui_font(18, "bold")
        sub_font = ui_font(11)
        link_font = ui_font(11, "bold")
        head_ls = font_metrics(head_font).metrics("linespace")
        title_ls = font_metrics(title_font).metrics("linespace")
        sub_ls = font_metrics(sub_font).metrics("linespace")
        thumb = 76.0
        text_h = title_ls + 6 + sub_ls
        card_h = max(112.0, 18 + thumb + 18, 20 + text_h + 20)
        head_h = head_ls + 16
        content_h = (head_h + len(groups) * (card_h + 14) - 14) if groups else head_h
        viewport_h = self.viewport_bottom - self.grid_top - 8
        max_scroll = max(0, int(content_h - viewport_h + 12))
        self._grid_content_h = content_h
        self._grid_viewport_h = viewport_h
        self._grid_max_scroll = max_scroll
        self._grid_scroll = max(0, min(self._grid_scroll, max_scroll))
        y = self.grid_top + 4 - self._grid_scroll
        c.create_text(x, y, text=clip_text("选择作者查看其全部皮肤", head_font, int(w)), font=head_font, fill=p.dim, anchor="nw", tags=("grid",))
        y += head_h
        link_text = "查看全部  →"
        link_w = text_width(link_text, link_font)
        arrow_w = text_width("→", link_font)
        avail_no_link = w - 112 - 22
        for index, (author, cards) in enumerate(groups.items()):
            title_need = min(avail_no_link, text_width(author, title_font) + 12)
            if avail_no_link - title_need >= link_w + 34:
                reserve_right, link_label = link_w + 34, link_text
            elif avail_no_link - title_need >= arrow_w + 24:
                reserve_right, link_label = arrow_w + 24, "→"
            else:
                reserve_right, link_label = 0.0, ""
            text_w = max(40.0, avail_no_link - reserve_right)
            tag = f"author_card_{index}"
            shape = rounded(c, x, y, x + w, y + card_h, 18, fill=p.panel, outline=p.border, width=1, tags=("grid", tag))
            first = cards[0]
            self._ensure_cover(first.primary)
            tile_y = y + (card_h - thumb) / 2
            if first.primary.cover is not None:
                photo = make_tile_photo(first.primary.cover.image, int(thumb), p, radius=18, padding=6)
                self._photos.append(photo)
                c.create_image(x + 18, tile_y, image=photo, anchor="nw", tags=("grid", tag))
            else:
                rounded(c, x + 18, tile_y, x + 18 + thumb, tile_y + thumb, 16, fill=p.tile, outline="", tags=("grid", tag))
            top = y + (card_h - text_h) / 2
            c.create_text(x + 112, top, text=clip_text(author, title_font, int(text_w)), font=title_font, fill=p.text, anchor="nw", tags=("grid", tag))
            schemes = sum(len(card.members) for card in cards)
            c.create_text(x + 112, top + title_ls + 6, text=clip_text(f"{len(cards)} 个皮肤系列  ·  {schemes} 个方案", sub_font, int(text_w)), font=sub_font, fill=p.dim, anchor="nw", tags=("grid", tag))
            if link_label:
                c.create_text(x + w - 24, y + card_h / 2, text=link_label, font=link_font, fill=p.accent, anchor="e", tags=("grid", tag))
            c.tag_bind(tag, "<Button-1>", lambda _e, a=author: self._open_author(a))
            c.tag_bind(tag, "<Enter>", lambda _e, s=shape: (c.itemconfigure(s, fill=p.panel_hover, outline=p.accent), c.configure(cursor="hand2")))
            c.tag_bind(tag, "<Leave>", lambda _e, s=shape: (c.itemconfigure(s, fill=p.panel, outline=p.border), c.configure(cursor="")))
            y += card_h + 14
        self._create_grid_scrollbar()

    def _open_author(self, author: str) -> None:
        self._nav = "all"
        self._filter = f"author:{author}"
        self._grid_scroll = 0
        self._selected_card_uid = None
        self._selected_record_uid = None
        if self.report is not None:
            self._render_report(self.report)

    def _draw_settings(self, report: CatalogReport) -> None:
        c, p = self.canvas, self.theme
        x, w = self.grid_x, min(self.grid_w, 720)
        top = self.grid_top + 4
        pad = 18
        title_font = ui_font(14, "bold")
        desc_font = ui_font(10)
        option_font = ui_font(11, "bold")
        title_ls = font_metrics(title_font).metrics("linespace")
        desc_ls = font_metrics(desc_font).metrics("linespace")
        option_ls = font_metrics(option_font).metrics("linespace")
        dd_h = max(40, option_ls + 18)
        desc_text = clip_text("范围 90%–250%，选择后立即生效并保留偏好。", desc_font, w - pad * 2)
        card_h = pad + title_ls + 6 + desc_ls + 12 + dd_h + pad
        update_title, update_desc, update_action = "检查更新", "以上游开源仓库的最新 Release 为唯一更新来源", self._check_updates
        if self._update_checking:
            update_title, update_desc, update_action = "正在检查更新…", "正在连接上游开源仓库", self._check_updates
        elif self._update_result is not None:
            result = self._update_result
            if result.status == "update_available":
                update_title, update_desc, update_action = f"发现新版本 v{result.latest_version} · 前往上游更新", f"当前 v{__version__} · 点击打开上游发布页下载新版", self._open_update_target
            elif result.status == "up_to_date":
                update_title, update_desc = f"当前已是最新版本 v{__version__}", f"上游检查完成 · {result.message}"
            elif result.status == "error":
                update_title, update_desc = "检查更新失败 · 点击重试", result.message
            else:
                update_title, update_desc = "检查更新（仓库地址待补充）", result.message
        repo_desc = repository_url() if repository_configured() else "仓库 URL 待补充：请在 project_info.py 配置上游地址"
        if self._lock.locked:
            lock_title, lock_desc = "解除鼠标锁定", f"已锁定 {self._lock.scheme_name} · {self._lock.cursor_size}px · 休眠/重启自动恢复"
        else:
            lock_title, lock_desc = "锁定当前鼠标样式与大小", f"当前 {self.report.active.scheme_name} · {current_cursor_size()}px · 重启与休眠后保持"
        actions = [
            (lock_title, lock_desc, self._toggle_current_lock_from_settings),
            (f"{DEVELOPER_NAME} · B 站主页", f"项目开发者 · UID {DEVELOPER_BILI_UID} · 点击前往空间", self._open_developer_bili),
            (f"{SKIN_AUTHOR_NAME} · B 站主页", f"皮肤来源作者 · UID {SKIN_AUTHOR_BILI_UID} · 点击前往空间", self._open_skin_author_bili),
            ("开源仓库 · 点个 Star ★", repo_desc, self._open_repository_link),
            (update_title, update_desc, update_action),
            ("切换为日间模式" if self.theme_name == "dark" else "切换为夜间模式", f"当前为{('夜间' if self.theme_name == 'dark' else '日间')}主题，仅重绘界面不重新扫描", lambda: self.toggle_theme()),
            ("切换为全屏显示" if self.view_mode == "half" else "切换为半屏显示", "只调整窗口形态和卡片列数，不重新读取注册表或皮肤文件", lambda: self.toggle_view()),
            ("打开素材工作文件夹", "查看已归纳的原始 ZIP、缓存与运行数据", self._open_workspace_folder),
            ("清空最近使用", f"当前记录 {len(self._recent)} 条；清空后仅保留正在使用的方案", self._clear_recent),
            ("清空收藏", f"当前收藏 {len(self._favorites)} 个系列", self._clear_favorites),
            ("恢复默认光标", "使用首次应用前保存的原始光标备份；没有备份时会明确提示", self.request_restore_default),
            ("重新扫描并重建缓存", "F5 · 重新识别素材，完成后刷新素材缓存", self.rescan),
            ("更换扫描目录", "Ctrl+O · 选择要归纳进工作文件夹的素材目录", self._choose_directory),
            ("导入皮肤 ZIP…", "批量选择 ZIP 归纳到素材工作文件夹", self._import_skins),
            ("关于光标图鉴", f"Cursor Atlas v{__version__} · 本地离线运行", self._show_about),
        ]
        section_font = ui_font(13, "bold")
        section_ls = font_metrics(section_font).metrics("linespace")
        act_title_font = ui_font(12, "bold")
        act_desc_font = ui_font(9)
        act_title_ls = font_metrics(act_title_font).metrics("linespace")
        act_desc_ls = font_metrics(act_desc_font).metrics("linespace")
        act_pad = 9
        act_h = max(56, act_pad * 2 + act_title_ls + 2 + act_desc_ls)
        content_h = card_h + 16 + section_ls + 10 + len(actions) * (act_h + 8)
        viewport_h = self.viewport_bottom - self.grid_top - 8
        max_scroll = max(0, int(content_h - viewport_h + 12))
        self._grid_content_h = content_h
        self._grid_viewport_h = viewport_h
        self._grid_max_scroll = max_scroll
        self._grid_scroll = max(0, min(self._grid_scroll, max_scroll))
        y = top - self._grid_scroll
        rounded(c, x, y, x + w, y + card_h, 16, fill=p.panel, outline=p.border, width=1, tags=("grid",))
        c.create_text(x + pad, y + pad + title_ls / 2, text="全局字体大小", font=title_font, fill=p.text, anchor="w", tags=("grid",))
        c.create_text(x + pad, y + pad + title_ls + 6, text=desc_text, font=desc_font, fill=p.dim, anchor="nw", tags=("grid",))
        dd_y = y + pad + title_ls + 6 + desc_ls + 12
        dd_x = x + pad
        dd_w = max(220, min(w - pad * 2, text_width("250%", option_font) + 120))
        dd_tag = "font_dropdown"
        shape = rounded(c, dd_x, dd_y, dd_x + dd_w, dd_y + dd_h, 12, fill=p.panel_hover, outline=p.border_strong, width=1, tags=("grid", dd_tag))
        c.create_text(dd_x + 16, dd_y + dd_h / 2, text=f"{self._font_percent}%", font=option_font, fill=p.text, anchor="w", tags=("grid", dd_tag))
        c.create_text(dd_x + dd_w - 16, dd_y + dd_h / 2, text="▾", font=option_font, fill=p.accent, anchor="e", tags=("grid", dd_tag))
        sample = f"12px → {int(round(12 * self._font_percent / 100))}px"
        if dd_x + dd_w + 16 + text_width(sample, desc_font) + pad <= x + w:
            c.create_text(x + w - pad, dd_y + dd_h / 2, text=sample, font=desc_font, fill=p.faint, anchor="e", tags=("grid",))
        self._font_dropdown_anchor = (dd_x, dd_y, dd_w, dd_h)
        c.tag_bind(dd_tag, "<Button-1>", lambda _e: self._open_font_dropdown(dd_x, dd_y, dd_w, dd_h))
        c.tag_bind(dd_tag, "<Enter>", lambda _e, s=shape: (c.itemconfigure(s, fill=p.panel, outline=p.accent), c.configure(cursor="hand2")))
        c.tag_bind(dd_tag, "<Leave>", lambda _e, s=shape: (c.itemconfigure(s, fill=p.panel_hover, outline=p.border_strong), c.configure(cursor="")))
        y += card_h + 16
        c.create_text(x, y, text="设置与数据", font=section_font, fill=p.dim, anchor="nw", tags=("grid",))
        y += section_ls + 10
        for index, (title, desc, callback) in enumerate(actions):
            tag = f"setact_{index}"
            shape = rounded(c, x, y, x + w, y + act_h, 14, fill=p.panel, outline=p.border, width=1, tags=("grid", tag))
            c.create_text(x + 18, y + act_pad, text=clip_text(title, act_title_font, w - 58), font=act_title_font, fill=p.text, anchor="nw", tags=("grid", tag))
            c.create_text(x + 18, y + act_pad + act_title_ls + 2, text=clip_text(desc, act_desc_font, w - 70), font=act_desc_font, fill=p.dim, anchor="nw", tags=("grid", tag))
            c.create_text(x + w - 20, y + act_h / 2, text="›", font=ui_font(20, "bold"), fill=p.faint, anchor="e", tags=("grid", tag))
            c.tag_bind(tag, "<Button-1>", lambda _e, fn=callback: fn())
            c.tag_bind(tag, "<Enter>", lambda _e, s=shape: (c.itemconfigure(s, fill=p.panel_hover, outline=p.accent_line), c.configure(cursor="hand2")))
            c.tag_bind(tag, "<Leave>", lambda _e, s=shape: (c.itemconfigure(s, fill=p.panel, outline=p.border), c.configure(cursor="")))
            y += act_h + 8
        self._create_grid_scrollbar()

    def _draw_statusbar(self, report: CatalogReport) -> None:
        c, p = self.canvas, self.theme
        y = self.height - self.STATUS_H
        x0 = self.sidebar_w
        c.create_rectangle(x0, y, self.width, self.height, fill=p.panel_soft, outline="")
        c.create_line(x0, y, self.width, y, fill=p.border, width=1)
        state = "应用中…" if self._applying else "就绪"
        s = report.stats
        cache_note = " · 缓存命中" if getattr(report, "cache_hit", False) else ""
        text = f"已扫描 {s.cards} 个皮肤系列 · {s.schemes_recognized} 个方案 · 上次更新 {self._scan_time} · {state}{cache_note}"
        c.create_text(x0 + 18, y + 16, text=clip_text(text, ui_font(10), self.width - x0 - 170), font=ui_font(10), fill=p.dim, anchor="w", tags=("status_toggle",))
        label = ("收起诊断  ▾" if self._tech_open else "扫描诊断  ▴")
        c.create_text(self.width - 18, y + 16, text=label, font=ui_font(10, "bold"), fill=p.accent, anchor="e", tags=("status_toggle",))
        c.tag_bind("status_toggle", "<Button-1>", lambda _e: self._toggle_tech_from_status())
        c.tag_bind("status_toggle", "<Enter>", lambda _e: c.configure(cursor="hand2"))
        c.tag_bind("status_toggle", "<Leave>", lambda _e: c.configure(cursor=""))
        if self._tech_open:
            self._draw_diagnostics(report)

    def _toggle_tech_from_status(self) -> None:
        self._tech_open = not self._tech_open
        if self.report is not None:
            self._render_report(self.report)

    def _draw_diagnostics(self, report: CatalogReport) -> None:
        c, p = self.canvas, self.theme
        s = report.stats
        width = min(max(820, int(round(820 * (1 + 0.55 * (_FONT_SCALE - 1))))), max(320, self.width - self.sidebar_w - 40))
        x = self.width - 20 - width
        inner_w = width - 34
        mono_font = ui_font(9, "normal", FONT_MONO)
        lines = []
        lines.append("扫描目录")
        for root in report.scanned_roots:
            lines.append("  " + clip_text(root, mono_font, width - 210, middle=True))
        lines.append(f"ZIP 总数 {s.zips_seen}  ·  实际检查 {s.zips_inspected}  ·  忽略无光标/工具包 {s.ignored_non_cursor_zips}")
        lines.append(f"光标归档 {s.cursor_archives}  ·  逻辑方案 {s.schemes_recognized}  ·  归并重复副本 {s.copies_collapsed}  ·  耗时 {s.elapsed_ms / 1000:.2f}s")
        mode = "缓存命中（复用上次识别结果）" if getattr(report, "cache_hit", False) else "已重新识别并刷新缓存"
        lines.append(f"本次启动：{mode}  ·  工作区同步 {getattr(report, 'workspace_sync_ms', 0.0):.0f}ms  ·  读取索引 {getattr(report, 'cache_lookup_ms', 0.0):.0f}ms")
        lines.append("工作文件夹：" + clip_text(str(workspace_dir()), ui_font(9), width - 110, middle=True))
        lines.append(f"原始归档 {getattr(report, 'library_archives', 0)} 个  ·  首次归纳新建 {getattr(report, 'library_created', 0)}  ·  复用 {getattr(report, 'library_reused', 0)}  ·  字体 {self._font_percent}%")
        lines.append(f"当前视图：{self._nav}  ·  筛选：{self._filter}  ·  搜索：{self._search_text or '—'}  ·  排序：{self._sort}")
        lines.append("模式：外部素材只读；工作文件夹以硬链接归纳原始 ZIP，不重复占用磁盘；应用仅写运行数据与 HKCU。")
        if report.notices:
            lines.append(f"解析失败/跳过 {len(report.notices)} 条")
            for notice in report.notices[:4]:
                lines.append("  " + clip_text(notice.message, ui_font(9), width - 70, middle=True))
        else:
            lines.append("校验日志：当前没有解析失败或跳过记录；全部识别方案均为 17/17 可读角色。")
        title_font = ui_font(12, "bold")
        title_ls = font_metrics(title_font).metrics("linespace")
        body_font = ui_font(9)
        body_ls = font_metrics(body_font).metrics("linespace")
        pad = 16
        title_gap = 8
        line_h = max(20, body_ls + 4)
        h = pad * 2 + title_ls + title_gap + len(lines) * line_h
        y2 = self.height - self.STATUS_H - 8
        y1 = y2 - h
        rounded(c, x, y1, x + width, y2, 14, fill=p.float, outline=p.border_strong, width=1, tags=("diag",))
        c.create_text(x + pad, y1 + pad, text="扫描与校验日志", font=title_font, fill=p.text, anchor="nw", tags=("diag",))
        ty = y1 + pad + title_ls + title_gap
        for i, line in enumerate(lines):
            color = p.accent_text if i == 0 or line == "扫描目录" else p.dim
            font = ui_font(10, "bold") if line == "扫描目录" else body_font
            text = clip_text(line, font, inner_w)
            c.create_text(x + pad, ty, text=text, font=font, fill=color, anchor="nw", tags=("diag",))
            ty += line_h

    def _draw_drawer(self, report: CatalogReport) -> None:
        c, p = self.canvas, self.theme
        x0, y0 = self.drawer_x, self.topbar_h
        y1 = self.viewport_bottom
        c.create_rectangle(x0, y0, self.width, y1, fill=p.float, outline="")
        c.create_line(x0, y0, x0, y1, fill=p.border, width=1)
        self._drawer_thumb_id = None
        self._drawer_track_id = None
        card = self._selected_card()
        record = self._selected_record()
        if card is None or record is None:
            self._drawer_scroll = 0
            self._drawer_max_scroll = 0
            self._drawer_content_h = 0
            self._drawer_viewport_h = y1 - y0
            self._draw_empty_drawer(x0, y0, y1)
            return
        self._ensure_cover(record)
        self._drawer_scroll = max(0, min(self._drawer_scroll, self._drawer_max_scroll))
        before = set(c.find_all())
        content_bottom = self._draw_drawer_detail(card, record, x0, y0 - self._drawer_scroll, y1)
        for item in set(c.find_all()) - before:
            c.addtag_withtag("drawer", item)
        viewport_h = y1 - y0
        content_h = content_bottom - y0
        self._drawer_viewport_h = viewport_h
        self._drawer_content_h = content_h
        self._drawer_max_scroll = max(0, int(content_h - viewport_h + 16))
        if self._drawer_scroll > self._drawer_max_scroll:
            shift = self._drawer_scroll - self._drawer_max_scroll
            self._drawer_scroll = self._drawer_max_scroll
            c.move("drawer", 0, shift)
        if self._drawer_max_scroll > 0:
            tx = x0 + 2
            self._drawer_track_id = c.create_rectangle(tx, y0, tx + 12, y1, fill=p.float, outline="", tags=("drawer_scrollbar_track",))
            xb = x0 + 5
            self._drawer_thumb_id = c.create_rectangle(xb, y0 + 8, xb + 6, y0 + 48, fill=p.border_strong, outline="", tags=("drawer_scrollbar",))
            for tag in ("drawer_scrollbar_track", "drawer_scrollbar"):
                c.tag_bind(tag, "<Button-1>", self._drawer_scrollbar_press)
                c.tag_bind(tag, "<B1-Motion>", self._drawer_scrollbar_motion)
                c.tag_bind(tag, "<ButtonRelease-1>", self._drawer_scrollbar_release)
            c.tag_bind("drawer_scrollbar", "<Enter>", self._drawer_scrollbar_enter)
            c.tag_bind("drawer_scrollbar", "<Leave>", self._drawer_scrollbar_leave)
            self._position_drawer_scrollbar()

    def _draw_empty_drawer(self, x0: float, y0: float, y1: float) -> None:
        c, p = self.canvas, self.theme
        cx = x0 + self.drawer_w / 2
        cy = y0 + (y1 - y0) * 0.38
        r = 46.0
        c.create_oval(cx - r, cy - r, cx + r, cy + r, fill=p.accent_dark, outline=p.accent_line, width=1, tags=("empty_ring",))
        draw_cursor_mark(c, cx, cy, 2 * r, p.accent, height_ratio=44.6 / 92.0, tags=("empty_arrow",))
        title_font = ui_font(15, "bold")
        desc_font = ui_font(10)
        title_ls = font_metrics(title_font).metrics("linespace")
        desc_ls = font_metrics(desc_font).metrics("linespace")
        max_w = max(60, self.drawer_w - 48)
        title = clip_text("选择一张皮肤查看详情", title_font, max_w)
        desc = clip_text("单击卡片在这里预览，双击直接打开 17 个状态", desc_font, max_w)
        title_cy = cy + r + 20 + title_ls / 2
        c.create_text(cx, title_cy, text=title, font=title_font, fill=p.text, anchor="center", tags=("empty_title",))
        c.create_text(cx, title_cy + title_ls / 2 + 10 + desc_ls / 2, text=desc, font=desc_font, fill=p.dim, anchor="center", tags=("empty_desc",))

    def _draw_drawer_detail(self, card: SkinCard, record: SchemeRecord, x0: int, base: float, y1: int) -> float:
        c, p = self.canvas, self.theme
        self._drawer_size_items = {}
        ix = x0 + 20
        sw = self.drawer_w - 40
        y = base + 18
        sh = int(sw * 0.62)
        rounded(c, ix, y, ix + sw, y + sh, 20, fill=p.panel, outline="")
        self._stage_image_id = c.create_image(ix, y, anchor="nw")
        self._stage_pending = (record, ix, y, sw, sh)
        close_font = ui_font(14, "bold")
        close_size = max(26.0, font_metrics(close_font).metrics("linespace") + 2.0)
        close_x = ix + sw - 13
        close_y = y + 12 + close_size / 2
        rounded(c, close_x - close_size / 2, close_y - close_size / 2, close_x + close_size / 2, close_y + close_size / 2, close_size / 2, fill="#1B2639", outline="")
        c.create_text(close_x, close_y, text="×", font=close_font, fill="#EAF2FF", tags=("drawer_close",))
        c.tag_bind("drawer_close", "<Button-1>", lambda _e: self._clear_selection())
        c.tag_bind("drawer_close", "<Enter>", lambda _e: c.configure(cursor="hand2"))
        c.tag_bind("drawer_close", "<Leave>", lambda _e: c.configure(cursor=""))
        scene_font = ui_font(9, "bold")
        pill(c, ix + 12, y + 12, {"desktop": "桌面预览", "document": "文档预览", "game": "游戏预览"}[self._scene], scene_font, "#EAF2FF", "#1B2639", pad_x=10, pad_y=5)
        tabs = [("desktop", "桌面"), ("document", "文档"), ("game", "游戏")]
        tab_font = ui_font(9, "bold")
        tab_ls = font_metrics(tab_font).metrics("linespace")
        tab_h = max(30.0, tab_ls + 12.0)
        total = sum(text_width(label, tab_font) + 22 for _, label in tabs) + 4
        tx = ix + (sw - total) / 2
        ty = y + sh - 8 - tab_h
        rounded(c, tx, ty, tx + total, ty + tab_h, tab_h / 2, fill="#1B2639", outline="#33445E", width=1)
        cur = tx + 3
        for key, label in tabs:
            tw = text_width(label, tab_font) + 22
            tag = f"scene_{key}"
            active = self._scene == key
            if active:
                rounded(c, cur, ty + 3, cur + tw - 2, ty + tab_h - 3, (tab_h - 6) / 2, fill=p.accent, outline="", tags=(tag,))
            c.create_text(cur + (tw - 2) / 2, ty + tab_h / 2, text=label, font=tab_font, fill=p.on_accent if active else "#C7D4E8", tags=(tag,))
            c.tag_bind(tag, "<Button-1>", lambda _e, k=key: self._set_scene(k))
            if not active:
                c.tag_bind(tag, "<Enter>", lambda _e: c.configure(cursor="hand2"))
                c.tag_bind(tag, "<Leave>", lambda _e: c.configure(cursor=""))
            cur += tw
        y += sh + 14
        y = self._draw_drawer_size_control(ix, y, sw) + 14
        title_font = ui_font(22, "bold")
        title_ls = font_metrics(title_font).metrics("linespace")
        c.create_text(ix, y, text=clip_text(card.title, title_font, sw), font=title_font, fill=p.text, anchor="nw")
        y += title_ls + 2
        sub_font = ui_font(11)
        sub_ls = font_metrics(sub_font).metrics("linespace")
        c.create_text(ix, y, text=clip_text(record.scheme_name, sub_font, sw), font=sub_font, fill=p.dim, anchor="nw")
        y += sub_ls + 8
        pill_font = ui_font(10, "bold")
        pill_ls = font_metrics(pill_font).metrics("linespace")
        pill_h = pill_ls + 10
        edition = EDITION_LABELS.get(record.edition, record.edition)
        pills: list[tuple[str, str, str]] = []
        if record.is_active:
            pills.append(("● 正在使用", p.green, p.green_dark))
        elif edition:
            pills.append((edition, p.accent_text, p.accent_dark))
        if record.ratio:
            pills.append((f"{record.ratio} 档", p.purple, p.purple_dark))
        if record.is_active and edition:
            pills.append((edition, p.accent_text, p.accent_dark))
        row_y = y
        px = ix
        for label_, fg_, bg_ in pills:
            pw = text_width(label_, pill_font) + 22
            if px > ix and px + pw > ix + sw:
                px = ix
                row_y += pill_h + 6
            rounded(c, px, row_y, px + pw, row_y + pill_h, pill_h / 2, fill=bg_, outline="")
            c.create_text(px + pw / 2, row_y + pill_h / 2, text=clip_text(label_, pill_font, int(sw - 16)), font=pill_font, fill=fg_, anchor="center")
            px += pw + 7
        y = row_y + pill_h + 10
        if len(card.members) > 1:
            before_members = set(c.find_all())
            bottom = draw_member_selector(
                c, p, card, record, ix, y, sw, self._choose_member,
                prefix="drawer_member", heading="切换版本 / 档位", tags=("drawer_member_selector",),
                on_hover=self._member_hover, on_leave=self._member_leave,
            )
            if bottom > y:
                for item in set(c.find_all()) - before_members:
                    c.addtag_withtag("drawer_member_selector", item)
                y = bottom + 12
        cover = record.cover
        version = edition
        if record.ratio:
            version += f" · {record.ratio} 档"
        if record.variant_label:
            version += f" · {record.variant_label}"
        if cover is not None:
            sizes = cover.embedded_sizes
            rng = f"{sizes[0]}–{sizes[-1]}px" if len(sizes) > 1 else f"{sizes[-1]}px"
            size_text = f"内嵌 {rng} · {cover.frame_count} 帧" if cover.animated else f"内嵌 {rng} · 单帧静态"
        else:
            size_text = "预览不可用"
        status_text = "当前正在使用" if record.is_active else ("正在应用…" if self._applying and self._apply_target == record.uid else ("其他操作进行中" if self._applying else "可立即应用"))
        rows = [
            ("作者", card.author or "未知"),
            ("系列", card.series or card.title),
            ("版本", version),
            ("尺寸", size_text),
            ("状态", status_text),
        ]
        label_font = ui_font(10)
        label_ls = font_metrics(label_font).metrics("linespace")
        label_w = max(
            max(text_width(name, label_font) for name, _ in rows),
            text_width("状态", ui_font(11, "bold")),
        ) + 14
        value_w = max(40.0, sw - label_w)
        for label_, value in rows:
            value_font = ui_font(11, "bold" if label_ == "状态" else "normal")
            value_ls = font_metrics(value_font).metrics("linespace")
            color = p.green if label_ == "状态" and record.is_active else (p.warning if label_ == "状态" and self._applying else p.text)
            c.create_text(ix, y, text=label_, font=label_font, fill=p.faint, anchor="nw")
            item = c.create_text(ix + label_w, y, text=value, font=value_font, fill=color, anchor="nw", width=value_w)
            bbox = c.bbox(item)
            row_h = max(value_ls, (bbox[3] - bbox[1]) if bbox else value_ls, label_ls)
            y += row_h + 6
        y += 4
        cta_font = ui_font(13, "bold")
        cta_h = max(48.0, font_metrics(cta_font).metrics("linespace") + 20.0)
        self._draw_drawer_cta(record, ix, y, sw, cta_h)
        y += cta_h + 12
        lock_font = ui_font(11, "bold")
        lock_h = max(40.0, font_metrics(lock_font).metrics("linespace") + 16.0)
        self._draw_drawer_lock(record, ix, y, sw, lock_h)
        y += lock_h + 10
        act_font = ui_font(9, "bold")
        act_h = max(34.0, font_metrics(act_font).metrics("linespace") + 14.0)
        y = self._draw_drawer_actions(card, record, ix, y, sw, act_h) + 12
        del_font = ui_font(11, "bold")
        del_h = max(40.0, font_metrics(del_font).metrics("linespace") + 16.0)
        self._draw_drawer_delete(card, ix, y, sw, del_h)
        y += del_h + 12
        if has_default_backup():
            restore_font = ui_font(11, "bold")
            restore_ls = font_metrics(restore_font).metrics("linespace")
            c.create_text(ix, y, text=clip_text("↺ 恢复默认光标", restore_font, sw), font=restore_font, fill=p.warning, anchor="nw", tags=("default_restore",))
            c.tag_bind("default_restore", "<Button-1>", self.request_restore_default)
            c.tag_bind("default_restore", "<Enter>", lambda _e: c.configure(cursor="hand2"))
            c.tag_bind("default_restore", "<Leave>", lambda _e: c.configure(cursor=""))
            y += restore_ls + 8
        y += 4
        c.create_line(ix, y, ix + sw, y, fill=p.border, width=1)
        y += 12
        tech_font = ui_font(11, "bold")
        tech_ls = font_metrics(tech_font).metrics("linespace")
        tech_label = ("▾ " if self._tech_open else "▸ ") + "技术详情"
        c.create_text(ix, y, text=tech_label, font=tech_font, fill=p.dim, anchor="nw", tags=("tech_toggle",))
        hint_font = ui_font(9)
        hint_ls = font_metrics(hint_font).metrics("linespace")
        hint = "路径 · 指纹 · ZIP（排错用）"
        hint_x = ix + text_width(tech_label, tech_font) + 14
        hint_avail = ix + sw - hint_x
        if hint_avail >= 60:
            c.create_text(ix + sw, y + max(0.0, (tech_ls - hint_ls) / 2), text=clip_text(hint, hint_font, int(hint_avail)), font=hint_font, fill=p.faint, anchor="ne")
        c.tag_bind("tech_toggle", "<Button-1>", lambda _e: self._toggle_drawer_tech())
        c.tag_bind("tech_toggle", "<Enter>", lambda _e: c.configure(cursor="hand2"))
        c.tag_bind("tech_toggle", "<Leave>", lambda _e: c.configure(cursor=""))
        y += tech_ls + 10
        if self._tech_open:
            y = self._draw_technical_details(record, ix, y, sw)
        return y + 14

    def _draw_drawer_size_control(self, x: float, y: float, w: float) -> float:
        c, p = self.canvas, self.theme
        title_font = ui_font(11, "bold")
        value_font = ui_font(13, "bold")
        title_ls = font_metrics(title_font).metrics("linespace")
        value_ls = font_metrics(value_font).metrics("linespace")
        row_h = max(title_ls, value_ls)
        row_top = 8.0
        track_y = y + row_top + row_h + 21.0
        h = row_top + row_h + 21.0 + 9.0 + 14.0
        rounded(c, x, y, x + w, y + h, 14, fill=p.panel, outline=p.border, width=1)
        c.create_text(x + 14, y + row_top + row_h / 2, text="鼠标大小", font=title_font, fill=p.text, anchor="w")
        value_id = c.create_text(x + w - 14, y + row_top + row_h / 2, text=f"{self._cursor_size_preview} px", font=value_font, fill=p.accent, anchor="e")
        tx1, tx2 = x + 20, x + w - 20
        self._size_track_x1, self._size_track_x2 = tx1, tx2
        tag = "drawer_size_slider"
        c.create_line(tx1, track_y, tx2, track_y, width=6, capstyle="round", fill=p.border_strong, tags=(tag,))
        px = tx1 + (self._cursor_size_preview - CURSOR_SIZE_MIN) / (CURSOR_SIZE_MAX - CURSOR_SIZE_MIN) * (tx2 - tx1)
        fill_id = c.create_line(tx1 + 3, track_y, max(tx1 + 3, px), track_y, width=6, capstyle="round", fill=p.accent, tags=(tag,))
        thumb_id = c.create_oval(px - 9, track_y - 9, px + 9, track_y + 9, fill=p.text, outline=p.accent, width=2, tags=(tag,))
        c.tag_bind(tag, "<Button-1>", self._drawer_size_press)
        c.tag_bind(tag, "<B1-Motion>", self._drawer_size_motion)
        c.tag_bind(tag, "<ButtonRelease-1>", self._drawer_size_release)
        self._drawer_size_items = {"fill": fill_id, "thumb": thumb_id, "value": value_id, "y": track_y}
        return y + h

    def _toggle_drawer_tech(self) -> None:
        self._tech_open = not self._tech_open
        if self.report is not None:
            self._render_report(self.report)

    def _draw_drawer_cta(self, record: SchemeRecord, x: float, y: float, w: float, h: float) -> None:
        c, p = self.canvas, self.theme
        tag = f"drawer_apply_{record.uid}"
        busy = self._applying and self._apply_target == record.uid
        if busy:
            label, fg, bg, outline = "◐ 正在应用中…", p.accent_text, p.accent_dark, p.accent_line
        elif self._lock.locked and not record.is_active:
            label, fg, bg, outline = "已锁定当前样式 · 请先解锁", p.green, p.green_dark, p.green
        elif record.is_active and self._cursor_size_preview == self._cursor_size:
            label, fg, bg, outline = "✓ 正在使用中", p.green, p.green_dark, p.green
        elif self._applying:
            label, fg, bg, outline = "请稍候…", p.faint, p.panel_hover, p.border
        else:
            label, fg, bg, outline = ("应用大小" if record.is_active else "应用此皮肤") + f" · {self._cursor_size_preview}px", p.on_accent, p.accent, p.accent
        shape = rounded(c, x, y, x + w, y + h, h / 2, fill=bg, outline=outline, width=1, tags=(tag,))
        cta_font = ui_font(13, "bold")
        self._cta_text_id = c.create_text(x + w / 2, y + h / 2, text=clip_text(label, cta_font, int(w - 24)), font=cta_font, fill=fg, tags=(tag,))
        if (not record.is_active or self._cursor_size_preview != self._cursor_size) and not self._applying and not self._lock.locked:
            c.tag_bind(tag, "<Button-1>", lambda _e, rec=record: self.request_apply(rec, self._cursor_size_preview))
            c.tag_bind(tag, "<Enter>", lambda _e, s=shape: (c.itemconfigure(s, outline=p.text, width=2), c.configure(cursor="hand2")))
            c.tag_bind(tag, "<Leave>", lambda _e, s=shape: (c.itemconfigure(s, outline=outline, width=1), c.configure(cursor="")))

    def _draw_drawer_lock(self, record: SchemeRecord, x: float, y: float, w: float, h: float) -> None:
        c, p = self.canvas, self.theme
        tag = "drawer_lock"
        locked = self._lock.locked
        if self._applying:
            label, fg, bg, outline = "请稍候…", p.faint, p.panel_hover, p.border
        elif locked:
            label, fg, bg, outline = f"已锁定 {self._lock.cursor_size}px · 点击解锁", p.green, p.green_dark, p.green
        else:
            label, fg, bg, outline = "锁定当前样式与大小 · 重启后保持", p.accent_text, p.accent_dark, p.accent_line
        shape = rounded(c, x, y, x + w, y + h, h / 2, fill=bg, outline=outline, width=1, tags=(tag,))
        c.create_text(x + w / 2, y + h / 2, text=clip_text(label, ui_font(11, "bold"), int(w - 24)), font=ui_font(11, "bold"), fill=fg, tags=(tag,))
        if not self._applying:
            c.tag_bind(tag, "<Button-1>", lambda _e, rec=record: self._toggle_lock_for(rec, self._cursor_size_preview))
            c.tag_bind(tag, "<Enter>", lambda _e, s=shape: (c.itemconfigure(s, outline=p.text, width=2), c.configure(cursor="hand2")))
            c.tag_bind(tag, "<Leave>", lambda _e, s=shape, o=outline: (c.itemconfigure(s, outline=o, width=1), c.configure(cursor="")))

    def _draw_drawer_actions(self, card: SkinCard, record: SchemeRecord, x: float, y: float, w: float, h: float) -> float:
        c, p = self.canvas, self.theme
        gap = 6.0
        fav = card.family_key in self._favorites
        items = [
            ("fav_" + card.uid, "★ 已收藏" if fav else "☆ 收藏", self._toggle_favorite, (card,), p.purple if fav else p.dim, p.purple_dark if fav else p.panel, p.purple if fav else p.border),
            ("states_" + record.uid, "17 状态", self.open_detail, (record,), p.dim, p.panel, p.border),
            ("folder_" + record.uid, "文件夹", self._open_folder, (record,), p.dim, p.panel, p.border),
            ("export_" + record.uid, "导出分享", self._export_share, (record,), p.dim, p.panel, p.border),
        ]
        label_font = ui_font(9, "bold")
        need = max(text_width(label, label_font) for _, label, *_ in items) + 14
        cols = 4 if (w - gap * 3) / 4 >= need else 2
        bw = (w - gap * (cols - 1)) / cols
        for i, (tag, label, callback, args, fg, bg, outline) in enumerate(items):
            row, col = divmod(i, cols)
            bx = x + col * (bw + gap)
            by = y + row * (h + gap)
            shape = rounded(c, bx, by, bx + bw, by + h, min(17.0, h / 2), fill=bg, outline=outline, width=1, tags=(tag,))
            c.create_text(bx + bw / 2, by + h / 2, text=clip_text(label, label_font, int(bw - 10)), font=label_font, fill=fg, tags=(tag,))
            c.tag_bind(tag, "<Button-1>", lambda _e, fn=callback, a=args: fn(*a))
            c.tag_bind(tag, "<Enter>", lambda _e, s=shape: (c.itemconfigure(s, outline=p.accent_line), c.configure(cursor="hand2")))
            c.tag_bind(tag, "<Leave>", lambda _e, s=shape, o=outline: (c.itemconfigure(s, outline=o), c.configure(cursor="")))
        rows = math.ceil(len(items) / cols)
        return y + rows * h + (rows - 1) * gap

    def _draw_drawer_delete(self, card: SkinCard, x: float, y: float, w: float, h: float) -> None:
        c, p = self.canvas, self.theme
        danger, danger_bg, danger_line = danger_colors(p)
        tag = f"drawer_delete_{card.uid}"
        label = "删除皮肤及原文件"
        if self._applying:
            label, danger, danger_bg, danger_line = "操作进行中…", p.faint, p.panel_hover, p.border
        font = ui_font(11, "bold")
        shape = rounded(c, x, y, x + w, y + h, h / 2, fill=danger_bg, outline=danger_line, width=1, tags=(tag,))
        c.create_text(x + 16, y + h / 2, text="●", font=ui_font(9, "bold"), fill=danger, anchor="w", tags=(tag,))
        c.create_text(x + w / 2 + 7, y + h / 2, text=clip_text(label, font, int(w - 48)), font=font, fill=danger, anchor="center", tags=(tag,))
        if not self._applying:
            c.tag_bind(tag, "<Button-1>", lambda _e, cu=card.uid: self._request_delete_card(cu))
            c.tag_bind(tag, "<Enter>", lambda _e, s=shape, fg=danger, bg=danger_bg: (c.itemconfigure(s, fill=bg, outline=fg, width=2), c.configure(cursor="hand2")))
            c.tag_bind(tag, "<Leave>", lambda _e, s=shape, ol=danger_line, bg=danger_bg: (c.itemconfigure(s, fill=bg, outline=ol, width=1), c.configure(cursor="")))

    def _draw_technical_details(self, record: SchemeRecord, x: float, y: float, w: float) -> float:
        c, p = self.canvas, self.theme
        v = record.primary
        src_kind = {"zip": "ZIP 归档", "folder": "文件夹", "registry": "当前 HKCU"}.get(v.source.kind, v.source.kind)
        digest = (v.digest[:36] + "…") if len(v.digest) > 36 else (v.digest or "未计算")
        fingerprint_kind = "逐角色 SHA-256 清单" if v.file_hashes else "CRC/大小清单摘要"
        rows = [
            ("方案名", record.scheme_name),
            ("来源", f"{src_kind} · {v.source.describe()}"),
            ("绝对位置", v.source.location or "（注册表多目录）"),
            ("ZIP 成员目录", v.source.member_prefix or "—"),
            ("角色声明", f"{v.roles_found}/17 · {EDITION_LABELS.get(record.edition, record.edition)}" + (f" · {record.ratio} 档" if record.ratio else "")),
            ("默认映射", f"Arrow → {v.roles.get('Arrow', '—').replace(chr(92), '/').rsplit('/', 1)[-1]}"),
            ("内容指纹", digest),
            ("指纹类型", fingerprint_kind),
            ("同款副本", f"{len(record.copies)} 个归档已归并" if record.copies else "无"),
        ]
        label_font = ui_font(9, "bold")
        value_font = ui_font(9)
        label_ls = font_metrics(label_font).metrics("linespace")
        label_w = max(46.0, max(text_width(label, label_font) for label, _ in rows) + 10.0)
        value_w = max(40.0, w - label_w)
        for label, value in rows:
            c.create_text(x, y, text=label, font=label_font, fill=p.faint, anchor="nw")
            item = c.create_text(x + label_w, y, text=value, font=value_font if not value.isascii() else ui_font(9, "normal", FONT_MONO), fill=p.dim, anchor="nw", width=value_w)
            bbox = c.bbox(item)
            y += max(label_ls, (bbox[3] - bbox[1]) if bbox else label_ls) + 6
        return y

    def _stage_frames_for(self, record: SchemeRecord) -> tuple[list[Image.Image], Any]:
        cached = self._anim_cache.get(record.uid)
        if cached is not None:
            return cached
        data = read_variant_bytes(record.primary, "Arrow")
        frames, parsed = load_animation(data, target_width=192)
        if len(self._anim_cache) >= 8:
            self._anim_cache.pop(next(iter(self._anim_cache)))
        self._anim_cache[record.uid] = (frames, parsed)
        return frames, parsed

    def _start_stage_animation(self) -> None:
        self._stage_idle_job = None
        pending = self._stage_pending
        if pending is None or self._stage_image_id is None or self.report is None:
            return
        record, x, y, w, h = pending
        if record.uid != self._selected_record_uid:
            return
        self._cancel_job("_stage_job")
        try:
            frames, parsed = self._stage_frames_for(record)
            key = (self.theme_name, self._scene, w, h)
            bg = self._scene_cache.get(key)
            if bg is None:
                bg = render_scene(self.theme_name, self._scene, w, h, radius=20)
                self._scene_cache[key] = bg
            self._stage_frames = frames
            self._stage_bg = bg
            self._stage_geom = (x, y, w, h)
            self._stage_tick = 0
            self._stage_parsed = parsed
            self._compose_stage_frame()
            self._stage_job = self.root.after(75, self._advance_stage_animation)
        except (SourceReadError, CursorFormatError, tk.TclError):
            pass

    def _compose_stage_frame(self) -> None:
        if self._stage_bg is None or self._stage_geom is None or self._stage_image_id is None or not self._stage_frames:
            return
        x, y, w, h = self._stage_geom
        count = len(self._stage_frames)
        delay = max(40.0, float(getattr(self._stage_parsed, "frame_delay_ms", 83.0) or 83.0))
        fi = int(self._stage_tick * 75 / delay) % count if count > 1 else 0
        disp = int(round(h * 0.35 * self._cursor_size_preview / CURSOR_SIZE_MIN))
        disp = max(36, min(h - 18, disp))
        frame = self._stage_frames[fi]
        if frame.width != disp:
            frame = frame.resize((disp, disp), Image.Resampling.LANCZOS)
        t = (self._stage_tick * 0.075 / 5.6) % 1.0
        phase = t * 2
        p = phase if phase <= 1 else 2 - phase
        p = p * p * (3 - 2 * p)
        margin = 14
        cx = margin + p * (w - disp - margin * 2)
        cy = (h - disp) / 2 + math.sin(t * 2 * math.pi) * max(0.0, (h - disp) / 2 - 4)
        comp = self._stage_bg.copy()
        comp.alpha_composite(frame, (int(cx), int(cy)))
        self._stage_photo = ImageTk.PhotoImage(comp)
        self.canvas.itemconfigure(self._stage_image_id, image=self._stage_photo)

    def _advance_stage_animation(self) -> None:
        self._stage_job = None
        if self._stage_image_id is None or self._stage_bg is None:
            return
        try:
            self._stage_tick += 1
            self._compose_stage_frame()
            self._stage_job = self.root.after(75, self._advance_stage_animation)
        except tk.TclError:
            pass

    def open_detail(self, record: SchemeRecord) -> None:
        self._close_popup()
        self._ensure_cover(record)
        if self._detail is not None:
            try:
                if self._detail.window.winfo_exists():
                    self._detail.show_record(record, self.theme)
                    self._detail.window.lift()
                    return
            except tk.TclError:
                pass
        self._detail = DetailWindow(self.root, record, self.theme, self.width, self.height, self)


def run_gui(initial_scan: str | None = None, theme_name: str | None = None, view_mode: str = "half", initial_action: str = "") -> int:
    from .instance import InstanceServer, acquire_switch_launch_mutex

    mutex = acquire_switch_launch_mutex() if initial_action == "switch-skin" else None
    if initial_action == "switch-skin" and mutex is None:
        return 0
    try:
        for call in (
            lambda: ctypes.windll.shcore.SetProcessDpiAwareness(1),
            lambda: ctypes.windll.user32.SetProcessDPIAware(),
        ):
            try:
                call()
                break
            except Exception:
                continue
        root = tk.Tk()
        app = CursorAtlasApp(root, initial_scan=initial_scan, theme_name=theme_name, view_mode=view_mode, initial_action=initial_action)
        app._instance_server = InstanceServer(app._instance_actions.put)
        root.mainloop()
    finally:
        if mutex is not None:
            mutex.close()
    return 0


class DetailWindow:
    def __init__(self, parent: tk.Tk, record: SchemeRecord, theme: Palette, parent_w: int, parent_h: int, app: CursorAtlasApp):
        self.parent = parent
        self.app = app
        self.theme = theme
        self.record: SchemeRecord | None = None
        self.window = tk.Toplevel(parent)
        self.window.resizable(True, True)
        self.window.minsize(820, 640)
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.canvas = tk.Canvas(self.window, bg=theme.bg, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.window.bind("<Escape>", lambda _e: self.close())
        self.window.bind("<MouseWheel>", self._on_wheel)
        self.window.bind("<F11>", lambda _e: self.parent.focus_set())
        self.window.bind("<B1-Motion>", self._on_detail_drag, add="+")
        self.window.bind("<ButtonRelease-1>", self._on_detail_release, add="+")
        self._d_view_first = 0.0
        self._d_view_last = 1.0
        self._d_scroll_drag = False
        self._d_scroll_drag_offset = 0.0
        self._d_top_hover = False
        self._d_top_visible = False
        self._tooltip = MemberTooltip(self.window)
        self._scroll_canvas = tk.Canvas(self.window, width=14, highlightthickness=0, bd=0, bg=theme.bg)
        self._scroll_canvas.place(relx=1.0, x=-18, y=0, width=14, relheight=1.0)
        self._top_canvas = tk.Canvas(self.window, highlightthickness=0, bd=0, bg=theme.bg, cursor="hand2")
        self.canvas.configure(yscrollcommand=self._on_detail_yscroll)
        self._scroll_canvas.bind("<Button-1>", self._d_scroll_press)
        self._scroll_canvas.bind("<B1-Motion>", self._d_scroll_motion)
        self._scroll_canvas.bind("<ButtonRelease-1>", self._d_scroll_release)
        self._scroll_canvas.bind("<Configure>", lambda _e: self._draw_d_scrollbar())
        self._scroll_canvas.bind("<MouseWheel>", self._on_wheel)
        self._top_canvas.bind("<Button-1>", lambda _e: self._scroll_to_top())
        self._top_canvas.bind("<Enter>", lambda _e: self._set_detail_top_hover(True))
        self._top_canvas.bind("<Leave>", lambda _e: self._set_detail_top_hover(False))
        self._top_canvas.bind("<MouseWheel>", self._on_wheel)
        self._photos: list[ImageTk.PhotoImage] = []
        self._hero_photos: list[ImageTk.PhotoImage] = []
        self._hero_frames: list[Image.Image] = []
        self._anim_job: str | None = None
        self._anim_index = 0
        self._alive = True
        self._tile_shapes: dict[str, int] = {}
        self._hero_tile: tuple[float, float, float] = (64.0, 112.0, 184.0)
        self._hero_extra_room = 0.0
        self._hero_bottom = 330.0
        self._role_cache: dict[str, tuple[Any, str]] = {}
        self._role_loaded: str | None = None
        self._hero_image_id: int | None = None
        self._hero_title_id: int | None = None
        self._hero_meta_id: int | None = None
        self._hero_file_id: int | None = None
        self._d_size_x1 = 0.0
        self._d_size_x2 = 0.0
        self._d_size_dragging = False
        self._detail_size_items: dict[str, Any] = {}
        self._content_bottom = 1000
        self._geom_job: str | None = None
        self._geom_ready = False
        self.window.bind("<Configure>", self._on_configure, add="+")
        self._position(parent_w, parent_h)
        self._geom_ready = True
        self.show_record(record, theme)

    def _position(self, parent_w: int, parent_h: int) -> None:
        # 优先复用用户上次调整后的详情窗口位置与大小
        saved = getattr(self.app, "_detail_geometry", None)
        if saved:
            try:
                x, y, w, h = clamp_window_rect(self.window, saved["x"], saved["y"], saved["w"], saved["h"], 820, 640)
                self.width, self.height = w, h
                self.window.geometry(f"{w}x{h}+{x}+{y}")
                return
            except tk.TclError:
                pass
        self.width = min(1180, max(860, parent_w - 80))
        self.height = min(860, max(640, parent_h - 70))
        try:
            sw, sh = self.window.winfo_screenwidth(), self.window.winfo_screenheight()
            x = max(0, min(self.parent.winfo_rootx() + max(0, (self.parent.winfo_width() - self.width) // 2), sw - self.width))
            y = max(0, min(self.parent.winfo_rooty() + max(0, (self.parent.winfo_height() - self.height) // 2), sh - self.height - 40))
            self.window.geometry(f"{self.width}x{self.height}+{x}+{y}")
        except tk.TclError:
            pass

    def _on_configure(self, event: Any) -> None:
        if event.widget is not self.window or not getattr(self, "_geom_ready", False):
            return
        if event.width < 400 or event.height < 300:
            return
        if self._geom_job is not None:
            try:
                self.window.after_cancel(self._geom_job)
            except (tk.TclError, ValueError):
                pass
            self._geom_job = None
        try:
            self._geom_job = self.window.after(280, self._flush_geometry)
        except tk.TclError:
            self._geom_job = None

    def _record_geometry(self) -> dict[str, int] | None:
        try:
            if not self.window.winfo_exists() or not self.window.winfo_viewable():
                return None
            state = self.window.state()
            if state in ("iconic", "withdrawn", "zoomed"):
                return None
            rect = parse_geometry(self.window.geometry())
            if rect is None or rect[2] <= 1 or rect[3] <= 1:
                return None
            return {"x": rect[0], "y": rect[1], "w": rect[2], "h": rect[3]}
        except tk.TclError:
            return None

    def _flush_geometry(self) -> None:
        self._geom_job = None
        self.flush_geometry()
        try:
            self.app._save_prefs()
        except Exception:
            pass

    def flush_geometry(self) -> None:
        if getattr(self, "_geom_job", None) is not None:
            try:
                self.window.after_cancel(self._geom_job)
            except (tk.TclError, ValueError):
                pass
            self._geom_job = None
        geom = self._record_geometry()
        if geom is not None:
            self.app._detail_geometry = geom

    def on_parent_layout(self) -> None:
        if not self._alive or self.record is None:
            return
        self._position(self.parent.winfo_width(), self.parent.winfo_height())
        role = self._role_loaded or "Arrow"
        self._draw_page(self.record)
        self.window.after(60, lambda: self.select_role(role, animate=True))

    def apply_theme(self, theme: Palette) -> None:
        if not self._alive or self.record is None:
            return
        self.theme = theme
        self.window.configure(bg=theme.bg)
        self.canvas.configure(bg=theme.bg)
        self._scroll_canvas.configure(bg=theme.bg)
        self._top_canvas.configure(bg=theme.bg)
        self._tooltip.hide()
        apply_titlebar(self.window, theme.dark)
        role = self._role_loaded or "Arrow"
        self._draw_page(self.record)
        self.window.after(60, lambda: self.select_role(role, animate=True))

    def show_record(self, record: SchemeRecord, theme: Palette | None = None) -> None:
        if theme is not None:
            self.theme = theme
        self._cancel_animation()
        self._tooltip.hide()
        self.record = record
        self._role_cache.clear()
        self._role_loaded = None
        self._hero_extra_room = 0.0
        self.window.title(f"{record.scheme_name} · 光标图鉴")
        self.window.configure(bg=self.theme.bg)
        self.canvas.configure(bg=self.theme.bg)
        self._scroll_canvas.configure(bg=self.theme.bg)
        self._top_canvas.configure(bg=self.theme.bg)
        self._position(self.parent.winfo_width(), self.parent.winfo_height())
        apply_titlebar(self.window, self.theme.dark)
        self._draw_page(record)
        self.window.after(60, lambda: self.select_role("Arrow", animate=True))

    def close(self) -> None:
        self.flush_geometry()
        self._tooltip.hide()
        self._alive = False
        self._cancel_animation()
        try:
            self.app._save_prefs()
        except Exception:
            pass
        try:
            self.window.destroy()
        except tk.TclError:
            pass

    def _on_wheel(self, event: Any) -> str:
        try:
            self._tooltip.hide()
            units = int(-event.delta / 120)
            if not units:
                units = -1 if event.delta > 0 else 1
            self.canvas.yview_scroll(units, "units")
            self._refresh_detail_scroll_ui()
        except tk.TclError:
            pass
        return "break"

    def _on_detail_yscroll(self, first: Any, last: Any) -> None:
        try:
            self._d_view_first = float(first)
            self._d_view_last = float(last)
        except (TypeError, ValueError):
            return
        self._draw_d_scrollbar()
        self._update_detail_back_top()

    def _refresh_detail_scroll_ui(self) -> None:
        if not self._alive:
            return
        try:
            first, last = self.canvas.yview()
            self._d_view_first = float(first)
            self._d_view_last = float(last)
            self._draw_d_scrollbar()
            self._update_detail_back_top()
        except tk.TclError:
            pass

    def _draw_d_scrollbar(self) -> None:
        if not self._alive:
            return
        sc = getattr(self, "_scroll_canvas", None)
        if sc is None:
            return
        try:
            if not sc.winfo_exists():
                return
            height = max(1, sc.winfo_height())
            width = max(1, sc.winfo_width())
            sc.configure(bg=self.theme.bg)
            sc.delete("all")
            first, last = self._d_view_first, self._d_view_last
            reachable = last - first
            if reachable >= 0.999 or reachable <= 0.0:
                return
            thumb_h = max(32.0, min(float(height), reachable * float(height)))
            top = max(0.0, min(float(height) - thumb_h, first * float(height)))
            cx = width / 2.0
            fill = self.theme.accent if self._d_scroll_drag else self.theme.border_strong
            rounded(sc, cx - 3, top + 2, cx + 3, top + thumb_h - 2, 3, fill=fill, outline="")
        except tk.TclError:
            pass

    def _d_scroll_press(self, event: Any) -> None:
        if not self._alive:
            return
        self._tooltip.hide()
        try:
            height = max(1, self._scroll_canvas.winfo_height())
            first, last = self.canvas.yview()
            first = float(first)
            reachable = max(0.05, float(last) - first)
            thumb_h = max(32.0, min(float(height), reachable * float(height)))
            top = max(0.0, min(float(height) - thumb_h, first * float(height)))
            if top <= event.y <= top + thumb_h:
                self._d_scroll_drag_offset = event.y - top
            else:
                self._d_scroll_drag_offset = thumb_h / 2.0
            self._d_scroll_drag = True
            self._d_scroll_motion(event)
        except tk.TclError:
            self._d_scroll_drag = False

    def _d_scroll_motion(self, event: Any) -> None:
        if not self._d_scroll_drag or not self._alive:
            return
        try:
            height = max(1, self._scroll_canvas.winfo_height())
            first, last = self.canvas.yview()
            reachable = max(0.05, float(last) - float(first))
            thumb_h = max(32.0, min(float(height), reachable * float(height)))
            travel = max(1.0, float(height) - thumb_h)
            new_top = max(0.0, min(travel, float(event.y) - self._d_scroll_drag_offset))
            target = new_top / travel * max(0.0, 1.0 - reachable)
            self.canvas.yview_moveto(max(0.0, min(1.0, target)))
            self._refresh_detail_scroll_ui()
        except tk.TclError:
            pass

    def _d_scroll_release(self, _event: Any = None) -> None:
        self._d_scroll_drag = False
        self._draw_d_scrollbar()

    def _on_detail_drag(self, event: Any) -> None:
        if getattr(self, "_d_scroll_drag", False):
            self._d_scroll_motion(event)

    def _on_detail_release(self, event: Any) -> None:
        if getattr(self, "_d_scroll_drag", False):
            self._d_scroll_release(event)

    def _update_detail_back_top(self) -> None:
        if not self._alive or self.record is None:
            self._hide_detail_back_top()
            return
        first, last = self._d_view_first, self._d_view_last
        reachable = last - first
        should_show = first > 0.01 and reachable < 0.999
        if not should_show:
            self._hide_detail_back_top()
            return
        try:
            if not self._top_canvas.winfo_exists():
                return
            font = ui_font(10, "bold")
            text = "↑ 回到顶部"
            width = int(text_width(text, font) + 28)
            height = int(max(34.0, font_metrics(font).metrics("linespace") + 14.0))
            self._top_canvas.configure(width=width, height=height, bg=self.theme.bg)
            self._top_canvas.place(relx=1.0, rely=1.0, x=-30, y=-22, anchor="se", width=width, height=height)
            tk.Misc.lift(self._top_canvas)
            self._d_top_visible = True
            self._draw_detail_back_top()
        except tk.TclError:
            self._d_top_visible = False

    def _hide_detail_back_top(self) -> None:
        if not getattr(self, "_d_top_visible", False):
            return
        self._d_top_visible = False
        try:
            self._top_canvas.place_forget()
        except (tk.TclError, AttributeError):
            pass

    def _draw_detail_back_top(self) -> None:
        if not self._d_top_visible:
            return
        try:
            top = self._top_canvas
            width = max(60, int(top.cget("width")))
            height = max(30, int(top.cget("height")))
            top.delete("all")
            p = self.theme
            font = ui_font(10, "bold")
            hover = self._d_top_hover
            rounded(top, 0, 0, width, height, height / 2, fill=p.accent_dark if hover else p.panel, outline=p.accent if hover else p.border_strong, width=1)
            top.create_text(width / 2, height / 2, text="↑ 回到顶部", font=font, fill=p.text if hover else p.accent_text)
        except tk.TclError:
            pass

    def _set_detail_top_hover(self, hover: bool) -> None:
        self._d_top_hover = hover
        self._draw_detail_back_top()

    def _scroll_to_top(self) -> None:
        self._tooltip.hide()
        try:
            self.canvas.yview_moveto(0.0)
        except tk.TclError:
            return
        self._refresh_detail_scroll_ui()

    def _member_hover(self, record: SchemeRecord, event: Any) -> None:
        try:
            x_root, y_root = int(event.x_root), int(event.y_root)
        except (AttributeError, TypeError, ValueError):
            return
        self._tooltip.show(record, x_root, y_root, self.theme)

    def _member_leave(self) -> None:
        self._tooltip.schedule_hide()

    def _cancel_animation(self) -> None:
        if self._anim_job is not None:
            try:
                self.window.after_cancel(self._anim_job)
            except (tk.TclError, ValueError):
                pass
            self._anim_job = None

    def _draw_page(self, record: SchemeRecord) -> None:
        c, p = self.canvas, self.theme
        self._cancel_animation()
        self._tooltip.hide()
        c.configure(bg=p.bg)
        self._scroll_canvas.configure(bg=p.bg)
        self._top_canvas.configure(bg=p.bg)
        c.delete("all")
        self._photos.clear()
        self._hero_photos.clear()
        self._tile_shapes.clear()
        c.yview_moveto(0)
        y = self._draw_topbar(record)
        y = self._draw_member_selector(record, y)
        y = self._draw_hero(record, y)
        y = self._draw_size_panel(record, y)
        self._draw_states(record, y)
        c.configure(scrollregion=(0, 0, self.width, self._content_bottom))
        self._d_view_first, self._d_view_last = 0.0, 1.0
        self._refresh_detail_scroll_ui()
        try:
            self.window.after_idle(self._refresh_detail_scroll_ui)
        except tk.TclError:
            pass

    def _draw_topbar(self, record: SchemeRecord) -> float:
        c, p = self.canvas, self.theme
        margin = 36.0
        top = 25.0
        back_font = ui_font(11, "bold")
        back_ls = font_metrics(back_font).metrics("linespace")
        back_h = max(34.0, back_ls + 14.0)
        ro_font = ui_font(10, "bold")
        ro = "●  拖动调节大小 · 点击应用后生效"
        ro_w = text_width(ro, ro_font) + 26
        ro_h = font_metrics(ro_font).metrics("linespace") + 12.0
        row_h = max(back_h, ro_h)
        label = "←  返回图鉴"
        bw = text_width(label, back_font) + 28
        back_y = top + (row_h - back_h) / 2
        rounded(c, margin, back_y, margin + bw, back_y + back_h, back_h / 2, fill=p.panel, outline=p.border_strong, width=1, tags=("back",))
        c.create_text(margin + bw / 2, back_y + back_h / 2, text=label, font=back_font, fill=p.text, tags=("back",))
        c.tag_bind("back", "<Button-1>", lambda _e: self.close())
        c.tag_bind("back", "<Enter>", lambda _e: c.configure(cursor="hand2"))
        c.tag_bind("back", "<Leave>", lambda _e: c.configure(cursor=""))
        title_font = ui_font(13, "bold")
        title_x = margin + bw + 20
        right = self.width - margin
        danger, danger_bg, danger_line = danger_colors(p)
        delete_font = ui_font(11, "bold")
        delete_label = "●  删除皮肤及原文件"
        delete_w = text_width(delete_label, delete_font) + 34
        if margin + bw + 16 + delete_w > right:
            delete_label = "●  删除"
            delete_w = text_width(delete_label, delete_font) + 28
        delete_h = max(34.0, font_metrics(delete_font).metrics("linespace") + 14.0)
        row_h = max(row_h, delete_h)
        delete_x2 = right
        delete_x1 = delete_x2 - delete_w
        delete_y = top + (row_h - delete_h) / 2
        delete_tag = "detail_delete"
        delete_shape = rounded(c, delete_x1, delete_y, delete_x2, delete_y + delete_h, delete_h / 2, fill=danger_bg, outline=danger_line, width=1, tags=(delete_tag,))
        c.create_text((delete_x1 + delete_x2) / 2, delete_y + delete_h / 2, text=clip_text(delete_label, delete_font, int(delete_w - 20)), font=delete_font, fill=danger, tags=(delete_tag,))
        c.tag_bind(delete_tag, "<Button-1>", lambda _e: self._detail_delete_click())
        c.tag_bind(delete_tag, "<Enter>", lambda _e: (c.itemconfigure(delete_shape, outline=danger, width=2), c.configure(cursor="hand2")))
        c.tag_bind(delete_tag, "<Leave>", lambda _e: (c.itemconfigure(delete_shape, outline=danger_line, width=1), c.configure(cursor="")))
        left_edge = title_x
        pill_x = delete_x1 - 10 - ro_w
        if pill_x >= title_x + 80:
            pill(c, pill_x, top + (row_h - ro_h) / 2, ro, ro_font, p.green, p.green_dark, pad_x=13, pad_y=6)
            left_edge = pill_x - 16
        elif delete_x1 - 16 >= title_x + 60:
            left_edge = delete_x1 - 16
        avail = left_edge - title_x
        if avail > 30:
            c.create_text(title_x, top + row_h / 2, text=clip_text("方案详情", title_font, int(avail)), font=title_font, fill=p.dim, anchor="w")
        return top + row_h + 19

    def _draw_member_selector(self, record: SchemeRecord, y: float) -> float:
        card = None
        if self.app.report is not None:
            card = next(
                (candidate for candidate in self.app.report.cards if any(m.uid == record.uid for m in candidate.members)),
                None,
            )
        if card is None or len(card.members) < 2:
            return y
        c, p = self.canvas, self.theme
        x1, x2 = 36.0, self.width - 36.0
        inner_x1, inner_w = x1 + 22.0, x2 - x1 - 44.0
        before = set(c.find_all())
        bottom = draw_member_selector(
            c, p, card, record, inner_x1, y + 16.0, inner_w, self.app._choose_member,
            prefix="detail_member", heading="切换版本 / 档位", tags=("detail_member_selector",),
            on_hover=self._member_hover, on_leave=self._member_leave,
        )
        if bottom <= y + 16.0:
            return y
        new_ids = sorted(set(c.find_all()) - before)
        panel = rounded(c, x1, y, x2, bottom + 16.0, 18, fill=p.panel, outline=p.border, width=1, tags=("detail_member_panel",))
        if new_ids:
            c.tag_lower(panel, min(new_ids))
        return bottom + 16.0 + 16.0

    def _draw_hero(self, record: SchemeRecord, y1: float) -> float:
        c, p = self.canvas, self.theme
        margin = 36.0
        x1, x2 = margin, self.width - margin
        tile_size = 184.0
        tile_x, tile_y = x1 + 28, y1 + 34
        self._hero_tile = (tile_x, tile_y, tile_size)
        first_id: int | None = None

        def track(item: int) -> int:
            nonlocal first_id
            if first_id is None:
                first_id = item
            return item

        track(rounded(c, tile_x, tile_y, tile_x + tile_size, tile_y + tile_size, 26, fill=p.tile, outline=""))
        self._hero_image_id = track(c.create_image(tile_x, tile_y, anchor="nw"))
        tx = x1 + 242
        avail = max(80.0, x2 - tx - 24)
        badge_font = ui_font(11, "bold")
        badge_ls = font_metrics(badge_font).metrics("linespace")
        badge_h = badge_ls + 10.0
        pills: list[tuple[str, str, str]] = []
        if record.is_active:
            pills.append(("● 使用中", p.green, p.green_dark))
        else:
            pills.append((EDITION_LABELS.get(record.edition, record.primary_label or "方案"), p.accent_text, p.accent_dark))
        if record.visual is not None:
            pills.append((record.visual.label, p.purple, p.purple_dark))
        y = y1 + 28
        px = tx
        for text_, fg_, bg_ in pills:
            pw = text_width(text_, badge_font) + 24
            if px > tx and px + pw > x2 - 24:
                break
            rounded(c, px, y, px + pw, y + badge_h, badge_h / 2, fill=bg_, outline="")
            track(c.create_text(px + pw / 2, y + badge_h / 2, text=text_, font=badge_font, fill=fg_, anchor="center"))
            px += pw + 8
        hint_font = ui_font(10)
        hint = "点击下方状态切换此处预览"
        hint_avail = x2 - 24 - (px + 16)
        if hint_avail >= 80:
            track(c.create_text(x2 - 24, y + badge_h / 2, text=clip_text(hint, hint_font, int(hint_avail)), font=hint_font, fill=p.faint, anchor="e"))
        y += badge_h + 14
        title_font = ui_font(27, "bold", FONT_LATIN)
        title_ls = font_metrics(title_font).metrics("linespace")
        item = track(c.create_text(tx, y, text=record.scheme_name, font=title_font, fill=p.text, anchor="nw", width=avail))
        box = c.bbox(item)
        y = (box[3] if box else y + title_ls) + 6
        sub_font = ui_font(11)
        sub_ls = font_metrics(sub_font).metrics("linespace")
        subtitle = EDITION_LABELS.get(record.edition, "作者方案")
        if record.ratio:
            subtitle += f"   ·   {record.ratio} 档"
        if record.is_active:
            subtitle += "   ·   当前正在使用"
        else:
            subtitle += "   ·   可预览并应用"
        item = track(c.create_text(tx, y, text=subtitle, font=sub_font, fill=p.dim, anchor="nw", width=avail))
        box = c.bbox(item)
        y = (box[3] if box else y + sub_ls) + 12
        track(c.create_line(tx, y, x2 - 24, y, fill=p.border, width=1))
        y += 14
        htitle_font = ui_font(13, "bold")
        htitle_ls = font_metrics(htitle_font).metrics("linespace")
        self._hero_title_id = track(c.create_text(tx, y, text="", font=htitle_font, fill=p.accent, anchor="nw", width=avail))
        y += htitle_ls + 10
        meta_font = ui_font(11)
        meta_ls = font_metrics(meta_font).metrics("linespace")
        self._hero_meta_id = track(c.create_text(tx, y, text="", font=meta_font, fill=p.dim, anchor="nw", width=avail))
        y += meta_ls + 12
        file_font = ui_font(11)
        file_ls = font_metrics(file_font).metrics("linespace")
        self._hero_file_id = track(c.create_text(tx, y, text="", font=file_font, fill=p.dim, anchor="nw", width=avail))
        y += file_ls + 16 + self._hero_extra_room
        hero_h = max(y - y1, 34 + tile_size + 24)
        panel = rounded(c, x1, y1, x2, y1 + hero_h, 22, fill=p.panel, outline=p.border, width=1)
        if first_id is not None:
            c.tag_lower(panel, first_id)
        if record.cover is not None:
            self._set_hero_image(record.cover.image)
        self._hero_bottom = y1 + hero_h
        return y1 + hero_h

    def _set_hero_image(self, image: Image.Image) -> None:
        if not self._alive or self._hero_image_id is None:
            return
        size = max(64, min(184, int(round(88 * self.app._cursor_size_preview / CURSOR_SIZE_MIN))))
        photo = make_tile_photo(image, size, self.theme, radius=max(12, int(size * 0.14)), padding=8)
        self._hero_photos.append(photo)
        if len(self._hero_photos) > 30:
            self._hero_photos = self._hero_photos[-30:]
        offset = (184 - size) // 2
        tx, ty, _ = self._hero_tile
        self.canvas.coords(self._hero_image_id, tx + offset, ty + offset)
        self.canvas.itemconfigure(self._hero_image_id, image=photo)

    def _draw_size_panel(self, record: SchemeRecord, y1: float) -> float:
        c, p = self.canvas, self.theme
        x1, x2 = 36.0, self.width - 36.0
        pad_x, pad_top, pad_bottom = 24.0, 20.0, 20.0
        title_font = ui_font(14, "bold")
        value_font = ui_font(24, "bold")
        hint_font = ui_font(10)
        btn_font = ui_font(12, "bold")
        lock_font = ui_font(11, "bold")
        label_font = ui_font(9)
        title_ls = font_metrics(title_font).metrics("linespace")
        value_ls = font_metrics(value_font).metrics("linespace")
        hint_ls = font_metrics(hint_font).metrics("linespace")
        btn_ls = font_metrics(btn_font).metrics("linespace")
        lock_ls = font_metrics(lock_font).metrics("linespace")
        label_ls = font_metrics(label_font).metrics("linespace")
        preview = self.app._cursor_size_preview
        title_text = "鼠标大小"
        hint_text = f"拖动预览 · {CURSOR_SIZE_MIN}–{CURSOR_SIZE_MAX} px"
        left_w = max(text_width(title_text, title_font), text_width(hint_text, hint_font), text_width(f"{CURSOR_SIZE_MAX} px", value_font))
        apply_labels = ["应用此皮肤 · 96px", "应用大小 · 96px", "正在应用中…", "请稍候…", "✓ 正在使用", "✓ 已锁定使用中", "已锁定 · 请先解锁"]
        lock_labels = ["锁定样式与大小", "已锁定 · 点击解锁"]
        apply_w = max(190.0, max(text_width(t, btn_font) for t in apply_labels) + 36.0)
        lock_w = max(190.0, max(text_width(t, lock_font) for t in lock_labels) + 32.0)
        btn_h = max(36.0, btn_ls + 20.0)
        lock_h = max(36.0, lock_ls + 20.0)
        inner_x1, inner_x2 = x1 + pad_x, x2 - pad_x
        inner_w = inner_x2 - inner_x1
        buttons_w = apply_w + 8.0 + lock_w
        row_mode = inner_w - left_w - buttons_w - 56.0 >= 170.0
        first_id: int | None = None

        def track(item: int) -> int:
            nonlocal first_id
            if first_id is None:
                first_id = item
            return item

        apply_tag = "detail_apply"
        lock_tag = "detail_lock"
        fill_id = thumb_id = value_id = apply_shape = apply_text = lock_shape = lock_text = None
        if row_mode:
            left_h = title_ls + 6.0 + value_ls + 6.0 + hint_ls
            slider_offset = title_ls + 6.0 + value_ls / 2.0
            slider_block = slider_offset + 12.0 + label_ls
            content_h = max(left_h, btn_h, lock_h, slider_block)
            top = y1 + pad_top
            track(c.create_text(inner_x1, top, text=title_text, font=title_font, fill=p.text, anchor="nw"))
            value_id = track(c.create_text(inner_x1, top + title_ls + 6.0, text=f"{preview} px", font=value_font, fill=p.accent, anchor="nw"))
            track(c.create_text(inner_x1, top + title_ls + 6.0 + value_ls + 6.0, text=hint_text, font=hint_font, fill=p.dim, anchor="nw"))
            track_y = top + slider_offset
            bx2 = inner_x2
            bx1 = bx2 - apply_w
            lock_bx2 = bx1 - 8.0
            lock_bx1 = lock_bx2 - lock_w
            tx1 = inner_x1 + left_w + 24.0
            tx2 = lock_bx1 - 24.0
            apply_y = top + (content_h - btn_h) / 2.0
            lock_y = top + (content_h - lock_h) / 2.0
            panel_bottom = top + content_h + pad_bottom
        else:
            y = y1 + pad_top
            track(c.create_text(inner_x1, y, text=title_text, font=title_font, fill=p.text, anchor="nw"))
            y += title_ls + 6.0
            value_id = track(c.create_text(inner_x1, y, text=f"{preview} px", font=value_font, fill=p.accent, anchor="nw"))
            y += value_ls + 6.0
            track(c.create_text(inner_x1, y, text=hint_text, font=hint_font, fill=p.dim, anchor="nw"))
            y += hint_ls + 16.0
            tx1, tx2 = inner_x1 + 6.0, inner_x2 - 6.0
            track_y = y + 8.0
            y = track_y + 12.0 + label_ls + 18.0
            bx1 = inner_x1
            bx2 = min(inner_x2, bx1 + apply_w)
            apply_y = y
            if apply_w + 8.0 + lock_w <= inner_w:
                lock_bx1 = bx2 + 8.0
                lock_bx2 = min(inner_x2, lock_bx1 + lock_w)
                lock_y = y
                y += max(btn_h, lock_h)
            else:
                lock_bx1 = inner_x1
                lock_bx2 = min(inner_x2, inner_x1 + lock_w)
                lock_y = y + btn_h + 8.0
                y += btn_h + 8.0 + lock_h
            panel_bottom = y + pad_bottom
        self._d_size_x1, self._d_size_x2 = tx1, tx2
        tag = "detail_size_slider"
        track(c.create_line(tx1, track_y, tx2, track_y, width=7, capstyle="round", fill=p.border_strong, tags=(tag,)))
        px = tx1 + (preview - CURSOR_SIZE_MIN) / (CURSOR_SIZE_MAX - CURSOR_SIZE_MIN) * (tx2 - tx1)
        fill_id = track(c.create_line(tx1 + 3, track_y, max(tx1 + 3, px), track_y, width=7, capstyle="round", fill=p.accent, tags=(tag,)))
        thumb_id = track(c.create_oval(px - 10, track_y - 10, px + 10, track_y + 10, fill=p.text, outline=p.accent, width=2, tags=(tag,)))
        track(c.create_text(tx1, track_y + 12.0, text="小", font=label_font, fill=p.faint, anchor="nw"))
        track(c.create_text(tx2, track_y + 12.0, text="大", font=label_font, fill=p.faint, anchor="ne"))
        for sequence, handler in (("<Button-1>", self._detail_size_press), ("<B1-Motion>", self._detail_size_motion), ("<ButtonRelease-1>", self._detail_size_release)):
            c.tag_bind(tag, sequence, handler)
        apply_shape = track(rounded(c, bx1, apply_y, bx2, apply_y + btn_h, btn_h / 2, fill=p.accent, outline=p.accent, width=1, tags=(apply_tag,)))
        apply_text = track(c.create_text((bx1 + bx2) / 2, apply_y + btn_h / 2, text="", font=btn_font, fill=p.on_accent, tags=(apply_tag,)))
        c.tag_bind(apply_tag, "<Button-1>", lambda _e: self._detail_apply_click())
        lock_shape = track(rounded(c, lock_bx1, lock_y, lock_bx2, lock_y + lock_h, lock_h / 2, fill=p.accent_dark, outline=p.accent_line, width=1, tags=(lock_tag,)))
        lock_text = track(c.create_text((lock_bx1 + lock_bx2) / 2, lock_y + lock_h / 2, text="", font=lock_font, fill=p.accent_text, tags=(lock_tag,)))
        c.tag_bind(lock_tag, "<Button-1>", lambda _e: self.app._toggle_lock_for(record, self.app._cursor_size_preview))
        panel = rounded(c, x1, y1, x2, panel_bottom, 20, fill=p.panel, outline=p.border, width=1)
        if first_id is not None:
            c.tag_lower(panel, first_id)
        self._detail_size_items = {"fill": fill_id, "thumb": thumb_id, "value": value_id, "y": track_y, "apply_shape": apply_shape, "apply_text": apply_text, "lock_shape": lock_shape, "lock_text": lock_text}
        self._update_detail_controls()
        return panel_bottom + 28.0

    def _detail_value_from_x(self, x: float) -> int:
        if self._d_size_x2 <= self._d_size_x1:
            return self.app._cursor_size_preview
        ratio = max(0.0, min(1.0, (float(x) - self._d_size_x1) / (self._d_size_x2 - self._d_size_x1)))
        return self.app._snap_cursor_size(CURSOR_SIZE_MIN + ratio * (CURSOR_SIZE_MAX - CURSOR_SIZE_MIN))

    def _detail_size_press(self, event: Any) -> None:
        if self.app._lock.locked:
            return
        self._d_size_dragging = True
        self.canvas.configure(cursor="hand2")
        self._detail_set_size(self._detail_value_from_x(event.x))

    def _detail_size_motion(self, event: Any) -> None:
        if self._d_size_dragging:
            self._detail_set_size(self._detail_value_from_x(event.x))

    def _detail_size_release(self, _event: Any = None) -> None:
        self._d_size_dragging = False
        self.canvas.configure(cursor="")
        if self.app.report is not None:
            self.app._render_report(self.app.report)

    def _detail_set_size(self, value: int) -> None:
        self.app._set_cursor_size_preview(value, redraw_drawer=False)
        self._update_detail_controls()
        if self._hero_frames:
            self._set_hero_image(self._hero_frames[self._anim_index])

    def _update_detail_controls(self) -> None:
        if not self._detail_size_items or self.record is None:
            return
        c, p = self.canvas, self.theme
        preview = self.app._cursor_size_preview
        x = self._d_size_x1 + (preview - CURSOR_SIZE_MIN) / (CURSOR_SIZE_MAX - CURSOR_SIZE_MIN) * (self._d_size_x2 - self._d_size_x1)
        y = self._detail_size_items["y"]
        try:
            c.coords(self._detail_size_items["fill"], self._d_size_x1 + 3, y, max(self._d_size_x1 + 3, x), y)
            c.coords(self._detail_size_items["thumb"], x - 10, y - 10, x + 10, y + 10)
            c.itemconfigure(self._detail_size_items["value"], text=f"{preview} px")
            record = self.record
            busy = self.app._applying and self.app._apply_target == record.uid
            if busy:
                label, fg, bg, outline = "正在应用中…", p.accent_text, p.accent_dark, p.accent_line
            elif self.app._applying:
                label, fg, bg, outline = "请稍候…", p.faint, p.panel_hover, p.border
            elif self.app._lock.locked and not record.is_active:
                label, fg, bg, outline = "已锁定 · 请先解锁", p.green, p.green_dark, p.green
            elif self.app._lock.locked:
                label, fg, bg, outline = "✓ 已锁定使用中", p.green, p.green_dark, p.green
            elif record.is_active and preview == self.app._cursor_size:
                label, fg, bg, outline = "✓ 正在使用", p.green, p.green_dark, p.green
            else:
                label, fg, bg, outline = ("应用大小" if record.is_active else "应用此皮肤") + f" · {preview}px", p.on_accent, p.accent, p.accent
            c.itemconfigure(self._detail_size_items["apply_shape"], fill=bg, outline=outline)
            c.itemconfigure(self._detail_size_items["apply_text"], text=label, fill=fg)
            locked = self.app._lock.locked
            llabel = "已锁定 · 点击解锁" if locked else "锁定样式与大小"
            c.itemconfigure(self._detail_size_items["lock_shape"], fill=p.green_dark if locked else p.accent_dark, outline=p.green if locked else p.accent_line)
            c.itemconfigure(self._detail_size_items["lock_text"], text=llabel, fill=p.green if locked else p.accent_text)
        except (tk.TclError, KeyError):
            pass

    def _detail_apply_click(self) -> None:
        if self.record is None or self.app._applying:
            return
        if self.app._lock.locked:
            self.app._set_toast("info", "当前样式与大小已锁定；请先点击“解除锁定”。", 4500)
            return
        if self.record.is_active and self.app._cursor_size_preview == self.app._cursor_size:
            return
        self.app.request_apply(self.record, self.app._cursor_size_preview)

    def _detail_delete_click(self) -> None:
        if not self._alive or self.record is None or self.app._applying:
            return
        card = next((candidate for candidate in (self.app.report.cards if self.app.report is not None else []) if any(member.uid == self.record.uid for member in candidate.members)), None)
        if card is None:
            return
        self.app._request_delete_card(card.uid, parent=self.window)

    def _draw_states(self, record: SchemeRecord, y: float) -> None:
        c, p = self.canvas, self.theme
        x1, x2 = 36.0, self.width - 36.0
        head_font = ui_font(19, "bold")
        hint_font = ui_font(10)
        head_ls = font_metrics(head_font).metrics("linespace")
        hint_ls = font_metrics(hint_font).metrics("linespace")
        head_text = "这套皮肤的 17 个状态"
        head_w = text_width(head_text, head_font)
        c.create_text(x1, y, text=head_text, font=head_font, fill=p.text, anchor="nw")
        hint = "动态光标默认显示代表帧  ·  点击任一状态在上方播放"
        hint_x = x1 + head_w + 20
        if x2 - hint_x >= 160:
            c.create_text(x2, y + max(0.0, (head_ls - hint_ls) / 2), text=clip_text(hint, hint_font, int(x2 - hint_x)), font=hint_font, fill=p.dim, anchor="ne")
            y += head_ls + 14
        else:
            y += head_ls + 6
            c.create_text(x1, y, text=clip_text(hint, hint_font, int(x2 - x1)), font=hint_font, fill=p.dim, anchor="nw")
            y += hint_ls + 14
        cols = 5 if self.width >= 1040 else 4 if self.width >= 840 else 3
        gap = 12.0
        tile_w = (x2 - x1 - gap * (cols - 1)) / cols
        metrics = self._role_tile_metrics()
        tile_h = metrics["height"]
        group_font = ui_font(12, "bold")
        group_ls = font_metrics(group_font).metrics("linespace")
        for group_title, roles in ROLE_GROUPS:
            swatch_y = y + group_ls * 0.32
            rounded(c, x1, swatch_y, x1 + 8, swatch_y + 8, 4, fill=p.accent, outline="")
            c.create_text(x1 + 17, y, text=group_title, font=group_font, fill=p.dim, anchor="nw")
            line_x = x1 + 17 + text_width(group_title, group_font) + 14
            c.create_line(line_x, y + group_ls / 2, x2, y + group_ls / 2, fill=p.border, width=1)
            y += max(group_ls + 14, 31)
            rows = math.ceil(len(roles) / cols)
            for index, role in enumerate(roles):
                row, col = divmod(index, cols)
                self._draw_role_tile(record, role, x1 + col * (tile_w + gap), y + row * (tile_h + gap), tile_w, tile_h)
            y += rows * (tile_h + gap) + 12
        foot_font = ui_font(10)
        foot_ls = font_metrics(foot_font).metrics("linespace")
        c.create_text(x1, y + 8, text=clip_text("拖动上方滑块预览大小，点击应用后固定到 Windows；点击任意状态可在这里播放。", foot_font, int(x2 - x1)), font=foot_font, fill=p.success, anchor="nw")
        self._content_bottom = int(y + foot_ls + 60)

    def _role_tile_fonts(self) -> tuple[tuple[str, int, str], tuple[str, int, str], tuple[str, int, str], tuple[str, int, str]]:
        return ui_font(11, "bold"), ui_font(9), ui_font(9), ui_font(8, "bold")

    def _role_tile_metrics(self) -> dict[str, float]:
        label_font, file_font, detail_font, badge_font = self._role_tile_fonts()
        label_ls = font_metrics(label_font).metrics("linespace")
        file_ls = font_metrics(file_font).metrics("linespace")
        detail_ls = font_metrics(detail_font).metrics("linespace")
        badge_ls = font_metrics(badge_font).metrics("linespace")
        label_y = 14.0 + 68.0 + 10.0
        file_y = label_y + label_ls + 4.0
        detail_y = file_y + file_ls + 2.0
        present_h = detail_y + max(detail_ls, badge_ls + 10.0) + 8.0
        absent_h = label_y + label_ls + 4.0 + detail_ls + 8.0
        return {
            "label_ls": label_ls, "file_ls": file_ls, "detail_ls": detail_ls, "badge_ls": badge_ls,
            "label_y": label_y, "file_y": file_y, "detail_y": detail_y,
            "height": max(150.0, present_h, absent_h),
        }

    def _draw_role_tile(self, record: SchemeRecord, role: str, x: float, y: float, w: float, h: float) -> None:
        c, p = self.canvas, self.theme
        present = role in record.primary.roles
        shape = rounded(c, x, y, x + w, y + h, 15, fill=p.panel, outline=p.border, width=1)
        self._tile_shapes[role] = shape
        tag = f"role_{role}"
        center = x + w / 2
        label_font, file_font, detail_font, badge_font = self._role_tile_fonts()
        metrics = self._role_tile_metrics()
        label_y = y + metrics["label_y"]
        file_y = y + metrics["file_y"]
        detail_y = y + metrics["detail_y"]
        label_text = clip_text(f"{role} · {ROLE_LABELS_ZH.get(role, role)}", label_font, int(w - 10))
        if not present:
            rounded(c, center - 32, y + 18, center + 32, y + 82, 16, fill=p.panel_hover, outline="")
            c.create_text(center, y + 50, text="—", font=ui_font(22, "bold"), fill=p.faint, anchor="center", tags=(tag,))
            c.create_text(center, label_y, text=label_text, font=label_font, fill=p.faint, anchor="n", tags=(tag,))
            c.create_text(center, detail_y, text=clip_text("未声明或缺失，未猜角色", detail_font, int(w - 10)), font=detail_font, fill=p.warning, anchor="n", tags=(tag,))
            return
        if role not in self._role_cache:
            try:
                data = read_variant_bytes(record.primary, role)
                parsed = parse_cursor(data)
                image, _ = parsed.render(0, 80)
                self._role_cache[role] = ((image, parsed), "")
            except (SourceReadError, CursorFormatError) as exc:
                self._role_cache[role] = (None, str(exc))
        payload, error = self._role_cache[role]
        if payload is None:
            rounded(c, center - 32, y + 18, center + 32, y + 82, 16, fill=p.panel_hover, outline="")
            c.create_text(center, y + 50, text="!", font=ui_font(20, "bold"), fill=p.warning, anchor="center", tags=(tag,))
            c.create_text(center, label_y, text=label_text, font=label_font, fill=p.dim, anchor="n", tags=(tag,))
            c.create_text(center, detail_y, text=clip_text("无法预览：" + error, detail_font, int(w - 12)), font=detail_font, fill=p.warning, anchor="n", tags=(tag,))
            self._bind_role(tag, role, True)
            return
        image, parsed = payload
        photo = make_tile_photo(image, 68, p, radius=17, padding=4)
        self._photos.append(photo)
        c.create_image(center, y + 15, image=photo, anchor="n", tags=(tag,))
        if parsed.animated:
            badge_w = text_width("动态", badge_font) + 16
            badge_h = metrics["badge_ls"] + 8
            rounded(c, x + w - 8 - badge_w, y + 10, x + w - 8, y + 10 + badge_h, badge_h / 2, fill=p.purple_dark, outline="", tags=(tag,))
            c.create_text(x + w - 8 - badge_w / 2, y + 10 + badge_h / 2, text="动态", font=badge_font, fill=p.purple, anchor="center", tags=(tag,))
        filename = record.primary.roles[role].replace("\\", "/").rsplit("/", 1)[-1]
        file_font_use = ui_font(9, "normal", FONT_MONO) if filename.isascii() else file_font
        c.create_text(center, label_y, text=label_text, font=label_font, fill=p.text, anchor="n", tags=(tag,))
        c.create_text(center, file_y, text=clip_text(filename, file_font_use, int(w - 12)), font=file_font_use, fill=p.dim, anchor="n", tags=(tag,))
        detail = f"{parsed.kind}  ·  {parsed.frame_count} 帧  ·  {parsed.embedded_sizes[0]}–{parsed.embedded_sizes[-1]}px" if parsed.animated else f"{parsed.kind}  ·  静态  ·  最大 {parsed.embedded_sizes[-1]}px"
        c.create_text(center, detail_y, text=clip_text(detail, detail_font, int(w - 10)), font=detail_font, fill=p.faint, anchor="n", tags=(tag,))
        self._bind_role(tag, role, True)

    def _bind_role(self, tag: str, role: str, present: bool) -> None:
        c = self.canvas
        c.tag_bind(tag, "<Enter>", lambda _e: c.configure(cursor="hand2" if present else ""))
        c.tag_bind(tag, "<Leave>", lambda _e: c.configure(cursor=""))
        if present:
            c.tag_bind(tag, "<Button-1>", lambda _e, r=role: self.select_role(r, animate=True))

    def select_role(self, role: str, animate: bool = True) -> None:
        if not self._alive or self.record is None or self._hero_image_id is None or role not in self.record.primary.roles:
            return
        record, p = self.record, self.theme
        self._cancel_animation()
        self._anim_index = 0
        self._role_loaded = role
        for name, shape in self._tile_shapes.items():
            try:
                self.canvas.itemconfigure(shape, outline=p.accent if name == role else p.border, fill=p.panel_hover if name == role else p.panel, width=2 if name == role else 1)
            except tk.TclError:
                pass
        label = f"{role} · {ROLE_LABELS_ZH.get(role, role)}"
        filename = record.primary.roles[role].replace("\\", "/").rsplit("/", 1)[-1]
        try:
            frames, parsed = load_animation(read_variant_bytes(record.primary, role), target_width=256)
        except (SourceReadError, CursorFormatError) as exc:
            self.canvas.itemconfigure(self._hero_title_id, text=label, fill=p.warning)
            self.canvas.itemconfigure(self._hero_meta_id, text=f"无法解码此状态：{exc}", fill=p.warning)
            self.canvas.itemconfigure(self._hero_file_id, text="")
            return
        self.canvas.itemconfigure(self._hero_title_id, text="正在预览   " + label, fill=p.accent)
        sizes = f"{parsed.embedded_sizes[0]} / {parsed.embedded_sizes[1]} / … / {parsed.embedded_sizes[-1]} px" if len(parsed.embedded_sizes) > 2 else f"{parsed.embedded_sizes[-1]} px"
        meta = f"{parsed.frame_count} 帧  ·  {parsed.steps} 步循环  ·  约 {parsed.duration_ms / 1000.0:.1f} 秒  ·  每帧约 {parsed.frame_delay_ms:.0f}ms" if parsed.animated else "单帧静态光标"
        state = "正在播放动画  ●" if parsed.animated else "静态光标"
        self.canvas.itemconfigure(self._hero_meta_id, text=meta)
        self.canvas.itemconfigure(self._hero_file_id, text=f"{filename}   ·   内嵌 {sizes}   ·   主色偏{record.hue_family or '未知'}   ·   {state}")
        try:
            boxes = [self.canvas.bbox(i) for i in (self._hero_title_id, self._hero_meta_id, self._hero_file_id) if i is not None]
            bottom = max((b[3] for b in boxes if b), default=0)
        except tk.TclError:
            bottom = 0
        overflow = bottom - (self._hero_bottom - 14)
        if overflow > 0 and self._hero_extra_room < 600:
            self._hero_extra_room += overflow + 8
            self._draw_page(record)
            self.window.after(1, lambda: self.select_role(role, animate=animate))
            return
        self._hero_photos = []
        self._hero_frames = frames
        self._set_hero_image(frames[0])
        if animate and parsed.animated and len(frames) > 1:
            self._advance_animation(max(20, int(round(parsed.frame_delay_ms or 83.0))))

    def _advance_animation(self, delay: int) -> None:
        if not self._alive or len(self._hero_frames) <= 1 or self._role_loaded is None:
            return
        self._anim_index = (self._anim_index + 1) % len(self._hero_frames)
        self._set_hero_image(self._hero_frames[self._anim_index])
        try:
            self._anim_job = self.window.after(delay, lambda: self._advance_animation(delay))
        except tk.TclError:
            self._anim_job = None


def run_gui(initial_scan: str | None = None, theme_name: str | None = None, view_mode: str = "half", initial_action: str = "") -> int:
    from .instance import InstanceServer, acquire_switch_launch_mutex

    mutex = acquire_switch_launch_mutex() if initial_action == "switch-skin" else None
    if initial_action == "switch-skin" and mutex is None:
        return 0
    try:
        for call in (
            lambda: ctypes.windll.shcore.SetProcessDpiAwareness(1),
            lambda: ctypes.windll.user32.SetProcessDPIAware(),
        ):
            try:
                call()
                break
            except Exception:
                continue
        root = tk.Tk()
        app = CursorAtlasApp(root, initial_scan=initial_scan, theme_name=theme_name, view_mode=view_mode, initial_action=initial_action)
        app._instance_server = InstanceServer(app._instance_actions.put)
        root.mainloop()
    finally:
        if mutex is not None:
            mutex.close()
    return 0

# -*- coding: utf-8 -*-
"""融合与校验共用的字体工具函数。"""

from __future__ import annotations

import unicodedata
from typing import Optional

from fontTools.misc.fixedTools import otRound
from fontTools.misc.transform import Transform
from fontTools.pens.recordingPen import DecomposingRecordingPen
from fontTools.pens.transformPen import TransformPen
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTFont


METRIC_KEYS = (
    ("hhea", "ascent"),
    ("hhea", "descent"),
    ("hhea", "lineGap"),
    ("OS/2", "sTypoAscender"),
    ("OS/2", "sTypoDescender"),
    ("OS/2", "sTypoLineGap"),
    ("OS/2", "usWinAscent"),
    ("OS/2", "usWinDescent"),
    ("vhea", "ascent"),
    ("vhea", "descent"),
    ("vhea", "lineGap"),
)


def is_pua(cp: int) -> bool:
    return (
        0xE000 <= cp <= 0xF8FF
        or 0xF0000 <= cp <= 0xFFFFD
        or 0x100000 <= cp <= 0x10FFFD
    )


def scale_int(value: float, scale: float) -> int:
    return int(round(value * scale))


def strip_version_prefix(tag: str) -> str:
    """去掉 tag 上单独的 v/V 前缀，例如 v1.530 -> 1.530，v4.1 -> 4.1。"""
    text = (tag or "").strip()
    if len(text) >= 2 and text[0] in ("v", "V") and text[1].isdigit():
        return text[1:]
    return text


def strip_trailing_r(tag: str) -> str:
    """去掉 Adobe 字体包 tag 末尾单独的 R，例如 3.052R -> 3.052。

    仅处理整段为「数字与点 + 可选末尾 R」的形式，避免误伤 2.010R-ro 这类旧 tag。
    """
    text = (tag or "").strip()
    if len(text) >= 2 and text.endswith("R"):
        body = text[:-1]
        if body and all(ch.isdigit() or ch == "." for ch in body) and any(ch.isdigit() for ch in body):
            return body
    return text


def normalize_source_version(tag: str, strip_r: bool = False) -> str:
    """对外版本号：先去 v 前缀，必要时再去末尾 R。"""
    text = strip_version_prefix(tag)
    if strip_r:
        text = strip_trailing_r(text)
    return text


def compose_version(base_tag: str, overlay_tag: str, pattern: str = "{base}-{overlay}") -> str:
    return pattern.format(
        base=strip_version_prefix(base_tag),
        overlay=strip_version_prefix(overlay_tag),
    )


def parse_font_revision(base_version: str, overlay_version: str, source: str = "base") -> float:
    """OpenType head.fontRevision 只能存 16.16 定点数，不能存 '1.530-4.1'。

    source=base 时解析底本版本；overlay 时解析覆盖字体版本；
    无法解析则退回 1.0。对外展示版本仍以 name 表中的拼接字符串为准。
    """
    raw = {
        "base": strip_version_prefix(base_version),
        "overlay": strip_version_prefix(overlay_version),
    }.get((source or "base").lower(), strip_version_prefix(base_version))
    try:
        return float(raw)
    except (TypeError, ValueError):
        return 1.0


def load_font(path, lazy: bool = False) -> TTFont:
    return TTFont(str(path), lazy=lazy, recalcBBoxes=True, recalcTimestamp=True)


def name_map(font: TTFont) -> dict:
    out = {}
    for rec in font["name"].names:
        try:
            text = rec.toUnicode()
        except Exception as exc:
            text = "<decode error %s>" % exc
        out.setdefault(rec.nameID, []).append(
            (rec.platformID, rec.platEncID, rec.langID, text)
        )
    return out


def first_name(nmap: dict, name_id: int) -> Optional[str]:
    recs = nmap.get(name_id, [])
    return recs[0][3] if recs else None


def snapshot_line_metrics(font: TTFont) -> dict:
    data = {}
    for table, attr in METRIC_KEYS:
        if table in font:
            data["%s.%s" % (table, attr)] = getattr(font[table], attr)
    if "OS/2" in font:
        data["OS/2.fsSelection"] = font["OS/2"].fsSelection
        data["OS/2.usWeightClass"] = font["OS/2"].usWeightClass
    return data


def feature_tags(font: TTFont, table_tag: str) -> list:
    if table_tag not in font:
        return []
    return [rec.FeatureTag for rec in font[table_tag].table.FeatureList.FeatureRecord]


def uvs_dump(font: TTFont):
    if "cmap" not in font:
        return None
    for table in font["cmap"].tables:
        if table.format == 14:
            d = table.uvsDict or {}
            out = {}
            for sel, items in d.items():
                out[sel] = tuple(items) if items else ()
            return out
    return None


def outline_tuple(font: TTFont, glyph_name: str, scale: float = 1.0):
    """规范化后的简单轮廓（可选 UPM 缩放）。

    比较时走与融合脚本相同的 TTGlyphPen + otRound 路径，
    避免隐含 on-curve 点和半单位取整造成误报。
    """
    if glyph_name not in font.getGlyphOrder():
        return None
    gs = font.getGlyphSet()
    rec = DecomposingRecordingPen(gs)
    gs[glyph_name].draw(rec)
    pen = TTGlyphPen(None)
    if scale != 1.0:
        rec.replay(TransformPen(pen, Transform(scale, 0, 0, scale, 0, 0)))
    else:
        rec.replay(pen)
    glyph = pen.glyph()
    if glyph.numberOfContours <= 0:
        return (0, (), (), ())
    coords = tuple((otRound(x), otRound(y)) for x, y in glyph.coordinates)
    end_pts = tuple(glyph.endPtsOfContours)
    flags = tuple(int(f) for f in glyph.flags)
    return (glyph.numberOfContours, coords, end_pts, flags)


def stored_simple_tuple(font: TTFont, glyph_name: str):
    """glyf 表中已存储的坐标（不再走一遍 pen）。"""
    if glyph_name not in font.getGlyphOrder():
        return None
    glyph = font["glyf"][glyph_name]
    if glyph.isComposite():
        return outline_tuple(font, glyph_name, 1.0)
    if glyph.numberOfContours <= 0:
        return (0, (), (), ())
    coords = tuple((int(x), int(y)) for x, y in glyph.coordinates)
    end_pts = tuple(glyph.endPtsOfContours)
    flags = tuple(int(f) for f in glyph.flags)
    return (glyph.numberOfContours, coords, end_pts, flags)


def same_outline(font_a, name_a, font_b, name_b, scale_a=1.0, scale_b=1.0) -> bool:
    # 融合输出始终经 TTGlyphPen 重写；两侧都走同一路径，避免覆盖字体原始 glyf
    # 与 pen 往返后的存储不一致（常见于 UPM 相同、scale=1.0 时）造成误报。
    ta = outline_tuple(font_a, name_a, scale_a)
    tb = outline_tuple(font_b, name_b, scale_b)
    return ta == tb


def advance_width(font: TTFont, glyph_name: str) -> int:
    return font["hmtx"].metrics[glyph_name][0]


def codepoint_label(cp: int) -> str:
    label = "U+%04X" % cp
    try:
        name = unicodedata.name(chr(cp))
    except ValueError:
        if is_pua(cp):
            name = "PRIVATE USE"
        else:
            name = ""
    return "%s  %s" % (label, name) if name else label

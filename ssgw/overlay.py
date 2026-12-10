# -*- coding: utf-8 -*-
"""按 cmap 交集把覆盖字体的轮廓与水平度量写入底本，并迁入选定 OpenType 特性。"""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path

from fontTools.misc.transform import Transform
from fontTools.pens.recordingPen import DecomposingRecordingPen
from fontTools.pens.transformPen import TransformPen
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTFont
from fontTools.ttLib.tables.ttProgram import Program

from ssgw.config import Config
from ssgw.features import apply_selected_features
from ssgw.names import set_family_names, unique_glyph_name
from ssgw.util import (
    codepoint_label,
    compose_version,
    is_pua,
    parse_font_revision,
    scale_int,
    snapshot_line_metrics,
)


def _expected_upm(src: dict, font: TTFont, path: Path, role: str) -> int:
    actual = font["head"].unitsPerEm
    expected = src.get("expected_upm")
    if expected is not None and int(expected) != actual:
        raise RuntimeError(
            "%s 字体 %s 的 unitsPerEm 为 %s，配置期望 %s。上游可能已改 UPM，已停止以免生成错误度量。"
            % (role, path, actual, expected)
        )
    return actual


def copy_scaled_decomposed(src_font: TTFont, src_name: str, scale: float):
    """返回已分解、无 hint、按 UPM 缩放后的简单 TTGlyph。"""
    glyph_set = src_font.getGlyphSet()
    recorder = DecomposingRecordingPen(glyph_set)
    glyph_set[src_name].draw(recorder)
    pen = TTGlyphPen(None)
    tpen = TransformPen(pen, Transform(scale, 0, 0, scale, 0, 0))
    recorder.replay(tpen)
    glyph = pen.glyph()
    glyph.program = Program()
    return glyph


def update_cmap_codepoint(font: TTFont, cp: int, new_name: str) -> None:
    for table in font["cmap"].tables:
        if table.format == 14:
            continue
        mapping = getattr(table, "cmap", None)
        if mapping is not None and cp in mapping:
            mapping[cp] = new_name


def recompute_maxp(font: TTFont) -> None:
    glyf = font["glyf"]
    order = font.getGlyphOrder()
    font["maxp"].numGlyphs = len(order)

    max_points = 0
    max_contours = 0
    max_composite_points = 0
    max_composite_contours = 0
    max_component_elements = 0
    max_component_depth = 0

    def measure(name, depth=0):
        nonlocal max_points, max_contours
        nonlocal max_composite_points, max_composite_contours
        nonlocal max_component_elements, max_component_depth
        max_component_depth = max(max_component_depth, depth)
        g = glyf[name]
        if g.isComposite():
            comps = list(g.components)
            max_component_elements = max(max_component_elements, len(comps))
            pts = 0
            cts = 0
            for c in comps:
                p, k = measure(c.glyphName, depth + 1)
                pts += p
                cts += k
            max_composite_points = max(max_composite_points, pts)
            max_composite_contours = max(max_composite_contours, cts)
            return pts, cts
        n_pts = 0
        n_cts = g.numberOfContours if g.numberOfContours > 0 else 0
        if n_cts > 0 and g.coordinates is not None:
            n_pts = len(g.coordinates)
        max_points = max(max_points, n_pts)
        max_contours = max(max_contours, n_cts)
        return n_pts, n_cts

    for name in order:
        try:
            measure(name)
        except Exception:
            pass

    mp = font["maxp"]
    mp.maxPoints = max(getattr(mp, "maxPoints", 0), max_points)
    mp.maxContours = max(getattr(mp, "maxContours", 0), max_contours)
    mp.maxCompositePoints = max(getattr(mp, "maxCompositePoints", 0), max_composite_points)
    mp.maxCompositeContours = max(getattr(mp, "maxCompositeContours", 0), max_composite_contours)
    mp.maxComponentElements = max(getattr(mp, "maxComponentElements", 0), max_component_elements)
    mp.maxComponentDepth = max(getattr(mp, "maxComponentDepth", 0), max_component_depth)


def overlay_one(
    cfg: Config,
    weight: str,
    base_path: Path,
    overlay_path: Path,
    out_path: Path,
    version_string: str,
    font_revision: float,
) -> dict:
    base_path = Path(base_path)
    overlay_path = Path(overlay_path)
    out_path = Path(out_path)

    if not base_path.is_file():
        raise FileNotFoundError("找不到底本字体：%s" % base_path)
    if not overlay_path.is_file():
        raise FileNotFoundError("找不到覆盖字体：%s" % overlay_path)
    if out_path.resolve() in {base_path.resolve(), overlay_path.resolve()}:
        raise RuntimeError("拒绝覆盖源字体：%s" % out_path)

    print("加载 %s + %s" % (base_path.name, overlay_path.name))
    base = TTFont(str(base_path), recalcBBoxes=True, recalcTimestamp=True)
    overlay = TTFont(str(overlay_path), recalcBBoxes=True, recalcTimestamp=True)

    base_upm = _expected_upm(cfg.source("base"), base, base_path, "底本")
    overlay_upm = _expected_upm(cfg.source("overlay"), overlay, overlay_path, "覆盖")
    if cfg.scale_overlay_to_base:
        upm_scale = base_upm / overlay_upm
    else:
        if base_upm != overlay_upm:
            raise RuntimeError(
                "已关闭 UPM 缩放，但底本 UPM=%s、覆盖字体 UPM=%s 不一致"
                % (base_upm, overlay_upm)
            )
        upm_scale = 1.0
    optical = cfg.overlay_optical_scale
    scale = upm_scale * optical
    print(
        "  UPM 底本=%s 覆盖=%s UPM缩放=%s 光学放大=%s 合计缩放=%s"
        % (base_upm, overlay_upm, upm_scale, optical, scale)
    )

    for tag in ("fvar", "avar", "STAT"):
        if tag in overlay:
            print("  注意：覆盖字体含有 %s 表，不会迁移。" % tag)
    if "kern" in overlay:
        print("  注意：覆盖字体含有旧版 kern 表；西文字距改从 GPOS kern 特性迁入（若已配置）。")

    original_tables = set(base.keys())
    metrics_before = snapshot_line_metrics(base)
    uvs_before = None
    for table in base["cmap"].tables:
        if table.format == 14:
            uvs_before = deepcopy(table.uvsDict) if getattr(table, "uvsDict", None) else {}
            break

    base_cmap = base.getBestCmap() or {}
    overlay_cmap = overlay.getBestCmap() or {}
    intersection = set(base_cmap) & set(overlay_cmap)
    replace_cps = sorted(intersection)
    intersection_pua = sorted(cp for cp in intersection if is_pua(cp))

    glyf = base["glyf"]
    hmtx = base["hmtx"].metrics
    vmtx = base["vmtx"].metrics if "vmtx" in base else None
    overlay_hmtx = overlay["hmtx"].metrics
    glyph_order = list(base.getGlyphOrder())
    existing_names = set(glyph_order)
    prefix = cfg.glyph_prefix

    copied = {}
    replaced = 0
    reused = 0

    for cp in replace_cps:
        src_name = overlay_cmap[cp]
        old_name = base_cmap[cp]
        if src_name in copied:
            new_name = copied[src_name]
            reused += 1
        else:
            new_name = unique_glyph_name(src_name, existing_names, prefix)
            new_glyph = copy_scaled_decomposed(overlay, src_name, scale)
            glyf[new_name] = new_glyph
            try:
                new_glyph.recalcBounds(glyf)
            except Exception:
                pass
            src_aw, src_lsb = overlay_hmtx[src_name]
            new_aw = scale_int(src_aw, scale)
            new_lsb = getattr(new_glyph, "xMin", scale_int(src_lsb, scale))
            hmtx[new_name] = (new_aw, new_lsb)
            if vmtx is not None:
                if old_name in vmtx:
                    vmtx[new_name] = vmtx[old_name]
                else:
                    os2 = base["OS/2"]
                    height = os2.sTypoAscender - os2.sTypoDescender
                    tsb = os2.sTypoAscender - getattr(new_glyph, "yMax", 0)
                    vmtx[new_name] = (height, tsb)
            glyph_order.append(new_name)
            existing_names.add(new_name)
            copied[src_name] = new_name
        update_cmap_codepoint(base, cp, new_name)
        replaced += 1

    feature_stats = apply_selected_features(
        base,
        overlay,
        cfg,
        copied,
        existing_names,
        glyph_order,
        scale,
    )
    for note in feature_stats.get("notes") or []:
        print("  特性：%s" % note)

    base.setGlyphOrder(glyph_order)
    if hasattr(base["maxp"], "numGlyphs"):
        base["maxp"].numGlyphs = len(glyph_order)
    recompute_maxp(base)

    base["head"].fontRevision = font_revision
    if "OS/2" in base:
        try:
            base["OS/2"].achVendID = cfg.vendor_id
        except Exception:
            pass

    set_family_names(base, cfg, weight, version_string)

    metrics_after = snapshot_line_metrics(base)
    if metrics_after != metrics_before:
        raise RuntimeError("行高/垂直度量被改动：%s -> %s" % (metrics_before, metrics_after))

    if uvs_before is not None:
        for table in base["cmap"].tables:
            if table.format == 14:
                if (table.uvsDict or {}) != uvs_before:
                    raise RuntimeError("UVS / cmap format 14 被修改")
                break

    after_cmap = set(base.getBestCmap() or {})
    if after_cmap != set(base_cmap):
        added = after_cmap - set(base_cmap)
        removed = set(base_cmap) - after_cmap
        raise RuntimeError("cmap 码位集合发生变化，added=%s removed=%s" % (added, removed))

    for tag in ("fvar", "avar", "STAT", "kern"):
        if tag not in original_tables and tag in base:
            raise RuntimeError("输出中意外出现表 %s" % tag)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    print("保存", out_path)
    base.save(str(out_path))
    overlay.close()
    base.close()

    size = out_path.stat().st_size
    print(
        "  %s：替换 %d 个码位，来自 %d 个覆盖字形（其中 %d 次复用映射），大小 %d"
        % (out_path.name, replaced, len(copied), reused, size)
    )
    return {
        "weight": weight,
        "output": str(out_path),
        "size": size,
        "replaced": replaced,
        "unique_glyphs": len(copied),
        "reused_mappings": reused,
        "intersection": sorted(intersection),
        "intersection_pua": intersection_pua,
        "scale": scale,
        "base_upm": base_upm,
        "overlay_upm": overlay_upm,
        "metrics": metrics_after,
        "features": feature_stats,
    }


def write_intersection_list(
    path: Path,
    *,
    family: str,
    version: str,
    weight: str,
    base_repo: str,
    base_tag: str,
    overlay_repo: str,
    overlay_tag: str,
    codepoints: list,
    pua: list,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# %s cmap 交集清单" % family,
        "# 版本: %s" % version,
        "# 字重: %s" % weight,
        "# 底本: %s %s" % (base_repo, base_tag),
        "# 覆盖: %s %s" % (overlay_repo, overlay_tag),
        "# 码位数量: %d（其中 PUA: %d）" % (len(codepoints), len(pua)),
        "#",
        "# 本清单列出两款源字体 cmap 的交集。融合时只替换这些码位，",
        "# 不补覆盖字体独有码位，也不拷贝覆盖字体独有私用区字形。",
        "",
    ]
    for cp in codepoints:
        lines.append(codepoint_label(cp))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def overlay_all(
    cfg: Config,
    base_files: dict,
    overlay_files: dict,
    out_dir: Path,
    base_version: str,
    overlay_version: str,
    base_repo: str,
    base_tag: str,
    overlay_repo: str,
    overlay_tag: str,
) -> list:
    version = compose_version(base_version, overlay_version, cfg.version_pattern)
    version_string = cfg.version_name_table.format(version=version)
    font_revision = parse_font_revision(base_version, overlay_version, cfg.font_revision_from)
    print("字体版本 %s ； head.fontRevision=%s（取自 %s 版本的数值）" % (version_string, font_revision, cfg.font_revision_from))
    results = []
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for row in cfg.weights():
        weight = row["name"]
        if weight not in base_files:
            raise FileNotFoundError("底本缺少字重 %s 的文件" % weight)
        if weight not in overlay_files:
            raise FileNotFoundError("覆盖字体缺少字重 %s 的文件" % weight)
        out_path = out_dir / cfg.output_name(weight)
        info = overlay_one(
            cfg,
            weight,
            Path(base_files[weight]),
            Path(overlay_files[weight]),
            out_path,
            version_string,
            font_revision,
        )
        list_path = out_dir / ("intersection-%s.txt" % weight)
        write_intersection_list(
            list_path,
            family=cfg.family_name,
            version=version,
            weight=weight,
            base_repo=base_repo,
            base_tag=base_tag,
            overlay_repo=overlay_repo,
            overlay_tag=overlay_tag,
            codepoints=info["intersection"],
            pua=info["intersection_pua"],
        )
        info["intersection_file"] = str(list_path)
        results.append(info)
    return results

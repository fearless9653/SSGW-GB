# -*- coding: utf-8 -*-
"""从覆盖字体（Source Sans）迁入选定的 GSUB/GPOS 特性。

默认迁入 liga / kern；可选迁入 case / zero。不烘焙斜杠零：U+0030 仍指向普通 0（ss.zero），
打开 zero 特性后才替换为 Source Sans 的 zero.0s 斜杠零。Source Sans 无 tnum。
"""

from __future__ import annotations

from copy import deepcopy

from fontTools.ttLib import TTFont
from fontTools.ttLib.tables import otTables

from ssgw.names import unique_glyph_name
from ssgw.util import scale_int


# 明确禁止从 Source Sans 迁入的特性（即使误配也不导入）
FORBIDDEN_FEATURES = frozenset(
    {
        "tnum",
        "onum",
        "lnum",
        "pnum",
        "smcp",
        "c2sc",
        "cpsp",
        "calt",
        "ordn",
        "locl",
        "salt",
        "aalt",
        "dlig",
        "ss01",
        "ss02",
        "ss03",
        "ss04",
        "ss05",
        "ss10",
        "frac",
        "numr",
        "dnom",
        "sups",
        "subs",
        "mgrk",
        "ccmp",
        "mark",
        "mkmk",
    }
)

ALLOWED_IMPORT = frozenset({"liga", "kern"})
ALLOWED_OPTIONAL = frozenset({"case", "zero"})


def features_config(cfg) -> dict:
    raw = cfg.get("features", default={}) or {}
    if bool(raw.get("bake_zero", False)):
        raise RuntimeError("SSGW-GB 不支持 bake_zero；请用 optional 中的 zero 特性按需开启斜杠零")
    import_tags = [str(t) for t in (raw.get("import") or [])]
    optional_tags = [str(t) for t in (raw.get("optional") or [])]
    for tag in import_tags + optional_tags:
        if tag in FORBIDDEN_FEATURES:
            raise RuntimeError("配置禁止迁入特性 %r" % tag)
        if tag.startswith("ss") and tag[2:].isdigit():
            raise RuntimeError("配置禁止迁入风格集 %r" % tag)
    for tag in import_tags:
        if tag not in ALLOWED_IMPORT and tag not in ALLOWED_OPTIONAL:
            raise RuntimeError("未知的默认迁入特性 %r（允许：%s）" % (tag, ", ".join(sorted(ALLOWED_IMPORT | ALLOWED_OPTIONAL))))
    for tag in optional_tags:
        if tag not in ALLOWED_OPTIONAL and tag not in ALLOWED_IMPORT:
            raise RuntimeError("未知的可选特性 %r（允许：%s）" % (tag, ", ".join(sorted(ALLOWED_OPTIONAL))))
    return {
        "import": import_tags,
        "optional": optional_tags,
    }




def _sort_coverage_glyphs(font: TTFont, glyphs: list[str]) -> list[str]:
    """Coverage 须按 GID 升序。"""
    order = {name: i for i, name in enumerate(font.getGlyphOrder())}
    return sorted(glyphs, key=lambda g: order.get(g, 10**9))


def _reorder_pairset_with_coverage(inner, font: TTFont) -> None:
    """Format1 PairPos：按 GID 重排 Coverage 与对应 PairSet。"""
    pairs = list(zip(inner.Coverage.glyphs, inner.PairSet))
    order = {name: i for i, name in enumerate(font.getGlyphOrder())}
    pairs.sort(key=lambda item: order.get(item[0], 10**9))
    inner.Coverage.glyphs = [g for g, _ in pairs]
    inner.PairSet = [ps for _, ps in pairs]
    inner.PairSetCount = len(inner.PairSet)


def _ensure_glyph(
    base: TTFont,
    overlay: TTFont,
    src_name: str,
    copied: dict,
    existing_names: set,
    glyph_order: list,
    prefix: str,
    scale: float,
) -> str | None:
    """确保覆盖字形已以 ss. 前缀拷入底本，返回新名。"""
    from ssgw.overlay import copy_scaled_decomposed
    if src_name in copied:
        return copied[src_name]
    if src_name not in overlay.getGlyphOrder():
        return None
    new_name = unique_glyph_name(src_name, existing_names, prefix)
    glyf = base["glyf"]
    hmtx = base["hmtx"].metrics
    vmtx = base["vmtx"].metrics if "vmtx" in base else None
    overlay_hmtx = overlay["hmtx"].metrics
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
        os2 = base["OS/2"]
        height = os2.sTypoAscender - os2.sTypoDescender
        tsb = os2.sTypoAscender - getattr(new_glyph, "yMax", 0)
        vmtx[new_name] = (height, tsb)
    glyph_order.append(new_name)
    existing_names.add(new_name)
    copied[src_name] = new_name
    return new_name


def _gsub_feature_lookups(font: TTFont, tag: str) -> list[int]:
    gsub = font["GSUB"].table
    for fr in gsub.FeatureList.FeatureRecord:
        if fr.FeatureTag == tag:
            return list(fr.Feature.LookupListIndex)
    return []


def _gpos_feature_lookups(font: TTFont, tag: str) -> list[int]:
    gpos = font["GPOS"].table
    for fr in gpos.FeatureList.FeatureRecord:
        if fr.FeatureTag == tag:
            return list(fr.Feature.LookupListIndex)
    return []


def _collect_liga_glyphs(overlay: TTFont) -> set[str]:
    names: set[str] = set()
    for idx in _gsub_feature_lookups(overlay, "liga"):
        lu = overlay["GSUB"].table.LookupList.Lookup[idx]
        for st in lu.SubTable:
            if lu.LookupType == 4 or (lu.LookupType == 7 and getattr(st, "ExtensionLookupType", None) == 4):
                inner = st.ExtSubTable if hasattr(st, "ExtSubTable") else st
                for first, ligs in inner.ligatures.items():
                    names.add(first)
                    for lig in ligs:
                        names.update(lig.Component)
                        names.add(lig.LigGlyph)
    return names


def _collect_single_subst_glyphs(overlay: TTFont, tag: str, *, skip_osf: bool = False) -> set[str]:
    names: set[str] = set()
    for idx in _gsub_feature_lookups(overlay, tag):
        lu = overlay["GSUB"].table.LookupList.Lookup[idx]
        for st in lu.SubTable:
            inner = st
            if hasattr(st, "ExtSubTable"):
                inner = st.ExtSubTable
            mapping = getattr(inner, "mapping", None)
            if not mapping:
                continue
            for src, dst in mapping.items():
                if skip_osf and (".osf" in src or ".tosf" in src or ".osf" in dst or ".tosf" in dst):
                    continue
                names.add(src)
                names.add(dst)
    return names


def ensure_feature_glyphs(
    base: TTFont,
    overlay: TTFont,
    cfg,
    copied: dict,
    existing_names: set,
    glyph_order: list,
    scale: float,
    feat_cfg: dict,
) -> dict:
    """拷贝特性依赖的未编码/备用字形，返回统计。"""
    wanted: set[str] = set()
    tags = set(feat_cfg["import"]) | set(feat_cfg["optional"])
    if "liga" in tags:
        wanted |= _collect_liga_glyphs(overlay)
    if "case" in tags:
        wanted |= _collect_single_subst_glyphs(overlay, "case")
    if "tnum" in tags:
        wanted |= _collect_single_subst_glyphs(overlay, "tnum", skip_osf=True)
    if "zero" in tags:
        # Source Sans 的 zero：zero -> zero.0s（斜杠零）；不迁 tnum / 旧体数字变体
        wanted |= _collect_single_subst_glyphs(overlay, "zero", skip_osf=True)

    prefix = cfg.glyph_prefix
    added = 0
    skipped = 0
    for src_name in sorted(wanted):
        if src_name in copied:
            continue
        # 仅拷备用字形；若源缺字形则跳过
        if src_name not in overlay.getGlyphOrder():
            skipped += 1
            continue
        before = len(copied)
        _ensure_glyph(
            base, overlay, src_name, copied, existing_names, glyph_order, prefix, scale
        )
        if len(copied) > before:
            added += 1
    return {"feature_glyphs_added": added, "feature_glyphs_skipped": skipped}


def _scale_value_record(value, scale: float) -> None:
    if value is None:
        return
    for attr in ("XAdvance", "YAdvance", "XPlacement", "YPlacement"):
        if hasattr(value, attr):
            cur = getattr(value, attr)
            if cur:
                setattr(value, attr, scale_int(cur, scale))


def _remap_coverage(coverage, name_map: dict, font: TTFont | None = None) -> list[str] | None:
    if coverage is None or not hasattr(coverage, "glyphs"):
        return None
    new_glyphs = [name_map[g] for g in coverage.glyphs if g in name_map]
    if font is not None:
        new_glyphs = _sort_coverage_glyphs(font, new_glyphs)
    coverage.glyphs = new_glyphs
    return new_glyphs


def _remap_class_def(class_def, name_map: dict) -> None:
    if class_def is None:
        return
    if hasattr(class_def, "classDefs") and class_def.classDefs is not None:
        class_def.classDefs = {
            name_map[g]: c for g, c in class_def.classDefs.items() if g in name_map
        }


def _remap_liga_lookup(lookup, name_map: dict):
    new_subs = []
    for st in lookup.SubTable:
        inner = st.ExtSubTable if hasattr(st, "ExtSubTable") else st
        old = inner.ligatures
        new_ligs = {}
        for first, ligs in old.items():
            if first not in name_map:
                continue
            kept = []
            for lig in ligs:
                comps = list(lig.Component)
                if any(c not in name_map for c in comps):
                    continue
                if lig.LigGlyph not in name_map:
                    continue
                lig = deepcopy(lig)
                lig.Component = [name_map[c] for c in comps]
                lig.CompCount = len(lig.Component)
                lig.LigGlyph = name_map[lig.LigGlyph]
                kept.append(lig)
            if kept:
                new_ligs[name_map[first]] = kept
        if not new_ligs:
            continue
        inner.ligatures = new_ligs
        new_subs.append(st)
    lookup.SubTable = new_subs
    lookup.SubTableCount = len(new_subs)
    return bool(new_subs)


def _remap_single_subst_lookup(lookup, mapping_builder) -> bool:
    """mapping_builder(old_mapping) -> new_mapping dict of already-renamed names."""
    new_subs = []
    for st in lookup.SubTable:
        inner = st.ExtSubTable if hasattr(st, "ExtSubTable") else st
        old = dict(inner.mapping)
        new_map = mapping_builder(old)
        if not new_map:
            continue
        inner.mapping = new_map
        new_subs.append(st)
    lookup.SubTable = new_subs
    lookup.SubTableCount = len(new_subs)
    return bool(new_subs)


def _remap_pairpos_format1(inner, name_map: dict, scale: float, font: TTFont) -> bool:
    cov = inner.Coverage
    old_glyphs = list(cov.glyphs)
    new_pair_sets = []
    new_cov = []
    for i, g in enumerate(old_glyphs):
        if g not in name_map:
            continue
        records = []
        for rec in inner.PairSet[i].PairValueRecord:
            if rec.SecondGlyph not in name_map:
                continue
            rec = deepcopy(rec)
            rec.SecondGlyph = name_map[rec.SecondGlyph]
            _scale_value_record(rec.Value1, scale)
            _scale_value_record(rec.Value2, scale)
            records.append(rec)
        if not records:
            continue
        ps = otTables.PairSet()
        ps.PairValueRecord = records
        ps.PairValueCount = len(records)
        new_pair_sets.append(ps)
        new_cov.append(name_map[g])
    if not new_cov:
        return False
    cov.glyphs = new_cov
    inner.PairSet = new_pair_sets
    inner.PairSetCount = len(new_pair_sets)
    _reorder_pairset_with_coverage(inner, font)
    return True


def _remap_pairpos_format2(inner, name_map: dict, scale: float, font: TTFont) -> bool:
    glyphs = _remap_coverage(inner.Coverage, name_map, font)
    if not glyphs:
        return False
    _remap_class_def(inner.ClassDef1, name_map)
    _remap_class_def(inner.ClassDef2, name_map)
    # 缩放所有 Class1/Class2 ValueRecord
    for c1 in range(inner.Class1Count):
        row = inner.Class1Record[c1]
        for c2 in range(inner.Class2Count):
            cell = row.Class2Record[c2]
            _scale_value_record(cell.Value1, scale)
            _scale_value_record(cell.Value2, scale)
    return True


def _remap_kern_lookup(lookup, name_map: dict, scale: float, font: TTFont) -> bool:
    new_subs = []
    for st in lookup.SubTable:
        # ExtensionPos
        if hasattr(st, "ExtSubTable"):
            inner = st.ExtSubTable
        else:
            inner = st
        ok = False
        fmt = getattr(inner, "Format", None)
        if fmt == 1:
            ok = _remap_pairpos_format1(inner, name_map, scale, font)
        elif fmt == 2:
            ok = _remap_pairpos_format2(inner, name_map, scale, font)
        if ok:
            new_subs.append(st)
    lookup.SubTable = new_subs
    lookup.SubTableCount = len(new_subs)
    return bool(new_subs)


def _append_lookup(table, lookup) -> int:
    table.LookupList.Lookup.append(lookup)
    table.LookupList.LookupCount = len(table.LookupList.Lookup)
    return len(table.LookupList.Lookup) - 1


def _append_feature(table, tag: str, lookup_indices: list[int]) -> int:
    feat = otTables.Feature()
    feat.FeatureParams = None
    feat.LookupListIndex = list(lookup_indices)
    feat.LookupCount = len(lookup_indices)
    fr = otTables.FeatureRecord()
    fr.FeatureTag = tag
    fr.Feature = feat
    table.FeatureList.FeatureRecord.append(fr)
    table.FeatureList.FeatureCount = len(table.FeatureList.FeatureRecord)
    return len(table.FeatureList.FeatureRecord) - 1


def _add_feature_index_to_all_scripts(table, feature_index: int) -> None:
    """把特性挂到所有已有 script 的 DefaultLangSys 与附加 LangSys。"""

    def add_to_langsys(ls):
        if ls is None:
            return
        idxs = list(ls.FeatureIndex or [])
        if feature_index not in idxs:
            idxs.append(feature_index)
            ls.FeatureIndex = idxs
            ls.FeatureCount = len(idxs)

    for sr in table.ScriptList.ScriptRecord:
        script = sr.Script
        add_to_langsys(script.DefaultLangSys)
        for lsr in script.LangSysRecord or []:
            add_to_langsys(lsr.LangSys)


def _import_liga(base: TTFont, overlay: TTFont, name_map: dict) -> list[str]:
    notes = []
    src_idxs = _gsub_feature_lookups(overlay, "liga")
    if not src_idxs:
        notes.append("覆盖字体无 liga，已跳过")
        return notes
    new_idxs = []
    for idx in src_idxs:
        lookup = deepcopy(overlay["GSUB"].table.LookupList.Lookup[idx])
        if not _remap_liga_lookup(lookup, name_map):
            continue
        new_idxs.append(_append_lookup(base["GSUB"].table, lookup))
    if not new_idxs:
        notes.append("liga 映射后无可用子表，已跳过")
        return notes
    fi = _append_feature(base["GSUB"].table, "liga", new_idxs)
    _add_feature_index_to_all_scripts(base["GSUB"].table, fi)
    notes.append("已迁入 liga（%d 个 lookup）" % len(new_idxs))
    return notes


def _tnum_mapping_builder(name_map: dict):
    def builder(old_mapping: dict) -> dict:
        out = {}
        for src, dst in old_mapping.items():
            if ".osf" in src or ".tosf" in src or ".osf" in dst or ".tosf" in dst:
                continue
            if src in name_map and dst in name_map:
                out[name_map[src]] = name_map[dst]
        return out

    return builder


def _case_mapping_builder(name_map: dict):
    def builder(old_mapping: dict) -> dict:
        out = {}
        for src, dst in old_mapping.items():
            if src in name_map and dst in name_map:
                out[name_map[src]] = name_map[dst]
        return out

    return builder


def _import_single_feature(
    base: TTFont,
    overlay: TTFont,
    tag: str,
    name_map: dict,
    mapping_builder,
) -> list[str]:
    notes = []
    src_idxs = _gsub_feature_lookups(overlay, tag)
    if not src_idxs:
        notes.append("覆盖字体无 %s，已跳过" % tag)
        return notes
    new_idxs = []
    for idx in src_idxs:
        lookup = deepcopy(overlay["GSUB"].table.LookupList.Lookup[idx])
        if not _remap_single_subst_lookup(lookup, mapping_builder):
            continue
        new_idxs.append(_append_lookup(base["GSUB"].table, lookup))
    if not new_idxs:
        notes.append("%s 映射后无可用子表，已跳过" % tag)
        return notes
    fi = _append_feature(base["GSUB"].table, tag, new_idxs)
    _add_feature_index_to_all_scripts(base["GSUB"].table, fi)
    notes.append("已迁入 %s（%d 个 lookup）" % (tag, len(new_idxs)))
    return notes


def _import_kern(base: TTFont, overlay: TTFont, name_map: dict, scale: float) -> list[str]:
    notes = []
    src_idxs = _gpos_feature_lookups(overlay, "kern")
    if not src_idxs:
        notes.append("覆盖字体无 kern，已跳过")
        return notes
    if "GPOS" not in base:
        notes.append("底本无 GPOS，无法迁入 kern")
        return notes
    new_idxs = []
    for idx in src_idxs:
        lookup = deepcopy(overlay["GPOS"].table.LookupList.Lookup[idx])
        if not _remap_kern_lookup(lookup, name_map, scale, base):
            continue
        new_idxs.append(_append_lookup(base["GPOS"].table, lookup))
    if not new_idxs:
        notes.append("kern 映射后无可用子表，已跳过")
        return notes
    fi = _append_feature(base["GPOS"].table, "kern", new_idxs)
    _add_feature_index_to_all_scripts(base["GPOS"].table, fi)
    notes.append("已迁入 kern（%d 个 lookup）" % len(new_idxs))
    return notes


def apply_selected_features(
    base: TTFont,
    overlay: TTFont,
    cfg,
    copied: dict,
    existing_names: set,
    glyph_order: list,
    scale: float,
) -> dict:
    """在已完成 cmap 轮廓替换后，迁入配置选定的特性。"""
    feat_cfg = features_config(cfg)
    stats = {
        "import": list(feat_cfg["import"]),
        "optional": list(feat_cfg["optional"]),
        "notes": [],
    }
    if not feat_cfg["import"] and not feat_cfg["optional"]:
        stats["notes"].append("未配置 features，跳过特性迁移")
        return stats

    glyph_stats = ensure_feature_glyphs(
        base, overlay, cfg, copied, existing_names, glyph_order, scale, feat_cfg
    )
    stats.update(glyph_stats)

    # 刷新顺序，供后续 lookup 使用最新 name_map
    base.setGlyphOrder(glyph_order)
    name_map = dict(copied)

    tags_default = set(feat_cfg["import"])
    tags_optional = set(feat_cfg["optional"])

    if "liga" in tags_default or "liga" in tags_optional:
        stats["notes"].extend(_import_liga(base, overlay, name_map))
    if "case" in tags_optional or "case" in tags_default:
        stats["notes"].extend(
            _import_single_feature(
                base, overlay, "case", name_map, _case_mapping_builder(name_map)
            )
        )
    if "zero" in tags_optional or "zero" in tags_default:
        stats["notes"].extend(
            _import_single_feature(
                base, overlay, "zero", name_map, _case_mapping_builder(name_map)
            )
        )
    if "kern" in tags_default or "kern" in tags_optional:
        stats["notes"].extend(_import_kern(base, overlay, name_map, scale))

    return stats

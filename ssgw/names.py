# -*- coding: utf-8 -*-
"""组装 name 表：新家族名用于菜单，原作者版权与许可证予以保留。"""

from __future__ import annotations

from fontTools.ttLib import TTFont
from fontTools.ttLib.tables._n_a_m_e import NameRecord

from ssgw.config import Config, _reserved_name_conflict

# 菜单 / 对外呈现的主名称，不允许出现保留字体名。
MENU_NAME_IDS = (1, 2, 3, 4, 5, 6, 7, 8, 9, 16, 17, 18, 21, 22)
# 版权与许可声明中可以出现原作者保留名。
NOTICE_NAME_IDS = (0, 13, 14)

WIN_EN = (3, 1, 0x0409)
WIN_ZH = (3, 1, 0x0804)


def make_name_record(name_id, platform_id, plat_enc_id, lang_id, string) -> NameRecord:
    rec = NameRecord()
    rec.nameID = name_id
    rec.platformID = platform_id
    rec.platEncID = plat_enc_id
    rec.langID = lang_id
    rec.string = string
    return rec


def assemble_copyright(cfg: Config) -> str:
    return "\n".join(s.rstrip() for s in cfg.copyright_statements if str(s).strip())


def unique_glyph_name(src_name: str, existing: set, prefix: str) -> str:
    base = prefix + src_name
    if len(base) > 31:
        base = base[:31]
    if base not in existing:
        return base
    i = 1
    while True:
        suffix = ".%d" % i
        trimmed = (prefix + src_name)[: 31 - len(suffix)] + suffix
        if trimmed not in existing:
            return trimmed
        i += 1


def set_family_names(
    font: TTFont,
    cfg: Config,
    weight: str,
    version_string: str,
) -> None:
    """重写 name 表。保留名只允许出现在 nameID 0/13/14。"""
    family = cfg.family_name
    family_zh = cfg.family_name_zh or family
    ps_family = cfg.ps_name
    style = weight

    if weight == "Regular":
        legacy_family = family
        legacy_family_zh = family_zh
        typo_subfamily = "Regular"
        full = "%s Regular" % family
        full_zh = "%s Regular" % family_zh
        ps = "%s-Regular" % ps_family
        unique = "%s Regular:%s" % (family, version_string)
    else:
        legacy_family = "%s %s" % (family, weight)
        legacy_family_zh = "%s %s" % (family_zh, weight)
        typo_subfamily = style
        full = "%s %s" % (family, weight)
        full_zh = "%s %s" % (family_zh, weight)
        ps = "%s-%s" % (ps_family, weight)
        unique = "%s %s:%s" % (family, weight, version_string)

    copyright_text = assemble_copyright(cfg)

    english = [
        (0, copyright_text),
        (1, legacy_family),
        (2, "Regular"),
        (3, unique),
        (4, full),
        (5, version_string),
        (6, ps),
        (8, "%s Project Authors" % family),
        (13, cfg.license_text),
        (14, cfg.license_url),
        (16, family),
        (17, typo_subfamily),
    ]
    chinese = [
        (1, legacy_family_zh),
        (2, "Regular"),
        (4, full_zh),
        (16, family_zh),
        (17, typo_subfamily),
    ]

    name = font["name"]
    name.names = []
    for name_id, string in english:
        name.names.append(make_name_record(name_id, *WIN_EN, string))
    for name_id, string in chinese:
        name.names.append(make_name_record(name_id, *WIN_ZH, string))

    problems = find_reserved_in_menu_names(font, cfg.reserved_names)
    if problems:
        raise RuntimeError("name 表菜单字段含有保留名：\n- " + "\n- ".join(problems))


def find_reserved_in_menu_names(font: TTFont, reserved: list) -> list:
    problems = []
    for rec in font["name"].names:
        if rec.nameID in NOTICE_NAME_IDS:
            continue
        try:
            text = rec.toUnicode()
        except Exception:
            continue
        for word in reserved:
            if word and _reserved_name_conflict(text, word):
                problems.append(
                    "保留名 %r 出现在 nameID %s（platform=%s lang=%s）：%r"
                    % (word, rec.nameID, rec.platformID, rec.langID, text)
                )
    return problems

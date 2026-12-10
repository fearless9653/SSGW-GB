# -*- coding: utf-8 -*-
"""读取并校验 YAML 配置。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

try:
    import yaml
except ImportError as exc:  # pragma: no cover
    raise SystemExit(
        "缺少 PyYAML，请先在当前 Python 环境安装依赖：python -m pip install -r requirements.txt"
    ) from exc


class ConfigError(ValueError):
    pass


class Config:
    def __init__(self, data: dict, path: Path):
        self.data = data
        self.path = path
        self.root = path.resolve().parent

    def get(self, *keys, default=None):
        cur: Any = self.data
        for key in keys:
            if not isinstance(cur, dict) or key not in cur:
                return default
            cur = cur[key]
        return cur

    def require(self, *keys):
        cur: Any = self.data
        trail = []
        for key in keys:
            trail.append(str(key))
            if not isinstance(cur, dict) or key not in cur:
                raise ConfigError("配置缺少字段：%s" % ".".join(trail))
            cur = cur[key]
        return cur

    @property
    def family_name(self) -> str:
        return str(self.require("family", "name"))

    @property
    def family_name_zh(self) -> str:
        return str(self.get("family", "name_zh", default="") or "")

    @property
    def ps_name(self) -> str:
        """PostScript / 文件名用的无空格家族名，例如 SSGWGB。"""
        raw = str(self.get("family", "ps_name", default="") or "").strip()
        if raw:
            return raw
        return "".join(self.family_name.split())

    @property
    def vendor_id(self) -> str:
        return str(self.get("family", "vendor_id", default=self.ps_name[:4]) or "")

    @property
    def glyph_prefix(self) -> str:
        return str(self.get("family", "glyph_prefix", default="ss."))

    @property
    def version_pattern(self) -> str:
        return str(self.get("version", "pattern", default="{base}-{overlay}"))

    @property
    def version_name_table(self) -> str:
        return str(self.get("version", "name_table", default="Version {version}"))

    @property
    def font_revision_from(self) -> str:
        return str(self.get("version", "font_revision_from", default="base"))

    @property
    def output_filename(self) -> str:
        return str(self.get("output", "filename", default="{family}-{weight}.ttf"))

    @property
    def reserved_names(self) -> list:
        return list(self.get("reserved_names", default=[]) or [])

    @property
    def copyright_statements(self) -> list:
        return [str(s) for s in (self.get("copyright", "statements", default=[]) or [])]

    @property
    def copyright_must_contain(self) -> list:
        return [str(s) for s in (self.get("copyright", "must_contain", default=[]) or [])]

    @property
    def license_text(self) -> str:
        return str(self.require("license", "text"))

    @property
    def license_url(self) -> str:
        return str(self.require("license", "url"))

    @property
    def scale_overlay_to_base(self) -> bool:
        return bool(self.get("upm", "scale_overlay_to_base", default=True))

    @property
    def overlay_optical_scale(self) -> float:
        """UPM 对齐之后，覆盖端再统一放大的光学系数。缺省 1.0。"""
        raw = self.get("upm", "overlay_optical_scale", default=1.0)
        try:
            value = float(raw)
        except (TypeError, ValueError) as exc:
            raise ConfigError("upm.overlay_optical_scale 必须是正数，当前为 %r" % raw) from exc
        if value <= 0:
            raise ConfigError("upm.overlay_optical_scale 必须是正数，当前为 %r" % raw)
        return value

    def source(self, role: str) -> dict:
        if role not in self.data:
            raise ConfigError("配置缺少字段：%s" % role)
        return self.data[role]

    def weights(self) -> list:
        rows = self.require("weights")
        if not isinstance(rows, list) or not rows:
            raise ConfigError("weights 必须是非空列表")
        out = []
        for i, row in enumerate(rows):
            if isinstance(row, str):
                out.append({"name": row, "style": row})
            elif isinstance(row, dict) and "name" in row:
                item = dict(row)
                item.setdefault("style", item["name"])
                out.append(item)
            else:
                raise ConfigError("weights[%d] 需要 name 字段" % i)
        return out

    def output_name(self, weight: str) -> str:
        return self.output_filename.format(
            family=self.family_name,
            ps_name=self.ps_name,
            weight=weight,
        )

    def ofl_path(self) -> Path:
        rel = self.get("output", "ofl_file", default="OFL.txt")
        path = Path(rel)
        if not path.is_absolute():
            path = self.root / path
        return path


def load_config(path: Path) -> Config:
    path = Path(path)
    if not path.is_file():
        raise ConfigError("找不到配置文件：%s" % path)
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    if not isinstance(data, dict):
        raise ConfigError("配置文件必须是 YAML 映射（对象）")
    cfg = Config(data, path)
    _validate(cfg)
    return cfg


def _validate(cfg: Config) -> None:
    if not cfg.family_name.strip():
        raise ConfigError("family.name 不能为空")
    vendor = cfg.vendor_id
    if len(vendor) != 4:
        raise ConfigError("family.vendor_id 必须是 4 个字符（OS/2 achVendID），当前为 %r" % vendor)
    if any(ch.isspace() for ch in cfg.ps_name):
        raise ConfigError("family.ps_name 不能包含空格，当前为 %r" % cfg.ps_name)
    reserved = cfg.reserved_names
    for label, value in (
        ("family.name", cfg.family_name),
        ("family.name_zh", cfg.family_name_zh),
        ("family.ps_name", cfg.ps_name),
        ("family.vendor_id", cfg.vendor_id),
        ("family.glyph_prefix", cfg.glyph_prefix),
    ):
        for word in reserved:
            if word and _reserved_name_conflict(value or "", word):
                raise ConfigError("配置项 %s=%r 含有保留名 %r" % (label, value, word))
    for role in ("base", "overlay"):
        src = cfg.source(role)
        if "github" not in src:
            raise ConfigError("%s.github 不能为空（形如 owner/repo）" % role)
    if not cfg.copyright_statements:
        raise ConfigError("copyright.statements 不能为空，需要保留各方版权声明")
    if "SIL Open Font License" not in cfg.license_text or "1.1" not in cfg.license_text:
        raise ConfigError("license.text 必须声明 SIL Open Font License 1.1")

def _reserved_name_conflict(value: str, word: str) -> bool:
    """按空白分词匹配保留名，避免 Source 误伤 SSGW 这类故意融合命名。"""
    if not word or not value:
        return False
    if value == word:
        return True
    value_tokens = value.split()
    word_tokens = word.split()
    if not word_tokens:
        return False
    if len(word_tokens) == 1:
        return word_tokens[0] in value_tokens
    n = len(word_tokens)
    for i in range(len(value_tokens) - n + 1):
        if value_tokens[i:i + n] == word_tokens:
            return True
    return False

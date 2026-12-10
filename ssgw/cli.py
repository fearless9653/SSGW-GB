# -*- coding: utf-8 -*-
"""SSGW-GB 命令行：fetch / overlay / verify / build / version。"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path
from typing import Optional

from ssgw import __version__ as tool_version
from ssgw.config import Config, ConfigError, load_config
from ssgw.fetch import FetchError, fetch_source, resolve_source_version, write_manifest
from ssgw.overlay import overlay_all
from ssgw.util import compose_version, normalize_source_version, strip_version_prefix
from ssgw.verify import verify_all


REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = REPO_ROOT / "config.yaml"


def _add_common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--config", default=str(DEFAULT_CONFIG), help="YAML 配置文件路径")
    p.add_argument("--base-dir", default=None, help="已下载的底本 TTF 目录（本地构建用）")
    p.add_argument("--overlay-dir", default=None, help="已下载的覆盖字体 TTF 目录（本地构建用）")
    p.add_argument("--out-dir", default="build/out", help="融合输出目录（应被 gitignore）")
    p.add_argument("--cache-dir", default="build/cache", help="上游下载缓存目录（应被 gitignore）")
    p.add_argument("--base-tag", default=None, help="底本仓库的 Release tag，例如 v1.530；省略则取最新稳定版")
    p.add_argument("--overlay-tag", default=None, help="覆盖字体仓库的 Release tag，例如 3.052R；省略则取最新带字体的稳定版")
    p.add_argument("--base-version", default=None, help="本地构建时底本稳定版本号（可无 v 前缀），例如 1.530")
    p.add_argument("--overlay-version", default=None, help="本地构建时覆盖字体稳定版本号，例如 3.052（展示用，可无末尾 R）")
    p.add_argument("--manifest", default="build/manifest.json", help="写入版本与路径清单的 JSON 文件")


def _resolve_from_dir(cfg: Config, directory: Path, role: str) -> dict:
    directory = Path(directory)
    if not directory.is_dir():
        raise FileNotFoundError("目录不存在：%s" % directory)
    src = cfg.source(role)
    template = src.get("local_filename") or src.get("filename")
    files = {}
    for row in cfg.weights():
        weight = row["name"]
        if template:
            name = template.format(weight=weight, family=cfg.family_name)
            path = directory / name
        else:
            path = _guess_weight_file(directory, weight, src)
        if not path.is_file():
            raise FileNotFoundError("%s 字重 %s 找不到字体文件（已查找 %s）" % (role, weight, path if template else directory))
        files[weight] = str(path)
    return files


def _guess_weight_file(directory: Path, weight: str, src: dict) -> Path:
    """在本地目录中按常见文件名模板查找某个字重。"""
    patterns = []
    local = src.get("local_filename")
    if local:
        patterns.append(local.format(weight=weight))
    for rule in (src.get("release") or {}).get("assets") or []:
        if not isinstance(rule, dict):
            continue
        kind = (rule.get("kind") or rule.get("type") or "file").lower()
        if kind in ("file", "ttf", "otf"):
            names = rule.get("name")
            if isinstance(names, str):
                names = [names]
            for name in names or []:
                patterns.append(name.format(weight=weight, version="", tag=""))
        inner = rule.get("inner") or rule.get("member") or rule.get("inner_path")
        if inner:
            if isinstance(inner, str):
                inner = [inner]
            for name in inner:
                patterns.append(Path(name.format(weight=weight, version="", tag="")).name)
    exclude = []
    for rule in (src.get("release") or {}).get("assets") or []:
        if isinstance(rule, dict) and rule.get("exclude"):
            ex = rule.get("exclude")
            exclude.extend([ex] if isinstance(ex, str) else list(ex))
        if isinstance(rule, dict) and rule.get("inner_exclude"):
            ex = rule.get("inner_exclude")
            exclude.extend([ex] if isinstance(ex, str) else list(ex))

    candidates = []
    seen = set()
    for pat in patterns:
        pat_name = Path(pat).name
        path = directory / pat_name
        if path.is_file() and _not_excluded(path.name, exclude, weight) and path not in seen:
            candidates.append(path)
            seen.add(path)
    if not candidates:
        suffix = "-%s.ttf" % weight
        for path in sorted(directory.glob("*%s" % suffix)):
            if _not_excluded(path.name, exclude, weight):
                candidates.append(path)
    if len(candidates) == 1:
        return candidates[0]
    if len(candidates) > 1:
        raise FileNotFoundError(
            "目录 %s 中字重 %s 匹配到多个文件，请用配置里的 local_filename 明确指定：%s"
            % (directory, weight, [p.name for p in candidates])
        )
    expected = patterns[0] if patterns else "*-%s.ttf" % weight
    return directory / Path(expected).name


def _not_excluded(name: str, exclude, weight: str) -> bool:
    import fnmatch

    for pat in exclude or []:
        pat = pat.format(weight=weight, version="", tag="")
        if fnmatch.fnmatch(name, pat):
            return False
    return True


def _copy_ofl(cfg: Config, out_dir: Path) -> Path:
    src = cfg.ofl_path()
    if not src.is_file():
        raise FileNotFoundError("找不到 OFL.txt：%s" % src)
    dest = Path(out_dir) / "OFL.txt"
    shutil.copy2(src, dest)
    return dest


def _write_release_notes(
    path: Path,
    cfg: Config,
    version: str,
    base: dict,
    overlay: dict,
) -> None:
    family = cfg.family_name
    family_zh = cfg.family_name_zh
    title = family if not family_zh else "%s（%s）" % (family, family_zh)
    weights = ", ".join(row["name"] for row in cfg.weights())
    base_tag = base.get("tag") or base.get("version")
    overlay_tag = overlay.get("tag") or overlay.get("version")
    overlay_ver = overlay.get("version") or overlay_tag
    text = """# {title} {version}

这是非官方衍生字体，与 {base_repo}、{overlay_repo} 的原作者无关。菜单主名称不使用上游保留字体名。

## 来源

- 底本：`{base_repo}` {base_tag}
  {base_url}
- 覆盖：`{overlay_repo}` {overlay_tag}（对外版本号写作 {overlay_ver}）
  {overlay_url}

字体对外版本号按「底本-覆盖」拼接为 `{version}`（已去掉 tag 上的 v 前缀；覆盖端若带 Adobe 字体包末尾 R 则一并去掉）。

## 本版本做了什么

将两款字体 cmap 交集中的字形（含西文标点与交集内的 PUA）替换为按 unitsPerEm 缩放、并再按光学系数 {optical} 绕基线放大后的覆盖字体轮廓与水平度量；保留底本的行高、垂直度量和 UVS。不补覆盖字体独有码位，不拷贝覆盖字体独有私用区字形。西文侧迁入默认生效的 liga（ff / ft / fft）与 GPOS kern，以及可开关的 case / zero（斜杠零不烘焙，打开 zero 后才替换为 Source Sans 的 zero.0s）。Source Sans 默认数字已等宽，不迁 tnum；也不迁移 calt、pnum、onum、风格集、斜体、可变轴与 hinting。

本 Release 仅包含静态比例宽字重：{weights}。

## 附件

- 字体文件：按配置输出的 TTF
- `OFL.txt`：完整 SIL OFL 1.1 文本，以及各方版权与底本已有的保留字体名声明
- `intersection-*.txt`：各字重的 cmap 交集清单

许可说明见仓库 docs/licensing.md。那是对公开资料的整理，不是法律意见。
""".format(
        title=title,
        version=version,
        base_repo=base.get("repo") or cfg.source("base")["github"],
        base_tag=base_tag,
        base_url=base.get("url") or "",
        overlay_repo=overlay.get("repo") or cfg.source("overlay")["github"],
        overlay_tag=overlay_tag,
        overlay_ver=overlay_ver,
        overlay_url=overlay.get("url") or "",
        weights=weights,
        optical=("%g" % cfg.overlay_optical_scale),
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _local_meta(cfg: Config, role: str, version: str, directory: Optional[Path]) -> dict:
    src = cfg.source(role)
    repo = src["github"]
    release_cfg = src.get("release") or {}
    strip_r = bool(release_cfg.get("strip_trailing_r", False))
    ver = normalize_source_version(version, strip_r=strip_r)
    raw = (version or "").strip()
    if strip_r:
        # Adobe 字体包 Release tag 通常为 3.052R；本地若只给了 3.052，链接仍指向带 R 的真实 Release。
        if raw.endswith("R") and normalize_source_version(raw, strip_r=True) == ver:
            tag = raw if not (raw[:1] in "vV" and len(raw) > 1 and raw[1].isdigit()) else raw
            if tag[:1] in "vV" and len(tag) > 1 and tag[1].isdigit():
                tag = tag[1:]
        else:
            tag = ver + "R"
    else:
        tag = raw if raw.lower().startswith("v") and len(raw) > 1 and raw[1].isdigit() else "v%s" % ver
    return {
        "role": role,
        "repo": repo,
        "tag": tag,
        "version": ver,
        "url": "https://github.com/%s/releases/tag/%s" % (repo, tag),
        "name": tag,
        "files": {},
        "local_dir": str(directory) if directory else None,
        "source": "local",
    }


def _resolve_versions(args, base_meta: dict, overlay_meta: dict, cfg: Config) -> tuple:
    base_ver = (
        (base_meta or {}).get("version")
        or args.base_version
        or None
    )
    overlay_ver = (
        (overlay_meta or {}).get("version")
        or args.overlay_version
        or None
    )
    if not base_ver or not overlay_ver:
        raise SystemExit("本地构建需要 --base-version 与 --overlay-version（或通过 fetch 得到版本号）")
    base_strip = bool((cfg.source("base").get("release") or {}).get("strip_trailing_r", False))
    overlay_strip = bool((cfg.source("overlay").get("release") or {}).get("strip_trailing_r", False))
    return (
        normalize_source_version(base_ver, strip_r=base_strip),
        normalize_source_version(overlay_ver, strip_r=overlay_strip),
    )


def cmd_fetch(args) -> int:
    cfg = load_config(Path(args.config))
    cache = Path(args.cache_dir)
    base = fetch_source(cfg, "base", cache, tag=args.base_tag or None)
    overlay = fetch_source(cfg, "overlay", cache, tag=args.overlay_tag or None)
    version = compose_version(base["version"], overlay["version"], cfg.version_pattern)
    payload = {
        "version": version,
        "family": cfg.family_name,
        "base": base,
        "overlay": overlay,
    }
    write_manifest(Path(args.manifest), payload)
    print("版本", version)
    print("清单", args.manifest)
    return 0


def _prepare(args, need_fetch: bool):
    cfg = load_config(Path(args.config))
    base_meta = None
    overlay_meta = None
    if args.base_dir and args.overlay_dir:
        base_files = _resolve_from_dir(cfg, Path(args.base_dir), "base")
        overlay_files = _resolve_from_dir(cfg, Path(args.overlay_dir), "overlay")
        if not args.base_version or not args.overlay_version:
            raise SystemExit("使用本地目录时必须同时给出 --base-version 与 --overlay-version，例如 1.530 与 3.052")
        base_meta = _local_meta(cfg, "base", args.base_version, Path(args.base_dir))
        overlay_meta = _local_meta(cfg, "overlay", args.overlay_version, Path(args.overlay_dir))
        base_meta["files"] = base_files
        overlay_meta["files"] = overlay_files
    elif need_fetch or not args.base_dir or not args.overlay_dir:
        if args.base_dir or args.overlay_dir:
            raise SystemExit("--base-dir 与 --overlay-dir 需要同时提供；否则请省略二者以从 GitHub 下载")
        cache = Path(args.cache_dir)
        base_meta = fetch_source(cfg, "base", cache, tag=args.base_tag or None)
        overlay_meta = fetch_source(cfg, "overlay", cache, tag=args.overlay_tag or None)
        base_files = base_meta["files"]
        overlay_files = overlay_meta["files"]
    else:
        raise SystemExit("需要 --base-dir/--overlay-dir，或允许从 GitHub 抓取 Release")
    return cfg, base_meta, overlay_meta, base_files, overlay_files


def cmd_overlay(args) -> int:
    cfg, base_meta, overlay_meta, base_files, overlay_files = _prepare(args, need_fetch=False)
    base_ver, overlay_ver = _resolve_versions(args, base_meta, overlay_meta, cfg)
    results = overlay_all(
        cfg,
        base_files,
        overlay_files,
        Path(args.out_dir),
        base_ver,
        overlay_ver,
        base_meta["repo"],
        base_meta["tag"],
        overlay_meta["repo"],
        overlay_meta["tag"],
    )
    _copy_ofl(cfg, Path(args.out_dir))
    version = compose_version(base_ver, overlay_ver, cfg.version_pattern)
    print("融合完成", version)
    for row in results:
        print(" ", row.get("weight"), row.get("output"))
    return 0


def cmd_verify(args) -> int:
    cfg, base_meta, overlay_meta, base_files, overlay_files = _prepare(args, need_fetch=False)
    base_ver, overlay_ver = _resolve_versions(args, base_meta, overlay_meta, cfg)
    version = compose_version(base_ver, overlay_ver, cfg.version_pattern)
    return verify_all(cfg, base_files, overlay_files, Path(args.out_dir), version)


def cmd_build(args) -> int:
    cfg, base_meta, overlay_meta, base_files, overlay_files = _prepare(args, need_fetch=True)
    base_ver, overlay_ver = _resolve_versions(args, base_meta, overlay_meta, cfg)
    version = compose_version(base_ver, overlay_ver, cfg.version_pattern)
    out_dir = Path(args.out_dir)
    results = overlay_all(
        cfg,
        base_files,
        overlay_files,
        out_dir,
        base_ver,
        overlay_ver,
        base_meta["repo"],
        base_meta["tag"],
        overlay_meta["repo"],
        overlay_meta["tag"],
    )
    ofl = _copy_ofl(cfg, out_dir)
    notes = out_dir / "RELEASE_NOTES.md"
    _write_release_notes(notes, cfg, version, base_meta, overlay_meta)
    rc = verify_all(cfg, base_files, overlay_files, out_dir, version)
    intersections = sorted(p.name for p in out_dir.glob("intersection-*.txt"))
    fonts = [Path(row["output"]).name for row in results]
    payload = {
        "version": version,
        "family": cfg.family_name,
        "verified": rc == 0,
        "base": base_meta,
        "overlay": overlay_meta,
        "outputs": {
            "dir": str(out_dir),
            "fonts": fonts,
            "ofl": ofl.name,
            "intersections": intersections,
            "release_notes": notes.name,
        },
    }
    if rc != 0:
        print("校验失败，不写出清单", file=sys.stderr)
        return rc
    write_manifest(Path(args.manifest), payload)
    print("构建完成", version)
    print("清单", args.manifest)
    return 0


def cmd_version(args) -> int:
    cfg = load_config(Path(args.config))
    if args.base_version and args.overlay_version:
        base_ver = normalize_source_version(
            args.base_version,
            strip_r=bool((cfg.source("base").get("release") or {}).get("strip_trailing_r", False)),
        )
        overlay_ver = normalize_source_version(
            args.overlay_version,
            strip_r=bool((cfg.source("overlay").get("release") or {}).get("strip_trailing_r", False)),
        )
    elif args.base_version or args.overlay_version:
        raise SystemExit("--base-version 与 --overlay-version 需要同时给出")
    else:
        base = resolve_source_version(cfg, "base", tag=args.base_tag or None)
        overlay = resolve_source_version(cfg, "overlay", tag=args.overlay_tag or None)
        base_ver, overlay_ver = base["version"], overlay["version"]
    print(compose_version(base_ver, overlay_ver, cfg.version_pattern))
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="ssgw", description="SSGW-GB：Source Sans 覆盖霞鹜文楷 GB")
    parser.add_argument("--tool-version", action="version", version="ssgw %s" % tool_version)
    sub = parser.add_subparsers(dest="command", required=True)

    p_fetch = sub.add_parser("fetch", help="下载上游稳定 Release 字体到缓存目录")
    _add_common(p_fetch)
    p_fetch.set_defaults(func=cmd_fetch)

    p_overlay = sub.add_parser("overlay", help="按配置融合已准备好的 TTF")
    _add_common(p_overlay)
    p_overlay.set_defaults(func=cmd_overlay)

    p_verify = sub.add_parser("verify", help="校验融合输出（失败则返回非零）")
    _add_common(p_verify)
    p_verify.set_defaults(func=cmd_verify)

    p_build = sub.add_parser("build", help="下载（或使用本地目录）+ 融合 + 校验 + 写出清单与说明")
    _add_common(p_build)
    p_build.set_defaults(func=cmd_build)

    p_version = sub.add_parser("version", help="只解析将要发布的拼接版本号，不下载字体")
    p_version.add_argument("--config", default=str(DEFAULT_CONFIG), help="YAML 配置文件路径")
    p_version.add_argument("--base-tag", default=None, help="底本仓库的 Release tag，例如 v1.530；省略则取最新稳定版")
    p_version.add_argument("--overlay-tag", default=None, help="覆盖字体仓库的 Release tag，例如 3.052R；省略则取最新带字体的稳定版")
    p_version.add_argument("--base-version", default=None, help="直接指定底本版本号（须与 --overlay-version 同时给出，不查询上游）")
    p_version.add_argument("--overlay-version", default=None, help="直接指定覆盖字体版本号")
    p_version.set_defaults(func=cmd_version)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (ConfigError, FetchError, FileNotFoundError, RuntimeError) as exc:
        print("错误：%s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
